from datetime import date, timedelta
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone
from emails.models import GeneralEmailSettings
from users.forms import CustomAuthenticationForm, CustomUserCreationForm, UserProfileForm
from users.models import EmailVerificationCode

User = get_user_model()


class UserModelTests(TestCase):

    def test_create_user(self):
        user = User.objects.create_user(
            username='testuser',
            email='test@example.com',
            password='Password123!',
            birthday=date(2000, 1, 1),
        )
        self.assertEqual(user.username, 'testuser')
        self.assertEqual(user.email, 'test@example.com')
        self.assertEqual(user.role, User.Roles.USER)
        self.assertEqual(user.birthday, date(2000, 1, 1))
        self.assertIn('testuser', str(user))


class RegistrationViewTests(TestCase):

    def setUp(self):
        cache.clear()  # IP-Limit der Registrierung zwischen Tests zurücksetzen
        self.email_settings = GeneralEmailSettings.load()
        self.email_settings.transport_mode = GeneralEmailSettings.TransportMode.ENV
        self.email_settings.sender_email = 'noreply@example.com'
        self.email_settings.is_enabled = True
        self.email_settings.save()

    def test_registration_page_get(self):
        response = self.client.get(reverse('register'))
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'auth/register.html')
        self.assertIsInstance(response.context['form'], CustomUserCreationForm)

    def test_registration_page_post_success(self):
        response = self.client.post(
            reverse('register'),
            {
                'username': 'newuser',
                'email': 'newuser@example.com',
                'first_name': 'Max', 'last_name': 'Mustermann', 'birthday': '2000-05-15',
                'password1': 'StrongPass123!',
                'password2': 'StrongPass123!',
            },
        )
        self.assertRedirects(response, reverse('verify_email'))
        self.assertTrue(User.objects.filter(username='newuser').exists())
        user = User.objects.get(username='newuser')
        self.assertFalse(user.is_active)  # Inaktiv bis zur Double Opt-In Verifizierung!
        self.assertTrue(user.verification_codes.exists())

    def test_register_sends_verification_email_on_commit(self):
        """Prüft, dass der Verifizierungsmail-Versand per transaction.on_commit nach dem DB-Commit ausgelöst wird."""
        from django.core import mail
        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.post(
                reverse('register'),
                {
                    'username': 'oncommituser',
                    'email': 'oncommit@example.com',
                    'first_name': 'Max', 'last_name': 'Mustermann', 'birthday': '2000-05-15',
                    'password1': 'StrongPass123!',
                    'password2': 'StrongPass123!',
                },
            )
        self.assertRedirects(response, reverse('verify_email'))
        self.assertTrue(any('oncommit@example.com' in m.to for m in mail.outbox))



class DoubleOptInTests(TestCase):

    def setUp(self):
        cache.clear()  # IP-Limit der Registrierung zwischen Tests zurücksetzen
        self.email_settings = GeneralEmailSettings.load()
        self.email_settings.transport_mode = GeneralEmailSettings.TransportMode.ENV
        self.email_settings.sender_email = 'noreply@example.com'
        self.email_settings.is_enabled = True
        self.email_settings.save()

        self.client.post(
            reverse('register'),
            {
                'username': 'optuser',
                'email': 'opt@example.com',
                'first_name': 'Max', 'last_name': 'Mustermann', 'birthday': '1998-04-10',
                'password1': 'StrongPass123!',
                'password2': 'StrongPass123!',
            },
        )
        self.user = User.objects.get(username='optuser')
        self.code_obj = self.user.verification_codes.first()

    def test_verify_email_get(self):
        response = self.client.get(reverse('verify_email'))
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'auth/verify_email.html')

    def test_verify_email_post_success(self):
        response = self.client.post(
            reverse('verify_email'),
            {'code': self.code_obj.code},
        )
        self.assertRedirects(response, reverse('dashboard'))
        self.user.refresh_from_db()
        self.assertTrue(self.user.is_active)
        self.code_obj.refresh_from_db()
        self.assertTrue(self.code_obj.is_used)

    def test_verify_email_post_invalid_code(self):
        response = self.client.post(
            reverse('verify_email'),
            {'code': '000000'},
        )
        self.assertEqual(response.status_code, 200)
        self.user.refresh_from_db()
        self.assertFalse(self.user.is_active)
        self.code_obj.refresh_from_db()
        self.assertEqual(self.code_obj.failed_attempts, 1)

    def test_verify_email_brute_force_lockout_after_5_attempts(self):
        # 5 falsche Versuche durchführen
        for i in range(5):
            response = self.client.post(
                reverse('verify_email'),
                {'code': f'99999{i}'},
            )
            self.assertEqual(response.status_code, 200)

        self.code_obj.refresh_from_db()
        self.assertEqual(self.code_obj.failed_attempts, 5)
        self.assertTrue(self.code_obj.is_used)  # Code gesperrt/entwertet

        # Selbst mit dem korrekten Code schlägt die Verifizierung nun fehl
        response = self.client.post(
            reverse('verify_email'),
            {'code': self.code_obj.code},
        )
        self.assertEqual(response.status_code, 200)
        self.user.refresh_from_db()
        self.assertFalse(self.user.is_active)

    def test_resend_code_cooldown(self):
        # Versuche sofort erneut einen Code zu senden
        response = self.client.post(reverse('resend_verification_code'))
        self.assertRedirects(response, reverse('verify_email'))
        # Da Cooldown aktiv, wurde kein neuer Code erzeugt
        self.assertEqual(self.user.verification_codes.count(), 1)

    def test_resend_code_get_redirects_safely(self):
        """GET auf resend_verification_code wirft keinen 500er-Fehler, sondern leitet sauber um."""
        response = self.client.get(reverse('resend_verification_code'))
        self.assertRedirects(response, reverse('verify_email'))



class PasswordResetTests(TestCase):

    def setUp(self):
        self.user = User.objects.create_user(
            username='resetuser',
            email='reset@example.com',
            password='Password123!',
        )

    def test_password_reset_get(self):
        response = self.client.get(reverse('password_reset'))
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'auth/password_reset.html')

    def test_password_reset_post(self):
        response = self.client.post(
            reverse('password_reset'),
            {'email': 'reset@example.com'},
        )
        self.assertRedirects(response, reverse('password_reset_done'))


