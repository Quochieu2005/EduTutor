"""Admin recruitment pipeline: review -> interview -> trial -> onboarding."""

import time
from datetime import datetime, timedelta, timezone
from io import StringIO
from unittest import mock
from urllib.parse import parse_qs, urlparse

from django.core import mail
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import override_settings

from accounts.cloudinary_media import (
    application_document_fetch_url, delete_tutor_application_documents, upload_tutor_application_document,
)
from accounts.documents import Admin, User
from tests.base import MongoTestCase
from tests.test_admin import logged_in
from tutors.documents import Tutor, TutorApplication

BASE = '/admin/management/tutor-applications'
FUTURE = '2999-01-01T10:00'


def past():
    return datetime.now(timezone.utc) - timedelta(hours=2)


class RecruitmentFlowCase(MongoTestCase):
    def setUp(self):
        super().setUp()
        self.admin = self.make_admin('boss@example.com', role=Admin.ROLE_SUPER_ADMIN)
        self.client = logged_in(self.admin)
        self.application = TutorApplication(
            name='Ứng Viên', email='candidate@example.com', phone='0900000000',
        ).save()

    def fresh(self):
        return TutorApplication.objects(id=self.application.id).first()

    def post(self, action, data=None):
        return self.client.post(f'{BASE}/{self.application.id}/{action}/', data or {})

    def review(self, decision='reviewing', note=''):
        return self.post('review', {'decision': decision, 'note': note})

    def schedule(self, stage='interview', when=FUTURE, mode='online', location='https://meet.example/abc'):
        return self.post('schedule', {
            'stage': stage, 'scheduled_at': when, 'mode': mode, 'location': location,
        })

    def decide(self, decision='approved', note='', stage=None):
        data = {'decision': decision, 'note': note}
        if stage:
            data['stage'] = stage
        return self.post('decision', data)

    def error_messages(self, response):
        return [str(m) for m in response.wsgi_request._messages]

    def pass_interview(self):
        self.review()
        self.schedule('interview')
        TutorApplication.objects(id=self.application.id).update(set__interview_at=past())
        return self.decide('approved')

    def pass_trial(self):
        self.pass_interview()
        self.schedule('trial')
        TutorApplication.objects(id=self.application.id).update(set__trial_at=past())
        return self.decide('approved')


class ReviewStepTests(RecruitmentFlowCase):
    def test_reviewing_moves_the_application_to_interview_and_emails_the_candidate(self):
        response = self.review('reviewing', 'Hồ sơ tốt')
        application = self.fresh()
        self.assertEqual((application.status, application.workflow_stage), ('reviewing', 'interview'))
        self.assertEqual(len(mail.outbox), 1)
        self.assertTrue(response['Location'].endswith('/tutor-interviews/'))

    def test_rejecting_needs_a_reason_and_stays_on_the_screening_page(self):
        self.review('rejected', '')
        self.assertEqual(self.fresh().status, 'pending')
        self.assertEqual(len(mail.outbox), 0)
        response = self.review('rejected', 'Thiếu bằng cấp')
        application = self.fresh()
        self.assertEqual((application.status, application.workflow_stage), ('rejected', 'completed'))
        self.assertEqual(application.rejected_reason, 'Thiếu bằng cấp')
        self.assertTrue(response['Location'].endswith('/tutor-approvals/'))
        self.assertEqual(len(mail.outbox), 1)

    def test_a_decision_cannot_be_sent_twice(self):
        self.review('reviewing')
        mail.outbox.clear()
        self.review('rejected', 'Đổi ý')
        self.assertEqual(self.fresh().status, 'reviewing')
        self.assertEqual(len(mail.outbox), 0)

    def test_an_unknown_decision_is_refused(self):
        self.review('approved')
        self.assertEqual(self.fresh().status, 'pending')


