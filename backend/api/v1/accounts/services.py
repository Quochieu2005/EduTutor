"""Business logic for local and provider-verified OAuth authentication."""

from datetime import datetime, timedelta, timezone
from functools import lru_cache
import json
import re
import secrets
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

import jwt
from bson import ObjectId
from django.conf import settings
from django.core.mail import get_connection, send_mail
from django.utils.crypto import salted_hmac
from mongoengine.errors import NotUniqueError
from mongoengine.queryset.visitor import Q

from accounts.documents import (
    Admin, Parent, Student, User, UserEmailVerificationToken, UserPasswordResetToken,
)
from accounts.email_registry import assert_email_available, email_owners
from tutors.documents import Tutor, TutorPasswordResetToken


class SocialTokenError(ValueError):
    """A token supplied by a social provider could not be trusted."""


class EmailNotVerifiedError(SocialTokenError):
    """Correct credentials, but the account's email was never verified."""


class EmailVerificationError(ValueError):
    """A verification link is invalid, expired, or already used."""


class PasswordResetTokenError(ValueError):
    """A password-reset link is invalid, expired, or already consumed."""


@lru_cache(maxsize=4)
def _clerk_jwks_client(issuer):
    """Reuse Clerk's JWKS cache across exchange requests and workers."""
    return jwt.PyJWKClient(f'{issuer}/.well-known/jwks.json', cache_jwk_set=True)


def _verification_token_digest(raw_token):
    return salted_hmac(
        'edututor.user-email-verification', raw_token, algorithm='sha256',
    ).hexdigest()


def _reset_token_digest(raw_token):
    return salted_hmac(
        'edututor.user-password-reset', raw_token, algorithm='sha256',
    ).hexdigest()


def _provider_json(url, *, timeout=8):
    try:
        request = Request(url, headers={'Accept': 'application/json'})
        with urlopen(request, timeout=timeout) as response:  # nosec B310 - trusted provider URLs only
            return json.loads(response.read().decode('utf-8'))
    except (HTTPError, URLError, TimeoutError, ValueError, json.JSONDecodeError) as error:
        raise SocialTokenError('Không thể xác minh token với nhà cung cấp.') from error


def verify_google_id_token(token):
    if not settings.GOOGLE_OAUTH_CLIENT_ID:
        raise SocialTokenError('Máy chủ chưa cấu hình GOOGLE_OAUTH_CLIENT_ID.')

    params = urlencode({'id_token': token})
    payload = _provider_json(f'https://oauth2.googleapis.com/tokeninfo?{params}')
    if payload.get('aud') != settings.GOOGLE_OAUTH_CLIENT_ID:
        raise SocialTokenError('Google token không thuộc ứng dụng này.')
    if payload.get('iss') not in {'accounts.google.com', 'https://accounts.google.com'}:
        raise SocialTokenError('Google token có issuer không hợp lệ.')
    try:
        if int(payload.get('exp', 0)) <= datetime.now(timezone.utc).timestamp():
            raise SocialTokenError('Google token đã hết hạn.')
    except (TypeError, ValueError) as error:
        raise SocialTokenError('Google token đã hết hạn hoặc không hợp lệ.') from error
    if payload.get('email_verified') not in {'true', True}:
        raise SocialTokenError('Email Google chưa được xác minh.')
    if not payload.get('sub') or not payload.get('email'):
        raise SocialTokenError('Google token không có thông tin tài khoản cần thiết.')
    return {'uid': str(payload['sub']), 'email': payload['email'].lower(), 'name': payload.get('name', '')}


