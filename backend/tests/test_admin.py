"""Admin site: sign-in, sessions, permissions, password recovery and data safety."""

import datetime
import re

from django.core import mail
from django.test import Client

from accounts.documents import Admin, Student
from core.documents import NotificationDelivery, Payment, SystemNotification, Transaction
from lessons.documents import LearningRequest, Lesson
from tests.base import MongoTestCase
from tutors.documents import (
    Province, Subject, Tutor, TutorSubject, TutorSubjectChangeRequest, TutorTeachingArea, Ward,
)

PASSWORD = 'Passw0rd!x'


def sign_in(client, admin, password=PASSWORD):
    return client.post('/admin/sign-in', {'email': admin.email, 'password': password})


def logged_in(admin):
    client = Client()
    response = sign_in(client, admin)
    assert response.status_code == 302, response.status_code
    return client


class SignInTests(MongoTestCase):
    def test_five_wrong_passwords_lock_that_email_even_for_the_right_one(self):
        admin = self.make_admin('boss@example.com')
        client = Client()
        for _ in range(5):
            self.assertEqual(sign_in(client, admin, 'wrong-password').status_code, 401)
        self.assertEqual(sign_in(client, admin).status_code, 429)
        # A different account is unaffected by that email's lock.
        other = self.make_admin('other@example.com')
        self.assertEqual(sign_in(Client(), other).status_code, 302)

    def test_unknown_and_known_emails_fail_the_same_way(self):
        admin = self.make_admin('boss@example.com')
        unknown = Client().post('/admin/sign-in', {'email': 'nobody@example.com', 'password': 'x' * 10})
        known = sign_in(Client(), admin, 'wrong-password')
        self.assertEqual(unknown.status_code, known.status_code)

    def test_logout_revokes_a_copied_session_cookie(self):
        admin = self.make_admin('boss@example.com')
        client = logged_in(admin)
        self.assertEqual(client.get('/admin/profile/').status_code, 200)
        stolen = Client()
        stolen.cookies = client.cookies.copy()
        self.assertEqual(stolen.get('/admin/profile/').status_code, 200)
        client.post('/admin/logout')
        self.assertEqual(stolen.get('/admin/profile/').status_code, 302)
        self.assertEqual(Admin.objects(id=admin.id).first().session_version, 2)

    def test_pages_require_a_session(self):
        self.assertEqual(Client().get('/admin/profile/').status_code, 302)


class PermissionTests(MongoTestCase):
    def create_subject(self, admin):
        client = logged_in(admin)
        client.post('/admin/management/subjects/create/', {'name': 'Toán', 'category': 'Khoa học', 'status': '1'})
        return Subject.objects.count()

    def test_a_regular_admin_needs_the_matching_permission(self):
        self.assertEqual(self.create_subject(self.make_admin('a@example.com', permissions=['blog.manage'])), 0)
        self.assertEqual(self.create_subject(self.make_admin('b@example.com', permissions=[])), 0)

    def test_matching_permission_super_admin_and_legacy_accounts_pass(self):
        self.assertEqual(self.create_subject(self.make_admin('a@example.com', permissions=['subjects.manage'])), 1)
        Subject.objects.delete()
        self.assertEqual(self.create_subject(self.make_admin('s@example.com', role=Admin.ROLE_SUPER_ADMIN)), 1)
        Subject.objects.delete()
        # permissions=None is an account created before permissions existed.
        self.assertEqual(self.create_subject(self.make_admin('legacy@example.com', permissions=None)), 1)

    def test_sensitive_documents_are_gated_too(self):
        admin = self.make_admin('a@example.com', permissions=['subjects.manage'])
        response = logged_in(admin).get('/admin/management/tutor-applications/1/document/cv/')
        self.assertEqual(response.status_code, 302)

    def edit_other(self, actor, target, permissions):
        return logged_in(actor).post(f'/admin/management/administrators/{target.slug}/edit/', {
            'name': target.name, 'email': target.email, 'role': 'admin', 'status': 'active',
            'permissions': permissions,
        })

    def test_super_admin_can_grant_permissions_and_the_grant_is_validated(self):
        boss = self.make_admin('boss@example.com', role=Admin.ROLE_SUPER_ADMIN)
        staff = self.make_admin('staff@example.com', permissions=[])
        self.edit_other(boss, staff, 'tutors.manage, blog.manage')
        self.assertEqual(Admin.objects(id=staff.id).first().permissions, ['tutors.manage', 'blog.manage'])
        self.edit_other(boss, staff, 'tutors.managee')  # typo must not silently replace the grant
        self.assertEqual(Admin.objects(id=staff.id).first().permissions, ['tutors.manage', 'blog.manage'])

    def test_a_regular_admin_cannot_grant_permissions(self):
        regular = self.make_admin('a@example.com', permissions=['tutors.manage'])
        victim = self.make_admin('b@example.com', permissions=[])
        self.edit_other(regular, victim, 'payments.manage')
        self.assertEqual(Admin.objects(id=victim.id).first().permissions, [])

    def test_changing_own_email_requires_the_current_password(self):
        admin = self.make_admin('a@example.com', permissions=[])
        client = logged_in(admin)
        payload = {'name': 'A', 'email': 'new@example.com', 'role': 'admin', 'status': 'active', 'permissions': ''}
        client.post(f'/admin/management/administrators/{admin.slug}/edit/', payload)
        self.assertEqual(Admin.objects(id=admin.id).first().email, 'a@example.com')
        client = logged_in(Admin.objects(id=admin.id).first())
        client.post(f'/admin/management/administrators/{admin.slug}/edit/', {**payload, 'current_password': PASSWORD})
        self.assertEqual(Admin.objects(id=admin.id).first().email, 'new@example.com')


