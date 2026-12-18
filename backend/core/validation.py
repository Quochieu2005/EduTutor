"""Limits shared by the admin forms and the public API."""

import re
from datetime import date, timedelta

from mongoengine import NotUniqueError, ValidationError

# Nobody books a lesson years ahead, and dates near 9999-12-31 overflow the
# day-by-day loops that expand a weekly timetable.
MAX_BOOKING_DAYS_AHEAD = 731
MIN_TUTOR_AGE = 15
MAX_EXPERIENCE_YEARS = 70


def latest_booking_date():
    return date.today() + timedelta(days=MAX_BOOKING_DAYS_AHEAD)


def is_valid_phone(value):
    return bool(re.fullmatch(r'\+?[0-9 ().-]{8,20}', value)) and 8 <= len(re.sub(r'\D', '', value)) <= 15


def max_birth_year():
    return date.today().year - MIN_TUTOR_AGE


_FIELD_LABELS = {
    'name': 'Họ tên', 'email': 'Email', 'phone': 'Số điện thoại', 'title': 'Tiêu đề',
    'headline': 'Tiêu đề giới thiệu', 'bio': 'Giới thiệu', 'description': 'Mô tả',
    'education_level': 'Trình độ', 'grade': 'Lớp', 'category': 'Danh mục', 'level': 'Cấp độ',
    'message': 'Nội dung', 'link_url': 'Liên kết', 'meeting_url': 'Liên kết học',
}


def error_text(exc, fallback='Thông tin chưa hợp lệ.'):
    """A sentence for the admin; MongoEngine's own text reads like a stack trace."""
    if isinstance(exc, NotUniqueError):
        return 'Dữ liệu này đã tồn tại.'
    if isinstance(exc, ValidationError):
        fields = [_FIELD_LABELS.get(name, name) for name in (exc.errors or {})]
        if exc.field_name and not fields:
            fields = [_FIELD_LABELS.get(exc.field_name, exc.field_name)]
        return f'Thông tin chưa hợp lệ, hãy kiểm tra lại: {", ".join(fields)}.' if fields else fallback
    return str(exc) or fallback