def verify_facebook_access_token(token):
    if not settings.FACEBOOK_APP_ID or not settings.FACEBOOK_APP_SECRET:
        raise SocialTokenError('Máy chủ chưa cấu hình FACEBOOK_APP_ID và FACEBOOK_APP_SECRET.')

    app_token = f'{settings.FACEBOOK_APP_ID}|{settings.FACEBOOK_APP_SECRET}'
    debug_params = urlencode({'input_token': token, 'access_token': app_token})
    debug = _provider_json(f'https://graph.facebook.com/debug_token?{debug_params}').get('data', {})
    if not debug.get('is_valid') or str(debug.get('app_id')) != str(settings.FACEBOOK_APP_ID):
        raise SocialTokenError('Facebook token không hợp lệ hoặc không thuộc ứng dụng này.')
    try:
        now = datetime.now(timezone.utc).timestamp()
        # Facebook can report 0 for a non-expiring timestamp. is_valid and
        # app_id must still have been checked by the provider above.
        for key in ('expires_at', 'data_access_expires_at'):
            expiry = int(debug.get(key, 0))
            if expiry and expiry <= now:
                raise SocialTokenError('Facebook token đã hết hạn.')
    except (TypeError, ValueError) as error:
        raise SocialTokenError('Facebook token đã hết hạn hoặc không hợp lệ.') from error

    profile_params = urlencode({'fields': 'id,name,email', 'access_token': token})
    profile = _provider_json(f'https://graph.facebook.com/me?{profile_params}')
    if not profile.get('id') or not profile.get('email'):
        raise SocialTokenError('Facebook chưa cung cấp email. Hãy cấp quyền email rồi thử lại.')
    if str(profile['id']) != str(debug.get('user_id')):
        raise SocialTokenError('Facebook token không khớp với tài khoản người dùng.')
    return {'uid': str(profile['id']), 'email': profile['email'].lower(), 'name': profile.get('name', '')}


def verify_clerk_session_token(token):
    """Verify the Clerk-issued RS256 session token against Clerk's JWKS."""
    issuer = settings.CLERK_JWT_ISSUER
    if not issuer:
        raise SocialTokenError('Máy chủ chưa cấu hình CLERK_JWT_ISSUER.')
    try:
        signing_key = _clerk_jwks_client(issuer).get_signing_key_from_jwt(token)
        options = {'require': ['exp', 'iat', 'sub'], 'verify_aud': bool(settings.CLERK_JWT_AUDIENCE)}
        kwargs = {'issuer': issuer, 'algorithms': ['RS256'], 'options': options, 'leeway': 5}
        if settings.CLERK_JWT_AUDIENCE:
            kwargs['audience'] = settings.CLERK_JWT_AUDIENCE
        return jwt.decode(token, signing_key.key, **kwargs)
    except jwt.exceptions.MissingCryptographyError as error:
        raise SocialTokenError('Backend thiếu thư viện xác minh RSA. Cần cài dependencies trong requirements.txt và khởi động lại backend.') from error
    except jwt.PyJWKClientConnectionError as error:
        raise SocialTokenError('Backend không tải được khóa xác minh Clerk. Vui lòng thử lại sau.') from error
    except jwt.ExpiredSignatureError as error:
        raise SocialTokenError('Token Clerk đã hết hạn. Vui lòng đăng nhập lại để lấy phiên mới.') from error
    except jwt.ImmatureSignatureError as error:
        raise SocialTokenError('Thời gian token Clerk chưa hợp lệ. Kiểm tra đồng hồ máy chạy backend.') from error
    except jwt.InvalidIssuerError as error:
        raise SocialTokenError('Issuer token không khớp CLERK_JWT_ISSUER của backend.') from error
    except jwt.InvalidAudienceError as error:
        raise SocialTokenError('Audience token không khớp CLERK_JWT_AUDIENCE của backend.') from error
    except jwt.PyJWKClientError as error:
        raise SocialTokenError('Không tìm thấy khóa xác minh token trong ứng dụng Clerk đã cấu hình.') from error
    except jwt.PyJWTError as error:
        raise SocialTokenError('Phiên Clerk không hợp lệ hoặc đã hết hạn.') from error
    except Exception as error:
        # Unexpected provider failures must not leak internals to the browser.
        raise SocialTokenError('Không thể kết nối tới dịch vụ xác thực Clerk. Vui lòng thử lại sau.') from error


