"""LanSuite-Import (docs/lansuite-import.md) mit synthetischen Exportdaten."""
import base64
import hashlib
import json
import tempfile
from io import StringIO
from pathlib import Path

import argon2
from django.contrib.auth import authenticate, get_user_model
from django.contrib.auth.hashers import check_password
from django.core.cache import cache
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase

from users.hashers import LanSuitePBKDF2SHA1PasswordHasher

User = get_user_model()


def php_argon2id(password):
    # Gleiches Format wie PHP password_hash(PASSWORD_ARGON2ID), nur mit kleinen Kosten für schnelle Tests.
    return argon2.PasswordHasher(time_cost=1, memory_cost=1024, parallelism=1).hash(password)


def lansuite_pbkdf2(password, iterations=1000):
    # Nachbau von LanSuite PasswordHash::hash() für pbkdf2-sha1.
    salt = bytes(range(16))
    derived = hashlib.pbkdf2_hmac('sha1', password.encode(), salt, iterations)
    return f'$pbkdf2-sha1${iterations}${base64.b64encode(salt).decode()}${base64.b64encode(derived).decode()}'


def row(userid, username, email, password_hash, **extra):
    data = {'userid': userid, 'username': username, 'email': email, 'password': password_hash, 'type': 1,
            'firstname': 'Vor', 'name': 'Nach', 'birthday': '1990-05-17', 'lastlogin': '2026-11-14 19:57:52',
            'street': 'Nicht übernehmen 1', 'telefon': '0123'}
    data.update(extra)
    return data


