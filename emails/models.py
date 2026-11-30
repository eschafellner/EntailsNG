from datetime import timedelta
from html.parser import HTMLParser
import logging
from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.utils import timezone
from tinymce.models import HTMLField


logger = logging.getLogger(__name__)


class GeneralEmailSettings(models.Model):
    """Singleton-Modell für Allgemeine E-Mail Einstellungen."""

    class TransportMode(models.TextChoices):
        UNCONFIGURED = 'unconfigured', 'Noch nicht eingerichtet'
        ENV = 'env', 'Vom Server vorgegeben (.env)'
        CUSTOM_SMTP = 'smtp', 'Eigener SMTP-Server'

    transport_mode = models.CharField(
        max_length=20,
        choices=TransportMode.choices,
        default=TransportMode.UNCONFIGURED,
        verbose_name="Versandweg",
        help_text=(
            "Woher die Zugangsdaten für den Mailversand kommen. "
            "'Vom Server vorgegeben' nutzt die Konfiguration aus der .env-Datei."
        ),
    )

    sender_email = models.EmailField(
        blank=True,
        default='',
        verbose_name="Absenderadresse",
        help_text=(
            "Adresse, die Gäste als Absender sehen. Muss zu einer bei deinem "
            "Mailanbieter verifizierten Domain gehören."
        ),
    )
    sender_name = models.CharField(
        max_length=100,
        blank=True,
        default='',
        verbose_name="Absendername",
        help_text="Anzeigename, z. B. 'LAN-Party Orga-Team'.",
    )
    reply_to_email = models.EmailField(
        blank=True,
        default='',
        verbose_name="Antwort E-Mail-Adresse (Reply-To)",
        help_text="Ziel-Adresse, wenn Gäste auf System-E-Mails antworten (z. B. support@verein.de). Leer lassen = Absender-Adresse.",
    )
    domain_name = models.CharField(
        max_length=150,
        blank=True,
        default='',
        verbose_name="E-Mail Versand-Domain",
        help_text="Eure Haupt-Domain für den DNS-Health Check (z. B. lan-party.de).",
    )

    is_enabled = models.BooleanField(
        default=True,
        verbose_name="Gäste erhalten E-Mails",
        help_text=(
            "Steuert Registrierungsbestätigung, Tickets und Passwort-Reset. "
            "Ausgeschaltet können sich keine neuen Gäste registrieren, "
            "da die Bestätigungsmail nicht zugestellt wird."
        ),
    )

    is_sandbox = models.BooleanField(
        default=False,
        verbose_name="Sandbox-Modus aktivieren",
        help_text="Im Sandbox-Modus werden ALLE E-Mails an die unten angegebene Weiterleitungsadresse gesendet.",
    )
    sandbox_redirect_email = models.EmailField(
        blank=True,
        default='',
        verbose_name="Sandbox Weiterleitungs-Adresse",
        help_text="Empfängeradresse im Sandbox-Modus (z. B. orga-test@example.com).",
    )

    # Optionales benutzerdefiniertes SMTP-Server-Setup
    smtp_host = models.CharField(
        max_length=200,
        blank=True,
        default='',
        verbose_name="SMTP Host (optional)",
        help_text="Z. B. smtp.mailgun.org oder smtp.gmail.com. Leer lassen für Django-Standard.",
    )
    smtp_port = models.PositiveIntegerField(
        default=587, verbose_name="SMTP Port"
    )
    smtp_username = models.CharField(
        max_length=150, blank=True, default='', verbose_name="SMTP Benutzername"
    )
    smtp_password = models.TextField(
        blank=True,
        default='',
        verbose_name="SMTP Passwort",
        help_text="Wird in der Datenbank verschlüsselt gespeichert.",
    )
    smtp_use_tls = models.BooleanField(
        default=True, verbose_name="TLS Verschlüsselung nutzen"
    )
    smtp_use_ssl = models.BooleanField(
        default=False,
        verbose_name="SSL statt STARTTLS (Port 465)",
        help_text="Für Port 465. Bei Port 587 stattdessen TLS aktivieren.",
    )
    smtp_timeout = models.PositiveIntegerField(
        default=10,
        verbose_name="Zeitlimit in Sekunden",
        help_text="Abbruch, wenn der Mailserver nicht antwortet. Empfohlen: 10.",
    )

    # Statusfelder für die Admin-Anzeige
    last_test_at = models.DateTimeField(
        null=True, blank=True, verbose_name="Letzter Verbindungstest",
    )
    last_test_ok = models.BooleanField(
        null=True, blank=True, verbose_name="Letzter Test erfolgreich",
    )
    last_test_message = models.TextField(
        blank=True, default='', verbose_name="Ergebnis des letzten Tests",
    )
    last_send_error_at = models.DateTimeField(
        null=True, blank=True, verbose_name="Letzter Versandfehler",
    )
    last_send_error = models.TextField(
        blank=True, default='', verbose_name="Fehlermeldung",
    )
    credentials_broken = models.BooleanField(
        default=False,
        verbose_name="Passwort nicht entschlüsselbar",
        help_text=(
            "Wird gesetzt, wenn das gespeicherte SMTP-Passwort nicht gelesen "
            "werden kann — meist nach Änderung von FIELD_ENCRYPTION_KEY."
        ),
    )

    class Meta:
        verbose_name = "Allgemeine E-Mail Einstellung"
        verbose_name_plural = "Allgemeine E-Mail Einstellungen"

    def __str__(self):
        if self.transport_mode == self.TransportMode.UNCONFIGURED:
            return "Allgemeine E-Mail Einstellungen: Noch nicht eingerichtet"
        status = "Aktiv" if self.is_enabled else "Inaktiv"
        sandbox = " (SANDBOX MODUS)" if self.is_sandbox else ""
        return f"Allgemeine E-Mail Einstellungen: {status}{sandbox}"

    def clean(self):
        errors = {}

        if self.smtp_use_tls and self.smtp_use_ssl:
            errors['smtp_use_ssl'] = (
                "TLS und SSL schließen sich aus. Port 587 nutzt TLS, Port 465 nutzt SSL."
            )

        if self.transport_mode == self.TransportMode.CUSTOM_SMTP and not self.smtp_host:
            errors['smtp_host'] = "Für einen eigenen SMTP-Server ist die Serveradresse nötig."

        if self.is_sandbox and not self.sandbox_redirect_email:
            errors['sandbox_redirect_email'] = (
                "Im Testmodus braucht das System eine Adresse, an die alle Mails gehen."
            )

        if self.is_enabled:
            if self.transport_mode == self.TransportMode.UNCONFIGURED:
                errors['transport_mode'] = (
                    "Wähle einen Versandweg, bevor du den E-Mail-Versand einschaltest."
                )
            if not self.sender_email:
                errors['sender_email'] = (
                    "Ohne Absenderadresse lehnen Mailanbieter den Versand ab."
                )

        if errors:
            raise ValidationError(errors)

    @property
    def is_operational(self) -> bool:
        """True, wenn eine Konfiguration vorliegt, die Versand grundsätzlich erlaubt."""
        broken_creds = (
            self.credentials_broken
            if self.transport_mode == self.TransportMode.CUSTOM_SMTP
            else False
        )
        return bool(
            self.is_enabled
            and self.transport_mode != self.TransportMode.UNCONFIGURED
            and self.sender_email
            and not broken_creds
        )

    @property
    def blocking_reason(self) -> str | None:
        """Klartext-Grund, warum aktuell nichts versendet wird. None = alles in Ordnung."""
        if self.transport_mode == self.TransportMode.UNCONFIGURED:
            return "Der Versandweg ist noch nicht eingerichtet."
        if not self.is_enabled:
            return "Der E-Mail-Versand ist ausgeschaltet. Gäste können sich nicht registrieren."
        if not self.sender_email:
            return "Es ist keine Absenderadresse hinterlegt."
        if self.transport_mode == self.TransportMode.CUSTOM_SMTP and self.credentials_broken:
            return "Das gespeicherte SMTP-Passwort kann nicht gelesen werden. Bitte neu eingeben."
        if self.is_sandbox:
            return f"Testmodus aktiv: alle Mails gehen an {self.sandbox_redirect_email}."
        return None

    def get_smtp_password(self) -> str:
        """
        Gibt das entschlüsselte SMTP-Passwort zurück.

        Setzt bei Lesefehler credentials_broken=True, damit das Admin einen
        klaren Hinweis anzeigen kann, und wirft weiter.
        """
        from .crypto import SecretUnreadable, decrypt_secret
        try:
            password = decrypt_secret(self.smtp_password)
        except SecretUnreadable:
            if not self.credentials_broken:
                type(self).objects.filter(pk=self.pk).update(credentials_broken=True)
                self.credentials_broken = True
            raise
        if self.credentials_broken:
            type(self).objects.filter(pk=self.pk).update(credentials_broken=False)
            self.credentials_broken = False
        return password

    def set_smtp_password(self, raw_password: str) -> None:
        """Verschlüsselt und setzt das SMTP-Passwort. Einziger legitimer Schreibweg."""
        from .crypto import encrypt_secret
        self.smtp_password = encrypt_secret(raw_password) if raw_password else ''
        self.credentials_broken = False

    def save(self, *args, **kwargs):
        # Erzwinge Singleton (nur 1 Datensatz)
        self.pk = 1
        # Schutz vor Klartext-Passwörtern bei direkter Zuweisung
        if self.smtp_password and not self.smtp_password.startswith('gAAAAA'):
            from .crypto import encrypt_secret
            logger.warning(
                "smtp_password wurde im Klartext zugewiesen. "
                "Bitte set_smtp_password() verwenden."
            )
            self.smtp_password = encrypt_secret(self.smtp_password)
        super().save(*args, **kwargs)

    @classmethod
    def load(cls):
        obj, created = cls.objects.get_or_create(pk=1)
        return obj


