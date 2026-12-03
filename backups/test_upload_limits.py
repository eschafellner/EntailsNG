"""Audit 2026-11 (Body-Limit): Große Multipart-Bodies nur für den Backup-Upload eines Superusers.

CsrfViewMiddleware liest request.POST vor der View, sobald ein CSRF-Cookie vorhanden ist; ein
Angreifer kann sich jederzeit eines besorgen. Die Tests erzwingen deshalb die CSRF-Prüfung.
"""
from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, TestCase, override_settings
from django.urls import reverse

TOKEN = 'a' * 32


@override_settings(REQUEST_BODY_MAX_BYTES=1024, BACKUP_MAX_UPLOAD_BYTES=64 * 1024)
class RequestBodyLimitTests(TestCase):
    def setUp(self):
        User = get_user_model()
        self.superuser = User.objects.create_user('body-root', is_staff=True, is_superuser=True)
        self.staff = User.objects.create_user('body-staff', is_staff=True)
        self.client = Client(enforce_csrf_checks=True)
        self.client.cookies['csrftoken'] = TOKEN

    def upload(self, path, size):
        return self.client.post(path, {'csrfmiddlewaretoken': TOKEN, 'action': 'upload',
                                       'file': SimpleUploadedFile('x.bin', b'0' * size)})

    def test_anonymous_and_staff_large_uploads_are_rejected_before_parsing(self):
        for user in (None, self.staff):
            if user:
                self.client.force_login(user)
                self.client.cookies['csrftoken'] = TOKEN
            for path in ('/admin/backups/', '/admin/backups/progress/x/y/', '/admin/backups/restore/x/'):
                with self.subTest(user=user, path=path):
                    self.assertEqual(self.upload(path, 4096).status_code, 400)

    def test_superuser_may_upload_backup_up_to_backup_limit(self):
        self.client.force_login(self.superuser)
        self.client.cookies['csrftoken'] = TOKEN
        response = self.upload(reverse('backups:index'), 8192)
        self.assertNotEqual(response.status_code, 400)
        self.assertIn('file', response.wsgi_request.FILES)
        # Über dem Backup-Limit auch für Superuser nicht.
        self.assertEqual(self.upload(reverse('backups:index'), 2 * 1024 * 1024).status_code, 400)
        # Andere Routen bleiben auch für Superuser beim allgemeinen Limit.
        self.assertEqual(self.upload('/admin/backups/restore/x/', 4096).status_code, 400)

    def test_small_uploads_are_unaffected(self):
        self.client.force_login(self.staff)
        self.client.cookies['csrftoken'] = TOKEN
        response = self.upload('/admin/backups/restore/x/', 100)
        self.assertNotEqual(response.status_code, 400)
        self.assertIn('file', response.wsgi_request.FILES)

    def test_upload_auth_endpoint_for_nginx(self):
        url = reverse('backups:upload_auth')
        self.assertEqual(self.client.get(url, HTTP_X_ORIGINAL_METHOD='GET').status_code, 204)
        self.assertEqual(self.client.get(url, HTTP_X_ORIGINAL_METHOD='POST').status_code, 403)
        self.client.force_login(self.staff)
        self.assertEqual(self.client.get(url, HTTP_X_ORIGINAL_METHOD='POST').status_code, 403)
        self.client.force_login(self.superuser)
        self.assertEqual(self.client.get(url, HTTP_X_ORIGINAL_METHOD='POST').status_code, 204)
