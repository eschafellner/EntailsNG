"""Erzeugt einmalig ein selbstsigniertes Fallback-Zertifikat für nginx (Security-Audit 2026-11).

Früher lag ein für alle Installationen gleicher privater Schlüssel im Repository. Jetzt erzeugt
jede Installation ihren eigenen; vorhandene Dateien bleiben unverändert. Ein echtes Zertifikat
(Let's Encrypt) ersetzt den Fallback wie bisher.
"""
import datetime
import ipaddress
import os
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError


class Command(BaseCommand):
    help = 'Erzeugt fullchain.pem und privkey.pem für nginx, falls sie noch fehlen.'

    def add_arguments(self, parser):
        parser.add_argument('--dir', required=True, help='Zielverzeichnis (wird bei Bedarf angelegt).')
        parser.add_argument('--hostname', default=os.environ.get('DOMAIN_NAME') or 'localhost')
        parser.add_argument('--days', type=int, default=3650)

    def handle(self, *args, **options):
        from cryptography import x509
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import ec
        from cryptography.x509.oid import NameOID

        target = Path(options['dir'])
        key_path, cert_path = target / 'privkey.pem', target / 'fullchain.pem'
        if key_path.exists() and cert_path.exists():
            self.stdout.write('TLS-Fallback-Zertifikat vorhanden.')
            return
        try:
            target.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise CommandError(f'Zielverzeichnis nicht beschreibbar: {exc}') from exc

        hostname = options['hostname'].strip() or 'localhost'
        key = ec.generate_private_key(ec.SECP256R1())
        name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, hostname[:64])])
        try:
            alt = x509.IPAddress(ipaddress.ip_address(hostname))
        except ValueError:
            alt = x509.DNSName(hostname)
        now = datetime.datetime.now(datetime.timezone.utc)
        cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
                .serial_number(x509.random_serial_number())
                .not_valid_before(now - datetime.timedelta(minutes=5))
                .not_valid_after(now + datetime.timedelta(days=options['days']))
                .add_extension(x509.SubjectAlternativeName([alt]), critical=False)
                .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
                .sign(key, hashes.SHA256()))

        # Schlüssel nur für den Besitzer lesbar anlegen; nginx liest ihn als root.
        fd = os.open(key_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, 'wb') as handle:
            handle.write(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                           serialization.NoEncryption()))
        cert_path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
        cert_path.chmod(0o644)
        self.stdout.write(self.style.SUCCESS(f'TLS-Fallback-Zertifikat für {hostname} erzeugt.'))