# Platzhalter, die ein Zugangsgeheimnis tragen, je Vorlage. Diese Vorlagen dürfen nur
# Superuser bearbeiten; die Geheimnisse dürfen nur als Linkziel oder Text erscheinen.
SECRET_PLACEHOLDERS = {
    'password_reset': frozenset({'reset_link'}),
    'email_verification': frozenset({'code'}),
    'email_change_verification': frozenset({'code'}),
}
# Platzhalter, die nie im Betreff erscheinen dürfen. Der Betreff ist in Listen, Suchen und
# Benachrichtigungen sichtbar; ein Reset-Link gehört dort nicht hin.
SUBJECT_FORBIDDEN_PLACEHOLDERS = frozenset({'reset_link'})

# Elemente, deren Inhalt kein sichtbarer Text ist (Skripte, Stile, Formularwerte ...).
# Formularelemente zählen dazu, weil ihr Inhalt an fremde Adressen übermittelt werden kann.
_RAW_TEXT_TAGS = frozenset({
    'script', 'style', 'title', 'textarea', 'noscript', 'template', 'xmp',
    'iframe', 'noembed', 'noframes', 'object', 'svg', 'math',
    'form', 'select', 'option', 'datalist', 'button',
})
# Attribute, die ein Link mit Geheimnis-Platzhalter haben darf (z. B. kein ping).
_SECRET_LINK_ATTRS = frozenset({'href', 'style', 'class', 'id', 'title', 'target', 'rel'})


