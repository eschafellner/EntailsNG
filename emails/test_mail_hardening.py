"""Audit 2026-11, Härtung 16, 28 und 30."""
from unittest.mock import patch

from django.core.mail import EmailMessage
from django.test import SimpleTestCase, TestCase

from backups.middleware import PROGRESS_PATH

from .backends import ConfiguredSMTPBackend
from .dns_checker import query_dns_json
from .models import GeneralEmailSettings


class DnsQueryEncodingTests(SimpleTestCase):
    def test_domain_is_url_encoded(self):
        with patch('emails.dns_checker.urllib.request.urlopen', side_effect=OSError('offline')), \
                patch('emails.dns_checker.urllib.request.Request') as request:
            query_dns_json('example.org&type=ANY#', 'TXT')
        url = request.call_args.args[0]
        self.assertIn('name=example.org%26type%3DANY%23', url)
        self.assertTrue(url.endswith('&type=TXT'))


class ProgressPathTests(SimpleTestCase):
    def test_only_exact_progress_paths_bypass_maintenance(self):
        self.assertTrue(PROGRESS_PATH.fullmatch('/admin/backups/progress/abc/def/'))
        self.assertIsNone(PROGRESS_PATH.fullmatch('/admin/backups/progress/abc/def/ghi/'))
        self.assertIsNone(PROGRESS_PATH.fullmatch('/admin/backups/progress/abc/'))


class DisabledSendingLogTests(TestCase):
    def test_recipients_are_not_logged(self):
        settings = GeneralEmailSettings.load()
        settings.is_enabled = False
        settings.save()
        with self.assertLogs('emails.backends', level='WARNING') as logs:
            ConfiguredSMTPBackend(fail_silently=True).send_messages([EmailMessage('s', 'b', to=['geheim@example.org'])])
        self.assertNotIn('geheim@example.org', '\n'.join(logs.output))
