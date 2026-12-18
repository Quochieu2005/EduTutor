"""Registration, social linking and password recovery."""

import re
from unittest import mock

from django.core import mail
from rest_framework.test import APIClient

from accounts.documents import User
from api.v1.accounts.services import (
    SocialTokenError, login_user, register_user, request_user_password_reset, reset_user_password, social_login,
)
from tests.base import MongoTestCase
from tutors.documents import Tutor

API = '/api/v1/accounts/'
PASSWORD = 'Passw0rd!x'


def token_from_last_mail():
    return re.search(r'token=([A-Za-z0-9_\-]+)', mail.outbox[-1].body).group(1)


class RegistrationTests(MongoTestCase):
    def setUp(self):
        super().setUp()
        self.client = APIClient()

    def test_register_signs_in_at_once_without_sending_mail(self):
        response = self.client.post(API + 'register/', {
            'username': 'newuser', 'display_name': 'New', 'email': 'new@example.com', 'password': PASSWORD,
        }, format='json')
        self.assertEqual(response.status_code, 201)
        self.assertIn('access', response.json())
        self.assertEqual(len(mail.outbox), 0)
        login = self.client.post(API + 'login/unified/', {'email': 'new@example.com', 'password': PASSWORD}, format='json')
        self.assertEqual(login.status_code, 200)

    def test_an_account_left_unverified_by_the_old_flow_can_log_in(self):
        user = User(username='old', email='old@example.com', email_verified=False)
        user.set_password(PASSWORD)
        user.save()
        response = self.client.post(API + 'login/unified/', {'email': 'old@example.com', 'password': PASSWORD}, format='json')
        self.assertEqual(response.status_code, 200)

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
        from api.v1.accounts.services import token_pair_for
        squat = register_user(username='squatter', email='victim@gmail.com', password='AttackerPass1!')
        User.objects(id=squat.id).update(set__email_verified=True)  # as if it had been confirmed
        User.objects(id=squat.id).update(unset__email_verified_at=1)
        stale = token_pair_for(User.objects(id=squat.id).first())['access']
        social_login(provider='google', identity={'uid': 'g1', 'email': 'victim@gmail.com', 'name': 'V'})
        client = APIClient()
        client.credentials(HTTP_AUTHORIZATION='Bearer ' + stale)
        self.assertEqual(client.get(API + 'me/').status_code, 401)

    def test_an_owner_who_proved_the_email_keeps_their_password_after_linking_google(self):
        register_user(username='owner', email='owner@gmail.com', password=PASSWORD)
        request_user_password_reset('owner@gmail.com')
        reset_user_password(raw_token=token_from_last_mail(), new_password='NewPass1!xx')
        social_login(provider='google', identity={'uid': 'g2', 'email': 'owner@gmail.com', 'name': 'O'})
        self.assertEqual(login_user(email='owner@gmail.com', password='NewPass1!xx').email, 'owner@gmail.com')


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
