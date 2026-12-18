"""Regressions for faults found by end-to-end testing."""

import datetime
import io

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client
from mongoengine import ValidationError
from rest_framework.test import APIClient

from accounts.cloudinary_media import _content_matches_type
from accounts.documents import Admin, Student, User
from api.v1.accounts.services import ensure_student_profile, token_pair_for
from api.v1.lessons.services import LessonWorkflowError, update_learning_request
from core.documents import Payment, Transaction
from core.middleware import OversizedNumberMiddleware
from core.validation import error_text, is_valid_phone
from lessons.booking import booking_lock
from lessons.documents import LearningRequest, Lesson
from tests.base import MongoTestCase
from tests.test_admin import logged_in
from tests.test_api import PASSWORD, authed, make_tutor
from tutors.documents import JobPosting, Subject, Tutor

TOMORROW = datetime.date.today() + datetime.timedelta(days=1)


def make_learner(name='hv'):
    user = User(username=name, email=f'{name}@example.com', display_name='Học Viên', email_verified=True)
    user.set_password(PASSWORD)
    user.save()
    return user, ensure_student_profile(user)


def learner_client(user):
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION='Bearer ' + token_pair_for(user)['access'])
    return client


def make_subject():
    return Subject(slug='toan', name='Toán').save()


def make_lesson(student, tutor, **extra):
    values = {
        'tutor': tutor, 'student': student, 'subject': make_subject(), 'session_date': TOMORROW,
        'start_time': '08:00', 'end_time': '09:00', 'mode': 'online', 'meeting_url': 'https://meet.example.com/a',
    }
    return Lesson(**{**values, **extra}).save()


class CancelLessonTests(MongoTestCase):
    def setUp(self):
        super().setUp()
        _, self.student = make_learner()
        self.lesson = make_lesson(self.student, make_tutor())
        self.client_admin = logged_in(self.make_admin(role=Admin.ROLE_SUPER_ADMIN))

    def cancel(self):
        self.client_admin.post(f'/admin/management/schedules/{self.lesson.id}/cancel/')
        self.lesson.reload()

    def test_the_schedule_page_offers_cancel_and_it_works(self):
        page = self.client_admin.get('/admin/management/schedules/')
        self.assertContains(page, f'/admin/management/schedules/{self.lesson.id}/cancel/')
        self.cancel()
        self.assertEqual(self.lesson.status, 'cancelled')

    def test_an_outcome_reported_by_the_tutor_is_kept(self):
        Lesson.objects(id=self.lesson.id).update_one(set__status='completed')
        self.cancel()
        self.assertEqual(self.lesson.status, 'completed')


class StudentEmailTests(MongoTestCase):
    def test_changing_the_email_moves_the_login_with_the_profile(self):
        _, student = make_learner()
        admin = logged_in(self.make_admin(role=Admin.ROLE_SUPER_ADMIN))

        admin.post(f'/admin/students/{student.slug}/edit/', {
            'name': student.name, 'email': 'moi@example.com', 'phone': '', 'status': 'active',
        })

        self.assertEqual(Student.objects(id=student.id).first().email, 'moi@example.com')
        login = APIClient().post(
            '/api/v1/accounts/login/unified/', {'email': 'moi@example.com', 'password': PASSWORD}, format='json')
        self.assertEqual(login.status_code, 200, login.data)


class DoubleAcceptTests(MongoTestCase):
    def test_a_second_accept_waits_for_the_first(self):
        _, student = make_learner()
        tutor = make_tutor()
        record = LearningRequest(
            student=student, requested_by_type='student', requested_by_id=int(student.id),
            tutor=tutor, subject=make_subject(), status='pending',
        ).save()

        with booking_lock(f'tutor:{tutor.id}'):
            with self.assertRaises(LessonWorkflowError):
                update_learning_request(tutor, record, 'accepted')
        # Released afterwards, including the learner lock taken before the failure.
        self.assertEqual(update_learning_request(tutor, record, 'accepted').status, 'accepted')


class QuotaTests(MongoTestCase):
    def test_rejected_submissions_do_not_use_up_the_hourly_allowance(self):
        client = APIClient()
        valid = {
            'parent_name': 'A', 'email': 'p@example.com', 'phone': '0900000000',
            'teaching_mode': 'online', 'needs_description': 'x',
        }
        for _ in range(8):
            self.assertEqual(client.post('/api/v1/contacts/', {**valid, 'phone': 'x'}, format='json').status_code, 400)
        self.assertEqual(client.post('/api/v1/contacts/', valid, format='json').status_code, 201)


