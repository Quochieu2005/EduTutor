import json
import logging
import html as html_module
from io import BytesIO
import mimetypes
import re
import secrets
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import PurePosixPath
from urllib.parse import urlparse
from urllib.request import Request as UrlRequest
from urllib.request import urlopen
from zoneinfo import ZoneInfo

from django.conf import settings
from django.core.cache import cache
from django.contrib import messages
from django.core.mail import EmailMessage, get_connection, send_mail
from django.http import HttpResponse, JsonResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.dateparse import parse_datetime
from django.utils.crypto import salted_hmac
from django.utils.text import slugify
from mongoengine import DoesNotExist, NotUniqueError, ValidationError
from mongoengine.connection import ConnectionFailure
from pymongo.errors import PyMongoError

from core.validation import MAX_EXPERIENCE_YEARS, error_text, is_valid_phone
from accounts.admin_access import ADMIN_PERMISSIONS, can_view, is_unrestricted
from core.background import run_in_background
from accounts.documents import Admin, AuthToken, Parent, Student, User, UserPasswordResetToken
from accounts.email_registry import assert_email_available
from accounts.cloudinary_media import (
    application_document_fetch_url, delete_asset, delete_tutor_application_documents,
    upload_admin_avatar, upload_banner_image,
    upload_blog_thumbnail,
    upload_tutor_avatar,
)
from accounts.passwords import check_bcrypt_password
from accounts.session import admin_session_is_valid, clear_admin_session, client_ip
from core.documents import (
    AuditLog, Banner, BlogCategory, BlogPost, Complaint, Contact, NotificationDelivery, Payment, SystemNotification,
)
from core.admin_audit import activity_logs, record_admin_activity
from core.admin_query_stats import reference_counts
from core.admin_classes import classes_page_config
from core.account_lifecycle import delete_tutor_cascade, has_money_history, revoke_auth_tokens
from core.admin_students import (
    student_delete,
    student_edit,
    student_page,
    student_toggle_status,
)
from core.admin_notifications import (
    notification_create,
    notification_delete,
    notification_edit,
    notification_page_config,
)
from core.admin_header_notifications import mark_admin_notifications_read
from core.admin_reviews_complaints import (
    COMPLAINT_STATUS_LABELS,
    QUESTION_STATUS_LABELS,
    REVIEW_STATUS_LABELS,
    review_complaint_update,
    reviews_complaints_page_config,
)
from core.admin_payments import (
    payment_generate,
    payment_mark_paid,
    payment_mark_tutor_paid,
    payment_page_config,
)
from core.admin_subjects import (
    subject_create,
    subject_delete,
    subject_edit,
    subject_is_active,
    subject_page_config,
    subject_toggle_status,
)
from core.admin_schedules import (
    LESSON_STATUS_LABELS,
    MODE_LABELS,
    PAYMENT_STATUS_LABELS,
    schedule_cancel,
    schedule_create,
    schedule_delete,
    schedule_edit,
    schedule_form_choices,
    schedule_page_config,
)
from core.admin_tutor_requests import (
    REQUEST_STATUS_LABELS,
    tutor_request_create,
    tutor_request_delete,
    tutor_request_edit,
    tutor_request_form_choices,
    tutor_request_page_config,
)
from lessons.documents import LearningRequest, Lesson
from tutors.documents import (
    JobApplication, JobPosting, Province, Subject, Tutor, TutorApplication, TutorSubject,
    TutorAvailability, TutorSubjectChangeRequest, TutorTeachingArea, Ward,
)


logger = logging.getLogger(__name__)
VIETNAM_TIME_ZONE = ZoneInfo('Asia/Ho_Chi_Minh')

ADMIN_RESET_OTP_TTL_MINUTES = 2
ADMIN_RESET_OTP_MAX_ATTEMPTS = 5


def _admin_reset_otp_digest(raw_otp):
    """Return a server-keyed representation of a six-digit Admin OTP.

    The database must never contain a usable OTP. ``salted_hmac`` uses Django's
    SECRET_KEY, so a database dump cannot be brute-forced offline.
    """
    return salted_hmac('edututor.admin-password-reset', raw_otp).hexdigest()


def _admin_reset_rate_key(request, email):
    address = client_ip(request)
    return 'admin-password-reset-rate:' + salted_hmac(
        'edututor.admin-password-reset-rate', f'{email}|{address}',
    ).hexdigest()


ADMIN_LOGIN_MAX_FAILURES = 5
ADMIN_LOGIN_LOCK_SECONDS = 15 * 60
# A valid bcrypt hash used only to keep unknown-email logins as slow as real ones.
_ADMIN_DUMMY_HASH = '$2b$12$aPbQIwN/OjUqes3BN7ztSedWYYSGYjLqNBmmTX0WtqgncSZ4i7XxG'


def _admin_login_keys(request, email):
    address = client_ip(request)
    return [
        'admin-login-fail:' + salted_hmac('edututor.admin-login', f'email|{email}').hexdigest(),
        'admin-login-fail:' + salted_hmac('edututor.admin-login', f'ip|{address}').hexdigest(),
    ]


# The IP bucket is looser: behind a shared proxy many people can share an
# address, so it must never lock everyone out after a handful of failures.
ADMIN_LOGIN_MAX_FAILURES_PER_IP = 30


def _admin_login_locked(keys):
    email_key, ip_key = keys
    return (
        (cache.get(email_key) or 0) >= ADMIN_LOGIN_MAX_FAILURES
        or (cache.get(ip_key) or 0) >= ADMIN_LOGIN_MAX_FAILURES_PER_IP
    )


def _admin_login_record_failure(keys):
    for key in keys:
        cache.add(key, 0, ADMIN_LOGIN_LOCK_SECONDS)
        try:
            cache.incr(key)
        except ValueError:
            cache.set(key, 1, ADMIN_LOGIN_LOCK_SECONDS)


MANAGEMENT_PAGES = {
    'slides': {
        'title': 'Quản lý Slides', 'group': 'Nội dung', 'singular': 'slide',
        'description': 'Quản lý banner và nội dung trình chiếu trên trang chủ.',
        'columns': [('title', 'Tiêu đề'), ('position', 'Vị trí'), ('link', 'Liên kết'), ('status', 'Trạng thái')],
        'statuses': ['Published', 'Draft', 'Inactive'],
        'rows': [
            ('Khám phá gia sư phù hợp', 'Trang chủ · 1', '/find-tutor/', 'Published'),
            ('Học trực tuyến linh hoạt', 'Trang chủ · 2', '/online-learning/', 'Published'),
            ('Ưu đãi khóa học mới', 'Trang chủ · 3', '/promotions/', 'Draft'),
            ('Gia sư chất lượng cao', 'Ứng dụng · 1', '/tutors/', 'Inactive'),
        ],
    },
    'contacts': {
        'title': 'Liên hệ', 'group': 'Nội dung', 'singular': 'liên hệ',
        'description': 'Tiếp nhận và xử lý yêu cầu liên hệ từ người dùng.',
        'columns': [('name', 'Người gửi'), ('email', 'Email'), ('subject', 'Chủ đề'), ('status', 'Trạng thái')],
        'statuses': ['New', 'Processing', 'Resolved'],
        'rows': [
            ('Nguyễn Hải An', 'haian@example.com', 'Tư vấn tìm gia sư Toán', 'New'),
            ('Trần Minh Khoa', 'minhkhoa@example.com', 'Hỗ trợ thanh toán', 'Processing'),
            ('Lê Ngọc Trâm', 'ngoctram@example.com', 'Thay đổi lịch học', 'Resolved'),
            ('Phạm Anh Tú', 'anhtu@example.com', 'Đăng ký làm gia sư', 'New'),
        ],
    },
    'blog': {
        'title': 'Quản lý Blog', 'group': 'Nội dung', 'singular': 'bài viết',
        'description': 'Biên tập và xuất bản nội dung kiến thức của EduTutor.',
        'columns': [('title', 'Tiêu đề'), ('author', 'Tác giả'), ('category', 'Danh mục'), ('status', 'Trạng thái')],
        'statuses': ['Published', 'Draft', 'Review'],
        'rows': [
            ('5 cách học Toán hiệu quả', 'Admin EduTutor', 'Kinh nghiệm học tập', 'Published'),
            ('Chọn gia sư phù hợp cho con', 'Nguyễn Hà', 'Dành cho phụ huynh', 'Published'),
            ('Bí quyết dạy học trực tuyến', 'Trần Nam', 'Dành cho gia sư', 'Review'),
            ('Lộ trình IELTS từ con số 0', 'Lê Anh', 'Ngoại ngữ', 'Draft'),
        ],
    },
    'tutor-jobs': {
        'title': 'Tin tuyển dụng gia sư', 'group': 'Tuyển dụng', 'singular': 'tin tuyển dụng',
        'description': 'Đăng và quản lý nhu cầu tuyển gia sư theo môn học, khu vực.',
        'columns': [('title', 'Vị trí tuyển dụng'), ('subject', 'Môn học'), ('area', 'Khu vực'), ('vacancies', 'Số lượng'), ('deadline', 'Hạn ứng tuyển'), ('status', 'Trạng thái')],
        'statuses': ['Published', 'Draft', 'Closed'],
        'rows': [
            ('Gia sư Toán THPT', 'Toán học', 'TP.HCM', '8', '20/09/2026', 'Published'),
            ('Gia sư IELTS 7.0+', 'Tiếng Anh', 'Online', '5', '18/09/2026', 'Published'),
            ('Gia sư Vật lý lớp 10-12', 'Vật lý', 'Hà Nội', '4', '25/09/2026', 'Draft'),
            ('Gia sư Tiếng Nhật N3', 'Tiếng Nhật', 'Đà Nẵng', '2', '10/09/2026', 'Closed'),
        ],
    },
    'tutor-candidates': {
        'title': 'Ứng viên gia sư', 'group': 'Tuyển dụng', 'singular': 'ứng viên',
        'description': 'Quản lý ứng viên, CV và tiến độ tham gia quy trình tuyển dụng.',
        'columns': [('candidate', 'Ứng viên'), ('email', 'Email'), ('subject', 'Chuyên môn'), ('experience', 'Kinh nghiệm'), ('applied', 'Ngày ứng tuyển'), ('status', 'Trạng thái')],
        'statuses': ['New', 'Screening', 'Interview', 'Rejected'],
        'rows': [
            ('Trần Hoàng Nam', 'hoangnam@example.com', 'Toán THPT', '4 năm', '04/09/2026', 'Screening'),
            ('Phạm Quốc Bảo', 'quocbao@example.com', 'IELTS', '6 năm', '03/09/2026', 'Interview'),
            ('Võ Ngọc Lan', 'ngoclan@example.com', 'Vật lý', '3 năm', '04/09/2026', 'New'),
            ('Nguyễn Thảo Vy', 'thaovy@example.com', 'Ngữ văn', '2 năm', '01/09/2026', 'Rejected'),
        ],
    },
    'tutor-approvals': {
        'title': 'Duyệt hồ sơ gia sư', 'group': 'Tuyển dụng', 'singular': 'hồ sơ gia sư',
        'description': 'Kiểm tra hồ sơ, bằng cấp và phê duyệt gia sư mới.',
        'columns': [('applicant', 'Ứng viên'), ('subject', 'Chuyên môn'), ('experience', 'Kinh nghiệm'), ('submitted', 'Ngày gửi'), ('status', 'Trạng thái')],
        'statuses': ['Pending', 'Approved', 'Rejected'],
        'rows': [
            ('Trần Hoàng Nam', 'Toán THPT', '4 năm', '04/09/2026', 'Pending'),
            ('Phạm Quốc Bảo', 'Tiếng Anh', '6 năm', '03/09/2026', 'Approved'),
            ('Võ Ngọc Lan', 'Vật lý', '3 năm', '02/09/2026', 'Pending'),
            ('Nguyễn Thảo Vy', 'Ngữ văn', '2 năm', '01/09/2026', 'Rejected'),
        ],
    },
    'tutor-interviews': {
        'title': 'Phỏng vấn & Dạy thử', 'group': 'Tuyển dụng', 'singular': 'lịch phỏng vấn',
        'description': 'Xếp lịch phỏng vấn, buổi dạy thử và ghi nhận kết quả đánh giá.',
        'columns': [('candidate', 'Ứng viên'), ('round', 'Vòng đánh giá'), ('interviewer', 'Người phụ trách'), ('schedule', 'Thời gian'), ('score', 'Điểm'), ('status', 'Trạng thái')],
        'statuses': ['Scheduled', 'Completed', 'Passed', 'Failed'],
        'rows': [
            ('Phạm Quốc Bảo', 'Phỏng vấn chuyên môn', 'Manager An', '06/09/2026 09:00', '-', 'Scheduled'),
            ('Trần Hoàng Nam', 'Dạy thử', 'Manager Linh', '05/09/2026 14:30', '8.5/10', 'Passed'),
            ('Võ Ngọc Lan', 'Phỏng vấn hồ sơ', 'Manager An', '07/09/2026 10:00', '-', 'Scheduled'),
            ('Lê Minh Tuấn', 'Dạy thử', 'Manager Linh', '02/09/2026 15:00', '5.0/10', 'Failed'),
        ],
    },
    'tutor-onboarding': {
        'title': 'Tiếp nhận gia sư', 'group': 'Tuyển dụng', 'singular': 'hồ sơ tiếp nhận',
        'description': 'Hoàn thiện hợp đồng, giấy tờ và tài khoản cho ứng viên đã trúng tuyển.',
        'columns': [('tutor', 'Gia sư'), ('contract', 'Hợp đồng'), ('documents', 'Giấy tờ'), ('account', 'Tài khoản'), ('start_date', 'Ngày bắt đầu'), ('status', 'Trạng thái')],
        'statuses': ['Pending', 'Processing', 'Completed'],
        'rows': [
            ('Trần Hoàng Nam', 'Đã ký', 'Đầy đủ', 'Đã tạo', '08/09/2026', 'Completed'),
            ('Phạm Quốc Bảo', 'Chờ ký', 'Đầy đủ', 'Chưa tạo', '10/09/2026', 'Processing'),
            ('Võ Ngọc Lan', 'Chưa gửi', 'Thiếu CCCD', 'Chưa tạo', '12/09/2026', 'Pending'),
            ('Hoàng Minh Đức', 'Đã ký', 'Đang xác minh', 'Chưa tạo', '09/09/2026', 'Processing'),
        ],
    },
    'tutors-by-area': {
        'title': 'Quản lý gia sư', 'group': 'Quản lý', 'singular': 'gia sư',
        'description': 'Quản lý gia sư đã được tuyển, chuyên môn, khu vực và trạng thái hoạt động.',
        'columns': [('tutor', 'Gia sư'), ('subject', 'Môn học'), ('area', 'Khu vực'), ('mode', 'Hình thức'), ('status', 'Trạng thái')],
        'statuses': ['Active', 'Inactive', 'Available'],
        'rows': [
            ('Trần Hoàng Nam', 'Toán', 'Quận 1, TP.HCM', 'Online & Offline', 'Available'),
            ('Phạm Quốc Bảo', 'Tiếng Anh', 'Thủ Đức, TP.HCM', 'Online', 'Active'),
            ('Võ Ngọc Lan', 'Vật lý', 'Cầu Giấy, Hà Nội', 'Offline', 'Available'),
            ('Lê Minh Tuấn', 'Hóa học', 'Hải Châu, Đà Nẵng', 'Online', 'Inactive'),
        ],
    },
    'classes': {
        'title': 'Quản lý lớp học', 'group': 'Quản lý', 'singular': 'lớp học',
        'description': 'Quản lý lớp, gia sư, học viên và tiến độ học tập.',
        'columns': [('code', 'Mã lớp'), ('subject', 'Môn học'), ('tutor', 'Gia sư'), ('student', 'Học viên'), ('status', 'Trạng thái')],
        'statuses': ['Active', 'Completed', 'Cancelled'],
        'rows': [
            ('CLS-1001', 'Toán 12', 'Trần Hoàng Nam', 'Nguyễn Minh Anh', 'Active'),
            ('CLS-1002', 'IELTS 6.5', 'Phạm Quốc Bảo', 'Lê Thu Hà', 'Active'),
            ('CLS-1003', 'Vật lý 11', 'Võ Ngọc Lan', 'Trần Gia Huy', 'Completed'),
            ('CLS-1004', 'Hóa học 10', 'Lê Minh Tuấn', 'Đỗ Quang Minh', 'Cancelled'),
        ],
    },
    'schedules': {
        'title': 'Lịch học & Lịch biểu', 'group': 'Quản lý', 'singular': 'lịch học',
        'description': 'Sắp xếp và theo dõi các buổi học trên toàn hệ thống.',
        'columns': [('class_code', 'Mã lớp'), ('date', 'Ngày học'), ('time', 'Thời gian'), ('location', 'Địa điểm'), ('status', 'Trạng thái')],
        'statuses': ['Scheduled', 'Completed', 'Cancelled'],
        'rows': [
            ('CLS-1001', '05/09/2026', '19:00 - 20:30', 'Google Meet', 'Scheduled'),
            ('CLS-1002', '05/09/2026', '20:00 - 21:30', 'Zoom', 'Scheduled'),
            ('CLS-1003', '04/09/2026', '18:00 - 19:30', 'Cầu Giấy, Hà Nội', 'Completed'),
            ('CLS-1004', '03/09/2026', '17:30 - 19:00', 'Google Meet', 'Cancelled'),
        ],
    },
    'subjects': {
        'title': 'Môn học & Chuyên môn', 'group': 'Quản lý', 'singular': 'môn học',
        'description': 'Quản lý danh mục môn học và số lượng gia sư phụ trách.',
        'columns': [('subject', 'Môn học'), ('level', 'Cấp độ'), ('tutors', 'Số gia sư'), ('category', 'Danh mục'), ('status', 'Trạng thái')],
        'statuses': ['Active', 'Inactive'],
        'rows': [
            ('Toán học', 'Lớp 6 - 12', '42', 'Khoa học tự nhiên', 'Active'),
            ('Tiếng Anh', 'Cơ bản - IELTS', '38', 'Ngoại ngữ', 'Active'),
            ('Vật lý', 'Lớp 8 - 12', '21', 'Khoa học tự nhiên', 'Active'),
            ('Tiếng Nhật', 'N5 - N2', '7', 'Ngoại ngữ', 'Inactive'),
        ],
    },
    'tutor-requests': {
        'title': 'Yêu cầu tìm gia sư', 'group': 'Quản lý', 'singular': 'yêu cầu',
        'description': 'Ghép nhu cầu học tập của học viên với gia sư phù hợp.',
        'columns': [('student', 'Học viên'), ('subject', 'Môn học'), ('area', 'Khu vực'), ('budget', 'Ngân sách'), ('status', 'Trạng thái')],
        'statuses': ['New', 'Processing', 'Matched', 'Cancelled'],
        'rows': [
            ('Nguyễn Minh Anh', 'Toán 12', 'Quận 1, TP.HCM', '250.000đ/buổi', 'New'),
            ('Lê Thu Hà', 'IELTS', 'Online', '300.000đ/buổi', 'Processing'),
            ('Trần Gia Huy', 'Vật lý 11', 'Cầu Giấy, Hà Nội', '220.000đ/buổi', 'Matched'),
            ('Phạm Ngọc Mai', 'Ngữ văn 9', 'Hải Châu, Đà Nẵng', '180.000đ/buổi', 'Cancelled'),
        ],
    },
    'payments': {
        'title': 'Thanh toán & Hoa hồng', 'group': 'Vận hành', 'singular': 'giao dịch',
        'description': 'Theo dõi học phí, hoa hồng nền tảng và hoàn tiền.',
        'columns': [('code', 'Mã giao dịch'), ('student', 'Học viên'), ('tutor', 'Gia sư'), ('amount', 'Số tiền'), ('commission', 'Hoa hồng'), ('status', 'Trạng thái')],
        'statuses': ['Paid', 'Pending', 'Refunded', 'Failed'],
        'rows': [
            ('PAY-26090401', 'Nguyễn Minh Anh', 'Trần Hoàng Nam', '1.500.000đ', '150.000đ', 'Paid'),
            ('PAY-26090402', 'Lê Thu Hà', 'Phạm Quốc Bảo', '1.800.000đ', '180.000đ', 'Pending'),
            ('PAY-26090308', 'Trần Gia Huy', 'Võ Ngọc Lan', '1.320.000đ', '132.000đ', 'Refunded'),
            ('PAY-26090211', 'Đỗ Quang Minh', 'Lê Minh Tuấn', '900.000đ', '90.000đ', 'Failed'),
        ],
    },
    'reviews-complaints': {
        'title': 'Đánh giá & Khiếu nại', 'group': 'Vận hành', 'singular': 'phản hồi',
        'description': 'Kiểm duyệt đánh giá và xử lý tranh chấp giữa người dùng.',
        'columns': [('sender', 'Người gửi'), ('target', 'Đối tượng'), ('type', 'Loại'), ('content', 'Nội dung'), ('status', 'Trạng thái')],
        'statuses': ['New', 'Processing', 'Resolved', 'Rejected'],
        'rows': [
            ('Nguyễn Minh Anh', 'Trần Hoàng Nam', 'Đánh giá', 'Gia sư nhiệt tình, đúng giờ', 'Resolved'),
            ('Lê Thu Hà', 'Lớp CLS-1002', 'Khiếu nại', 'Buổi học kết thúc sớm', 'Processing'),
            ('Phạm Quốc Bảo', 'Học viên 1042', 'Báo cáo', 'Không tham gia buổi học', 'New'),
            ('Trần Gia Huy', 'Võ Ngọc Lan', 'Đánh giá', 'Nội dung không phù hợp', 'Rejected'),
        ],
    },
    'notifications': {
        'title': 'Thông báo hệ thống', 'group': 'Vận hành', 'singular': 'thông báo',
        'description': 'Tạo và gửi thông báo đến từng nhóm người dùng.',
        'columns': [('title', 'Tiêu đề'), ('audience', 'Người nhận'), ('channel', 'Kênh'), ('scheduled', 'Thời gian'), ('status', 'Trạng thái')],
        'statuses': ['Draft', 'Scheduled', 'Sent', 'Failed'],
        'rows': [
            ('Bảo trì hệ thống', 'Tất cả người dùng', 'App & Email', '06/09/2026 01:00', 'Scheduled'),
            ('Hồ sơ đã được duyệt', 'Gia sư mới', 'App', '04/09/2026 09:30', 'Sent'),
            ('Ưu đãi tháng 9', 'Học viên', 'Email', '07/09/2026 08:00', 'Draft'),
            ('Nhắc lịch học', 'Lớp CLS-1004', 'App', '03/09/2026 16:30', 'Failed'),
        ],
    },
    'activity-logs': {
        'title': 'Nhật ký hoạt động', 'group': 'Vận hành', 'singular': 'nhật ký',
        'description': 'Theo dõi thao tác quản trị và các thay đổi quan trọng.',
        'columns': [('admin', 'Quản trị viên'), ('action', 'Hành động'), ('module', 'Phân hệ'), ('time', 'Thời gian'), ('ip', 'Địa chỉ IP')],
        'statuses': [],
        'rows': [
            ('Guest User', 'Duyệt hồ sơ GS-2041', 'Gia sư', '04/09/2026 13:22', '127.0.0.1'),
            ('Manager An', 'Hoàn tiền PAY-26090308', 'Thanh toán', '04/09/2026 11:08', '192.168.1.20'),
            ('Guest User', 'Cập nhật slide trang chủ', 'Slides', '04/09/2026 09:45', '127.0.0.1'),
            ('Manager Linh', 'Khóa tài khoản user_1092', 'Users', '03/09/2026 17:30', '192.168.1.35'),
        ],
    },
    'administrators': {
        'title': 'Quản lý Admin', 'group': 'Vận hành', 'singular': 'quản trị viên',
        'description': 'Quản lý tài khoản quản trị, vai trò và trạng thái truy cập hệ thống.',
        'columns': [('username', 'Username'), ('name', 'Họ và tên'), ('email', 'Email'), ('role', 'Vai trò'), ('last_login', 'Đăng nhập gần nhất'), ('status', 'Trạng thái')],
        'statuses': ['Active', 'Inactive', 'Locked'],
        'rows': [
            ('admin.guest', 'Guest User', 'admin@edututor.local', 'Super Admin', '04/09/2026 14:20', 'Active'),
            ('manager.an', 'Nguyễn Hoàng An', 'an.manager@edututor.local', 'Tutor Manager', '04/09/2026 13:05', 'Active'),
            ('editor.linh', 'Trần Mỹ Linh', 'linh.editor@edututor.local', 'Content Editor', '04/09/2026 09:42', 'Active'),
            ('support.hoa', 'Lê Thanh Hoa', 'hoa.support@edututor.local', 'Support Agent', '02/09/2026 16:30', 'Inactive'),
            ('manager.tuan', 'Phạm Anh Tuấn', 'tuan.manager@edututor.local', 'Tutor Manager', '30/08/2026 11:10', 'Locked'),
        ],
    },
    'roles-permissions': {
        'title': 'Vai trò & Phân quyền', 'group': 'Vận hành', 'singular': 'vai trò',
        'description': 'Thiết lập vai trò và quyền truy cập của đội ngũ quản trị.',
        'columns': [('role', 'Vai trò'), ('members', 'Thành viên'), ('description', 'Mô tả'), ('updated', 'Cập nhật'), ('status', 'Trạng thái')],
        'statuses': ['Active', 'Inactive'],
        'rows': [
            ('Super Admin', '2', 'Toàn quyền quản trị hệ thống', '04/09/2026', 'Active'),
            ('Tutor Manager', '5', 'Duyệt và quản lý gia sư', '02/09/2026', 'Active'),
            ('Content Editor', '3', 'Quản lý slides và blog', '28/08/2026', 'Active'),
            ('Support Agent', '8', 'Xử lý liên hệ và khiếu nại', '25/08/2026', 'Inactive'),
        ],
    },
}


def _management_status_tone(status):
    value = str(status).lower()
    if any(item in value for item in ('inactive', 'rejected', 'cancelled', 'failed', 'locked', 'đã hủy', 'vắng mặt', 'từ chối')):
        return 'danger'
    if any(item in value for item in ('active', 'approved', 'completed', 'published', 'sent', 'paid', 'passed', 'resolved', 'matched', 'available', 'đã hoàn thành', 'đã ghép', 'đã giải quyết', 'hiển thị')):
        return 'success'
    if any(item in value for item in ('pending', 'processing', 'scheduled', 'draft', 'review', 'screening', 'interview', 'đã lên lịch', 'chờ phản hồi')):
        return 'warning'
    if any(item in value for item in ('new', 'refunded', 'mới')):
        return 'info'
    return 'neutral'


def _admin_role_label(role):
    return 'Super Admin' if role == Admin.ROLE_SUPER_ADMIN else 'Admin'


def _administrator_page_config():
    admins = sorted(
        Admin.objects,
        key=lambda admin: (admin.role != Admin.ROLE_SUPER_ADMIN, admin.name.lower()),
    )
    rows = []
    for admin in admins:
        if not admin.slug:
            admin.save()
        permissions = 'Toàn quyền hệ thống' if admin.role == Admin.ROLE_SUPER_ADMIN else ', '.join(admin.permissions or [])
        manager = admin.managed_by.name if admin.managed_by else '—'
        rows.append((
            admin.name,
            admin.email,
            _admin_role_label(admin.role),
            permissions or 'Chưa cấp quyền',
            manager,
            'Active' if admin.status == Admin.STATUS_ACTIVE else 'Inactive',
        ))

    return {
        'title': 'Quản lý Admin',
        'group': 'Vận hành',
        'singular': 'quản trị viên',
        'description': 'Danh sách tài khoản quản trị đang được lưu trong MongoDB.',
        'columns': [
            ('name', 'Họ và tên'),
            ('email', 'Email'),
            ('role', 'Vai trò'),
            ('permissions', 'Quyền được cấp'),
            ('managed_by', 'Quản lý bởi'),
            ('status', 'Trạng thái'),
        ],
        'statuses': ['Active', 'Inactive'],
        'rows': rows,
        'records': admins,
    }


