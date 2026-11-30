import uuid

from django.contrib.auth.models import AbstractUser, UserManager as BaseUserManager
from django.core.exceptions import ValidationError
from django.db import models, transaction
from django.db.models.functions import Lower
from django.db.models.signals import post_delete
from django.dispatch import receiver
from knowledge.storage import private_storage
from .exceptions import VerificationCodeCooldownError, VerificationCodeLimitError


class UserManager(BaseUserManager):
    def _create_user(self, username, email, password, **extra_fields):
        if not email:
            email = f"{str(username).lower()}@entailsng.local"
        email = self.normalize_email(email).strip().lower()
        extra_fields.setdefault('email_verified', extra_fields.get('is_active', True))
        return super()._create_user(username, email, password, **extra_fields)


class User(AbstractUser):
    class Roles(models.TextChoices):
        SUPERADMIN = 'SUPERADMIN', 'Superadmin'
        ADMIN = 'ADMIN', 'Admin'
        MODERATOR = 'MODERATOR', 'Moderator'
        USER = 'USER', 'Normaler User'

    objects = UserManager()

    class Meta:
        verbose_name = "Benutzer"
        verbose_name_plural = "Benutzer"
        ordering = ["username"]
        constraints = [
            models.UniqueConstraint(
                Lower('email'),
                name='unique_lower_email',
            ),
        ]

    # Standard-Rolle für neu registrierte Benutzer ist 'USER'
    role = models.CharField(
        max_length=20,
        choices=Roles.choices,
        default=Roles.USER,
        verbose_name="Rolle"
    )

    # E-Mail-Adresse ist eindeutig (Single Source of Truth)
    email = models.EmailField(
        unique=True,
        verbose_name="E-Mail-Adresse",
        error_messages={
            'unique': "Diese E-Mail-Adresse wird bereits von einem anderen Konto verwendet.",
        },
    )

    # Stammdaten-Feld
    birthday = models.DateField(
        null=True, blank=True, verbose_name="Geburtsdatum"
    )

    # Sicherheit & Login-Sperre
    failed_login_attempts = models.PositiveIntegerField(
        default=0, verbose_name="Fehlgeschlagene Anmeldeversuche"
    )
    locked_until = models.DateTimeField(
        null=True, blank=True, verbose_name="Gesperrt bis"
    )

    deleted_at = models.DateTimeField(
        null=True, blank=True, editable=False, verbose_name="Account gelöscht am"
    )
    is_banned = models.BooleanField(default=False, editable=False, verbose_name='Durch Orga gesperrt')
    email_verified = models.BooleanField(default=False, editable=False, verbose_name='E-Mail bestätigt')
    session_version = models.PositiveIntegerField(default=0, editable=False)

    def _get_session_auth_hash(self, secret=None):
        if not self.session_version:
            return super()._get_session_auth_hash(secret=secret)
        from django.utils.crypto import salted_hmac
        return salted_hmac('users.User.session_auth_hash', f'{self.password}:{self.session_version}',
                           secret=secret, algorithm='sha256').hexdigest()

    @property
    def display_name(self):
        from configuration.translations import get_translation
        if self.deleted_at:
            return get_translation('user_deleted_name', 'Gelöschter Benutzer')
        return self.username

    @property
    def has_real_name(self):
        return bool((self.first_name or '').strip() and (self.last_name or '').strip())

    @property
    def requires_real_name(self):
        """Mitarbeiter- und Admin-Konten (Orga) sind von der Klarnamenpflicht ausgenommen.

        Sonst würden Bestandskonten der Orga nach dem Update bei Event-Anmeldung und Profil blockiert.
        """
        return not (self.is_staff or self.is_superuser)

    @property
    def is_real_name_locked(self):
        """Nach Zahlung/Check-in zum aktiven Event darf nur noch die Orga den Namen ändern.

        Ohne hinterlegten Namen bleibt das Nachtragen möglich (Bestandskonten);
        Orga-Konten pflegen ihren Namen selbst.
        """
        if not self.pk or not self.has_real_name or not self.requires_real_name:
            return False
        from events.models import EventRegistration
        return EventRegistration.objects.filter(user_id=self.pk, event__is_active=True).filter(
            models.Q(payment_status=EventRegistration.PaymentStatus.PAID) | models.Q(is_checked_in=True)
        ).exists()

    def clean(self):
        super().clean()
        if self.username and '@' in self.username:
            raise ValidationError({'username': 'Der Benutzername darf kein @-Zeichen enthalten.'})
        if self.email and not self.is_banned:
            from .moderation import assert_registration_allowed
            from .exceptions import RegistrationBlockedError
            try:
                assert_registration_allowed(self.email)
            except RegistrationBlockedError as exc:
                raise ValidationError({'email': str(exc)}) from exc

    def save(self, *args, **kwargs):
        from django.db import transaction
        # Auch veraltete Profil-/Admin-Objekte dürfen einen Restdatensatz nicht
        # wieder mit persönlichen Daten oder einem Passwort beschreiben.
        with transaction.atomic():
            if self.pk:
                current = type(self).objects.select_for_update(no_key=True).filter(pk=self.pk).values(
                    'deleted_at', 'is_banned', 'session_version', 'email_verified').first()
                if current and current['deleted_at']:
                    from configuration.translations import get_translation
                    raise ValidationError(get_translation('account_delete_immutable'))
                if current:
                    # Read-only security fields cannot be restored by stale forms.
                    self.is_banned = current['is_banned']
                    self.session_version = current['session_version']
                    self.email_verified = current['email_verified']
                    if self.is_banned:
                        self.is_active = False
                        if kwargs.get('update_fields') is not None:
                            kwargs['update_fields'] = set(kwargs['update_fields']) | {'is_active'}
            if self.email:
                self.email = self.email.strip().lower()
            else:
                self.email = f"{str(self.username).lower()}@entailsng.local"
            super().save(*args, **kwargs)


    def __str__(self):
        return f"{self.display_name} ({self.get_role_display()})"

    def is_locked(self):
        """Prüft, ob das Konto aktuell temporär gesperrt ist.
        Setzt abgelaufene Sperren atomar zurück, schützt aber frisch in der DB gesetzte Sperren.
        """
        from django.utils import timezone
        if self.locked_until:
            if timezone.now() < self.locked_until:
                return True
            self.reset_expired_lockout()
            if self.locked_until and timezone.now() < self.locked_until:
                return True
        return False

    def reset_expired_lockout(self):
        """Prüft und setzt eine abgelaufene Sperre atomar unter Zeilensperre zurück.
        WICHTIG: Setzt nur zurück, wenn locked_until in der DATENBANK tatsächlich in der Vergangenheit liegt.
        Verhindert das versehentliche Löschen frisch gesetzter Sperren durch veraltete In-Memory-Objekte.
        """
        from django.db import transaction
        from django.utils import timezone

        if not self.pk:
            return False

        with transaction.atomic():
            locked_user = type(self).objects.select_for_update(no_key=True).get(pk=self.pk)
            now = timezone.now()
            if locked_user.locked_until and now >= locked_user.locked_until:
                locked_user.failed_login_attempts = 0
                locked_user.locked_until = None
                locked_user.save(update_fields=['failed_login_attempts', 'locked_until'])
                self.failed_login_attempts = 0
                self.locked_until = None
                return True
            self.failed_login_attempts = locked_user.failed_login_attempts
            self.locked_until = locked_user.locked_until
            return False

    def register_failed_login(self):
        """Atomare Erfassung eines Fehlversuchs mit Zeilensperre.
        Erhöht den Zähler und sperrt das Konto für 15 Minuten ab dem 5. Fehlversuch.
        Gibt True zurück, wenn das Konto gesperrt ist/wurde.
        """
        from datetime import timedelta
        from django.db import transaction
        from django.utils import timezone

        if not self.pk:
            return False

        with transaction.atomic():
            locked_user = type(self).objects.select_for_update(no_key=True).get(pk=self.pk)
            now = timezone.now()

            # Wenn bereits gesperrt und Sperrzeit noch aktiv
            if locked_user.locked_until and now < locked_user.locked_until:
                self.failed_login_attempts = locked_user.failed_login_attempts
                self.locked_until = locked_user.locked_until
                return True

            # Wenn vorherige Sperre bereits abgelaufen ist, Zähler zurücksetzen
            if locked_user.locked_until and now >= locked_user.locked_until:
                locked_user.failed_login_attempts = 0
                locked_user.locked_until = None

            locked_user.failed_login_attempts += 1
            if locked_user.failed_login_attempts >= 5:
                locked_user.locked_until = now + timedelta(minutes=15)

            locked_user.save(update_fields=['failed_login_attempts', 'locked_until'])
            self.failed_login_attempts = locked_user.failed_login_attempts
            self.locked_until = locked_user.locked_until
            return bool(locked_user.locked_until and now < locked_user.locked_until)

    def reset_lockout(self):
        """Setzt Fehlversuchszähler und Sperre atomar mit Zeilensperre zurück."""
        from django.db import transaction

        if not self.pk:
            self.failed_login_attempts = 0
            self.locked_until = None
            return

        with transaction.atomic():
            locked_user = type(self).objects.select_for_update(no_key=True).get(pk=self.pk)
            if locked_user.failed_login_attempts > 0 or locked_user.locked_until is not None:
                locked_user.failed_login_attempts = 0
                locked_user.locked_until = None
                locked_user.save(update_fields=['failed_login_attempts', 'locked_until'])
            self.failed_login_attempts = 0
            self.locked_until = None


