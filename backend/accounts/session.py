"""Helpers for the admin authentication session."""

from time import time

from django.conf import settings


def admin_session_is_valid(session):
    """Return whether an admin session is within its absolute lifetime."""
    logged_in_at = session.get('admin_logged_in_at')
    if isinstance(logged_in_at, bool) or not isinstance(logged_in_at, (int, float)):
        return False

    elapsed_seconds = time() - logged_in_at
    return 0 <= elapsed_seconds < settings.ADMIN_SESSION_MAX_AGE


def clear_admin_session(session):
    """Remove only the values used to authenticate an admin."""
    session.pop('admin_id', None)
    session.pop('admin_session_version', None)
    session.pop('admin_logged_in_at', None)


def client_ip(request):
    """Return the caller's IP address.

    Behind Render's proxy ``REMOTE_ADDR`` is the proxy itself. Render appends
    the real peer to ``X-Forwarded-For``, so only the right-most entry is
    trusted (earlier entries can be forged by the client). Outside production
    the header is ignored.
    """
    if settings.DEBUG:
        return request.META.get('REMOTE_ADDR', '')
    forwarded = [part.strip() for part in request.META.get('HTTP_X_FORWARDED_FOR', '').split(',') if part.strip()]
    if forwarded:
        hops = getattr(settings, 'TRUSTED_PROXY_COUNT', 0) or 1
        return forwarded[-min(hops, len(forwarded))]
    return request.META.get('REMOTE_ADDR', '')
