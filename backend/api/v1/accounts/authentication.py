"""JWT authentication for MongoEngine ``accounts.User`` documents."""

from dataclasses import dataclass

import jwt
from bson import ObjectId
from django.conf import settings
from rest_framework import authentication, exceptions
from drf_spectacular.extensions import OpenApiAuthenticationExtension

from accounts.documents import Admin, User
from tutors.documents import Tutor


@dataclass
class MongoUserPrincipal:
    """Small authenticated-user adapter required by Django REST Framework."""

    user: User

    @property
    def is_authenticated(self):
        return True

    @property
    def id(self):
        return str(self.user.id)

    @property
    def pk(self):
        """DRF throttles identify authenticated callers through ``user.pk``."""
        return self.id


def decode_access_token(request):
    """Return the payload of the request's access JWT, or None without a header.

    Shared by every authentication class so the checks cannot drift apart.
    """
    header = authentication.get_authorization_header(request).split()
    if not header:
        return None
    if len(header) != 2 or header[0].lower() != b'bearer':
        raise exceptions.AuthenticationFailed('Authorization phải có dạng Bearer <access_token>.')
    try:
        payload = jwt.decode(
            header[1], settings.SECRET_KEY, algorithms=['HS256'], issuer='edututor-api',
            options={'require': ['exp', 'iat', 'sub']},
        )
    except jwt.ExpiredSignatureError as error:
        raise exceptions.AuthenticationFailed('Access token đã hết hạn.') from error
    except jwt.PyJWTError as error:
        raise exceptions.AuthenticationFailed('Access token không hợp lệ.') from error
    if payload.get('token_type') != 'access':
        raise exceptions.AuthenticationFailed('Access token không hợp lệ.')
    return payload


# Calls a tutor may still make while holding an admin-issued temporary password.
_PASSWORD_CHANGE_ANY_METHOD = ('/api/v1/tutors/auth/change-password/', '/api/v1/accounts/logout/')
_PASSWORD_CHANGE_READ_ONLY = ('/api/v1/tutors/auth/me/', '/api/v1/tutors/auth/profile/')


def require_password_change_done(request, tutor):
    """Block everything except changing the password while a temporary one is in use.

    Admin-created tutors receive a password by email and the mail promises that
    the system will ask them to replace it; without this check that password
    stayed valid indefinitely. Accounts that sign in through a provider have no
    password to replace and are exempt.
    """
    if not tutor.must_change_password or tutor.oauth_uid or not tutor.password_hash:
        return
    path = request.path
    if path in _PASSWORD_CHANGE_ANY_METHOD:
        return
    if request.method in ('GET', 'HEAD') and path in _PASSWORD_CHANGE_READ_ONLY:
        return
    raise exceptions.PermissionDenied({
        'detail': 'Bạn đang dùng mật khẩu tạm thời. Hãy đổi mật khẩu trước khi tiếp tục.',
        'code': 'password_change_required',
    })


def active_tutor_for_payload(payload):
    """Load the tutor named by a verified token, enforcing status and version."""
    try:
        tutor_id = int(payload.get('sub', ''))
    except (TypeError, ValueError) as error:
        raise exceptions.AuthenticationFailed('Access token gia sư không hợp lệ.') from error
    tutor = Tutor.objects(id=tutor_id).first()
    if tutor is None:
        raise exceptions.AuthenticationFailed('Tài khoản gia sư không còn tồn tại.')
    if not tutor.can_sign_in():
        raise exceptions.AuthenticationFailed(
            'Tài khoản dạy thử đã hết hạn.' if tutor.is_trial else 'Tài khoản gia sư đã bị vô hiệu hóa.'
        )
    if payload.get('ver', 1) != (tutor.token_version or 1):
        raise exceptions.AuthenticationFailed('Phiên đăng nhập không còn hiệu lực.')
    return tutor


class MongoJWTAuthentication(authentication.BaseAuthentication):
    keyword = 'Bearer'

    def authenticate(self, request):
        payload = decode_access_token(request)
        if payload is None:
            return None

        if payload.get('actor') == 'admin':
            try:
                admin_id = int(payload.get('sub', ''))
            except (TypeError, ValueError) as error:
                raise exceptions.AuthenticationFailed('Access token không hợp lệ.') from error
            admin = Admin.objects(id=admin_id, status=Admin.STATUS_ACTIVE).first()
            if admin is None:
                raise exceptions.AuthenticationFailed('Tài khoản quản trị viên không còn hoạt động.')
            if payload.get('ver', 1) != (admin.session_version or 1):
                raise exceptions.AuthenticationFailed('Phiên đăng nhập không còn hiệu lực.')
            return MongoUserPrincipal(admin), payload

        # The lessons workflow is shared by students and tutors. Unified
        # login issues tutor tokens whose subject is the numeric tutor id,
        # so accept that actor here instead of treating it as a User ObjectId.
        if payload.get('actor') == 'tutor':
            tutor = active_tutor_for_payload(payload)
            require_password_change_done(request, tutor)
            return MongoUserPrincipal(tutor), payload

        if not ObjectId.is_valid(payload.get('sub', '')):
            raise exceptions.AuthenticationFailed('Access token không hợp lệ.')

        user = User.objects(id=payload['sub']).first()
        if user is None:
            raise exceptions.AuthenticationFailed('Tài khoản không còn tồn tại.')
        if payload.get('ver', 1) != (user.token_version or 1):
            raise exceptions.AuthenticationFailed('Phiên đăng nhập không còn hiệu lực.')
        return MongoUserPrincipal(user), payload

    def authenticate_header(self, request):
        return self.keyword


class MongoJWTAuthenticationScheme(OpenApiAuthenticationExtension):
    """Expose the MongoDB user JWT in Swagger's Authorize dialog."""

    target_class = 'api.v1.accounts.authentication.MongoJWTAuthentication'
    name = 'MongoUserBearerAuth'

    def get_security_definition(self, auto_schema):
        return {
            'type': 'http',
            'scheme': 'bearer',
            'bearerFormat': 'JWT',
            'description': 'Dán access token trả về từ API đăng nhập.',
        }