class LanSuiteImportTests(TestCase):
    def setUp(self):
        cache.clear()
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.rows = [
            row(1, 'ArgonUser', 'Argon@Example.org', php_argon2id('argon-Passwort1'), type=3),
            row(2, 'PbkdfUser', 'pbkdf@example.org', lansuite_pbkdf2('pbkdf-Passwort2'), type=2),
            row(3, 'Md5User', 'md5@example.org', hashlib.md5(b'md5-Passwort3').hexdigest(),
                birthday='0000-00-00', lastlogin='0000-00-00 00:00:00'),
            row(4, 'mail@name', 'at@example.org', php_argon2id('at-Passwort4')),
        ]

    def run_import(self, *args, rows=None):
        path = Path(self.directory.name) / 'ls_user.json'
        path.write_text(json.dumps(self.rows if rows is None else rows), encoding='utf-8')
        out = StringIO()
        call_command('import_lansuite_users', str(path), *args, stdout=out)
        return out.getvalue()

    def test_imports_all_formats_as_plain_users(self):
        output = self.run_import('--rename', '4=xRaptor')
        self.assertIn('Importiert: 4 Konten (Passwortformate argon2id: 2, md5: 1, pbkdf2-sha1: 1)', output)
        self.assertIn('ArgonUser (LanSuite: Superadmin)', output)
        self.assertIn('PbkdfUser (LanSuite: Admin)', output)
        self.assertEqual(User.objects.count(), 4)
        for user in User.objects.all():
            self.assertEqual(user.role, User.Roles.USER)
            self.assertFalse(user.is_staff or user.is_superuser)
            self.assertTrue(user.is_active and user.email_verified)
        argon = User.objects.get(username='ArgonUser')
        self.assertEqual(argon.email, 'argon@example.org')
        self.assertEqual((argon.first_name, argon.last_name, str(argon.birthday)), ('Vor', 'Nach', '1990-05-17'))
        self.assertEqual(argon.last_login.isoformat(), '2026-11-14T18:57:52+00:00')
        self.assertTrue(User.objects.filter(username='xRaptor', email='at@example.org').exists())

    def test_old_passwords_work_and_are_rehashed(self):
        self.run_import('--rename', '4=xRaptor')
        for login, password in (('ArgonUser', 'argon-Passwort1'), ('pbkdf@example.org', 'pbkdf-Passwort2'),
                                ('xRaptor', 'at-Passwort4')):
            user = authenticate(username=login, password=password)
            self.assertIsNotNone(user, login)
            user.refresh_from_db()
            self.assertTrue(user.password.startswith('pbkdf2_sha256$'), login)
            self.assertTrue(user.check_password(password))
        self.assertIsNone(authenticate(username='ArgonUser', password='falsch'))

    def test_md5_account_needs_password_reset(self):
        self.run_import('--rename', '4=xRaptor')
        user = User.objects.get(username='Md5User')
        self.assertTrue(user.has_usable_password())
        self.assertFalse(user.check_password('md5-Passwort3'))
        self.assertNotIn(hashlib.md5(b'md5-Passwort3').hexdigest(), user.password)
        self.assertIsNone(user.birthday)
        self.assertIsNone(user.last_login)

    def test_username_with_at_aborts_without_writing(self):
        with self.assertRaisesMessage(CommandError, 'LanSuite-ID 4 (mail@name): Benutzername enthält @'):
            self.run_import()
        self.assertFalse(User.objects.exists())

    def test_dry_run_writes_nothing(self):
        output = self.run_import('--dry-run', '--rename', '4=xRaptor')
        self.assertIn('Würde importieren: 4 Konten', output)
        self.assertFalse(User.objects.exists())

    def test_rerun_skips_already_imported_accounts(self):
        self.run_import('--rename', '4=xRaptor')
        output = self.run_import('--rename', '4=xRaptor')
        self.assertIn('Importiert: 0 Konten', output)
        self.assertIn('Bereits vorhanden, übersprungen: 4', output)
        self.assertEqual(User.objects.count(), 4)

    def test_conflict_with_existing_account_aborts(self):
        User.objects.create_user('Jemand', 'pbkdf@example.org', 'Passwort-123!')
        with self.assertRaisesMessage(CommandError, 'LanSuite-ID 2 (PbkdfUser): E-Mail-Adresse gehört bereits einem anderen Konto'):
            self.run_import('--rename', '4=xRaptor')
        self.assertEqual(User.objects.count(), 1)

    def test_duplicates_and_unknown_hashes_are_reported(self):
        rows = [row(1, 'Eins', 'a@example.org', php_argon2id('x')),
                row(2, 'eins', 'b@example.org', php_argon2id('x')),
                row(3, 'Drei', 'c@example.org', '$2y$10$unbekannt')]
        with self.assertRaises(CommandError) as ctx:
            self.run_import(rows=rows)
        self.assertIn('LanSuite-ID 2 (eins): Benutzername doppelt im Export', str(ctx.exception))
        self.assertIn('LanSuite-ID 3 (Drei): unbekanntes Passwortformat', str(ctx.exception))
        self.assertFalse(User.objects.exists())

    def test_reads_export_from_stdin(self):
        output = StringIO()
        call_command('import_lansuite_users', '-', '--rename', '4=xRaptor', '--dry-run',
                     stdin=StringIO(json.dumps(self.rows)), stdout=output)
        self.assertIn('Würde importieren: 4 Konten', output.getvalue())

    def test_rename_for_unknown_id_is_rejected(self):
        with self.assertRaisesMessage(CommandError, 'LanSuite-ID 99 ist nicht im Export'):
            self.run_import('--rename', '99=Name')


class LanSuitePBKDF2HasherTests(TestCase):
    def test_verifies_lansuite_format(self):
        encoded = 'lansuite_pbkdf2_sha1' + lansuite_pbkdf2('geheim')[len('$pbkdf2-sha1'):]
        self.assertTrue(check_password('geheim', encoded))
        self.assertFalse(check_password('Geheim', encoded))

    def test_encode_roundtrip_and_malformed_hashes(self):
        hasher = LanSuitePBKDF2SHA1PasswordHasher()
        encoded = hasher.encode('geheim', hasher.salt(), iterations=1000)
        self.assertTrue(hasher.verify('geheim', encoded))
        for broken in ('lansuite_pbkdf2_sha1$abc$AAAA$AAAA', 'lansuite_pbkdf2_sha1$1000$kein-base64!$AAAA',
                       'lansuite_pbkdf2_sha1$0$AAAA$AAAA', 'lansuite_pbkdf2_sha1$1000'):
            self.assertFalse(hasher.verify('geheim', broken), broken)
