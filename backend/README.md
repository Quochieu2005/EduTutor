# EduTutor Backend

Backend của EduTutor được xây dựng bằng Django và chuẩn bị cho API REST kết nối MongoDB.

## Công nghệ

- Python
- Django 6.1
- Django REST Framework
- MongoEngine
- MongoDB
- SQLite cho các thành phần nội bộ của Django

## Cấu trúc chính

```text
backend/
├── manage.py             # Lệnh quản lý Django
├── requirements.txt      # Dependencies Python
├── config/
│   ├── settings.py       # Cấu hình Django và MongoDB
│   ├── urls.py           # Khai báo URL
│   ├── asgi.py           # Điểm vào ASGI
│   └── wsgi.py           # Điểm vào WSGI
├── accounts/              # User document và xác thực
├── tutors/                # Hồ sơ gia sư
└── lessons/                # Yêu cầu và lịch học
```

## Danh sách Collection (MongoDB)

| Collection | Công dụng |
|---|---|
| `students` | Lưu thông tin học viên — trung tâm của mọi hoạt động học, mọi request/buổi học/đánh giá đều quy về 1 student cụ thể |
| `parents` | Tài khoản phụ huynh, quản lý 1 hoặc nhiều hồ sơ con, thay con tìm gia sư và gửi yêu cầu học |
| `tutors` | Hồ sơ gia sư — đối tượng chính mà student/parent tìm kiếm, gồm thông tin cá nhân và nghiệp vụ (kinh nghiệm, giá, trạng thái duyệt, rating) |
| `admins` | Tài khoản quản trị hệ thống — duyệt hồ sơ gia sư, xử lý liên hệ, đăng blog |
| `subjects` | Danh mục môn học chuẩn hoá, dùng để tìm kiếm/lọc gia sư theo môn |
| `provinces` | Danh mục tỉnh/thành, gốc để lọc gia sư theo khu vực |
| `districts` | Danh mục quận/huyện thuộc từng tỉnh, lọc khu vực chi tiết hơn |
| `tutor_subjects` | Nối gia sư với môn học họ dạy, kèm cấp độ và giá riêng theo môn |
| `tutor_teaching_areas` | Nối gia sư với khu vực họ nhận dạy, phục vụ tìm kiếm theo khu vực |
| `learning_requests` | Ghi nhận yêu cầu học từ student/parent gửi tới tutor — bước đề nghị trước khi thành buổi học, có trạng thái duyệt |
| `lessons` | Buổi học cụ thể đã xác nhận (ngày giờ, hình thức, giá, trạng thái) |
| `reviews` | Đánh giá của học viên sau buổi học, dùng tính rating trung bình của gia sư |
| `messages` | Trao đổi giữa student/parent và tutor quanh 1 request/buổi học |
| `blog_categories` | Phân loại bài viết blog |
| `blog_posts` | Nội dung blog (chia sẻ kiến thức, SEO, thu hút traffic) |
| `contacts` | Form liên hệ nhanh cho phụ huynh chưa muốn tạo tài khoản — thu thập lead để admin gọi tư vấn |

## Cài đặt

```bash
cd backend
python -m venv venv
venv\Scripts\activate       # Windows
pip install -r requirements.txt
```

Trên macOS/Linux:

```bash
source venv/bin/activate
```

## Cấu hình MongoDB

Tạo file `backend/.env`:

```env
MONGO_URI=mongodb://localhost:27017
MONGO_DB_NAME=edututor
```

Có thể thay `MONGO_URI` bằng connection string của MongoDB Atlas.

## Chạy backend

Luôn chạy backend bằng Python trong `venv` để tránh lỗi nhầm Python hệ thống (`ModuleNotFoundError`):

### Cách 1: Chạy trực tiếp qua Python của venv (Khuyên dùng trên Windows)

```powershell
cd backend
.\venv\Scripts\python.exe manage.py check
.\venv\Scripts\python.exe manage.py migrate
.\venv\Scripts\python.exe manage.py runserver
```

