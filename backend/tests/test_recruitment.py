"""Admin recruitment pipeline: review -> interview -> trial -> onboarding."""

from datetime import datetime, timedelta, timezone
from unittest import mock

from django.core import mail
from django.test import override_settings

from accounts.cloudinary_media import delete_tutor_application_documents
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