def clerk_exchange(*, claims, email, display_name='', avatar=''):
    """Create or recover the local API identity bound to one Clerk subject."""
    subject = str(claims.get('sub') or '')
    if not subject:
        raise SocialTokenError('Clerk token không có định danh tài khoản.')

    supplied_email = (email or '').strip().lower()
    claim_email = str(claims.get('email') or '').strip().lower()
    if claim_email and supplied_email and claim_email != supplied_email:
        raise SocialTokenError('Email trong phiên Clerk không khớp với tài khoản đang đồng bộ.')
    # Never fall back to a client-supplied email for identity.
    email = claim_email
    if not email:
        raise SocialTokenError('Clerk token không có email để tạo tài khoản EduTutor.')

    display_name = (display_name or '').strip()
    avatar = (avatar or '').strip()
    user = User.objects(oauth_provider='clerk', oauth_uid=subject).first()
    if user is not None:
        changed = False
        if user.email != email and User.objects(email=email, id__ne=user.id).first() is None:
            user.email = email
            changed = True
        if display_name and user.display_name != display_name:
            user.display_name = display_name
            changed = True
        if avatar and user.avatar != avatar:
            user.avatar = avatar
            changed = True
        if changed:
            try:
                user.save()
            except NotUniqueError as error:
                raise SocialTokenError('Không thể đồng bộ thông tin tài khoản Clerk.') from error
        return user, False

    existing = User.objects(email=email).first()
    if existing is not None:
        conflicting = [owner for owner in email_owners(email) if owner['kind'] in {'tutor', 'admin'}]
        if conflicting:
            raise SocialTokenError('Email này đang thuộc một loại tài khoản khác trong EduTutor.')
        # A verified Clerk session can recover a legacy local account with the
        # same email and bind the immutable Clerk subject. The old local
        # password is discarded (the owner can set a new one by email reset)
        # because the local sign-up never verified the address.
        if existing.oauth_uid and (existing.oauth_provider != 'clerk' or existing.oauth_uid != subject):
            raise SocialTokenError('Email này đã liên kết với tài khoản mạng xã hội khác.')
        _adopt_unverified_local_login(existing)
        existing.oauth_provider = 'clerk'
        existing.oauth_uid = subject
        if display_name:
            existing.display_name = display_name
        if avatar:
            existing.avatar = avatar
        try:
            existing.save()
        except NotUniqueError as error:
            raise SocialTokenError('Không thể liên kết tài khoản Clerk hiện có.') from error
        return existing, False

    try:
        assert_email_available(email)
    except ValueError as error:
        raise SocialTokenError(str(error)) from error
    username = unique_username(display_name or email.split('@', 1)[0])
    user = User(
        username=username,
        display_name=display_name.strip() or username,
        email=email,
        avatar=avatar.strip() or None,
        oauth_provider='clerk',
        oauth_uid=subject,
        email_verified=True, email_verified_at=datetime.now(timezone.utc),
        # A newly authenticated website account is only a ``User``.  Its
        # student profile is created when it actually starts a learning flow.
        account_type=None,
    )
    user.set_password(secrets.token_urlsafe(48))
    try:
        user.save()
    except NotUniqueError as error:
        raise SocialTokenError('Không thể đồng bộ tài khoản Clerk. Vui lòng thử lại.') from error
    return user, True


def _adopt_unverified_local_login(user):
    """Sever any password set before the email was proven to belong to the owner.

    Local sign-up does not verify the email and returns a session at once, so
    someone can register a victim's address first. When the real owner later
    signs in with a verified provider that account is linked to them; without
    this step the squatter's password and tokens would keep working.
    """
    now = datetime.now(timezone.utc)
    if user.email_verified_at is None:
        # Ownership was never proven for this local account: discard its
        # password and every token issued under it.
        user.set_password(secrets.token_urlsafe(48))
        user.token_version = (user.token_version or 1) + 1
        UserPasswordResetToken.objects(user=user, is_used=False).update(set__is_used=True, set__used_at=now)
    UserEmailVerificationToken.objects(user=user, is_used=False).update(set__is_used=True, set__used_at=now)
    # The provider has verified this address.
    user.email_verified = True
    user.email_verified_at = now


def _username_base(value):
    base = re.sub(r'[^A-Za-z0-9_]+', '_', value or '').strip('_').lower()
    return (base or 'user')[:50]


def unique_username(value):
    base = _username_base(value)
    candidate = base
    suffix = 2
    while User.objects(username=candidate).first() is not None:
        suffix_text = f'_{suffix}'
        candidate = f'{base[:50 - len(suffix_text)]}{suffix_text}'
        suffix += 1
    return candidate