class _SecretPlaceholderAudit(HTMLParser):
    """Zählt Geheimnis-Platzhalter an erlaubten Stellen: als <a href="{x}"> oder als Text."""

    def __init__(self, tokens):
        # Ohne convert_charrefs bleibt ein kodiertes &lt; vom echten, ungeparsten '<' unterscheidbar.
        super().__init__(convert_charrefs=False)
        self.tokens = tokens
        self.allowed = dict.fromkeys(tokens, 0)
        self.raw_stack = []
        self.broken = False

    def _start(self, tag, attrs, push):
        plain_link = tag == 'a' and all(name in _SECRET_LINK_ATTRS for name, _ in attrs)
        for name, value in attrs:
            for token in self.tokens:
                if plain_link and name == 'href' and (value or '').strip() == token:
                    self.allowed[token] += 1
        if push and tag in _RAW_TEXT_TAGS:
            self.raw_stack.append(tag)

    def handle_starttag(self, tag, attrs):
        self._start(tag, attrs, push=True)

    def handle_startendtag(self, tag, attrs):
        self._start(tag, attrs, push=False)

    def handle_endtag(self, tag):
        if tag in self.raw_stack:
            while self.raw_stack and self.raw_stack.pop() != tag:
                pass

    def handle_data(self, data):
        # Ein '<' im Text bedeutet unvollständiges Markup, das Mailprogramme anders lesen können.
        # Danach wird nichts mehr als sicherer Text gezählt.
        self.broken = self.broken or '<' in data
        if self.raw_stack or self.broken:
            return
        for token in self.tokens:
            self.allowed[token] += data.count(token)


