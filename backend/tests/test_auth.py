"""Registration, email verification, social linking and password recovery."""

import re
from unittest import mock

from django.core import mail
from rest_framework.test import APIClient

from accounts.documents import User
from api.v1.accounts.services import (
    SocialTokenError, login_user, request_user_password_reset, reset_user_password, social_login,
)
from tests.base import MongoTestCase
from tutors.documents import Tutor

API = '/api/v1/accounts/'
PASSWORD = 'Passw0rd!x'


def token_from_last_mail():
    return re.search(r'token=([A-Za-z0-9_\-]+)', mail.outbox[-1].body).group(1)


class RegistrationVerificationTests(MongoTestCase):
    def setUp(self):
        super().setUp()
        self.client = APIClient()

    def register(self, email='new@example.com', username='newuser'):
        return self.client.post(API + 'register/', {
            'username': username, 'display_name': 'New', 'email': email, 'password': PASSWORD,
        }, format='json')

    def test_register_issues_no_tokens_and_sends_a_link(self):
        response = self.register()
        self.assertEqual(response.status_code, 201)
        self.assertTrue(response.json()['verification_required'])
        self.assertNotIn('access', response.json())
        self.assertIs(User.objects(email='new@example.com').first().email_verified, False)
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ['new@example.com'])

    def test_unverified_account_cannot_log_in_but_wrong_password_is_not_revealed(self):
        self.register()
        for path in ('login/', 'login/unified/'):
            blocked = self.client.post(API + path, {'email': 'new@example.com', 'password': PASSWORD}, format='json')
            self.assertEqual(blocked.status_code, 403, path)
            self.assertEqual(blocked.json()['code'], 'email_not_verified')
        wrong = self.client.post(API + 'login/', {'email': 'new@example.com', 'password': 'wrong-pass'}, format='json')
        self.assertEqual(wrong.status_code, 401)
        self.assertNotIn('code', wrong.json())

    def test_verification_link_is_single_use_and_logs_the_owner_in(self):
        self.register()
        token = token_from_last_mail()
        response = self.client.post(API + 'email/verify/', {'token': token}, format='json')
        self.assertEqual(response.status_code, 200)
        self.assertIn('access', response.json())
        user = User.objects(email='new@example.com').first()
        self.assertTrue(user.email_verified)
        self.assertIsNotNone(user.email_verified_at)
        self.assertEqual(self.client.post(API + 'email/verify/', {'token': token}, format='json').status_code, 400)
        login = self.client.post(API + 'login/unified/', {'email': 'new@example.com', 'password': PASSWORD}, format='json')
        self.assertEqual(login.status_code, 200)

    def test_other_pending_links_die_once_one_is_used(self):
        self.register()
        first = token_from_last_mail()
        User.objects(email='new@example.com').update(set__verification_resend_after=None)
        self.client.post(API + 'email/resend/', {'email': 'new@example.com'}, format='json')
        second = token_from_last_mail()
        self.assertNotEqual(first, second)
        self.assertEqual(self.client.post(API + 'email/verify/', {'token': first}, format='json').status_code, 200)
        self.assertEqual(self.client.post(API + 'email/verify/', {'token': second}, format='json').status_code, 400)

    def test_garbage_token_is_rejected(self):
        self.assertEqual(self.client.post(API + 'email/verify/', {'token': 'x' * 40}, format='json').status_code, 400)

    def test_resend_has_a_cooldown_and_an_identical_reply_for_unknown_emails(self):
        self.register()
        known = self.client.post(API + 'email/resend/', {'email': 'new@example.com'}, format='json')
        self.assertEqual(len(mail.outbox), 1, 'cooldown must suppress the second mail')
        unknown = self.client.post(API + 'email/resend/', {'email': 'ghost@example.com'}, format='json')
        self.assertEqual(known.status_code, unknown.status_code)
        self.assertEqual(known.json(), unknown.json())
        User.objects(email='new@example.com').update(set__verification_resend_after=None)
        self.client.post(API + 'email/resend/', {'email': 'new@example.com'}, format='json')
        self.assertEqual(len(mail.outbox), 2)

    def test_accounts_created_before_verification_existed_still_log_in(self):
        user = User(username='legacy', email='legacy@example.com')
        user.set_password(PASSWORD)
        user.save()
        collection = User._get_collection()
        collection.update_one({'email': 'legacy@example.com'}, {'$unset': {'email_verified': ''}})
        response = self.client.post(API + 'login/', {'email': 'legacy@example.com', 'password': PASSWORD}, format='json')
        self.assertEqual(response.status_code, 200)

    def test_password_reset_proves_inbox_ownership(self):
        self.register(email='reset@example.com', username='resetter')
        User.objects(email='reset@example.com').update(set__password_reset_after=None)
        request_user_password_reset('reset@example.com')
        reset_user_password(raw_token=token_from_last_mail(), new_password='NewPass1!xx')
        self.assertTrue(User.objects(email='reset@example.com').first().email_verified)
        login = self.client.post(API + 'login/', {'email': 'reset@example.com', 'password': 'NewPass1!xx'}, format='json')
        self.assertEqual(login.status_code, 200)

    def test_a_tutor_can_reset_their_own_password_through_the_same_public_link(self):
        from api.v1.tutors.services import login_tutor

        tutor = Tutor(slug='gs-reset', name='GS Reset', email='tutor-reset@example.com', teaching_mode='online')
        tutor.set_password(PASSWORD)
        tutor.must_change_password = True
        tutor.save()
        request_user_password_reset('tutor-reset@example.com')
        self.assertEqual(len(mail.outbox), 1)
        reset_user_password(raw_token=token_from_last_mail(), new_password='NewPass1!xx')
        refreshed = Tutor.objects(email='tutor-reset@example.com').first()
        self.assertFalse(refreshed.must_change_password, 'setting a real password clears the forced-change flag')
        self.assertEqual(login_tutor(email='tutor-reset@example.com', password='NewPass1!xx').email, 'tutor-reset@example.com')

    def test_an_unknown_email_gives_the_same_silent_result_as_a_real_tutor(self):
        tutor = Tutor(slug='gs-silent', name='GS Silent', email='tutor-silent@example.com', teaching_mode='online')
        tutor.set_password(PASSWORD)
        tutor.save()
        self.assertFalse(request_user_password_reset('ghost@example.com'))
        self.assertEqual(len(mail.outbox), 0)
        self.assertTrue(request_user_password_reset('tutor-silent@example.com'))
        self.assertEqual(len(mail.outbox), 1)

    def test_register_is_limited_per_email_even_with_a_forged_forwarded_header(self):
        codes = [
            self.client.post(API + 'register/', {
                'username': f'user{i}', 'email': 'spam@example.com', 'password': PASSWORD,
            }, format='json', HTTP_X_FORWARDED_FOR=f'7.7.{i}.1').status_code
            for i in range(5)
        ]
        self.assertEqual(codes[3:], [429, 429])


