"""Cloudinary storage helpers for uploaded images and applicant documents."""

import re
import time
from datetime import date
from urllib.parse import urlparse
from uuid import uuid4

from django.conf import settings


def _cloudinary_folder(*parts):
    """Build a Cloudinary path below the single project media root."""
    return '/'.join((settings.CLOUDINARY_ROOT_FOLDER, *parts))


_IMAGE_TYPES = {'image/jpeg', 'image/png', 'image/webp', 'image/gif'}


def _validate_image_upload(upload, label='Ảnh'):
    """Reject oversized or non-image uploads before sending bytes to Cloudinary."""
    if upload is None or getattr(upload, 'content_type', '') not in _IMAGE_TYPES:
        raise ValueError(f'{label} phải là JPG, PNG, WEBP hoặc GIF.')
    if getattr(upload, 'size', 0) > 5 * 1024 * 1024:
        raise ValueError(f'{label} không được vượt quá 5 MB.')


def upload_admin_avatar(upload, slug):
    """Upload an administrator avatar and return its delivery details."""
    if not settings.CLOUDINARY_ENABLED:
        raise ValueError('Cloudinary chưa được cấu hình. Vui lòng kiểm tra file .env.')
    _validate_image_upload(upload, 'Ảnh đại diện')

    import cloudinary
    import cloudinary.uploader

    cloudinary.config(
        cloud_name=settings.CLOUDINARY_CLOUD_NAME,
        api_key=settings.CLOUDINARY_API_KEY,
        api_secret=settings.CLOUDINARY_API_SECRET,
        secure=True,
    )
    image_name = f'{slug}-{date.today().isoformat()}'
    try:
        return cloudinary.uploader.upload(
            upload,
            folder=_cloudinary_folder('admin'),
            public_id=image_name,
            overwrite=True,
            resource_type='image',
        )
    except Exception as exc:
        raise ValueError(
            'Cloudinary không cho phép tải ảnh. Hãy kiểm tra API key/secret có quyền Upload/Create assets.'
        ) from exc


def upload_blog_thumbnail(upload, slug):
    """Upload a blog cover below Edututor/blog/<slug>/<year>/<month>/<day>."""
    if not settings.CLOUDINARY_ENABLED:
        raise ValueError('Cloudinary chưa được cấu hình. Vui lòng kiểm tra file .env.')
    _validate_image_upload(upload, 'Ảnh bìa')

    import cloudinary
    import cloudinary.uploader

    cloudinary.config(
        cloud_name=settings.CLOUDINARY_CLOUD_NAME,
        api_key=settings.CLOUDINARY_API_KEY,
        api_secret=settings.CLOUDINARY_API_SECRET,
        secure=True,
    )
    today = date.today()
    folder = _cloudinary_folder('blog', slug, str(today.year), f'{today.month:02d}', f'{today.day:02d}')
    try:
        return cloudinary.uploader.upload(
            upload,
            folder=folder,
            resource_type='image',
            use_filename=True,
            unique_filename=True,
        )
    except Exception as exc:
        raise ValueError('Không thể tải ảnh bìa lên Cloudinary. Vui lòng thử lại.') from exc


def upload_tutor_avatar(upload, slug):
    """Upload a tutor portrait below Edututor/tutors/<slug>/<year>/<month>/<day>."""
    if not settings.CLOUDINARY_ENABLED:
        raise ValueError('Cloudinary chưa được cấu hình. Vui lòng kiểm tra file .env.')
    _validate_image_upload(upload, 'Ảnh đại diện')

    import cloudinary
    import cloudinary.uploader

    cloudinary.config(
        cloud_name=settings.CLOUDINARY_CLOUD_NAME,
        api_key=settings.CLOUDINARY_API_KEY,
        api_secret=settings.CLOUDINARY_API_SECRET,
        secure=True,
    )
    today = date.today()
    try:
        return cloudinary.uploader.upload(
            upload,
            folder=_cloudinary_folder('tutors', slug, str(today.year), f'{today.month:02d}', f'{today.day:02d}'),
            resource_type='image',
            use_filename=True,
            unique_filename=True,
        )
    except Exception as exc:
        raise ValueError('Không thể tải ảnh đại diện lên Cloudinary. Vui lòng thử lại.') from exc