def _roles_permissions_page_config():
    admins = list(Admin.objects)
    rows = []
    role_definitions = (
        (
            Admin.ROLE_SUPER_ADMIN,
            'Super Admin',
            'Toàn quyền quản trị hệ thống',
            'Toàn quyền hệ thống',
        ),
        (
            Admin.ROLE_ADMIN,
            'Admin',
            'Chỉ được sử dụng những quyền đã được Super Admin cấp',
            None,
        ),
    )

    for role, label, description, fixed_permissions in role_definitions:
        members = [admin for admin in admins if admin.role == role]
        permissions = fixed_permissions
        if permissions is None:
            permissions = ', '.join(sorted({
                permission
                for admin in members
                for permission in (admin.permissions or [])
            })) or 'Chưa cấp quyền'
        status = 'Active' if any(admin.status == Admin.STATUS_ACTIVE for admin in members) else 'Inactive'
        rows.append((label, str(len(members)), description, permissions, status))

    return {
        'title': 'Vai trò & Phân quyền',
        'group': 'Vận hành',
        'singular': 'vai trò',
        'description': 'Tổng hợp vai trò, số Admin và các quyền thực tế trong MongoDB.',
        'columns': [
            ('role', 'Vai trò'),
            ('members', 'Thành viên'),
            ('description', 'Mô tả'),
            ('permissions', 'Quyền'),
            ('status', 'Trạng thái'),
        ],
        'statuses': ['Active', 'Inactive'],
        'rows': rows,
    }


def _recruitment_reference_name(reference):
    """Return a catalogue label without failing on a dangling old reference."""
    try:
        return reference.name if reference else '-'
    except Exception:
        return '-'


def _recruitment_field_name(document, field_name):
    """Resolve a reference field lazily, including legacy orphan DBRefs."""
    try:
        return _recruitment_reference_name(getattr(document, field_name))
    except Exception:
        return '-'


def _recruitment_reference_id(reference):
    """Return a reference id while tolerating legacy dangling references."""
    try:
        return str(reference.id) if reference else ''
    except Exception:
        return ''


def _recruitment_field_id(document, field_name):
    """Resolve a reference id without dereferencing a missing legacy record."""
    try:
        return _recruitment_reference_id(getattr(document, field_name))
    except Exception:
        return ''


def _as_vietnam_time(value):
    """Mongo returns naive UTC datetimes; attach UTC before converting to GMT+7."""
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(VIETNAM_TIME_ZONE)


def _recruitment_date(value):
    return _as_vietnam_time(value).strftime('%d/%m/%Y') if value else '-'


def _recruitment_area(job):
    province = _recruitment_reference_name(job.province)
    ward = _recruitment_reference_name(job.ward)
    if ward != '-':
        return f'{ward}, {province}'
    # Existing records can still contain a legacy district reference.
    district = _recruitment_reference_name(job.district)
    return province if district == '-' else f'{district}, {province}'


def _format_currency(amount):
    return f'{amount:,.0f}'.replace(',', '.') + ' VNĐ'


def _vietnam_datetime(value):
    """Format stored UTC Mongo values for a financial record in GMT+7."""
    if value is None:
        return '—'
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(VIETNAM_TIME_ZONE).strftime('%H:%M:%S · %d/%m/%Y (GMT+7)')


def _finance_period_window(now, period):
    """Return an inclusive operational range using Vietnam calendar dates."""
    local_now = now.astimezone(VIETNAM_TIME_ZONE)
    today = local_now.date()
    if period == 'day':
        start = local_now.replace(hour=0, minute=0, second=0, microsecond=0)
        label = f'Hôm nay · {today.strftime("%d/%m/%Y")}'
    elif period == 'week':
        monday = today - timedelta(days=today.weekday())
        start = datetime.combine(monday, datetime.min.time(), tzinfo=VIETNAM_TIME_ZONE)
        label = f'Tuần {monday.strftime("%d/%m")}–{today.strftime("%d/%m/%Y")}'
    else:
        start = datetime.combine(today.replace(day=1), datetime.min.time(), tzinfo=VIETNAM_TIME_ZONE)
        label = f'Tháng {today.strftime("%m/%Y")}'
    return {
        'key': period,
        'label': label,
        'start': start.astimezone(timezone.utc),
        'end': local_now.astimezone(timezone.utc),
        'updated_at': _vietnam_datetime(local_now),
    }


def _recruitment_budget(job):
    if job.budget_min is None and job.budget_max is None:
        return 'Thỏa thuận'
    if job.budget_min is None:
        return f'Đến {_format_currency(job.budget_max)}/tháng'
    if job.budget_max is None:
        return f'Từ {_format_currency(job.budget_min)}/tháng'
    return f'{_format_currency(job.budget_min)} - {_format_currency(job.budget_max)}/tháng'


def _recruitment_status(value):
    return str(value or 'pending').replace('_', ' ').title()


def _tutor_application_stage(application):
    """Return a workflow stage, including a safe fallback for old records."""
    stage = getattr(application, 'workflow_stage', None)
    if stage in TutorApplication.WORKFLOW_CHOICES:
        # Before workflow_stage was added, reviewing applications represented
        # the interview queue.  Keep those existing records visible there.
        if stage in (
            TutorApplication.WORKFLOW_APPLICATION,
            TutorApplication.WORKFLOW_REVIEW,
        ) and application.status == 'reviewing':
            return TutorApplication.WORKFLOW_INTERVIEW
        return stage
    if application.status == 'pending':
        return TutorApplication.WORKFLOW_APPLICATION
    if application.status == 'reviewing':
        return TutorApplication.WORKFLOW_INTERVIEW
    if application.status == 'approved':
        return TutorApplication.WORKFLOW_ONBOARDING
    return TutorApplication.WORKFLOW_COMPLETED


def _tutor_application_stage_label(stage):
    return {
        TutorApplication.WORKFLOW_APPLICATION: 'Mới nộp',
        TutorApplication.WORKFLOW_REVIEW: 'Đang duyệt hồ sơ',
        TutorApplication.WORKFLOW_INTERVIEW: 'Phỏng vấn',
        TutorApplication.WORKFLOW_TRIAL: 'Dạy thử',
        TutorApplication.WORKFLOW_ONBOARDING: 'Chờ tiếp nhận',
        TutorApplication.WORKFLOW_COMPLETED: 'Đã hoàn tất',
    }.get(stage, 'Đang xử lý')


def _tutor_application_schedule(application):
    stage = _tutor_application_stage(application)
    if stage == TutorApplication.WORKFLOW_REVIEW:
        return 'Chưa xếp lịch'
    value = application.interview_at if stage == TutorApplication.WORKFLOW_INTERVIEW else application.trial_at
    if not value:
        return 'Chưa xếp lịch'
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(VIETNAM_TIME_ZONE).strftime('%H:%M · %d/%m/%Y')


def _tutor_application_event_mode(application, stage=None):
    """Return the mode for the current recruitment event without mixing rounds."""
    current_stage = stage or _tutor_application_stage(application)
    if current_stage == TutorApplication.WORKFLOW_TRIAL:
        # Fall back to the old shared fields for legacy trial records.
        return getattr(application, 'trial_mode', None) or getattr(application, 'interview_mode', None)
    return getattr(application, 'interview_mode', None)


def _tutor_application_event_location(application, stage=None):
    """Return the location/link belonging to the current recruitment event."""
    current_stage = stage or _tutor_application_stage(application)
    if current_stage == TutorApplication.WORKFLOW_TRIAL:
        return getattr(application, 'trial_location', None) or getattr(application, 'interview_location', None)
    return getattr(application, 'interview_location', None)


def _tutor_application_job(application):
    try:
        return application.job_posting.title if application.job_posting else 'Đăng ký chung'
    except Exception:
        return 'Đăng ký chung'


def _tutor_application_recipient(application):
    """Return the applicant/job details shown before an email decision."""
    details = {
        'name': application.name or '-',
        'email': application.email or '-',
        'phone': application.phone or '-',
        'job': _tutor_application_job(application),
        'subject': '-',
        'grade': '-',
        'area': '-',
        'mode': 'Theo thỏa thuận',
    }
    try:
        job = application.job_posting
        if not job:
            return details
        details['subject'] = _recruitment_reference_name(job.subject)
        details['grade'] = getattr(job, 'grade', None) or '-'
        province = _recruitment_reference_name(getattr(job, 'province', None))
        ward = _recruitment_reference_name(getattr(job, 'ward', None))
        details['area'] = ' · '.join(value for value in (ward, province) if value and value != '-') or '-'
        details['mode'] = _tutor_mode(getattr(job, 'teaching_mode', 'both'))
    except Exception:
        # A legacy application may reference a deleted recruitment notice.
        pass
    return details


def _parse_tutor_application_datetime(raw):
    raw_value = (raw or '').strip()
    value = parse_datetime(raw_value)
    if value is None:
        raise ValueError('Vui lòng chọn ngày giờ hợp lệ.')
    if value.tzinfo is None:
        value = value.replace(tzinfo=VIETNAM_TIME_ZONE)
    value = value.astimezone(timezone.utc)
    if value <= datetime.now(timezone.utc):
        raise ValueError('Thời gian phỏng vấn/dạy thử phải lớn hơn thời điểm hiện tại.')
    return value


def _validate_tutor_application_event_started(value, label):
    """A result can only be recorded once the scheduled interview/trial has begun."""
    if value is None:
        raise ValueError(f'Vui lòng xếp lịch {label} trước khi đánh dấu đạt.')
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    if value.astimezone(timezone.utc) > datetime.now(timezone.utc):
        raise ValueError(f'Buổi {label} chưa diễn ra, chỉ có thể đánh dấu đạt sau giờ hẹn.')


def _tutor_application_feedback(application, feedback_type, *, note='', schedule=None):
    """Send one Vietnamese recruitment update and record delivery metadata."""
    schedule_text = ''
    if schedule:
        schedule_value = schedule
        if schedule_value.tzinfo is None:
            schedule_value = schedule_value.replace(tzinfo=timezone.utc)
        schedule_text = schedule_value.astimezone(VIETNAM_TIME_ZONE).strftime('%H:%M ngày %d/%m/%Y')
    job_title = _tutor_application_job(application)
    subject_map = {
        'review': 'Hồ sơ ứng tuyển gia sư EduTutor đã được tiếp nhận',
        'interview': 'Lịch phỏng vấn gia sư EduTutor',
        'interview_passed': 'Mời vào vòng dạy thử gia sư EduTutor',
        'trial': 'Lịch dạy thử gia sư EduTutor',
        'approved': 'Chúc mừng bạn đã đạt tuyển dụng gia sư EduTutor',
        'rejected': 'Kết quả hồ sơ ứng tuyển gia sư EduTutor',
        'onboarding': 'Thông báo tiếp nhận gia sư EduTutor',
    }
    body_map = {
        'review': (
            f'Xin chào {application.name},\n\n'
            f'Edututor đã nhận hồ sơ ứng tuyển của bạn cho tin “{job_title}”.\n'
            'Hồ sơ đã qua bước tiếp nhận ban đầu và đang được quản trị viên kiểm tra. '
            'Chúng tôi sẽ gửi thông tin lịch tiếp theo qua email này.\n\n'
        ),
        'interview': (
            f'Xin chào {application.name},\n\n'
            f'Hồ sơ cho tin “{job_title}” đã được xếp lịch phỏng vấn lúc {schedule_text}.\n'
        ),
        'interview_passed': (
            f'Xin chào {application.name},\n\n'
            f'Chúc mừng bạn đã đạt vòng phỏng vấn cho tin “{job_title}”.\n'
            'EduTutor sẽ tiếp tục sắp xếp buổi dạy thử và gửi lịch cụ thể qua email này.\n'
        ),
        'trial': (
            f'Xin chào {application.name},\n\n'
            f'Bạn đã được xếp lịch dạy thử cho tin “{job_title}” lúc {schedule_text}.\n'
        ),
        'approved': (
            f'Xin chào {application.name},\n\n'
            f'Chúc mừng bạn đã đạt vòng tuyển dụng cho tin “{job_title}”. '
            'Hồ sơ của bạn đã chuyển sang bước tiếp nhận gia sư.\n'
        ),
        'rejected': (
            f'Xin chào {application.name},\n\n'
            f'Cảm ơn bạn đã ứng tuyển cho tin “{job_title}”. Sau khi xem xét, hồ sơ hiện chưa phù hợp '
            'với yêu cầu tuyển dụng.\n'
        ),
        'onboarding': (
            f'Xin chào {application.name},\n\n'
            f'Hồ sơ ứng tuyển cho tin “{job_title}” đã được tiếp nhận vào quy trình tạo tài khoản gia sư.\n'
        ),
    }
    body = body_map.get(feedback_type, body_map['review'])
    if feedback_type in ('interview', 'trial'):
        event_stage = TutorApplication.WORKFLOW_TRIAL if feedback_type == 'trial' else TutorApplication.WORKFLOW_INTERVIEW
        mode = _tutor_application_mode_label(_tutor_application_event_mode(application, event_stage))
        body += f'Hình thức: {mode}.\n'
        location = _tutor_application_event_location(application, event_stage)
        if location:
            body += f'Địa điểm/đường dẫn: {location}\n'
        if feedback_type == 'trial':
            trial_subject = _trial_subject_of(application)
            if trial_subject is not None:
                body += f'Môn dạy thử: {trial_subject.name}\n'
            if application.trial_level:
                body += f'Cấp lớp: {application.trial_level}\n'
            if application.trial_attendees:
                body += f'Người tham dự: {application.trial_attendees}\n'
            if application.trial_topic:
                body += f'Nội dung/đề bài:\n{application.trial_topic}\n'
    if note:
        body += f'\nGhi chú từ EduTutor:\n{note.strip()}\n'
    body += '\nTrân trọng,\nEduTutor'
    EmailMessage(
        subject=subject_map.get(feedback_type, subject_map['review']),
        body=body,
        from_email=settings.DEFAULT_FROM_EMAIL,
        to=[application.email],
    ).send(fail_silently=False)
    application.feedback_sent_at = datetime.now(timezone.utc)
    application.last_feedback_type = feedback_type
    application.save()


def _tutor_application_mode_label(value):
    return {'online': 'Trực tuyến', 'offline': 'Trực tiếp'}.get(value, 'Theo thỏa thuận')


def _tutor_mode(value):
    return {
        'online': 'Trực tuyến',
        'offline': 'Trực tiếp',
        'both': 'Trực tuyến & trực tiếp',
    }.get(value, '-')


def _tutors_page_config():
    tutors = list(Tutor.objects.order_by('-created_at'))
    tutor_ids = [tutor.id for tutor in tutors]
    month_start = datetime.now(VIETNAM_TIME_ZONE).date().replace(day=1)
    completed_this_month = {}
    subjects_by_tutor = {}
    subject_links_by_tutor = {}
    areas_by_tutor = {}
    availability_by_tutor = {}
    if tutor_ids:
        # Fetch all related rows once. The former loop issued two or more Atlas
        # queries for every tutor, which grows very slowly on Render.
        for link in TutorSubject.objects(tutor__in=tutor_ids).select_related():
            subjects_by_tutor.setdefault(str(link.tutor.id), []).append(link.subject.name)
            subject_links_by_tutor.setdefault(str(link.tutor.id), link)
        for link in TutorTeachingArea.objects(tutor__in=tutor_ids).select_related():
            areas_by_tutor.setdefault(str(link.tutor.id), link)
        for slot in TutorAvailability.objects(tutor__in=tutor_ids, is_available=True).order_by('weekday', 'period').select_related():
            availability_by_tutor.setdefault(str(slot.tutor.id), []).append(f'{slot.weekday}:{slot.period}')
        for lesson in Lesson.objects(
            tutor__in=tutor_ids,
            status='completed',
            session_date__gte=month_start,
        ).only('tutor'):
            if lesson.tutor:
                key = str(lesson.tutor.id)
                completed_this_month[key] = completed_this_month.get(key, 0) + 1

    rows = []
    for tutor in tutors:
        subjects = ', '.join(subjects_by_tutor.get(str(tutor.id), [])) or 'Chưa cập nhật'
        area_link = areas_by_tutor.get(str(tutor.id))
        area = area_link.province.name if area_link else 'Chưa cập nhật'
        if area_link and area_link.ward:
            area = f'{area} — {area_link.ward.name}'
        rows.append((
            tutor.name, tutor.email, subjects, area, _tutor_mode(tutor.teaching_mode),
            str(completed_this_month.get(str(tutor.id), 0)),
            _recruitment_status(tutor.status),
        ))
    return {
        'title': 'Quản lý gia sư',
        'group': 'Quản lý',
        'singular': 'gia sư',
        'description': 'Tạo, cập nhật và xóa hồ sơ gia sư cùng thông tin chuyên môn từ CV.',
        'columns': [
            ('name', 'Họ và tên'), ('email', 'Email'), ('subjects', 'Môn dạy'),
            ('area', 'Khu vực'), ('teaching_mode', 'Hình thức dạy'),
            ('monthly_completed', 'Buổi hoàn thành tháng này'), ('status', 'Trạng thái'),
        ],
        'statuses': ['Active', 'Inactive'],
        'rows': rows,
        'records': tutors,
        # Reuse the batch-loaded records when building Edit form values below.
        # Otherwise the generic renderer would reintroduce one query per tutor.
        'subject_links_by_tutor': subject_links_by_tutor,
        'areas_by_tutor': areas_by_tutor,
        'availability_by_tutor': availability_by_tutor,
    }


def _recruitment_page_config(module):
    """Build the five-page recruitment workflow from real MongoDB records."""
    if module == 'tutor-jobs':
        # This board is reserved for recruitment notices created by Admin.
        # Parent/student class postings are reviewed under tutor-requests.
        jobs = list(JobPosting.objects(posted_by_type='admin').order_by('-created_at'))
        return {
            'title': 'Tin tuyển dụng gia sư',
            'group': 'Tuyển dụng',
            'singular': 'tin tuyển dụng',
            'description': 'Đăng và quản lý các nhu cầu tìm gia sư theo môn học, khu vực và lịch học.',
            'columns': [
                ('title', 'Tiêu đề'), ('subject', 'Môn học'), ('area', 'Khu vực'),
                ('budget', 'Ngân sách'), ('schedule', 'Lịch mong muốn'),
                ('teaching_mode', 'Hình thức học'), ('source', 'Nguồn yêu cầu'), ('status', 'Trạng thái'),
            ],
            'statuses': ['Open', 'Closed'],
            'rows': [(
                job.title, _recruitment_reference_name(job.subject), _recruitment_area(job),
                _recruitment_budget(job), job.schedule_expect or '-',
                _tutor_mode(getattr(job, 'teaching_mode', 'both')),
                'Admin' if job.posted_by_type == 'admin' else 'Phụ huynh / học viên',
                _recruitment_status(job.status),
            ) for job in jobs],
            'records': jobs,
        }

    applications = list(TutorApplication.objects.order_by('-created_at'))
    if module == 'tutor-candidates':
        return {
            'title': 'Ứng viên gia sư', 'group': 'Tuyển dụng', 'singular': 'ứng viên',
            'description': 'Nơi tập trung mọi CV và hồ sơ mà ứng viên gửi từ trang Tuyển dụng.',
            'columns': [
                ('candidate', 'Ứng viên'), ('email', 'Email'), ('phone', 'Số điện thoại'), ('job', 'Tin tuyển dụng'),
                ('documents', 'Tài liệu'), ('applied', 'Ngày ứng tuyển'), ('stage', 'Bước xử lý'), ('status', 'Trạng thái'),
            ],
            'statuses': ['Pending', 'Reviewing', 'Approved', 'Rejected'],
            'rows': [(
                item.name, item.email, item.phone,
                _tutor_application_job(item),
                ' / '.join(label for label, url in (
                    ('CV', item.cv_file), ('CCCD', item.id_card_file), ('Bằng cấp', item.education_proof_file),
                ) if url) or 'Chưa đính kèm',
                _recruitment_date(item.created_at),
                _tutor_application_stage_label(_tutor_application_stage(item)),
                _recruitment_status(item.status),
            ) for item in applications],
            'records': applications,
        }

    if module == 'tutor-approvals':
        approval_applications = [
            item for item in applications
            if _tutor_application_stage(item) in (
                TutorApplication.WORKFLOW_APPLICATION,
                TutorApplication.WORKFLOW_REVIEW,
            )
        ]
        return {
            'title': 'Duyệt hồ sơ gia sư', 'group': 'Tuyển dụng', 'singular': 'hồ sơ gia sư',
            'description': 'Kiểm tra CV, giấy tờ và chuyển ứng viên sang phỏng vấn, hoặc gửi email từ chối.',
            'columns': [
                ('applicant', 'Ứng viên'), ('email', 'Email'), ('job', 'Tin tuyển dụng'),
                ('documents', 'Tài liệu'), ('submitted', 'Ngày gửi'), ('reviewed', 'Duyệt lúc'), ('status', 'Trạng thái'),
            ],
            'statuses': ['Pending', 'Reviewing', 'Approved', 'Rejected'],
            'rows': [(
                item.name,
                item.email,
                _tutor_application_job(item),
                ' / '.join(label for label, url in (
                    ('CV', item.cv_file), ('CCCD', item.id_card_file), ('Bằng cấp', item.education_proof_file),
                ) if url) or 'Chưa đính kèm',
                _recruitment_date(item.created_at), _recruitment_date(item.reviewed_at),
                _recruitment_status(item.status),
            ) for item in approval_applications],
            'records': approval_applications,
        }

    if module in ('tutor-interviews', 'tutor-trials'):
        is_trial_page = module == 'tutor-trials'
        allowed_stages = (
            (TutorApplication.WORKFLOW_TRIAL,)
            if is_trial_page else
            (TutorApplication.WORKFLOW_REVIEW, TutorApplication.WORKFLOW_INTERVIEW)
        )
        scheduled = [
            item for item in applications
            if item.status == 'reviewing' and _tutor_application_stage(item) in allowed_stages
        ]
        return {
            'title': 'Dạy thử' if is_trial_page else 'Phỏng vấn',
            'group': 'Tuyển dụng',
            'singular': 'hồ sơ dạy thử' if is_trial_page else 'hồ sơ phỏng vấn',
            'description': (
                'Chỉ hiển thị ứng viên đã đạt phỏng vấn để xếp lịch dạy thử và chốt kết quả.'
                if is_trial_page else
                'Xếp lịch phỏng vấn và gửi email cho ứng viên. Khi đạt, hồ sơ sẽ chuyển sang Dạy thử.'
            ),
            'columns': [
                ('candidate', 'Ứng viên'), ('email', 'Email'), ('phone', 'Số điện thoại'),
                ('stage', 'Bước'), ('schedule', 'Lịch hẹn'), ('mode', 'Hình thức'),
                ('location', 'Địa điểm/đường dẫn'), ('reviewer', 'Người phụ trách'), ('status', 'Trạng thái'),
            ] + ([('trial_account', 'Tài khoản dạy thử')] if is_trial_page else []),
            'trial_subject_choices': (
                [(int(subject.id), subject.name) for subject in Subject.objects(status=1).order_by('name')]
                if is_trial_page else []
            ),
            'statuses': ['Reviewing'],
            'rows': [(
                item.name, item.email, item.phone,
                _tutor_application_stage_label(_tutor_application_stage(item)),
                _tutor_application_schedule(item),
                _tutor_application_mode_label(_tutor_application_event_mode(item)),
                _tutor_application_event_location(item) or '-',
                _recruitment_reference_name(item.reviewed_by), _recruitment_status(item.status),
            ) + ((_trial_account_label(item),) if is_trial_page else ()) for item in scheduled],
            'records': scheduled,
        }

    if module == 'tutor-onboarding':
        onboarding = [
            item for item in applications
            if _tutor_application_stage(item) in (
                TutorApplication.WORKFLOW_ONBOARDING,
                TutorApplication.WORKFLOW_COMPLETED,
            ) or item.status == 'approved'
        ]
        return {
            'title': 'Tiếp nhận gia sư', 'group': 'Tuyển dụng', 'singular': 'gia sư tiếp nhận',
            'description': 'Theo dõi ứng viên đã đậu và xác nhận bước tiếp nhận vào hệ thống gia sư.',
            'columns': [
                ('candidate', 'Ứng viên'), ('email', 'Email'), ('phone', 'Số điện thoại'),
                ('job', 'Tin tuyển dụng'), ('approved', 'Ngày đạt'), ('onboarding', 'Tiếp nhận'), ('status', 'Trạng thái'),
            ],
            'statuses': ['Approved'],
            'rows': [(
                item.name, item.email, item.phone or '-', _tutor_application_job(item),
                _recruitment_date(item.reviewed_at),
                {'pending': 'Chờ tiếp nhận', 'processing': 'Đang xử lý', 'completed': 'Đã tiếp nhận'}.get(
                    getattr(item, 'onboarding_status', None) or 'pending', 'Chờ tiếp nhận',
                ),
                _recruitment_status(item.status),
            ) for item in onboarding],
            'records': onboarding,
        }

    return None


def _location_page_config(tab='provinces'):
    """Build read-only views of the 2026 administrative location catalogue."""
    if tab == 'wards':
        wards = Ward.objects.order_by('province', 'name').select_related()
        type_labels = {
            Ward.TYPE_WARD: 'Phường',
            Ward.TYPE_COMMUNE: 'Xã',
            Ward.TYPE_SPECIAL_ZONE: 'Đặc khu',
        }
        return {
            'tab': 'wards',
            'title': 'Xã, Phường & Đặc khu',
            'group': 'Địa giới hành chính',
            'singular': 'đơn vị cấp xã',
            'description': 'Danh mục hành chính Việt Nam 2026. Dữ liệu chỉ đọc để bảo đảm địa chỉ tuyển dụng chính xác.',
            'columns': [('name', 'Tên đơn vị'), ('type', 'Loại'), ('province', 'Tỉnh/Thành phố'), ('code', 'Mã hành chính')],
            'statuses': [],
            'rows': [(ward.name, type_labels[ward.type], ward.province.name, ward.code) for ward in wards],
        }

    provinces = list(Province.objects.order_by('name'))
    ward_counts = reference_counts(Ward, 'province') if provinces else {}
    return {
        'tab': 'provinces',
        'title': 'Tỉnh & Thành phố',
        'group': 'Địa giới hành chính',
        'singular': 'tỉnh/thành phố',
        'description': '34 tỉnh và thành phố trực thuộc trung ương theo danh mục hành chính Việt Nam 2026.',
        'columns': [('name', 'Tỉnh/Thành phố'), ('code', 'Mã hành chính'), ('wards', 'Số đơn vị cấp xã')],
        'statuses': [],
        'rows': [(province.name, province.code, str(ward_counts.get(province.id, 0))) for province in provinces],
    }


def _slides_page_config():
    banners = list(Banner.objects.order_by('sort_order', '-created_at'))
    return {
        'title': 'Quản lý Banner',
        'group': 'Nội dung',
        'singular': 'banner',
        'description': 'Tạo, sắp xếp và bật/tắt banner trình chiếu trên trang chủ.',
        'columns': [('image', 'Ảnh banner'), ('title', 'Tiêu đề'), ('position', 'Thứ tự'), ('link', 'Liên kết'), ('status', 'Trạng thái')],
        'statuses': ['Active', 'Inactive'],
        'records': banners,
        'rows': [
            (banner.image, banner.title or 'Không có tiêu đề', str(banner.sort_order), banner.link_url or '-', banner.status.title())
            for banner in banners
        ],
    }