def _ensure_student_profile(user, *, oauth_provider=None, oauth_uid=None):
    """Create or update a student profile only after a learning action."""
    email = (user.email or '').strip().lower()
    if not email:
        return None
    existing = Student.objects(email=email).first()
    if existing is not None:
        changed = False
        display_name = getattr(user, 'display_name', None) or user.username or email.split('@', 1)[0]
        if display_name and existing.name != display_name[:150]:
            existing.name = display_name[:150]
            changed = True
        if getattr(user, 'phone', None) and existing.phone != user.phone:
            existing.phone = user.phone
            changed = True
        if oauth_provider and oauth_uid and not existing.oauth_uid:
            existing.oauth_provider = oauth_provider
            existing.oauth_uid = oauth_uid
            changed = True
        if changed:
            try:
                existing.save()
            except NotUniqueError:
                pass
        return existing
    base = _username_base(getattr(user, 'display_name', '') or user.username or email.split('@', 1)[0])
    slug = base
    suffix = 2
    while Student.objects(slug=slug).first() is not None:
        suffix_text = f'-{suffix}'
        slug = f'{base[:180 - len(suffix_text)]}{suffix_text}'
        suffix += 1
    student = Student(
        slug=slug,
        name=(getattr(user, 'display_name', '') or user.username or email.split('@', 1)[0])[:150],
        email=email,
        phone=getattr(user, 'phone', None) or None,
        status='active',
        oauth_provider=oauth_provider,
        oauth_uid=oauth_uid,
    )
    student.set_password(secrets.token_urlsafe(32))
    try:
        student.save()
    except NotUniqueError:
        # A concurrent login may have created the profile already.
        return Student.objects(email=email).first()
    return student


def ensure_student_profile(user):
    """Promote one website ``User`` to an active learner exactly when needed.

    Registration and ordinary sign-in intentionally do not create a
    ``students`` record.  This function is called only by actions that need a
    learner (book a lesson, invite a tutor, or send a signed-in study request).
    It is idempotent so a repeated browser request cannot create duplicates.
    """
    if not isinstance(user, User):
        raise SocialTokenError('Chỉ tài khoản người dùng mới có thể gửi yêu cầu học.')
    student = _ensure_student_profile(
        user,
        oauth_provider=user.oauth_provider,
        oauth_uid=user.oauth_uid,
    )
    if student is None:
        raise SocialTokenError('Không thể tạo hồ sơ học viên cho tài khoản này.')
    if student.status != 'active':
        raise SocialTokenError('Tài khoản học viên đang bị khóa. Vui lòng liên hệ EduTutor.')
    if user.account_type != 'student':
        # ``account_type`` is retained for backward-compatible API payloads;
        # the Student document remains the source of truth for learner access.
        User.objects(id=user.id).update_one(set__account_type='student')
        user.account_type = 'student'
    return student


def _ensure_parent_profile(user):
    """Create/update the parent profile for an account registered as parent."""
    email = (user.email or '').strip().lower()
    if not email:
        return
    display_name = getattr(user, 'display_name', None) or user.username or email.split('@', 1)[0]
    existing = Parent.objects(email=email).first()
    if existing is not None:
        changed = False
        if display_name and existing.name != display_name[:150]:
            existing.name = display_name[:150]
            changed = True
        if getattr(user, 'avatar', None) and existing.avatar != user.avatar:
            existing.avatar = user.avatar
            changed = True
        if changed:
            try:
                existing.save()
            except NotUniqueError:
                pass
        return

    base = _username_base(display_name)
    slug = base
    suffix = 2
    while Parent.objects(slug=slug).first() is not None:
        suffix_text = f'-{suffix}'
        slug = f'{base[:180 - len(suffix_text)]}{suffix_text}'
        suffix += 1
    parent = Parent(
        slug=slug,
        name=display_name[:150],
        email=email,
        avatar=getattr(user, 'avatar', None) or None,
    )
    parent.set_password(secrets.token_urlsafe(32))
    try:
        parent.save()
    except NotUniqueError:
        return


def user_payload(user):
    return {
        'id': str(user.id),
        'username': user.username,
        'display_name': getattr(user, 'display_name', None) or user.username,
        'email': user.email,
        'phone': getattr(user, 'phone', None),
        'avatar': getattr(user, 'avatar', None),
        'oauth_provider': user.oauth_provider or 'local',
        'account_type': getattr(user, 'account_type', None),
        'created_at': user.created_at,
    }


