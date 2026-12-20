from decimal import Decimal
import logging
import secrets
import uuid
from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models, transaction
from django.utils import timezone
from django.utils.text import slugify

from configuration.cache import (
    invalidate_active_event_cache,
    get_request_cache,
    safe_cache_get,
    safe_cache_set,
    safe_cache_delete,
)
from emails.services import send_system_email

logger = logging.getLogger(__name__)


def generate_short_code(length=8):
    """
    Generiert einen 8-stelligen unerratbaren, verwechslungsfreien Ticket-Kurzcode.
    Alphabet schließt 0/O und 1/I/L aus, um Lesefehler am Einlass zu verhindern.
    """
    alphabet = '23456789ABCDEFGHJKLMNPQRSTUVWXYZ'
    return ''.join(secrets.choice(alphabet) for _ in range(length))


class EventManager(models.Manager):
    def get_active(self):
        """
        Liefert die aktuell aktive Hauptveranstaltung oder None.
        Nutzt zweistufiges Caching:
        1. Request-Level: Wiederverwendung im selben HTTP-Request (0 redundante SQL-Queries).
        2. Shared Cache: Redis-Zwischenspeicherung mit Graceful Database Fallback und
           automatischer Invalidierung bei Event-Änderungen.
        """
        # 1. Request-Level Cache prüfen
        req_cache = get_request_cache()
        if req_cache is not None and 'active_event' in req_cache:
            return req_cache['active_event']

        # 2. Shared Cache (Redis) prüfen
        cached_id = safe_cache_get('active_main_event_id')
        event = None

        if cached_id is not None:
            if cached_id == 0:
                event = None
            else:
                event = self.filter(id=cached_id, is_active=True).first()
                if not event:
                    safe_cache_delete('active_main_event_id')
                    cached_id = None

        if cached_id is None:
            event = self.filter(is_active=True).first()
            new_cached_id = event.id if event else 0
            safe_cache_set('active_main_event_id', new_cached_id, timeout=300)

        # 3. Im Request-Cache für Folgeaufrufe desselben Requests ablegen
        if req_cache is not None:
            req_cache['active_event'] = event

        return event