def _banner_values(request, banner=None):
    status = request.POST.get('status', 'active').strip().lower()
    if status not in ('active', 'inactive'):
        raise ValueError('Trạng thái banner không hợp lệ.')
    sort_order = _optional_nonnegative_int(request.POST.get('sort_order', ''), 'Thứ tự hiển thị')
    image_upload = request.FILES.get('image_file')
    if banner is None and not image_upload:
        raise ValueError('Vui lòng chọn ảnh banner.')

    title = request.POST.get('title', '').strip()
    link_url = request.POST.get('link_url', '').strip()
    if link_url:
        parsed_link = urlparse(link_url)
        is_site_path = link_url.startswith('/') and not link_url.startswith('//') and chr(92) not in link_url
        if not is_site_path and not (parsed_link.scheme in ('http', 'https') and parsed_link.netloc):
            raise ValueError('Liên kết banner phải là đường dẫn nội bộ (/...) hoặc địa chỉ http/https.')
    values = {
        'title': title or None,
        'slug': slugify(title or 'banner')[:180] or 'banner',
        'link_url': link_url or None,
        'sort_order': sort_order or 0,
        'status': status,
    }
    if image_upload:
        uploaded = upload_banner_image(image_upload, values['slug'])
        values['image'] = uploaded['secure_url']
        values['image_public_id'] = uploaded.get('public_id')
    return values


def banner_create(request):
    if request.method != 'POST':
        return redirect('management-page', module='slides')
    try:
        banner = Banner(**_banner_values(request)).save()
        record_admin_activity(request, 'create', banner)
    except (ValueError, ValidationError, NotUniqueError) as exc:
        messages.error(request, error_text(exc, 'Không thể tạo banner.'))
    else:
        messages.success(request, 'Tạo banner thành công.')
    return redirect('management-page', module='slides')


def banner_edit(request, banner_id):
    if request.method != 'POST':
        return redirect('management-page', module='slides')
    banner = Banner.objects(id=banner_id).first()
    if banner is None:
        messages.error(request, 'Không tìm thấy banner.')
        return redirect('management-page', module='slides')
    try:
        previous_public_id = banner.image_public_id
        for field, value in _banner_values(request, banner).items():
            setattr(banner, field, value)
        banner.updated_at = datetime.now(timezone.utc)
        banner.save()
        if banner.image_public_id and banner.image_public_id != previous_public_id:
            delete_asset(previous_public_id)
    except (ValueError, ValidationError, NotUniqueError) as exc:
        messages.error(request, error_text(exc, 'Không thể cập nhật banner.'))
    else:
        record_admin_activity(request, 'update', banner)
        messages.success(request, 'Cập nhật banner thành công.')
    return redirect('management-page', module='slides')


def banner_delete(request, banner_id):
    if request.method != 'POST':
        return JsonResponse({'ok': False, 'message': 'Phương thức không hợp lệ.'}, status=405)
    banner = Banner.objects(id=banner_id).first()
    if banner is None:
        return JsonResponse({'ok': False, 'message': 'Không tìm thấy banner.'}, status=404)
    delete_asset(banner.image_public_id)
    banner.delete()
    record_admin_activity(request, 'delete', banner)
    return JsonResponse({'ok': True, 'message': 'Xóa banner thành công.'})


def banner_toggle_status(request, banner_id):
    """Allow every authenticated administrator to enable or disable a banner."""
    if request.method != 'POST':
        return JsonResponse({'ok': False, 'message': 'Phương thức không hợp lệ.'}, status=405)
    banner = Banner.objects(id=banner_id).first()
    if banner is None:
        return JsonResponse({'ok': False, 'message': 'Không tìm thấy banner.'}, status=404)
    banner.status = 'inactive' if banner.status == 'active' else 'active'
    banner.updated_at = datetime.now(timezone.utc)
    banner.save()
    record_admin_activity(request, 'toggle_status', banner)
    label = banner.status.title()
    return JsonResponse({
        'ok': True,
        'status': label,
        'status_code': banner.status,
        'message': f"Đã {'bật' if banner.status == 'active' else 'tắt'} banner thành công.",
    })


def _catalogue_slug(document_class, value, fallback):
    base = slugify(value)[:150] or fallback
    candidate = base
    number = 2
    while document_class.objects(slug=candidate).first() is not None:
        candidate = f'{base[:140]}-{number}'
        number += 1
    return candidate


def _blog_page_config(tab='posts'):
    if tab == 'categories':
        categories = list(BlogCategory.objects.order_by('name'))
        post_counts = reference_counts(BlogPost, 'category') if categories else {}
        return {
            'tab': 'categories',
            'title': 'Danh mục Blog',
            'group': 'Nội dung',
            'singular': 'danh mục',
            'description': 'Tạo và quản lý các chuyên mục để phân loại bài viết.',
            'columns': [
                ('name', 'Tên danh mục'), ('slug', 'Đường dẫn'),
                ('posts', 'Số bài viết'), ('created', 'Ngày tạo'), ('status', 'Trạng thái'),
            ],
            'statuses': ['Active', 'Inactive'],
            'records': categories,
            'rows': [(
                category.name,
                category.slug,
                str(post_counts.get(category.id, 0)),
                _recruitment_date(category.created_at),
                'Active' if category.status != 0 else 'Inactive',
            ) for category in categories],
        }

    posts = list(BlogPost.objects.order_by('-created_at').select_related())
    return {
        'tab': 'posts',
        'title': 'Quản lý Blog',
        'group': 'Nội dung',
        'singular': 'bài viết',
        'description': 'Soạn thảo, lưu nháp và xuất bản các bài viết của EduTutor.',
        'columns': [
            ('title', 'Tiêu đề'), ('author', 'Tác giả'), ('category', 'Chuyên mục'),
            ('views', 'Lượt xem'), ('published', 'Ngày xuất bản'), ('status', 'Trạng thái'),
        ],
        'statuses': ['Draft', 'Published'],
        'records': posts,
        'rows': [(
            post.title,
            _recruitment_reference_name(post.admin),
            _recruitment_reference_name(post.category),
            str(post.views or 0),
            _recruitment_date(post.published_at),
            _recruitment_status(post.status),
        ) for post in posts],
    }


def _required_blog_category(request):
    category_id = request.POST.get('category_id', '').strip()
    category = BlogCategory.objects(id=category_id).first() if category_id else None
    if category is None:
        raise ValueError('Vui lòng chọn một danh mục Blog.')
    return category


def _blog_category_is_active(category):
    """Legacy categories without a stored value remain active by default."""
    return category is not None and category.status != 0


def blog_post_create(request):
    """Create a blog post in the blog_posts collection."""
    if request.method != 'POST':
        return redirect('management-page', module='blog')

    try:
        title = request.POST.get('title', '').strip()
        content = request.POST.get('content', '').strip()
        if not title or not content:
            raise ValueError('Tiêu đề và nội dung không được để trống.')
        status = request.POST.get('status', 'draft').strip().lower()
        if status not in ('draft', 'published'):
            raise ValueError('Trạng thái bài viết không hợp lệ.')

        category = _required_blog_category(request)
        if status == 'published' and not _blog_category_is_active(category):
            raise ValueError('Không thể xuất bản bài viết vì danh mục đang Inactive. Hãy bật danh mục trước.')
        slug = _catalogue_slug(BlogPost, title, 'blog-post')
        thumbnail = None
        thumbnail_upload = request.FILES.get('thumbnail_image')
        if thumbnail_upload:
            thumbnail = upload_blog_thumbnail(thumbnail_upload, slug)['secure_url']

        post = BlogPost(
            slug=slug,
            category=category,
            admin=request.admin_account,
            title=title,
            excerpt=request.POST.get('excerpt', '').strip() or None,
            content=content,
            thumbnail=thumbnail,
            status=status,
            published_at=datetime.now(timezone.utc) if status == 'published' else None,
        ).save()
    except (ValueError, ValidationError, NotUniqueError) as exc:
        messages.error(request, error_text(exc, 'Không thể tạo bài viết.'))
        return redirect('management-page', module='blog')

    record_admin_activity(request, 'create', post)
    messages.success(request, 'Tạo bài viết thành công.')
    return redirect('management-page', module='blog')


def blog_category_create(request):
    """Create a category in the blog_categories collection."""
    if request.method != 'POST':
        return redirect(f"{reverse('management-page', kwargs={'module': 'blog'})}?tab=categories")

    category_name = request.POST.get('name', '').strip()
    status = request.POST.get('status', '1').strip()
    if not category_name:
        messages.error(request, 'Tên danh mục không được để trống.')
    elif status not in ('0', '1'):
        messages.error(request, 'Trạng thái danh mục chỉ có thể là Active hoặc Inactive.')
    elif BlogCategory.objects(name__iexact=category_name).first() is not None:
        messages.error(request, 'Danh mục này đã tồn tại.')
    else:
        category = BlogCategory(
            slug=_catalogue_slug(BlogCategory, category_name, 'blog-category'),
            name=category_name,
            status=int(status),
        ).save()
        record_admin_activity(request, 'create', category)
        messages.success(request, 'Tạo danh mục Blog thành công.')
    return redirect(f"{reverse('management-page', kwargs={'module': 'blog'})}?tab=categories")


def _blog_category_redirect():
    return redirect(f"{reverse('management-page', kwargs={'module': 'blog'})}?tab=categories")


def blog_post_edit(request, slug):
    if request.method != 'POST':
        return redirect('management-page', module='blog')
    post = BlogPost.objects(slug=slug).first()
    if post is None:
        messages.error(request, 'Không tìm thấy bài viết.')
        return redirect('management-page', module='blog')
    try:
        title = request.POST.get('title', '').strip()
        content = request.POST.get('content', '').strip()
        status = request.POST.get('status', post.status).strip().lower()
        if not title or not content:
            raise ValueError('Tiêu đề và nội dung không được để trống.')
        if status not in ('draft', 'published'):
            raise ValueError('Trạng thái bài viết không hợp lệ.')
        category = _required_blog_category(request)
        if status == 'published' and not _blog_category_is_active(category):
            raise ValueError('Không thể xuất bản bài viết vì danh mục đang Inactive. Hãy bật danh mục trước.')
        post.category = category
        post.title = title
        post.content = content
        post.excerpt = request.POST.get('excerpt', '').strip() or None
        thumbnail_upload = request.FILES.get('thumbnail_image')
        if thumbnail_upload:
            post.thumbnail = upload_blog_thumbnail(thumbnail_upload, post.slug)['secure_url']
        post.status = status
        if status == 'published' and post.published_at is None:
            post.published_at = datetime.now(timezone.utc)
        elif status == 'draft':
            post.published_at = None
        post.updated_at = datetime.now(timezone.utc)
        post.save()
    except (ValueError, ValidationError, NotUniqueError) as exc:
        messages.error(request, error_text(exc, 'Không thể cập nhật bài viết.'))
        return redirect('management-page', module='blog')
    record_admin_activity(request, 'update', post)
    messages.success(request, 'Cập nhật bài viết thành công.')
    return redirect('management-page', module='blog')


def blog_post_delete(request, slug):
    if request.method != 'POST':
        return JsonResponse({'ok': False, 'message': 'Phương thức không hợp lệ.'}, status=405)
    post = BlogPost.objects(slug=slug).first()
    if post is None:
        return JsonResponse({'ok': False, 'message': 'Không tìm thấy bài viết.'}, status=404)
    post.delete()
    record_admin_activity(request, 'delete', post)
    messages.success(request, 'Đã xóa bài viết.')
    return JsonResponse({'ok': True, 'message': 'Xóa bài viết thành công.'})


def blog_post_toggle_status(request, slug):
    """Toggle a post between draft and published directly from the listing."""
    if request.method != 'POST':
        return JsonResponse({'ok': False, 'message': 'Phương thức không hợp lệ.'}, status=405)

    post = BlogPost.objects(slug=slug).first()
    if post is None:
        return JsonResponse({'ok': False, 'message': 'Không tìm thấy bài viết.'}, status=404)

    publishing = post.status != 'published'
    if publishing and not _blog_category_is_active(post.category):
        return JsonResponse({
            'ok': False,
            'message': 'Không thể xuất bản bài viết vì danh mục đang Inactive. Hãy bật danh mục trước.',
        }, status=400)
    post.status = 'published' if publishing else 'draft'
    # A publication date represents this publication event. Returning a post to
    # draft clears it; publishing it again records the new date/time.
    post.published_at = datetime.now(timezone.utc) if publishing else None
    post.updated_at = datetime.now(timezone.utc)
    try:
        post.save()
    except (ValidationError, ValueError):
        return JsonResponse({'ok': False, 'message': 'Không thể cập nhật trạng thái bài viết.'}, status=400)

    record_admin_activity(request, 'publish' if publishing else 'unpublish', post)
    return JsonResponse({
        'ok': True,
        'message': 'Đã xuất bản bài viết.' if publishing else 'Đã chuyển bài viết về bản nháp.',
        'status': 'Published' if publishing else 'Draft',
        'status_code': post.status,
        'published_at': _recruitment_date(post.published_at),
    })


def blog_category_edit(request, slug):
    if request.method != 'POST':
        return _blog_category_redirect()
    category = BlogCategory.objects(slug=slug).first()
    if category is None:
        messages.error(request, 'Không tìm thấy danh mục.')
        return _blog_category_redirect()
    name = request.POST.get('name', '').strip()
    status = request.POST.get('status', str(0 if category.status == 0 else 1)).strip()
    if not name:
        messages.error(request, 'Tên danh mục không được để trống.')
    elif status not in ('0', '1'):
        messages.error(request, 'Trạng thái danh mục chỉ có thể là Active hoặc Inactive.')
    elif BlogCategory.objects(name__iexact=name, id__ne=category.id).first() is not None:
        messages.error(request, 'Danh mục này đã tồn tại.')
    else:
        category.name = name
        category.status = int(status)
        category.updated_at = datetime.now(timezone.utc)
        category.save()
        record_admin_activity(request, 'update', category)
        messages.success(request, 'Cập nhật danh mục Blog thành công.')
    return _blog_category_redirect()


def blog_category_delete(request, slug):
    if request.method != 'POST':
        return JsonResponse({'ok': False, 'message': 'Phương thức không hợp lệ.'}, status=405)
    category = BlogCategory.objects(slug=slug).first()
    if category is None:
        return JsonResponse({'ok': False, 'message': 'Không tìm thấy danh mục.'}, status=404)
    # Posts of an inactive category are hidden from the public site. Without a
    # category they would become visible, so return them to draft first.
    if category.status == 0:
        BlogPost.objects(category=category, status='published').update(set__status='draft', unset__published_at=1)
    BlogPost.objects(category=category).update(set__category=None)
    category.delete()
    record_admin_activity(request, 'delete', category)
    messages.success(request, 'Đã xóa danh mục Blog.')
    return JsonResponse({'ok': True, 'message': 'Xóa danh mục Blog thành công.'})


def blog_category_toggle_status(request, slug):
    """Toggle a category between numeric active (1) and inactive (0)."""
    if request.method != 'POST':
        return JsonResponse({'ok': False, 'message': 'Phương thức không hợp lệ.'}, status=405)

    category = BlogCategory.objects(slug=slug).first()
    if category is None:
        return JsonResponse({'ok': False, 'message': 'Không tìm thấy danh mục Blog.'}, status=404)

    category.status = 0 if category.status != 0 else 1
    category.updated_at = datetime.now(timezone.utc)
    try:
        category.save()
    except (ValidationError, ValueError):
        return JsonResponse({'ok': False, 'message': 'Không thể cập nhật trạng thái danh mục.'}, status=400)

    active = category.status == 1
    record_admin_activity(request, 'activate' if active else 'deactivate', category)
    return JsonResponse({
        'ok': True,
        'message': f"Đã {'bật' if active else 'tắt'} danh mục {category.name}.",
        'status': 'Active' if active else 'Inactive',
        'status_code': category.status,
    })


def _active_subject_choices():
    """Return only centrally managed subjects that are currently available."""
    subjects = [
        subject
        for subject in Subject.objects.order_by('category', 'name')
        if subject_is_active(subject)
    ]
    return [
        {
            'value': str(subject.id),
            'label': (
                f'{subject.name} — {subject.category}'
                if subject.category else subject.name
            ),
        }
        for subject in subjects
    ]


def _required_active_subject(request):
    """Resolve an official subject without permitting ad-hoc catalogue entries."""
    raw_subject_id = request.POST.get('subject_id', '').strip()
    if not raw_subject_id:
        raise ValueError('Vui lòng chọn môn học từ Môn học & Chuyên môn.')
    try:
        subject_id = int(raw_subject_id)
    except (TypeError, ValueError) as exc:
        raise ValueError('Môn học được chọn không hợp lệ.') from exc

    subject = Subject.objects(id=subject_id).first()
    if subject is None:
        raise ValueError('Môn học không tồn tại trong Môn học & Chuyên môn.')
    if not subject_is_active(subject):
        raise ValueError('Môn học này đang Inactive. Hãy bật lại trong Môn học & Chuyên môn trước.')
    return subject


def _job_catalogue_values(request):
    """Resolve a job against the centrally managed subject and location catalogues."""
    province_id = request.POST.get('province_id', '').strip()
    ward_id = request.POST.get('ward_id', '').strip()
    if not province_id or not ward_id:
        raise ValueError('Vui lòng chọn tỉnh/thành phố và xã/phường/đặc khu.')

    subject = _required_active_subject(request)

    province = Province.objects(id=province_id).first()
    if province is None:
        raise ValueError('Tỉnh/thành phố không tồn tại trong danh mục hành chính 2026.')
    ward = Ward.objects(id=ward_id, province=province).first()
    if ward is None:
        raise ValueError('Xã/phường/đặc khu không thuộc tỉnh/thành phố đã chọn.')
    return subject, province, ward


MAX_HOURLY_RATE = 100_000_000
MAX_BUDGET = 1_000_000_000


def _optional_nonnegative_int(raw, label, maximum=MAX_BUDGET):
    raw = raw.strip()
    if not raw:
        return None
    try:
        # Money inputs may arrive grouped as "150.000"; "-" is kept so negatives still fail.
        value = int(re.sub(r'[.,\s]', '', raw))
    except ValueError as exc:
        raise ValueError(f'{label} phải là số nguyên.') from exc
    if value < 0:
        raise ValueError(f'{label} không được âm.')
    if value > maximum:
        raise ValueError(f'{label} không được vượt quá {maximum:,}'.replace(',', '.') + ' VNĐ.')
    return value


def tutor_job_create(request):
    """Create a job posting and its missing catalogue references in MongoDB."""
    if request.method != 'POST':
        return redirect('management-page', module='tutor-jobs')

    try:
        title = request.POST.get('title', '').strip()
        description = request.POST.get('description', '').strip()
        if not title or not description:
            raise ValueError('Tiêu đề và mô tả không được để trống.')
        status = request.POST.get('status', 'open').strip().lower()
        if status not in ('open', 'closed'):
            raise ValueError('Trạng thái tin tuyển dụng không hợp lệ.')
        budget_min = _optional_nonnegative_int(request.POST.get('budget_min', ''), 'Ngân sách tối thiểu')
        budget_max = _optional_nonnegative_int(request.POST.get('budget_max', ''), 'Ngân sách tối đa')
        if budget_min is not None and budget_max is not None and budget_min > budget_max:
            raise ValueError('Ngân sách tối thiểu không được lớn hơn ngân sách tối đa.')
        subject, province, ward = _job_catalogue_values(request)
        job = JobPosting(
            slug=_catalogue_slug(JobPosting, title, 'job'),
            posted_by_type='admin',
            posted_by_id=int(request.admin_account.id),
            title=title,
            subject=subject,
            province=province,
            ward=ward,
            grade=request.POST.get('grade', '').strip() or None,
            description=description,
            budget_min=budget_min,
            budget_max=budget_max,
            schedule_expect=request.POST.get('schedule_expect', '').strip() or None,
            teaching_mode=request.POST.get('teaching_mode', 'both').strip(),
            status=status,
        )
        job.save()
    except (ValueError, ValidationError, NotUniqueError) as exc:
        messages.error(request, error_text(exc, 'Không thể tạo tin tuyển dụng.'))
        return redirect('management-page', module='tutor-jobs')

    record_admin_activity(request, 'create', job)
    messages.success(request, 'Tạo tin tuyển dụng thành công.')
    return redirect('management-page', module='tutor-jobs')


def tutor_job_edit(request, slug):
    """Update an existing job posting, addressed by its stable public slug."""
    if request.method != 'POST':
        return redirect('management-page', module='tutor-jobs')

    job = JobPosting.objects(slug=slug).first()
    if job is None:
        messages.error(request, 'Không tìm thấy tin tuyển dụng.')
        return redirect('management-page', module='tutor-jobs')

    try:
        title = request.POST.get('title', '').strip()
        description = request.POST.get('description', '').strip()
        if not title or not description:
            raise ValueError('Tiêu đề và mô tả không được để trống.')
        status = request.POST.get('status', job.status).strip().lower()
        if status not in ('open', 'closed'):
            raise ValueError('Trạng thái tin tuyển dụng không hợp lệ.')
        budget_min = _optional_nonnegative_int(request.POST.get('budget_min', ''), 'Ngân sách tối thiểu')
        budget_max = _optional_nonnegative_int(request.POST.get('budget_max', ''), 'Ngân sách tối đa')
        if budget_min is not None and budget_max is not None and budget_min > budget_max:
            raise ValueError('Ngân sách tối thiểu không được lớn hơn ngân sách tối đa.')
        subject, province, ward = _job_catalogue_values(request)

        job.title = title
        job.description = description
        job.subject = subject
        job.province = province
        job.ward = ward
        job.grade = request.POST.get('grade', '').strip() or None
        job.budget_min = budget_min
        job.budget_max = budget_max
        job.schedule_expect = request.POST.get('schedule_expect', '').strip() or None
        job.teaching_mode = request.POST.get('teaching_mode', getattr(job, 'teaching_mode', 'both')).strip()
        job.status = status
        job.updated_at = datetime.now(timezone.utc)
        job.save()
    except (ValueError, ValidationError, NotUniqueError) as exc:
        messages.error(request, error_text(exc, 'Không thể cập nhật tin tuyển dụng.'))
        return redirect('management-page', module='tutor-jobs')

    record_admin_activity(request, 'update', job)
    messages.success(request, 'Cập nhật tin tuyển dụng thành công.')
    return redirect('management-page', module='tutor-jobs')


def tutor_job_delete(request, slug):
    """Delete a job and dependent applications to avoid dangling records."""
    if request.method != 'POST':
        return JsonResponse({'ok': False, 'message': 'Phương thức không hợp lệ.'}, status=405)

    job = JobPosting.objects(slug=slug).first()
    if job is None:
        return JsonResponse({'ok': False, 'message': 'Không tìm thấy tin tuyển dụng.'}, status=404)

    # Remove both kinds of applications tied to the posting. Class-board
    # proposals use JobApplication; admin recruitment submissions use
    # TutorApplication. Keeping either reference after deleting the posting
    # would leave dangling records in the admin candidate list.
    JobApplication.objects(job_posting=job).delete()
    TutorApplication.objects(job_posting=job).delete()
    job.delete()
    record_admin_activity(request, 'delete', job)
    return JsonResponse({'ok': True, 'message': 'Xóa tin tuyển dụng thành công.'})


def tutor_job_toggle_status(request, slug):
    """Switch a job posting between Open and Closed from the listing."""
    if request.method != 'POST':
        return JsonResponse({'ok': False, 'message': 'Phương thức không hợp lệ.'}, status=405)

    job = JobPosting.objects(slug=slug).first()
    if job is None:
        return JsonResponse({'ok': False, 'message': 'Không tìm thấy tin tuyển dụng.'}, status=404)

    job.status = 'closed' if job.status == 'open' else 'open'
    job.updated_at = datetime.now(timezone.utc)
    try:
        job.save()
    except (ValidationError, ValueError):
        return JsonResponse({'ok': False, 'message': 'Không thể cập nhật trạng thái tin tuyển dụng.'}, status=400)

    is_open = job.status == 'open'
    record_admin_activity(request, 'open' if is_open else 'close', job)
    return JsonResponse({
        'ok': True,
        'status': 'Open' if is_open else 'Closed',
        'status_code': job.status,
        'message': 'Đã mở tin tuyển dụng.' if is_open else 'Đã đóng tin tuyển dụng.',
    })


CV_MAX_SIZE = 5 * 1024 * 1024


def _cv_text(upload):
    """Extract selectable text from a PDF or DOCX CV without persisting it."""
    filename = (upload.name or '').lower()
    if upload.size > CV_MAX_SIZE:
        raise ValueError('CV không được vượt quá 5 MB.')

    try:
        upload.seek(0)
        if filename.endswith('.pdf'):
            from pypdf import PdfReader

            reader = PdfReader(upload)
            return '\n'.join(page.extract_text() or '' for page in reader.pages)

        if filename.endswith('.docx'):
            from docx import Document

            document = Document(upload)
            parts = [paragraph.text for paragraph in document.paragraphs]
            for table in document.tables:
                for row in table.rows:
                    parts.extend(cell.text for cell in row.cells)
            for section in document.sections:
                parts.extend(paragraph.text for paragraph in section.header.paragraphs)
                parts.extend(paragraph.text for paragraph in section.footer.paragraphs)
            return '\n'.join(part for part in parts if part and part.strip())
    except Exception as exc:
        logger.info('Could not extract text from uploaded CV %s: %s', upload.name, exc)
        raise ValueError('Tệp CV bị lỗi, được bảo vệ bằng mật khẩu hoặc không thể đọc.') from exc

    raise ValueError('CV phải là tệp PDF hoặc DOCX.')


def _cv_match(pattern, text, flags=re.IGNORECASE):
    match = re.search(pattern, text, flags)
    return match.group(1).strip(' :-\t') if match else ''


def _tutor_cv_values(text):
    """Return conservative, reviewable suggestions from common Vietnamese CV labels."""
    text = re.sub(r'\r\n?', '\n', text)
    compact = re.sub(r'[ \t]+', ' ', text)
    email = _cv_match(r'\b([A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,})\b', compact)
    phone = _cv_match(r'(?<!\d)((?:\+84|0)(?:[ .-]?\d){8,10})(?!\d)', compact)
    phone = re.sub(r'[^+\d]', '', phone)
    name = _cv_match(r'(?:họ\s*(?:và|&)\s*tên|họ tên|full\s*name|name)\s*[:：-]\s*([^\n]{2,150})', text)
    if not name:
        lines = [line.strip() for line in text.splitlines() if line.strip()]
        name = next((line for line in lines[:8] if re.fullmatch(r'[A-Za-zÀ-ỹĐđ .]{4,80}', line)), '')
    education = _cv_match(r'(?:học vấn|trình độ học vấn|education)\s*[:：-]?\s*([^\n]{3,150})', text)
    experience = _cv_match(r'(?:kinh nghiệm|experience)\s*[:：-]?\s*(\d{1,2})\s*(?:năm|years?)', text)
    if not experience:
        experience = _cv_match(r'(\d{1,2})\s*(?:năm|years?)\s*(?:kinh nghiệm|experience)', compact)
    rates = [int(value.replace('.', '').replace(',', '').replace(' ', '')) for value in re.findall(r'(?<!\d)(\d{2,3}(?:[., ]\d{3})+|\d{5,6})\s*(?:đ|vnd|vnđ)\b', compact, re.IGNORECASE)]
    result = {'name': name, 'email': email.lower(), 'phone': phone, 'education_level': education, 'experience_years': experience}
    if rates:
        result['hourly_rate_min'] = str(min(rates))
        result['hourly_rate_max'] = str(max(rates))
        result['subject_price'] = str(rates[0])
    if re.search(r'\b(?:online|trực tuyến)\b', compact, re.IGNORECASE) and re.search(r'\b(?:offline|tại nhà|trực tiếp)\b', compact, re.IGNORECASE):
        result['teaching_mode'] = 'both'
    elif re.search(r'\b(?:online|trực tuyến)\b', compact, re.IGNORECASE):
        result['teaching_mode'] = 'online'
    elif re.search(r'\b(?:offline|tại nhà|trực tiếp)\b', compact, re.IGNORECASE):
        result['teaching_mode'] = 'offline'
    result['bio'] = compact[:2000] if compact else ''
    return {key: value for key, value in result.items() if value not in ('', None)}