class NewAccountTests(MongoTestCase):
    def test_an_account_without_a_learner_profile_gets_empty_lists(self):
        user = User(username='moi', email='moi@example.com', display_name='Mới', email_verified=True)
        user.set_password(PASSWORD)
        client = learner_client(user.save())

        for path in ('/api/v1/lessons/', '/api/v1/lessons/sessions/'):
            response = client.get(path)
            self.assertEqual((response.status_code, response.data), (200, []), path)


class BookingInputTests(MongoTestCase):
    def test_a_date_near_year_9999_is_a_validation_error_not_a_crash(self):
        user, _ = make_learner()
        response = learner_client(user).post('/api/v1/lessons/', {
            'tutorId': 1, 'subject': 'Toán', 'preferredDate': '9999-12-31', 'preferredTime': '08:00',
            'endTime': '09:00', 'mode': 'online', 'meetingUrl': 'https://meet.example.com/a',
        }, format='json')
        self.assertEqual(response.status_code, 400, response.data)

    def test_the_same_class_cannot_be_posted_twice(self):
        user, _ = make_learner()
        payload = {
            'subject_id': int(make_subject().id), 'title': 'Cần gia sư Toán', 'description': 'Lớp 9',
            'teaching_mode': 'online',
        }
        client = learner_client(user)
        codes = [client.post('/api/v1/tutors/requests/', payload, format='json').status_code for _ in range(2)]
        self.assertEqual(codes, [201, 409])
        self.assertEqual(JobPosting.objects.count(), 1)


class ViewPermissionTests(MongoTestCase):
    def test_a_blog_only_admin_cannot_read_personal_data(self):
        make_learner('bimat')
        client = logged_in(self.make_admin(permissions=['blog.manage']))

        for path in ('/admin/students/', '/admin/users/', '/admin/management/tutors/',
                     '/admin/management/tutor-candidates/', '/admin/management/activity-logs/'):
            self.assertEqual(client.get(path).status_code, 302, path)
        self.assertEqual(client.get('/admin/management/blog/').status_code, 200)
        self.assertNotContains(client.get('/admin/dashboard/'), 'bimat@example.com')

    def test_accounts_from_before_permissions_still_see_everything(self):
        client = logged_in(self.make_admin(permissions=None))
        self.assertEqual(client.get('/admin/students/').status_code, 200)


class MoneyHistoryTests(MongoTestCase):
    def test_a_tutor_with_a_paid_invoice_cannot_be_deleted(self):
        _, student = make_learner()
        tutor = make_tutor()
        Payment(
            payer_type='student', payer_id=int(student.id), tutor=tutor, student=student,
            payment_type='single', total_amount=100000, status='paid',
        ).save()
        client = logged_in(self.make_admin(role=Admin.ROLE_SUPER_ADMIN))

        response = client.post(f'/admin/management/tutors/{tutor.slug}/delete/')

        self.assertEqual(response.status_code, 409)
        self.assertIsNotNone(Tutor.objects(id=tutor.id).first())
        self.assertEqual(Payment.objects.count(), 1)


class SmallInputTests(MongoTestCase):
    def test_a_new_account_has_an_empty_inbox_instead_of_an_error(self):
        user = User(username='moi', email='moi@example.com', email_verified=True)
        user.set_password(PASSWORD)
        user.save()
        response = learner_client(user).get('/api/v1/notifications/me/')
        self.assertEqual(response.status_code, 200, response.data)

    def test_impossible_birth_year_and_experience_are_refused(self):
        client = authed(make_tutor())
        for payload in ({'birth_year': 2090}, {'experience_years': 999}):
            response = client.patch('/api/v1/tutors/auth/profile/', payload, format='json')
            self.assertEqual(response.status_code, 400, payload)

    def test_phone_numbers(self):
        self.assertTrue(is_valid_phone('090 000 0000'))
        self.assertTrue(is_valid_phone('+84 90 000 0000'))
        for bad in ('abcdef', '........', '123'):
            self.assertFalse(is_valid_phone(bad), bad)

    def test_a_renamed_file_is_not_accepted_as_a_document(self):
        program = SimpleUploadedFile('cv.pdf', b'MZ\x90\x00 not a pdf', content_type='application/pdf')
        real = SimpleUploadedFile('cv.pdf', b'%PDF-1.7\n...', content_type='application/pdf')
        self.assertFalse(_content_matches_type(program))
        self.assertTrue(_content_matches_type(real))
        self.assertEqual(real.read(5), b'%PDF-')  # rewound for the upload that follows

    def test_admin_errors_name_the_field_in_plain_language(self):
        with self.assertRaises(ValidationError) as caught:
            Tutor(slug='x', name='A' * 500, email='sai', teaching_mode='online').validate()
        text = error_text(caught.exception)
        self.assertNotIn('ValidationError', text)
        self.assertIn('Email', text)

    def test_spaces_are_not_a_password(self):
        response = APIClient().post('/api/v1/accounts/register/', {
            'username': 'khoang', 'email': 'k@example.com', 'password': ' ' * 10,
        }, format='json')
        self.assertEqual(response.status_code, 400, response.data)

    def test_the_chart_is_drawn_with_decimal_points(self):
        client = logged_in(self.make_admin(role=Admin.ROLE_SUPER_ADMIN))
        page = client.get('/admin/dashboard/').content.decode()
        self.assertIn('cy="265.00"', page)


