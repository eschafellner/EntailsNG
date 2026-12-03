"""Audit 2026-11, Funde 6 und 7: Registrierung ohne Dauerblockade fremder Adressen und mit IP-Limit."""
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.core import mail
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from emails.models import GeneralEmailSettings

from .services import UserService, stale_unverified_users

User = get_user_model()


def form_data(username, email):
    return {'username': username, 'email': email, 'first_name': 'Max', 'last_name': 'Mustermann',
            'birthday': '2000-05-15', 'password1': 'StrongPass123!', 'password2': 'StrongPass123!'}


class RegistrationHardeningTests(TestCase):
    def setUp(self):
        cache.clear()
        settings = GeneralEmailSettings.load()
        settings.transport_mode = GeneralEmailSettings.TransportMode.ENV
        settings.sender_email = 'noreply@example.com'
        settings.is_enabled = True
        settings.save()

    def tearDown(self):
        cache.clear()

    def squat(self, email='opfer@example.com', hours=25, **extra):
        user = User.objects.create_user('squatter', email=email, password='Angreifer123!', is_active=False, **extra)
        User.objects.filter(pk=user.pk).update(date_joined=timezone.now() - timedelta(hours=hours))
        return user

    def test_owner_can_register_after_stale_squat(self):
        squatter = self.squat()
        response = self.client.post(reverse('register'), form_data('rechtmaessig', 'Opfer@example.com'))
        self.assertRedirects(response, reverse('verify_email'))
        self.assertFalse(User.objects.filter(pk=squatter.pk).exists())
        self.assertEqual(User.objects.get(email='opfer@example.com').username, 'rechtmaessig')

    def test_fresh_or_used_accounts_still_block_the_address(self):
        for extra, hours in (({}, 2), ({'last_login': timezone.now()}, 25), ({'is_active': True}, 25)):
            with self.subTest(extra=extra, hours=hours):
                User.objects.filter(username='squatter').delete()
                squatter = self.squat(hours=hours, **{k: v for k, v in extra.items() if k != 'is_active'})
                if extra.get('is_active'):
                    User.objects.filter(pk=squatter.pk).update(is_active=True, email_verified=True)
                response = self.client.post(reverse('register'), form_data('rechtmaessig', 'opfer@example.com'))
                self.assertEqual(response.status_code, 200)
                self.assertIn('email', response.context['form'].errors)
                self.assertTrue(User.objects.filter(pk=squatter.pk).exists())

    def test_worker_purges_stale_accounts_only(self):
        stale = self.squat()
        fresh = User.objects.create_user('frisch', email='frisch@example.com', is_active=False)
        active = User.objects.create_user('aktiv', email='aktiv@example.com')
        User.objects.filter(pk=active.pk).update(date_joined=timezone.now() - timedelta(days=30))
        self.assertEqual(list(stale_unverified_users().values_list('pk', flat=True)), [stale.pk])
        self.assertEqual(UserService.purge_stale_unverified(dry_run=True), 1)
        self.assertEqual(UserService.purge_stale_unverified(), 1)
        self.assertFalse(User.objects.filter(pk=stale.pk).exists())
        self.assertTrue(User.objects.filter(pk__in=[fresh.pk, active.pk]).count() == 2)

    def test_register_is_rate_limited_per_ip_before_side_effects(self):
        with self.captureOnCommitCallbacks(execute=True):
            for i in range(5):
                response = self.client.post(reverse('register'), form_data(f'spam{i}', f'ziel{i}@example.com'))
                self.assertRedirects(response, reverse('verify_email'))
        self.assertEqual(len(mail.outbox), 5)
        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.post(reverse('register'), form_data('spam5', 'ziel5@example.com'))
        self.assertEqual(response.status_code, 429)
        self.assertFalse(User.objects.filter(username='spam5').exists())
        self.assertEqual(len(mail.outbox), 5)
        # Eine andere IP ist nicht betroffen.
        response = self.client.post(reverse('register'), form_data('anders', 'anders@example.com'), REMOTE_ADDR='203.0.113.9')
        self.assertRedirects(response, reverse('verify_email'))

    @override_settings(REGISTRATION_RATE_LIMIT_PER_IP=2, REGISTRATION_RATE_LIMIT_WINDOW_SECONDS=60)
    def test_rate_limit_is_configurable(self):
        for i in range(2):
            response = self.client.post(reverse('register'), form_data(f'nat{i}', f'nat{i}@example.com'))
            self.assertRedirects(response, reverse('verify_email'))
        response = self.client.post(reverse('register'), form_data('nat2', 'nat2@example.com'))
        self.assertEqual(response.status_code, 429)

    @override_settings(REGISTRATION_RATE_LIMIT_PER_IP=0)
    def test_rate_limit_can_be_disabled(self):
        for i in range(7):
            response = self.client.post(reverse('register'), form_data(f'frei{i}', f'frei{i}@example.com'))
            self.assertRedirects(response, reverse('verify_email'))