def tutor_extract_cv(request):
    if request.method != 'POST':
        return JsonResponse({'ok': False, 'message': 'Phương thức không hợp lệ.'}, status=405)
    upload = request.FILES.get('cv_file')
    if upload is None:
        return JsonResponse({'ok': False, 'message': 'Vui lòng chọn tệp CV.'}, status=400)
    try:
        text = _cv_text(upload)
        if len(text.strip()) < 20:
            raise ValueError('Không tìm thấy chữ có thể đọc trong CV. PDF scan/ảnh hiện chưa hỗ trợ OCR; hãy dùng PDF có thể bôi đen văn bản hoặc DOCX.')
        values = _tutor_cv_values(text)
    except (ValueError, ImportError, OSError) as exc:
        return JsonResponse({'ok': False, 'message': error_text(exc, 'Không thể đọc CV.')}, status=400)
    if not values:
        return JsonResponse({'ok': False, 'message': 'Không nhận diện được thông tin để tự điền. Vui lòng nhập thủ công.'}, status=422)
    return JsonResponse({'ok': True, 'values': values, 'message': 'Đã điền các thông tin nhận diện được. Vui lòng kiểm tra trước khi lưu.'})


def _tutor_redirect(request, message, *, error=False):
    (messages.error if error else messages.success)(request, message)
    return redirect('management-page', module='tutors')


def _random_tutor_password(length=12):
    """Generate a one-time password without ambiguous characters."""
    alphabet = 'ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz23456789'
    return ''.join(secrets.choice(alphabet) for _ in range(length))


def _tutor_form_values(request, tutor=None):
    name = request.POST.get('name', '').strip()
    email = request.POST.get('email', '').strip().lower()
    subject_id = request.POST.get('subject_id', '').strip()
    province_id = request.POST.get('province_id', '').strip()
    ward_id = request.POST.get('ward_id', '').strip()
    teaching_mode = request.POST.get('teaching_mode', '').strip().lower()
    status = request.POST.get('status', Tutor.STATUS_ACTIVE).strip().lower()
    if not all((name, email, subject_id, province_id, ward_id)):
        raise ValueError('Họ tên, email, môn dạy và khu vực dạy không được để trống.')
    if teaching_mode not in ('online', 'offline', 'both'):
        raise ValueError('Hình thức dạy không hợp lệ.')
    if tutor is not None and tutor.is_trial:
        # Trial accounts are managed from the recruitment screens only.
        status = Tutor.STATUS_TRIAL
    elif status not in (Tutor.STATUS_ACTIVE, Tutor.STATUS_INACTIVE):
        raise ValueError('Trạng thái gia sư chỉ có thể là active hoặc inactive.')
    email_query = Tutor.objects(email=email)
    if tutor:
        email_query = email_query.filter(id__ne=tutor.id)
    if email_query.first():
        raise ValueError('Email này đã được sử dụng bởi gia sư khác.')
    phone = request.POST.get('phone', '').strip()
    if phone and not is_valid_phone(phone):
        raise ValueError('Số điện thoại không hợp lệ.')
    experience = request.POST.get('experience_years', '').strip()
    if experience.isdigit() and int(experience) > MAX_EXPERIENCE_YEARS:
        raise ValueError(f'Số năm kinh nghiệm không được vượt quá {MAX_EXPERIENCE_YEARS}.')
    subject = _required_active_subject(request)
    province = Province.objects(id=province_id).first()
    ward = Ward.objects(id=ward_id, province=province).first() if province else None
    if ward is None:
        raise ValueError('Xã/phường/đặc khu không thuộc tỉnh/thành phố đã chọn.')
    minimum = _optional_nonnegative_int(request.POST.get('hourly_rate_min', ''), 'Học phí tối thiểu', MAX_HOURLY_RATE)
    maximum = _optional_nonnegative_int(request.POST.get('hourly_rate_max', ''), 'Học phí tối đa', MAX_HOURLY_RATE)
    if minimum is not None and maximum is not None and minimum > maximum:
        raise ValueError('Học phí tối thiểu không được lớn hơn học phí tối đa.')
    availability_slots = []
    for raw_slot in request.POST.getlist('availability_slots'):
        try:
            weekday_text, period = raw_slot.split(':', 1)
            weekday = int(weekday_text)
        except (TypeError, ValueError):
            raise ValueError('Khung lịch có thể dạy không hợp lệ.')
        if weekday not in range(7) or period not in ('morning', 'afternoon', 'evening'):
            raise ValueError('Khung lịch có thể dạy không hợp lệ.')
        if (weekday, period) not in availability_slots:
            availability_slots.append((weekday, period))
    return {
        'name': name, 'email': email, 'phone': request.POST.get('phone', '').strip() or None,
        'headline': request.POST.get('headline', '').strip() or None,
        'bio': request.POST.get('bio', '').strip() or None,
        'education_level': request.POST.get('education_level', '').strip() or None,
        'experience_years': _optional_nonnegative_int(request.POST.get('experience_years', '0'), 'Số năm kinh nghiệm') or 0,
        'hourly_rate_min': minimum, 'hourly_rate_max': maximum, 'teaching_mode': teaching_mode,
        'status': status, 'is_verified': True, 'subject': subject,
        'province': province, 'ward': ward,
        'availability_slots': availability_slots,
        'subject_level': request.POST.get('subject_level', '').strip() or None,
        'subject_price': _optional_nonnegative_int(request.POST.get('subject_price', ''), 'Học phí môn dạy', MAX_HOURLY_RATE),
        'avatar_upload': request.FILES.get('avatar'),
    }


def _save_tutor_relations(tutor, values):
    # The admin form edits a single subject and area. A tutor may hold more
    # (e.g. approved subject-change requests), so only replace the full set
    # when there is at most one; otherwise update just the submitted entry.
    if TutorSubject.objects(tutor=tutor).count() <= 1:
        TutorSubject.objects(tutor=tutor).delete()
    else:
        TutorSubject.objects(tutor=tutor, subject=values['subject']).delete()
    if TutorTeachingArea.objects(tutor=tutor).count() <= 1:
        TutorTeachingArea.objects(tutor=tutor).delete()
    else:
        TutorTeachingArea.objects(tutor=tutor, province=values['province'], ward=values['ward']).delete()
    TutorSubject(tutor=tutor, subject=values['subject'], level=values['subject_level'], price_per_hour=values['subject_price']).save()
    TutorTeachingArea(tutor=tutor, province=values['province'], ward=values['ward']).save()
    TutorAvailability.objects(tutor=tutor).delete()
    slots = [
        TutorAvailability(tutor=tutor, weekday=weekday, period=period, is_available=True)
        for weekday, period in values['availability_slots']
    ]
    if slots:
        TutorAvailability.objects.insert(slots, load_bulk=False)


def tutor_create(request):
    if request.method != 'POST':
        return redirect('management-page', module='tutors')
    try:
        values = _tutor_form_values(request)
        assert_email_available(values['email'])
        temporary_password = _random_tutor_password()
        tutor = Tutor(slug=_catalogue_slug(Tutor, values['name'], 'tutor'))
        for field in ('name', 'email', 'phone', 'headline', 'bio', 'education_level', 'experience_years', 'hourly_rate_min', 'hourly_rate_max', 'teaching_mode', 'status', 'is_verified'):
            setattr(tutor, field, values[field])
        tutor.set_password(temporary_password)
        tutor.must_change_password = True
        if values['avatar_upload']:
            asset = upload_tutor_avatar(values['avatar_upload'], tutor.slug)
            tutor.avatar, tutor.avatar_public_id = asset['secure_url'], asset['public_id']
        tutor.save()
        _save_tutor_relations(tutor, values)
    except (ValueError, ValidationError, NotUniqueError) as exc:
        return _tutor_redirect(request, error_text(exc, 'Không thể tạo gia sư.'), error=True)
    record_admin_activity(request, 'create', tutor)
    try:
        EmailMessage(
            subject='Thông tin đăng nhập tài khoản gia sư EduTutor',
            body=(
                f'Xin chào {tutor.name},\n\n'
                'Tài khoản gia sư EduTutor của bạn đã được tạo.\n'
                f'Email đăng nhập: {tutor.email}\n'
                f'Mật khẩu tạm thời: {temporary_password}\n\n'
                'Nếu bạn nhận nhiều email, chỉ sử dụng email mới nhất. '
                'Mỗi lần cấp lại thông tin đăng nhập sẽ vô hiệu hóa mật khẩu trước đó.\n\n'
                'Bạn có thể đăng nhập bằng mật khẩu này. '
                'Hệ thống sẽ nhắc bạn đổi mật khẩu để bảo mật tài khoản.\n\n'
                'Trân trọng,\nEduTutor'
            ),
            from_email=settings.DEFAULT_FROM_EMAIL,
            to=[tutor.email],
        ).send(fail_silently=False)
    except Exception:
        logger.exception('Could not send newly created tutor credentials: tutor_id=%s', tutor.id)
        messages.warning(
            request,
            'Tạo gia sư thành công nhưng chưa gửi được email. '
            'Tài khoản vẫn dùng được; hãy kiểm tra SMTP hoặc dùng nút Gửi thông tin đăng nhập.',
        )
        return redirect('management-page', module='tutors')
    return _tutor_redirect(request, 'Tạo gia sư và gửi thông tin đăng nhập thành công.')


def tutor_edit(request, slug):
    if request.method != 'POST':
        return redirect('management-page', module='tutors')
    tutor = Tutor.objects(slug=slug).first()
    if tutor is None:
        return _tutor_redirect(request, 'Không tìm thấy gia sư.', error=True)
    try:
        values = _tutor_form_values(request, tutor)
        assert_email_available(values['email'], exclude_kind='tutor', exclude_id=tutor.id)
        old_public_id = tutor.avatar_public_id
        for field in ('name', 'email', 'phone', 'headline', 'bio', 'education_level', 'experience_years', 'hourly_rate_min', 'hourly_rate_max', 'teaching_mode', 'status'):
            setattr(tutor, field, values[field])
        if values['avatar_upload']:
            asset = upload_tutor_avatar(values['avatar_upload'], tutor.slug)
            tutor.avatar, tutor.avatar_public_id = asset['secure_url'], asset['public_id']
        tutor.save()
        _save_tutor_relations(tutor, values)
        if values['avatar_upload'] and old_public_id and old_public_id != tutor.avatar_public_id:
            delete_asset(old_public_id)
    except (ValueError, ValidationError, NotUniqueError) as exc:
        return _tutor_redirect(request, error_text(exc, 'Không thể cập nhật gia sư.'), error=True)
    record_admin_activity(request, 'update', tutor)
    return _tutor_redirect(request, 'Cập nhật hồ sơ gia sư thành công.')


def tutor_send_credentials(request):
    """Reset selected tutor passwords and deliver the one-time credentials by email."""
    if request.method != 'POST':
        return JsonResponse({'ok': False, 'message': 'Phương thức không hợp lệ.'}, status=405)
    try:
        payload = json.loads(request.body or '{}')
    except (json.JSONDecodeError, UnicodeDecodeError):
        return JsonResponse({'ok': False, 'message': 'Dữ liệu gửi lên không hợp lệ.'}, status=400)

    slugs = payload.get('slugs')
    if not isinstance(slugs, list) or not slugs:
        return JsonResponse({'ok': False, 'message': 'Vui lòng chọn ít nhất một gia sư.'}, status=400)
    if len(slugs) > 50 or any(not isinstance(slug, str) or not slug for slug in slugs):
        return JsonResponse({'ok': False, 'message': 'Danh sách gia sư không hợp lệ.'}, status=400)

    tutors = list(Tutor.objects(slug__in=list(set(slugs))))
    if len(tutors) != len(set(slugs)):
        return JsonResponse({'ok': False, 'message': 'Có gia sư không còn tồn tại. Vui lòng tải lại trang.'}, status=404)

    sent_count = 0
    failed_names = []
    # Open SMTP once for the whole selection. The old ``send_mail`` call opened
    # a new connection for every tutor, making a multi-recipient action appear
    # frozen even though it was still sending in the request.
    connection = get_connection(fail_silently=False)
    try:
        connection.open()
        for tutor in tutors:
            temporary_password = _random_tutor_password()
            try:
                EmailMessage(
                    subject='Thông tin đăng nhập tài khoản gia sư EduTutor',
                    body=(
                        f'Xin chào {tutor.name},\n\n'
                        'Tài khoản gia sư EduTutor của bạn đã được thiết lập.\n'
                        f'Email đăng nhập: {tutor.email}\n'
                        f'Mật khẩu tạm thời: {temporary_password}\n\n'
                        'Nếu bạn nhận nhiều email, chỉ sử dụng email mới nhất. '
                        'Mỗi lần cấp lại thông tin đăng nhập sẽ vô hiệu hóa mật khẩu trước đó.\n\n'
                        'Vui lòng đăng nhập và đổi mật khẩu ngay sau khi đăng nhập để bảo mật tài khoản. '
                        'Không chia sẻ thông tin này với bất kỳ ai.\n\n'
                        'Trân trọng,\nEduTutor'
                    ),
                    from_email=settings.DEFAULT_FROM_EMAIL,
                    to=[tutor.email],
                    connection=connection,
                ).send(fail_silently=False)
                tutor.set_password(temporary_password)
                tutor.must_change_password = True
                tutor.token_version = (tutor.token_version or 1) + 1
                tutor.save()
                record_admin_activity(request, 'reset_password', tutor)
                sent_count += 1
            except Exception:
                logger.exception('Could not send tutor credentials email: tutor_id=%s', tutor.id)
                failed_names.append(tutor.name)
    except Exception:
        logger.exception('Could not open SMTP connection for tutor credentials.')
        failed_names = [tutor.name for tutor in tutors]
    finally:
        connection.close()

    if not sent_count:
        return JsonResponse({'ok': False, 'message': 'Không thể gửi email. Vui lòng kiểm tra cấu hình SMTP rồi thử lại.'}, status=503)
    message = f'Đã gửi thông tin đăng nhập cho {sent_count} gia sư.'
    if failed_names:
        message += f' Không gửi được cho {len(failed_names)} gia sư; mật khẩu của họ không thay đổi.'
    return JsonResponse({'ok': True, 'message': message})


def tutor_delete(request, slug):
    if request.method != 'POST':
        return JsonResponse({'ok': False, 'message': 'Phương thức không hợp lệ.'}, status=405)
    if not _require_super_admin(request):
        return JsonResponse({'ok': False, 'message': 'Chỉ Super Admin mới được xóa gia sư.'}, status=403)
    tutor = Tutor.objects(slug=slug).first()
    if tutor is None:
        return JsonResponse({'ok': False, 'message': 'Không tìm thấy gia sư.'}, status=404)

    if has_money_history(tutor=tutor):
        return JsonResponse({'ok': False, 'message': (
            'Gia sư này đã có thanh toán nên không thể xóa (sẽ mất lịch sử tiền). '
            'Hãy chuyển sang Inactive.'
        )}, status=409)

    delete_asset(tutor.avatar_public_id)
    summary = delete_tutor_cascade(tutor)
    record_admin_activity(request, 'delete', tutor)
    return JsonResponse({
        'ok': True,
        'deleted': True,
        'message': (
            'Đã xóa gia sư và toàn bộ dữ liệu liên quan '
            f"({summary['lessons']} buổi học, {summary['payments']} thanh toán, "
            f"{summary['applications']} hồ sơ ứng tuyển)."
        ),
    })


def tutor_toggle_status(request, slug):
    """Activate/deactivate a tutor without exposing a free-form status API."""
    if request.method != 'POST':
        return JsonResponse({'ok': False, 'message': 'Phương thức không hợp lệ.'}, status=405)
    tutor = Tutor.objects(slug=slug).first()
    if tutor is None:
        return JsonResponse({'ok': False, 'message': 'Không tìm thấy gia sư.'}, status=404)
    if tutor.is_trial:
        return JsonResponse({
            'ok': False,
            'message': 'Đây là tài khoản dạy thử; hãy xử lý ở bước Dạy thử/Tiếp nhận gia sư.',
        }, status=409)

    tutor.status = (
        Tutor.STATUS_INACTIVE
        if tutor.status == Tutor.STATUS_ACTIVE else Tutor.STATUS_ACTIVE
    )
    tutor.save()
    record_admin_activity(request, 'toggle_status', tutor)
    label = 'Active' if tutor.status == Tutor.STATUS_ACTIVE else 'Inactive'
    return JsonResponse({
        'ok': True,
        'status': label,
        'status_code': tutor.status,
        'message': (
            'Đã mở lại quyền hoạt động cho gia sư.'
            if tutor.status == Tutor.STATUS_ACTIVE
            else 'Đã tạm ngưng gia sư. Gia sư không thể được chọn cho các buổi học mới.'
        ),
    })


def _tutor_application_redirect(request, module, message=None, *, error=False, warning=False):
    if message:
        if error:
            messages.error(request, message)
        elif warning:
            messages.warning(request, message)
        else:
            messages.success(request, message)
    return redirect('management-page', module=module)


def _get_tutor_application(application_id):
    application = TutorApplication.objects(id=application_id).first()
    if application is None:
        raise ValueError('Không tìm thấy hồ sơ ứng viên.')
    return application


def _send_application_feedback_safely(request, application, feedback_type, *, note='', schedule=None):
    """Email failure must not undo a status decision already saved in MongoDB."""
    try:
        _tutor_application_feedback(application, feedback_type, note=note, schedule=schedule)
    except Exception:
        logger.exception(
            'Could not send tutor application feedback: application_id=%s type=%s',
            application.id, feedback_type,
        )
        messages.warning(
            request,
            'Đã lưu trạng thái hồ sơ nhưng chưa gửi được email. Vui lòng kiểm tra SMTP rồi gửi lại thông báo.',
        )
        return False
    return True


def _docx_preview_html(content):
    """Render a DOCX CV as safe, read-only HTML for browser preview."""
    from docx import Document

    document = Document(BytesIO(content))
    blocks = []
    for paragraph in document.paragraphs:
        text = (paragraph.text or '').strip()
        if not text:
            continue
        escaped = html_module.escape(text)
        style_name = (getattr(paragraph.style, 'name', '') or '').lower()
        tag = 'h2' if 'heading' in style_name else 'p'
        blocks.append(f'<{tag}>{escaped}</{tag}>')
    for table in document.tables:
        rows = []
        for table_row in table.rows:
            cells = ''.join(f'<td>{html_module.escape(cell.text or "")}</td>' for cell in table_row.cells)
            rows.append(f'<tr>{cells}</tr>')
        if rows:
            blocks.append('<table>' + ''.join(rows) + '</table>')
    if not blocks:
        blocks.append('<p>CV không có nội dung văn bản để xem trước.</p>')
    return (
        '<!doctype html><html lang="vi"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        '<title>Xem CV EduTutor</title><style>'
        'body{max-width:860px;margin:32px auto;padding:0 24px;color:#17233b;'
        'font:16px/1.65 Arial,sans-serif}h1{font-size:24px;margin-bottom:24px}'
        'h2{font-size:20px;margin:20px 0 8px}p{margin:8px 0}table{width:100%;'
        'margin:16px 0;border-collapse:collapse}td{padding:8px;border:1px solid #dbe4f0;'
        'vertical-align:top}</style></head><body><h1>Xem CV ứng viên</h1>'
        + ''.join(blocks) + '</body></html>'
    )


def tutor_application_document(request, application_id, document_type):
    """Proxy an uploaded Cloudinary document with an inline disposition.

    Cloudinary raw assets often return ``attachment`` even for a PDF. Serving
    the already-uploaded file through this authenticated endpoint lets the
    browser open PDFs/images in a tab while keeping the CV URL private to
    Admins. DOCX files are converted to a safe read-only HTML preview because
    browsers do not render DOCX natively.
    """
    fields = {
        'cv': ('cv_file', 'CV'),
        'id-card': ('id_card_file', 'CCCD'),
        'education': ('education_proof_file', 'Bằng cấp'),
    }
    field_info = fields.get(document_type)
    if field_info is None:
        return HttpResponse('Loại tài liệu không hợp lệ.', status=404)
    application = TutorApplication.objects(id=application_id).first()
    if application is None:
        return HttpResponse('Không tìm thấy hồ sơ ứng viên.', status=404)
    url = getattr(application, field_info[0], None)
    if not url:
        return HttpResponse('Tài liệu chưa được đính kèm.', status=404)
    parsed = urlparse(url)
    cloud_name = getattr(settings, 'CLOUDINARY_CLOUD_NAME', '')
    allowed_hosts = {'res.cloudinary.com'}
    if cloud_name:
        allowed_hosts.add(f'{cloud_name}.res.cloudinary.com')
    if parsed.scheme != 'https' or parsed.hostname not in allowed_hosts:
        return HttpResponse('Tài liệu không nằm trong kho lưu trữ hợp lệ.', status=400)
    try:
        request_headers = {'User-Agent': 'EduTutor-admin-document-preview/1.0'}
        source = application_document_fetch_url(url)
        with urlopen(UrlRequest(source, headers=request_headers), timeout=10) as remote:
            content = remote.read(6 * 1024 * 1024 + 1)
            content_type = remote.headers.get_content_type()
        if len(content) > 6 * 1024 * 1024:
            return HttpResponse('Tài liệu vượt quá giới hạn xem trước.', status=413)
    except Exception:
        logger.exception('Could not preview tutor application document: application_id=%s', application_id)
        return HttpResponse('Không thể mở tài liệu lúc này.', status=502)
    suffix = PurePosixPath(parsed.path).suffix.lower()
    guessed_type = mimetypes.guess_type(parsed.path)[0]
    is_docx = suffix == '.docx' or content_type in (
        'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
    )
    if not is_docx and content.startswith(b'PK'):
        try:
            with zipfile.ZipFile(BytesIO(content)) as archive:
                is_docx = (
                    '[Content_Types].xml' in archive.namelist()
                    and 'word/document.xml' in archive.namelist()
                )
        except zipfile.BadZipFile:
            is_docx = False
    if is_docx:
        try:
            response = HttpResponse(_docx_preview_html(content), content_type='text/html; charset=utf-8')
        except Exception:
            logger.exception('Could not render DOCX tutor application document: application_id=%s', application_id)
            return HttpResponse('CV DOCX không thể hiển thị xem trước.', status=422)
        response['Content-Disposition'] = 'inline; filename="CV.html"'
        response['X-Content-Type-Options'] = 'nosniff'
        response['Content-Security-Policy'] = "sandbox; default-src 'none'; style-src 'unsafe-inline'"
        return response
    # The remote Content-Type is attacker-influenced (applicants upload these
    # files anonymously). Decide the type from magic bytes and serve only
    # formats that cannot execute script (no HTML/SVG).
    if content.startswith(b'%PDF-'):
        content_type = 'application/pdf'
    elif content.startswith(b'\x89PNG\r\n\x1a\n'):
        content_type = 'image/png'
    elif content.startswith(b'\xff\xd8\xff'):
        content_type = 'image/jpeg'
    elif content.startswith(b'RIFF') and content[8:12] == b'WEBP':
        content_type = 'image/webp'
    else:
        return HttpResponse('Định dạng tài liệu không được hỗ trợ xem trước.', status=415)
    extension = {'application/pdf': '.pdf', 'image/png': '.png', 'image/jpeg': '.jpg', 'image/webp': '.webp'}[content_type]
    response = HttpResponse(content, content_type=content_type)
    response['Content-Disposition'] = f'inline; filename="{field_info[1]}{extension}"'
    response['X-Content-Type-Options'] = 'nosniff'
    return response


def tutor_application_review(request, application_id):
    """Move a new application into review or reject it with a Vietnamese email."""
    if request.method != 'POST':
        return _tutor_application_redirect(request, 'tutor-approvals')
    try:
        application = _get_tutor_application(application_id)
        decision = request.POST.get('decision', '').strip().lower()
        note = request.POST.get('note', '').strip()
        if decision not in ('reviewing', 'rejected'):
            raise ValueError('Quyết định duyệt hồ sơ không hợp lệ.')
        if len(note) > 2000:
            raise ValueError('Ghi chú không được vượt quá 2.000 ký tự.')
        if application.status != 'pending':
            raise ValueError('Hồ sơ này đã được xử lý, không thể gửi lại quyết định.')
        if decision == 'rejected' and not note:
            raise ValueError('Vui lòng nhập lý do từ chối hồ sơ trước khi gửi email.')
        if decision == 'reviewing':
            application.status = 'reviewing'
            application.workflow_stage = TutorApplication.WORKFLOW_INTERVIEW
            application.rejected_reason = None
            application.decision_note = note or None
            feedback_type = 'review'
            success_message = 'Đã chuyển hồ sơ sang bước phỏng vấn và gửi email thông báo cho ứng viên.'
        else:
            application.status = 'rejected'
            application.workflow_stage = TutorApplication.WORKFLOW_COMPLETED
            application.rejected_reason = note or 'Hồ sơ chưa phù hợp với yêu cầu tuyển dụng.'
            application.decision_note = note or None
            feedback_type = 'rejected'
            success_message = 'Đã từ chối hồ sơ và gửi email phản hồi cho ứng viên.'
        application.reviewed_by = request.admin_account
        application.reviewed_at = datetime.now(timezone.utc)
        application.save()
        record_admin_activity(request, 'update', application)
    except (ValueError, ValidationError) as exc:
        return _tutor_application_redirect(request, 'tutor-approvals', error_text(exc), error=True)

    _send_application_feedback_safely(request, application, feedback_type, note=note)
    # A rejection ends the process here, so stay on the screening queue.
    return _tutor_application_redirect(
        request, 'tutor-interviews' if decision == 'reviewing' else 'tutor-approvals', success_message,
    )


def tutor_application_delete(request, application_id):
    """Delete one tutor application from the recruitment queues."""
    if request.method != 'POST':
        return JsonResponse({'ok': False, 'message': 'Phương thức không hợp lệ.'}, status=405)
    application = TutorApplication.objects(id=application_id).first()
    if application is None:
        return JsonResponse({'ok': False, 'message': 'Không tìm thấy hồ sơ ứng viên.'}, status=404)
    applicant_name = application.name or 'hồ sơ ứng viên'
    record_admin_activity(request, 'delete', application)
    documents = [application.cv_file, application.id_card_file, application.education_proof_file]
    _discard_trial_tutor(application)
    application.delete()
    # Files go only after the record is gone; cleanup failures never undo the delete.
    delete_tutor_application_documents([url for url in documents if url])
    return JsonResponse({'ok': True, 'message': f'Đã xóa {applicant_name} khỏi danh sách tuyển dụng.'})


