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


class LessonCompletionTests(MongoTestCase):
    """Completing a lesson through the request endpoint follows the attendance rules."""

    def setUp(self):
        super().setUp()
        from lessons.documents import LearningRequest
        self.student = Student(slug='s', name='S', email='s@example.com').save()
        self.tutor = make_tutor()
        self.subject = Subject(slug='m', name='M', status=1).save()
        self.request = LearningRequest(
            student=self.student, requested_by_type='student', requested_by_id=int(self.student.id),
            tutor=self.tutor, subject=self.subject, status='accepted',
        ).save()

    def lesson(self, days_from_today):
        return Lesson(
            request=self.request, tutor=self.tutor, student=self.student, subject=self.subject,
            session_date=datetime.date.today() + datetime.timedelta(days=days_from_today),
            start_time='08:00', end_time='09:00', mode='online', meeting_url='http://m', status='scheduled',
        ).save()

    def complete(self):
        return authed(self.tutor).patch(f'/api/v1/lessons/{self.request.id}/', {'status': 'completed'}, format='json')

    def test_a_lesson_that_has_not_started_cannot_be_completed(self):
        future = self.lesson(3)
        self.assertEqual(self.complete().status_code, 403)
        self.assertEqual(Lesson.objects(id=future.id).first().status, 'scheduled')

    def test_a_past_lesson_can_be_completed_and_a_recurring_series_stays_open(self):
        past = self.lesson(-2)
        future = self.lesson(5)
        self.assertEqual(self.complete().status_code, 200)
        self.assertEqual(Lesson.objects(id=past.id).first().status, 'completed')
        self.assertEqual(Lesson.objects(id=future.id).first().status, 'scheduled', 'later sessions are untouched')
        from lessons.documents import LearningRequest
        self.assertEqual(LearningRequest.objects(id=self.request.id).first().status, 'accepted')

    def test_the_request_is_completed_once_no_session_is_left(self):
        self.lesson(-2)
        self.assertEqual(self.complete().status_code, 200)
        from lessons.documents import LearningRequest
        self.assertEqual(LearningRequest.objects(id=self.request.id).first().status, 'completed')
        self.assertEqual(self.complete().status_code, 403)  # nothing left to update


class ClassApplicationDecisionTests(MongoTestCase):
    def test_only_one_applicant_can_be_accepted_even_with_a_stale_posting(self):
        from accounts.documents import User
        from api.v1.accounts.services import register_user, token_pair_for
        from tutors.documents import JobApplication
        user = register_user(username='p', email='p@example.com', password=PASSWORD)
        User.objects(id=user.id).update(set__email_verified=True)
        student = Student(slug='p', name='P', email='p@example.com').save()
        subject = Subject(slug='m', name='M', status=1).save()
        job = JobPosting(slug='j', posted_by_type='student', posted_by_id=int(student.id), subject=subject,
                         title='t', description='d', teaching_mode='online').save()
        first = JobApplication(job_posting=job, tutor=make_tutor('t1', 't1@example.com')).save()
        second = JobApplication(job_posting=job, tutor=make_tutor('t2', 't2@example.com')).save()
        client = APIClient()
        client.credentials(HTTP_AUTHORIZATION='Bearer ' + token_pair_for(User.objects(id=user.id).first())['access'])

        def accept(application):
            return client.patch(f'/api/v1/tutors/jobs/requests/mine/applications/{application.id}/',
                                {'status': 'accepted'}, format='json')

        # A rival request closes the posting between this request's "is it open?"
        # check and its own write; the atomic claim must catch that.
        from api.v1.tutors import views as tutor_views
        original = tutor_views._student_for_job_owner

        def rival_wins(posting):
            accept_first = JobApplication.objects(id=first.id)
            accept_first.update(set__status='accepted')
            JobPosting.objects(id=posting.id).update(set__status='closed')
            return original(posting)

        with mock.patch.object(tutor_views, '_student_for_job_owner', side_effect=rival_wins):
            self.assertEqual(accept(second).status_code, 409)
        self.assertEqual(accept(first).status_code, 409)  # already handled
        self.assertEqual(JobApplication.objects(job_posting=job, status='accepted').count(), 1)


