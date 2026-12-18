"""Permission gate for sensitive admin actions.

Super Admin always passes. A regular Admin needs the permission string in
``Admin.permissions`` (see ``Admin.has_permission``).
"""

from functools import wraps
from urllib.parse import urlparse

# Every permission a regular Admin can be granted. Super Admin has them all.
ADMIN_PERMISSIONS = {
    'students.manage': 'Xem, sửa, khóa học viên',
    'tutors.manage': 'Xem, tạo, sửa, khóa gia sư; duyệt môn dạy',
    'tutors.credentials': 'Cấp lại mật khẩu gia sư',
    'subjects.manage': 'Quản lý môn học',
    'blog.manage': 'Quản lý blog và danh mục',
    'slides.manage': 'Quản lý slide / banner',
    'notifications.manage': 'Soạn và gửi thông báo hệ thống',
    'schedules.manage': 'Tạo, sửa lịch học',
    'requests.manage': 'Quản lý yêu cầu tìm gia sư',
    'recruitment.manage': 'Tin tuyển dụng, hồ sơ ứng viên và tài liệu của họ',
    'feedback.manage': 'Liên hệ, đánh giá và khiếu nại',
    'payments.manage': 'Hóa đơn, xác nhận thanh toán và chi trả',
    'users.delete': 'Xem và xóa tài khoản website',
}

# Opening a section takes the same permission as changing it: the pages list
# names, e-mails and phone numbers. Sections not listed are open to every admin.
SECTION_PERMISSIONS = {
    'students': 'students.manage',
    'users': 'users.delete',
    'tutors': 'tutors.manage',
    'tutor-subject-requests': 'tutors.manage',
    'tutor-jobs': 'recruitment.manage',
    'tutor-candidates': 'recruitment.manage',
    'tutor-approvals': 'recruitment.manage',
    'tutor-interviews': 'recruitment.manage',
    'tutor-trials': 'recruitment.manage',
    'tutor-onboarding': 'recruitment.manage',
    'tutor-requests': 'requests.manage',
    'schedules': 'schedules.manage',
    'classes': 'schedules.manage',
    'payments': 'payments.manage',
    'contacts': 'feedback.manage',
    'reviews-complaints': 'feedback.manage',
    'chats': 'feedback.manage',
    'blog': 'blog.manage',
    'slides': 'slides.manage',
    'subjects': 'subjects.manage',
    'notifications': 'notifications.manage',
}


def is_unrestricted(admin):
    """Super Admin, or an account from before permissions existed."""
    return admin.role == admin.ROLE_SUPER_ADMIN or admin.permissions is None


def can_view(admin, section):
    if section == 'activity-logs':
        return is_unrestricted(admin)
    permission = SECTION_PERMISSIONS.get(section)
    return permission is None or admin.has_permission(permission)


def section_of(url):
    """'/admin/management/payments/?x' -> 'payments'; '/admin/chats/' -> 'chats'."""
    parts = urlparse(url or '').path.strip('/').split('/')[1:]
    if parts[:1] == ['management']:
        parts = parts[1:]
    return parts[0] if parts else 'notifications'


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


def client_ip_diagnostics(request):
    """Super Admin only: show what the proxy chain really delivers.

    Used once to pick ``TRUSTED_PROXY_COUNT``. Open it from a browser while
    signed in as Super Admin; compare ``x_forwarded_for`` with your own public
    IP (the entry equal to it, counted from the right, is the number of
    trusted proxies to configure).
    """
    from django.conf import settings
    from django.http import JsonResponse

    from .documents import Admin
    from .session import client_ip

    admin = getattr(request, 'admin_account', None)
    if admin is None or admin.role != Admin.ROLE_SUPER_ADMIN:
        return JsonResponse({'detail': 'Chỉ Super Admin được xem trang này.'}, status=403)
    return JsonResponse({
        'remote_addr': request.META.get('REMOTE_ADDR', ''),
        'x_forwarded_for': request.META.get('HTTP_X_FORWARDED_FOR', ''),
        'cf_connecting_ip': request.META.get('HTTP_CF_CONNECTING_IP', ''),
        'trusted_proxy_count_setting': getattr(settings, 'TRUSTED_PROXY_COUNT', 0),
        'client_ip_used_by_app': client_ip(request),
    }, json_dumps_params={'indent': 2})