def tutor_application_schedule(request, application_id):
    """Schedule the current recruitment event and notify the applicant by email."""
    if request.method != 'POST':
        return _tutor_application_redirect(request, 'tutor-interviews')
    redirect_module = 'tutor-interviews'
    try:
        application = _get_tutor_application(application_id)
        stage = request.POST.get('stage', '').strip().lower()
        if stage not in (TutorApplication.WORKFLOW_INTERVIEW, TutorApplication.WORKFLOW_TRIAL):
            raise ValueError('Bước tuyển dụng không hợp lệ.')
        if application.status in ('approved', 'rejected'):
            raise ValueError('Hồ sơ này đã có kết quả, không thể xếp lại lịch.')
        current_stage = _tutor_application_stage(application)
        if current_stage == TutorApplication.WORKFLOW_APPLICATION:
            raise ValueError('Hồ sơ mới nộp, vui lòng duyệt hồ sơ trước khi xếp lịch.')
        if stage == TutorApplication.WORKFLOW_INTERVIEW:
            if current_stage not in (TutorApplication.WORKFLOW_REVIEW, TutorApplication.WORKFLOW_INTERVIEW):
                raise ValueError('Hồ sơ này đã qua bước phỏng vấn, không thể xếp lại lịch phỏng vấn.')
        else:
            redirect_module = 'tutor-trials'
            if current_stage != TutorApplication.WORKFLOW_TRIAL:
                raise ValueError('Chỉ ứng viên đã đạt phỏng vấn mới được xếp lịch dạy thử.')
        scheduled_at = _parse_tutor_application_datetime(request.POST.get('scheduled_at'))
        mode = request.POST.get('mode', '').strip().lower()
        if mode not in ('online', 'offline'):
            raise ValueError('Hình thức phỏng vấn/dạy thử không hợp lệ.')
        location = request.POST.get('location', '').strip()
        if not location:
            raise ValueError('Vui lòng nhập đường dẫn trực tuyến hoặc địa điểm tổ chức.')
        if len(location) > 500:
            raise ValueError('Đường dẫn hoặc địa điểm không được vượt quá 500 ký tự.')
        note = request.POST.get('note', '').strip()
        if len(note) > 2000:
            raise ValueError('Ghi chú không được vượt quá 2.000 ký tự.')
        application.status = 'reviewing'
        application.workflow_stage = stage
        application.reviewed_by = request.admin_account
        application.reviewed_at = application.reviewed_at or datetime.now(timezone.utc)
        if stage == TutorApplication.WORKFLOW_INTERVIEW:
            application.interview_at = scheduled_at
            application.interview_mode = mode
            application.interview_location = location or None
            application.interview_note = note or None
            feedback_type = 'interview'
        else:
            application.trial_at = scheduled_at
            application.trial_mode = mode
            application.trial_location = location or None
            application.trial_note = note or None
            subject_id = request.POST.get('trial_subject_id', '').strip()
            trial_subject = None
            if subject_id:
                trial_subject = Subject.objects(id=int(subject_id), status=1).first() if subject_id.isdigit() else None
                if trial_subject is None:
                    raise ValueError('Môn dạy thử không hợp lệ.')
            trial_level = request.POST.get('trial_level', '').strip()
            trial_topic = request.POST.get('trial_topic', '').strip()
            trial_attendees = request.POST.get('trial_attendees', '').strip()
            if len(trial_level) > 150 or len(trial_topic) > 2000 or len(trial_attendees) > 500:
                raise ValueError('Cấp lớp tối đa 150, nội dung tối đa 2.000 và người dự tối đa 500 ký tự.')
            application.trial_subject = trial_subject
            application.trial_level = trial_level or None
            application.trial_topic = trial_topic or None
            application.trial_attendees = trial_attendees or None
            feedback_type = 'trial'
        application.save()
        if stage == TutorApplication.WORKFLOW_TRIAL:
            _sync_trial_account_expiry(application)
        record_admin_activity(request, 'update', application)
    except (ValueError, ValidationError) as exc:
        return _tutor_application_redirect(request, redirect_module, error_text(exc), error=True)

    _send_application_feedback_safely(request, application, feedback_type, note=note, schedule=scheduled_at)
    label = 'phỏng vấn' if feedback_type == 'interview' else 'dạy thử'
    return _tutor_application_redirect(request, redirect_module, f'Đã xếp lịch {label} và gửi email cho ứng viên.')


def tutor_application_decision(request, application_id):
    """Record an interview result or the final trial result."""
    if request.method != 'POST':
        return _tutor_application_redirect(request, 'tutor-interviews')
    redirect_module = 'tutor-interviews'
    try:
        application = _get_tutor_application(application_id)
        decision = request.POST.get('decision', '').strip().lower()
        note = request.POST.get('note', '').strip()
        if decision not in ('approved', 'rejected'):
            raise ValueError('Kết quả tuyển dụng không hợp lệ.')
        if len(note) > 2000:
            raise ValueError('Ghi chú không được vượt quá 2.000 ký tự.')
        current_stage = _tutor_application_stage(application)
        submitted_stage = request.POST.get('stage', '').strip().lower()
        if submitted_stage and submitted_stage != current_stage:
            raise ValueError('Hồ sơ đã chuyển sang bước khác, vui lòng tải lại trang trước khi xử lý.')
        if current_stage not in (TutorApplication.WORKFLOW_INTERVIEW, TutorApplication.WORKFLOW_TRIAL):
            raise ValueError('Hồ sơ này không còn ở bước phỏng vấn hoặc dạy thử.')
        redirect_module = (
            'tutor-trials'
            if current_stage == TutorApplication.WORKFLOW_TRIAL
            else 'tutor-interviews'
        )
        if application.status != 'reviewing':
            raise ValueError('Hồ sơ này đã có kết quả, không thể xử lý lại.')
        if decision == 'rejected' and not note:
            raise ValueError('Vui lòng nhập lý do không đạt trước khi gửi email.')
        if decision == 'approved':
            scheduled_value = (
                application.interview_at
                if current_stage == TutorApplication.WORKFLOW_INTERVIEW
                else application.trial_at
            )
            schedule_label = (
                'phỏng vấn'
                if current_stage == TutorApplication.WORKFLOW_INTERVIEW
                else 'dạy thử'
            )
            _validate_tutor_application_event_started(scheduled_value, schedule_label)
        application.decision_note = note or None
        application.reviewed_by = request.admin_account
        application.reviewed_at = datetime.now(timezone.utc)
        if current_stage == TutorApplication.WORKFLOW_INTERVIEW and decision == 'approved':
            application.status = 'reviewing'
            application.workflow_stage = TutorApplication.WORKFLOW_TRIAL
            application.rejected_reason = None
            feedback_type = 'interview_passed'
            redirect_module = 'tutor-trials'
            success_message = 'Đã đánh dấu đạt phỏng vấn và chuyển hồ sơ sang Dạy thử. Email đã được gửi cho ứng viên.'
        elif decision == 'approved':
            application.status = 'approved'
            application.workflow_stage = TutorApplication.WORKFLOW_ONBOARDING
            application.onboarding_status = 'pending'
            feedback_type = 'approved'
            redirect_module = 'tutor-onboarding'
            success_message = 'Đã đánh dấu ứng viên đạt dạy thử và chuyển sang Tiếp nhận gia sư. Email đã được gửi.'
        else:
            _discard_trial_tutor(application)
            application.status = 'rejected'
            application.workflow_stage = TutorApplication.WORKFLOW_COMPLETED
            application.rejected_reason = note or (
                'Kết quả phỏng vấn chưa đạt.'
                if current_stage == TutorApplication.WORKFLOW_INTERVIEW
                else 'Kết quả dạy thử chưa đạt.'
            )
            feedback_type = 'rejected'
            success_message = 'Đã đánh dấu ứng viên không đạt và gửi email phản hồi.'
        application.save()
        record_admin_activity(request, 'update', application)
    except (ValueError, ValidationError) as exc:
        return _tutor_application_redirect(request, redirect_module, error_text(exc), error=True)

    _send_application_feedback_safely(request, application, feedback_type, note=note)
    return _tutor_application_redirect(request, redirect_module, success_message)


def _create_tutor_from_application(application):
    """Create the minimal login account; profile/subject details remain editable."""
    existing = Tutor.objects(email=application.email).first()
    if existing is not None and existing.is_trial:
        # Promote the limited trial login to the real tutor account with a
        # fresh temporary password (the trial password is never reused).
        temporary_password = _random_tutor_password()
        existing.status = Tutor.STATUS_ACTIVE
        existing.is_verified = True
        existing.trial_expires_at = None
        existing.set_password(temporary_password)
        existing.must_change_password = True
        existing.token_version = (existing.token_version or 1) + 1
        existing.save()
        return existing, temporary_password
    if existing is not None:
        return existing, None
    assert_email_available(application.email)
    temporary_password = _random_tutor_password()
    tutor = Tutor(
        slug=_catalogue_slug(Tutor, application.name, 'tutor'),
        name=application.name,
        email=application.email,
        phone=application.phone or None,
        teaching_mode='both',
        status=Tutor.STATUS_ACTIVE,
        # The candidate passed screening, interview and trial, so the account
        # ranks like an admin-created (verified) tutor.
        is_verified=True,
    )
    tutor.set_password(temporary_password)
    tutor.must_change_password = True
    tutor.save()
    return tutor, temporary_password


def _send_tutor_credentials_email(tutor, temporary_password):
    EmailMessage(
        subject='Thông tin tài khoản gia sư EduTutor',
        body=(
            f'Xin chào {tutor.name},\n\n'
            'Hồ sơ tuyển dụng của bạn đã đạt và tài khoản gia sư EduTutor đã được tạo.\n'
            f'Email đăng nhập: {tutor.email}\n'
            f'Mật khẩu tạm thời: {temporary_password}\n\n'
            'Nếu bạn nhận nhiều email, chỉ sử dụng email mới nhất. '
            'Mỗi lần cấp lại thông tin đăng nhập sẽ vô hiệu hóa mật khẩu trước đó.\n\n'
            'Vui lòng đăng nhập và đổi mật khẩu ngay lần đầu sử dụng. '
            'Sau đó bổ sung môn dạy, khu vực và thông tin chuyên môn trong hồ sơ.\n\n'
            'Trân trọng,\nEduTutor'
        ),
        from_email=settings.DEFAULT_FROM_EMAIL,
        to=[tutor.email],
    ).send(fail_silently=False)


TRIAL_ACCOUNT_DAYS = 7


def _trial_tutor_of(application):
    """Return the application's trial login, or None if absent/dangling."""
    try:
        return application.trial_tutor
    except DoesNotExist:
        return None


def _trial_subject_of(application):
    try:
        return application.trial_subject
    except DoesNotExist:
        return None


def _trial_account_label(application):
    tutor = _trial_tutor_of(application)
    if tutor is None:
        return 'Chưa cấp'
    expires = _as_vietnam_time(tutor.trial_expires_at).strftime('%d/%m/%Y %H:%M') if tutor.trial_expires_at else '-'
    return f'Hết hạn {expires}' if not tutor.trial_has_expired() else f'Đã hết hạn {expires}'


def _sync_trial_account_expiry(application):
    """Keep the trial login's deadline in step when the trial is rescheduled."""
    tutor = _trial_tutor_of(application)
    if tutor is not None and tutor.is_trial and application.trial_at:
        trial_at = application.trial_at
        if trial_at.tzinfo is None:
            trial_at = trial_at.replace(tzinfo=timezone.utc)
        tutor.trial_expires_at = trial_at + timedelta(days=TRIAL_ACCOUNT_DAYS)
        tutor.save()


def _discard_trial_tutor(application):
    """Delete the limited trial login and anything it created; True if one was removed."""
    tutor = _trial_tutor_of(application)
    application.trial_tutor = None
    if tutor is None or not tutor.is_trial:
        return False
    tutor_id = int(tutor.id)
    TutorSubject.objects(tutor=tutor).delete()
    TutorTeachingArea.objects(tutor=tutor).delete()
    TutorAvailability.objects(tutor=tutor).delete()
    NotificationDelivery.objects(recipient_type='tutor', recipient_id=tutor_id).delete()
    revoke_auth_tokens('tutor', tutor_id)
    avatar_public_id = tutor.avatar_public_id
    tutor.delete()
    delete_asset(avatar_public_id)
    return True


def _send_trial_account_email(tutor, temporary_password, trial_at):
    when = _as_vietnam_time(trial_at).strftime('%H:%M ngày %d/%m/%Y')
    expires = _as_vietnam_time(tutor.trial_expires_at).strftime('%H:%M ngày %d/%m/%Y')
    EmailMessage(
        subject='Tài khoản dạy thử gia sư EduTutor',
        body=(
            f'Xin chào {tutor.name},\n\n'
            f'EduTutor đã cấp tài khoản dạy thử cho buổi dạy thử lúc {when}.\n'
            f'Email đăng nhập: {tutor.email}\n'
            f'Mật khẩu tạm thời: {temporary_password}\n\n'
            'Tài khoản dạy thử có giới hạn: bạn có thể đăng nhập, đổi mật khẩu và hoàn thiện hồ sơ, '
            'nhưng chưa xuất hiện công khai và chưa nhận lớp hay đề xuất đổi môn.\n'
            f'Tài khoản tự hết hạn lúc {expires}. Nếu đạt, EduTutor sẽ cấp tài khoản gia sư chính thức.\n\n'
            'Vui lòng đổi mật khẩu ngay lần đăng nhập đầu tiên. '
            'Nếu bạn nhận nhiều email, chỉ dùng email mới nhất.\n\n'
            'Trân trọng,\nEduTutor'
        ),
        from_email=settings.DEFAULT_FROM_EMAIL,
        to=[tutor.email],
    ).send(fail_silently=False)


def tutor_application_trial_account(request, application_id):
    """Issue (or re-issue) the limited login a candidate uses during the trial round."""
    if request.method != 'POST':
        return _tutor_application_redirect(request, 'tutor-trials')
    try:
        application = _get_tutor_application(application_id)
        if application.status != 'reviewing' or _tutor_application_stage(application) != TutorApplication.WORKFLOW_TRIAL:
            raise ValueError('Chỉ cấp tài khoản dạy thử cho ứng viên đang ở bước Dạy thử.')
        if application.trial_at is None:
            raise ValueError('Vui lòng xếp lịch dạy thử trước khi cấp tài khoản.')
        temporary_password = _random_tutor_password()
        tutor = _trial_tutor_of(application)
        created = tutor is None or not tutor.is_trial
        if created:
            assert_email_available(application.email)
            tutor = Tutor(
                slug=_catalogue_slug(Tutor, application.name, 'tutor'),
                name=application.name, email=application.email, phone=application.phone or None,
                teaching_mode='both', status=Tutor.STATUS_TRIAL, is_verified=False,
            )
        else:
            tutor.token_version = (tutor.token_version or 1) + 1
        tutor.set_password(temporary_password)
        tutor.must_change_password = True
        trial_at = application.trial_at
        if trial_at.tzinfo is None:
            trial_at = trial_at.replace(tzinfo=timezone.utc)
        tutor.trial_expires_at = trial_at + timedelta(days=TRIAL_ACCOUNT_DAYS)
        tutor.save()
        application.trial_tutor = tutor
        application.save()
        record_admin_activity(request, 'create' if created else 'update', tutor)
    except (ValueError, ValidationError, NotUniqueError) as exc:
        return _tutor_application_redirect(request, 'tutor-trials', error_text(exc, 'Không thể cấp tài khoản dạy thử.'), error=True)

    try:
        _send_trial_account_email(tutor, temporary_password, application.trial_at)
    except Exception:
        logger.exception('Could not send trial account credentials: tutor_id=%s', tutor.id)
        return _tutor_application_redirect(
            request, 'tutor-trials',
            'Đã cấp tài khoản dạy thử nhưng chưa gửi được email. Hãy kiểm tra SMTP rồi bấm gửi lại.',
            warning=True,
        )
    return _tutor_application_redirect(
        request, 'tutor-trials',
        'Đã cấp tài khoản dạy thử và gửi mật khẩu tạm qua email.' if created
        else 'Đã gửi lại tài khoản dạy thử với mật khẩu tạm mới.',
    )


def tutor_application_onboarding(request, application_id):
    """Create/link the tutor login and update the final hand-off status."""
    if request.method != 'POST':
        return _tutor_application_redirect(request, 'tutor-onboarding')
    try:
        application = _get_tutor_application(application_id)
        status = request.POST.get('onboarding_status', '').strip().lower()
        action = request.POST.get('action', 'status').strip().lower()
        if status not in ('processing', 'completed'):
            raise ValueError('Trạng thái tiếp nhận không hợp lệ.')
        if application.status != 'approved':
            raise ValueError('Chỉ ứng viên đã đạt mới được đưa vào tiếp nhận.')
        if action == 'create_account' or (
            status == 'processing' and not getattr(application, 'onboarded_tutor', None)
        ):
            tutor, temporary_password = _create_tutor_from_application(application)
            # The trial already proved one subject; without it the new tutor
            # is public but shows up under no subject.
            subject = _trial_subject_of(application)
            if subject is not None and TutorSubject.objects(tutor=tutor).first() is None:
                TutorSubject(tutor=tutor, subject=subject, level=application.trial_level or None).save()
            application.onboarded_tutor = tutor
            application.trial_tutor = None
            application.onboarding_status = 'processing'
            application.workflow_stage = TutorApplication.WORKFLOW_ONBOARDING
            application.save()
            record_admin_activity(request, 'create' if temporary_password else 'update', tutor)
            if temporary_password:
                try:
                    _send_tutor_credentials_email(tutor, temporary_password)
                except Exception:
                    logger.exception('Could not send onboarding credentials: tutor_id=%s', tutor.id)
                    messages.warning(
                        request,
                        'Đã tạo tài khoản gia sư nhưng chưa gửi được email mật khẩu. Hãy kiểm tra SMTP rồi gửi lại thông tin đăng nhập.',
                    )
            else:
                _send_application_feedback_safely(request, application, 'onboarding')
            return _tutor_application_redirect(request, 'tutor-onboarding', 'Đã tạo tài khoản và chuyển hồ sơ sang bước tiếp nhận.')
        if status == 'completed' and not getattr(application, 'onboarded_tutor', None):
            raise ValueError('Vui lòng tạo tài khoản gia sư trước khi đánh dấu hoàn tất.')
        application.onboarding_status = status
        application.workflow_stage = (
            TutorApplication.WORKFLOW_COMPLETED
            if status == 'completed' else TutorApplication.WORKFLOW_ONBOARDING
        )
        application.save()
        record_admin_activity(request, 'update', application)
    except (ValueError, ValidationError) as exc:
        return _tutor_application_redirect(request, 'tutor-onboarding', error_text(exc), error=True)

    if status == 'processing':
        _send_application_feedback_safely(request, application, 'onboarding')
    return _tutor_application_redirect(request, 'tutor-onboarding', 'Đã cập nhật trạng thái tiếp nhận gia sư.')


