"""Public/tutor API behaviour: throttles, pricing, tutor subjects, tokens, geography."""

import datetime
from unittest import mock

from mongoengine import NotUniqueError
from rest_framework.test import APIClient

from accounts.documents import Student
from api.v1.tutors.services import tutor_token_pair
from lessons.documents import Lesson, Review
from tests.base import MongoTestCase
from tutors.documents import (
    JobPosting, Province, Subject, Tutor, TutorSubject, TutorSubjectChangeRequest,
)

PASSWORD = 'Passw0rd!x'


def make_tutor(slug='gs-a', email='a@example.com'):
    tutor = Tutor(slug=slug, name='GS A', email=email, teaching_mode='online', must_change_password=False)
    tutor.set_password(PASSWORD)
    tutor.save()
    return tutor


def authed(tutor):
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION='Bearer ' + tutor_token_pair(tutor)['access'])
    return client


class ThrottleTests(MongoTestCase):
    """Limits keyed on the account/e-mail cannot be dodged with a forged X-Forwarded-For."""

    def hammer(self, url, payload, times):
        client = APIClient()
        return [
            client.post(url, payload, format='json', HTTP_X_FORWARDED_FOR=f'10.0.{i}.{i}').status_code
            for i in range(times)
        ]

    def test_tutor_login_is_limited_per_email(self):
        make_tutor()
        codes = self.hammer('/api/v1/tutors/auth/login/', {'email': 'a@example.com', 'password': 'wrong-password'}, 13)
        self.assertEqual(codes[:10], [401] * 10)
        self.assertEqual(codes[10:], [429] * 3)

    def test_unified_login_is_limited_per_email_but_other_emails_are_not(self):
        codes = self.hammer('/api/v1/accounts/login/unified/', {'email': 'x@example.com', 'password': 'wrong-password'}, 12)
        self.assertEqual(codes[-1], 429)
        other = self.hammer('/api/v1/accounts/login/unified/', {'email': 'y@example.com', 'password': 'wrong-password'}, 1)
        self.assertEqual(other, [401])

    def test_contact_form_is_limited_per_email(self):
        payload = {
            'parent_name': 'A', 'email': 'p@example.com', 'phone': '0900000000',
            'teaching_mode': 'online', 'needs_description': 'x',
        }
        codes = self.hammer('/api/v1/contacts/', payload, 7)
        self.assertEqual(codes[:5], [201] * 5)
        self.assertEqual(codes[5:], [429] * 2)

    def test_complaints_are_limited_per_account(self):
        client = authed(make_tutor())
        codes = [client.post('/api/v1/feedback/complaints/tutor/me/', {}, format='json').status_code for _ in range(12)]
        self.assertEqual(codes[:10], [400] * 10)  # invalid body, but it still counts
        self.assertEqual(codes[10:], [429] * 2)

    def test_reads_do_not_use_up_the_write_budget(self):
        client = authed(make_tutor())
        for _ in range(15):
            self.assertEqual(client.get('/api/v1/feedback/complaints/tutor/me/').status_code, 200)
        self.assertEqual(client.post('/api/v1/feedback/complaints/tutor/me/', {}, format='json').status_code, 400)


class TutorPricingTests(MongoTestCase):
    def test_profile_price_is_capped(self):
        client = authed(make_tutor())
        too_big = client.patch('/api/v1/tutors/auth/profile/', {'hourly_rate_max': 10 ** 30}, format='json')
        self.assertEqual(too_big.status_code, 400)
        fine = client.patch('/api/v1/tutors/auth/profile/', {'hourly_rate_max': 300000}, format='json')
        self.assertEqual(fine.status_code, 200)

    def test_subject_price_and_job_budget_are_capped(self):
        from api.v1.tutors.serializers import TutorRequestCreateSerializer, TutorSubjectChangeRequestSerializer
        change = TutorSubjectChangeRequestSerializer(data={'subject_id': 1, 'action': 'add', 'price_per_hour': 10 ** 12})
        self.assertFalse(change.is_valid())
        self.assertIn('price_per_hour', change.errors)
        request = TutorRequestCreateSerializer(data={
            'subject_id': 1, 'title': 'a', 'description': 'b', 'budget_max': 10 ** 12, 'teaching_mode': 'online',
        })
        self.assertFalse(request.is_valid())
        self.assertIn('budget_max', request.errors)