def token_pair_for(user):
    now = datetime.now(timezone.utc)
    access_expires = now + timedelta(minutes=settings.API_JWT_ACCESS_TTL_MINUTES)
    refresh_expires = now + timedelta(days=settings.API_JWT_REFRESH_TTL_DAYS)
    common = {
        'sub': str(user.id), 'email': user.email, 'iss': 'edututor-api', 'iat': now,
        'ver': user.token_version or 1,
    }
    access = jwt.encode({**common, 'token_type': 'access', 'exp': access_expires}, settings.SECRET_KEY, algorithm='HS256')
    refresh = jwt.encode({**common, 'token_type': 'refresh', 'exp': refresh_expires}, settings.SECRET_KEY, algorithm='HS256')
    return {
        'access': access,
        'refresh': refresh,
        'token_type': 'Bearer',
        'expires_in': int((access_expires - now).total_seconds()),
        'user': user_payload(user),
    }


def admin_token_pair(admin):
    """Issue a public-site API session for an Admin authenticated by Clerk."""
    now = datetime.now(timezone.utc)
    access_expires = now + timedelta(minutes=settings.API_JWT_ACCESS_TTL_MINUTES)
    refresh_expires = now + timedelta(days=settings.API_JWT_REFRESH_TTL_DAYS)
    common = {
        'sub': str(admin.id), 'email': admin.email, 'actor': 'admin',
        'iss': 'edututor-api', 'iat': now, 'ver': admin.session_version or 1,
    }
    access = jwt.encode({**common, 'token_type': 'access', 'exp': access_expires}, settings.SECRET_KEY, algorithm='HS256')
    refresh = jwt.encode({**common, 'token_type': 'refresh', 'exp': refresh_expires}, settings.SECRET_KEY, algorithm='HS256')
    return {
        'access': access, 'refresh': refresh, 'token_type': 'Bearer',
        'expires_in': int((access_expires - now).total_seconds()),
        'actor_type': 'admin',
        'account': {
            'id': int(admin.id), 'name': admin.name, 'email': admin.email,
            'avatar': admin.profile_image_url or None, 'role': admin.role,
            'status': admin.status,
        },
    }


def refresh_token_pair(refresh_token):
    try:
        payload = jwt.decode(refresh_token, settings.SECRET_KEY, algorithms=['HS256'], issuer='edututor-api',
                             options={'require': ['exp', 'iat', 'sub']})
    except jwt.ExpiredSignatureError as error:
        raise SocialTokenError('Refresh token đã hết hạn.') from error
    except jwt.PyJWTError as error:
        raise SocialTokenError('Refresh token không hợp lệ.') from error
    if payload.get('token_type') != 'refresh':
        raise SocialTokenError('Refresh token không hợp lệ.')
    if payload.get('actor') == 'admin':
        try:
            admin_id = int(payload.get('sub', ''))
        except (TypeError, ValueError) as error:
            raise SocialTokenError('Refresh token không hợp lệ.') from error
        admin = Admin.objects(id=admin_id, status=Admin.STATUS_ACTIVE).first()
        if admin is None or payload.get('ver', 1) != (admin.session_version or 1):
            raise SocialTokenError('Phiên quản trị viên không còn hiệu lực.')
        return admin_token_pair(admin)
    if not ObjectId.is_valid(payload.get('sub', '')):
        raise SocialTokenError('Refresh token không hợp lệ.')
    user = User.objects(id=payload['sub']).first()
    if user is None:
        raise SocialTokenError('Tài khoản không còn tồn tại.')
    if payload.get('ver', 1) != (user.token_version or 1):
        raise SocialTokenError('Phiên đăng nhập không còn hiệu lực.')
    return token_pair_for(user)


