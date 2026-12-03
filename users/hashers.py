"""Passwort-Hasher für aus LanSuite übernommene Konten (docs/lansuite-import.md)."""
import base64
import binascii
import hashlib
import secrets

from django.contrib.auth.hashers import BasePasswordHasher, mask_hash
from django.utils.crypto import constant_time_compare
from django.utils.translation import gettext_noop as _


class LanSuitePBKDF2SHA1PasswordHasher(BasePasswordHasher):
    """Prüft LanSuite-Hashes `$pbkdf2-sha1$<Iterationen>$<Salt>$<Hash>`.

    Entspricht LanSuite `inc/Classes/PasswordHash.php`: PBKDF2-HMAC-SHA1 über das Klartextpasswort,
    Salt und Ergebnis (20 Byte) jeweils Standard-Base64. Anders als bei Djangos `pbkdf2_sha1` geht das
    dekodierte Salt in die Ableitung ein. Gespeichert wird `lansuite_pbkdf2_sha1$<Iterationen>$<Salt>$<Hash>`.
    Der Hasher steht in PASSWORD_HASHERS nie an erster Stelle; nach dem ersten erfolgreichen Login
    ersetzt Django den Hash daher automatisch durch das Standardverfahren.
    """

    algorithm = 'lansuite_pbkdf2_sha1'
    digest = hashlib.sha1

    def salt(self):
        return base64.b64encode(secrets.token_bytes(16)).decode('ascii')

    def _derive(self, password, salt, iterations):
        raw_salt = base64.b64decode(salt, validate=True)
        derived = hashlib.pbkdf2_hmac('sha1', password.encode(), raw_salt, int(iterations))
        return base64.b64encode(derived).decode('ascii')

    def encode(self, password, salt, iterations=500000):
        self._check_encode_args(password, salt)
        return f'{self.algorithm}${int(iterations)}${salt}${self._derive(password, salt, iterations)}'

    def decode(self, encoded):
        algorithm, iterations, salt, hash = encoded.split('$', 3)
        if algorithm != self.algorithm:
            raise ValueError('Kein LanSuite-PBKDF2-SHA1-Hash')
        return {'algorithm': algorithm, 'hash': hash, 'iterations': int(iterations), 'salt': salt}

    def verify(self, password, encoded):
        try:
            decoded = self.decode(encoded)
            if decoded['iterations'] < 1:
                return False
            candidate = self._derive(password, decoded['salt'], decoded['iterations'])
        except (ValueError, binascii.Error):
            return False
        return constant_time_compare(decoded['hash'], candidate)

    def safe_summary(self, encoded):
        decoded = self.decode(encoded)
        return {
            _('algorithm'): decoded['algorithm'],
            _('iterations'): decoded['iterations'],
            _('salt'): mask_hash(decoded['salt']),
            _('hash'): mask_hash(decoded['hash']),
        }

    def must_update(self, encoded):
        return True

    def harden_runtime(self, password, encoded):
        pass