class PasswordRecoveryTests(MongoTestCase):
    def run_flow(self, email):
        client = Client()
        first = client.post('/admin/forgot-password', {'email': email})
        page = client.get('/admin/otp')
        attempts = [client.post('/admin/otp', {'otp': '000000'}).status_code for _ in range(5)]
        return first.status_code, first['Location'], page.status_code, attempts

    def test_an_unknown_email_is_indistinguishable_from_a_real_admin(self):
        self.make_admin('real@example.com')
        real = self.run_flow('real@example.com')
        cache_reset = __import__('django.core.cache', fromlist=['cache']).cache
        cache_reset.clear()
        decoy = self.run_flow('ghost@example.com')
        self.assertEqual(real, decoy)
        self.assertEqual(real[3], [400, 400, 400, 400, 429])

    def test_only_a_real_admin_gets_mail_and_the_code_works_once(self):
        self.make_admin('real@example.com')
        client = Client()
        client.post('/admin/forgot-password', {'email': 'ghost@example.com'})
        self.assertEqual(len(mail.outbox), 0)
        client = Client()
        client.post('/admin/forgot-password', {'email': 'real@example.com'})
        self.assertEqual(len(mail.outbox), 1)
        code = re.search(r'\b(\d{6})\b', mail.outbox[0].body).group(1)
        done = client.post('/admin/otp', {'otp': code})
        self.assertEqual((done.status_code, done['Location']), (302, '/admin/reset-password'))
        replay = Client()
        replay.cookies = client.cookies.copy()
        self.assertNotEqual(replay.post('/admin/otp', {'otp': code}).get('Location'), '/admin/reset-password')


class TutorEditSafetyTests(MongoTestCase):
    def test_editing_a_tutor_keeps_other_subjects_areas_and_verification(self):
        boss = self.make_admin('boss@example.com', role=Admin.ROLE_SUPER_ADMIN)
        province = Province(slug='hn', name='Hà Nội').save()
        ward1 = Ward(slug='w1', code='001', province=province, name='W1').save()
        ward2 = Ward(slug='w2', code='002', province=province, name='W2').save()
        math = Subject(slug='toan', name='Toán', status=1).save()
        physics = Subject(slug='ly', name='Lý', status=1).save()
        tutor = Tutor(slug='gs', name='GS', email='gs@example.com', teaching_mode='online', is_verified=False)
        tutor.set_password(PASSWORD)
        tutor.save()
        TutorSubject(tutor=tutor, subject=math, price_per_hour=100000).save()
        TutorSubject(tutor=tutor, subject=physics, price_per_hour=200000).save()
        TutorTeachingArea(tutor=tutor, province=province, ward=ward1).save()
        TutorTeachingArea(tutor=tutor, province=province, ward=ward2).save()

        response = logged_in(boss).post('/admin/management/tutors/gs/edit/', {
            'name': 'GS Renamed', 'email': 'gs@example.com', 'subject_id': int(math.id),
            'province_id': int(province.id), 'ward_id': int(ward1.id), 'teaching_mode': 'online',
            'status': 'active', 'subject_price': '150000',
        })
        self.assertEqual(response.status_code, 302)
        tutor = Tutor.objects(slug='gs').first()
        self.assertEqual(tutor.name, 'GS Renamed')
        self.assertFalse(tutor.is_verified, 'an edit must not verify the tutor')
        prices = {link.subject.slug: link.price_per_hour for link in TutorSubject.objects(tutor=tutor).select_related()}
        self.assertEqual(prices, {'toan': 150000, 'ly': 200000})
        self.assertEqual(TutorTeachingArea.objects(tutor=tutor).count(), 2)


