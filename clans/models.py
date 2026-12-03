from django.conf import settings
from django.contrib.auth.hashers import check_password, make_password, identify_hasher
from django.core.exceptions import ValidationError
from django.core.validators import FileExtensionValidator
from django.db import models, transaction
from django.utils.text import slugify


class Clan(models.Model):
    seat_limit_override = models.PositiveIntegerField(null=True, blank=True, verbose_name='Sitzplatzkontingent (optional)', help_text='Leer: globaler Standard. 0: neue Vormerkungen sperren und offene Plätze ohne Sammelauftrag freigeben. Sammelaufträge bleiben erhalten. Nur durch die Orga änderbar.')
    name = models.CharField(
        max_length=32, unique=True, verbose_name="Clanname"
    )
    tag = models.CharField(
        max_length=5, blank=True, default="", verbose_name="Clan-Tag"
    )
    slug = models.SlugField(
        max_length=100, unique=True, blank=True, verbose_name="URL-Slug"
    )
    website = models.URLField(blank=True, verbose_name="Website URL")
    logo = models.ImageField(
        upload_to="clan_logos/",
        blank=True,
        null=True,
        verbose_name="Clan-Logo",
        validators=[FileExtensionValidator(allowed_extensions=['jpg', 'jpeg', 'png', 'webp'])],
    )
    password = models.CharField(
        max_length=128,
        verbose_name="Clan-Passwort (Gehasht)",
        help_text="Passwort für sofortigen Direktbeitritt (wird sicher gehasht gespeichert)",
    )
    created_at = models.DateTimeField(
        auto_now_add=True, verbose_name="Erstellt am"
    )
    updated_at = models.DateTimeField(
        auto_now=True, verbose_name="Zuletzt geändert"
    )

    class Meta:
        verbose_name = "Clan"
        verbose_name_plural = "Clans"
        ordering = ["name"]

    def __str__(self):
        if self.tag:
            return f"[{self.tag}] {self.name}"
        return self.name

    def set_password(self, raw_password):
        if raw_password:
            self.password = make_password(raw_password)
        else:
            self.password = ''

    def check_password(self, raw_password):
        if not self.password or not raw_password:
            return False
        return check_password(raw_password, self.password)

    def save(self, *args, **kwargs):
        if self.tag:
            self.tag = self.tag.strip().upper()
        if not self.slug:
            base_slug = slugify(self.name) or "clan"
            slug = base_slug
            count = 1
            while Clan.objects.filter(slug=slug).exclude(pk=self.pk).exists():
                slug = f"{base_slug}-{count}"
                count += 1
            self.slug = slug
        if self.password:
            try:
                # Require a complete encoded value, never just an algorithm prefix.
                identify_hasher(self.password).decode(self.password)
            except (ValueError, TypeError, AssertionError, KeyError, IndexError):
                self.password = make_password(self.password)
        old_logo = Clan.objects.filter(pk=self.pk).values_list('logo', flat=True).first() if self.pk else None
        super().save(*args, **kwargs)
        if old_logo and old_logo != self.logo.name:
            # Ersetztes Logo erst nach dem Commit löschen (bei Rollback bleibt es gültig).
            storage = self.logo.storage
            transaction.on_commit(lambda: storage.delete(old_logo))
        if self.seat_limit_override == 0:
            from seating.models import ClanSeatHold
            from seating.clan_services import release_holds
            release_holds(ClanSeatHold.objects.filter(allocation__clan=self, protection_active=True))

    def get_accepted_memberships(self):
        return self.memberships.filter(status=ClanMembership.Status.ACCEPTED).select_related('user')

    def get_pending_memberships(self):
        return self.memberships.filter(status=ClanMembership.Status.PENDING).select_related('user')

    def is_admin(self, user):
        if not user or not user.is_authenticated or not user.is_active or user.deleted_at is not None:
            return False
        return self.memberships.filter(
            user=user,
            role=ClanMembership.Role.ADMIN,
            status=ClanMembership.Status.ACCEPTED,
        ).exists()

    def get_user_membership(self, user):
        if not user or not user.is_authenticated:
            return None
        return self.memberships.filter(user=user).first()


class ClanMembership(models.Model):
    class Role(models.TextChoices):
        ADMIN = 'ADMIN', 'Clan-Admin'
        MEMBER = 'MEMBER', 'Clan-Mitglied'

    class Status(models.TextChoices):
        ACCEPTED = 'ACCEPTED', 'Mitglied'
        PENDING = 'PENDING', 'Anfrage ausstehend'

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='clan_memberships',
        verbose_name="Benutzer",
    )
    clan = models.ForeignKey(
        Clan,
        on_delete=models.CASCADE,
        related_name='memberships',
        verbose_name="Clan",
    )
    role = models.CharField(
        max_length=10,
        choices=Role.choices,
        default=Role.MEMBER,
        verbose_name="Rolle",
    )
    status = models.CharField(
        max_length=10,
        choices=Status.choices,
        default=Status.ACCEPTED,
        verbose_name="Status",
    )
    created_at = models.DateTimeField(
        auto_now_add=True, verbose_name="Beigetreten / Angefragt am"
    )

    class Meta:
        verbose_name = "Clan-Mitgliedschaft"
        verbose_name_plural = "Clan-Mitgliedschaften"
        unique_together = ('user', 'clan')
        constraints = [
            models.UniqueConstraint(
                fields=['user'],
                condition=models.Q(status='ACCEPTED'),
                name='unique_active_clan_membership_per_user',
                violation_error_message="Ein Benutzer kann zu jedem Zeitpunkt nur in genau einem aktiven Clan Mitglied sein.",
            ),
        ]
        ordering = ['role', 'created_at']

    def clean(self):
        super().clean()
        if self.status == self.Status.ACCEPTED and self.user_id:
            qs = ClanMembership.objects.filter(user_id=self.user_id, status=self.Status.ACCEPTED)
            if self.pk:
                qs = qs.exclude(pk=self.pk)
            if qs.exists():
                raise ValidationError("Ein Benutzer kann zu jedem Zeitpunkt nur in genau einem aktiven Clan Mitglied sein.")

    def __str__(self):
        return f"{self.user.username} @ {self.clan.name} ({self.get_role_display()} - {self.get_status_display()})"

    @classmethod
    def get_user_active_membership(cls, user):
        if not user or not user.is_authenticated:
            return None
        return cls.objects.filter(user=user, status=cls.Status.ACCEPTED).select_related('clan').first()


class ClanRemoval(models.Model):
    """Von Clan-Admins entfernte Mitglieder dürfen nicht per Clan-Passwort zurückkehren.

    Eine Beitrittsanfrage bleibt möglich; nimmt ein Admin sie an, entfällt der Eintrag
    (Security-Audit 2026-11, Fund 8).
    """
    clan = models.ForeignKey(Clan, on_delete=models.CASCADE, related_name='removals', verbose_name="Clan")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
                             related_name='clan_removals', verbose_name="Benutzer")
    removed_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                   related_name='+', verbose_name="Entfernt von")
    removed_at = models.DateTimeField(verbose_name="Entfernt am")

    class Meta:
        verbose_name = "Entferntes Clan-Mitglied"
        verbose_name_plural = "Entfernte Clan-Mitglieder"
        constraints = [models.UniqueConstraint(fields=['clan', 'user'], name='unique_clan_removal')]
        ordering = ['-removed_at']

    def __str__(self):
        return f"{self.user} aus {self.clan} entfernt"