def _send_password_reset_email(*, account, token_model, ref_field, greeting_name):
    """Shared by User and Tutor: create and email a single-use five-minute link."""
    now = datetime.now(timezone.utc)
    account_model = type(account)
    # Atomic, shared across workers: concurrent requests cannot all pass a
    # read-then-write cooldown, even when Redis is unavailable.
    reserved = account_model.objects(
        Q(password_reset_after=None) | Q(password_reset_after__lte=now), id=account.id,
    ).modify(set__password_reset_after=now + timedelta(seconds=settings.PASSWORD_RESET_RESEND_SECONDS))
    if reserved is None:
        return False
    sent_last_hour = token_model.objects(
        **{ref_field: account}, created_at__gt=now - timedelta(hours=1),
    ).count()
    if sent_last_hour >= settings.PASSWORD_RESET_EMAILS_PER_HOUR:
        return False

    raw_token = secrets.token_urlsafe(32)
    reset_token = token_model(**{
        ref_field: account,
        'token_version': account.token_version or 1,
        'token_digest': _reset_token_digest(raw_token),
        'expires_at': now + timedelta(seconds=settings.PASSWORD_RESET_TOKEN_TTL_SECONDS),
    }).save()
    reset_url = f'{settings.FRONTEND_URL}/reset-password?token={raw_token}'
    try:
        sent = send_mail(
            subject='Đặt lại mật khẩu EduTutor',
            message=(
                f'Xin chào {greeting_name},\n\n'
                'Nhấn vào liên kết dưới đây để đặt mật khẩu mới:\n'
                f'{reset_url}\n\n'
                'Liên kết chỉ có hiệu lực trong 5 phút và chỉ sử dụng được một lần.\n'
                'Nếu bạn không yêu cầu đổi mật khẩu, hãy bỏ qua email này.'
            ),
            from_email=settings.DEFAULT_FROM_EMAIL,
            recipient_list=[account.email],
            fail_silently=False,
            connection=get_connection(timeout=min(settings.EMAIL_TIMEOUT, 8)),
        )
        if sent != 1:
            raise RuntimeError('Email backend did not accept the reset email.')
    except Exception:
        # Keep the attempt for the hourly quota. Never invalidate a previously
        # delivered link just because this email failed to send.
        reset_token.update(set__is_used=True, set__used_at=now)
        raise
    token_model.objects(**{ref_field: account}, is_used=False, id__ne=reset_token.id).update(
        set__is_used=True, set__used_at=now,
    )
    return True


def request_user_password_reset(email):
    """Email a single-use five-minute reset link without exposing which accounts exist.

    Checks the User collection (students/parents) first, then Tutor, since both
    share one public forgot-password form and endpoint.
    """
    email = email.strip().lower()
    user = User.objects(email=email).first()
    if user is not None:
        return _send_password_reset_email(
            account=user, token_model=UserPasswordResetToken, ref_field='user',
            greeting_name=user.username,
        )
    tutor = Tutor.objects(email=email).first()
    if tutor is not None:
        return _send_password_reset_email(
            account=tutor, token_model=TutorPasswordResetToken, ref_field='tutor',
            greeting_name=tutor.name,
        )
    return False


def reset_user_password(*, raw_token, new_password):
    """Atomically claim a reset token, change bcrypt password, and revoke old JWTs.

    The link is shared between User and Tutor accounts: whichever collection
    holds a live token for this digest owns the reset.
    """
    now = datetime.now(timezone.utc)
    digest = _reset_token_digest(raw_token)
    available_token = UserPasswordResetToken.objects(
        token_digest=digest, is_used=False, expires_at__gt=now,
    ).first()
    if available_token is not None:
        return _finish_user_password_reset(available_token, new_password, now)
    available_token = TutorPasswordResetToken.objects(
        token_digest=digest, is_used=False, expires_at__gt=now,
    ).first()
    if available_token is not None:
        return _finish_tutor_password_reset(available_token, new_password, now)
    raise PasswordResetTokenError('Liên kết không hợp lệ, đã hết hạn hoặc đã được sử dụng.')