class SubjectSafetyTests(MongoTestCase):
    def delete(self, client, slug):
        return client.post(f'/admin/management/subjects/{slug}/delete/')

    def test_a_subject_referenced_by_a_lesson_cannot_be_deleted(self):
        boss = self.make_admin('boss@example.com', role=Admin.ROLE_SUPER_ADMIN)
        student = Student(slug='s', name='S', email='s@example.com').save()
        tutor = Tutor(slug='t', name='T', email='t@example.com', teaching_mode='online').save()
        used = Subject(slug='used', name='Dùng', category='c', status=1).save()
        free = Subject(slug='free', name='Rảnh', category='c', status=1).save()
        Lesson(tutor=tutor, student=student, subject=used, session_date=datetime.date.today(),
               start_time='08:00', end_time='09:00', mode='online', meeting_url='http://m').save()
        client = logged_in(boss)
        self.assertEqual(self.delete(client, 'used').status_code, 409)
        self.assertEqual(self.delete(client, 'free').status_code, 200)
        self.assertEqual(Subject.objects(slug='used').count(), 1)
        self.assertEqual(Subject.objects(slug='free').count(), 0)

    def test_a_subject_referenced_by_a_learning_request_cannot_be_deleted(self):
        boss = self.make_admin('boss@example.com', role=Admin.ROLE_SUPER_ADMIN)
        student = Student(slug='s', name='S', email='s@example.com').save()
        tutor = Tutor(slug='t', name='T', email='t@example.com', teaching_mode='online').save()
        used = Subject(slug='used', name='Dùng', category='c', status=1).save()
        LearningRequest(student=student, requested_by_type='student', requested_by_id=1, tutor=tutor, subject=used).save()
        self.assertEqual(self.delete(logged_in(boss), 'used').status_code, 409)


class ReviewWorkflowTests(MongoTestCase):
    def test_approving_a_price_change_updates_the_subject_price_and_notifies_the_tutor(self):
        boss = self.make_admin('boss@example.com', role=Admin.ROLE_SUPER_ADMIN)
        tutor = Tutor(slug='t', name='T', email='t@example.com', teaching_mode='online').save()
        subject = Subject(slug='toan', name='Toán', status=1).save()
        TutorSubject(tutor=tutor, subject=subject, price_per_hour=100000).save()
        change = TutorSubjectChangeRequest(tutor=tutor, subject=subject, action='update_price', price_per_hour=250000).save()
        client = logged_in(boss)
        client.post(f'/admin/management/tutor-subject-requests/{change.id}/review/', {'decision': 'approve'})
        self.assertEqual(TutorSubject.objects(tutor=tutor, subject=subject).first().price_per_hour, 250000)
        self.assertEqual(TutorSubjectChangeRequest.objects(id=change.id).first().status, 'approved')
        self.assertEqual(NotificationDelivery.objects(recipient_type='tutor', recipient_id=int(tutor.id)).count(), 1)
        # A second click on the same decision changes nothing.
        client.post(f'/admin/management/tutor-subject-requests/{change.id}/review/', {'decision': 'reject'})
        self.assertEqual(TutorSubject.objects(tutor=tutor, subject=subject).first().price_per_hour, 250000)

    def test_subject_request_list_skips_requests_whose_tutor_no_longer_exists(self):
        boss = self.make_admin('boss@example.com', role=Admin.ROLE_SUPER_ADMIN)
        gone = Tutor(slug='gone', name='Gone', email='gone@example.com', teaching_mode='online').save()
        kept = Tutor(slug='kept', name='Kept', email='kept@example.com', teaching_mode='online').save()
        subject = Subject(slug='toan', name='Toán', status=1).save()
        for tutor in (gone, kept):
            TutorSubjectChangeRequest(tutor=tutor, subject=subject, action='add', price_per_hour=100000).save()
        # Simulate legacy data: the tutor row vanished without cascading.
        Tutor._get_collection().delete_one({'_id': gone.id})
        response = logged_in(boss).get('/admin/management/tutor-subject-requests/?status=pending')
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'kept@example.com')
        self.assertNotContains(response, 'gone@example.com')

    def test_marking_a_payment_paid_creates_exactly_one_successful_transaction(self):
        boss = self.make_admin('boss@example.com', role=Admin.ROLE_SUPER_ADMIN)
        student = Student(slug='s', name='S', email='s@example.com').save()
        tutor = Tutor(slug='t', name='T', email='t@example.com', teaching_mode='online').save()
        payment = Payment(payer_type='student', payer_id=int(student.id), tutor=tutor, student=student,
                          payment_type='package', total_amount=500000).save()
        client = logged_in(boss)
        for _ in range(2):
            client.post(f'/admin/management/payments/{payment.id}/mark-paid/')
        self.assertEqual(Payment.objects(id=payment.id).first().status, 'paid')
        transactions = Transaction.objects(payment=payment)
        self.assertEqual(transactions.count(), 1)
        self.assertEqual(transactions.first().status, 'success')

    def test_a_payment_under_automatic_reconciliation_cannot_be_marked_paid_by_hand(self):
        boss = self.make_admin('boss@example.com', role=Admin.ROLE_SUPER_ADMIN)
        student = Student(slug='s', name='S', email='s@example.com').save()
        tutor = Tutor(slug='t', name='T', email='t@example.com', teaching_mode='online').save()
        payment = Payment(payer_type='student', payer_id=1, tutor=tutor, student=student, payment_type='package',
                          total_amount=1, reconciliation_receipt_id='bank-1').save()
        logged_in(boss).post(f'/admin/management/payments/{payment.id}/mark-paid/')
        self.assertEqual(Payment.objects(id=payment.id).first().status, 'pending')


