"""Audit 2026-11, Härtung 7, 9/60 und 59: Superuser-Felder der Konfiguration, Sperr-Aktionen."""
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.core.cache import cache
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse

from emails.models import OutgoingEmail

from .models import GeneralConfiguration


@override_settings(SECURE_SSL_REDIRECT=False)
class GeneralConfigurationFieldTests(TestCase):
    def setUp(self):
        call_command('seed_email_templates', verbosity=0)
        User = get_user_model()
        self.root = User.objects.create_superuser('cfg-root', 'root@example.org', 'Password123!')
        self.other_root = User.objects.create_superuser('cfg-root2', 'root2@example.org', 'Password123!')
        self.staff = User.objects.create_user('cfg-staff', 'staff@example.org', 'Password123!', is_staff=True)
        for codename in ('change_generalconfiguration', 'view_generalconfiguration'):
            self.staff.user_permissions.add(Permission.objects.get(codename=codename))
        cache.clear()  # Singleton-Cache aus anderen Tests verwerfen
        self.config = GeneralConfiguration.objects.get_or_create(pk=1)[0]

    def admin_form(self, user):
        self.client.force_login(user)
        response = self.client.get(reverse('admin:configuration_generalconfiguration_change', args=[self.config.pk]))
        self.assertEqual(response.status_code, 200, response.get('Location'))
        return response.context['adminform']

    def test_payment_fields_and_debug_mode_are_superuser_only(self):
        staff_form = self.admin_form(self.staff)
        for field in ('kontoinhaber', 'iban', 'bic', 'debug_mode'):
            self.assertIn(field, staff_form.readonly_fields)
        self.assertNotIn('iban', self.admin_form(self.root).readonly_fields)

    def test_payment_change_notifies_all_superusers(self):
        from .admin import notify_payment_details_changed
        self.config.iban = 'AT611904300234573201'
        notify_payment_details_changed(self.config, ['iban'], self.root)
        mails = OutgoingEmail.objects.filter(template_key='payment_details_changed_notice')
        self.assertEqual(sorted(mails.values_list('recipient_email', flat=True)),
                         ['root2@example.org', 'root@example.org'])
        self.assertIn('AT611904300234573201', mails.first().body_text)


@override_settings(SECURE_SSL_REDIRECT=False,
                   USER_BAN_HMAC_KEY='admin-hardening-tests-only-key-with-32-characters')
class UserBanActionPermissionTests(TestCase):
    def test_email_ban_requires_change_user(self):
        helper = get_user_model().objects.create_user('ban-only', 'b@example.org', 'Password123!', is_staff=True)
        helper.user_permissions.add(Permission.objects.get(codename='manage_user_bans'))
        self.client.force_login(helper)
        self.assertEqual(self.client.get(reverse('admin:users_userban_email')).status_code, 403)
        helper.user_permissions.add(Permission.objects.get(codename='change_user'))
        helper = get_user_model().objects.get(pk=helper.pk)
        self.client.force_login(helper)
        self.assertEqual(self.client.get(reverse('admin:users_userban_email')).status_code, 200)