class UserBan(models.Model):
    user = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL, related_name='orga_bans')
    reason = models.TextField(max_length=1000, verbose_name='Interne Begründung')
    created_at = models.DateTimeField(auto_now_add=True)
    created_by = models.ForeignKey(User, null=True, on_delete=models.SET_NULL, related_name='+')
    was_active = models.BooleanField(default=False)
    revoked_at = models.DateTimeField(null=True, blank=True)
    revoked_by = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL, related_name='+')
    revoke_reason = models.TextField(max_length=1000, blank=True)

    class Meta:
        verbose_name = 'Orga-Sperre'
        verbose_name_plural = 'Orga-Sperren'
        ordering = ('-created_at', '-pk')
        permissions = [('manage_user_bans', 'Benutzer global sperren und Sperren aufheben')]
        constraints = [models.UniqueConstraint(fields=['user'], condition=models.Q(revoked_at__isnull=True, user__isnull=False), name='one_active_orga_ban_per_user')]

    def __str__(self):
        return f'Sperre #{self.pk}'

    @property
    def is_active(self):
        return self.revoked_at is None


class BannedEmail(models.Model):
    ban = models.ForeignKey(UserBan, on_delete=models.CASCADE, related_name='email_identities')
    fingerprint = models.CharField(max_length=64)
    key_id = models.CharField(max_length=64)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['ban', 'fingerprint'], name='unique_email_identity_per_ban')]


