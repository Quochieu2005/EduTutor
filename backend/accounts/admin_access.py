"""Permission gate for sensitive admin actions.

Super Admin always passes. A regular Admin needs the permission string in
``Admin.permissions`` (see ``Admin.has_permission``).
"""

from functools import wraps

from django.contrib import messages
from django.http import JsonResponse
from django.shortcuts import redirect


def require_admin_permission(permission):
    def decorator(view):
        @wraps(view)
        def wrapped(request, *args, **kwargs):
            admin = getattr(request, 'admin_account', None)
            if admin is not None and admin.has_permission(permission):
                return view(request, *args, **kwargs)
            message = f'Bạn chưa được cấp quyền "{permission}" cho thao tác này.'
            wants_json = (
                request.headers.get('X-Requested-With') == 'XMLHttpRequest'
                or 'json' in (request.content_type or '')
                or 'json' in request.headers.get('Accept', '')
            )
            if wants_json:
                return JsonResponse({'ok': False, 'message': message}, status=403)
            messages.error(request, message)
            return redirect('dashboard-slash')
        return wrapped
    return decorator