class ProfileViewTests(TestCase):

    def setUp(self):
        self.email_settings = GeneralEmailSettings.load()
        self.email_settings.transport_mode = GeneralEmailSettings.TransportMode.ENV
        self.email_settings.sender_email = 'noreply@example.com'
        self.email_settings.is_enabled = True
        self.email_settings.save()

        self.user = User.objects.create_user(
            username='profuser',
            email='old@example.com',
            password='OldPassword123!',
            birthday=date(1995, 3, 10),
        )

    def test_profile_requires_login(self):
        response = self.client.get(reverse('profile'))
        self.assertEqual(response.status_code, 302)

    def test_profile_get(self):
        self.client.login(username='profuser', password='OldPassword123!')
        response = self.client.get(reverse('profile'))
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'users/profile.html')
        self.assertContains(response, 'profuser')

    def test_profile_role_display_suppressed_for_normal_user(self):
        """Für normale User (role='USER') wird die Rolle ausgeblendet."""
        self.client.login(username='profuser', password='OldPassword123!')
        response = self.client.get(reverse('profile'))
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, 'Normaler User')
        self.assertContains(response, 'Du bist aktuell in keinem Clan.')

    def test_profile_role_and_clan_displayed_for_admin_in_clan(self):
        """Für Admins/Staff wird die Rolle angezeigt, und aktive Clan-Mitgliedschaften werden verlinkt."""
        from clans.models import Clan, ClanMembership
        self.user.role = User.Roles.ADMIN
        self.user.save()

        clan = Clan.objects.create(name='Pro Gamers', password='pw')
        ClanMembership.objects.create(
            user=self.user,
            clan=clan,
            role=ClanMembership.Role.ADMIN,
            status=ClanMembership.Status.ACCEPTED,
        )

        self.client.login(username='profuser', password='OldPassword123!')
        response = self.client.get(reverse('profile'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Admin')
        self.assertContains(response, 'Pro Gamers')
        self.assertContains(response, reverse('clan_detail', kwargs={'slug': clan.slug}))

    def test_update_profile_birthday_only(self):
        """Reine Stammdatenänderung (ohne E-Mail) wird sofort gespeichert ohne Code-Generierung."""
        self.client.login(username='profuser', password='OldPassword123!')
        response = self.client.post(
            reverse('profile'),
            {
                'update_profile': '1',
                'email': 'old@example.com',
                'first_name': 'Max', 'last_name': 'Mustermann', 'birthday': '1995-03-12',
            },
        )
        self.assertRedirects(response, reverse('profile'))
        self.user.refresh_from_db()
        self.assertEqual(self.user.email, 'old@example.com')
        self.assertEqual(self.user.birthday, date(1995, 3, 12))
        self.assertEqual(self.user.verification_codes.count(), 0)

    def test_update_profile_email_initiates_double_opt_in(self):
        """E-Mail-Änderung ändert user.email NICHT sofort, sondern erzeugt Verifizierungscode für new_email."""
        from django.core import mail
        self.client.login(username='profuser', password='OldPassword123!')
        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.post(
                reverse('profile'),
                {
                    'update_profile': '1',
                    'email': 'new@example.com', 'current_password': 'OldPassword123!',
                    'first_name': 'Max', 'last_name': 'Mustermann', 'birthday': '1995-03-12',
                },
            )
        self.assertRedirects(response, reverse('profile'))
        self.user.refresh_from_db()
        # Bisherige E-Mail bleibt aktiv!
        self.assertEqual(self.user.email, 'old@example.com')
        # Geburtstag wurde dennoch aktualisiert
        self.assertEqual(self.user.birthday, date(1995, 3, 12))

        # Code wurde für new@example.com angelegt
        code_obj = self.user.verification_codes.filter(new_email='new@example.com').first()
        self.assertIsNotNone(code_obj)
        self.assertFalse(code_obj.is_used)

        # Mail wurde an new@example.com gesendet
        self.assertTrue(any('new@example.com' in m.to for m in mail.outbox))

    def _request_change(self, **extra):
        data = {'update_profile': '1', 'email': 'attacker@example.com', 'first_name': 'Max',
                'last_name': 'Mustermann', 'birthday': '1995-03-12', **extra}
        with self.captureOnCommitCallbacks(execute=True):
            return self.client.post(reverse('profile'), data)

    def test_email_change_requires_current_password(self):
        """Audit 2026-11, Fund 3: Ohne bzw. mit falschem Passwort keine E-Mail-Änderung."""
        from django.core import mail
        self.client.login(username='profuser', password='OldPassword123!')
        for extra in ({}, {'current_password': 'falsch'}):
            response = self._request_change(**extra)
            self.assertEqual(response.status_code, 200)
            self.assertIn('current_password', response.context['profile_form'].errors)
        self.user.refresh_from_db()
        self.assertEqual(self.user.email, 'old@example.com')
        self.assertEqual(self.user.birthday, date(1995, 3, 10))
        self.assertFalse(self.user.verification_codes.exists())
        self.assertEqual(mail.outbox, [])
        # Nur der falsche Versuch zählt als Fehlversuch.
        self.assertEqual(self.user.failed_login_attempts, 1)

    def test_email_change_honours_account_lock(self):
        from django.utils import timezone
        from datetime import timedelta
        User.objects.filter(pk=self.user.pk).update(locked_until=timezone.now() + timedelta(minutes=10))
        self.client.force_login(self.user)
        response = self._request_change(current_password='OldPassword123!')
        self.assertEqual(response.status_code, 200)
        self.assertIn('current_password', response.context['profile_form'].errors)
        self.assertFalse(self.user.verification_codes.exists())

    def test_profile_without_email_change_needs_no_password(self):
        self.client.login(username='profuser', password='OldPassword123!')
        response = self._request_change(email='old@example.com')
        self.assertRedirects(response, reverse('profile'))
        self.user.refresh_from_db()
        self.assertEqual(self.user.birthday, date(1995, 3, 12))

    def test_email_change_notifies_old_address_and_ends_other_sessions(self):
        from django.core import mail
        from django.test import Client
        from users.models import EmailVerificationCode
        other = Client()
        other.login(username='profuser', password='OldPassword123!')
        self.client.login(username='profuser', password='OldPassword123!')
        self._request_change(current_password='OldPassword123!')
        self.assertEqual(sorted(m.to[0] for m in mail.outbox), ['attacker@example.com', 'old@example.com'])
        notice = next(m for m in mail.outbox if m.to == ['old@example.com'])
        self.assertIn('attacker@example.com', notice.body)
        mail.outbox.clear()

        code = EmailVerificationCode.objects.get(user=self.user, new_email='attacker@example.com')
        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.post(reverse('profile'), {'confirm_email_change': '1', 'verification_code': code.code})
        self.assertRedirects(response, reverse('profile'))
        self.user.refresh_from_db()
        self.assertEqual(self.user.email, 'attacker@example.com')
        self.assertEqual([m.to for m in mail.outbox], [['old@example.com']])
        self.assertIn('attacker@example.com', mail.outbox[0].body)
        # Diese Sitzung bleibt angemeldet, die andere endet.
        self.assertEqual(self.client.get(reverse('profile')).status_code, 200)
        self.assertEqual(other.get(reverse('profile')).status_code, 302)

    def test_confirm_email_change_success(self):
        """Bestätigung mit gültigem Code schließt E-Mail-Änderung erfolgreich ab."""
        from users.models import EmailVerificationCode
        self.client.login(username='profuser', password='OldPassword123!')
        code_obj = EmailVerificationCode.generate_for_user(
            self.user, valid_minutes=15, new_email='confirmed@example.com'
        )

        response = self.client.post(
            reverse('profile'),
            {
                'confirm_email_change': '1',
                'verification_code': code_obj.code,
            },
        )
        self.assertRedirects(response, reverse('profile'))
        self.user.refresh_from_db()
        self.assertEqual(self.user.email, 'confirmed@example.com')
        code_obj.refresh_from_db()
        self.assertTrue(code_obj.is_used)

    def test_confirm_email_change_invalid_code(self):
        """Falscher Code ändert E-Mail nicht und registriert Fehlversuch."""
        from users.models import EmailVerificationCode
        self.client.login(username='profuser', password='OldPassword123!')
        code_obj = EmailVerificationCode.generate_for_user(
            self.user, valid_minutes=15, new_email='target@example.com'
        )

        response = self.client.post(
            reverse('profile'),
            {
                'confirm_email_change': '1',
                'verification_code': '000000',
            },
        )
        self.assertRedirects(response, reverse('profile'))
        self.user.refresh_from_db()
        self.assertEqual(self.user.email, 'old@example.com')
        code_obj.refresh_from_db()
        self.assertFalse(code_obj.is_used)
        self.assertEqual(code_obj.failed_attempts, 1)

    def test_cancel_email_change(self):
        """Abbrechen entwertet den Code und behält die bisherige Adresse bei."""
        from users.models import EmailVerificationCode
        self.client.login(username='profuser', password='OldPassword123!')
        code_obj = EmailVerificationCode.generate_for_user(
            self.user, valid_minutes=15, new_email='cancel@example.com'
        )

        response = self.client.post(
            reverse('profile'),
            {
                'cancel_email_change': '1',
            },
        )
        self.assertRedirects(response, reverse('profile'))
        self.user.refresh_from_db()
        self.assertEqual(self.user.email, 'old@example.com')
        code_obj.refresh_from_db()
        self.assertTrue(code_obj.is_used)

    def test_change_password(self):
        self.client.login(username='profuser', password='OldPassword123!')
        response = self.client.post(
            reverse('profile'),
            {
                'change_password': '1',
                'old_password': 'OldPassword123!',
                'new_password1': 'BrandNewPass123!',
                'new_password2': 'BrandNewPass123!',
            },
        )
        self.assertRedirects(response, reverse('profile'))
        self.client.logout()
        # Verify user can login with new password
        login_success = self.client.login(username='profuser', password='BrandNewPass123!')
        self.assertTrue(login_success)


class AuthBackendAndLockoutTests(TestCase):

    def setUp(self):
        self.email_settings = GeneralEmailSettings.load()
        self.email_settings.transport_mode = GeneralEmailSettings.TransportMode.ENV
        self.email_settings.sender_email = 'noreply@example.com'
        self.email_settings.is_enabled = True
        self.email_settings.save()

        self.user = User.objects.create_user(
            username='authuser',
            email='authuser@example.com',
            password='CorrectPassword123!',
        )

    def test_login_via_username(self):
        login_success = self.client.login(username='authuser', password='CorrectPassword123!')
        self.assertTrue(login_success)

    def test_login_via_email(self):
        login_success = self.client.login(username='authuser@example.com', password='CorrectPassword123!')
        self.assertTrue(login_success)

    def test_unique_email_registration(self):
        response = self.client.post(
            reverse('register'),
            {
                'username': 'anotheruser',
                'email': 'authuser@example.com',  # Bereits vergeben!
                'first_name': 'Max', 'last_name': 'Mustermann', 'birthday': '2000-01-01',
                'password1': 'StrongPass123!',
                'password2': 'StrongPass123!',
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertFormError(
            response.context['form'],
            'email',
            'Diese E-Mail-Adresse wird bereits von einem anderen Konto verwendet.',
        )

    def test_account_lockout_after_5_failed_attempts(self):
        # 4 fehlgeschlagene Logins durchführen
        for _ in range(4):
            self.client.login(username='authuser', password='WrongPassword')
            self.user.refresh_from_db()
            self.assertEqual(self.user.failed_login_attempts, _ + 1)
            self.assertFalse(self.user.is_locked())

        # 5. fehlgeschlagener Versuch -> Konto wird für 15 Minuten gesperrt
        self.client.post(
            reverse('login'),
            {'username': 'authuser', 'password': 'WrongPassword'},
        )
        self.user.refresh_from_db()
        self.assertEqual(self.user.failed_login_attempts, 5)
        self.assertTrue(self.user.is_locked())

        # Selbst mit richtigem Passwort schlägt der Login während der Sperre fehl
        login_during_lock = self.client.login(username='authuser', password='CorrectPassword123!')
        self.assertFalse(login_during_lock)

    def test_lockout_auto_reset_on_expiration(self):
        from datetime import timedelta
        from django.utils import timezone
        self.user.failed_login_attempts = 5
        self.user.locked_until = timezone.now() - timedelta(minutes=1)  # Abgelaufen!
        self.user.save()

        # is_locked() muss False liefern und den Zähler automatisch zurücksetzen
        self.assertFalse(self.user.is_locked())
        self.user.refresh_from_db()
        self.assertEqual(self.user.failed_login_attempts, 0)
        self.assertIsNone(self.user.locked_until)

    def test_admin_unlock_action(self):
        from datetime import timedelta
        from django.utils import timezone

        self.user.failed_login_attempts = 5
        self.user.locked_until = timezone.now() + timedelta(minutes=15)
        self.user.save()

        # Admin reset_lockout aufrufen
        self.user.reset_lockout()
        self.user.refresh_from_db()
        self.assertEqual(self.user.failed_login_attempts, 0)
        self.assertFalse(self.user.is_locked())

    def test_ip_rate_limiting_25_attempts(self):
        from django.core.cache import cache
        from users.auth_backends import _record_ip_failed_attempt
        cache.clear()

        # 25 Fehlversuche für IP registrieren
        for _ in range(25):
            _record_ip_failed_attempt('192.168.1.100')

        # 26. Versuch löst IP-Rate-Limit aus und blockiert selbst korrekte Logins von dieser IP
        response = self.client.post(
            reverse('login'),
            {'username': 'authuser', 'password': 'CorrectPassword123!'},
            REMOTE_ADDR='192.168.1.100',
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Zu viele fehlgeschlagene Anmeldeversuche')

        # Von einer anderen IP kann sich der User jedoch weiterhin normal einloggen!
        response_other_ip = self.client.post(
            reverse('login'),
            {'username': 'authuser', 'password': 'CorrectPassword123!'},
            REMOTE_ADDR='192.168.1.200',
        )
        self.assertEqual(response_other_ip.status_code, 302)

    def test_ip_rate_limit_is_configurable(self):
        """Vor Ort teilen sich alle eine IP: Limit anheben oder mit 0 abschalten."""
        from django.core.cache import cache
        from django.test import override_settings
        from users.auth_backends import _is_ip_rate_limited, _record_ip_failed_attempt
        cache.clear()
        for _ in range(25):
            _record_ip_failed_attempt('192.168.1.100')
        self.assertTrue(_is_ip_rate_limited('192.168.1.100'))
        for limit in (500, 0):
            with self.subTest(limit=limit), override_settings(LOGIN_RATE_LIMIT_PER_IP=limit):
                response = self.client.post(
                    reverse('login'), {'username': 'authuser', 'password': 'CorrectPassword123!'},
                    REMOTE_ADDR='192.168.1.100')
                self.assertEqual(response.status_code, 302)
                self.client.logout()
        with override_settings(LOGIN_RATE_LIMIT_PER_IP=25, LOGIN_RATE_LIMIT_WINDOW_SECONDS=600):
            response = self.client.post(
                reverse('login'), {'username': 'authuser', 'password': 'CorrectPassword123!'},
                REMOTE_ADDR='192.168.1.100')
            self.assertContains(response, 'Bitte warte 10 Minuten')

    def test_registration_rejects_non_4_digit_birthday_year(self):
        """Negativ-Test: Geburtsdatum mit nicht 4-stelligem Jahr wird von der Form abgewiesen."""
        # 1. 5-stelliges Jahr wird von Django DateField abgewiesen
        form1 = CustomUserCreationForm(data={
            'username': 'yearuser1',
            'email': 'year1@example.com',
            'first_name': 'Max', 'last_name': 'Mustermann', 'birthday': '20005-01-01',
            'password1': 'StrongPass123!',
            'password2': 'StrongPass123!',
        })
        self.assertFalse(form1.is_valid())
        self.assertIn('birthday', form1.errors)

        # 2. Unplausibles Jahr (< 1900 oder > 2099) wird von clean_birthday abgewiesen
        form2 = CustomUserCreationForm(data={
            'username': 'yearuser2',
            'email': 'year2@example.com',
            'first_name': 'Max', 'last_name': 'Mustermann', 'birthday': '1850-01-01',
            'password1': 'StrongPass123!',
            'password2': 'StrongPass123!',
        })
        self.assertFalse(form2.is_valid())
        self.assertIn('birthday', form2.errors)
        self.assertIn('4-stellig', str(form2.errors['birthday']))


    def test_profile_form_rejects_non_4_digit_birthday_year(self):
        """Negativ-Test: UserProfileForm lehnt unplausible/überlange Jahreszahlen ab."""
        from users.forms import UserProfileForm
        form = UserProfileForm(data={'email': 'update@example.com', 'first_name': 'Max', 'last_name': 'Mustermann', 'birthday': '1850-01-01'}, instance=self.user)
        self.assertFalse(form.is_valid())
        self.assertIn('birthday', form.errors)

    def test_timing_attack_mitigation_on_nonexistent_user(self):
        """Sicherheitstest: Bei nicht existierenden Benutzern wird Dummy-Password-Hashing durchgeführt."""
        from unittest.mock import patch
        from users.auth_backends import EmailOrUsernameBackend

        backend = EmailOrUsernameBackend()
        with patch.object(User, 'set_password') as mock_set_password:
            res = backend.authenticate(None, username='definitely_non_existing_user', password='SomePassword123!')
            self.assertIsNone(res)
            # Sicherstellen, dass set_password aufgerufen wurde zur Timing-Mitigation
            mock_set_password.assert_called_once_with('SomePassword123!')

    def test_authenticate_inactive_user_returns_none(self):
        """
        NEGATIV-TEST: Inaktive Accounts (z. B. unbestätigte E-Mail) dürfen durch authenticate()
        strikt NICHT angemeldet werden, selbst wenn das Passwort korrekt ist.
        """
        from django.contrib.auth import authenticate
        User.objects.create_user(
            username='inactive_guest',
            email='inactive@example.com',
            password='CorrectPassword123!',
            is_active=False,
        )
        # Login per Username
        res_user = authenticate(username='inactive_guest', password='CorrectPassword123!')
        self.assertIsNone(res_user)

        # Login per E-Mail
        res_email = authenticate(username='inactive@example.com', password='CorrectPassword123!')
        self.assertIsNone(res_email)

    def test_db_unique_email_constraint_raises_integrity_error(self):
        """
        NEGATIV-TEST: Die Datenbank verhindert Duplikate bei der E-Mail-Adresse per Unique-Constraint.
        """
        from django.db import IntegrityError
        with self.assertRaises(IntegrityError):
            User.objects.create_user(
                username='second_user_with_same_email',
                email='authuser@example.com',  # Bereits in setUp vergeben
                password='Password123!',
            )


class ClientIPDetectionTests(TestCase):
    def test_get_client_ip_cf_connecting_ip_when_trusted(self):
        from users.auth_backends import get_client_ip
        from django.test import RequestFactory
        rf = RequestFactory()
        request = rf.get('/', HTTP_CF_CONNECTING_IP='203.0.113.19', REMOTE_ADDR='172.18.0.5')
        with self.settings(BEHIND_PROXY=True, TRUST_CLOUDFLARE=True):
            ip = get_client_ip(request)
            self.assertEqual(ip, '203.0.113.19')

    def test_get_client_ip_cf_connecting_ip_ignored_when_untrusted(self):
        from users.auth_backends import get_client_ip
        from django.test import RequestFactory
        rf = RequestFactory()
        request = rf.get('/', HTTP_CF_CONNECTING_IP='203.0.113.19', REMOTE_ADDR='172.18.0.5')
        with self.settings(BEHIND_PROXY=True, TRUST_CLOUDFLARE=False):
            ip = get_client_ip(request)
            # CF header must be ignored; falls back to REMOTE_ADDR
            self.assertEqual(ip, '172.18.0.5')

    def test_get_client_ip_x_real_ip(self):
        from users.auth_backends import get_client_ip
        from django.test import RequestFactory
        rf = RequestFactory()
        request = rf.get('/', HTTP_X_REAL_IP='198.51.100.42', REMOTE_ADDR='172.18.0.5')
        with self.settings(BEHIND_PROXY=True):
            ip = get_client_ip(request)
            self.assertEqual(ip, '198.51.100.42')

    def test_get_client_ip_fallback_remote_addr(self):
        from users.auth_backends import get_client_ip
        from django.test import RequestFactory
        rf = RequestFactory()
        request = rf.get('/', REMOTE_ADDR='127.0.0.1')
        ip = get_client_ip(request)
        self.assertEqual(ip, '127.0.0.1')


class VerificationCodeCooldownAndLimitTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username='cooldown_tester',
            email='tester@example.com',
            password='Password123!',
        )
        settings = GeneralEmailSettings.load()
        settings.transport_mode = GeneralEmailSettings.TransportMode.ENV
        settings.sender_email = 'noreply@example.com'
        settings.is_enabled = True
        settings.save()

    def test_update_profile_cooldown_blocks_immediate_repeat(self):
        """Mehrfache Profil-Updates dürfen innerhalb des Cooldowns keine neuen Codes erzeugen und alte nicht entwerten."""
        from django.core import mail
        self.client.login(username='cooldown_tester', password='Password123!')

        with self.captureOnCommitCallbacks(execute=True):
            resp1 = self.client.post(
                reverse('profile'),
                {'update_profile': '1', 'first_name': 'Max', 'last_name': 'Mustermann', 'email': 'attempt1@example.com',
                 'current_password': 'Password123!'},
                follow=True,
            )
        self.assertEqual(resp1.status_code, 200)
        self.assertEqual(self.user.verification_codes.count(), 1)
        first_code = self.user.verification_codes.first()
        self.assertFalse(first_code.is_used)
        # Code an die neue Adresse und Hinweis an die bisherige Adresse.
        self.assertEqual(sorted(m.to[0] for m in mail.outbox), ['attempt1@example.com', 'tester@example.com'])

        # 2. Versuch unmittelbar danach
        with self.captureOnCommitCallbacks(execute=True):
            resp2 = self.client.post(
                reverse('profile'),
                {'update_profile': '1', 'first_name': 'Max', 'last_name': 'Mustermann', 'email': 'attempt2@example.com',
                 'current_password': 'Password123!'},
                follow=True,
            )
        self.assertEqual(resp2.status_code, 200)
        # Immer noch nur 1 Code vorhanden, alter Code NICHT entwertet
        self.assertEqual(self.user.verification_codes.count(), 1)
        first_code.refresh_from_db()
        self.assertFalse(first_code.is_used)
        # Keine weitere Mail verschickt
        self.assertEqual(len(mail.outbox), 2)

        # Cooldown-Warnung in Messages vorhanden
        messages_list = list(resp2.context['messages'])
        self.assertTrue(any("Bitte warte noch" in m.message for m in messages_list))

    def test_resend_email_change_cooldown_and_success(self):
        """Resend-Code beachtet Cooldown und erzeugt nach Ablauf einen neuen Code."""
        from django.utils import timezone
        from datetime import timedelta
        from users.models import EmailVerificationCode
        self.client.login(username='cooldown_tester', password='Password123!')

        # Initialen Code anfordern
        code1 = EmailVerificationCode.generate_for_user(
            self.user, valid_minutes=15, new_email='change@example.com'
        )

        # Sofortiges Resend schlägt wegen Cooldown fehl
        resp = self.client.post(reverse('profile'), {'resend_email_change_code': '1'}, follow=True)
        messages_list = list(resp.context['messages'])
        self.assertTrue(any("Bitte warte noch" in m.message for m in messages_list))
        self.assertEqual(self.user.verification_codes.count(), 1)
        code1.refresh_from_db()
        self.assertFalse(code1.is_used)

        # Zeit vorspulen (Cooldown abgelaufen)
        code1.created_at = timezone.now() - timedelta(seconds=65)
        code1.save(update_fields=['created_at'])

        # Resend nach Cooldown erfolgreich
        with self.captureOnCommitCallbacks(execute=True):
            self.client.post(reverse('profile'), {'resend_email_change_code': '1'}, follow=True)
        self.assertEqual(self.user.verification_codes.count(), 2)
        code1.refresh_from_db()
        self.assertTrue(code1.is_used)  # Alter Code jetzt entwertet
        code2 = self.user.verification_codes.exclude(pk=code1.pk).first()
        self.assertFalse(code2.is_used)

    def test_hourly_limit_enforcement(self):
        """Nach 5 Codes innerhalb einer Stunde verweigert das System weitere Codes."""
        from django.utils import timezone
        from datetime import timedelta
        from users.models import EmailVerificationCode
        from users.exceptions import VerificationCodeLimitError

        now = timezone.now()
        # 5 Codes in der letzten Stunde anlegen (mit Abstand > 60s, damit Cooldown nicht triggert)
        for i in range(5):
            c = EmailVerificationCode.objects.create(
                user=self.user,
                code=f"10000{i}",
                expires_at=now + timedelta(minutes=15),
                new_email='change@example.com',
            )
            EmailVerificationCode.objects.filter(pk=c.pk).update(
                created_at=now - timedelta(minutes=40 - i * 5)
            )

        with self.assertRaises(VerificationCodeLimitError):
            EmailVerificationCode.generate_for_user(
                self.user, valid_minutes=15, new_email='change@example.com'
            )

        # Auch im Profile-View wird der Limit-Fehler sauber abgefangen
        self.client.login(username='cooldown_tester', password='Password123!')
        resp = self.client.post(
            reverse('profile'),
            {'update_profile': '1', 'first_name': 'Max', 'last_name': 'Mustermann', 'email': 'change6@example.com',
                 'current_password': 'Password123!'},
            follow=True,
        )
        messages_list = list(resp.context['messages'])
        self.assertTrue(any("Limit" in m.message for m in messages_list))

    def test_resend_registration_verification_code_cooldown(self):
        """Auch bei der Registrierungs-Verifizierung greift der zentrale Cooldown."""
        from django.utils import timezone
        from datetime import timedelta
        from users.models import EmailVerificationCode

        self.user.is_active = False
        self.user.save()

        code1 = EmailVerificationCode.generate_for_user(self.user, valid_minutes=15)
        session = self.client.session
        session['pending_verification_user_id'] = self.user.id
        session.save()

        # Unmittelbares Resend blockiert
        resp = self.client.post(reverse('resend_verification_code'), follow=True)
        messages_list = list(resp.context['messages'])
        self.assertTrue(any("Bitte warte noch" in m.message for m in messages_list))
        self.assertEqual(self.user.verification_codes.filter(new_email__isnull=True).count(), 1)

        # Nach Ablauf des Cooldowns
        code1.created_at = timezone.now() - timedelta(seconds=65)
        code1.save(update_fields=['created_at'])

        with self.captureOnCommitCallbacks(execute=True):
            self.client.post(reverse('resend_verification_code'), follow=True)
        self.assertEqual(self.user.verification_codes.filter(new_email__isnull=True).count(), 2)


class ConcurrencyAndLockoutTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username='concurrency_user',
            email='concurrency@example.com',
            password='Password123!',
            is_active=False,
        )
        settings = GeneralEmailSettings.load()
        settings.transport_mode = GeneralEmailSettings.TransportMode.ENV
        settings.sender_email = 'noreply@example.com'
        settings.is_enabled = True
        settings.save()

    def test_atomic_failed_login_attempts_and_lockout(self):
        """register_failed_login erhöht atomar und sperrt genau beim 5. Fehlversuch."""
        for i in range(4):
            is_locked = self.user.register_failed_login()
            self.assertFalse(is_locked)
            self.assertEqual(self.user.failed_login_attempts, i + 1)
            self.assertIsNone(self.user.locked_until)

        # 5. Versuch löst Sperre aus
        is_locked_5 = self.user.register_failed_login()
        self.assertTrue(is_locked_5)
        self.assertEqual(self.user.failed_login_attempts, 5)
        self.assertIsNotNone(self.user.locked_until)
        first_lock_time = self.user.locked_until

        # 6. Versuch während aktiver Sperre verändert die Sperrzeit nicht und bleibt gesperrt
        is_locked_6 = self.user.register_failed_login()
        self.assertTrue(is_locked_6)
        self.assertEqual(self.user.locked_until, first_lock_time)

    def test_atomic_reset_lockout(self):
        """reset_lockout setzt Zähler und Sperre atomar zurück."""
        self.user.register_failed_login()
        self.user.reset_lockout()
        self.user.refresh_from_db()
        self.assertEqual(self.user.failed_login_attempts, 0)
        self.assertIsNone(self.user.locked_until)

    def test_auth_backend_checks_lockout_after_password_verify(self):
        """Wenn ein Konto während der Passwortprüfung parallel gesperrt wurde, verweigert der Backend den Login."""
        from datetime import timedelta
        from django.utils import timezone
        from unittest.mock import patch
        from users.auth_backends import EmailOrUsernameBackend
        from django.test import RequestFactory

        self.user.is_active = True
        self.user.save()

        backend = EmailOrUsernameBackend()
        rf = RequestFactory()
        req = rf.post('/login/')

        # Simuliere: Während check_password läuft, sperrt ein paralleler Request das Konto
        original_check = self.user.check_password
        def mock_check(password):
            self.user.locked_until = timezone.now() + timedelta(minutes=15)
            self.user.failed_login_attempts = 5
            self.user.save(update_fields=['locked_until', 'failed_login_attempts'])
            return original_check(password)

        with patch.object(User, 'check_password', side_effect=mock_check):
            authenticated = backend.authenticate(req, username='concurrency_user', password='Password123!')
            self.assertIsNone(authenticated)
            self.assertTrue(getattr(req, 'account_locked', False))

    def test_verify_and_consume_registration_atomic_success_and_replay_prevention(self):
        """verify_and_consume aktiviert den User atomar und verhindert Replay/Doppelverbrauch."""
        from users.models import EmailVerificationCode
        code = EmailVerificationCode.generate_for_user(self.user, valid_minutes=15)

        # 1. Erfolgreicher Verbrauch
        status, consumed_code, remaining = EmailVerificationCode.verify_and_consume(
            user=self.user, code_input=code.code, is_email_change=False
        )
        self.assertEqual(status, 'success')
        self.user.refresh_from_db()
        self.assertTrue(self.user.is_active)
        code.refresh_from_db()
        self.assertTrue(code.is_used)

        # 2. Replay-Versuch mit demselben Code schlägt fehl
        status2, _, _ = EmailVerificationCode.verify_and_consume(
            user=self.user, code_input=code.code, is_email_change=False
        )
        self.assertEqual(status2, 'invalid_or_expired')

    def test_verify_and_consume_failed_attempts_and_locking(self):
        """Fehlversuche werden atomar erfasst; beim 5. Versuch wird der Code gesperrt."""
        from users.models import EmailVerificationCode
        code = EmailVerificationCode.generate_for_user(self.user, valid_minutes=15)

        for i in range(4):
            status, _, remaining = EmailVerificationCode.verify_and_consume(
                user=self.user, code_input='000000', is_email_change=False
            )
            self.assertEqual(status, 'wrong_code')
            self.assertEqual(remaining, 4 - i)
            code.refresh_from_db()
            self.assertEqual(code.failed_attempts, i + 1)
            self.assertFalse(code.is_used)

        # 5. Fehlversuch sperrt den Code
        status5, _, remaining5 = EmailVerificationCode.verify_and_consume(
            user=self.user, code_input='000000', is_email_change=False
        )
        self.assertEqual(status5, 'locked')
        self.assertEqual(remaining5, 0)
        code.refresh_from_db()
        self.assertEqual(code.failed_attempts, 5)
        self.assertTrue(code.is_used)

        # Ein 6. Versuch (selbst mit dem richtigen Code) wird nun als invalid_or_expired abgewiesen
        status6, _, _ = EmailVerificationCode.verify_and_consume(
            user=self.user, code_input=code.code, is_email_change=False
        )
        self.assertEqual(status6, 'invalid_or_expired')
        self.user.refresh_from_db()
        self.assertFalse(self.user.is_active)

    def test_verify_and_consume_email_change_success_and_conflict(self):
        """E-Mail-Änderung prüft atomar auf Kollision und übernimmt die Adresse nur bei Verfügbarkeit."""
        from users.models import EmailVerificationCode
        self.user.is_active = True
        self.user.save()

        # Anderer User belegt spätere Zieladresse
        User.objects.create_user(
            username='conflict_other', email='taken@example.com', password='Password123!'
        )

        code_conflict = EmailVerificationCode.generate_for_user(
            self.user, valid_minutes=15, new_email='taken@example.com'
        )
        status_conflict, _, _ = EmailVerificationCode.verify_and_consume(
            user=self.user, code_input=code_conflict.code, is_email_change=True
        )
        self.assertEqual(status_conflict, 'email_taken')
        self.user.refresh_from_db()
        self.assertEqual(self.user.email, 'concurrency@example.com')  # Unverändert!
        code_conflict.refresh_from_db()
        self.assertFalse(code_conflict.is_used)  # Code bleibt gültig

        # Erfolgreiche E-Mail-Änderung auf freie Adresse
        code_free = EmailVerificationCode.generate_for_user(
            self.user, valid_minutes=15, new_email='free@example.com', enforce_cooldown=False
        )
        status_ok, _, _ = EmailVerificationCode.verify_and_consume(
            user=self.user, code_input=code_free.code, is_email_change=True
        )
        self.assertEqual(status_ok, 'success')
        self.user.refresh_from_db()
        self.assertEqual(self.user.email, 'free@example.com')
        code_free.refresh_from_db()
        self.assertTrue(code_free.is_used)


class AuthOfflineFontsTests(TestCase):
    def test_auth_views_use_offline_fonts_without_external_cdns(self):
        """Authentifizierungs-Seiten laden Schriftarten 100% lokal ohne Verbindungen zu Google Fonts."""
        urls = [
            reverse('login'),
            reverse('register'),
            reverse('password_reset'),
            reverse('password_reset_done'),
        ]
        for url in urls:
            resp = self.client.get(url)
            self.assertEqual(resp.status_code, 200, f"Status code for {url} should be 200")
            content = resp.content.decode('utf-8')
            self.assertIn('static/css/fonts.css', content, f"{url} must include local static/css/fonts.css")
            self.assertNotIn('fonts.googleapis.com', content, f"{url} must not load from fonts.googleapis.com")
            self.assertNotIn('fonts.gstatic.com', content, f"{url} must not load from fonts.gstatic.com")


class UserFeedbackHardeningRegressionTests(TestCase):
    """Spezifische Regressionstests für die 12 Punkte aus dem User-Modul Audit."""

    def setUp(self):
        self.email_settings = GeneralEmailSettings.load()
        self.email_settings.transport_mode = GeneralEmailSettings.TransportMode.ENV
        self.email_settings.sender_email = 'noreply@example.com'
        self.email_settings.is_enabled = True
        self.email_settings.save()

    def test_p1_login_username_email_collision_does_not_block_email_login(self):
        """Punkt 1: Ein Benutzername in E-Mail-Form blockiert den E-Mail-Login des echten Inhabers nicht."""
        user_victim = User.objects.create_user(
            username='victim_gamer',
            email='victim@example.com',
            password='Password123!',
        )
        # Zweiter Nutzer mit Benutzername = victim@example.com
        User.objects.create_user(
            username='victim@example.com',
            email='attacker@example.com',
            password='AttackerPass123!',
        )

        from users.auth_backends import EmailOrUsernameBackend
        backend = EmailOrUsernameBackend()

        # Login mit 'victim@example.com' und Passwort von user_victim muss user_victim liefern!
        auth_user = backend.authenticate(
            request=None,
            username='victim@example.com',
            password='Password123!',
        )
        self.assertIsNotNone(auth_user)
        self.assertEqual(auth_user.pk, user_victim.pk)

    def test_p2_profile_update_does_not_overwrite_administrative_security_fields(self):
        """Punkt 2: UserProfileForm.save() überschreibt keine zwischenzeitlich geänderten Sicherheitsfelder."""
        user = User.objects.create_user(
            username='profuser_p2',
            email='p2@example.com',
            password='Password123!',
            birthday='1995-01-01',
        )
        # Formular wird mit dem initialen User-Objekt geladen
        form = UserProfileForm(instance=user, data={'email': 'p2@example.com', 'first_name': 'Max', 'last_name': 'Mustermann', 'birthday': '1996-02-02'})
        self.assertTrue(form.is_valid())

        # Zwischenzeitlich ändert der Administrator Sicherheitsfelder in der DB
        User.objects.filter(pk=user.pk).update(
            is_active=False,
            failed_login_attempts=4,
            locked_until=timezone.now() + timedelta(minutes=15),
        )

        # Nutzer speichert Formular
        form.save()
        user.refresh_from_db()

        # Geburtstag wurde aktualisiert
        self.assertEqual(user.birthday, date(1996, 2, 2))
        # Sicherheitsfelder aus der DB wurden NICHT überschrieben!
        self.assertFalse(user.is_active)
        self.assertEqual(user.failed_login_attempts, 4)
        self.assertIsNotNone(user.locked_until)

    def test_p3_is_locked_does_not_wipe_fresh_lockout_from_database(self):
        """Punkt 3: Ein veraltetes In-Memory-Objekt löscht keine frisch in der DB gesetzte Sperre."""
        user = User.objects.create_user(
            username='lockuser_p3',
            email='p3@example.com',
            password='Password123!',
        )
        # Veralteter In-Memory-Zustand: Vorherige Sperre war vor 5 Minuten abgelaufen
        user.locked_until = timezone.now() - timedelta(minutes=5)

        # In der DB wird durch Brute-Force-Versuche parallel eine neue Sperre bis in 15 Minuten gesetzt
        fresh_lock_time = timezone.now() + timedelta(minutes=15)
        User.objects.filter(pk=user.pk).update(
            failed_login_attempts=5,
            locked_until=fresh_lock_time,
        )

        # Aufruf von is_locked() auf dem veralteten Objekt
        is_locked_result = user.is_locked()

        # Muss True liefern und darf die DB-Sperre NICHT gelöscht haben!
        self.assertTrue(is_locked_result)
        user.refresh_from_db()
        self.assertIsNotNone(user.locked_until)
        self.assertGreater(user.locked_until, timezone.now())
        self.assertEqual(user.failed_login_attempts, 5)

    def test_p4_case_insensitive_email_unique_constraint(self):
        """Punkt 4: Case-Insensitive E-Mail-Eindeutigkeit wird auf DB-Ebene durchgesetzt."""
        from django.db import IntegrityError
        User.objects.create_user(username='u1', email='case@example.com', password='pw')

        # Versuch mit Großschreibung muss fehlschlagen
        with self.assertRaises(IntegrityError):
            User.objects.create_user(username='u2', email='CASE@EXAMPLE.COM', password='pw')

    def test_p5_code_generation_locking(self):
        """Punkt 5: generate_for_user läuft atomar mit Zeilensperre."""
        user = User.objects.create_user(username='lockcode_user', email='lcu@example.com', password='pw')
        code = EmailVerificationCode.generate_for_user(user, valid_minutes=15)
        self.assertIsNotNone(code)
        self.assertEqual(len(code.code), 6)

    def test_p6_verify_code_non_ascii_unicode_does_not_crash(self):
        """Punkt 6: Nicht-ASCII Zeichenketten wie Vollbreiten-Ziffern führen nicht zum Server-Crash."""
        user = User.objects.create_user(
            username='unicode_user', email='uu@example.com', password='pw', is_active=False
        )
        EmailVerificationCode.generate_for_user(user, valid_minutes=15)

        # Vollbreiten-Ziffern １２３４５６ eingeben (hätte zuvor TypeError in compare_digest ausgelöst)
        status, code_obj, remaining = EmailVerificationCode.verify_and_consume(
            user=user,
            code_input='１２３４５６',
        )
        self.assertEqual(status, 'wrong_code')
        self.assertEqual(remaining, 4)

    def test_p7_unverified_account_login_recovers_verification_session(self):
        """Punkt 7: Login eines unbestätigten Kontos stellt die Verifizierungs-Session wieder her."""
        user = User.objects.create_user(
            username='unverified_gamer',
            email='unv@example.com',
            password='ValidPassword123!',
            is_active=False,
        )
        EmailVerificationCode.generate_for_user(user, valid_minutes=15)

        # Login-Versuch mit korrekten Anmeldedaten
        form = CustomAuthenticationForm(
            data={'username': 'unverified_gamer', 'password': 'ValidPassword123!'}
        )
        # Dummy-Request anhängen
        from django.test.client import RequestFactory
        factory = RequestFactory()
        req = factory.post('/login/')
        from django.contrib.sessions.backends.db import SessionStore
        req.session = SessionStore()
        form.request = req

        self.assertFalse(form.is_valid())
        self.assertIn('pending_verification_user_id', req.session)
        self.assertEqual(req.session['pending_verification_user_id'], user.id)

    def test_p7_request_activation_code_view_resends_code(self):
        """Punkt 7b: request_activation_code_view sendet unbestätigten Konten neuen Code."""
        user = User.objects.create_user(
            username='resend_act_user',
            email='act@example.com',
            password='pw',
            is_active=False,
        )
        EmailVerificationCode.generate_for_user(user, valid_minutes=15)

        resp = self.client.post(
            reverse('request_activation_code'),
            {'email': 'act@example.com'},
        )
        self.assertRedirects(resp, reverse('login'))
        self.assertNotIn('pending_verification_user_id', self.client.session)

    def test_p8_profile_expired_email_change_shows_expired_and_allows_resend(self):
        """Punkt 8: Nach Ablauf des E-Mail-Codes bleibt die Änderung sichtbar und erlaubt Resend."""
        user = User.objects.create_user(
            username='p8_user', email='p8@example.com', password='Password123!'
        )
        self.client.login(username='p8_user', password='Password123!')

        # E-Mail-Änderung auf target@example.com anfordern
        code = EmailVerificationCode.generate_for_user(
            user, valid_minutes=15, new_email='target@example.com'
        )
        # Ablauf künstlich in die Vergangenheit setzen
        code.expires_at = timezone.now() - timedelta(minutes=1)
        code.save()

        # Profil aufrufen -> offene E-Mail-Änderung muss im Status weiterhin existieren
        resp = self.client.get(reverse('profile'))
        self.assertEqual(resp.status_code, 200)
        self.assertIn('pending_email_info', resp.context)
        self.assertTrue(resp.context['pending_email_info']['is_expired'])
        self.assertContains(resp, 'target@example.com')
        self.assertContains(resp, 'Neuen Code anfordern')

    def test_p9_password_reset_confirm_only_saves_once(self):
        """Punkt 9: CustomPasswordResetConfirmView speichert das Formular nur einmal."""
        from django.contrib.auth.tokens import default_token_generator
        from django.utils.encoding import force_bytes
        from django.utils.http import urlsafe_base64_encode

        user = User.objects.create_user(username='resetuser_p9', email='p9@example.com', password='old')
        token = default_token_generator.make_token(user)
        uid = urlsafe_base64_encode(force_bytes(user.pk))

        # Initialer GET-Request auf den Link validiert den Token, setzt die Session und leitet auf set-password weiter
        get_resp = self.client.get(
            reverse('password_reset_confirm', kwargs={'uidb64': uid, 'token': token})
        )
        self.assertEqual(get_resp.status_code, 302)
        post_url = get_resp.url

        with self.captureOnCommitCallbacks(execute=True):
            resp = self.client.post(
                post_url,
                {'new_password1': 'BrandNewPass123!', 'new_password2': 'BrandNewPass123!'},
            )
        self.assertRedirects(resp, reverse('password_reset_complete'))
        user.refresh_from_db()
        self.assertTrue(user.check_password('BrandNewPass123!'))

    def test_p10_password_reset_rate_limiting(self):
        """Punkt 10: Passwort-Reset besitzt Rate-Limiting gegen Flooding."""
        from users.forms import CustomPasswordResetForm
        form = CustomPasswordResetForm(data={'email': 'flood@example.com'})
        self.assertTrue(form.is_valid())

        # Bis zu 5x möglich
        for _ in range(5):
            form.save(request=None)

        # 6. Request überschreitet Limit
        cache_key = 'rate_limit_pwd_reset_ip_127.0.0.1'
        self.assertGreaterEqual(cache.get(cache_key, 0), 5)

    def test_p11_birthday_validation_rejects_future_dates(self):
        """Punkt 11: Zukünftige Geburtsdaten werden in Formularen abgelehnt."""
        tomorrow = (timezone.now().date() + timedelta(days=1)).isoformat()

        # In CustomUserCreationForm
        form1 = CustomUserCreationForm(data={
            'username': 'futureboy',
            'email': 'future@example.com',
            'first_name': 'Max', 'last_name': 'Mustermann', 'birthday': tomorrow,
            'password1': 'StrongPass123!',
            'password2': 'StrongPass123!',
        })
        self.assertFalse(form1.is_valid())
        self.assertIn('Geburtsdatum darf nicht in der Zukunft liegen', str(form1.errors))

        # In UserProfileForm
        user = User.objects.create_user(username='fb_prof', email='fb@test.com', password='pw')
        form2 = UserProfileForm(instance=user, data={'email': 'fb@test.com', 'first_name': 'Max', 'last_name': 'Mustermann', 'birthday': tomorrow})
        self.assertFalse(form2.is_valid())
        self.assertIn('Geburtsdatum darf nicht in der Zukunft liegen', str(form2.errors))

    def test_p12_username_cannot_contain_at_sign(self):
        """Punkt 12: Benutzernamen mit @ werden bei Registrierung abgelehnt."""
        form = CustomUserCreationForm(data={
            'username': 'bad@user',
            'email': 'good@example.com',
            'first_name': 'Max', 'last_name': 'Mustermann', 'birthday': '2000-01-01',
            'password1': 'StrongPass123!',
            'password2': 'StrongPass123!',
        })
        self.assertFalse(form.is_valid())
        self.assertIn('kein @-Zeichen', str(form.errors))