def management_page(request, module):
    if not can_view(request.admin_account, module):
        messages.error(request, 'Bạn chưa được cấp quyền xem mục này.')
        return redirect('dashboard-slash')
    if module == 'contacts':
        from core.admin_contacts import contacts
        return contacts(request)
    if module == 'activity-logs':
        return activity_logs(request)
    if module == 'administrators':
        config = _administrator_page_config()
    elif module == 'roles-permissions':
        config = _roles_permissions_page_config()
    elif module == 'blog':
        config = _blog_page_config(request.GET.get('tab', 'posts'))
    elif module == 'slides':
        config = _slides_page_config()
    elif module == 'locations':
        config = _location_page_config(request.GET.get('tab', 'provinces'))
    elif module == 'tutors':
        config = _tutors_page_config()
    elif module == 'notifications':
        config = notification_page_config()
    elif module == 'subjects':
        config = subject_page_config()
    elif module == 'schedules':
        config = schedule_page_config()
    elif module == 'classes':
        config = classes_page_config()
    elif module == 'payments':
        config = payment_page_config()
    elif module == 'tutor-requests':
        config = tutor_request_page_config(request.GET.get('tab', 'all'))
    elif module == 'reviews-complaints':
        config = reviews_complaints_page_config()
    else:
        config = _recruitment_page_config(module) or MANAGEMENT_PAGES.get(module)
    if config is None:
        return page_not_found(request)
    if module == 'administrators' and not is_unrestricted(request.admin_account):
        # A limited account only manages itself.
        own = [
            (record, row) for record, row in zip(config['records'], config['rows'])
            if record.id == request.admin_account.id
        ]
        config = {**config, 'records': [r for r, _ in own], 'rows': [r for _, r in own]}

    page = {
        **config,
        'key': module,
        'action_label': f"Thêm {config['singular']}",
        'can_manage': True,
        'can_create': True,
        'show_actions': False,
    }
    if module.startswith('tutor-') and module != 'tutor-requests':
        # These pages are database-backed listings.  Do not expose the old
        # front-end-only add/delete controls until their write workflow exists.
        page['can_manage'] = False
        page['can_create'] = False
    if module in ('tutor-candidates', 'tutor-approvals', 'tutor-interviews', 'tutor-trials', 'tutor-onboarding'):
        page['show_actions'] = True
    if module == 'roles-permissions':
        # A summary of the two fixed roles; permissions are granted per account
        # on the administrators page.
        page['can_manage'] = False
        page['can_create'] = False
    if module == 'classes':
        # Classes are derived from lesson schedules.  Add/edit/delete is done
        # on the schedule page so there is only one source of truth.
        page['can_manage'] = False
        page['can_create'] = False
    if module == 'schedules':
        # Lịch chính thức được sinh sau khi học viên đề xuất và gia sư chấp
        # nhận. Admin chỉ giám sát, không thay hai bên quyết định lịch.
        page['can_manage'] = False
        page['can_create'] = False
        # Cancelling is the exception: otherwise a lesson that will not happen
        # stays "scheduled" forever.
        page['show_actions'] = True
    if module == 'locations':
        page['can_manage'] = False
        page['can_create'] = False
        page['tabs'] = [
            {'label': 'Tỉnh & Thành phố', 'url': reverse('management-page', kwargs={'module': 'locations'}), 'active': config['tab'] == 'provinces'},
            {'label': 'Xã, Phường & Đặc khu', 'url': f"{reverse('management-page', kwargs={'module': 'locations'})}?tab=wards", 'active': config['tab'] == 'wards'},
        ]
    if module == 'tutor-jobs':
        page['can_manage'] = True
        page['can_create'] = True
        page['create_url'] = reverse('tutor-job-create')
    if module == 'tutor-requests':
        page['tabs'] = [
            {
                'label': 'Tất cả yêu cầu',
                'url': reverse('management-page', kwargs={'module': 'tutor-requests'}),
                'active': config.get('tab') == 'all',
            },
            {
                'label': 'Lớp đăng tìm gia sư',
                'url': f"{reverse('management-page', kwargs={'module': 'tutor-requests'})}?tab=class-postings",
                'active': config.get('tab') == 'class-postings',
            },
            {
                'label': 'Yêu cầu mời dạy trực tiếp',
                'url': f"{reverse('management-page', kwargs={'module': 'tutor-requests'})}?tab=direct-requests",
                'active': config.get('tab') == 'direct-requests',
            },
        ]
        if config.get('kind') in ('all-requests', 'class-postings'):
            page['can_manage'] = False
            page['can_create'] = False
        else:
            page['create_url'] = reverse('tutor-request-create')
    if module == 'reviews-complaints':
        page['can_create'] = False
    if module == 'tutors':
        page['can_create'] = True
        page['create_url'] = reverse('tutor-create')
        page['can_delete'] = request.admin_account.role == Admin.ROLE_SUPER_ADMIN
    if module == 'slides':
        page['create_url'] = reverse('banner-create')
    if module == 'notifications':
        page['create_url'] = reverse('notification-create')
    if module == 'subjects':
        page['create_url'] = reverse('subject-create')
    if module == 'payments':
        page['create_url'] = reverse('payment-generate')
        page['action_label'] = 'Lập hóa đơn tháng'
    if module == 'blog':
        page['tabs'] = [
            {'label': 'Bài viết', 'url': reverse('management-page', kwargs={'module': 'blog'}), 'active': config['tab'] == 'posts'},
            {'label': 'Danh mục Blog', 'url': f"{reverse('management-page', kwargs={'module': 'blog'})}?tab=categories", 'active': config['tab'] == 'categories'},
        ]
        page['create_url'] = reverse('blog-post-create') if config['tab'] == 'posts' else reverse('blog-category-create')
    if module == 'administrators':
        is_super_admin = request.admin_account.role == Admin.ROLE_SUPER_ADMIN
        # Every administrator can edit only their own account. Super Admins can
        # additionally create, delete and change another account's status.
        page['can_manage'] = True
        page['can_create'] = is_super_admin
        page['can_delete'] = is_super_admin
        page['can_toggle_status'] = is_super_admin
        page['create_url'] = reverse('administrator-create')
        page['permission_keys'] = list(ADMIN_PERMISSIONS)
        page['manager_options'] = [
            {'slug': admin.slug, 'name': admin.name}
            for admin in Admin.objects(role=Admin.ROLE_SUPER_ADMIN)
            if admin.slug
        ]
    page['columns'] = [{'key': key, 'label': label} for key, label in config['columns']]
    page['rows'] = []
    for index, values in enumerate(config['rows'], start=1):
        cells = []
        for (field, _), value in zip(config['columns'], values):
            tone = _management_status_tone(value) if field == 'status' else ''
            if module == 'notifications' and field == 'status':
                notification_status = config['records'][index - 1].status
                tone = 'success' if notification_status == 'sent' else 'warning'
            cells.append({
                'field': field,
                'value': value,
                'tone': tone,
            })
        # Most resources support the common edit/delete menu. Individual
        # modules can override these two flags below when an operation is not
        # allowed (for example a sent notification).  Leaving the flags unset
        # rendered them as ``false`` in the template, which produced an empty
        # action popover for banners and blog records.
        row = {
            'id': f'{module}-{index}',
            'cells': cells,
            'can_edit': page['can_manage'],
            'can_delete': page['can_manage'],
        }
        if module == 'administrators':
            admin = config['records'][index - 1]
            row.update({
                'id': admin.slug,
                'slug': admin.slug,
                'edit_url': reverse('administrator-edit', kwargs={'slug': admin.slug}),
                'delete_url': reverse('administrator-delete', kwargs={'slug': admin.slug}),
                'status_toggle_url': reverse('administrator-toggle-status', kwargs={'slug': admin.slug}),
                'avatar_url': admin.profile_image_url or (
                    reverse('administrator-avatar', kwargs={'slug': admin.slug})
                    if admin.profile_image else ''
                ),
                'role': admin.role,
                'permissions': ', '.join(admin.permissions or []),
                'managed_by_slug': admin.managed_by.slug if admin.managed_by else '',
                'status_code': str(admin.status),
                'is_current': admin.id == request.admin_account.id,
                'can_edit': is_super_admin or admin.id == request.admin_account.id,
                'can_delete': is_super_admin and admin.id != request.admin_account.id,
            })
        elif module == 'tutor-jobs':
            job = config['records'][index - 1]
            row.update({
                'id': job.slug,
                'slug': job.slug,
                'edit_url': reverse('tutor-job-edit', kwargs={'slug': job.slug}),
                'delete_url': reverse('tutor-job-delete', kwargs={'slug': job.slug}),
                'status_toggle_url': reverse('tutor-job-toggle-status', kwargs={'slug': job.slug}),
                'form_values': json.dumps({
                    'title': job.title,
                    'subject_id': _recruitment_reference_id(job.subject),
                    'province_id': _recruitment_reference_id(job.province),
                    'ward_id': _recruitment_reference_id(job.ward),
                    'grade': job.grade or '',
                    'budget_min': job.budget_min if job.budget_min is not None else '',
                    'budget_max': job.budget_max if job.budget_max is not None else '',
                    'schedule_expect': job.schedule_expect or '',
                    'teaching_mode': getattr(job, 'teaching_mode', 'both'),
                    'description': job.description,
                    'status': job.status,
                }),
            })
        elif module in ('tutor-candidates', 'tutor-approvals', 'tutor-interviews', 'tutor-trials', 'tutor-onboarding'):
            application = config['records'][index - 1]
            stage = _tutor_application_stage(application)
            application_id = int(application.id)
            recipient_details = _tutor_application_recipient(application)
            row.update({
                'id': str(application_id),
                'slug': str(application_id),
                'can_edit': False,
                'can_delete': False,
                'show_recruitment_actions': True,
                'stage_code': stage,
                'stage_label': _tutor_application_stage_label(stage),
                'review_url': reverse('tutor-application-review', kwargs={'application_id': application_id}),
                'schedule_url': reverse('tutor-application-schedule', kwargs={'application_id': application_id}),
                'decision_url': reverse('tutor-application-decision', kwargs={'application_id': application_id}),
                'delete_url': reverse('tutor-application-delete', kwargs={'application_id': application_id}),
                'onboarding_url': reverse('tutor-application-onboarding', kwargs={'application_id': application_id}),
                'trial_account_url': reverse('tutor-application-trial-account', kwargs={'application_id': application_id}),
                'trial_account_ready': bool(application.trial_at),
                'trial_subject_id': (lambda subject: int(subject.id) if subject else '')(_trial_subject_of(application)),
                'trial_level': application.trial_level or '',
                'trial_topic': application.trial_topic or '',
                'trial_attendees': application.trial_attendees or '',
                'trial_account_button': (
                    'Gửi lại tài khoản dạy thử' if _trial_tutor_of(application) else 'Cấp tài khoản dạy thử'
                ),
                'approval_url': f"{reverse('management-page', kwargs={'module': 'tutor-approvals'})}?application={application_id}",
                'cv_url': application.cv_file or '',
                'id_card_url': application.id_card_file or '',
                'education_url': application.education_proof_file or '',
                'cv_preview_url': reverse('tutor-application-document', kwargs={'application_id': application_id, 'document_type': 'cv'}),
                'id_card_preview_url': reverse('tutor-application-document', kwargs={'application_id': application_id, 'document_type': 'id-card'}),
                'education_preview_url': reverse('tutor-application-document', kwargs={'application_id': application_id, 'document_type': 'education'}),
                'form_values': json.dumps(
                    {'recruitment_recipient': recipient_details},
                    ensure_ascii=False,
                ),
                'interview_at_value': (
                    _as_vietnam_time(application.interview_at).strftime('%Y-%m-%dT%H:%M')
                    if application.interview_at else ''
                ),
                'interview_mode': getattr(application, 'interview_mode', None) or '',
                'interview_location': getattr(application, 'interview_location', None) or '',
                'trial_at_value': (
                    _as_vietnam_time(application.trial_at).strftime('%Y-%m-%dT%H:%M')
                    if application.trial_at else ''
                ),
                'trial_mode': (
                    getattr(application, 'trial_mode', None)
                    or getattr(application, 'interview_mode', None)
                    or ''
                ),
                'trial_location': (
                    getattr(application, 'trial_location', None)
                    or getattr(application, 'interview_location', None)
                    or ''
                ),
                'onboarding_status': getattr(application, 'onboarding_status', None) or 'pending',
            })
        elif module == 'tutor-requests' and config.get('kind') in ('all-requests', 'class-postings'):
            if config.get('kind') == 'all-requests':
                record = config['records'][index - 1]
                record_kind = config['record_kinds'][index - 1]
                if record_kind == 'job':
                    delete_url = reverse('tutor-job-delete', kwargs={'slug': record.slug})
                else:
                    delete_url = reverse('tutor-request-delete', kwargs={'request_id': record.id})
                row.update({
                    'can_edit': False,
                    'delete_url': delete_url,
                    'can_delete': True,
                })
                page['rows'].append(row)
                continue
            job = config['records'][index - 1]
            row.update({
                'id': job.slug,
                'slug': job.slug,
                'can_edit': False,
                'delete_url': reverse('tutor-job-delete', kwargs={'slug': job.slug}),
                'can_delete': True,
            })
        elif module == 'tutor-requests':
            tutor_request = config['records'][index - 1]
            row.update({
                'id': str(tutor_request.id),
                'slug': str(tutor_request.id),
                'edit_url': reverse('tutor-request-edit', kwargs={'request_id': tutor_request.id}),
                'delete_url': reverse('tutor-request-delete', kwargs={'request_id': tutor_request.id}),
                'form_values': json.dumps({
                    'student_id': _recruitment_reference_id(tutor_request.student),
                    'tutor_id': _recruitment_reference_id(tutor_request.tutor),
                    'subject_id': _recruitment_reference_id(tutor_request.subject),
                    'expected_schedule': tutor_request.expected_schedule or '',
                    'message': tutor_request.message or '',
                    'status': tutor_request.status,
                }),
                'can_edit': True,
                'can_delete': True,
            })
        elif module == 'reviews-complaints':
            feedback = config['records'][index - 1]
            row.update({
                'id': feedback['key'],
                'slug': feedback['key'],
                'role': feedback['kind'],
                'edit_url': reverse('review-complaint-update', kwargs={'record_key': feedback['key']}),
                'form_values': json.dumps({
                    'status': getattr(feedback['record'], 'status', 'visible'),
                    'response_message': (
                        getattr(feedback['record'], 'admin_reply', '') or ''
                        if feedback['kind'] == 'review'
                        else getattr(feedback['record'], 'answer', '') or getattr(feedback['record'], 'response_message', '') or ''
                    ),
                }),
                'can_edit': True,
                'can_delete': False,
            })
        elif module == 'tutors':
            tutor = config['records'][index - 1]
            subject_link = config['subject_links_by_tutor'].get(str(tutor.id))
            area_link = config['areas_by_tutor'].get(str(tutor.id))
            row.update({
                'id': tutor.slug,
                'slug': tutor.slug,
                'avatar_url': tutor.avatar or '',
                'edit_url': reverse('tutor-edit', kwargs={'slug': tutor.slug}),
                'delete_url': (
                    reverse('tutor-delete', kwargs={'slug': tutor.slug})
                    if request.admin_account.role == Admin.ROLE_SUPER_ADMIN else ''
                ),
                'status_toggle_url': reverse('tutor-toggle-status', kwargs={'slug': tutor.slug}),
                # The generic row-menu reads these explicit flags.  Without
                # them Django renders both values as false, so the menu opens
                # as an empty popup even though the edit/delete URLs exist.
                'can_edit': True,
                'can_delete': request.admin_account.role == Admin.ROLE_SUPER_ADMIN,
                'form_values': json.dumps({
                    'name': tutor.name, 'email': tutor.email, 'phone': tutor.phone or '',
                    'headline': tutor.headline or '', 'bio': tutor.bio or '',
                    'education_level': tutor.education_level or '',
                    'experience_years': tutor.experience_years, 'hourly_rate_min': tutor.hourly_rate_min or '',
                    'hourly_rate_max': tutor.hourly_rate_max or '', 'teaching_mode': tutor.teaching_mode,
                    'video_url': tutor.video_url or '', 'status': tutor.status,
                    'subject_id': _recruitment_reference_id(subject_link.subject) if subject_link else '',
                    'subject_level': subject_link.level if subject_link and subject_link.level else '',
                    'subject_price': subject_link.price_per_hour if subject_link and subject_link.price_per_hour else '',
                    'province_id': str(area_link.province.id) if area_link else '',
                    'ward_id': str(area_link.ward.id) if area_link and area_link.ward else '',
                    'availability_slots': config['availability_by_tutor'].get(str(tutor.id), []),
                }),
            })
        elif module == 'blog':
            record = config['records'][index - 1]
            if config['tab'] == 'posts':
                row.update({
                    'id': record.slug,
                    'slug': record.slug,
                    'edit_url': reverse('blog-post-edit', kwargs={'slug': record.slug}),
                    'delete_url': reverse('blog-post-delete', kwargs={'slug': record.slug}),
                    'status_toggle_url': reverse('blog-post-toggle-status', kwargs={'slug': record.slug}),
                    'form_values': json.dumps({
                        'title': record.title,
                        'category_id': str(record.category.id) if record.category else '',
                        'excerpt': record.excerpt or '',
                        'content': record.content,
                        'status': record.status,
                    }),
                })
            else:
                row.update({
                    'id': record.slug,
                    'slug': record.slug,
                    'edit_url': reverse('blog-category-edit', kwargs={'slug': record.slug}),
                    'delete_url': reverse('blog-category-delete', kwargs={'slug': record.slug}),
                    'status_toggle_url': reverse('blog-category-toggle-status', kwargs={'slug': record.slug}),
                    'form_values': json.dumps({'name': record.name, 'status': str(0 if record.status == 0 else 1)}),
                })
        elif module == 'slides':
            banner = config['records'][index - 1]
            row.update({
                'id': str(banner.id),
                'slug': str(banner.id),
                'image_url': banner.image,
                'edit_url': reverse('banner-edit', kwargs={'banner_id': banner.id}),
                'delete_url': reverse('banner-delete', kwargs={'banner_id': banner.id}),
                'status_toggle_url': reverse('banner-toggle-status', kwargs={'banner_id': banner.id}),
                'form_values': json.dumps({
                    'title': banner.title or '',
                    'link_url': banner.link_url or '',
                    'sort_order': banner.sort_order,
                    'status': banner.status,
                }),
            })
        elif module == 'notifications':
            notification = config['records'][index - 1]
            row.update({
                'id': str(notification.id),
                'slug': str(notification.id),
                'edit_url': reverse('notification-edit', kwargs={'notification_id': notification.id}),
                'delete_url': reverse('notification-delete', kwargs={'notification_id': notification.id}),
                'form_values': json.dumps({
                    'title': notification.title,
                    'message': notification.message,
                    'audience': notification.audience,
                    'status': notification.status,
                }),
                'can_edit': notification.status == 'draft',
                'can_delete': True,
            })
        elif module == 'subjects':
            subject = config['records'][index - 1]
            row.update({
                'id': subject.slug,
                'slug': subject.slug,
                'edit_url': reverse('subject-edit', kwargs={'slug': subject.slug}),
                'delete_url': reverse('subject-delete', kwargs={'slug': subject.slug}),
                'status_toggle_url': reverse('subject-toggle-status', kwargs={'slug': subject.slug}),
                'status_code': str(getattr(subject, 'status', 1)),
                'form_values': json.dumps({
                    'name': subject.name,
                    'category': subject.category or '',
                    'level': subject.level or '',
                    'status': str(getattr(subject, 'status', 1)),
                }),
                'can_edit': True,
                'can_delete': True,
            })
        elif module == 'schedules':
            lesson = config['records'][index - 1]
            row.update({
                'id': str(lesson.id),
                'slug': str(lesson.id),
                'edit_url': reverse('schedule-edit', kwargs={'lesson_id': lesson.id}),
                'form_values': json.dumps({
                    'student_id': _recruitment_field_id(lesson, 'student'),
                    'tutor_id': _recruitment_field_id(lesson, 'tutor'),
                    'subject_id': _recruitment_field_id(lesson, 'subject'),
                    'session_date': lesson.session_date.isoformat(),
                    'start_time': lesson.start_time,
                    'end_time': lesson.end_time,
                    'series_id': lesson.series_id or '',
                    'mode': lesson.mode,
                    'province_id': _recruitment_field_id(lesson, 'province'),
                    'ward_id': _recruitment_field_id(lesson, 'ward'),
                    'meeting_url': lesson.meeting_url or '',
                    'price': lesson.price if lesson.price is not None else '',
                    'payment_status': lesson.payment_status,
                    'status': lesson.status,
                    'note': lesson.note or '',
                }),
                'can_edit': False,
                'can_delete': False,
                'cancel_url': (
                    reverse('schedule-cancel', kwargs={'lesson_id': lesson.id})
                    if lesson.status == 'scheduled' else ''
                ),
            })
        elif module == 'payments':
            payment = config['records'][index - 1]
            row.update({
                'id': str(payment.id),
                'payment_id': str(payment.id),
                'mark_paid_url': reverse('payment-mark-paid', kwargs={'payment_id': payment.id}),
                'mark_tutor_paid_url': reverse('payment-mark-tutor-paid', kwargs={'payment_id': payment.id}),
                'can_mark_paid': payment.status == 'pending',
                'can_mark_tutor_paid': (
                    payment.status == 'paid' and payment.tutor_payout_status != 'paid'
                ),
            })
        page['rows'].append(row)

    page['form_fields'] = []
    for field, label in config['columns']:
        form_field = {'name': field, 'label': label, 'type': 'text', 'placeholder': f'Nhập {label.lower()}'}
        if field == 'status' and config['statuses']:
            form_field['options'] = config['statuses']
        if field in ('content', 'description'):
            form_field.update({'type': 'textarea', 'full': True})
        if field == 'email':
            form_field['type'] = 'email'
        page['form_fields'].append(form_field)

    if module == 'tutor-jobs':
        subject_choices = _active_subject_choices()
        province_choices = [
            {'value': str(province.id), 'label': province.name}
            for province in Province.objects.order_by('name')
        ]
        ward_choices = [
            {
                'value': str(ward.id),
                'label': f'{ward.name} — {ward.province.name}',
                'province_id': str(ward.province.id),
            }
            for ward in Ward.objects.order_by('province', 'name').select_related()
        ]
        page['form_fields'] = [
            {'name': 'title', 'label': 'Tiêu đề', 'type': 'text', 'placeholder': 'Ví dụ: Gia sư Toán lớp 12'},
            {
                'name': 'subject_id', 'label': 'Môn học', 'type': 'select',
                'select_choices': True, 'choices': subject_choices,
                'empty_label': 'Chọn môn học đang Active',
            },
            {'name': 'province_id', 'label': 'Tỉnh/thành phố', 'type': 'select', 'select_choices': True, 'choices': province_choices, 'empty_label': 'Chọn tỉnh/thành phố'},
            {'name': 'ward_id', 'label': 'Xã/Phường/Đặc khu', 'type': 'select', 'select_choices': True, 'choices': ward_choices, 'empty_label': 'Chọn tỉnh/thành phố trước'},
            {'name': 'grade', 'label': 'Khối/lớp (không bắt buộc)', 'type': 'text', 'placeholder': 'Ví dụ: Lớp 12', 'required': False},
            {'name': 'budget_min', 'label': 'Ngân sách tối thiểu (đ/tháng)', 'money': True, 'placeholder': 'Ví dụ: 2.000.000', 'required': False},
            {'name': 'budget_max', 'label': 'Ngân sách tối đa (đ/tháng)', 'money': True, 'placeholder': 'Ví dụ: 4.000.000', 'required': False},
            {'name': 'schedule_expect', 'label': 'Lịch mong muốn (không bắt buộc)', 'type': 'text', 'placeholder': 'Ví dụ: Tối thứ 2, 4, 6', 'required': False},
            {'name': 'teaching_mode', 'label': 'Hình thức học', 'type': 'select', 'options': ['online', 'offline', 'both']},
            {'name': 'description', 'label': 'Mô tả', 'type': 'textarea', 'placeholder': 'Mô tả yêu cầu công việc'},
            {'name': 'status', 'label': 'Trạng thái', 'type': 'select', 'options': ['open', 'closed']},
        ]
    if module == 'tutor-requests' and config.get('kind') == 'direct-requests':
        request_choices = tutor_request_form_choices()
        page['form_fields'] = [
            {
                'name': 'student_id', 'label': 'Học viên', 'type': 'select',
                'select_choices': True, 'choices': request_choices['students'],
                'empty_label': 'Chọn học viên đang Active',
            },
            {
                'name': 'subject_id', 'label': 'Môn học cần học', 'type': 'select',
                'select_choices': True, 'choices': request_choices['subjects'],
                'empty_label': 'Chọn môn học đang Active',
            },
            {
                'name': 'tutor_id', 'label': 'Gia sư phù hợp', 'type': 'select',
                'select_choices': True, 'choices': request_choices['tutors'],
                'empty_label': 'Chọn gia sư đang Active',
            },
            {
                'name': 'expected_schedule', 'label': 'Lịch mong muốn', 'type': 'text',
                'placeholder': 'Ví dụ: Tối thứ 2, 4, 6', 'required': False,
            },
            {
                'name': 'message', 'label': 'Lời nhắn của học viên', 'type': 'textarea',
                'placeholder': 'Nhu cầu học, mục tiêu hoặc lưu ý cần trao đổi', 'required': False,
            },
            {
                'name': 'status', 'label': 'Trạng thái', 'type': 'select',
                'select_choices': True,
                'choices': [
                    {'value': value, 'label': label}
                    for value, label in REQUEST_STATUS_LABELS.items()
                ],
            },
        ]
    if module == 'reviews-complaints':
        page['form_fields'] = [
            {
                'name': 'status', 'label': 'Trạng thái xử lý', 'type': 'select',
                'select_choices': True,
                'choices': [
                    {'value': value, 'label': label}
                    for value, label in {
                        **COMPLAINT_STATUS_LABELS,
                        **REVIEW_STATUS_LABELS,
                        **QUESTION_STATUS_LABELS,
                    }.items()
                ],
            },
            {
                'name': 'response_message', 'label': 'Phản hồi qua email', 'type': 'textarea',
                'placeholder': 'Nhập phản hồi để gửi trực tiếp đến email của người gửi', 'required': False,
            },
        ]
    if module == 'tutors':
        subject_choices = _active_subject_choices()
        page['availability_days'] = range(7)
        page['availability_periods'] = (
            ('morning', 'Sáng'), ('afternoon', 'Chiều'), ('evening', 'Tối'),
        )
        province_choices = [{'value': str(item.id), 'label': item.name} for item in Province.objects.order_by('name')]
        ward_choices = [
            {'value': str(item.id), 'label': f'{item.name} — {item.province.name}', 'province_id': str(item.province.id)}
            for item in Ward.objects.order_by('province', 'name').select_related()
        ]
        page['form_fields'] = [
            {'name': 'cv_file', 'label': 'Tự động điền từ CV', 'type': 'cv_extract', 'accept': '.pdf,.docx', 'extract_url': reverse('tutor-extract-cv')},
            {'name': 'name', 'label': 'Họ và tên', 'type': 'text', 'placeholder': 'Họ tên gia sư'},
            {'name': 'email', 'label': 'Email', 'type': 'email', 'placeholder': 'email@example.com'},
            {'name': 'phone', 'label': 'Số điện thoại', 'type': 'tel', 'placeholder': 'Không bắt buộc', 'required': False},
            {'name': 'avatar', 'label': 'Ảnh đại diện', 'type': 'file', 'accept': 'image/jpeg,image/png,image/webp,image/gif', 'required': False},
            {'name': 'headline', 'label': 'Tiêu đề CV', 'type': 'text', 'placeholder': 'Ví dụ: Gia sư Toán THPT · 5 năm kinh nghiệm', 'required': False},
            {'name': 'education_level', 'label': 'Học vấn', 'type': 'text', 'placeholder': 'Ví dụ: Cử nhân Sư phạm Toán', 'required': False},
            {'name': 'experience_years', 'label': 'Kinh nghiệm (năm)', 'type': 'number', 'placeholder': '0', 'required': False},
            {
                'name': 'subject_id', 'label': 'Môn dạy chính', 'type': 'select',
                'select_choices': True, 'choices': subject_choices,
                'empty_label': 'Chọn môn học đang Active',
            },
            {'name': 'subject_level', 'label': 'Cấp độ/lớp dạy', 'type': 'text', 'placeholder': 'Ví dụ: THCS, THPT', 'required': False},
            {'name': 'subject_price', 'label': 'Giá môn dạy (đ/giờ)', 'money': True, 'placeholder': 'Không bắt buộc', 'required': False},
            {'name': 'hourly_rate_min', 'label': 'Học phí từ (đ/giờ)', 'money': True, 'placeholder': 'Ví dụ: 150.000', 'required': False},
            {'name': 'hourly_rate_max', 'label': 'Học phí đến (đ/giờ)', 'money': True, 'placeholder': 'Ví dụ: 250.000', 'required': False},
            {'name': 'teaching_mode', 'label': 'Hình thức dạy', 'type': 'select', 'options': ['online', 'offline', 'both']},
            {'name': 'province_id', 'label': 'Tỉnh/thành phố', 'type': 'select', 'select_choices': True, 'choices': province_choices, 'empty_label': 'Chọn tỉnh/thành phố'},
            {'name': 'ward_id', 'label': 'Xã/Phường/Đặc khu', 'type': 'select', 'select_choices': True, 'choices': ward_choices, 'empty_label': 'Chọn tỉnh/thành phố trước'},
            {'name': 'availability_slots', 'label': 'Lịch có thể dạy', 'type': 'availability_grid', 'required': False},
            {'name': 'bio', 'label': 'Giới thiệu CV', 'type': 'textarea', 'placeholder': 'Kinh nghiệm giảng dạy, thành tích, phương pháp dạy học...', 'required': False},
            {'name': 'status', 'label': 'Trạng thái tài khoản', 'type': 'select', 'options': ['active', 'inactive']},
        ]
    if module == 'slides':
        page['form_fields'] = [
            {'name': 'title', 'label': 'Tiêu đề', 'type': 'text', 'placeholder': 'Ví dụ: Khám phá gia sư phù hợp', 'required': False},
            {'name': 'image_file', 'label': 'Ảnh banner', 'type': 'file', 'accept': 'image/jpeg,image/png,image/webp,image/gif'},
            {'name': 'link_url', 'label': 'Liên kết khi nhấp', 'type': 'url', 'placeholder': 'https://... hoặc /tim-gia-su/', 'required': False},
            {'name': 'sort_order', 'label': 'Thứ tự hiển thị', 'type': 'number', 'placeholder': 'Ví dụ: 1'},
            {'name': 'status', 'label': 'Trạng thái', 'type': 'select', 'options': ['active', 'inactive']},
        ]
    if module == 'blog' and config['tab'] == 'posts':
        category_choices = [
            {'value': str(category.id), 'label': category.name}
            for category in BlogCategory.objects.order_by('name')
        ]
        page['form_fields'] = [
            {'name': 'title', 'label': 'Tiêu đề', 'type': 'text', 'placeholder': 'Nhập tiêu đề bài viết'},
            {'name': 'category_id', 'label': 'Chuyên mục', 'type': 'select', 'select_choices': True, 'choices': category_choices, 'empty_label': 'Chọn danh mục Blog'},
            {'name': 'excerpt', 'label': 'Tóm tắt', 'type': 'textarea', 'placeholder': 'Tóm tắt ngắn bài viết', 'required': False},
            {'name': 'thumbnail_image', 'label': 'Ảnh bìa', 'type': 'file', 'accept': 'image/jpeg,image/png,image/webp,image/gif', 'required': False},
            {'name': 'content', 'label': 'Nội dung', 'type': 'textarea', 'placeholder': 'Viết nội dung bài viết'},
            {'name': 'status', 'label': 'Trạng thái', 'type': 'select', 'options': ['draft', 'published']},
        ]
    if module == 'blog' and config['tab'] == 'categories':
        page['form_fields'] = [
            {'name': 'name', 'label': 'Tên danh mục', 'type': 'text', 'placeholder': 'Ví dụ: Kinh nghiệm học tập'},
            {
                'name': 'status', 'label': 'Trạng thái', 'type': 'select', 'select_choices': True,
                'choices': [{'value': '1', 'label': 'Active'}, {'value': '0', 'label': 'Inactive'}],
            },
        ]
    if module == 'notifications':
        page['form_fields'] = [
            {'name': 'title', 'label': 'Tiêu đề', 'type': 'text', 'placeholder': 'Ví dụ: Nhắc lịch học tuần này'},
            {'name': 'message', 'label': 'Nội dung', 'type': 'textarea', 'placeholder': 'Nhập nội dung thông báo'},
            {'name': 'audience', 'label': 'Nhóm người nhận', 'type': 'select'},
            {'name': 'status', 'label': 'Thao tác khi lưu', 'type': 'select'},
        ]
    if module == 'subjects':
        page['form_fields'] = [
            {'name': 'name', 'label': 'Môn học', 'type': 'text', 'placeholder': 'Ví dụ: Toán học'},
            {'name': 'category', 'label': 'Nhóm chuyên môn', 'type': 'text', 'placeholder': 'Ví dụ: Khoa học tự nhiên'},
            {'name': 'level', 'label': 'Cấp độ', 'type': 'text', 'placeholder': 'Ví dụ: Tiểu học, THCS, THPT', 'required': False},
            {'name': 'status', 'label': 'Trạng thái', 'type': 'select', 'select_choices': True, 'choices': [
                {'value': '1', 'label': 'Active'}, {'value': '0', 'label': 'Inactive'},
            ]},
        ]
    if module == 'schedules':
        schedule_choices = schedule_form_choices()
        page['schedule_choices'] = schedule_choices
        page['schedule_weekdays'] = [
            {'value': '0', 'label': 'T2'}, {'value': '1', 'label': 'T3'},
            {'value': '2', 'label': 'T4'}, {'value': '3', 'label': 'T5'},
            {'value': '4', 'label': 'T6'}, {'value': '5', 'label': 'T7'},
            {'value': '6', 'label': 'CN'},
        ]
        page['schedule_mode_choices'] = [
            {'value': value, 'label': label} for value, label in MODE_LABELS.items()
        ]
        page['schedule_payment_choices'] = [
            {'value': value, 'label': label}
            for value, label in PAYMENT_STATUS_LABELS.items()
        ]
        page['schedule_status_choices'] = [
            {'value': value, 'label': label}
            for value, label in LESSON_STATUS_LABELS.items()
            if value != 'completed'
        ]
        page['form_fields'] = [
            {
                'name': 'student_id', 'label': 'Học viên', 'type': 'select',
                'select_choices': True, 'choices': schedule_choices['students'],
                'empty_label': 'Chọn học viên đang Active',
            },
            {
                'name': 'tutor_id', 'label': 'Gia sư', 'type': 'select',
                'select_choices': True, 'choices': schedule_choices['tutors'],
                'empty_label': 'Chọn gia sư đang Active',
            },
            {
                'name': 'subject_id', 'label': 'Môn học', 'type': 'select',
                'select_choices': True, 'choices': schedule_choices['subjects'],
                'empty_label': 'Chọn môn học đang Active',
            },
            {'name': 'session_date', 'label': 'Ngày học', 'type': 'date'},
            {'name': 'start_time', 'label': 'Giờ bắt đầu', 'type': 'time'},
            {'name': 'end_time', 'label': 'Giờ kết thúc', 'type': 'time'},
            {'name': 'mode', 'label': 'Hình thức học', 'type': 'select', 'select_choices': True, 'choices': [
                {'value': value, 'label': label} for value, label in MODE_LABELS.items()
            ]},
            {'name': 'meeting_url', 'label': 'Liên kết lớp trực tuyến', 'type': 'url', 'placeholder': 'https://meet.google.com/...', 'required': False},
            {'name': 'location', 'label': 'Địa điểm học trực tiếp', 'type': 'text', 'placeholder': 'Ví dụ: Tân Đông Hiệp, Dĩ An', 'required': False},
            {'name': 'price', 'label': 'Học phí (VNĐ)', 'money': True, 'placeholder': 'Ví dụ: 200.000', 'required': False},
            {'name': 'payment_status', 'label': 'Thanh toán', 'type': 'select', 'select_choices': True, 'choices': [
                {'value': value, 'label': label} for value, label in PAYMENT_STATUS_LABELS.items()
            ]},
            {'name': 'status', 'label': 'Trạng thái buổi học', 'type': 'select', 'select_choices': True, 'choices': [
                {'value': value, 'label': label} for value, label in LESSON_STATUS_LABELS.items()
            ]},
            {'name': 'note', 'label': 'Ghi chú', 'type': 'textarea', 'placeholder': 'Ghi chú dành cho quản trị viên', 'required': False},
        ]

    template_key = module.replace('-', '_')
    return render(request, f'admin/{template_key}/{template_key}.html', {'page': page})


