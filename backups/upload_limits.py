"""Begrenzt Multipart-Bodies, bevor Django sie auf Platte schreibt (Security-Audit 2026-11).

CsrfViewMiddleware liest request.POST vor jeder Rechteprüfung der View. Ohne diese Grenze
würde Django auch anonyme Uploads bis zur nginx-Grenze vollständig zwischenspeichern.
Nur der Backup-Upload eines aktiven Superusers darf größer sein.
"""
from django.conf import settings
from django.core.exceptions import RequestDataTooBig
from django.core.files.uploadhandler import FileUploadHandler, StopUpload

BACKUP_UPLOAD_PATH = '/admin/backups/'
# Spielraum für Formularfelder und Multipart-Trenner neben der eigentlichen Datei.
MULTIPART_OVERHEAD = 1024 * 1024


def is_backup_superuser(user):
    return bool(user and user.is_authenticated and user.is_active and user.is_staff and user.is_superuser)


def body_limit(request):
    if request is not None and request.path == BACKUP_UPLOAD_PATH and is_backup_superuser(getattr(request, 'user', None)):
        return settings.BACKUP_MAX_UPLOAD_BYTES + MULTIPART_OVERHEAD
    return settings.REQUEST_BODY_MAX_BYTES


class RequestBodyLimitHandler(FileUploadHandler):
    """Erster Upload-Handler: lehnt zu große Bodies ab und zählt die tatsächlich gelesenen Bytes."""

    def __init__(self, request=None):
        super().__init__(request)
        self.limit = None
        self.received = 0

    def handle_raw_input(self, input_data, META, content_length, boundary, encoding=None):
        self.limit = body_limit(self.request)
        if content_length and content_length > self.limit:
            raise RequestDataTooBig('Der Upload überschreitet die zulässige Größe.')
        return None

    def receive_data_chunk(self, raw_data, start):
        self.received += len(raw_data)
        if self.limit is not None and self.received > self.limit:
            # Ohne Content-Length (z. B. chunked) erst beim Lesen erkennbar.
            raise StopUpload(connection_reset=True)
        return raw_data

    def file_complete(self, file_size):
        return None