class ScheduleStepTests(RecruitmentFlowCase):
    def test_a_brand_new_application_cannot_be_scheduled_before_review(self):
        response = self.schedule('interview')
        self.assertIsNone(self.fresh().interview_at)
        self.assertTrue(any('duyệt hồ sơ' in text for text in self.error_messages(response)))

    def test_interview_is_scheduled_with_mode_location_and_an_email(self):
        self.review()
        mail.outbox.clear()
        self.schedule('interview', mode='offline', location='Số 1 Nguyễn Huệ')
        application = self.fresh()
        self.assertEqual(application.interview_mode, 'offline')
        self.assertEqual(application.interview_location, 'Số 1 Nguyễn Huệ')
        self.assertIsNotNone(application.interview_at)
        self.assertEqual(len(mail.outbox), 1)

    def test_scheduling_rejects_past_times_missing_places_and_bad_modes(self):
        self.review()
        self.schedule('interview', when='2000-01-01T10:00')
        self.assertIsNone(self.fresh().interview_at)
        self.schedule('interview', location='')
        self.assertIsNone(self.fresh().interview_at)
        self.schedule('interview', mode='phone')
        self.assertIsNone(self.fresh().interview_at)
        self.schedule('interview', when='không phải ngày')
        self.assertIsNone(self.fresh().interview_at)

    def test_trial_cannot_be_scheduled_before_the_interview_is_passed(self):
        self.review()
        self.schedule('trial')
        self.assertIsNone(self.fresh().trial_at)

    def test_an_interview_can_be_rescheduled_until_it_is_decided(self):
        self.review()
        self.schedule('interview', when='2999-01-01T10:00')
        first = self.fresh().interview_at
        self.schedule('interview', when='2999-02-02T10:00')
        self.assertNotEqual(self.fresh().interview_at, first)

    def test_scheduled_time_round_trips_as_vietnam_time_on_the_page(self):
        self.review()
        self.schedule('interview', when='2999-01-01T10:00')
        # Stored as UTC (03:00) ...
        stored = TutorApplication.objects(id=self.application.id).first().interview_at
        self.assertEqual(stored.replace(tzinfo=None), datetime(2999, 1, 1, 3, 0))
        # ... and shown back to the admin as the Vietnam time they typed.
        page = self.client.get('/admin/management/tutor-interviews/').content.decode()
        self.assertIn('value="2999-01-01T10:00"', page)
        self.assertIn('10:00 · 01/01/2999', page)

    def test_a_finished_application_cannot_be_rescheduled(self):
        self.review('rejected', 'Không phù hợp')
        self.schedule('interview')
        self.assertIsNone(self.fresh().interview_at)


class DecisionStepTests(RecruitmentFlowCase):
    def test_result_cannot_be_recorded_before_anything_is_scheduled(self):
        self.review()
        self.decide('approved')
        self.assertEqual(self.fresh().workflow_stage, 'interview')

    def test_pass_is_refused_while_the_interview_is_still_in_the_future(self):
        self.review()
        self.schedule('interview')
        response = self.decide('approved')
        self.assertEqual(self.fresh().workflow_stage, 'interview')
        self.assertTrue(any('chưa diễn ra' in text for text in self.error_messages(response)))

    def test_pass_is_accepted_after_the_interview_time_and_opens_the_trial(self):
        response = self.pass_interview()
        application = self.fresh()
        self.assertEqual((application.status, application.workflow_stage), ('reviewing', 'trial'))
        self.assertTrue(response['Location'].endswith('/tutor-trials/'))

    def test_failing_the_interview_needs_a_reason_and_closes_the_application(self):
        self.review()
        self.schedule('interview')
        self.decide('rejected', '')
        self.assertEqual(self.fresh().status, 'reviewing')
        self.decide('rejected', 'Chưa đạt yêu cầu chuyên môn')
        application = self.fresh()
        self.assertEqual((application.status, application.workflow_stage), ('rejected', 'completed'))

    def test_a_stale_stage_from_an_old_tab_is_refused(self):
        self.pass_interview()
        self.decide('approved', stage='interview')
        self.assertEqual(self.fresh().workflow_stage, 'trial')
        self.assertEqual(self.fresh().status, 'reviewing')

    def test_passing_the_trial_hands_the_candidate_to_onboarding(self):
        response = self.pass_trial()
        application = self.fresh()
        self.assertEqual((application.status, application.workflow_stage), ('approved', 'onboarding'))
        self.assertEqual(application.onboarding_status, 'pending')
        self.assertTrue(response['Location'].endswith('/tutor-onboarding/'))

    def test_a_result_cannot_be_recorded_twice(self):
        self.pass_trial()
        mail.outbox.clear()
        self.decide('rejected', 'Đổi ý')
        self.assertEqual(self.fresh().status, 'approved')
        self.assertEqual(len(mail.outbox), 0)