# 1. ZUERST DAS EVENT-MODELL DEFINIEREN:
class Event(models.Model):
    class Status(models.TextChoices):
        DRAFT = 'DRAFT', 'Entwurf'
        REGISTRATION_OPEN = 'OPEN', 'Anmeldung geöffnet'
        RUNNING = 'RUNNING', 'Läuft aktuell'
        FINISHED = 'FINISHED', 'Beendet'
        CANCELLED = 'CANCELLED', 'Abgesagt'

    title = models.CharField(max_length=100, verbose_name="Titel")
    slug = models.SlugField(max_length=100, unique=True, verbose_name="URL-Slug")

    #Das Flag für die aktuell aktive Veranstaltung
    is_active = models.BooleanField(
        default=False,
        verbose_name="Aktive Hauptveranstaltung",
        help_text="Nur EINE Veranstaltung sollte gleichzeitig aktiv sein!"
    )
    description = models.TextField(blank=True, verbose_name="Beschreibung")

    location = models.CharField(max_length=200, blank=True, verbose_name="Veranstaltungsort")
    start_date = models.DateTimeField(verbose_name="Startzeitpunkt")
    end_date = models.DateTimeField(verbose_name="Endzeitpunkt")

    max_guests = models.PositiveIntegerField(default=50, verbose_name="Max. Teilnehmer")

    @property
    def price(self):
        """
        Abgeleiteter Anzeigewert: Liefert den Mindestpreis der aktiven Tickets (Single Source of Truth).
        """
        if hasattr(self, '_initial_price'):
            return self._initial_price
        cheapest = self.ticket_types.filter(is_active=True).order_by('price').first()
        return cheapest.price if cheapest else Decimal('0.00')

    @price.setter
    def price(self, value):
        self._initial_price = Decimal(str(value)) if value is not None else Decimal('0.00')

    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.DRAFT,
        verbose_name="Status"
    )

    allow_unpaid_seat_overwrite = models.BooleanField(
        default=True,
        verbose_name="Sitzplatz-Überschreibung nicht bezahlter Gäste",
        choices=[
            (True, "Ja, Überschreibung nicht bezahlter Gäste möglich"),
            (False, "Nein, Überschreibung nicht bezahlter Gäste möglich"),
        ],
        help_text="Legt fest, ob zahlende Gäste vorgemerkte Plätze unbezahlter Teilnehmer übernehmen dürfen.",
    )

    last_payment_check = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name="Letzter Kontocheck",
        help_text="Zeitpunkt, an dem die Banküberweisungen zuletzt mit den Anmeldungen abgeglichen wurden.",
    )

    created_at = models.DateTimeField(auto_now_add=True, verbose_name="Erstellt am")
    updated_at = models.DateTimeField(auto_now=True, verbose_name="Zuletzt geändert")

    objects = EventManager()

    class Meta:
        verbose_name = "Veranstaltung"
        verbose_name_plural = "Veranstaltungen"
        ordering = ['-start_date']
        permissions = [
            ('can_update_payment_check', 'Kann Zeitpunkt des letzten Kontochecks aktualisieren'),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=['is_active'],
                condition=models.Q(is_active=True),
                name='only_one_active_event',
                violation_error_message="Es kann immer nur genau eine Hauptveranstaltung gleichzeitig aktiv sein."
            ),
            models.CheckConstraint(
                condition=models.Q(end_date__gt=models.F('start_date')),
                name='event_end_date_after_start_date',
                violation_error_message="Das Enddatum muss nach dem Startdatum liegen."
            ),
        ]


    def __str__(self):
        return f"{self.title} ({self.get_status_display()})"

    @property
    def effective_status(self):
        """Berechnet den fachlich korrekten Status basierend auf Zeitstempeln und Admin-Status."""
        now = timezone.now()
        if self.status in (self.Status.CANCELLED, self.Status.DRAFT, self.Status.FINISHED):
            return self.status

        if self.end_date and now > self.end_date:
            return self.Status.FINISHED
        if self.start_date and self.end_date and self.start_date <= now <= self.end_date:
            return self.Status.RUNNING

        return self.status

    # F-025: Teilnahmedaten (Namen, Sitze, Anmelde-/Check-in-Status) sind nur bei
    # veröffentlichten Events öffentlich; Staff sieht sie immer.
    PARTICIPATION_PUBLIC_STATUSES = (Status.REGISTRATION_OPEN, Status.RUNNING)

    @property
    def is_participation_public(self):
        return self.effective_status in self.PARTICIPATION_PUBLIC_STATUSES

    def participation_visible_to(self, user):
        return self.is_participation_public or bool(user and user.is_authenticated and user.is_staff)

    def get_effective_status_display(self):
        """Liefert den lesbaren Text des berechneten effektiven Status."""
        for choice_val, choice_label in self.Status.choices:
            if choice_val == self.effective_status:
                return choice_label
        return self.get_status_display()

    def can_register(self, user=None, *, by_staff=False):
        """
        Zentrale fachliche Prüfung (Single Source of Truth), ob eine Neuanmeldung möglich ist.
        Wird konsistent von Service, Model.clean(), Admin und Views verwendet.
        ``by_staff=True`` (Anmeldung durch die Orga im Admin) gilt auch bei laufender
        Veranstaltung, damit die Abendkasse spontane Gäste aufnehmen kann.
        Rückgabe: Tuple (can_register: bool, reason: str)
        """
        now = timezone.now()
        if not self.is_active:
            return False, f"Die Veranstaltung '{self.title}' ist inaktiv."
        if self.end_date and now > self.end_date:
            return False, "Der Anmeldezeitraum für diese Veranstaltung ist bereits verstrichen."
        allowed = (self.Status.REGISTRATION_OPEN, self.Status.RUNNING) if by_staff else (self.Status.REGISTRATION_OPEN,)
        if self.effective_status not in allowed:
            return False, f"Eine Anmeldung für '{self.title}' ist derzeit nicht möglich (Status: {self.get_effective_status_display()})."
        if self.is_full:
            return False, f"Die maximale Teilnehmerzahl ({self.max_guests}) für '{self.title}' ist bereits erreicht."
        if user and user.is_authenticated:
            if self.registrations.filter(user=user).exclude(payment_status=EventRegistration.PaymentStatus.CANCELLED).exists():
                return False, f"Der Benutzer '{user.username}' ist bereits für diese Veranstaltung angemeldet."
        return True, ""

    @property
    def is_registration_open(self):
        """Prüft, ob Anmeldungen für dieses Event aktuell offen sind."""
        can_reg, _ = self.can_register()
        return can_reg

    @property
    def is_seat_selection_open(self):
        """Zentrale Regel: Gäste und Clan-Admins dürfen Plätze nur bis zum Eventstart wählen.

        Orga-Korrekturen (Admin-Zuweisung/-Freigabe, Sperren) sind davon ausgenommen.
        """
        # Nur das aktive Event (Security-Audit 2026-11, Härtung 36).
        return self.is_active and self.effective_status == self.Status.REGISTRATION_OPEN

    @property
    def is_expired(self):
        """Prüft, ob das Event zeitlich bereits beendet ist."""
        return bool(self.end_date and timezone.now() > self.end_date)



    @property
    def active_registrations_count(self):
        """Liefert die Anzahl der aktiven (nicht stornierten) Anmeldungen."""
        if hasattr(self, 'annotated_active_registrations_count'):
            return self.annotated_active_registrations_count
        return self.registrations.exclude(payment_status=EventRegistration.PaymentStatus.CANCELLED).count()

    @property
    def is_full(self):
        """Prüft, ob die maximale Teilnehmerzahl erreicht ist."""
        if not self.max_guests:
            return False
        from seating.clan_payments import reserved_ticket_count
        return self.active_registrations_count + reserved_ticket_count(self.pk) >= self.max_guests

    def clean(self):
        super().clean()
        if self.start_date and self.end_date and self.end_date <= self.start_date:
            raise ValidationError({'end_date': 'Das Enddatum muss nach dem Startdatum liegen.'})
        if self.is_active and self.status == self.Status.DRAFT:
            raise ValidationError({'is_active': 'Ein Event im Status "Entwurf" kann nicht als aktive Hauptveranstaltung gesetzt werden.'})

    def save(self, *args, **kwargs):
        if not self.slug and self.title:
            base_slug = slugify(self.title) or "event"
            slug = base_slug
            count = 1
            while Event.objects.filter(slug=slug).exclude(pk=self.pk).exists():
                slug = f"{base_slug}-{count}"
                count += 1
            self.slug = slug

        with transaction.atomic():
            if self.is_active:
                active_events = Event.objects.filter(is_active=True)
                if self.pk:
                    active_events = active_events.exclude(pk=self.pk)
                active_events.update(is_active=False)
            super().save(*args, **kwargs)
            invalidate_active_event_cache()

    def delete(self, *args, **kwargs):
        res = super().delete(*args, **kwargs)
        invalidate_active_event_cache()
        return res











