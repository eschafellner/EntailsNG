"""Audit 2026-11, Härtung 19, 23 und 58."""
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse

from emails.models import GeneralEmailSettings, OutgoingEmail

User = get_user_model()


class PasswordChangeThrottleTests(TestCase):
    def setUp(self):
        cache.clear()
        self.user = User.objects.create_user('pw-user', 'pw@example.org', 'OldPassword123!')
        self.client.force_login(self.user)

    def change(self, old):
        return self.client.post(reverse('profile'), {'change_password': '1', 'old_password': old,
                                                     'new_password1': 'NeuesPasswort-987!', 'new_password2': 'NeuesPasswort-987!'})

    def test_wrong_old_password_counts_and_locks(self):
        for _ in range(5):
            self.change('falsch')
        self.user.refresh_from_db()
        self.assertTrue(self.user.is_locked())
        # Auch das richtige Passwort hilft während der Sperre nicht.
        response = self.change('OldPassword123!')
        self.assertIn('old_password', response.context['password_form'].errors)
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password('OldPassword123!'))

    def test_correct_old_password_still_works(self):
        self.assertRedirects(self.change('OldPassword123!'), reverse('profile'))
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password('NeuesPasswort-987!'))


class ResetUnusablePasswordTests(TestCase):
    def setUp(self):
        cache.clear()
        settings = GeneralEmailSettings.load()
        settings.transport_mode = GeneralEmailSettings.TransportMode.ENV
        settings.sender_email = 'noreply@example.com'
        settings.is_enabled = True
        settings.save()

    def test_no_reset_mail_for_unusable_password(self):
        from django.core.management import call_command
        call_command('seed_email_templates', verbosity=0)
        user = User.objects.create_user('no-pw', 'nopw@example.org')
        user.set_unusable_password()
        user.save()
        User.objects.create_user('with-pw', 'withpw@example.org', 'Password123!')
        for email in ('nopw@example.org', 'withpw@example.org'):
            self.client.post(reverse('password_reset'), {'email': email})
        self.assertEqual(list(OutgoingEmail.objects.filter(template_key='password_reset')
                              .values_list('recipient_email', flat=True)), ['withpw@example.org'])


class VerifyRateLimitFailClosedTests(TestCase):
    def test_cache_error_blocks_verification_attempt(self):
        user = User.objects.create_user('verify-me', 'v@example.org', 'Password123!', is_active=False)
        session = self.client.session
        session['pending_verification_user_id'] = user.pk
        session.save()
        with patch('users.views.reserve_rate_limit', return_value=False) as limiter:
            response = self.client.post(reverse('verify_email'), {'code': '123456'})
        limiter.assert_called_once()
        self.assertContains(response, 'Zu viele Verifizierungsversuche')