def unsafe_secret_placeholders(html, placeholders):
    """Liefert die Platzhalter, die im HTML außerhalb von <a href="{x}"> oder sichtbarem Text stehen.

    Alles, was der Parser nicht eindeutig als erlaubte Stelle erkennt (Attribute wie src/style,
    Links mit Zusatztext, Kommentare, unvollständiges Markup), gilt als unsicher.
    """
    tokens = {'{%s}' % name for name in placeholders}
    if not html or not tokens:
        return []
    audit = _SecretPlaceholderAudit(tokens)
    audit.feed(html)
    audit.close()
    return sorted(token for token in tokens if html.count(token) > audit.allowed[token])


class EmailTemplate(models.Model):
    """Modell für einzelne E-Mail Templates (Zahlungsbestätigung etc.)"""

    key = models.CharField(
        max_length=50,
        unique=True,
        verbose_name="Template Schlüssel",
        help_text="Eindeutiger System-Key (z. B. payment_confirmation)",
    )
    name = models.CharField(
        max_length=100,
        verbose_name="Name der Vorlage",
        help_text="Name für die Anzeige im Backend",
    )
    subject = models.CharField(
        max_length=200,
        verbose_name="Betreffzeile",
        help_text="Unterstützt Platzhalter wie {username}, {event_title} etc.",
    )
    content = HTMLField(
        verbose_name="E-Mail Inhalt (HTML)",
        help_text="Formatierbarer HTML-Inhalt mit Platzhaltern",
    )
    is_active = models.BooleanField(
        default=True,
        verbose_name="Aktiv",
        help_text="Deaktivierte Vorlagen werden beim Triggern ignoriert.",
    )
    placeholder_info = models.TextField(
        blank=True,
        verbose_name="Verfügbare Platzhalter",
        help_text="Beschreibung der Platzhalter für den Editor",
    )

    updated_at = models.DateTimeField(
        auto_now=True, verbose_name="Zuletzt geändert"
    )

    class Meta:
        ordering = ['name']
        verbose_name = "E-Mail Template"
        verbose_name_plural = "E-Mail Templates"

    def __str__(self):
        status = "Aktiv" if self.is_active else "Inaktiv"
        return f"{self.name} ({self.key}) - {status}"

    @property
    def is_sensitive(self):
        return self.key in SENSITIVE_TEMPLATE_KEYS

    def clean(self):
        super().clean()
        errors = {}
        in_subject = sorted('{%s}' % name for name in SUBJECT_FORBIDDEN_PLACEHOLDERS
                            if '{%s}' % name in (self.subject or ''))
        if in_subject:
            errors['subject'] = (
                f"Der Betreff darf {', '.join(in_subject)} nicht enthalten. "
                "Zugangslinks gehören nur in den Inhalt der E-Mail."
            )
        unsafe = unsafe_secret_placeholders(self.content, SECRET_PLACEHOLDERS.get(self.key, ()))
        if unsafe:
            errors['content'] = (
                f"{', '.join(unsafe)} darf nur als Linkziel (<a href=\"{unsafe[0]}\">) oder als sichtbarer Text "
                "stehen, nicht in Bildquellen, Stilangaben, fremden Links oder Kommentaren."
            )
        if errors:
            raise ValidationError(errors)


