"""Throttles keyed by account/e-mail instead of the client IP.

DRF identifies a caller by the whole ``X-Forwarded-For`` header when
``NUM_PROXIES`` is unset, so a client can obtain a fresh IP bucket on every
request by sending a different header. These throttles key on the targeted
e-mail address or authenticated user, which the caller cannot rotate for free.
"""

import hashlib

from rest_framework.throttling import SimpleRateThrottle

SAFE_METHODS = ('GET', 'HEAD', 'OPTIONS')


class _UnsafeMethodThrottle(SimpleRateThrottle):
    def allow_request(self, request, view):
        # Reads (often cached) must never consume a write budget.
        if request.method in SAFE_METHODS:
            return True
        return super().allow_request(request, view)


class EmailKeyedThrottle(_UnsafeMethodThrottle):
    """Limit attempts against one e-mail address, whatever IP they come from."""

    def get_cache_key(self, request, view):
        data = getattr(request, 'data', None)
        email = data.get('email') if hasattr(data, 'get') else None
        if not isinstance(email, str) or not email.strip():
            return None  # Nothing to key on; other throttles still apply.
        digest = hashlib.sha256(email.strip().lower().encode()).hexdigest()
        return self.cache_format % {'scope': self.scope, 'ident': digest}


class UserKeyedThrottle(_UnsafeMethodThrottle):
    """Limit writes by the authenticated account."""

    def get_cache_key(self, request, view):
        user = getattr(request, 'user', None)
        ident = getattr(user, 'pk', None)
        if ident is None:
            return None
        actor = type(getattr(user, 'user', None) or getattr(user, 'tutor', None)).__name__
        return self.cache_format % {'scope': self.scope, 'ident': f'{actor}:{ident}'}


class LoginEmailThrottle(EmailKeyedThrottle):
    scope = 'login_email'
    rate = '10/minute'


class TutorLoginEmailThrottle(EmailKeyedThrottle):
    scope = 'tutor_login_email'
    rate = '10/minute'


class ContactEmailThrottle(EmailKeyedThrottle):
    scope = 'contact_email'
    rate = '5/hour'


class TutorApplicationEmailThrottle(EmailKeyedThrottle):
    scope = 'tutor_application_email'
    rate = '3/day'


class RegisterEmailThrottle(EmailKeyedThrottle):
    scope = 'register_email'
    rate = '3/hour'


class VerificationEmailThrottle(EmailKeyedThrottle):
    scope = 'verification_email'
    rate = '5/hour'


class TutorQuestionThrottle(UserKeyedThrottle):
    scope = 'tutor_question'
    rate = '10/hour'


class ComplaintThrottle(UserKeyedThrottle):
    scope = 'complaint'
    rate = '10/day'


class TutorInvitationThrottle(UserKeyedThrottle):
    scope = 'tutor_invitation'
    rate = '20/hour'