def upload_user_avatar(upload, slug):
    """Upload a website account portrait below Edututor/users/<slug>/<date>."""
    if not settings.CLOUDINARY_ENABLED:
        raise ValueError('Cloudinary chưa được cấu hình. Vui lòng kiểm tra file .env.')
    _validate_image_upload(upload, 'Ảnh đại diện')

    import cloudinary
    import cloudinary.uploader

    cloudinary.config(
        cloud_name=settings.CLOUDINARY_CLOUD_NAME,
        api_key=settings.CLOUDINARY_API_KEY,
        api_secret=settings.CLOUDINARY_API_SECRET,
        secure=True,
    )
    today = date.today()
    try:
        return cloudinary.uploader.upload(
            upload,
            folder=_cloudinary_folder('users', slug, str(today.year), f'{today.month:02d}', f'{today.day:02d}'),
            resource_type='image', use_filename=True, unique_filename=True,
        )
    except Exception as exc:
        raise ValueError('Không thể tải ảnh đại diện lên Cloudinary. Vui lòng thử lại.') from exc


_DOCUMENT_PATH = re.compile(
    r'^/(?P<cloud>[^/]+)/(?P<rtype>image|raw|video)/(?P<delivery>upload|authenticated)/'
    r'(?:s--[^/]+--/)?(?:v\d+/)?(?P<public_id>.+)$'
)
DOCUMENT_LINK_SECONDS = 60


def _application_asset(url):
    """(resource type, delivery type, public id, format) of an applicant file, or None.

    Only files of this project's Cloudinary account, inside the
    tutor-applications folder, are recognised.
    """
    parsed = urlparse(url or '')
    match = _DOCUMENT_PATH.match(parsed.path)
    if (parsed.hostname != 'res.cloudinary.com' or not match
            or match['cloud'] != settings.CLOUDINARY_CLOUD_NAME
            or not match['public_id'].startswith(_cloudinary_folder('tutor-applications') + '/')):
        return None
    public_id, extension = match['public_id'], None
    # Raw files keep their extension in the public id; images do not.
    if match['rtype'] != 'raw' and '.' in public_id.rsplit('/', 1)[-1]:
        public_id, extension = public_id.rsplit('.', 1)
    return match['rtype'], match['delivery'], public_id, extension


def _configure_cloudinary():
    import cloudinary

    cloudinary.config(
        cloud_name=settings.CLOUDINARY_CLOUD_NAME,
        api_key=settings.CLOUDINARY_API_KEY,
        api_secret=settings.CLOUDINARY_API_SECRET,
        secure=True,
    )


def application_document_fetch_url(url):
    """Where the server reads an applicant file from.

    Signs a link that expires after a minute: the stored address of a private
    file opens nothing by itself, and the account refuses public delivery of
    PDFs, so files from before they were made private need it too.
    """
    asset = _application_asset(url)
    if asset is None:
        return url
    from cloudinary.utils import private_download_url

    resource_type, delivery, public_id, extension = asset
    _configure_cloudinary()
    return private_download_url(
        public_id, extension, resource_type=resource_type, type=delivery,
        expires_at=int(time.time()) + DOCUMENT_LINK_SECONDS,
    )


def make_application_document_private(url):
    """Move one publicly readable applicant file to private delivery.

    Returns the new address to store, or None when there is nothing to move.
    """
    asset = _application_asset(url)
    if asset is None or asset[1] != 'upload':
        return None
    import cloudinary.uploader

    resource_type, _, public_id, _ = asset
    _configure_cloudinary()
    moved = cloudinary.uploader.rename(
        public_id, public_id, resource_type=resource_type,
        type='upload', to_type='authenticated', invalidate=True,
    )
    return _unsigned(moved['secure_url'])


def _unsigned(url):
    """Drop Cloudinary's signature so that the stored address grants no access."""
    return re.sub(r'/s--[^/]+--/', '/', url)


# The first bytes of each accepted format. The declared type comes from the
# file name, so a renamed program would otherwise pass as a CV.
_FILE_SIGNATURES = {
    'application/pdf': b'%PDF-',
    'application/vnd.openxmlformats-officedocument.wordprocessingml.document': b'PK\x03\x04',
    'image/jpeg': b'\xff\xd8\xff',
    'image/png': b'\x89PNG\r\n\x1a\n',
    'image/webp': b'RIFF',
}


def _content_matches_type(upload):
    head = upload.read(12)
    upload.seek(0)
    if not head.startswith(_FILE_SIGNATURES[upload.content_type]):
        return False
    return upload.content_type != 'image/webp' or head[8:12] == b'WEBP'