class ModerationScreenTests(MongoTestCase):
    def test_the_moderation_dialog_is_actually_sent_to_the_server(self):
        boss = self.make_admin('boss@example.com', role=Admin.ROLE_SUPER_ADMIN)
        response = logged_in(boss).get('/admin/management/reviews-complaints/')
        # Without this flag the page script only rewrites the table cell and
        # nothing is saved or e-mailed.
        self.assertContains(response, 'data-server-submit="true"')

    def test_the_status_choices_of_the_admin_form_are_the_ones_the_server_accepts(self):
        boss = self.make_admin('boss@example.com', role=Admin.ROLE_SUPER_ADMIN)
        page = logged_in(boss).get('/admin/management/administrators/').content.decode()
        select = re.search(r'<select name="status"[^>]*>(.*?)</select>', page, re.S).group(1)
        self.assertEqual(re.findall(r'value="([^"]*)"', select), list(Admin.STATUS_CHOICES))

    def test_the_roles_page_offers_no_controls_that_cannot_save(self):
        boss = self.make_admin('boss@example.com', role=Admin.ROLE_SUPER_ADMIN)
        response = logged_in(boss).get('/admin/management/roles-permissions/')
        self.assertNotContains(response, 'type="button" data-resource-add')
        self.assertNotContains(response, 'users-row-menu')


class DispatchAndSchedulingTests(MongoTestCase):
    def test_dispatching_a_notification_twice_delivers_once(self):
        from core.admin_notifications import _dispatch_notification
        Student(slug='s1', name='S1', email='s1@example.com').save()
        Student(slug='s2', name='S2', email='s2@example.com').save()
        notification = SystemNotification(title='t', message='m', audience='students', status='draft').save()
        stale_copy = SystemNotification.objects(id=notification.id).first()
        _dispatch_notification(notification)
        _dispatch_notification(stale_copy)
        self.assertEqual(NotificationDelivery.objects(notification=notification).count(), 2)

    def test_schedule_conflicts_only_involve_the_same_tutor_or_student(self):
        from api.v1.lessons.services import LessonWorkflowError, _assert_slot_available_values
        s1 = Student(slug='s1', name='S1', email='s1@example.com').save()
        s2 = Student(slug='s2', name='S2', email='s2@example.com').save()
        t1 = Tutor(slug='t1', name='T1', email='t1@example.com', teaching_mode='online').save()
        t2 = Tutor(slug='t2', name='T2', email='t2@example.com', teaching_mode='online').save()
        subject = Subject(slug='m', name='M', status=1).save()
        day = datetime.date.today() + datetime.timedelta(days=3)
        Lesson(tutor=t1, student=s1, subject=subject, session_date=day, start_time='18:00', end_time='19:00',
               mode='online', meeting_url='http://m', status='scheduled').save()

        class Request:
            def __init__(self, student, tutor):
                self.student, self.tutor = student, tutor

        def clash(student, tutor):
            try:
                _assert_slot_available_values(Request(student, tutor), day, '18:30', '19:30')
            except LessonWorkflowError:
                return True
            return False

        self.assertTrue(clash(s2, t1))
        self.assertTrue(clash(s1, t2))
        self.assertFalse(clash(s2, t2))