class SubjectPriceChangeTests(MongoTestCase):
    URL = '/api/v1/tutors/auth/subject-change-requests/'

    def setUp(self):
        super().setUp()
        self.tutor = make_tutor()
        self.subject = Subject(slug='toan', name='Toán', status=1).save()
        self.other = Subject(slug='ly', name='Lý', status=1).save()
        TutorSubject(tutor=self.tutor, subject=self.subject, level='THPT', price_per_hour=100000).save()
        self.client = authed(self.tutor)

    def request_change(self, subject, price=None):
        body = {'subject_id': int(subject.id), 'action': 'update_price'}
        if price is not None:
            body['price_per_hour'] = price
        return self.client.post(self.URL, body, format='json')

    def test_validation(self):
        self.assertEqual(self.request_change(self.subject).status_code, 400)          # price required
        self.assertEqual(self.request_change(self.subject, 100000).status_code, 409)  # same price
        self.assertEqual(self.request_change(self.other, 5000).status_code, 409)      # not taught
        self.assertEqual(self.request_change(self.subject, 10 ** 12).status_code, 400)  # over the cap

    def test_request_waits_for_approval_and_only_one_may_be_pending(self):
        created = self.request_change(self.subject, 250000)
        self.assertEqual(created.status_code, 201)
        self.assertEqual(created.json()['action'], 'update_price')
        self.assertEqual(self.request_change(self.subject, 300000).status_code, 409)
        self.assertEqual(TutorSubject.objects(tutor=self.tutor, subject=self.subject).first().price_per_hour, 100000)

    def test_public_profile_shows_each_subject_price_even_when_unset(self):
        TutorSubject(tutor=self.tutor, subject=self.other, level=None, price_per_hour=None).save()
        data = APIClient().get('/api/v1/tutors/gs-a/').json()
        prices = {item['name']: item['price_per_hour'] for item in data['subjects']}
        self.assertEqual(prices, {'Toán': 100000, 'Lý': None})
        listed = APIClient().get('/api/v1/tutors/').json()['results'][0]
        self.assertIn('price_per_hour', listed['subjects'][0])


class TokenTests(MongoTestCase):
    def test_tutor_endpoints_accept_tutor_tokens_only(self):
        tutor = make_tutor()
        self.assertEqual(authed(tutor).get('/api/v1/tutors/auth/me/').status_code, 200)
        self.assertEqual(APIClient().get('/api/v1/tutors/auth/me/').status_code, 401)
        bad = APIClient()
        bad.credentials(HTTP_AUTHORIZATION='Bearer not-a-jwt')
        self.assertEqual(bad.get('/api/v1/tutors/auth/me/').status_code, 401)

    def test_a_revoked_tutor_token_is_refused_on_both_authenticators(self):
        tutor = make_tutor()
        client = authed(tutor)
        Tutor.objects(id=tutor.id).update(inc__token_version=1)
        self.assertEqual(client.get('/api/v1/tutors/auth/me/').status_code, 401)
        self.assertEqual(client.get('/api/v1/lessons/sessions/').status_code, 401)

    def test_inactive_tutor_token_is_refused(self):
        tutor = make_tutor()
        client = authed(tutor)
        Tutor.objects(id=tutor.id).update(set__status='inactive')
        self.assertEqual(client.get('/api/v1/tutors/auth/me/').status_code, 401)


