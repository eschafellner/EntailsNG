"""Übernimmt Benutzerkonten aus einem LanSuite-Export (Tabelle ls_user als JSON).

Ablauf, Feldzuordnung und Grenzen: docs/lansuite-import.md.
"""
import json
import re
import sys
import secrets
from datetime import date, datetime

from django.contrib.auth import get_user_model
from django.contrib.auth.hashers import identify_hasher, make_password
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.core.validators import validate_email
from django.db import transaction
from django.utils import timezone

from users.exceptions import RegistrationBlockedError
from users.moderation import assert_registration_allowed

User = get_user_model()

ARGON2ID = re.compile(r'^\$argon2id\$v=\d+\$m=\d+,t=\d+,p=\d+\$[A-Za-z0-9+/]+\$[A-Za-z0-9+/]+$')
PBKDF2_SHA1 = re.compile(r'^\$pbkdf2-sha1\$[1-9]\d*\$[A-Za-z0-9+/]+=*\$[A-Za-z0-9+/]+=*$')
MD5 = re.compile(r'^[0-9a-fA-F]{32}$')
LANSUITE_ROLES = {2: 'Admin', 3: 'Superadmin'}


def convert_password(lansuite_hash):
    """Gibt (Django-Hash, Format) zurück. MD5 wird nicht übernommen, sondern durch ein unbekanntes
    Zufallspasswort ersetzt: Das Konto bleibt für "Passwort vergessen" erreichbar."""
    value = (lansuite_hash or '').strip()
    if ARGON2ID.match(value):
        return 'argon2' + value, 'argon2id'
    if PBKDF2_SHA1.match(value):
        return 'lansuite_pbkdf2_sha1' + value[len('$pbkdf2-sha1'):], 'pbkdf2-sha1'
    if MD5.match(value):
        return make_password(secrets.token_urlsafe(32)), 'md5'
    raise ValueError('unbekanntes Passwortformat')


def parse_date(value):
    try:
        return date.fromisoformat(str(value or '')[:10])
    except ValueError:
        return None  # leer oder MySQL-Nulldatum 0000-00-00