# Vorlagen, deren Inhalt ein Zugangsgeheimnis enthält (z. B. Passwort-Reset-Link).
# Betreff und Inhalt werden im Admin nicht angezeigt und nach Versand, Ablauf oder endgültigem
# Fehlschlag geleert. Nur Superuser dürfen diese Vorlagen ändern.
SENSITIVE_TEMPLATE_KEYS = frozenset(SECRET_PLACEHOLDERS)


class OutgoingEmail(models.Model):
    """
    Persistente Versandwarteschlange (Transactional Outbox) für ausgehende System-E-Mails.
    Garantiert Transaktionssicherheit, Entkopplung vom Web-Request und automatische
    Wiederholungen bei temporären SMTP-Ausfällen.
    """

    class Status(models.TextChoices):
        PENDING = 'PENDING', 'Ausstehend'
        PROCESSING = 'PROCESSING', 'Wird gesendet'
        SENT = 'SENT', 'Erfolgreich gesendet'
        FAILED = 'FAILED', 'Fehlgeschlagen'
        EXPIRED = 'EXPIRED', 'Abgelaufen'

    template_key = models.CharField(
        max_length=50,
        verbose_name="Template Schlüssel",
        help_text="Zugehöriger E-Mail-Template-Key (z. B. email_verification)",
    )
    recipient_email = models.EmailField(
        verbose_name="Empfängeradresse",
        help_text="Zieladresse der Nachricht",
    )
    reply_to_email = models.EmailField(
        blank=True, default='', db_index=True, verbose_name='Antwortadresse',
        help_text='Individuelles Reply-To; leer verwendet die allgemeine E-Mail-Konfiguration.',
    )
    submitted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, editable=False,
        on_delete=models.SET_NULL, related_name='submitted_emails',
        verbose_name='Anfragender Benutzer',
    )
    contact_submission_id = models.UUIDField(
        null=True, blank=True, editable=False, db_index=True, verbose_name='Kontaktanfrage-ID',
    )
    contact_ip_hash = models.CharField(
        max_length=64, blank=True, default='', editable=False, db_index=True,
        verbose_name='Kontakt-IP-Kennung',
    )
    subject = models.CharField(
        max_length=255,
        verbose_name="Betreffzeile",
    )
    body_text = models.TextField(
        verbose_name="Textinhalt",
        help_text="Reiner Textinhalt der Nachricht",
    )
    body_html = models.TextField(
        verbose_name="HTML-Inhalt",
        help_text="HTML-formatierter Inhalt der Nachricht",
    )
    inline_qr_payload = models.TextField(
        blank=True,
        verbose_name="Inline-QR-Inhalt",
        help_text="Optional: Text, aus dem beim Versand ein eingebettetes QR-Bild (cid:payment_qr) erzeugt wird.",
    )
    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.PENDING,
        db_index=True,
        verbose_name="Versandstatus",
    )
    attempts = models.PositiveIntegerField(
        default=0,
        verbose_name="Bisherige Sendeversuche",
    )
    max_attempts = models.PositiveIntegerField(
        default=5,
        verbose_name="Max. Sendeversuche",
    )
    last_error = models.TextField(
        blank=True,
        default='',
        verbose_name="Letzte Fehlermeldung",
    )
    scheduled_at = models.DateTimeField(
        default=timezone.now,
        db_index=True,
        verbose_name="Geplanter Versandzeitpunkt",
        help_text="Zeitpunkt, ab dem die E-Mail zur Verarbeitung ansteht (für Backoff-Wiederholungen).",
    )
    expires_at = models.DateTimeField(
        null=True,
        blank=True,
        db_index=True,
        verbose_name="Gültig bis",
        help_text="Optionales Ablaufdatum für zeitkritische Nachrichten (z. B. Verifizierungscodes).",
    )
    worker_id = models.CharField(
        max_length=64,
        blank=True,
        default='',
        db_index=True,
        verbose_name="Worker-Kennung",
        help_text="Eindeutige ID des verarbeitenden Worker-Prozesses.",
    )
    lease_expires_at = models.DateTimeField(
        null=True,
        blank=True,
        db_index=True,
        verbose_name="Lease läuft ab um",
        help_text="Zeitpunkt, bis zu dem der Worker die exklusive Sperre besitzt.",
    )
    sent_at = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name="Erfolgreich gesendet am",
    )
    created_at = models.DateTimeField(
        auto_now_add=True,
        db_index=True,
        verbose_name="Erstellt am",
    )
    updated_at = models.DateTimeField(
        auto_now=True,
        db_index=True,
        verbose_name="Zuletzt geändert",
    )

    class Meta:
        ordering = ['scheduled_at', 'created_at']
        verbose_name = "Ausgehende E-Mail"
        verbose_name_plural = "Ausgehende E-Mails"
        indexes = [
            models.Index(fields=['status', 'scheduled_at'], name='email_queue_status_sched_idx'),
            models.Index(fields=['status', 'updated_at'], name='email_queue_status_upd_idx'),
            models.Index(fields=['status', 'lease_expires_at'], name='email_queue_status_lease_idx'),
        ]
        constraints = [models.UniqueConstraint(
            fields=['contact_submission_id', 'recipient_email'], name='unique_contact_email_recipient',
        )]

    def __str__(self):
        return f"[{self.get_status_display()}] {self.template_key} an {self.recipient_email} (#{self.pk})"

    def _owned_queryset(self, worker_id=None):
        worker = self.worker_id if worker_id is None else worker_id
        if not worker:
            return OutgoingEmail.objects.none()
        return OutgoingEmail.objects.filter(pk=self.pk, status=self.Status.PROCESSING,
                                            worker_id=worker, sent_at__isnull=True)

    @property
    def has_sensitive_content(self):
        return self.template_key in SENSITIVE_TEMPLATE_KEYS

    def _cleared_content(self):
        return {'subject': '', 'body_text': '', 'body_html': ''} if self.has_sensitive_content else {}

    def _worker_update(self, values, worker_id=None):
        rows = self._owned_queryset(worker_id).update(**values)
        if rows:
            for key, value in values.items():
                setattr(self, key, value)
        return bool(rows)

    def mark_processing(self, worker_id='', lease_seconds=300):
        import uuid
        now = timezone.now()
        values = {'status': self.Status.PROCESSING, 'worker_id': worker_id or uuid.uuid4().hex,
                  'lease_expires_at': now + timedelta(seconds=lease_seconds), 'updated_at': now}
        rows = OutgoingEmail.objects.filter(pk=self.pk, status=self.Status.PENDING, sent_at__isnull=True).update(**values)
        if rows:
            for key, value in values.items():
                setattr(self, key, value)
        return bool(rows)

    def renew_lease(self, *, worker_id, lease_seconds):
        now = timezone.now()
        expiry = now + timedelta(seconds=lease_seconds)
        rows = self._owned_queryset(worker_id).filter(lease_expires_at__gt=now).update(
            lease_expires_at=expiry, updated_at=now)
        if rows:
            self.lease_expires_at, self.updated_at = expiry, now
        return bool(rows)

    def mark_sent(self, worker_id=None):
        now = timezone.now()
        return self._worker_update({'status': self.Status.SENT, 'sent_at': now, 'last_error': '',
                                    'worker_id': '', 'lease_expires_at': None, 'updated_at': now,
                                    **self._cleared_content()}, worker_id)

    def mark_expired(self, reason="Nachricht vor Versand abgelaufen.", *, worker_id=None):
        return self._worker_update({'status': self.Status.EXPIRED, 'last_error': reason[:2000],
                                    'worker_id': '', 'lease_expires_at': None, 'updated_at': timezone.now(),
                                    **self._cleared_content()}, worker_id)

    def mark_paused(self, reason="E-Mail-Versand ist vorübergehend deaktiviert.", delay_seconds=30, *, worker_id=None):
        now = timezone.now()
        return self._worker_update({'status': self.Status.PENDING, 'last_error': reason[:2000],
                                    'scheduled_at': now + timedelta(seconds=delay_seconds), 'worker_id': '',
                                    'lease_expires_at': None, 'updated_at': now}, worker_id)

    def mark_failed_attempt(self, error_message: str, is_pause: bool = False, *, worker_id=None):
        if is_pause:
            return self.mark_paused(error_message, worker_id=worker_id)
        now = timezone.now()
        attempts = self.attempts + 1
        status = self.Status.FAILED if attempts >= self.max_attempts else self.Status.PENDING
        scheduled = self.scheduled_at if status == self.Status.FAILED else now + timedelta(seconds=60 * (2 ** (attempts - 1)))
        cleared = self._cleared_content() if status == self.Status.FAILED else {}
        return self._worker_update({'attempts': attempts, 'last_error': error_message[:2000], 'status': status,
                                    'scheduled_at': scheduled, 'worker_id': '', 'lease_expires_at': None,
                                    'updated_at': now, **cleared}, worker_id)

    def mark_stale_recovered(self, timeout_seconds: int):
        """Atomares Zurücksetzen auf PENDING oder FAILED, nur wenn noch PROCESSING und ungesendet."""
        now = timezone.now()
        new_attempts = self.attempts + 1
        err = f"Timeout nach {timeout_seconds}s im Status PROCESSING (Worker abgebrochen/stale)."
        if new_attempts >= self.max_attempts:
            new_status = self.Status.FAILED
            new_scheduled = self.scheduled_at
        else:
            new_status = self.Status.PENDING
            new_scheduled = now
        cleared = self._cleared_content() if new_status == self.Status.FAILED else {}

        rows = OutgoingEmail.objects.filter(
            pk=self.pk,
            status=self.Status.PROCESSING,
            sent_at__isnull=True,
            worker_id=self.worker_id,
            lease_expires_at=self.lease_expires_at,
            updated_at=self.updated_at,
            attempts=self.attempts,
        ).filter(
            models.Q(lease_expires_at__lte=now) |
            models.Q(lease_expires_at__isnull=True, updated_at__lte=now - timedelta(seconds=timeout_seconds))
        ).update(
            attempts=new_attempts,
            last_error=err,
            status=new_status,
            scheduled_at=new_scheduled,
            worker_id='',
            lease_expires_at=None,
            updated_at=now,
            **cleared,
        )
        if rows:
            for key, value in cleared.items():
                setattr(self, key, value)
            self.attempts = new_attempts
            self.last_error = err
            self.status = new_status
            self.scheduled_at = new_scheduled
            self.worker_id = ''
            self.lease_expires_at = None
            self.updated_at = now
        return bool(rows)

    def reset_for_retry(self, reset_attempts: bool = True):
        """Retry only a still retryable, unsent snapshot; never revoke a worker lease."""
        if self.has_sensitive_content and self.status != self.Status.PENDING:
            # Inhalt wurde bereits geleert; der Empfänger fordert einen neuen Link an.
            return False
        now = timezone.now()
        values = {'status': self.Status.PENDING, 'scheduled_at': now, 'worker_id': '',
                  'lease_expires_at': None, 'updated_at': now}
        if reset_attempts:
            values['attempts'] = 0
        rows = OutgoingEmail.objects.filter(pk=self.pk, status=self.status, sent_at__isnull=True,
            status__in=[self.Status.PENDING, self.Status.FAILED, self.Status.EXPIRED]).update(**values)
        if rows:
            for key, value in values.items():
                setattr(self, key, value)
        return bool(rows)