class PublicTutorFilterTests(MongoTestCase):
    def slugs(self, query):
        data = APIClient().get('/api/v1/tutors/', query).json()
        return {item['slug'] for item in (data['results'] if isinstance(data, dict) else data)}

    def test_a_tutor_teaching_both_ways_matches_online_and_offline(self):
        for slug, mode in (('on', 'online'), ('off', 'offline'), ('two', 'both')):
            tutor = make_tutor(slug, slug + '@example.com')
            type(tutor).objects(id=tutor.id).update(set__teaching_mode=mode)
        self.assertEqual(self.slugs({'teaching_mode': 'online'}), {'on', 'two'})
        self.assertEqual(self.slugs({'teaching_mode': 'offline'}), {'off', 'two'})

    def test_grade_12_is_not_primary_school(self):
        from tutors.documents import TutorSubject
        subject = Subject(slug='m', name='M', status=1).save()
        for slug, level in (('small', 'Lớp 1'), ('big', 'Lớp 12')):
            TutorSubject(tutor=make_tutor(slug, slug + '@example.com'), subject=subject, level=level).save()
        self.assertEqual(self.slugs({'grade': 'primary'}), {'small'})

    def test_a_tutor_can_clear_the_birth_year_and_fees(self):
        tutor = make_tutor('c', 'c@example.com')
        type(tutor).objects(id=tutor.id).update(set__birth_year=1999, set__hourly_rate_min=100, set__hourly_rate_max=200)
        client = APIClient()
        client.credentials(HTTP_AUTHORIZATION='Bearer ' + tutor_token_pair(type(tutor).objects(id=tutor.id).first())['access'])
        response = client.patch('/api/v1/tutors/auth/profile/',
                                {'birth_year': '', 'hourly_rate_min': '', 'hourly_rate_max': ''}, format='multipart')
        self.assertEqual(response.status_code, 200, response.content)
        saved = type(tutor).objects(id=tutor.id).first()
        self.assertEqual((saved.birth_year, saved.hourly_rate_min, saved.hourly_rate_max), (None, None, None))


class TutorQuestionTests(MongoTestCase):
    def test_a_new_account_can_ask_a_tutor_a_question(self):
        from accounts.documents import User
        from api.v1.accounts.services import token_pair_for

        make_tutor()
        user = User(username='moi', email='moi@example.com', display_name='Người Mới', email_verified=True)
        user.set_password(PASSWORD)
        user.save()
        client = APIClient()
        client.credentials(HTTP_AUTHORIZATION='Bearer ' + token_pair_for(user)['access'])

        response = client.post(
            '/api/v1/feedback/questions/tutors/gs-a/', {'content': 'Thầy còn nhận lớp không?'}, format='json')

        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(Student.objects(email='moi@example.com').count(), 1)


class TutorApplicationEmailTests(MongoTestCase):
    def test_a_learner_address_is_refused_because_it_could_never_get_a_tutor_login(self):
        from accounts.documents import User
        from tutors.documents import TutorApplication

        user = User(username='hv', email='hv@example.com', display_name='Học viên')
        user.set_password(PASSWORD)
        user.save()

        response = APIClient().post('/api/v1/tutors/applications/', {
            'name': 'Học viên', 'email': 'HV@example.com', 'phone': '0900000000',
        }, format='multipart')

        self.assertEqual(response.status_code, 409, response.data)
        self.assertEqual(TutorApplication.objects.count(), 0)


class LockedLearnerTests(MongoTestCase):
    def test_a_locked_learner_cannot_invite_a_tutor_or_post_a_class(self):
        from accounts.documents import User
        from api.v1.accounts.services import SocialTokenError, ensure_student_profile
        from api.v1.tutors.views import _requester_profile

        user = User(username='khoa', email='khoa@example.com', display_name='Bị Khóa', email_verified=True)
        user.set_password(PASSWORD)
        user.save()
        student = ensure_student_profile(user)
        Student.objects(id=student.id).update_one(set__status='inactive')

        with self.assertRaises(SocialTokenError):
            ensure_student_profile(user)
        self.assertIsNone(_requester_profile(user))


class SecondLearnerTests(MongoTestCase):
    def test_more_than_one_website_account_can_become_a_learner(self):
        from accounts.documents import User
        from api.v1.accounts.services import ensure_student_profile

        for name in ('an', 'binh', 'chi'):
            user = User(username=name, email=f'{name}@example.com', email_verified=True)
            user.set_password(PASSWORD)
            user.save()
            self.assertIsNotNone(ensure_student_profile(user))
        self.assertEqual(Student.objects.count(), 3)