def as_int(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        return value


def parse_datetime(value):
    try:
        return timezone.make_aware(datetime.strptime(str(value or ''), '%Y-%m-%d %H:%M:%S'))
    except ValueError:
        return None


class Command(BaseCommand):
    stealth_options = ('stdin',)
    help = 'Importiert LanSuite-Benutzer (ls_user als JSON) als normale Benutzer mit ihren bisherigen Passwörtern.'

    def add_arguments(self, parser):
        parser.add_argument('path', help='JSON-Export der LanSuite-Tabelle ls_user (Liste von Objekten); "-" liest von stdin.')
        parser.add_argument('--rename', action='append', default=[], metavar='LANSUITE_ID=NAME',
                            help='Benutzernamen beim Import ersetzen, z. B. für Namen mit @. Mehrfach möglich.')
        parser.add_argument('--dry-run', action='store_true', help='Nur prüfen und berichten, nichts schreiben.')

    def handle(self, *args, **options):
        self.stdin = options.get('stdin') or sys.stdin
        rows = self.load(options['path'])
        renames = self.parse_renames(options['rename'], {as_int(row.get('userid')) for row in rows})
        self.check_password_libraries()

        plan, skipped, errors = [], [], []
        seen_usernames, seen_emails = {}, {}
        for row in rows:
            lansuite_id = as_int(row.get('userid'))
            username = renames.get(lansuite_id, str(row.get('username') or '').strip())
            email = str(row.get('email') or '').strip().lower()
            label = f'LanSuite-ID {lansuite_id} ({username or "ohne Namen"})'
            try:
                user, hash_format = self.build_user(row, username, email)
            except ValueError as exc:
                errors.append(f'{label}: {exc}')
                continue
            for key, seen, what in ((username.lower(), seen_usernames, 'Benutzername'), (email, seen_emails, 'E-Mail-Adresse')):
                if key in seen:
                    errors.append(f'{label}: {what} doppelt im Export (auch LanSuite-ID {seen[key]})')
                seen[key] = lansuite_id
            by_name = User.objects.filter(username__iexact=username).first()
            by_email = User.objects.filter(email__iexact=email).first()
            if by_name and by_name == by_email:
                skipped.append(label)
                continue
            if by_name or by_email:
                errors.append(f'{label}: {"Benutzername" if by_name else "E-Mail-Adresse"} gehört bereits einem anderen Konto')
                continue
            try:
                user.full_clean()
            except ValidationError as exc:
                errors.append(f'{label}: {"; ".join(exc.messages)}')
                continue
            plan.append((row, user, hash_format))

        if errors:
            raise CommandError('Import abgebrochen, es wurde nichts geschrieben:\n  ' + '\n  '.join(errors))

        if not options['dry_run']:
            with transaction.atomic():
                for _row, user, _format in plan:
                    user.save()
        self.report(plan, skipped, options['dry_run'])

    def load(self, path):
        try:
            if path == '-':
                rows = json.load(self.stdin)
            else:
                with open(path, encoding='utf-8') as stream:
                    rows = json.load(stream)
        except (OSError, json.JSONDecodeError) as exc:
            raise CommandError(f'Export nicht lesbar: {exc}') from exc
        if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
            raise CommandError('Erwartet wird eine JSON-Liste von Benutzerobjekten (Tabelle ls_user).')
        return rows

    def parse_renames(self, values, known_ids):
        renames = {}
        for value in values:
            lansuite_id, sep, name = value.partition('=')
            if not sep or not lansuite_id.strip().isdigit() or not name.strip():
                raise CommandError(f'--rename erwartet LANSUITE_ID=NAME, nicht "{value}".')
            if int(lansuite_id) not in known_ids:
                raise CommandError(f'--rename: LanSuite-ID {lansuite_id} ist nicht im Export.')
            renames[int(lansuite_id)] = name.strip()
        return renames

    def check_password_libraries(self):
        try:
            identify_hasher('argon2$')._load_library()
            identify_hasher('lansuite_pbkdf2_sha1$')
        except ValueError as exc:
            raise CommandError(f'Passwort-Hasher nicht verfügbar ({exc}); PASSWORD_HASHERS und requirements.txt prüfen.') from exc

    def build_user(self, row, username, email):
        if not username:
            raise ValueError('Benutzername fehlt')
        if '@' in username:
            raise ValueError('Benutzername enthält @ (mit --rename ersetzen)')
        try:
            validate_email(email)
        except ValidationError:
            raise ValueError('E-Mail-Adresse fehlt oder ist ungültig') from None
        try:
            assert_registration_allowed(email)
        except RegistrationBlockedError:
            raise ValueError('E-Mail-Adresse ist durch eine Orga-Sperre blockiert') from None
        password, hash_format = convert_password(row.get('password'))
        if hash_format != 'md5':
            identify_hasher(password).decode(password)  # Formatfehler früh erkennen
        user = User(
            username=username,
            email=email,
            first_name=str(row.get('firstname') or '').strip(),
            last_name=str(row.get('name') or '').strip(),
            birthday=parse_date(row.get('birthday')),
            last_login=parse_datetime(row.get('lastlogin')),
            password=password,
            role=User.Roles.USER,
            is_staff=False,
            is_superuser=False,
            is_active=True,
            email_verified=True,
        )
        return user, hash_format

    def report(self, plan, skipped, dry_run):
        out = self.stdout
        verb = 'Würde importieren' if dry_run else 'Importiert'
        counts = {}
        for _row, _user, hash_format in plan:
            counts[hash_format] = counts.get(hash_format, 0) + 1
        summary = ', '.join(f'{fmt}: {n}' for fmt, n in sorted(counts.items())) or 'keine'
        out.write(f'{verb}: {len(plan)} Konten (Passwortformate {summary}).')
        if skipped:
            out.write(f'Bereits vorhanden, übersprungen: {len(skipped)}')
            for label in skipped:
                out.write(f'  - {label}')
        md5 = [user.username for _row, user, fmt in plan if fmt == 'md5']
        if md5:
            out.write('Altes MD5-Passwort nicht übernommen, Login nur nach "Passwort vergessen":')
            for name in md5:
                out.write(f'  - {name}')
        admins = [(user.username, LANSUITE_ROLES[as_int(row.get('type'))]) for row, user, _fmt in plan if as_int(row.get('type')) in LANSUITE_ROLES]
        if admins:
            out.write('In LanSuite mit Orga-Rechten, hier als normaler Benutzer angelegt:')
            for name, role in admins:
                out.write(f'  - {name} (LanSuite: {role})')
        if dry_run:
            out.write(self.style.WARNING('Probelauf: Es wurde nichts geschrieben.'))
        else:
            out.write(self.style.SUCCESS('Import abgeschlossen.'))