class RegressionTests(MongoTestCase):
    def test_concurrent_review_submission_returns_409_not_500(self):
        from accounts.documents import User
        from api.v1.accounts.services import register_user, token_pair_for
        user = register_user(username='s', email='s@example.com', password=PASSWORD)
        User.objects(id=user.id).update(set__email_verified=True)
        student = Student(slug='s', name='S', email='s@example.com').save()
        tutor = make_tutor()
        subject = Subject(slug='m', name='M', status=1).save()
        lesson = Lesson(
            tutor=tutor, student=student, subject=subject, session_date=datetime.date.today(),
            start_time='08:00', end_time='09:00', mode='online', meeting_url='http://m', status='completed',
        ).save()
        client = APIClient()
        client.credentials(HTTP_AUTHORIZATION='Bearer ' + token_pair_for(User.objects(id=user.id).first())['access'])
        with mock.patch.object(Review, 'save', side_effect=NotUniqueError('duplicate')):
            response = client.post('/api/v1/feedback/reviews/', {'lesson_id': int(lesson.id), 'rating': 5}, format='json')
        self.assertEqual(response.status_code, 409)

    def test_province_stats_do_not_crash_on_online_class_posts(self):
        subject = Subject(slug='m', name='M', status=1).save()
        province = Province(slug='hn', name='Hà Nội').save()
        JobPosting(slug='online', posted_by_type='student', posted_by_id=1, subject=subject, province=None,
                   title='x', description='y', teaching_mode='online').save()
        JobPosting(slug='offline', posted_by_type='student', posted_by_id=1, subject=subject, province=province,
                   title='x', description='y', teaching_mode='offline').save()
        response = APIClient().get('/api/v1/geography/provinces/?include_stats=true')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()[0]['teaching_request_count'], 1)


class TemporaryPasswordTests(MongoTestCase):
    """A tutor holding an admin-issued password may only change it."""

    def temporary_tutor(self, **extra):
        tutor = Tutor(slug='tmp', name='Tmp', email='tmp@example.com', teaching_mode='online',
                      must_change_password=True, **extra)
        tutor.set_password(PASSWORD)
        tutor.save()
        return tutor

    def test_everything_else_is_refused_until_the_password_is_changed(self):
        client = authed(self.temporary_tutor())
        self.assertEqual(client.get('/api/v1/tutors/auth/profile/').status_code, 200)
        self.assertEqual(client.get('/api/v1/tutors/auth/me/').status_code, 200)
        blocked = client.get('/api/v1/lessons/sessions/')
        self.assertEqual(blocked.status_code, 403)
        self.assertEqual(blocked.json()['detail']['code'], 'password_change_required')
        self.assertEqual(client.patch('/api/v1/tutors/auth/profile/', {'headline': 'x'}, format='json').status_code, 403)
        self.assertEqual(client.get('/api/v1/tutors/auth/subject-change-requests/').status_code, 403)

    def test_changing_the_password_lifts_the_restriction(self):
        tutor = self.temporary_tutor()
        client = authed(tutor)
        changed = client.post('/api/v1/tutors/auth/change-password/', {
            'current_password': PASSWORD, 'new_password': 'NewPass1!xx', 'confirm_password': 'NewPass1!xx',
        }, format='json')
        self.assertEqual(changed.status_code, 200)
        fresh = authed(Tutor.objects(id=tutor.id).first())
        self.assertEqual(fresh.get('/api/v1/lessons/sessions/').status_code, 200)

    def test_tutors_who_sign_in_with_a_provider_are_not_locked_out(self):
        client = authed(self.temporary_tutor(oauth_provider='google', oauth_uid='g-1'))
        self.assertEqual(client.get('/api/v1/lessons/sessions/').status_code, 200)


class ClassBoardSearchTests(MongoTestCase):
    def test_keyword_matches_title_description_grade_and_the_class_code(self):
        subject = Subject(slug='m', name='M', status=1).save()
        for slug, title, description in (
            ('lop-toan-101', 'Gia sư Toán', 'Cần ôn thi vào lớp 10'),
            ('lop-anh-202', 'Gia sư Anh', 'Luyện giao tiếp cơ bản'),
        ):
            JobPosting(slug=slug, posted_by_type='student', posted_by_id=1, subject=subject,
                       title=title, description=description, grade='Lớp 9', teaching_mode='online').save()

        def found(keyword):
            data = APIClient().get('/api/v1/tutors/jobs/', {'posted_by': 'requester', 'search': keyword}).json()
            return sorted(item['slug'] for item in data['results'])

        self.assertEqual(found('giao tiếp'), ['lop-anh-202'])   # description only
        self.assertEqual(found('gia sư toán'), ['lop-toan-101'])  # title
        self.assertEqual(found('lop-toan'), ['lop-toan-101'])     # class code
        self.assertEqual(found('lớp 9'), ['lop-anh-202', 'lop-toan-101'])  # grade