class UserBanLog(models.Model):
    ban = models.ForeignKey(UserBan, on_delete=models.PROTECT, related_name='logs')
    actor = models.ForeignKey(User, null=True, on_delete=models.SET_NULL, related_name='+')
    action = models.CharField(max_length=12, choices=[('BAN', 'Sperren'), ('UNBAN', 'Aufheben'), ('ADD_EMAIL', 'Adresse ergänzen')])
    reason = models.TextField(max_length=1000)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ('-created_at', '-pk')


class EmailVerificationCode(models.Model):
    """Modell für den 6-stelligen Double Opt-In Verifizierungscode"""

    user = models.ForeignKey(
        User, on_delete=models.CASCADE, related_name='verification_codes'
    )
    code = models.CharField(max_length=6, verbose_name="6-stelliger Code")
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField(verbose_name="Ablaufdatum")
    is_used = models.BooleanField(default=False, verbose_name="Verwendet")
    failed_attempts = models.PositiveSmallIntegerField(
        default=0, verbose_name="Fehlgeschlagene Versuche"
    )
    new_email = models.EmailField(
        blank=True,
        null=True,
        verbose_name="Neue E-Mail-Adresse",
        help_text="Wird bei E-Mail-Änderungen im Profil gesetzt. Bleibt bei Erstregistrierung leer.",
    )

    class Meta:
        ordering = ['-created_at']
        verbose_name = "E-Mail Verifizierungscode"
        verbose_name_plural = "E-Mail Verifizierungscodes"

    def __str__(self):
        target = f" (neue E-Mail: {self.new_email})" if self.new_email else ""
        return f"Code {self.code} für {self.user.username}{target} (Gültig bis {self.expires_at.strftime('%H:%M')})"

    COOLDOWN_SECONDS = 60
    MAX_CODES_PER_HOUR = 5

    @classmethod
    def generate_for_user(cls, user, valid_minutes=15, new_email=None, enforce_cooldown=True):
        """Erstellt einen neuen kryptografisch sicheren 6-stelligen Code und invalidiert alte unbenutzte Codes.
        Prüft zentral Cooldown und Stundenlimit, um Mail-Spamming und vorzeitige Code-Invalidierung zu verhindern.
        Atomar mit Zeilensperre auf den Benutzer gegen Race-Conditions bei parallelen Requests geschützt.
        """
        import secrets
        from datetime import timedelta
        from django.db import transaction
        from django.utils import timezone

        now = timezone.now()

        with transaction.atomic():
            locked_user = User.objects.select_for_update(no_key=True).get(pk=user.pk)

            if locked_user.deleted_at or locked_user.is_banned:
                from configuration.translations import get_translation
                raise ValidationError(get_translation('account_delete_verification_blocked'))
            from .moderation import assert_registration_allowed
            from .exceptions import RegistrationBlockedError
            try:
                assert_registration_allowed(new_email or locked_user.email)
            except RegistrationBlockedError as exc:
                raise ValidationError(str(exc)) from exc

            # 1. Zentraler Cooldown-Schutz & Stundenlimit
            if enforce_cooldown:
                scope_query = cls.objects.select_for_update().filter(user=locked_user)
                if new_email:
                    scope_query = scope_query.filter(new_email__isnull=False)
                else:
                    scope_query = scope_query.filter(new_email__isnull=True)

                last_code = scope_query.order_by('-created_at').first()
                if last_code:
                    elapsed = (now - last_code.created_at).total_seconds()
                    if elapsed < cls.COOLDOWN_SECONDS:
                        remaining = int(cls.COOLDOWN_SECONDS - elapsed)
                        if remaining <= 0:
                            remaining = 1
                        raise VerificationCodeCooldownError(
                            f"Bitte warte noch {remaining} Sekunde(n), bevor du einen neuen Code anforderst.",
                            retry_after=remaining,
                        )

                one_hour_ago = now - timedelta(hours=1)
                recent_count = scope_query.filter(created_at__gte=one_hour_ago).count()
                if recent_count >= cls.MAX_CODES_PER_HOUR:
                    raise VerificationCodeLimitError(
                        "Du hast das Limit für Bestätigungscodes erreicht (maximal 5 pro Stunde). Bitte versuche es später erneut."
                    )

            # 2. Vorherige unbenutzte Codes für diesen Benutzer und diesen Zweck entwerten
            query = cls.objects.filter(user=locked_user, is_used=False)
            if new_email:
                query = query.filter(new_email__isnull=False)
            else:
                query = query.filter(new_email__isnull=True)
            query.update(is_used=True)

            # 3. Neuen Code erzeugen
            secure_code = f"{secrets.randbelow(900000) + 100000:06d}"
            expires_at = now + timedelta(minutes=valid_minutes)
            return cls.objects.create(
                user=locked_user,
                code=secure_code,
                expires_at=expires_at,
                new_email=new_email,
            )

    def is_valid(self):
        from django.utils import timezone
        return not self.is_used and self.failed_attempts < 5 and timezone.now() < self.expires_at

    def register_failed_attempt(self):
        """Erhöht den Fehlversuchszähler atomar mit Zeilensperre.
        Sperrt den Code nach 5 Fehlversuchen (is_used = True).
        Gibt die Anzahl der verbleibenden Versuche zurück.
        """
        from django.db import transaction

        if not self.pk:
            return 0

        with transaction.atomic():
            locked = type(self).objects.select_for_update().get(pk=self.pk)
            if locked.is_used or locked.failed_attempts >= 5:
                self.failed_attempts = locked.failed_attempts
                self.is_used = True
                return 0

            locked.failed_attempts += 1
            if locked.failed_attempts >= 5:
                locked.is_used = True
            locked.save(update_fields=['failed_attempts', 'is_used'])
            self.failed_attempts = locked.failed_attempts
            self.is_used = locked.is_used
            return max(0, 5 - locked.failed_attempts)

    @classmethod
    def verify_and_consume(cls, user, code_input, is_email_change=False):
        """Prüft und verbraucht einen Verifizierungscode atomar mit Zeilensperre.
        Schützt vor Race-Conditions bei parallelen Brute-Force-Versuchen und Mehrfachverbrauch.

        Rückgabe:
            (status, code_obj, remaining_attempts)
            status:
              - 'success': Code ist gültig, übereinstimmend und wurde verbraucht (sowie Benutzer aktiviert bzw. E-Mail geändert).
              - 'email_taken': Code korrekt, aber neue E-Mail ist inzwischen anderweitig vergeben.
              - 'wrong_code': Code war falsch, Fehlversuchszähler atomar erhöht.
              - 'locked': Code wurde durch 5 Fehlversuche gesperrt.
              - 'invalid_or_expired': Kein aktiver Code vorhanden oder abgelaufen/bereits verbraucht.
        """
        import re
        import secrets
        from django.db import transaction

        code_input = (code_input or "").strip()
        if not code_input:
            return ('invalid_or_expired', None, 0)

        # Prüfe, ob Eingabe exakt 6 ASCII-Ziffern entspricht
        is_valid_format = bool(code_input.isascii() and re.fullmatch(r'^[0-9]{6}$', code_input))

        with transaction.atomic():
            from .moderation import lock_email, assert_registration_allowed
            from .exceptions import RegistrationBlockedError
            target = cls.objects.filter(user_id=user.pk, is_used=False,
                new_email__isnull=not is_email_change).order_by('-created_at').values_list('new_email', flat=True).first()
            address = target if is_email_change else User.objects.values_list('email', flat=True).get(pk=user.pk)
            lock_email(address)
            # Gleiche Sperrreihenfolge wie Account-Löschung und Code-Erzeugung.
            locked_user = User.objects.select_for_update(no_key=True).get(pk=user.pk)
            if locked_user.deleted_at or locked_user.is_banned:
                return ('invalid_or_expired', None, 0)
            try:
                assert_registration_allowed(address)
            except RegistrationBlockedError:
                return ('invalid_or_expired', None, 0)
            query = cls.objects.select_for_update().filter(user=user, is_used=False)
            if is_email_change:
                query = query.filter(new_email__isnull=False)
            else:
                query = query.filter(new_email__isnull=True)

            code_obj = query.order_by('-created_at').first()
            if not code_obj or not code_obj.is_valid():
                return ('invalid_or_expired', code_obj, 0)
            if (code_obj.new_email if is_email_change else locked_user.email) != address:
                return ('invalid_or_expired', None, 0)

            if is_valid_format and secrets.compare_digest(code_obj.code, code_input):
                if is_email_change:
                    # Prüfen, ob die neue Adresse inzwischen anderweitig vergeben wurde
                    if User.objects.filter(email__iexact=code_obj.new_email).exclude(pk=user.pk).exists():
                        return ('email_taken', code_obj, 0)
                    # Neue E-Mail auf User übertragen und Code verbrauchen
                    locked_user.email = code_obj.new_email
                    locked_user.save(update_fields=['email'])
                    # Andere Sitzungen enden; die bestätigende Sitzung erneuert die View.
                    # save() schützt session_version, daher per update().
                    User.objects.filter(pk=user.pk).update(
                        email_verified=True, session_version=models.F('session_version') + 1)
                    user.email = locked_user.email
                    user.session_version = User.objects.values_list('session_version', flat=True).get(pk=user.pk)
                else:
                    # Benutzer aktivieren und Code verbrauchen
                    locked_user.is_active = True
                    locked_user.save(update_fields=['is_active'])
                    User.objects.filter(pk=user.pk).update(email_verified=True)
                    user.is_active = True

                code_obj.is_used = True
                code_obj.save(update_fields=['is_used'])
                return ('success', code_obj, 0)
            else:
                code_obj.failed_attempts += 1
                if code_obj.failed_attempts >= 5:
                    code_obj.is_used = True
                code_obj.save(update_fields=['failed_attempts', 'is_used'])
                remaining = max(0, 5 - code_obj.failed_attempts)
                status = 'locked' if code_obj.failed_attempts >= 5 else 'wrong_code'
                return (status, code_obj, remaining)