class BannerLinkTests(MongoTestCase):
    def create(self, link):
        from unittest import mock

        from django.core.files.uploadedfile import SimpleUploadedFile
        boss = Admin.objects(email='boss@example.com').first() or self.make_admin('boss@example.com', role=Admin.ROLE_SUPER_ADMIN)
        upload = SimpleUploadedFile('b.png', b'\x89PNG\r\n\x1a\n', content_type='image/png')
        with mock.patch('templates.views.upload_banner_image', return_value={'secure_url': 'https://res.cloudinary.com/x.png', 'public_id': 'x'}):
            logged_in(boss).post('/admin/management/slides/create/', {
                'title': 'Khuyến mãi', 'status': 'active', 'link_url': link, 'image_file': upload,
            })
        from core.documents import Banner
        return Banner.objects.count()

    def test_only_site_paths_and_http_links_are_accepted(self):
        for bad in ('javascript:alert(1)', 'data:text/html,x', '//evil.example', 'ftp://x.example'):
            self.assertEqual(self.create(bad), 0, bad)
        for good in ('https://example.com/promo', '/tutors?subject=toan'):
            from core.documents import Banner
            Banner.objects.delete()
            self.assertEqual(self.create(good), 1, good)


class ReadThroughRegressionTests(MongoTestCase):
    def boss(self):
        return self.make_admin('boss@example.com', role=Admin.ROLE_SUPER_ADMIN)

    def test_deleting_a_hidden_blog_category_does_not_publish_its_posts(self):
        from core.documents import BlogCategory, BlogPost
        boss = self.boss()
        hidden = BlogCategory(slug='hidden', name='Ẩn', status=0).save()
        shown = BlogCategory(slug='shown', name='Hiện', status=1).save()
        for slug, category in (('a', hidden), ('b', shown)):
            BlogPost(slug=slug, category=category, admin=boss, title=slug, content='x',
                     status='published', published_at=datetime.datetime.now(datetime.timezone.utc)).save()
        client = logged_in(boss)
        client.post('/admin/management/blog/categories/hidden/delete/')
        client.post('/admin/management/blog/categories/shown/delete/')
        self.assertEqual(BlogPost.objects(slug='a').first().status, 'draft')
        self.assertEqual(BlogPost.objects(slug='b').first().status, 'published')

    def test_a_recurring_range_longer_than_a_year_is_refused_immediately(self):
        from django.test import RequestFactory

        from core.admin_schedules import _recurrence_dates
        request = RequestFactory().post('/x', {
            'session_date': '2030-01-01', 'recurrence_days': ['0'], 'recurrence_end_date': '9999-12-31',
        })
        with self.assertRaisesMessage(ValueError, 'tối đa một năm'):
            _recurrence_dates(request)

    def test_every_recorded_admin_action_has_a_label(self):
        from pathlib import Path

        from django.conf import settings

        from core.admin_audit import ACTION_LABELS
        base = Path(settings.BASE_DIR)
        sources = [base / 'templates' / 'views.py', *base.glob('core/admin_*.py')]
        recorded = set()
        for path in sources:
            for call in re.findall(r"record_admin_activity\(request, ([^,]+(?:else '[a-z_]+')?),", path.read_text(encoding='utf-8')):
                recorded.update(re.findall(r"'([a-z_]+)'", call))
        self.assertTrue(recorded)
        self.assertEqual(recorded - set(ACTION_LABELS), set())


class AdminListPageTests(MongoTestCase):
    def test_tutor_status_filter_matches_the_row_values(self):
        from templates.views import _tutors_page_config
        self.assertEqual(_tutors_page_config()['statuses'], ['Active', 'Inactive'])

    def test_review_page_sorts_records_with_and_without_a_date(self):
        from core.admin_reviews_complaints import reviews_complaints_page_config
        from core.documents import Complaint
        for index in range(2):
            complaint = Complaint(sender_name='A', sender_email='a@example.com', sender_type='student', target_type='other', target_label='t',
                                  content='x').save()
        Complaint.objects(id=complaint.id).update(unset__created_at=1)
        self.assertEqual(len(reviews_complaints_page_config()['rows']), 2)
