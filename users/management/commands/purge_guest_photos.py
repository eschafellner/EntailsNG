import logging
import time
from importlib import import_module

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import connections
from backups.errors import BackupError
from backups.locking import access_guard
from configuration.heartbeat import touch_heartbeat
from configuration.models import SystemErrorLog
from users.services import GuestPhotoService, UserService

logger = logging.getLogger(__name__)


class Command(BaseCommand):
    help = ('Löscht Gastfotos nach Ablauf der Frist sowie verwaiste Fotodateien und Datensätze; '
            'entfernt außerdem abgelaufene Einträge des System-Fehlerprotokolls, abgelaufene Sessions '
            'und nie bestätigte Registrierungen, die älter als 24 Stunden sind.')

    def add_arguments(self, parser):
        parser.add_argument('--daemon', action='store_true')
        parser.add_argument('--interval', type=int, default=3600)
        parser.add_argument('--dry-run', action='store_true', help='Nur zählen, nichts löschen.')

    def handle(self, *args, **options):
        if options['interval'] < 1:
            raise CommandError('Das Intervall muss mindestens eine Sekunde betragen.')
        while True:
            try:
                with access_guard():
                    result = GuestPhotoService.purge(dry_run=options['dry_run'])
                    # Gleicher Löschfristen-Takt für das Fehlerprotokoll (enthält IP-Adressen).
                    error_logs = SystemErrorLog.purge_expired(dry_run=options['dry_run'])
                    # Nie bestätigte Registrierungen älter als 24 h (blockieren sonst fremde Adressen).
                    stale_accounts = UserService.purge_stale_unverified(dry_run=options['dry_run'])
                    if not options['dry_run']:
                        # Wie "manage.py clearsessions": abgelaufene Sessions entfernen.
                        import_module(settings.SESSION_ENGINE).SessionStore.clear_expired()
                touch_heartbeat()
                if stale_accounts:
                    logger.info('Unbestätigte Registrierungen älter als 24 Stunden %s: %s',
                                'gefunden' if options['dry_run'] else 'gelöscht', stale_accounts)
                if error_logs:
                    logger.info('Fehlerprotokolle nach Ablauf der Aufbewahrungsfrist %s: %s',
                                'gefunden' if options['dry_run'] else 'gelöscht', error_logs)
                if not options['daemon'] or any(result.values()):
                    message = (
                        f"Gastfotos {'gefunden' if options['dry_run'] else 'gelöscht'}: "
                        f"{result['expired']} abgelaufen, {result['missing_files']} ohne Datei, "
                        f"{result['orphan_files']} Dateien ohne Datensatz."
                    )
                    if options['daemon']:
                        logger.info(message)
                    else:
                        self.stdout.write(self.style.SUCCESS(message))
            except BackupError:
                if not options['daemon']:
                    raise
                touch_heartbeat()  # Wartungspause während eines Restores ist kein Hänger.
            except Exception:
                if not options['daemon']:
                    raise
                logger.exception('Bereinigung der Gastfotos fehlgeschlagen; nächster Durchlauf folgt.')
            finally:
                connections.close_all()
            if not options['daemon']:
                return
            try:
                time.sleep(options['interval'])
            except KeyboardInterrupt:
                return