def _finish_user_password_reset(available_token, new_password, now):
    user = available_token.user
    if user.check_password(new_password):
        raise PasswordResetTokenError('Mật khẩu mới phải khác mật khẩu hiện tại.')
    expected_version = available_token.token_version or 1
    if expected_version != (user.token_version or 1):
        raise PasswordResetTokenError('Liên kết không còn hiệu lực. Vui lòng yêu cầu liên kết mới.')
    user.set_password(new_password)
    reset_token = UserPasswordResetToken.objects(
        id=available_token.id, is_used=False, expires_at__gt=now,
    ).modify(new=True, set__is_used=True, set__used_at=now)
    if reset_token is None:
        raise PasswordResetTokenError('Liên kết không hợp lệ, đã hết hạn hoặc đã được sử dụng.')
    version_query = Q(token_version=expected_version)
    if expected_version == 1:
        version_query |= Q(token_version__exists=False)
    updated = User.objects(version_query, id=user.id).update_one(
        set__password_hash=user.password_hash, set__token_version=expected_version + 1,
        set__email_verified=True, set__email_verified_at=now,
    )
    if not updated:
        raise PasswordResetTokenError('Mật khẩu vừa được thay đổi. Vui lòng yêu cầu liên kết mới.')
    user.token_version = expected_version + 1
    UserPasswordResetToken.objects(user=user, is_used=False).update(
        set__is_used=True, set__used_at=now,
    )
    return user


def _finish_tutor_password_reset(available_token, new_password, now):
    tutor = available_token.tutor
    if tutor.check_password(new_password):
        raise PasswordResetTokenError('Mật khẩu mới phải khác mật khẩu hiện tại.')
    expected_version = available_token.token_version or 1
    if expected_version != (tutor.token_version or 1):
        raise PasswordResetTokenError('Liên kết không còn hiệu lực. Vui lòng yêu cầu liên kết mới.')
    tutor.set_password(new_password)
    reset_token = TutorPasswordResetToken.objects(
        id=available_token.id, is_used=False, expires_at__gt=now,
    ).modify(new=True, set__is_used=True, set__used_at=now)
    if reset_token is None:
        raise PasswordResetTokenError('Liên kết không hợp lệ, đã hết hạn hoặc đã được sử dụng.')
    version_query = Q(token_version=expected_version)
    if expected_version == 1:
        version_query |= Q(token_version__exists=False)
    updated = Tutor.objects(version_query, id=tutor.id).update_one(
        set__password_hash=tutor.password_hash, set__token_version=expected_version + 1,
        set__must_change_password=False,
    )
    if not updated:
        raise PasswordResetTokenError('Mật khẩu vừa được thay đổi. Vui lòng yêu cầu liên kết mới.')
    tutor.token_version = expected_version + 1
    TutorPasswordResetToken.objects(tutor=tutor, is_used=False).update(
        set__is_used=True, set__used_at=now,
    )
    return tutor


def request_email_verification(user):
    """Email a single-use link proving the address belongs to the registrant.

    Returns False when throttled or the account is already verified; raises if
    the email cannot be sent so the caller can tell the user to retry.
    """
    if user.email_verified is not False:
        return False
    now = datetime.now(timezone.utc)
    # Atomic cooldown shared by every worker.
    reserved = User.objects(
        Q(verification_resend_after=None) | Q(verification_resend_after__lte=now), id=user.id,
    ).modify(set__verification_resend_after=now + timedelta(seconds=settings.EMAIL_VERIFICATION_RESEND_SECONDS))
    if reserved is None:
        return False
    sent_last_hour = UserEmailVerificationToken.objects(
        user=user, created_at__gt=now - timedelta(hours=1),
    ).count()
    if sent_last_hour >= settings.EMAIL_VERIFICATION_EMAILS_PER_HOUR:
        return False

    raw_token = secrets.token_urlsafe(32)
    token = UserEmailVerificationToken(
        user=user, token_digest=_verification_token_digest(raw_token),
        expires_at=now + timedelta(seconds=settings.EMAIL_VERIFICATION_TOKEN_TTL_SECONDS),
    ).save()
    link = f'{settings.FRONTEND_URL}/verify-email?token={raw_token}'
    try:
        sent = send_mail(
            subject='Xác minh email tài khoản EduTutor',
            message=(
                f'Xin chào {user.display_name or user.username},\n\n'
                'Ai đó (có thể là bạn) vừa đăng ký tài khoản EduTutor bằng địa chỉ email này.\n'
                'Nếu là bạn, nhấn vào liên kết dưới đây để xác minh email và kích hoạt tài khoản:\n'
                f'{link}\n\n'
                'Liên kết có hiệu lực trong 24 giờ và chỉ dùng được một lần.\n'
                'Nếu bạn KHÔNG đăng ký, đừng nhấn vào liên kết; tài khoản sẽ không thể đăng nhập khi chưa được xác minh.'
            ),
            from_email=settings.DEFAULT_FROM_EMAIL,
            recipient_list=[user.email],
            fail_silently=False,
            connection=get_connection(timeout=min(settings.EMAIL_TIMEOUT, 8)),
        )
        if sent != 1:
            raise RuntimeError('Email backend did not accept the verification email.')
    except Exception:
        token.update(set__is_used=True, set__used_at=now)
        raise
    return True