ADMIN_IMAGE_TYPES = {
    'image/jpeg',
    'image/png',
    'image/webp',
    'image/gif',
}
ADMIN_IMAGE_MAX_SIZE = 2 * 1024 * 1024


def _admin_management_redirect(request, message, *, error=False):
    (messages.error if error else messages.success)(request, message)
    return redirect('management-page', module='administrators')


def _require_super_admin(request):
    return (
        request.admin_account is not None
        and request.admin_account.role == Admin.ROLE_SUPER_ADMIN
    )


def _check_permission_keys(permissions):
    """Reject typos: an unknown key would silently grant nothing."""
    unknown = [item for item in permissions or [] if item not in ADMIN_PERMISSIONS]
    if unknown:
        raise ValueError(
            'Quyền không hợp lệ: ' + ', '.join(unknown)
            + '. Quyền hợp lệ: ' + ', '.join(ADMIN_PERMISSIONS) + '.'
        )
    return permissions


def _admin_form_values(request):
    name = request.POST.get('name', '').strip()
    email = request.POST.get('email', '').strip().lower()
    role = request.POST.get('role', Admin.ROLE_ADMIN)
    status_raw = request.POST.get('status', str(Admin.STATUS_ACTIVE))
    permissions = list(dict.fromkeys(
        item.strip()
        for item in re.split(r'[,\n]+', request.POST.get('permissions', ''))
        if item.strip()
    ))

    if not name or not email:
        raise ValueError('Họ tên và email không được để trống.')
    if role not in Admin.ROLE_CHOICES:
        raise ValueError('Vai trò quản trị không hợp lệ.')
    status = status_raw.strip().lower()
    if status not in Admin.STATUS_CHOICES:
        raise ValueError('Trạng thái quản trị không hợp lệ.')

    manager = None
    if role == Admin.ROLE_ADMIN:
        manager_slug = request.POST.get('managed_by', '').strip()
        manager = (
            Admin.objects(slug=manager_slug, role=Admin.ROLE_SUPER_ADMIN).first()
            if manager_slug
            else request.admin_account
        )
        if manager is None:
            raise ValueError('Admin thường phải được quản lý bởi một Super Admin.')

    upload = request.FILES.get('profile_image')
    image = None
    if upload:
        if upload.content_type not in ADMIN_IMAGE_TYPES:
            raise ValueError('Ảnh đại diện phải là JPEG, PNG, WEBP hoặc GIF.')
        if upload.size > ADMIN_IMAGE_MAX_SIZE:
            raise ValueError('Ảnh đại diện không được vượt quá 2 MB.')
        image = {
            'upload': upload,
        }

    return {
        'name': name,
        'email': email,
        'role': role,
        'status': status,
        'permissions': None if role == Admin.ROLE_SUPER_ADMIN else permissions,
        'managed_by': manager,
        'image': image,
    }


def administrator_create(request):
    if request.method != 'POST':
        return redirect('management-page', module='administrators')
    if not _require_super_admin(request):
        return _admin_management_redirect(request, 'Bạn không có quyền thêm quản trị viên.', error=True)

    password = request.POST.get('password', '')
    password_confirmation = request.POST.get('password_confirmation', '')
    try:
        values = _admin_form_values(request)
        _check_permission_keys(values['permissions'])
        assert_email_available(values['email'])
        if len(password) < 8:
            raise ValueError('Mật khẩu phải có ít nhất 8 ký tự.')
        if password != password_confirmation:
            raise ValueError('Mật khẩu xác nhận không khớp.')

        admin = Admin(
            name=values['name'],
            email=values['email'],
            role=values['role'],
            permissions=values['permissions'],
            managed_by=values['managed_by'],
            status=values['status'],
        )
        admin.set_password(password)
        admin.slug = admin._make_unique_slug()
        if values['image']:
            uploaded_image = upload_admin_avatar(values['image']['upload'], admin.slug)
            admin.profile_image_url = uploaded_image['secure_url']
            admin.profile_image_public_id = uploaded_image['public_id']
        admin.save(force_insert=True)
    except (ValueError, ValidationError, NotUniqueError) as exc:
        message = error_text(exc) if isinstance(exc, ValueError) else 'Thông tin quản trị viên không hợp lệ hoặc bị trùng.'
        return _admin_management_redirect(request, message, error=True)

    record_admin_activity(request, 'create', admin)
    return _admin_management_redirect(request, f'Đã thêm quản trị viên {admin.name}.')


def administrator_edit(request, slug):
    if request.method != 'POST':
        return redirect('management-page', module='administrators')
    admin = Admin.objects(slug=slug).first()
    if admin is None:
        return _admin_management_redirect(request, 'Không tìm thấy quản trị viên.', error=True)
    if admin.id != request.admin_account.id:
        # Only a Super Admin may touch another account, and only its
        # permissions (identity, role, status and password stay with the owner).
        if not _require_super_admin(request):
            return _admin_management_redirect(request, 'Bạn chỉ có thể sửa tài khoản của chính mình.', error=True)
        if admin.role == Admin.ROLE_SUPER_ADMIN:
            return _admin_management_redirect(request, 'Super Admin luôn có toàn quyền.', error=True)
        try:
            new_permissions = _check_permission_keys(_admin_form_values(request)['permissions'])
        except ValueError as exc:
            return _admin_management_redirect(request, error_text(exc), error=True)
        if new_permissions != admin.permissions:
            admin.permissions = new_permissions
            # Sessions and tokens carry no permission data, but a changed grant
            # should take effect on the next sign-in everywhere.
            admin.session_version += 1
            admin.save()
            record_admin_activity(request, 'update', admin)
        return _admin_management_redirect(request, f'Đã cập nhật quyền của {admin.name}.')

    try:
        values = _admin_form_values(request)
        assert_email_available(values['email'], exclude_kind='admin', exclude_id=admin.id)
        # Role, permissions, manager and status are never self-editable.
        values['role'] = admin.role
        values['status'] = admin.status
        values['permissions'] = admin.permissions
        values['managed_by'] = admin.managed_by

        password = request.POST.get('password', '')
        password_confirmation = request.POST.get('password_confirmation', '')
        # Changing the login email or password is a credential change: a
        # hijacked open session must not be able to do it silently.
        if (password or values['email'] != admin.email) and not admin.check_password(
            request.POST.get('current_password', '')
        ):
            raise ValueError('Cần nhập đúng mật khẩu hiện tại để đổi email hoặc mật khẩu.')
        if password:
            if len(password) < 8:
                raise ValueError('Mật khẩu mới phải có ít nhất 8 ký tự.')
            if password != password_confirmation:
                raise ValueError('Mật khẩu xác nhận không khớp.')

        access_changed = (
            admin.role != values['role']
            or admin.status != values['status']
            or admin.permissions != values['permissions']
        )
        admin.name = values['name']
        admin.email = values['email']
        admin.role = values['role']
        admin.status = values['status']
        admin.permissions = values['permissions']
        admin.managed_by = values['managed_by']
        if request.POST.get('remove_profile_image') == '1':
            delete_asset(admin.profile_image_public_id)
            admin.profile_image = None
            admin.profile_image_name = ''
            admin.profile_image_content_type = ''
            admin.profile_image_url = ''
            admin.profile_image_public_id = ''
        if values['image']:
            previous_image_public_id = admin.profile_image_public_id
            uploaded_image = upload_admin_avatar(values['image']['upload'], admin.slug)
            if previous_image_public_id != uploaded_image['public_id']:
                delete_asset(previous_image_public_id)
            admin.profile_image = None
            admin.profile_image_name = ''
            admin.profile_image_content_type = ''
            admin.profile_image_url = uploaded_image['secure_url']
            admin.profile_image_public_id = uploaded_image['public_id']
        if password:
            admin.set_password(password)
        if password or access_changed:
            admin.session_version += 1
        admin.save()
    except (ValueError, ValidationError, NotUniqueError) as exc:
        message = error_text(exc) if isinstance(exc, ValueError) else 'Thông tin quản trị viên không hợp lệ hoặc bị trùng.'
        return _admin_management_redirect(request, message, error=True)

    record_admin_activity(request, 'update', admin)
    if password:
        record_admin_activity(request, 'change_password', admin)
    return _admin_management_redirect(request, f'Đã cập nhật quản trị viên {admin.name}.')


def administrator_delete(request, slug):
    if request.method != 'POST':
        return JsonResponse({'ok': False, 'message': 'Phương thức không hợp lệ.'}, status=405)
    if not _require_super_admin(request):
        return JsonResponse({'ok': False, 'message': 'Bạn không có quyền xóa quản trị viên.'}, status=403)

    admin = Admin.objects(slug=slug).first()
    if admin is None:
        return JsonResponse({'ok': False, 'message': 'Không tìm thấy quản trị viên.'}, status=404)
    if admin.id == request.admin_account.id:
        return JsonResponse({'ok': False, 'message': 'Bạn không thể xóa chính tài khoản đang đăng nhập.'}, status=400)
    if (
        admin.role == Admin.ROLE_SUPER_ADMIN
        and admin.status == Admin.STATUS_ACTIVE
        and Admin.objects(role=Admin.ROLE_SUPER_ADMIN, status=Admin.STATUS_ACTIVE).count() <= 1
    ):
        return JsonResponse({'ok': False, 'message': 'Hệ thống phải còn ít nhất một Super Admin đang hoạt động.'}, status=400)

    name = admin.name
    # Blog posts keep a required author reference.  Preserve an administrator
    # that has authored content rather than creating a new dangling DBRef.
    if BlogPost.objects(admin=admin).first() is not None:
        AuthToken.objects(user_type='admin', user_id=int(admin.id)).delete()
        admin.status = Admin.STATUS_INACTIVE
        admin.session_version = (admin.session_version or 1) + 1
        admin.save()
        record_admin_activity(request, 'archive', admin)
        return JsonResponse({
            'ok': True,
            'deleted': False,
            'status': Admin.STATUS_INACTIVE,
            'status_code': Admin.STATUS_INACTIVE,
            'message': 'Quản trị viên đã có bài viết nên được chuyển sang Inactive và đăng xuất khỏi mọi phiên.',
        })

    # Optional references are cleared before the account is removed so their
    # admin pages continue to render normally.
    SystemNotification.objects(created_by=admin).update(unset__created_by=1)
    Complaint.objects(handled_by=admin).update(unset__handled_by=1)
    TutorApplication.objects(reviewed_by=admin).update(unset__reviewed_by=1)
    TutorSubjectChangeRequest.objects(reviewed_by=admin).update(unset__reviewed_by=1)
    delete_asset(admin.profile_image_public_id)
    # Remove any legacy reset/access token rows as well.  JWTs and browser
    # sessions are rejected immediately because the Admin document disappears.
    AuthToken.objects(user_type='admin', user_id=int(admin.id)).delete()
    admin.delete()
    record_admin_activity(request, 'delete', admin)
    messages.success(request, f'Đã xóa quản trị viên {name}.')
    return JsonResponse({'ok': True})


def administrator_toggle_status(request, slug):
    """Toggle an administrator's active state (Super Admin only)."""
    def respond(ok, message, *, status=200, **payload):
        if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
            return JsonResponse({'ok': ok, 'message': message, **payload}, status=status)
        (messages.success if ok else messages.error)(request, message)
        return redirect('management-page', module='administrators')

    if request.method != 'POST':
        return respond(False, 'Phương thức không hợp lệ.', status=405)
    if not _require_super_admin(request):
        return respond(False, 'Chỉ Super Admin mới được đổi trạng thái quản trị viên.', status=403)

    admin = Admin.objects(slug=slug).first()
    if admin is None:
        return respond(False, 'Không tìm thấy quản trị viên.', status=404)
    if admin.id == request.admin_account.id:
        return respond(False, 'Bạn không thể vô hiệu hóa chính tài khoản đang đăng nhập.', status=400)

    next_status = (
        Admin.STATUS_INACTIVE
        if admin.status == Admin.STATUS_ACTIVE
        else Admin.STATUS_ACTIVE
    )
    if (
        next_status == Admin.STATUS_INACTIVE
        and admin.role == Admin.ROLE_SUPER_ADMIN
        and Admin.objects(role=Admin.ROLE_SUPER_ADMIN, status=Admin.STATUS_ACTIVE).count() <= 1
    ):
        return respond(False, 'Hệ thống phải còn ít nhất một Super Admin đang hoạt động.', status=400)

    # Update only the fields involved. This also supports legacy accounts whose
    # optional avatar URL is empty and would otherwise fail full-document validation.
    Admin.objects(id=admin.id).update_one(
        set__status=next_status,
        inc__session_version=1,
    )
    record_admin_activity(request, 'toggle_status', admin)
    active = next_status == Admin.STATUS_ACTIVE
    return respond(
        True,
        f"Đã {'kích hoạt' if active else 'vô hiệu hóa'} tài khoản {admin.name}.",
        status='Active' if active else 'Inactive',
        status_code=next_status,
    )


def administrator_avatar(request, slug):
    admin = Admin.objects(slug=slug).only(
        'profile_image',
        'profile_image_content_type',
        'profile_image_url',
    ).first()
    if admin is None:
        return HttpResponse(status=404)
    if admin.profile_image_url:
        return redirect(admin.profile_image_url)
    if not admin.profile_image:
        return HttpResponse(status=404)
    response = HttpResponse(
        bytes(admin.profile_image),
        content_type=admin.profile_image_content_type or 'application/octet-stream',
    )
    response['Cache-Control'] = 'private, max-age=3600'
    return response


def _dashboard_local_midnight(value):
    """Return a Vietnam-local midnight as an aware UTC datetime."""
    local_value = value if hasattr(value, 'hour') else datetime.combine(value, datetime.min.time())
    local_value = local_value.replace(
        hour=0, minute=0, second=0, microsecond=0, tzinfo=VIETNAM_TIME_ZONE,
    )
    return local_value.astimezone(timezone.utc)


def _dashboard_month_shift(year, month, offset):
    """Return a (year, month) pair shifted by ``offset`` calendar months."""
    index = year * 12 + (month - 1) + offset
    shifted_year, shifted_month = divmod(index, 12)
    return shifted_year, shifted_month + 1


def _dashboard_analytics(today, now):
    """Build dashboard charts from persisted audit and business records.

    The project does not persist browser referrers, device fingerprints, bounce
    rate, or session duration.  Showing invented values for those fields would
    be misleading, so the dashboard exposes operational activity that is
    actually stored: audit events, new requests/contacts/applications and
    payments created during the last seven days.
    """
    week_dates = [today - timedelta(days=offset) for offset in range(6, -1, -1)]
    week_start = _dashboard_local_midnight(week_dates[0])
    week_end = _dashboard_local_midnight(today + timedelta(days=1))

    month_year, month_number = _dashboard_month_shift(today.year, today.month, -11)
    month_start = _dashboard_local_midnight(datetime(month_year, month_number, 1).date())
    audit_rows = list(
        AuditLog.objects(
            created_at__gte=month_start,
            created_at__lte=now,
        ).only('created_at', 'actor_type', 'actor_id', 'action')
    )

    # These collections all have an indexed created_at field.  Fetching only
    # that field keeps the chart query bounded and avoids loading large request
    # descriptions, references, or uploaded metadata into the dashboard.
    recent_models = (
        LearningRequest,
        Contact,
        TutorApplication,
        JobPosting,
    )
    recent_created_at = []
    for model in recent_models:
        recent_created_at.extend(
            record.created_at
            for record in model.objects(
                created_at__gte=week_start,
                created_at__lt=week_end,
            ).only('created_at')
            if record.created_at is not None
        )
    recent_payment_times = [
        payment.created_at
        for payment in Payment.objects(
            created_at__gte=week_start,
            created_at__lt=week_end,
        ).only('created_at')
        if payment.created_at is not None
    ]

    def local_date(value):
        if value is None:
            return None
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        return value.astimezone(VIETNAM_TIME_ZONE).date()

    weekly_audit = {day: 0 for day in week_dates}
    weekly_events = {day: 0 for day in week_dates}
    monthly_audit = {}
    actor_counts = {}
    action_counts = {}
    weekly_audit_rows = []
    for row in audit_rows:
        event_day = local_date(row.created_at)
        if event_day is None:
            continue
        month_key = (event_day.year, event_day.month)
        monthly_audit[month_key] = monthly_audit.get(month_key, 0) + 1
        if event_day in weekly_audit:
            weekly_audit[event_day] += 1
            weekly_audit_rows.append(row)
            actor_key = row.actor_type or 'system'
            actor_counts[actor_key] = actor_counts.get(actor_key, 0) + 1
            action_key = row.action or 'other'
            action_counts[action_key] = action_counts.get(action_key, 0) + 1

    for value in recent_created_at:
        event_day = local_date(value)
        if event_day in weekly_events:
            weekly_events[event_day] += 1

    monthly_values = []
    for offset in range(-11, 1):
        year, month = _dashboard_month_shift(today.year, today.month, offset)
        value = monthly_audit.get((year, month), 0)
        monthly_values.append({
            'label': f'T{month}',
            'period': f'{month:02d}/{year}',
            'value': value,
        })
    max_monthly = max((item['value'] for item in monthly_values), default=0)
    for item in monthly_values:
        item['height'] = max(1, round(item['value'] * 100 / max_monthly)) if max_monthly else 0

    weekly_values = [weekly_audit[day] for day in week_dates]
    weekly_event_values = [weekly_events[day] for day in week_dates]
    chart_max = max(max(weekly_values, default=0), max(weekly_event_values, default=0), 1)
    x_positions = [65, 251, 438, 624, 810, 997, 1183]

    def chart_points(values):
        points = []
        for x, day, value in zip(x_positions, week_dates, values):
            # Text, so the Vietnamese locale does not print "265,0" inside the SVG.
            y = f'{265 - (value / chart_max) * 260:.2f}'
            points.append({
                'x': x, 'y': y, 'value': value,
                'label': f'{day.strftime("%d/%m")} · {day.strftime("%A")}',
            })
        return points

    primary_points = chart_points(weekly_values)
    secondary_points = chart_points(weekly_event_values)

    def path_for(points):
        return ' '.join(
            f'{"M" if index == 0 else "L"}{point["x"]} {point["y"]}'
            for index, point in enumerate(points)
        )

    def area_for(points):
        return f'{path_for(points)} L1183 265 L65 265 Z'

    y_labels = [
        chart_max,
        round(chart_max * 0.75),
        round(chart_max * 0.5),
        round(chart_max * 0.25),
        0,
    ]
    weekday_labels = [f'T{day.isoweekday()} {day.strftime("%d/%m")}' for day in week_dates]
    actor_labels = {
        'admin': 'Quản trị viên', 'student': 'Học viên', 'parent': 'Phụ huynh',
        'tutor': 'Gia sư', 'system': 'Hệ thống',
    }
    action_labels = {
        'create': 'Tạo mới', 'update': 'Cập nhật', 'delete': 'Xóa',
        'toggle_status': 'Đổi trạng thái', 'reply': 'Gửi phản hồi',
        'login': 'Đăng nhập', 'logout': 'Đăng xuất',
        'reconcile_payment': 'Đối soát thanh toán',
    }

    def progress_rows(counts, labels, limit):
        ordered = sorted(counts.items(), key=lambda item: (-item[1], item[0]))[:limit]
        maximum = max((value for _, value in ordered), default=0)
        return [
            {
                'label': labels.get(key, key.replace('_', ' ').title()),
                'value': value,
                'progress': max(1, round(value * 100 / maximum)) if maximum else 0,
            }
            for key, value in ordered
        ]

    weekly_activity_total = sum(weekly_values)
    new_record_total = sum(weekly_event_values)
    unique_actors = len({
        (row.actor_type, row.actor_id)
        for row in weekly_audit_rows
        if row.actor_id is not None
    })
    if not unique_actors and weekly_activity_total:
        unique_actors = len({row.actor_type for row in weekly_audit_rows})

    return {
        'monthly': monthly_values,
        'weekly_labels': weekday_labels,
        'weekly_y_labels': y_labels,
        'primary_path': path_for(primary_points),
        'secondary_path': path_for(secondary_points),
        'primary_area_path': area_for(primary_points),
        'secondary_area_path': area_for(secondary_points),
        'primary_points': primary_points,
        'secondary_points': secondary_points,
        'stats': [
            {
                'label': 'Hoạt động hệ thống', 'value': weekly_activity_total,
                'detail': 'Nhật ký được ghi nhận trong 7 ngày qua', 'icon': 'activity',
            },
            {
                'label': 'Tác nhân hoạt động', 'value': unique_actors,
                'detail': 'Tài khoản/hệ thống có thao tác được ghi nhận', 'icon': 'visitors',
            },
            {
                'label': 'Bản ghi mới', 'value': new_record_total,
                'detail': 'Yêu cầu, liên hệ, hồ sơ và tin mới', 'icon': 'requests',
            },
            {
                'label': 'Giao dịch mới', 'value': len(recent_payment_times),
                'detail': 'Thanh toán tạo trong 7 ngày qua', 'icon': 'payments',
            },
        ],
        'actors': progress_rows(actor_counts, actor_labels, 4),
        'actions': progress_rows(action_counts, action_labels, 4),
    }


def _dashboard_data(today, week_end, *, finance_period='month', now=None):
    """Build a short-lived shared dashboard snapshot for Atlas-backed admin."""
    now = now or datetime.now(timezone.utc)
    analytics = _dashboard_analytics(today, now)
    paid_payments = list(Payment.objects(status='paid'))
    revenue = sum(payment.total_amount or 0 for payment in paid_payments)
    upcoming_lessons = list(
        Lesson.objects(session_date__gte=today, session_date__lte=week_end)
        .order_by('session_date', 'start_time').limit(6)
    )
    recent_applications = list(TutorApplication.objects.order_by('-created_at').limit(5))
    paid_count = len(paid_payments)
    finance_window = _finance_period_window(now, finance_period)
    def comparable_datetime(value):
        if value is None:
            return None
        if value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc)

    def payments_in_window(start, end):
        return sorted(
            (
                payment for payment in paid_payments
                if payment.paid_at is not None
                and start <= comparable_datetime(payment.paid_at) <= end
            ),
            key=lambda payment: comparable_datetime(payment.paid_at),
            reverse=True,
        )

    paid_in_period = payments_in_window(finance_window['start'], finance_window['end'])
    pending_in_period = list(Payment.objects(
        status='pending', created_at__gte=finance_window['start'], created_at__lte=finance_window['end'],
    ))
    pending_total = sum(payment.total_amount or 0 for payment in pending_in_period)
    payout_due = sum(
        payment.tutor_payout_amount or 0 for payment in paid_in_period
        if payment.tutor_payout_status == 'pending'
    )
    payout_paid = sum(
        payment.tutor_payout_amount or 0 for payment in paid_payments
        if payment.tutor_payout_status == 'paid'
        and payment.tutor_paid_at is not None
        and finance_window['start'] <= comparable_datetime(payment.tutor_paid_at) <= finance_window['end']
    )
    recent_payments = paid_in_period[:8]

    def finance_payment_row(payment):
        return {
            'code': f"HP-{(payment.billing_month or payment.created_at.strftime('%Y-%m')).replace('-', '')}-{int(payment.id):05d}",
            'student': _recruitment_field_name(payment, 'student'),
            'tutor': _recruitment_field_name(payment, 'tutor'),
            'amount': _format_currency(payment.total_amount),
            'payout': _format_currency(payment.tutor_payout_amount),
            'status': 'Đã thanh toán' if payment.status == 'paid' else 'Chờ thanh toán',
            'paid_at': _vietnam_datetime(payment.paid_at),
        }

    # Show the three calendar windows together. They are separate cards rather
    # than one changing list so an administrator can compare cash flow at a
    # glance without accidentally losing the month view.
    finance_reports = {}
    for key in ('day', 'week', 'month'):
        window = _finance_period_window(now, key)
        records = paid_in_period if key == finance_period else payments_in_window(
            window['start'], window['end'],
        )
        finance_reports[key] = {
            'label': window['label'],
            'total': _format_currency(sum(payment.total_amount or 0 for payment in records)),
            'count': len(records),
            'payments': [finance_payment_row(payment) for payment in records[:4]],
        }

    return {
        'today_label': today.strftime('%d/%m/%Y'),
        'stats': [
            {'label': 'Học viên đang hoạt động', 'value': Student.objects(status='active').count(), 'detail': f"{Student.objects.count()} học viên trong hệ thống", 'icon': 'students', 'url': reverse('students')},
            {'label': 'Gia sư đang hoạt động', 'value': Tutor.objects(status=Tutor.STATUS_ACTIVE).count(), 'detail': f"{Tutor.objects(status=Tutor.STATUS_INACTIVE).count()} tài khoản đang tạm ngưng", 'icon': 'tutors', 'url': reverse('management-page', kwargs={'module': 'tutors'})},
            {'label': 'Lớp học 7 ngày tới', 'value': len(upcoming_lessons), 'detail': f"Từ hôm nay đến {week_end.strftime('%d/%m')}", 'icon': 'calendar', 'url': reverse('management-page', kwargs={'module': 'schedules'})},
            {'label': 'Doanh thu đã thanh toán', 'value': _format_currency(revenue), 'detail': f'{paid_count} giao dịch thành công', 'icon': 'wallet', 'url': reverse('management-page', kwargs={'module': 'payments'})},
        ],
        'tasks': [
            {'title': 'Duyệt hồ sơ gia sư', 'count': TutorApplication.objects(status='pending').count(), 'description': 'Hồ sơ mới đang chờ kiểm tra', 'url': reverse('management-page', kwargs={'module': 'tutor-approvals'}), 'tone': 'violet'},
            {'title': 'Yêu cầu tìm gia sư', 'count': LearningRequest.objects(status='pending').count() + JobPosting.objects(posted_by_type__in=('parent', 'student'), status='open').count(), 'description': 'Yêu cầu học và lớp mới cần được theo dõi', 'url': reverse('management-page', kwargs={'module': 'tutor-requests'}), 'tone': 'blue'},
            {'title': 'Tin tuyển dụng đang mở', 'count': JobPosting.objects(posted_by_type='admin', status='open').count(), 'description': 'Tin do Admin đăng để tuyển gia sư', 'url': reverse('management-page', kwargs={'module': 'tutor-jobs'}), 'tone': 'green'},
        ],
        'lessons': [
            {'subject': _recruitment_field_name(lesson, 'subject'), 'student': _recruitment_field_name(lesson, 'student'), 'tutor': _recruitment_field_name(lesson, 'tutor'), 'time': f'{lesson.session_date.strftime("%d/%m")} · {lesson.start_time}–{lesson.end_time}', 'mode': 'Trực tuyến' if lesson.mode == 'online' else 'Trực tiếp'}
            for lesson in upcoming_lessons
        ],
        'applications': [
            {'name': application.name, 'email': application.email, 'created': _recruitment_date(application.created_at), 'status': _recruitment_status(application.status)}
            for application in recent_applications
        ],
        'finance': {
            'period': finance_window['key'],
            'period_label': finance_window['label'],
            'updated_at': finance_window['updated_at'],
            'received_total': _format_currency(sum(payment.total_amount or 0 for payment in paid_in_period)),
            'pending_total': _format_currency(pending_total),
            'payout_due': _format_currency(payout_due),
            'payout_paid': _format_currency(payout_paid),
            'reports': finance_reports,
        },
        'analytics': analytics,
    }


