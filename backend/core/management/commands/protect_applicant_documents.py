"""Make applicant documents uploaded before this change private on Cloudinary.

    python manage.py protect_applicant_documents           # only lists what would move
    python manage.py protect_applicant_documents --apply   # moves them and updates the records
"""

from django.core.management.base import BaseCommand, CommandError
from django.conf import settings

from accounts.cloudinary_media import make_application_document_private
from tutors.documents import TutorApplication

FIELDS = ('cv_file', 'id_card_file', 'education_proof_file')


class Command(BaseCommand):
    help = 'Chuyển tài liệu ứng viên đang công khai trên Cloudinary sang chế độ riêng tư.'

    def add_arguments(self, parser):
        parser.add_argument('--apply', action='store_true', help='Thực hiện thật (mặc định chỉ liệt kê).')

    def handle(self, *args, apply=False, **options):
        if not settings.CLOUDINARY_ENABLED:
            raise CommandError('Cloudinary chưa được cấu hình.')
        found = moved = failed = 0
        for application in TutorApplication.objects:
            for field in FIELDS:
                url = getattr(application, field)
                if not url or '/upload/' not in url:
                    continue
                found += 1
                if not apply:
                    self.stdout.write(f'Hồ sơ #{application.id}: {field}')
                    continue
                try:
                    private_url = make_application_document_private(url)
                    if private_url is None:
                        continue
                    TutorApplication.objects(id=application.id).update_one(**{f'set__{field}': private_url})
                    moved += 1
                except Exception as error:
                    failed += 1
                    self.stderr.write(f'Hồ sơ #{application.id}: {field} không chuyển được ({error})')
        if not apply:
            self.stdout.write(f'{found} tài liệu đang công khai. Chạy lại với --apply để chuyển.')
        else:
            self.stdout.write(f'Đã chuyển {moved}/{found} tài liệu; lỗi {failed}.')