def upload_tutor_application_document(upload, applicant_slug, document_type):
    """Upload a validated recruitment document, readable only through a signed link."""
    if not settings.CLOUDINARY_ENABLED:
        raise ValueError('Cloudinary chưa được cấu hình. Vui lòng kiểm tra file .env.')
    allowed_types = {
        'application/pdf',
        'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
        'image/jpeg', 'image/png', 'image/webp',
    }
    if upload.content_type not in allowed_types:
        raise ValueError('Tài liệu phải là PDF, DOCX, JPG, PNG hoặc WEBP.')
    if upload.size > 5 * 1024 * 1024:
        raise ValueError('Mỗi tài liệu không được vượt quá 5 MB.')
    if not _content_matches_type(upload):
        raise ValueError('Nội dung tệp không đúng định dạng PDF, DOCX, JPG, PNG hoặc WEBP.')

    import cloudinary
    import cloudinary.uploader

    cloudinary.config(
        cloud_name=settings.CLOUDINARY_CLOUD_NAME,
        api_key=settings.CLOUDINARY_API_KEY,
        api_secret=settings.CLOUDINARY_API_SECRET,
        secure=True,
    )
    today = date.today()
    try:
        result = cloudinary.uploader.upload(
            upload,
            folder=_cloudinary_folder(
                'tutor-applications', applicant_slug, str(today.year),
                f'{today.month:02d}', f'{today.day:02d}',
            ),
            public_id=f'{document_type}-{uuid4().hex}',
            resource_type='auto',
            type='authenticated',
            overwrite=False,
            unique_filename=True,
            timeout=10,
        )
        return {**result, 'secure_url': _unsigned(result['secure_url'])}
    except Exception as exc:
        raise ValueError('Không thể tải tài liệu ứng tuyển lên Cloudinary.') from exc


def upload_banner_image(upload, slug):
    """Upload a slideshow banner below Edututor/banners/<slug>/<date>."""
    if not settings.CLOUDINARY_ENABLED:
        raise ValueError('Cloudinary chưa được cấu hình. Vui lòng kiểm tra file .env.')
    if upload is None or getattr(upload, 'content_type', '') not in _IMAGE_TYPES:
        raise ValueError('Ảnh banner phải là JPG, PNG, WEBP hoặc GIF.')
    if getattr(upload, 'size', 0) > 8 * 1024 * 1024:
        raise ValueError('Ảnh banner không được vượt quá 8 MB.')

    import cloudinary
    import cloudinary.uploader

    cloudinary.config(
        cloud_name=settings.CLOUDINARY_CLOUD_NAME,
        api_key=settings.CLOUDINARY_API_KEY,
        api_secret=settings.CLOUDINARY_API_SECRET,
        secure=True,
    )
    today = date.today()
    try:
        return cloudinary.uploader.upload(
            upload,
            folder=_cloudinary_folder('banners', slug, str(today.year), f'{today.month:02d}', f'{today.day:02d}'),
            resource_type='image',
            use_filename=True,
            unique_filename=True,
        )
    except Exception as exc:
        raise ValueError('Không thể tải ảnh banner lên Cloudinary. Vui lòng thử lại.') from exc


def delete_asset(public_id):
    """Delete a previously stored image. Missing assets are harmless."""
    if not public_id or not settings.CLOUDINARY_ENABLED:
        return

    import cloudinary
    import cloudinary.uploader

    cloudinary.config(
        cloud_name=settings.CLOUDINARY_CLOUD_NAME,
        api_key=settings.CLOUDINARY_API_KEY,
        api_secret=settings.CLOUDINARY_API_SECRET,
        secure=True,
    )
    try:
        cloudinary.uploader.destroy(public_id, resource_type='image', invalidate=True)
    except Exception:
        # A failed cleanup must not prevent saving the administrator record.
        return


def delete_tutor_application_documents(urls):
    """Best-effort removal of recruitment files; returns how many were deleted.

    Only URLs that belong to this project's Cloudinary account and the
    tutor-applications folder are touched, so a stray value can never delete
    unrelated media. Failures are logged and never block the caller.
    """
    import logging

    if not settings.CLOUDINARY_ENABLED:
        return 0
    import cloudinary.uploader

    _configure_cloudinary()
    deleted = 0
    for url in urls:
        asset = _application_asset(url)
        if asset is None:
            continue
        resource_type, delivery, public_id, _ = asset
        try:
            cloudinary.uploader.destroy(public_id, resource_type=resource_type, type=delivery, invalidate=True)
            deleted += 1
        except Exception:
            logging.getLogger(__name__).exception('Could not delete Cloudinary file %s', public_id)
    return deleted