class ManualPaymentTests(MongoTestCase):
    def test_confirming_cash_after_the_learner_clicked_pay_keeps_one_successful_transaction(self):
        user, student = make_learner()
        payment = Payment(
            payer_type='student', payer_id=int(student.id), tutor=make_tutor(), student=student,
            payment_type='single', total_amount=100000, status='pending',
        ).save()
        click = learner_client(user).post(f'/api/v1/payments/me/{payment.id}/pay/', {'method': 'cash'}, format='json')
        self.assertEqual(click.status_code, 201, click.data)

        response = logged_in(self.make_admin(role=Admin.ROLE_SUPER_ADMIN)).post(
            f'/admin/management/payments/{payment.id}/mark-paid/')

        self.assertEqual(response.status_code, 302)
        self.assertEqual(Payment.objects(id=payment.id).first().status, 'paid')
        self.assertEqual([(t.method, t.status) for t in Transaction.objects(payment=payment)], [('cash', 'success')])


class BadInputTests(MongoTestCase):
    def test_a_number_mongo_cannot_hold_is_refused_instead_of_crashing(self):
        # mongomock accepts any integer, so hand the middleware what pymongo raises.
        middleware = OversizedNumberMiddleware(None)
        self.assertEqual(middleware.process_exception(None, OverflowError()).status_code, 400)
        self.assertIsNone(middleware.process_exception(None, ValueError()))

    def test_opening_the_mark_read_address_is_not_a_crash(self):
        user, _ = make_learner()
        response = learner_client(user).get('/api/v1/notifications/me/1/read/')
        self.assertEqual(response.status_code, 405)

    def test_a_list_instead_of_an_object_is_refused(self):
        user, _ = make_learner()
        response = learner_client(user).patch(
            '/api/v1/tutors/jobs/requests/mine/applications/1/', ['accepted'], format='json')
        self.assertEqual(response.status_code, 400)

    def test_a_complaint_cannot_point_at_someone_elses_lesson(self):
        user, _ = make_learner()
        _, other = make_learner('nguoikhac')
        lesson = make_lesson(other, make_tutor())
        values = {'target_type': 'lesson', 'target_id': int(lesson.id), 'target_label': 'x', 'content': 'x' * 20}
        response = learner_client(user).post('/api/v1/feedback/complaints/me/', values, format='json')
        self.assertEqual(response.status_code, 400, response.data)


class DeleteOwnAccountTests(MongoTestCase):
    def test_it_needs_the_password(self):
        user, _ = make_learner()
        response = learner_client(user).delete('/api/v1/accounts/me/', {'password': 'sai'}, format='json')
        self.assertEqual(response.status_code, 400)
        self.assertEqual(User.objects.count(), 1)

    def test_an_unused_account_and_its_profile_are_removed(self):
        user, _ = make_learner()
        response = learner_client(user).delete('/api/v1/accounts/me/', {'password': PASSWORD}, format='json')
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual((User.objects.count(), Student.objects.count()), (0, 0))

    def test_lessons_keep_the_account(self):
        user, student = make_learner()
        make_lesson(student, make_tutor())
        response = learner_client(user).delete('/api/v1/accounts/me/', {'password': PASSWORD}, format='json')
        self.assertEqual(response.status_code, 409, response.data)
        self.assertEqual((User.objects.count(), Lesson.objects.count()), (1, 1))