class SocialLinkingTests(MongoTestCase):
    def test_pre_registered_squatter_loses_access_when_the_real_owner_links_google(self):
        client = APIClient()
        client.post(API + 'register/', {
            'username': 'squatter', 'email': 'victim@gmail.com', 'password': 'AttackerPass1!',
        }, format='json')
        user, created = social_login(provider='google', identity={'uid': 'g1', 'email': 'victim@gmail.com', 'name': 'V'})
        self.assertFalse(created)
        self.assertTrue(User.objects(id=user.id).first().email_verified)
        with self.assertRaises(SocialTokenError):
            login_user(email='victim@gmail.com', password='AttackerPass1!')

    def test_old_tokens_of_a_squatted_account_stop_working(self):
        from api.v1.accounts.services import register_user, token_pair_for
        squat = register_user(username='squatter', email='victim@gmail.com', password='AttackerPass1!')
        User.objects(id=squat.id).update(set__email_verified=True)  # as if it had been confirmed
        User.objects(id=squat.id).update(unset__email_verified_at=1)
        stale = token_pair_for(User.objects(id=squat.id).first())['access']
        social_login(provider='google', identity={'uid': 'g1', 'email': 'victim@gmail.com', 'name': 'V'})
        client = APIClient()
        client.credentials(HTTP_AUTHORIZATION='Bearer ' + stale)
        self.assertEqual(client.get(API + 'me/').status_code, 401)

    def test_verified_owner_keeps_their_password_after_linking_google(self):
        client = APIClient()
        client.post(API + 'register/', {'username': 'owner', 'email': 'owner@gmail.com', 'password': PASSWORD}, format='json')
        client.post(API + 'email/verify/', {'token': token_from_last_mail()}, format='json')
        social_login(provider='google', identity={'uid': 'g2', 'email': 'owner@gmail.com', 'name': 'O'})
        self.assertEqual(login_user(email='owner@gmail.com', password=PASSWORD).email, 'owner@gmail.com')


class ClerkExchangeTests(MongoTestCase):
    """The browser-supplied email must never decide whose account is issued."""

    URL = API + 'clerk/exchange/'

    def exchange(self, claims, body_email='victim@example.com'):
        with mock.patch('api.v1.accounts.views.verify_clerk_session_token', return_value=claims):
            return APIClient().post(self.URL, {'clerk_token': 'x' * 40, 'email': body_email}, format='json')

    def setUp(self):
        super().setUp()
        tutor = Tutor(slug='t', name='T', email='victim@example.com', teaching_mode='online')
        tutor.set_password(PASSWORD)
        tutor.save()

    def test_token_without_email_claim_is_rejected(self):
        response = self.exchange({'sub': 'user_1'})
        self.assertEqual(response.status_code, 401)
        self.assertNotIn('access', response.json())

    def test_email_that_differs_from_the_verified_claim_is_rejected(self):
        response = self.exchange({'sub': 'user_1', 'email': 'attacker@example.com'})
        self.assertEqual(response.status_code, 401)
        self.assertNotIn('access', response.json())


class PasswordRecoveryPrivacyTests(MongoTestCase):
    def test_forgot_password_answers_identically_and_only_mails_real_accounts(self):
        user = User(username='real', email='real@example.com')
        user.set_password(PASSWORD)
        user.save()
        client = APIClient()
        known = client.post(API + 'password/forgot/', {'email': 'real@example.com'}, format='json')
        unknown = client.post(API + 'password/forgot/', {'email': 'ghost@example.com'}, format='json')
        self.assertEqual((known.status_code, known.json()), (unknown.status_code, unknown.json()))
        self.assertEqual([message.to for message in mail.outbox], [['real@example.com']])
