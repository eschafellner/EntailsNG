"""Audit 2026-11, Härtung 1/22, 3/25 und 24."""
import subprocess
import sys
import tempfile
from pathlib import Path

from django.core.management import call_command
from django.test import RequestFactory, SimpleTestCase, override_settings

from config.settings import BASE_DIR
from .checks import public_base_url_check
from .proxy import TrustedProxyHeadersMiddleware, is_trusted_proxy


class TrustedProxyHeadersTests(SimpleTestCase):
    def run_middleware(self, remote_addr):
        seen = {}

        def view(request):
            seen.update(scheme=request.scheme, real_ip=request.META.get('HTTP_X_REAL_IP'))
            return None

        request = RequestFactory().get('/', REMOTE_ADDR=remote_addr, HTTP_X_FORWARDED_PROTO='https',
                                       HTTP_X_REAL_IP='203.0.113.7', **{'wsgi.url_scheme': 'https'})
        TrustedProxyHeadersMiddleware(view)(request)
        return seen

    @override_settings(BEHIND_PROXY=True)
    def test_headers_from_public_peer_are_dropped(self):
        self.assertEqual(self.run_middleware('198.51.100.20'), {'scheme': 'http', 'real_ip': None})

    @override_settings(BEHIND_PROXY=True)
    def test_headers_from_compose_network_are_kept(self):
        self.assertEqual(self.run_middleware('172.18.0.5'), {'scheme': 'https', 'real_ip': '203.0.113.7'})
        self.assertTrue(is_trusted_proxy('::ffff:127.0.0.1'))
        self.assertFalse(is_trusted_proxy('kein-ip'))


class PublicBaseUrlCheckTests(SimpleTestCase):
    def test_only_https_url_with_allowed_host_passes(self):
        cases = {'https://lan.verein.at': 0, 'https://lan.verein.at:8443': 0, 'http://lan.verein.at': 1,
                 'http://localhost:8000': 1, 'https://lan.meinedomain.de': 1, 'https://[kaputt': 1, '': 1}
        for url, expected in cases.items():
            with self.subTest(url), override_settings(PUBLIC_BASE_URL=url, ALLOWED_HOSTS=['lan.verein.at', '127.0.0.1']):
                self.assertEqual(len(public_base_url_check(None)), expected)

    def test_example_env_uses_one_domain_and_installer_replaces_it(self):
        example = (Path(BASE_DIR) / '.env.example').read_text(encoding='utf-8')
        self.assertIn('\nPUBLIC_BASE_URL=https://lan.meinedomain.de\n', example)
        self.assertIn('PUBLIC_BASE_URL=https://lan.meinedomain.de|', (Path(BASE_DIR) / 'install.sh').read_text(encoding='utf-8'))


class InsecureSecretSettingsTests(SimpleTestCase):
    def start(self, **env):
        # Vollständige Produktionsumgebung ohne lokale .env (load_dotenv wird abgeschaltet),
        # damit der Test lokal und in der CI gleich läuft.
        base = {'DJANGO_ENV': 'production', 'DEBUG': 'False', 'ALLOWED_HOSTS': 'localhost',
                'SECRET_KEY': 'x' * 50, 'FIELD_ENCRYPTION_KEY': 'y' * 50, 'DB_NAME': 'entails',
                'DB_USER': 'entails', 'DB_PASSWORD': 'pw', 'DB_HOST': '127.0.0.1', 'DB_PORT': '5432',
                'REDIS_URL': 'redis://:pw@redis:6379/1', 'PATH': '/usr/bin:/bin'}
        base.update(env)
        code = ('import dotenv, os; dotenv.load_dotenv = lambda *args, **kwargs: False; '
                'os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings"); '
                'from django.conf import settings; settings.SECRET_KEY')
        return subprocess.run([sys.executable, '-c', code], cwd=BASE_DIR, env=base, capture_output=True, text=True)

    def test_placeholders_and_short_secret_key_stop_production_start(self):
        ok = self.start()
        self.assertEqual(ok.returncode, 0, ok.stderr[-800:])
        for env in ({'SECRET_KEY': 'hier-einen-langen-zufaelligen-secret-key-eintragen'},
                    {'FIELD_ENCRYPTION_KEY': 'hier-einen-langen-zufaelligen-schluessel-eintragen'},
                    {'REDIS_URL': 'redis://:hier-ein-sicheres-redis-passwort-eintragen@redis:6379/1'},
                    {'SECRET_KEY': 'kurz'}):
            with self.subTest(env=env):
                result = self.start(**env)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn('Unsichere Konfiguration', result.stderr)


class TlsFallbackTests(SimpleTestCase):
    def test_generates_once_with_private_key_mode(self):
        with tempfile.TemporaryDirectory() as directory:
            call_command('generate_tls_fallback', dir=directory, hostname='lan.example', verbosity=0)
            key = Path(directory) / 'privkey.pem'
            first = key.read_bytes()
            self.assertEqual(key.stat().st_mode & 0o777, 0o600)
            self.assertIn(b'BEGIN CERTIFICATE', (Path(directory) / 'fullchain.pem').read_bytes())
            call_command('generate_tls_fallback', dir=directory, verbosity=0)
            self.assertEqual(key.read_bytes(), first)