class OnboardingStepTests(RecruitmentFlowCase):
    def onboard(self, status='processing', action='status'):
        return self.post('onboarding', {'onboarding_status': status, 'action': action})

    def test_only_approved_candidates_can_be_onboarded(self):
        self.review()
        self.onboard()
        self.assertEqual(Tutor.objects.count(), 0)

    def test_onboarding_creates_the_tutor_account_and_emails_a_temporary_password(self):
        self.pass_trial()
        mail.outbox.clear()
        self.onboard('processing')
        tutor = Tutor.objects(email='candidate@example.com').first()
        self.assertIsNotNone(tutor)
        self.assertTrue(tutor.must_change_password)
        self.assertTrue(tutor.is_verified, 'a tutor who passed every round is created verified')
        self.assertEqual(self.fresh().onboarded_tutor.id, tutor.id)
        self.assertEqual(self.fresh().onboarding_status, 'processing')
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn('Mật khẩu tạm thời', mail.outbox[0].body)

    def test_the_temporary_password_actually_logs_the_tutor_in(self):
        import re
        from api.v1.tutors.services import login_tutor

        self.pass_trial()
        mail.outbox.clear()
        self.onboard('processing')
        password = re.search(r'Mật khẩu tạm thời: (\S+)', mail.outbox[0].body).group(1)
        self.assertEqual(login_tutor(email='candidate@example.com', password=password).email, 'candidate@example.com')

    def test_completing_before_an_account_exists_is_refused(self):
        self.pass_trial()
        self.onboard('completed', action='status')
        # The first call creates the account (processing is implied); completion needs a second call.
        self.assertNotEqual(self.fresh().workflow_stage, 'completed')

    def test_completing_after_the_account_exists_closes_the_pipeline(self):
        self.pass_trial()
        self.onboard('processing')
        self.onboard('completed')
        application = self.fresh()
        self.assertEqual((application.onboarding_status, application.workflow_stage), ('completed', 'completed'))
        self.assertEqual(Tutor.objects.count(), 1)

    def test_an_existing_tutor_with_the_same_email_is_reused_not_duplicated(self):
        existing = Tutor(slug='old', name='Cũ', email='candidate@example.com', teaching_mode='online').save()
        self.pass_trial()
        self.onboard('processing')
        self.assertEqual(Tutor.objects.count(), 1)
        self.assertFalse(Tutor.objects(id=existing.id).first().is_verified, 'a reused account is left as it was')
        self.assertEqual(self.fresh().onboarded_tutor.id, existing.id)

    def test_an_email_owned_by_a_student_account_blocks_account_creation(self):
        user = User(username='hocvien', email='candidate@example.com')
        user.set_password('Passw0rd!x')
        user.save()
        self.pass_trial()
        self.onboard('processing')
        self.assertEqual(Tutor.objects.count(), 0)
        self.assertIsNone(self.fresh().onboarded_tutor)