Hoặc sử dụng script khởi động nhanh có sẵn:

```powershell
# Trên PowerShell:
.\run_dev.ps1

# Hoặc trên Command Prompt (cmd):
run_dev.bat
```

### Cách 2: Kích hoạt venv trước khi chạy

```powershell
cd backend
.\venv\Scripts\Activate.ps1
python manage.py runserver
```

> **Lưu ý PowerShell ExecutionPolicy:** Nếu PowerShell báo lỗi script execution bị chặn khi chạy `Activate.ps1`, bạn có thể chạy kích hoạt cho phiên làm việc hiện tại:
> ```powershell
> powershell -ExecutionPolicy Bypass -File .\venv\Scripts\Activate.ps1
> ```
> Hoặc đơn giản nhất là dùng **Cách 1** (`.\venv\Scripts\python.exe manage.py runserver`) không bao giờ bị ảnh hưởng bởi chính sách bảo mật PowerShell.

Backend chạy tại `http://localhost:8000`.


## Kiểm tra MongoDB

```bash
python manage.py shell -c "from mongoengine import get_connection; print(get_connection().admin.command('ping'))"
```

Kết quả thành công có dạng `{'ok': 1.0}`.

## Làm việc với User MongoDB

User được lưu trong collection `users` thông qua MongoEngine:

```python
from accounts.documents import Student, Parent

Student.objects.all()
Parent.objects.all()
```

MongoEngine tự tạo collection khi bản ghi đầu tiên được lưu. Không cần chạy `makemigrations` cho các document MongoDB.

## Trạng thái API

REST API nằm tại `/api/v1/` (tài liệu Swagger do drf-spectacular sinh tự động), giao diện quản trị tại `/admin/`.

## Kiểm thử tự động

```bash
pip install -r requirements-dev.txt
python manage.py test
```

`manage.py test` luôn dùng MongoDB giả trong bộ nhớ (`mongomock`) và bỏ qua `MONGODB_URI` trong `.env`, nên không bao giờ chạm vào database thật. Mỗi test bắt đầu từ database rỗng. Thư mục `tests/` gồm: `test_auth.py` (đăng ký, xác minh email, liên kết mạng xã hội), `test_api.py` (giới hạn tốc độ, giá, token), `test_admin.py` (đăng nhập admin, phân quyền, đặt lại mật khẩu, an toàn dữ liệu), `test_ops.py` (lệnh quản trị, proxy).

## Phân quyền Admin

Super Admin có mọi quyền. Admin thường chỉ làm được những thao tác ghi mà họ được cấp quyền (danh sách trong `accounts/admin_access.py`: `students.manage`, `tutors.manage`, `tutors.credentials`, `subjects.manage`, `blog.manage`, `slides.manage`, `notifications.manage`, `schedules.manage`, `requests.manage`, `recruitment.manage`, `feedback.manage`, `payments.manage`, `users.delete`). Super Admin cấp quyền ở trang Quản lý Admin. Tài khoản admin cũ chưa từng có danh sách quyền (`permissions` rỗng/không tồn tại trong DB) vẫn được toàn quyền cho tới khi được cấp danh sách.

Cấp quyền hàng loạt (chạy thử trước, thêm `--apply` để ghi):

```bash
python manage.py grant_admin_permissions --email staff@example.com --permissions tutors.manage,blog.manage
python manage.py grant_admin_permissions --permissions all --apply
```

## Lệnh vận hành

- `python manage.py ensure_mongo_indexes` tạo đủ collection và index (Render chạy lệnh này khi build).
- `python manage.py purge_unverified_users --days 7 [--apply]` xóa tài khoản đăng ký nhưng không xác minh email.
- Biến `TRUSTED_PROXY_COUNT`: số proxy tin cậy trước Django; xem `/admin/diagnostics/client-ip/` (Super Admin) để chọn giá trị.