# Unterordner im privaten Speicher; Backups lassen ihn bewusst aus.
GUEST_PHOTO_DIR = 'guest_photos'


def guest_photo_path(instance, filename):
    return f'{GUEST_PHOTO_DIR}/{uuid.uuid4().hex}.jpg'


class GuestPhoto(models.Model):
    """Gastfoto für den erweiterten Check-in. Liegt nur im privaten Speicher."""

    class Source(models.TextChoices):
        SELF = 'SELF', 'Vom Gast hochgeladen'
        STAFF = 'STAFF', 'Beim Check-in aufgenommen'

    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name='guest_photo', verbose_name='Benutzer')
    image = models.FileField(storage=private_storage, upload_to=guest_photo_path, max_length=200, verbose_name='Foto')
    source = models.CharField(max_length=10, choices=Source.choices, verbose_name='Herkunft')
    uploaded_by = models.ForeignKey(
        User, null=True, blank=True, on_delete=models.SET_NULL, related_name='+', verbose_name='Aufgenommen von',
    )
    captured_at = models.DateTimeField(verbose_name='Aufgenommen am')
    notice_confirmed_at = models.DateTimeField(
        null=True, blank=True, verbose_name='Hinweis bestätigt am',
        help_text='Zeitpunkt, zu dem der Gast den Hinweis zur Verwendung seines Fotos beim Hochladen bestätigt hat.',
    )
    delete_after = models.DateTimeField(db_index=True, verbose_name='Löschen ab')

    class Meta:
        verbose_name = 'Gastfoto'
        verbose_name_plural = 'Gastfotos'

    def __str__(self):
        return f'Gastfoto {self.user_id}'


@receiver(post_delete, sender=GuestPhoto)
def delete_guest_photo_file(sender, instance, **kwargs):
    # Gilt auch für Kaskaden; die Datei verschwindet erst nach erfolgreichem Commit.
    name, storage = instance.image.name, instance.image.storage
    if name:
        transaction.on_commit(lambda: storage.delete(name))