class DeleteStepTests(RecruitmentFlowCase):
    def test_deleting_removes_the_record_and_cleans_up_its_files(self):
        TutorApplication.objects(id=self.application.id).update(
            set__cv_file='https://res.cloudinary.com/demo/raw/upload/v1/Edututor/tutor-applications/a/cv.pdf',
            set__id_card_file='https://res.cloudinary.com/demo/image/upload/v1/Edututor/tutor-applications/a/id.jpg',
        )
        with mock.patch('templates.views.delete_tutor_application_documents') as cleanup:
            response = self.post('delete')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(TutorApplication.objects.count(), 0)
        cleanup.assert_called_once()
        self.assertEqual(len(cleanup.call_args.args[0]), 2)

    def test_an_unknown_application_returns_404(self):
        self.assertEqual(self.client.post(f'{BASE}/999999/delete/').status_code, 404)

    def test_a_failing_cleanup_never_blocks_the_delete(self):
        TutorApplication.objects(id=self.application.id).update(
            set__cv_file='https://res.cloudinary.com/demo/raw/upload/v1/Edututor/tutor-applications/a/cv.pdf',
        )
        with mock.patch('cloudinary.uploader.destroy', side_effect=RuntimeError('network down')), \
                override_settings(CLOUDINARY_ENABLED=True, CLOUDINARY_CLOUD_NAME='demo',
                                  CLOUDINARY_API_KEY='k', CLOUDINARY_API_SECRET='s'):
            response = self.post('delete')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(TutorApplication.objects.count(), 0)


@override_settings(
    CLOUDINARY_ENABLED=True, CLOUDINARY_CLOUD_NAME='demo', CLOUDINARY_API_KEY='k',
    CLOUDINARY_API_SECRET='s', CLOUDINARY_ROOT_FOLDER='Edututor',
)
class CloudinaryCleanupTests(MongoTestCase):
    def test_only_files_in_the_applications_folder_of_this_account_are_deleted(self):
        urls = [
            'https://res.cloudinary.com/demo/raw/upload/v12/Edututor/tutor-applications/a/cv-1.pdf',
            'https://res.cloudinary.com/demo/image/upload/v12/Edututor/tutor-applications/a/id-1.jpg',
            'https://res.cloudinary.com/other/image/upload/v1/Edututor/tutor-applications/a/x.jpg',
            'https://res.cloudinary.com/demo/image/upload/v1/Edututor/users/me/avatar.jpg',
            'not a url', '', None,
        ]
        with mock.patch('cloudinary.uploader.destroy') as destroy:
            deleted = delete_tutor_application_documents(urls)
        self.assertEqual(deleted, 2)
        calls = {(c.args[0], c.kwargs['resource_type']) for c in destroy.call_args_list}
        self.assertEqual(calls, {
            ('Edututor/tutor-applications/a/cv-1.pdf', 'raw'),
            ('Edututor/tutor-applications/a/id-1', 'image'),
        })

    @override_settings(CLOUDINARY_ENABLED=False)
    def test_nothing_happens_when_cloudinary_is_not_configured(self):
        with mock.patch('cloudinary.uploader.destroy') as destroy:
            self.assertEqual(delete_tutor_application_documents(
                ['https://res.cloudinary.com/demo/raw/upload/v1/Edututor/tutor-applications/a/cv.pdf']), 0)
        destroy.assert_not_called()