# 2. DANACH DAS TICKET-MODELL (greift auf Event zu):
class TicketType(models.Model):
    event = models.ForeignKey(
        Event,
        on_delete=models.CASCADE,
        related_name='ticket_types',
        verbose_name="Veranstaltung"
    )
    name = models.CharField(max_length=50, verbose_name="Kategorie Name")
    price = models.DecimalField(max_digits=6, decimal_places=2, verbose_name="Preis (€)")
    description = models.CharField(max_length=200, blank=True, verbose_name="Hinweis")
    is_active = models.BooleanField(default=True, verbose_name="Aktiv")
    payment_deadline = models.DateField(
        null=True, blank=True, verbose_name="Zahlungsfrist",
        help_text=(
            "Optional: Letzter Tag für den Zahlungseingang (einschließlich). Danach ist die Kategorie "
            "nicht mehr buchbar, und offene kostenpflichtige Anmeldungen werden automatisch storniert."
        ),
    )

    class Meta:
        verbose_name = "Ticket-Kategorie"
        verbose_name_plural = "Ticket-Kategorien"

    def __str__(self):
        return f"{self.event.title} - {self.name} ({self.price} €)"

    @staticmethod
    def deadline_cutoff(today=None):
        """Fristen vor diesem Tag (Europe/Vienna) sind abgelaufen; der Fristtag selbst zählt noch."""
        return today or timezone.localdate()

    @property
    def is_payment_deadline_passed(self):
        return self.payment_deadline is not None and self.payment_deadline < self.deadline_cutoff()

    @property
    def is_bookable(self):
        return self.is_active and not self.is_payment_deadline_passed

    def clean(self):
        super().clean()
        try:
            event = self.event  # im Admin-Inline beim Neuanlegen ungespeichert, aber gesetzt
        except Event.DoesNotExist:
            event = None
        if self.payment_deadline and event and event.end_date:
            if self.payment_deadline > timezone.localdate(event.end_date):
                raise ValidationError({'payment_deadline': "Die Zahlungsfrist darf nicht nach dem Ende der Veranstaltung liegen."})