def verify_email_token(raw_token):
    """Atomically consume a verification link and mark the email verified."""
    now = datetime.now(timezone.utc)
    claimed = UserEmailVerificationToken.objects(
        token_digest=_verification_token_digest(raw_token), is_used=False, expires_at__gt=now,
    ).modify(new=True, set__is_used=True, set__used_at=now)
    if claimed is None:
        raise EmailVerificationError('Liên kết xác minh không hợp lệ, đã hết hạn hoặc đã được sử dụng.')
    user = claimed.user
    User.objects(id=user.id).update_one(set__email_verified=True, set__email_verified_at=now)
    UserEmailVerificationToken.objects(user=user, is_used=False).update(set__is_used=True, set__used_at=now)
    user.reload()
    return user


def register_user(*, username, email, password, account_type=None, display_name=''):
    email = email.strip().lower()
    try:
        assert_email_available(email)
    except ValueError as error:
        raise SocialTokenError(str(error)) from error
    # The public form derives this value from the display name. Two different
    # people can share a name, so allocate a suffix instead of rejecting a
    # perfectly new email as "already used".
    username = unique_username(username)
    user = User(
        username=username,
        display_name=(display_name or username).strip(),
        email=email,
        oauth_provider='local',
        # Not usable until the owner proves the address (see
        # ``request_email_verification``); prevents pre-registering someone
        # else's email and then holding a working login for it.
        email_verified=False,
        # A sign-up creates only a website User.  Do not make the person a
        # student/parent until they use a learning feature.
        account_type=None,
    )
    user.set_password(password)
    try:
        user.save()
    except NotUniqueError as error:
        raise SocialTokenError('Email hoặc username này đã được sử dụng.') from error
    return user


def login_user(*, email, password):
    user = User.objects(email=email.strip().lower()).first()
    if user is None or not user.check_password(password):
        raise SocialTokenError('Email hoặc mật khẩu không chính xác.')
    if user.email_verified is False:
        raise EmailNotVerifiedError('Email chưa được xác minh. Hãy mở liên kết trong email đăng ký, hoặc gửi lại email xác minh.')
    return user


def social_login(*, provider, identity, requested_username=''):
    uid = identity['uid']
    email = identity['email']
    user = User.objects(oauth_provider=provider, oauth_uid=uid).first()
    if user is not None:
        return user, False

    # A verified provider email may be linked to an existing local account.
    # This avoids duplicate accounts while never trusting a UID sent by client.
    user = User.objects(email=email).first()
    if user is not None:
        conflicting = [owner for owner in email_owners(email) if owner['kind'] in {'tutor', 'admin'}]
        if conflicting:
            raise SocialTokenError('Email này đang thuộc một loại tài khoản khác trong EduTutor.')
        if user.oauth_uid and (user.oauth_provider != provider or user.oauth_uid != uid):
            raise SocialTokenError('Email này đã liên kết với tài khoản mạng xã hội khác.')
        _adopt_unverified_local_login(user)
        user.oauth_provider = provider
        user.oauth_uid = uid
        if not user.display_name and identity.get('name'):
            user.display_name = identity['name']
        user.save()
        return user, False

    try:
        assert_email_available(email)
    except ValueError as error:
        raise SocialTokenError(str(error)) from error
    username = unique_username(requested_username or identity.get('name') or email.split('@', 1)[0])
    user = User(
        username=username, display_name=identity.get('name') or username,
        email=email, oauth_provider=provider, oauth_uid=uid,
        account_type=None,
        email_verified=True, email_verified_at=datetime.now(timezone.utc),
    )
    # Password is intentionally random: social accounts can only sign in with
    # the verified provider until a password-reset flow is explicitly added.
    user.set_password(secrets.token_urlsafe(48))
    try:
        user.save()
    except NotUniqueError as error:
        raise SocialTokenError('Không thể tạo tài khoản. Vui lòng thử lại.') from error
    return user, True