@override_settings(
    CLOUDINARY_ENABLED=True, CLOUDINARY_CLOUD_NAME='demo', CLOUDINARY_API_KEY='k',
    CLOUDINARY_API_SECRET='s', CLOUDINARY_ROOT_FOLDER='Edututor',
)
class PrivateApplicantDocumentTests(MongoTestCase):
    """CVs and ID cards must not be readable by whoever happens to hold the stored address."""

    FOLDER = 'Edututor/tutor-applications/a'
    PUBLIC = f'https://res.cloudinary.com/demo/image/upload/v1/{FOLDER}/cv-1.pdf'
    PRIVATE = f'https://res.cloudinary.com/demo/image/authenticated/v1/{FOLDER}/cv-1.pdf'
    SIGNED = f'https://res.cloudinary.com/demo/image/authenticated/s--Ab12_-xy--/v1/{FOLDER}/cv-1.pdf'

    def test_new_uploads_are_private_and_stored_without_a_signature(self):
        upload = SimpleUploadedFile('cv.pdf', b'%PDF-1.4', content_type='application/pdf')
        with mock.patch('cloudinary.uploader.upload', return_value={'secure_url': self.SIGNED}) as send:
            result = upload_tutor_application_document(upload, 'a', 'cv_file')
        self.assertEqual(send.call_args.kwargs['type'], 'authenticated')
        self.assertEqual(result['secure_url'], self.PRIVATE)

    def test_a_private_file_is_read_through_a_link_that_expires(self):
        link = application_document_fetch_url(self.PRIVATE)
        parts = urlparse(link)
        query = parse_qs(parts.query)
        self.assertEqual((parts.hostname, parts.path), ('api.cloudinary.com', '/v1_1/demo/image/download'))
        self.assertEqual(query['public_id'], [f'{self.FOLDER}/cv-1'])
        self.assertEqual((query['format'], query['type']), (['pdf'], ['authenticated']))
        self.assertLessEqual(int(query['expires_at'][0]) - time.time(), 60)
        self.assertIn('signature', query)

    def test_a_raw_file_keeps_its_extension_in_the_public_id(self):
        link = application_document_fetch_url(
            f'https://res.cloudinary.com/demo/raw/authenticated/v1/{self.FOLDER}/cv.docx')
        self.assertEqual(parse_qs(urlparse(link).query)['public_id'], [f'{self.FOLDER}/cv.docx'])

    def test_an_older_public_file_is_read_through_a_signed_link_too(self):
        query = parse_qs(urlparse(application_document_fetch_url(self.PUBLIC)).query)
        self.assertEqual((query['type'], query['public_id']), (['upload'], [f'{self.FOLDER}/cv-1']))

    def test_a_foreign_address_is_left_as_it_is(self):
        url = 'https://example.com/cv.pdf'
        self.assertEqual(application_document_fetch_url(url), url)

    def test_deleting_a_private_file_names_its_delivery_type(self):
        with mock.patch('cloudinary.uploader.destroy') as destroy:
            self.assertEqual(delete_tutor_application_documents([self.PRIVATE]), 1)
        self.assertEqual(destroy.call_args.kwargs['type'], 'authenticated')

    def test_the_command_moves_old_files_only_when_told_to(self):
        TutorApplication(name='A', email='a@example.com', phone='0900000000', cv_file=self.PUBLIC).save()
        with mock.patch('cloudinary.uploader.rename', return_value={'secure_url': self.SIGNED}) as rename:
            call_command('protect_applicant_documents', stdout=StringIO())
            rename.assert_not_called()
            call_command('protect_applicant_documents', '--apply', stdout=StringIO())
        rename.assert_called_once()
        self.assertEqual(rename.call_args.kwargs['to_type'], 'authenticated')
        self.assertEqual(TutorApplication.objects.first().cv_file, self.PRIVATE)


@override_settings(
    CLOUDINARY_ENABLED=True, CLOUDINARY_CLOUD_NAME='demo', CLOUDINARY_API_KEY='k',
    CLOUDINARY_API_SECRET='s', CLOUDINARY_ROOT_FOLDER='Edututor',
)
class AdminDocumentViewTests(RecruitmentFlowCase):
    def test_the_admin_view_reads_a_private_cv_through_a_signed_link(self):
        TutorApplication.objects(id=self.application.id).update(
            set__cv_file='https://res.cloudinary.com/demo/image/authenticated/v1/Edututor/tutor-applications/a/cv.pdf',
        )
        with mock.patch('templates.views.urlopen') as fetch:
            remote = fetch.return_value.__enter__.return_value
            remote.read.return_value = b'%PDF-1.4 cv'
            remote.headers.get_content_type.return_value = 'application/octet-stream'
            response = self.client.get(f'{BASE}/{self.application.id}/document/cv/')
        self.assertEqual((response.status_code, response['Content-Type']), (200, 'application/pdf'))
        self.assertTrue(fetch.call_args.args[0].full_url.startswith('https://api.cloudinary.com/v1_1/demo/image/download?'))