class CheckInResult(tuple):
    """
    Ergebnisobjekt der Einlassprüfung.
    Rückwärtskompatibel als 2-Tupel (allowed: bool, reason: str) entpackbar,
    bietet aber zusätzlich .allowed, .reason und .code für APIs.
    """
    def __new__(cls, allowed: bool, reason: str = "", code: str = "ok"):
        instance = super().__new__(cls, (allowed, reason))
        instance.allowed = allowed
        instance.reason = reason
        instance.code = code
        return instance


class EventRegistration(models.Model):
    class PaymentStatus(models.TextChoices):
        UNPAID = 'UNPAID', 'Offen'
        PAID = 'PAID', 'Bezahlt'
        CANCELLED = 'CANCELLED', 'Storniert'

    # PROTECT: Anmeldungen sind Zahlungs-/Check-in-Nachweise; Konten werden anonymisiert, nicht gelöscht.
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name='registrations',
        verbose_name="Benutzer",
    )
    event = models.ForeignKey(
        Event,
        on_delete=models.PROTECT,
        related_name='registrations',
        verbose_name="Veranstaltung",
    )
    ticket_type = models.ForeignKey(
        TicketType,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="Gewähltes Ticket",
    )
    booking_price = models.DecimalField(
        max_digits=6,
        decimal_places=2,
        null=True,
        blank=True,
        verbose_name="Vereinbarter Ticketpreis (€)",
        help_text="Der zum Zeitpunkt der Buchung gültige Preis, unbeeinflusst von späteren Preisänderungen.",
    )

    payment_status = models.CharField(
        max_length=20,
        choices=PaymentStatus.choices,
        default=PaymentStatus.UNPAID,
        verbose_name="Bezahlstatus",
    )
    paid_amount = models.DecimalField(
        max_digits=6,
        decimal_places=2,
        default=0.00,
        verbose_name="Tatsächlich bezahlter Betrag (€)",
        help_text="Wird bei Bezahlung automatisch mit dem Ticketpreis initialisiert, falls nicht manuell angegeben.",
    )
    paid_at = models.DateTimeField(
        null=True, blank=True, verbose_name="Bezahlt am"
    )
    cancelled_at = models.DateTimeField(
        null=True, blank=True, verbose_name="Storniert am"
    )


    # -------------------------------------------------------------------------
    # CHECK-IN BEREICH
    # -------------------------------------------------------------------------
    is_checked_in = models.BooleanField(
        default=False,
        verbose_name="Eingecheckt (Vor Ort)",
        help_text="Gibt an, ob der Gast vor Ort eingecheckt hat.",
    )
    checked_in_at = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name="Check-in Zeitpunkt",
    )

    # <-- HIER PASST ES PERFEKT HIN
    checkin_token = models.UUIDField(
        default=uuid.uuid4,
        editable=False,
        unique=True,
        verbose_name="Check-in Secret Token",
        help_text="Eindeutiges Token für den QR-Code Einlass-Scan",
    )
    short_code = models.CharField(
        max_length=12,
        default=generate_short_code,
        unique=True,
        db_index=True,
        editable=False,
        verbose_name="Ticket-Kurzcode",
        help_text="8-stelliger unerratbarer Code für die manuelle Einlass-Eingabe",
    )

    def can_check_in(self, target_event=None, actor=None):
        """
        Zentrale fachliche Prüfung, ob der Gast für das Event eingecheckt werden darf.
        Rückgabe: CheckInResult (entpackbar als: allowed, reason) mit .code
        """
        from django.contrib.auth import get_user_model
        if get_user_model().objects.filter(pk=self.user_id, is_banned=True).exists():
            from configuration.translations import get_translation
            return CheckInResult(False, get_translation('ban_checkin_failed'), code='user_banned')
        if get_user_model().objects.filter(pk=self.user_id, deleted_at__isnull=False).exists():
            from configuration.translations import get_translation
            return CheckInResult(False, get_translation('account_deleted_checkin_blocked'), code='account_deleted')
        if self.payment_status != self.PaymentStatus.PAID:
            return CheckInResult(
                False,
                f"ABGELEHNT: Die Anmeldung von {self.user.username} ist noch NICHT BEZAHLT.",
                code="unpaid"
            )
        # Ein bereits geladenes Registration-Objekt kann einen veralteten Eventstatus
        # enthalten, insbesondere direkt nach einem Abschluss durch die Orga.
        event = Event.objects.get(pk=self.event_id)
        if event.status == Event.Status.CANCELLED:
            return CheckInResult(
                False,
                f"Check-in abgelehnt: Die Veranstaltung '{event.title}' wurde abgesagt.",
                code="event_cancelled"
            )

        active_event = target_event or Event.objects.get_active()
        if active_event and self.event_id != active_event.id:
            return CheckInResult(
                False,
                f"ABGELEHNT: Dieses Ticket gehört zur Veranstaltung '{event.title}' "
                f"und ist für die aktuelle Veranstaltung '{active_event.title}' nicht gültig!",
                code="event_mismatch"
            )
        if event.effective_status == Event.Status.FINISHED:
            from configuration.translations import get_translation
            return CheckInResult(
                False,
                get_translation(
                    'msg_checkin_event_finished',
                    'Check-in abgelehnt: Die Veranstaltung "{event_title}" ist beendet.',
                    event_title=event.title,
                ),
                code="event_finished",
            )
        # Erweiterter Check-in: Ohne hinterlegtes Foto kein Einlass. Bereits
        # eingecheckte Gäste bleiben unberührt (z. B. nach späterer Aktivierung).
        if not self.is_checked_in:
            from configuration.models import GeneralConfiguration
            from users.models import GuestPhoto
            if (GeneralConfiguration.load().extended_checkin_enabled
                    and not GuestPhoto.objects.filter(user_id=self.user_id).exists()):
                from configuration.translations import get_translation
                return CheckInResult(
                    False,
                    get_translation('guest_photo_checkin_required', username=self.user.username),
                    code="photo_required",
                )
        return CheckInResult(True, "", code="ok")

    @transaction.atomic
    def check_in(self, target_event=None, actor=None):
        """
        Zentrale Methode zum Einchecken des Gastes (Single Source of Truth).
        Liefert True nur für einen neu ausgeführten Check-in, False für einen bereits erfolgten.
        Prüft zwingend den Bezahlstatus und die Gültigkeit der Anmeldung vor der Zustandsänderung.
        Nutzt select_for_update() für Concurrency-Schutz gegen Race Conditions mit Stornierungen.
        """
        from django.contrib.auth import get_user_model
        get_user_model().objects.select_for_update(no_key=True).get(pk=self.user_id)
        Event.objects.select_for_update().get(pk=self.event_id)
        locked_reg = EventRegistration.objects.select_for_update(of=('self',)).select_related('event', 'user').get(pk=self.pk)
        result = locked_reg.can_check_in(target_event=target_event, actor=actor)
        if not result.allowed:
            raise ValidationError(result.reason)

        checked_in_now = not locked_reg.is_checked_in
        if checked_in_now:
            locked_reg.is_checked_in = True
            locked_reg.checked_in_at = timezone.now()
            locked_reg.save(update_fields=['is_checked_in', 'checked_in_at'])
        self.is_checked_in = locked_reg.is_checked_in
        self.checked_in_at = locked_reg.checked_in_at
        return checked_in_now

    @transaction.atomic
    def check_out(self):
        """Hilfsmethode: Macht den Check-in wieder rückgängig mit Zeilensperre."""
        locked_reg = EventRegistration.objects.select_for_update().get(pk=self.pk)
        if locked_reg.is_checked_in:
            locked_reg.is_checked_in = False
            locked_reg.checked_in_at = None
            locked_reg.save(update_fields=['is_checked_in', 'checked_in_at'])
            self.is_checked_in = False
            self.checked_in_at = None

    @property
    def effective_price(self):
        """Liefert den vereinbarten Buchungspreis oder den aktuellen Ticketpreis als Fallback."""
        if self.booking_price is not None:
            return self.booking_price
        if self.ticket_type:
            return self.ticket_type.price
        return None

    @property
    def status_step(self):
        """Ermittelt den 4-Stufen-Statusfortschritt des Teilnehmers (1-4)."""
        if self.is_checked_in:
            return 4
        if self.payment_status == self.PaymentStatus.PAID:
            return 3
        return 2

    @property
    def seat_label(self):
        """Liefert die Bezeichnung des ersten zugewiesenen Sitzplatzes oder None."""
        seat = self.seats.first()
        if seat:
            return seat.seat_label or f'Pos ({seat.x},{seat.y})'
        return None

    @property
    def payment_reference(self):
        """Einheitlicher Verwendungszweck (QR-Code, Dashboard, E-Mail): Kurzcode + echter Name."""
        code = self.short_code or f'#{self.id}'
        user = self.user if self.user_id else None
        name = (user.get_full_name() or user.username) if user else ''
        return f'{code} {name}'.strip()

    @property
    def can_show_payment_qr(self):
        """Prüft, ob für diese Anmeldung ein GiroCode / Zahlungs-QR angezeigt werden kann."""
        if self.payment_status != self.PaymentStatus.UNPAID:
            return False
        from configuration.models import GeneralConfiguration
        config = GeneralConfiguration.load()
        if not config.has_payment_details:
            return False
        price = self.effective_price
        return price is None or price > 0

    created_at = models.DateTimeField(
        auto_now_add=True, verbose_name="Angemeldet am"
    )

    class Meta:
        verbose_name = "Anmeldung"
        verbose_name_plural = "Anmeldungen"
        constraints = [
            models.UniqueConstraint(
                fields=['user', 'event'],
                name='unique_user_event_registration'
            ),
        ]

    def __str__(self):
        return f"{self.user.display_name} -> {self.event.title} ({self.get_payment_status_display()})"

    # Kein Datenbankfeld: setzt das Adminformular, siehe Event.can_register(by_staff=True).
    created_by_staff = False

    def clean(self):
        super().clean()
        if self.pk is None and self.event_id:
            can_reg, reason = self.event.can_register(
                user=self.user if self.user_id else None, by_staff=self.created_by_staff)
            if not can_reg:
                raise ValidationError({'event': reason})
        if self.ticket_type and self.event_id and self.ticket_type.event_id != self.event_id:
            raise ValidationError({'ticket_type': "Das ausgewählte Ticket gehört nicht zu diesem Event."})
        if self.ticket_type and not self.ticket_type.is_active:
            raise ValidationError({'ticket_type': "Die ausgewählte Ticketkategorie ist inaktiv."})

    def mark_as_paid(self, amount=None, send_email=True, allow_overbooking=False):
        """Delegiert an PaymentService zur Entkopplung von Persistenz und Seiteneffekten."""
        from .services import PaymentService
        return PaymentService.mark_paid(self, amount=amount, send_email=send_email, allow_overbooking=allow_overbooking)

    def mark_as_cancelled(self):
        """Delegiert an PaymentService zur Entkopplung von Persistenz und Seiteneffekten."""
        from .services import PaymentService
        return PaymentService.mark_cancelled(self)

    def save(self, *args, **kwargs):
        """
        Schlanke Persistenzmethode:
        Erzeugt ggf. den kryptografischen short_code mit Kollisionsschutz.
        """
        if not self.short_code:
            code = generate_short_code()
            while EventRegistration.objects.filter(short_code=code).exists():
                code = generate_short_code()
            self.short_code = code

        super().save(*args, **kwargs)

    @property
    def payment_deadline(self):
        """Zahlungsfrist der gebuchten Ticketkategorie (None = keine Frist)."""
        return self.ticket_type.payment_deadline if self.ticket_type_id else None

    @property
    def requires_payment(self):
        price = self.effective_price
        return self.payment_status == self.PaymentStatus.UNPAID and price is not None and price > 0

    def _guest_mail_context(self):
        price = self.effective_price
        deadline = self.payment_deadline
        return {
            'username': self.user.username,
            'full_name': self.user.get_full_name() or self.user.username,
            'event_title': self.event.title,
            'event_start': timezone.localtime(self.event.start_date).strftime('%d.%m.%Y, %H:%M Uhr'),
            'event_end': timezone.localtime(self.event.end_date).strftime('%d.%m.%Y, %H:%M Uhr'),
            'event_location': self.event.location or 'Wird noch bekannt gegeben',
            'ticket_type': self.ticket_type.name if self.ticket_type else 'Standard Ticket',
            'price': f'{price:.2f}' if price is not None else '0.00',
            'payment_reference': self.payment_reference,
            'payment_deadline': deadline.strftime('%d.%m.%Y') if deadline else '',
            'dashboard_url': f"{settings.PUBLIC_BASE_URL}/",
        }

    def send_registration_confirmation_email(self):
        """Anmeldebestätigung; mit GiroCode und Bankdaten, solange eine Zahlung offen ist."""
        from django.contrib.auth import get_user_model
        from configuration.models import GeneralConfiguration
        from configuration.translations import get_translation
        from .payment_qr import generate_epc_qr_payload
        if get_user_model().objects.filter(pk=self.user_id, deleted_at__isnull=False).exists():
            return
        try:
            context_data = self._guest_mail_context()
            if self.requires_payment and self.payment_deadline:
                context_data['payment_deadline_hint'] = get_translation(
                    'mail_payment_deadline_hint', deadline=context_data['payment_deadline'])
            else:
                context_data['payment_deadline_hint'] = get_translation('mail_payment_no_deadline_hint')

            config = GeneralConfiguration.load()
            if self.can_show_payment_qr and self.requires_payment:
                context_data.update({
                    'account_holder': config.kontoinhaber,
                    'iban': config.iban,
                    'bic': config.bic or '–',
                })
                send_system_email('event_registration_confirmation', self.user.email, context_data,
                                  inline_qr_payload=generate_epc_qr_payload(self, config))
                return
            if not self.requires_payment:
                context_data['payment_hint'] = get_translation('mail_registration_free_hint')
            else:
                context_data['payment_hint'] = get_translation('mail_registration_payment_pending_hint')
            send_system_email('event_registration_confirmation_free', self.user.email, context_data)
        except Exception as e:
            logger.exception("Fehler beim Auslösen der Anmeldebestätigung für Anmeldung %s: %s", self.id, e)

    def send_payment_expired_email(self):
        """Hinweis an den Gast, dass die Anmeldung wegen abgelaufener Zahlungsfrist storniert wurde."""
        from django.contrib.auth import get_user_model
        if get_user_model().objects.filter(pk=self.user_id, deleted_at__isnull=False).exists():
            return
        try:
            send_system_email('registration_payment_expired', self.user.email, self._guest_mail_context())
        except Exception as e:
            logger.exception("Fehler beim Auslösen der Stornohinweis-Mail für Anmeldung %s: %s", self.id, e)

    def send_payment_confirmation_email(self):
        """Sendet die automatische E-Mail-Zahlungsbestätigung an den Gast."""
        from django.contrib.auth import get_user_model
        if get_user_model().objects.filter(pk=self.user_id, deleted_at__isnull=False).exists():
            return
        try:
            seat = self.seats.first()
            seat_label = seat.seat_label if seat else "Noch kein Sitzplatz"

            context_data = {
                'username': self.user.username,
                'full_name': self.user.get_full_name() or self.user.username,
                'event_title': self.event.title,
                'amount': f"{self.paid_amount:.2f}",
                'payment_reference': self.payment_reference,
                'seat_label': seat_label,
                'ticket_type': self.ticket_type.name if self.ticket_type else "Standard Ticket",
            }
            send_system_email('payment_confirmation', self.user.email, context_data)
        except Exception as e:
            logger.exception("Fehler beim Auslösen der Zahlungsbestätigung für Anmeldung %s: %s", self.id, e)