def dashboard(request):
    welcome_email = request.session.pop('dashboard_welcome_email', '')
    finance_period = request.GET.get('finance_period', 'month').lower()
    if finance_period not in ('day', 'week', 'month'):
        finance_period = 'month'
    now = datetime.now(timezone.utc)
    today = now.astimezone(VIETNAM_TIME_ZONE).date()
    # Version the snapshot when its shape changes so a stale Redis/memory
    # value from the previous static dashboard can never hide the analytics.
    cache_key = f'admin-dashboard:v5:{today.isoformat()}:{finance_period}'
    dashboard_data = cache.get(cache_key)
    if dashboard_data is None:
        dashboard_data = _dashboard_data(
            today, today + timedelta(days=7), finance_period=finance_period, now=now,
        )
        # Keep the snapshot short-lived so recent admin actions appear without
        # making every dashboard request repeat the chart queries.
        cache.set(cache_key, dashboard_data, 60)
    # The snapshot is shared by all admins, so hide personal rows on a copy.
    dashboard_data = dict(dashboard_data)
    admin = request.admin_account
    for key, section in (('lessons', 'schedules'), ('applications', 'tutor-approvals')):
        if not can_view(admin, section):
            dashboard_data[key] = []
    if not can_view(admin, 'payments'):
        finance = dict(dashboard_data['finance'])
        finance['reports'] = {
            period: {**report, 'payments': []} for period, report in finance['reports'].items()
        }
        dashboard_data['finance'] = finance
    return render(request, 'admin/dashboard.html', {
        'welcome_email': welcome_email,
        'dashboard': dashboard_data,
    })


def users(request):
    # This screen is deliberately the ``users`` collection only. Tutor and
    # Admin credentials live in their own sections; learner profiles belong
    # to ``Học viên`` and are created only after a real learning request.
    provider_labels = {
        'local': 'Email & mật khẩu', 'google': 'Google',
        'facebook': 'Facebook', 'clerk': 'Clerk',
    }
    # Do not surface a duplicate User document for a learner, parent, tutor or
    # administrator. Those identities are managed in their own sections.
    non_user_emails = {
        (email or '').strip().lower()
        for email in Tutor.objects.scalar('email')
    } | {
        (email or '').strip().lower()
        for email in Admin.objects.scalar('email')
    } | {
        (email or '').strip().lower()
        for email in Parent.objects.scalar('email')
    } | {
        (email or '').strip().lower()
        for email in Student.objects.scalar('email')
    }
    account_rows = [
        {
            'username': account.username,
            'name': account.display_name or '—',
            'email': account.email,
            'provider': provider_labels.get(account.oauth_provider or 'local', 'Email & mật khẩu'),
            'created_at': _recruitment_date(account.created_at),
            'status': 'Đang hoạt động',
            'delete_url': reverse('user-delete', kwargs={'username': account.username}),
        }
        for account in User.objects.order_by('-created_at')
        if (account.email or '').strip().lower() not in non_user_emails
    ]
    return render(request, 'admin/user/users.html', {'login_users': account_rows})


def user_delete(request, username):
    """Delete a website login account from the dedicated Users screen."""
    if request.method != 'POST':
        return JsonResponse({'ok': False, 'message': 'Phương thức không hợp lệ.'}, status=405)
    account = User.objects(username=username).first()
    if account is None:
        return JsonResponse({'ok': False, 'message': 'Không tìm thấy tài khoản.'}, status=404)
    # Tutor, learner, parent and admin records have their own lifecycle and
    # are intentionally never removed from this generic website-account page.
    email = (account.email or '').strip().lower()
    if (
        Tutor.objects(email=email).first()
        or Student.objects(email=email).first()
        or Parent.objects(email=email).first()
        or Admin.objects(email=email).first()
    ):
        return JsonResponse({
            'ok': False,
            'message': 'Tài khoản đang gắn với hồ sơ riêng, hãy xóa hoặc quản lý ở đúng mục tương ứng.',
        }, status=409)
    name = account.display_name or account.username
    UserPasswordResetToken.objects(user=account).delete()
    account.delete()
    record_admin_activity(request, 'delete', account)
    return JsonResponse({'ok': True, 'message': f'Đã xóa tài khoản {name}.'})


def user_delete_selected(request):
    """Delete selected standalone website accounts in one idempotent request."""
    if request.method != 'POST':
        return JsonResponse({'ok': False, 'message': 'Phương thức không hợp lệ.'}, status=405)
    try:
        payload = json.loads(request.body or '{}')
    except (TypeError, ValueError):
        return JsonResponse({'ok': False, 'message': 'Dữ liệu xóa không hợp lệ.'}, status=400)
    usernames = payload.get('usernames') if isinstance(payload, dict) else None
    if not isinstance(usernames, list):
        return JsonResponse({'ok': False, 'message': 'Danh sách tài khoản không hợp lệ.'}, status=400)
    usernames = list(dict.fromkeys(
        str(username).strip() for username in usernames
        if str(username).strip()
    ))
    if not usernames:
        return JsonResponse({'ok': False, 'message': 'Chưa chọn tài khoản nào.'}, status=400)
    if len(usernames) > 100:
        return JsonResponse({'ok': False, 'message': 'Chỉ được xóa tối đa 100 tài khoản mỗi lần.'}, status=400)

    accounts = {account.username: account for account in User.objects(username__in=usernames)}
    deleted_usernames = []
    skipped_usernames = []
    for username in usernames:
        account = accounts.get(username)
        if account is None:
            continue
        email = (account.email or '').strip().lower()
        if (
            Tutor.objects(email=email).first()
            or Student.objects(email=email).first()
            or Parent.objects(email=email).first()
            or Admin.objects(email=email).first()
        ):
            skipped_usernames.append(username)
            continue
        UserPasswordResetToken.objects(user=account).delete()
        record_admin_activity(request, 'delete', account)
        account.delete()
        deleted_usernames.append(username)

    if not deleted_usernames and skipped_usernames:
        return JsonResponse({
            'ok': False,
            'message': 'Các tài khoản đã chọn đều đang gắn với hồ sơ riêng; hãy quản lý ở mục tương ứng.',
            'deleted_usernames': [],
            'skipped_count': len(skipped_usernames),
        }, status=409)
    return JsonResponse({
        'ok': True,
        'deleted_usernames': deleted_usernames,
        'skipped_count': len(skipped_usernames),
        'message': f'Đã xóa {len(deleted_usernames)} tài khoản.',
    })


def chats(request):
    return render(request, 'admin/chat/chats.html')


def students(request):
    page = student_page()
    page['can_delete'] = request.admin_account.role == Admin.ROLE_SUPER_ADMIN
    for row in page['rows']:
        row['can_delete'] = page['can_delete']
    return render(request, 'admin/students/students.html', {'page': page})


def profile(request):
    admin = request.admin_account

    if request.method == 'POST':
        submitted_urls = [
            url.strip() for url in request.POST.getlist('urls') if url.strip()
        ]
        submitted = {
            'name': request.POST.get('username', '').strip(),
            'email': admin.email,
            'bio': request.POST.get('bio', '').strip(),
            'urls': submitted_urls,
            'role': 'Super Admin' if admin.role == Admin.ROLE_SUPER_ADMIN else 'Admin',
        }

        if not submitted['name']:
            return render(request, 'admin/setting/profile.html', {
                'profile': submitted,
                'form_error': 'Tên hiển thị không được để trống.',
            }, status=400)

        if len(submitted_urls) != len(set(submitted_urls)):
            return render(request, 'admin/setting/profile.html', {
                'profile': submitted,
                'form_error': 'Danh sách URL đang có địa chỉ bị trùng.',
            }, status=400)

        admin.name = submitted['name']
        admin.bio = submitted['bio']
        admin.urls = submitted['urls']

        try:
            admin.save()
        except NotUniqueError:
            return render(request, 'admin/setting/profile.html', {
                'profile': submitted,
                'form_error': 'Không thể cập nhật hồ sơ lúc này.',
            }, status=409)
        except ValidationError:
            return render(request, 'admin/setting/profile.html', {
                'profile': submitted,
                'form_error': 'URL không đúng định dạng.',
            }, status=400)

        record_admin_activity(request, 'update_profile', admin)
        messages.success(request, 'Hồ sơ đã được cập nhật.')
        return redirect('profile')

    profile_data = {
        'name': admin.name,
        'email': admin.email,
        'role': 'Super Admin' if admin.role == Admin.ROLE_SUPER_ADMIN else 'Admin',
        'bio': admin.bio,
        'urls': admin.urls,
    }
    return render(request, 'admin/setting/profile.html', {'profile': profile_data})


def account_settings(request):
    admin = request.admin_account

    if request.method == 'POST':
        action = request.POST.get('action', 'update_email')
        current_password = request.POST.get('current_password', '')

        if not admin.check_password(current_password):
            return render(request, 'admin/setting/account.html', {
                'account': _account_data(admin),
                'form_error': 'Mật khẩu hiện tại không chính xác.',
            }, status=400)

        if action == 'sign_out_all':
            admin.session_version += 1
            admin.save()
            record_admin_activity(request, 'logout_all', admin)

            request.session.flush()
            return redirect('login')

        email = request.POST.get('email', '').strip().lower()
        if not email:
            return render(request, 'admin/setting/account.html', {
                'account': {**_account_data(admin), 'email': email},
                'form_error': 'Email đăng nhập không được để trống.',
            }, status=400)

        try:
            assert_email_available(email, exclude_kind='admin', exclude_id=admin.id)
        except ValueError as error:
            return render(request, 'admin/setting/account.html', {
                'account': {**_account_data(admin), 'email': email},
                'form_error': str(error),
            }, status=409)

        admin.email = email
        try:
            admin.save()
        except (NotUniqueError, ValidationError):
            return render(request, 'admin/setting/account.html', {
                'account': {**_account_data(admin), 'email': email},
                'form_error': 'Email không hợp lệ hoặc đã được sử dụng.',
            }, status=400)

        record_admin_activity(request, 'update_email', admin)
        messages.success(request, 'Email đăng nhập đã được cập nhật.')
        return redirect('account-settings')

    return render(request, 'admin/setting/account.html', {
        'account': _account_data(admin),
    })


def _account_data(admin):
    return {
        'id': admin.id,
        'email': admin.email,
        'role': _admin_role_label(admin.role),
        'status': 'Active' if admin.status == Admin.STATUS_ACTIVE else 'Inactive',
        'managed_by': admin.managed_by.name if admin.managed_by else 'Không có (tài khoản gốc)',
        'last_login': admin.last_login,
        'created_at': admin.created_at,
        'updated_at': admin.updated_at,
    }


def appearance_settings(request):
    return render(request, 'admin/setting/appearance.html')


def security_settings(request):
    admin = request.admin_account

    if request.method == 'POST':
        current_password = request.POST.get('current_password', '')
        new_password = request.POST.get('new_password', '')
        confirm_password = request.POST.get('confirm_password', '')

        if not admin.check_password(current_password):
            form_error = 'Mật khẩu hiện tại không chính xác.'
        elif new_password != confirm_password:
            form_error = 'Mật khẩu xác nhận không khớp.'
        elif len(new_password) < 8:
            form_error = 'Mật khẩu mới phải có ít nhất 8 ký tự.'
        elif len(new_password.encode('utf-8')) > 72:
            form_error = 'Mật khẩu mới không được vượt quá 72 byte.'
        elif admin.check_password(new_password):
            form_error = 'Mật khẩu mới không được trùng mật khẩu hiện tại.'
        else:
            admin.set_password(new_password)
            admin.session_version += 1
            admin.save()
            request.session.cycle_key()
            request.session['admin_session_version'] = admin.session_version
            record_admin_activity(request, 'change_password', admin)
            messages.success(request, 'Mật khẩu đã được cập nhật.')
            return redirect('security-settings')

        return render(request, 'admin/setting/security.html', {
            'form_error': form_error,
        }, status=400)

    return render(request, 'admin/setting/security.html')


def display_settings(request):
    return render(request, 'admin/setting/display.html')


def sign_in(request):
    entered_email = ''
    try:
        if request.session.get('admin_id') is not None:
            admin = Admin.objects(
                id=request.session['admin_id'],
                status=Admin.STATUS_ACTIVE,
            ).first()
            if (
                admin is not None
                and admin_session_is_valid(request.session)
                and request.session.get('admin_session_version') == admin.session_version
            ):
                return redirect('dashboard-slash')
            clear_admin_session(request.session)

        if request.method == 'POST':
            entered_email = request.POST.get('email', '').strip().lower()
            password = request.POST.get('password', '')
            login_keys = _admin_login_keys(request, entered_email)
            if _admin_login_locked(login_keys):
                return render(request, 'auth/sign-in.html', {
                    'auth_error': 'Đăng nhập sai quá nhiều lần. Vui lòng thử lại sau 15 phút.',
                    'entered_email': entered_email,
                }, status=429)
            admin = Admin.objects(email=entered_email).first()
            if admin is None:
                check_bcrypt_password(password, _ADMIN_DUMMY_HASH)

            if admin is None or not admin.check_password(password):
                _admin_login_record_failure(login_keys)
                return render(request, 'auth/sign-in.html', {
                    'auth_error': 'Email hoặc mật khẩu không chính xác.',
                    'entered_email': entered_email,
                }, status=401)

            if admin.status != Admin.STATUS_ACTIVE:
                return render(request, 'auth/sign-in.html', {
                    'auth_error': 'Tài khoản quản trị này đã ngừng hoạt động.',
                    'entered_email': entered_email,
                }, status=403)

            for key in login_keys:
                cache.delete(key)
            logged_in_at = datetime.now(timezone.utc)
            request.session.cycle_key()
            request.session.set_expiry(settings.ADMIN_SESSION_MAX_AGE)
            request.session['admin_id'] = int(admin.id)
            request.session['admin_session_version'] = admin.session_version
            request.session['admin_logged_in_at'] = logged_in_at.timestamp()
            request.session['dashboard_welcome_email'] = admin.email
            admin.last_login = logged_in_at
            Admin.objects(id=admin.id).update_one(set__last_login=admin.last_login)

            # Auditing is useful, but an audit-write problem must not block a
            # successful login after the credential record was updated.
            try:
                record_admin_activity(request, 'login', admin, actor=admin)
            except (ConnectionFailure, PyMongoError):
                logger.exception('Could not record admin login activity: admin_id=%s', admin.id)
            next_url = request.POST.get('next', '')
            if next_url.startswith('/admin/'):
                return redirect(next_url)
            return redirect('dashboard-slash')
    except (ConnectionFailure, PyMongoError):
        clear_admin_session(request.session)
        logger.exception('MongoDB is unavailable during admin sign-in.')
        return render(request, 'auth/sign-in.html', {
            'auth_error': 'Không thể kết nối cơ sở dữ liệu. Vui lòng thử lại sau ít phút.',
            'entered_email': entered_email,
        }, status=503)

    return render(request, 'auth/sign-in.html', {
        'next': request.GET.get('next', ''),
        'auth_success': request.session.pop('password_reset_success', ''),
    })


def sign_out(request):
    if request.method == 'POST':
        # A stale admin page can submit logout after the session has expired.
        # Always flush the browser session instead of turning that normal case
        # into a 500 response; audit logging must never block sign-out.
        admin = getattr(request, 'admin_account', None)
        if admin is not None:
            try:
                record_admin_activity(request, 'logout', admin)
            except Exception:
                logger.exception('Could not record admin logout activity.')
            # Session cookies are signed and stateless: deleting the browser
            # cookie does not stop a copied one from working. Bumping the
            # version invalidates every session and API token of this admin.
            try:
                Admin.objects(id=admin.id).update_one(inc__session_version=1)
            except (ConnectionFailure, PyMongoError):
                logger.exception('Could not revoke admin sessions on logout: admin_id=%s', admin.id)

        request.session.flush()
    return redirect('login')


def _send_admin_otp_email(email, name, raw_token, token_id):
    try:
        send_mail(
            subject='Mã OTP đặt lại mật khẩu EduTutor Admin',
            message=(
                f'Xin chào {name},\n\n'
                f'Mã OTP đặt lại mật khẩu của bạn là: {raw_token}\n'
                f'Mã chỉ có hiệu lực trong {ADMIN_RESET_OTP_TTL_MINUTES} phút.\n\n'
                'Nếu bạn không yêu cầu đặt lại mật khẩu, hãy bỏ qua email này.'
            ),
            from_email=settings.DEFAULT_FROM_EMAIL,
            recipient_list=[email],
            fail_silently=False,
        )
    except Exception:
        logger.exception('Could not send admin password reset OTP email.')
        AuthToken.objects(id=token_id).delete()


def request_password_reset(request):
    """Send a short-lived, one-time Admin reset OTP without leaking accounts."""
    if request.method != 'POST':
        return render(request, 'auth/forgot-password.html')

    email = request.POST.get('email', '').strip().lower()
    generic_message = 'Nếu email thuộc một tài khoản quản trị đang hoạt động, mã OTP đã được gửi.'
    if not email:
        return render(request, 'auth/forgot-password.html', {
            'auth_error': 'Vui lòng nhập email hợp lệ.',
            'entered_email': email,
        }, status=400)

    # A short cooldown protects SMTP and prevents OTP spam. It is keyed by
    # email+client IP and does not reveal whether that email has an Admin.
    if not cache.add(_admin_reset_rate_key(request, email), True, 60):
        return render(request, 'auth/forgot-password.html', {
            'auth_error': 'Vui lòng chờ 60 giây trước khi yêu cầu mã mới.',
            'entered_email': email,
        }, status=429)

    try:
        admin = Admin.objects(email=email, status=Admin.STATUS_ACTIVE).first()
        if admin is None:
            # Behave exactly like a real request (same redirect, same OTP page,
            # same attempt limit) so the response never reveals which emails
            # belong to an administrator.
            for key in ('password_reset_token_id', 'password_reset_admin_id'):
                request.session.pop(key, None)
            request.session['password_reset_decoy_email'] = email
            request.session['password_reset_decoy_expires'] = int(
                (datetime.now(timezone.utc) + timedelta(minutes=ADMIN_RESET_OTP_TTL_MINUTES)).timestamp()
            )
            request.session['password_reset_decoy_attempts'] = 0
            return redirect('otp')

        now = datetime.now(timezone.utc)
        AuthToken.objects(
            user_type='admin', user_id=int(admin.id), purpose='password_reset', is_used=False,
        ).update(set__is_used=True, set__last_used_at=now)

        # Store a server-keyed digest, never the six-digit OTP itself.
        for _ in range(3):
            raw_token = f'{secrets.randbelow(1_000_000):06d}'
            reset_token = AuthToken(
                user_type='admin', user_id=int(admin.id),
                token=_admin_reset_otp_digest(raw_token),
                purpose='password_reset',
                expires_at=now + timedelta(minutes=ADMIN_RESET_OTP_TTL_MINUTES),
            )
            try:
                reset_token.save()
                break
            except NotUniqueError:
                reset_token = None
        else:
            raise RuntimeError('Không thể tạo mã OTP mới. Vui lòng thử lại.')

        # Sent in the background so the reply time does not depend on whether
        # the address belongs to an administrator.
        run_in_background(_send_admin_otp_email, admin.email, admin.name, raw_token, int(reset_token.id))
    except (ConnectionFailure, PyMongoError):
        logger.exception('MongoDB is unavailable during Admin password reset request.')
        return render(request, 'auth/forgot-password.html', {
            'auth_error': 'Không thể kết nối cơ sở dữ liệu. Vui lòng thử lại sau ít phút.',
            'entered_email': email,
        }, status=503)
    except Exception:
        logger.exception('Could not send admin password reset OTP email.')
        if 'reset_token' in locals() and reset_token is not None:
            reset_token.delete()
        return render(request, 'auth/forgot-password.html', {
            'auth_error': 'Không thể gửi email. Vui lòng kiểm tra SMTP rồi thử lại.',
            'entered_email': email,
        }, status=503)

    for key in ('password_reset_decoy_email', 'password_reset_decoy_expires', 'password_reset_decoy_attempts'):
        request.session.pop(key, None)
    request.session['password_reset_token_id'] = int(reset_token.id)
    request.session['password_reset_admin_id'] = int(admin.id)
    return redirect('otp')


def forgot_password(request):
    """Backward-compatible entry point for the single OTP reset flow."""
    return request_password_reset(request)


def _otp_decoy(request):
    """OTP page for an email that has no administrator (mirrors the real one)."""
    session = request.session
    context = {
        'reset_email': session.get('password_reset_decoy_email', ''),
        'otp_expires_at': int(session.get('password_reset_decoy_expires', 0)),
    }
    context['auth_success'] = f"Mã OTP đã được gửi tới {context['reset_email']}. Mã có hiệu lực 2 phút."
    if request.method != 'POST':
        return render(request, 'auth/otp.html', context)
    context.pop('auth_success', None)
    attempts = int(session.get('password_reset_decoy_attempts', 0)) + 1
    session['password_reset_decoy_attempts'] = attempts
    if attempts >= ADMIN_RESET_OTP_MAX_ATTEMPTS:
        context['auth_error'] = 'Bạn đã nhập sai quá số lần cho phép. Vui lòng yêu cầu mã OTP mới.'
        return render(request, 'auth/otp.html', context, status=429)
    context['auth_error'] = f'Mã OTP không chính xác. Bạn còn {ADMIN_RESET_OTP_MAX_ATTEMPTS - attempts} lần thử.'
    return render(request, 'auth/otp.html', context, status=400)


def otp(request):
    if request.session.get('password_reset_decoy_email') and not request.session.get('password_reset_token_id'):
        return _otp_decoy(request)
    token_id = request.session.get('password_reset_token_id')
    admin_id = request.session.get('password_reset_admin_id')
    reset_token = AuthToken.objects(
        id=token_id,
        user_type='admin',
        user_id=admin_id,
        purpose='password_reset',
        is_used=False,
    ).first() if token_id and admin_id else None
    if reset_token is None or reset_token.is_expired():
        return redirect('forgot-password')

    admin = Admin.objects(id=admin_id, status=Admin.STATUS_ACTIVE).first()
    if admin is None:
        return redirect('forgot-password')

    expires_at = reset_token.expires_at
    if expires_at.tzinfo is None:
        # MongoDB returns UTC datetimes without tzinfo by default.
        expires_at = expires_at.replace(tzinfo=timezone.utc)
    context = {
        'reset_email': admin.email,
        'auth_success': f'Mã OTP đã được gửi tới {admin.email}. Mã có hiệu lực 2 phút.',
        'otp_expires_at': int(expires_at.timestamp()),
    }
    if request.method == 'POST':
        context.pop('auth_success', None)
        raw_code = request.POST.get('otp', '').strip()
        # Count the attempt atomically before checking the code, so parallel
        # requests cannot exceed the attempt limit.
        reserved = AuthToken.objects(
            id=reset_token.id, is_used=False, attempts__lt=ADMIN_RESET_OTP_MAX_ATTEMPTS,
        ).modify(new=True, inc__attempts=1, set__last_used_at=datetime.now(timezone.utc))
        if reserved is None:
            AuthToken.objects(id=reset_token.id).update(set__is_used=True)
            context['auth_error'] = 'Bạn đã nhập sai quá số lần cho phép. Vui lòng yêu cầu mã OTP mới.'
            return render(request, 'auth/otp.html', context, status=429)
        valid_otp = (
            len(raw_code) == 6
            and raw_code.isdigit()
            and secrets.compare_digest(_admin_reset_otp_digest(raw_code), reserved.token)
        )
        if not valid_otp:
            if reserved.attempts >= ADMIN_RESET_OTP_MAX_ATTEMPTS:
                AuthToken.objects(id=reserved.id).update(set__is_used=True)
                context['auth_error'] = 'Bạn đã nhập sai quá số lần cho phép. Vui lòng yêu cầu mã OTP mới.'
                return render(request, 'auth/otp.html', context, status=429)
            attempts_left = ADMIN_RESET_OTP_MAX_ATTEMPTS - reserved.attempts
            context['auth_error'] = f'Mã OTP không chính xác. Bạn còn {attempts_left} lần thử.'
            return render(request, 'auth/otp.html', context, status=400)
        # Single use: only one request can consume a correct code.
        consumed = AuthToken.objects(id=reserved.id, is_used=False).update(
            set__is_used=True, set__last_used_at=datetime.now(timezone.utc),
        )
        if not consumed:
            return redirect('forgot-password')
        request.session.pop('password_reset_token_id', None)
        request.session['password_reset_verified_admin_id'] = int(admin.id)
        request.session['password_reset_verified_until'] = int(
            (datetime.now(timezone.utc) + timedelta(minutes=5)).timestamp()
        )
        return redirect('reset-password')

    return render(request, 'auth/otp.html', context)


def reset_password_with_token(request):
    """Set a password only after this browser has passed the OTP challenge."""
    now = datetime.now(timezone.utc)
    admin_id = request.session.get('password_reset_verified_admin_id')
    verified_until = request.session.get('password_reset_verified_until', 0)
    if not admin_id or now.timestamp() > verified_until:
        return redirect('forgot-password')

    admin = Admin.objects(id=admin_id, status=Admin.STATUS_ACTIVE).first()
    if admin is None:
        return redirect('forgot-password')

    context = {}
    if request.method == 'POST':
        new_password = request.POST.get('new_password', '')
        confirm_password = request.POST.get('confirm_password', '')
        if new_password != confirm_password:
            form_error = 'Mật khẩu xác nhận không khớp.'
        elif len(new_password) < 8:
            form_error = 'Mật khẩu mới phải có ít nhất 8 ký tự.'
        elif len(new_password.encode('utf-8')) > 72:
            form_error = 'Mật khẩu mới không được vượt quá 72 byte.'
        elif admin.check_password(new_password):
            form_error = 'Mật khẩu mới không được trùng mật khẩu hiện tại.'
        else:
            admin.set_password(new_password)
            admin.session_version += 1
            admin.save()
            record_admin_activity(request, 'reset_password', admin, actor=admin)

            request.session.flush()
            request.session['password_reset_success'] = 'Mật khẩu đã được cập nhật.'
            return redirect('login')

        context['auth_error'] = form_error
        return render(request, 'auth/reset-password.html', context, status=400)

    return render(request, 'auth/reset-password.html', context)


def reset_password(request):
    admin_id = request.session.get('password_reset_verified_admin_id')
    verified_until = request.session.get('password_reset_verified_until', 0)
    if not admin_id or datetime.now(timezone.utc).timestamp() > verified_until:
        request.session.pop('password_reset_verified_admin_id', None)
        request.session.pop('password_reset_verified_until', None)
        return redirect('forgot-password')

    admin = Admin.objects(id=admin_id, status=Admin.STATUS_ACTIVE).first()
    if admin is None:
        return redirect('forgot-password')

    if request.method == 'POST':
        new_password = request.POST.get('new_password', '')
        confirm_password = request.POST.get('confirm_password', '')
        if new_password != confirm_password:
            form_error = 'Mật khẩu xác nhận không khớp.'
        elif len(new_password) < 8:
            form_error = 'Mật khẩu mới phải có ít nhất 8 ký tự.'
        elif len(new_password.encode('utf-8')) > 72:
            form_error = 'Mật khẩu mới không được vượt quá 72 byte.'
        elif admin.check_password(new_password):
            form_error = 'Mật khẩu mới không được trùng mật khẩu hiện tại.'
        else:
            admin.set_password(new_password)
            admin.session_version += 1
            admin.save()
            record_admin_activity(request, 'reset_password', admin, actor=admin)

            request.session.flush()
            request.session['password_reset_success'] = 'Mật khẩu đã được cập nhật.'
            return redirect('login')

        return render(request, 'auth/reset-password.html', {
            'auth_error': form_error,
        }, status=400)

    return render(request, 'auth/reset-password.html')


def page_not_found(request, exception=None, **kwargs):
    return render(request, 'error/not-found.html', status=404)