class TrialCase(RecruitmentFlowCase):
    def issue(self):
        return self.post('trial-account')

    def trial_tutor(self):
        return Tutor.objects(email='candidate@example.com').first()

    def to_trial_stage(self, scheduled=True):
        self.pass_interview()
        if scheduled:
            self.schedule('trial', when=FUTURE)

    def client_for(self, tutor):
        from rest_framework.test import APIClient
        from api.v1.tutors.services import tutor_token_pair

        client = APIClient()
        client.credentials(HTTP_AUTHORIZATION='Bearer ' + tutor_token_pair(tutor)['access'])
        return client

    def temp_password(self):
        import re
        return re.search(r'Mật khẩu tạm thời: (\S+)', mail.outbox[-1].body).group(1)


class TrialAccountTests(TrialCase):
    def test_the_trials_page_offers_to_issue_then_to_resend_the_account(self):
        self.to_trial_stage()
        page = self.client.get('/admin/management/tutor-trials/').content.decode()
        self.assertIn('Cấp tài khoản dạy thử', page)
        self.assertIn('Chưa cấp', page)
        self.issue()
        page = self.client.get('/admin/management/tutor-trials/').content.decode()
        self.assertIn('Gửi lại tài khoản dạy thử', page)
        self.assertIn('Hết hạn', page)

    def test_an_account_needs_the_trial_stage_and_a_scheduled_time(self):
        self.review()
        self.issue()
        self.assertIsNone(self.trial_tutor())
        self.to_trial_stage(scheduled=False)
        self.issue()
        self.assertIsNone(self.trial_tutor())

    def test_issuing_creates_a_limited_account_that_expires_after_the_trial(self):
        self.to_trial_stage()
        mail.outbox.clear()
        self.issue()
        tutor = self.trial_tutor()
        self.assertEqual(tutor.status, Tutor.STATUS_TRIAL)
        self.assertTrue(tutor.must_change_password)
        self.assertFalse(tutor.is_verified)
        trial_at = self.fresh().trial_at
        self.assertEqual(tutor.trial_expires_at, trial_at + timedelta(days=7))
        self.assertEqual(self.fresh().trial_tutor.id, tutor.id)
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn('hết hạn', mail.outbox[0].body)

    def test_the_temporary_password_signs_in_and_the_account_stays_out_of_the_public_directory(self):
        from api.v1.tutors.services import login_tutor
        from rest_framework.test import APIClient

        self.to_trial_stage()
        self.issue()
        password = self.temp_password()
        self.assertEqual(login_tutor(email='candidate@example.com', password=password).email, 'candidate@example.com')
        listing = APIClient().get('/api/v1/tutors/')
        self.assertEqual(listing.status_code, 200)
        self.assertNotIn('candidate@example.com', listing.content.decode())
        self.assertNotIn(self.trial_tutor().slug, listing.content.decode())

    def test_a_trial_account_can_read_its_profile_but_not_take_work(self):
        self.to_trial_stage()
        self.issue()
        tutor = self.trial_tutor()
        Tutor.objects(id=tutor.id).update(set__must_change_password=False)
        client = self.client_for(self.trial_tutor())
        me = client.get('/api/v1/tutors/auth/me/')
        self.assertEqual(me.status_code, 200)
        self.assertTrue(me.json()['is_trial'])
        self.assertEqual(client.patch('/api/v1/tutors/auth/profile/', {'headline': 'Xin chào'}, format='json').status_code, 200)
        self.assertEqual(client.post('/api/v1/tutors/auth/subject-change-requests/', {
            'subject_id': 1, 'action': 'add', 'price_per_hour': 100000}, format='json').status_code, 403)
        self.assertEqual(client.post('/api/v1/tutors/jobs/any-job/apply/', {}, format='json').status_code, 403)

    def test_an_expired_trial_account_can_no_longer_sign_in(self):
        from api.v1.tutors.services import TutorAuthError, login_tutor

        self.to_trial_stage()
        self.issue()
        password = self.temp_password()
        tutor = self.trial_tutor()
        client = self.client_for(tutor)
        Tutor.objects(id=tutor.id).update(set__must_change_password=False)
        self.assertEqual(client.get('/api/v1/tutors/auth/me/').status_code, 200)
        Tutor.objects(id=tutor.id).update(set__trial_expires_at=past())
        with self.assertRaises(TutorAuthError):
            login_tutor(email='candidate@example.com', password=password)
        self.assertEqual(client.get('/api/v1/tutors/auth/me/').status_code, 401)

    def test_the_trial_password_is_random_and_must_be_changed_at_first_sign_in(self):
        from api.v1.tutors.services import login_tutor

        self.to_trial_stage()
        self.issue()
        password = self.temp_password()
        self.assertEqual(len(password), 12)
        self.assertNotEqual(password, '1234567890')
        self.assertTrue(login_tutor(email='candidate@example.com', password=password).must_change_password)

    def test_reissuing_replaces_the_password_and_revokes_old_sessions(self):
        from api.v1.tutors.services import TutorAuthError, login_tutor

        self.to_trial_stage()
        self.issue()
        first = self.temp_password()
        Tutor.objects(email='candidate@example.com').update(set__must_change_password=False)
        old_client = self.client_for(self.trial_tutor())
        self.assertEqual(old_client.get('/api/v1/tutors/auth/me/').status_code, 200)
        self.issue()
        second = self.temp_password()
        self.assertNotEqual(first, second)
        self.assertEqual(Tutor.objects.count(), 1)
        with self.assertRaises(TutorAuthError):
            login_tutor(email='candidate@example.com', password=first)
        self.assertEqual(login_tutor(email='candidate@example.com', password=second).email, 'candidate@example.com')
        self.assertEqual(old_client.get('/api/v1/tutors/auth/me/').status_code, 401)

    def test_rescheduling_the_trial_moves_the_account_deadline(self):
        self.to_trial_stage()
        self.issue()
        first = self.trial_tutor().trial_expires_at
        self.schedule('trial', when='2999-02-02T10:00')
        self.assertGreater(self.trial_tutor().trial_expires_at, first)

    def test_an_email_that_already_has_an_account_blocks_issuing(self):
        self.to_trial_stage()
        Tutor(slug='real', name='Thật', email='candidate@example.com', teaching_mode='online').save()
        self.issue()
        self.assertIsNone(self.fresh().trial_tutor)
        self.assertEqual(Tutor.objects.count(), 1)

    def test_failing_the_trial_removes_the_trial_account(self):
        self.to_trial_stage()
        self.issue()
        TutorApplication.objects(id=self.application.id).update(set__trial_at=past())
        self.decide('rejected', 'Chưa đạt buổi dạy thử')
        self.assertEqual(Tutor.objects.count(), 0)
        self.assertEqual(self.fresh().status, 'rejected')

    def test_passing_the_trial_and_onboarding_promote_the_same_account(self):
        from api.v1.tutors.services import TutorAuthError, login_tutor

        self.to_trial_stage()
        self.issue()
        trial_password = self.temp_password()
        trial_id = self.trial_tutor().id
        TutorApplication.objects(id=self.application.id).update(set__trial_at=past())
        self.decide('approved')
        mail.outbox.clear()
        self.post('onboarding', {'onboarding_status': 'processing', 'action': 'status'})
        tutor = self.trial_tutor()
        self.assertEqual(Tutor.objects.count(), 1)
        self.assertEqual(tutor.id, trial_id)
        self.assertEqual(tutor.status, Tutor.STATUS_ACTIVE)
        self.assertTrue(tutor.is_verified)
        self.assertIsNone(tutor.trial_expires_at)
        self.assertEqual(self.fresh().onboarded_tutor.id, trial_id)
        self.assertIsNone(self.fresh().trial_tutor)
        with self.assertRaises(TutorAuthError):
            login_tutor(email='candidate@example.com', password=trial_password)
        self.assertEqual(login_tutor(email='candidate@example.com', password=self.temp_password()).id, trial_id)

    def test_deleting_the_application_removes_its_trial_account(self):
        self.to_trial_stage()
        self.issue()
        with mock.patch('templates.views.delete_tutor_application_documents'):
            self.post('delete')
        self.assertEqual(Tutor.objects.count(), 0)

    def test_the_admin_status_toggle_cannot_turn_a_trial_account_into_a_public_one(self):
        self.to_trial_stage()
        self.issue()
        tutor = self.trial_tutor()
        response = self.client.post(f'/admin/management/tutors/{tutor.slug}/toggle-status/')
        self.assertEqual(response.status_code, 409)
        self.assertEqual(self.trial_tutor().status, Tutor.STATUS_TRIAL)


class TrialSessionAssignmentTests(TrialCase):
    def setUp(self):
        super().setUp()
        from tutors.documents import Subject

        self.subject = Subject(slug='toan', name='Toán', status=1).save()

    def assign(self, **overrides):
        data = {
            'stage': 'trial', 'scheduled_at': FUTURE, 'mode': 'online', 'location': 'https://meet.example/t',
            'trial_subject_id': str(self.subject.id), 'trial_level': 'Lớp 9',
            'trial_topic': 'Dạy phương trình bậc hai', 'trial_attendees': 'Hội đồng EduTutor',
        }
        data.update(overrides)
        return self.post('schedule', data)

    def test_the_trial_schedule_stores_subject_level_topic_and_attendees(self):
        self.pass_interview()
        mail.outbox.clear()
        self.assign()
        application = self.fresh()
        self.assertEqual(application.trial_subject.id, self.subject.id)
        self.assertEqual((application.trial_level, application.trial_attendees), ('Lớp 9', 'Hội đồng EduTutor'))
        body = mail.outbox[0].body
        for text in ('Toán', 'Lớp 9', 'Hội đồng EduTutor', 'phương trình bậc hai'):
            self.assertIn(text, body)

    def test_an_unknown_subject_is_refused_and_nothing_is_scheduled(self):
        self.pass_interview()
        self.assign(trial_subject_id='999999')
        self.assertIsNone(self.fresh().trial_at)

    def test_the_trial_account_sees_its_assigned_session_read_only(self):
        self.pass_interview()
        self.assign()
        self.issue()
        tutor = self.trial_tutor()
        Tutor.objects(id=tutor.id).update(set__must_change_password=False)
        data = self.client_for(self.trial_tutor()).get('/api/v1/tutors/auth/trial-session/').json()
        self.assertEqual((data['subject'], data['level'], data['attendees']), ('Toán', 'Lớp 9', 'Hội đồng EduTutor'))
        self.assertEqual(data['topic'], 'Dạy phương trình bậc hai')
        self.assertTrue(data['scheduled_at'].endswith('+00:00'))

    def test_a_regular_tutor_has_no_trial_session(self):
        real = Tutor(slug='real', name='Thật', email='real@example.com', teaching_mode='online',
                     must_change_password=False).save()
        self.assertEqual(self.client_for(real).get('/api/v1/tutors/auth/trial-session/').status_code, 404)

    def test_the_trials_page_lists_subjects_and_prefills_the_saved_assignment(self):
        self.pass_interview()
        self.assign()
        page = self.client.get('/admin/management/tutor-trials/').content.decode()
        self.assertIn('name="trial_subject_id"', page)
        self.assertIn('value="Lớp 9"', page)
        self.assertIn('Dạy phương trình bậc hai', page)
