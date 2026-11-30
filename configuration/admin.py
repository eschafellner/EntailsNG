import logging
from django.contrib import admin
from django.core.exceptions import PermissionDenied
from django.utils import timezone
from django.utils.html import format_html
from django.utils.safestring import mark_safe
from .models import NavigationItem, SystemTranslation, SystemErrorLog

logger = logging.getLogger(__name__)


@admin.register(SystemTranslation)
class SystemTranslationAdmin(admin.ModelAdmin):
    list_display = ('key', 'text')
    search_fields = ('key', 'text')


@admin.register(NavigationItem)
class NavigationItemAdmin(admin.ModelAdmin):
    list_display = ('order', 'title', 'url_name', 'icon_name', 'badge_text', 'visibility', 'is_active')
    list_display_links = ('title',)  # Verhindert den Django admin.E124 Fehler
    list_editable = ('order', 'is_active')
    ordering = ('order',)
    list_filter = ('visibility', 'is_active')
    fields = ('title', 'url_name', 'icon_name', 'icon_svg', 'badge_text', 'order', 'is_active', 'visibility')

    def get_readonly_fields(self, request, obj=None):
        readonly = list(super().get_readonly_fields(request, obj))
        if not request.user.is_superuser:
            # Roher SVG-Code ist nur für Superuser editierbar (Staff nutzt die sichere icon_name Auswahlliste)
            if 'icon_svg' not in readonly:
                readonly.append('icon_svg')
        return readonly


from django.urls import path, reverse
from django.shortcuts import redirect, render
from django.contrib import messages
from django.core.management import call_command
from .models import GeneralConfiguration, SiteCustomization
from .contact_admin import ContactCategoryInline
from .translations import get_translation as tr


@admin.register(GeneralConfiguration)
class GeneralConfigurationAdmin(admin.ModelAdmin):
    inlines = (ContactCategoryInline,)
    fieldsets = (
        (
            'Kontaktformular',
            {
                'fields': ('contact_enabled', 'contact_recipient_emails'),
                'description': 'Betreffkategorien und ihre Empfänger werden unten auf dieser Seite gepflegt. Eigene Kategorieempfänger ersetzen die Standardempfänger.',
            },
        ),
        (
            'Ticket-Anzeige Steuerung',
            {
                'fields': (
                    'ticket_enabled',
                    'ticket_days_before_event',
                    'ticket_requires_login',
                    'ticket_requires_payment',
                    'expired_ticket_mode',
                ),
                'description': (
                    'Steuerung der Ticket-Karte auf dem Dashboard (Anzeige, '
                    'Zeitraum vor Event, Login- und Zahlungs-Bedingungen und Verhalten bei Event-Ende).'
                ),
            },
        ),
        (
            'Dashboard-Anzeige',
            {
                'fields': ('dashboard_seat_preview_enabled', 'checkin_qr_sponsor_enabled', 'subpage_sponsor_enabled'),
                'description': (
                    'Layout der Startseite. Ohne Sitzplan-Vorschau wird der mittlere Bereich '
                    '(News und Veranstaltung) niedriger, damit das Sponsoren-Banner früher sichtbar ist.'
                ),
            },
        ),
        (
            'Zahlungsdaten für Banküberweisungen / GiroCode',
            {
                'fields': (
                    'kontoinhaber',
                    'iban',
                    'bic',
                ),
                'description': (
                    'Bankverbindung für Teilnehmer-Überweisungen. Diese Daten werden für '
                    'die automatische Erzeugung von GiroCode / SEPA-Zahlungs-QR-Codes im Dashboard verwendet.'
                ),
            },
        ),
        (
            'Erweiterter Check-in',
            {
                'fields': (
                    'extended_checkin_enabled',
                    'guest_photo_retention_days',
                ),
                'description': (
                    'Gastfotos zur Identitätsprüfung am Einlass. Fotos liegen im privaten Speicher, '
                    'sind nur für Mitarbeiter sichtbar und werden nach Ablauf der Frist automatisch gelöscht.'
                ),
            },
        ),
        (
            'System-Diagnose & Fehleranalyse',
            {
                'fields': (
                    'debug_mode',
                ),
                'description': (
                    'Ermöglicht das temporäre Einschalten der detaillierten technischen Django-Debugseite '
                    'im Fehlerfall direkt im Browser. Im Live-Betrieb sollte dies standardmäßig deaktiviert sein.'
                ),
            },
        ),
    )


    # Zahlungsziel aller Überweisungen und die Debug-Schalter ändern nur Superuser; das allgemeine
    # Konfigurationsrecht wird z. B. für die Pflege der Kontaktkategorien delegiert (Audit 2026-11).
    PAYMENT_FIELDS = ('kontoinhaber', 'iban', 'bic')
    SUPERUSER_ONLY_FIELDS = PAYMENT_FIELDS + ('debug_mode',)

    def get_readonly_fields(self, request, obj=None):
        readonly = list(super().get_readonly_fields(request, obj))
        if not request.user.is_superuser:
            readonly += [field for field in self.SUPERUSER_ONLY_FIELDS if field not in readonly]
        return readonly

    def save_model(self, request, obj, form, change):
        changed = [field for field in self.PAYMENT_FIELDS if field in form.changed_data]
        super().save_model(request, obj, form, change)
        if changed:
            notify_payment_details_changed(obj, changed, request.user)

    def has_add_permission(self, request):
        return super().has_add_permission(request) and not GeneralConfiguration.objects.exists()

    def has_delete_permission(self, request, obj=None):
        return False


def notify_payment_details_changed(config, changed_fields, actor):
    """Jede Änderung der Bankverbindung geht an alle aktiven Superuser (Audit 2026-11)."""
    from django.contrib.auth import get_user_model
    from emails.services import queue_system_email
    labels = ', '.join(str(config._meta.get_field(field).verbose_name) for field in changed_fields)
    recipients = get_user_model().objects.filter(
        is_superuser=True, is_active=True, deleted_at__isnull=True).exclude(email='')
    for user in recipients:
        queue_system_email('payment_details_changed_notice', user.email, {
            'username': user.username, 'actor': actor.get_username(), 'changed_fields': labels,
            'kontoinhaber': config.kontoinhaber, 'iban': config.iban, 'bic': config.bic,
            'changed_at': timezone.localtime().strftime('%d.%m.%Y %H:%M'),
        })
    logger.warning('Bankverbindung geändert von %s: %s', actor.get_username(), labels)


@admin.register(SiteCustomization)
class SiteCustomizationAdmin(admin.ModelAdmin):
    readonly_fields = ('theme_preset_preview', 'seed_demo_data_button')

    fieldsets = (
        (
            'Branding & Markenidentität',
            {
                'fields': (
                    'site_name',
                    'brand_accent_text',
                    'site_tagline',
                    'logo',
                    'favicon',
                ),
                'description': 'Name, Akzentwort, Untertitel, optionales Logo-Bild für den Header/Sidebar und Favicon für den Browser-Tab.',
            },
        ),
        (
            'Design-Theme & Darstellungsgröße',
            {
                'fields': (
                    'theme_preset',
                    'theme_preset_preview',
                    'ui_scale',
                    'primary_color',
                    'secondary_color',
                    'background_color',
                    'nav_highlight_color',
                ),
                'description': 'Wähle ein vorgefertigtes Farbschema und die System-Darstellungsgröße (Sehr klein, Klein, Mittel, Groß, Sehr groß) für das gesamte Frontend.',
            },
        ),
        (
            'Rechtliche Hinweise (Footer & Modals)',
            {
                'fields': (
                    'impressum_content',
                    'datenschutz_content',
                ),
                'description': 'Inhalte für Impressum und Datenschutz.',
            },
        ),
        (
            'Erweiterte Anpassung & Wartung',
            {
                'fields': (
                    'custom_css',
                    'seed_demo_data_button',
                ),
                'description': 'Eigenes CSS und Einrichtung synthetischer Beispieldaten in einer Demo-Umgebung.',
            },
        ),
    )

    def seed_demo_data_button(self, obj):
        return format_html(
            '<a href="{}" '
            'style="background:#dc2626; color:#ffffff; font-weight:bold; padding:8px 14px; border-radius:6px; text-decoration:none; display:inline-block;">'
            '{}'
            '</a>', reverse('admin:seed_demo_data_admin'), tr('demo_setup_title')
        )
    seed_demo_data_button.short_description = "Demo-Daten einrichten"


    def theme_preset_preview(self, obj):
        swatches = [
            ("WARM_AMBER", "Warm Amber (Default)", "#f59e0b", "#10b981", "#0b0f17"),
            ("CYBERPUNK", "Cyberpunk Neon", "#06b6d4", "#ec4899", "#090d16"),
            ("SLATE_BLUE", "Slate Blue", "#3b82f6", "#8b5cf6", "#0f172a"),
            ("EMERALD", "Emerald Gaming", "#10b981", "#f59e0b", "#06130e"),
            ("QUAKE_99", "Quake 99", "#EA580C", "#CA8A04", "#18181B"),
            ("HNX", "HnX", "#f8ab2d", "#CA8A04", "#18181B"),
            ("ARENA_PRO", "Arena Pro", "#FF4655", "#00E599", "#0B0E14"),
            ("CYBERDECK", "Cyberdeck", "#00F0FF", "#FF007F", "#0A0915"),
            ("MAINFRAME", "Mainframe", "#22C55E", "#FACC15", "#050805"),
            ("DAYLIGHT", "Daylight Projector", "#1D4ED8", "#0284C7", "#F8FAFC"),
        ]
        html = ['<div style="display: flex; gap: 14px; flex-wrap: wrap; margin-top: 6px;">']
        for key, name, p, s, bg in swatches:
            is_active = (obj.theme_preset == key) if obj else (key == 'WARM_AMBER')
            border = '2px solid #22c55e' if is_active else ('1px solid #cbd5e1' if bg == '#F8FAFC' else '1px solid #374151')
            badge = ' <span style="background:#22c55e;color:#000;padding:2px 6px;border-radius:4px;font-size:10px;font-weight:bold;">AKTIV</span>' if is_active else ''
            text_color = '#0F172A' if bg == '#F8FAFC' else '#ffffff'
            html.append(f'''
                <div style="background: {bg}; border: {border}; padding: 12px; border-radius: 8px; width: 175px; color: {text_color}; font-family: sans-serif; box-shadow: 0 4px 10px rgba(0,0,0,0.3);">
                    <div style="font-weight: bold; font-size: 12px; margin-bottom: 8px;">{name}{badge}</div>
                    <div style="display: flex; gap: 8px; align-items: center;">
                        <span style="background:{p}; width: 22px; height: 22px; border-radius: 50%; display: inline-block; border: 1px solid rgba(0,0,0,0.15);" title="Primärfarbe: {p}"></span>
                        <span style="background:{s}; width: 22px; height: 22px; border-radius: 50%; display: inline-block; border: 1px solid rgba(0,0,0,0.15);" title="Sekundärfarbe: {s}"></span>
                        <span style="background:{bg}; width: 22px; height: 22px; border-radius: 50%; display: inline-block; border: 1px solid rgba(0,0,0,0.15);" title="Hintergrund: {bg}"></span>
                    </div>
                </div>
            ''')
        html.append('</div>')
        return mark_safe(''.join(html))
    theme_preset_preview.short_description = "Vorschau der Farb-Themes (Color Swatches)"


    def get_urls(self):
        urls = super().get_urls()
        custom_urls = [
            path('seed-demo-data/', self.admin_site.admin_view(self.seed_demo_data_view), name='seed_demo_data_admin'),
        ]
        return custom_urls + urls

    def seed_demo_data_view(self, request):
        if not request.user.is_superuser:
            raise PermissionDenied("Nur Superuser dürfen die Demo-Daten einrichten.")
        if request.method == 'POST':
            try:
                call_command('seed_demo_data')
                messages.success(request, tr('demo_setup_success'))
            except Exception:
                logger.error("Demo-Einrichtung fehlgeschlagen", exc_info=True)
                messages.error(request, tr('demo_setup_failed'))
            return redirect('/admin/configuration/sitecustomization/1/change/')
        return render(request, 'admin/seed_demo_data_confirm.html')

    def has_add_permission(self, request):
        return super().has_add_permission(request) and not SiteCustomization.objects.exists()

    def has_delete_permission(self, request, obj=None):
        return False

    def get_readonly_fields(self, request, obj=None):
        readonly = list(super().get_readonly_fields(request, obj))
        if not request.user.is_superuser:
            # Sensible HTML/CSS-Felder dürfen nur von echten Superusern geändert werden
            for field in ('custom_css', 'impressum_content', 'datenschutz_content'):
                if field not in readonly:
                    readonly.append(field)
        return readonly


@admin.register(SystemErrorLog)
class SystemErrorLogAdmin(admin.ModelAdmin):
    list_display = (
        'id_badge',
        'timestamp',
        'method_badge',
        'path',
        'exception_type_badge',
        'user',
        'occurrences',
        'last_seen',
        'resolved_badge',
    )
    list_filter = ('resolved', 'method', 'exception_type', 'timestamp')
    search_fields = ('path', 'error_message', 'traceback', 'user', 'ip_address')
    readonly_fields = (
        'timestamp',
        'last_seen',
        'occurrences',
        'path',
        'method',
        'exception_type',
        'error_message',
        'formatted_traceback',
        'user',
        'ip_address',
        'resolved_at',
    )
    fields = (
        'timestamp',
        'last_seen',
        'occurrences',
        'resolved',
        'resolved_at',
        'path',
        'method',
        'user',
        'ip_address',
        'exception_type',
        'error_message',
        'formatted_traceback',
    )
    actions = ['mark_as_resolved', 'mark_as_unresolved', 'delete_resolved_logs']

    @admin.display(description="Fehler-ID", ordering="id")
    def id_badge(self, obj):
        return format_html(
            '<span style="font-family: monospace; font-weight: bold; background: #374151; color: #f9fafb; padding: 2px 8px; border-radius: 4px;">#{}</span>',
            obj.pk,
        )

    @admin.display(description="Methode", ordering="method")
    def method_badge(self, obj):
        colors = {
            'GET': '#0284c7',
            'POST': '#16a34a',
            'PUT': '#ca8a04',
            'DELETE': '#dc2626',
        }
        color = colors.get(obj.method.upper(), '#6b7280')
        return format_html(
            '<span style="font-weight: bold; color: white; background: {}; padding: 2px 6px; border-radius: 4px; font-size: 11px;">{}</span>',
            color,
            obj.method,
        )

    @admin.display(description="Ausnahme-Typ", ordering="exception_type")
    def exception_type_badge(self, obj):
        return format_html(
            '<span style="font-family: monospace; color: #f87171; font-weight: 600;">{}</span>',
            obj.exception_type,
        )

    @admin.display(description="Status", ordering="resolved")
    def resolved_badge(self, obj):
        if obj.resolved:
            return mark_safe(
                '<span style="background: #14532d; color: #86efac; padding: 2px 8px; border-radius: 4px; font-weight: bold; font-size: 11px;">✓ Behoben</span>'
            )
        return mark_safe(
            '<span style="background: #7f1d1d; color: #fca5a5; padding: 2px 8px; border-radius: 4px; font-weight: bold; font-size: 11px;">🚨 Offen</span>'
        )

    @admin.display(description="Vollständiger Python-Traceback")
    def formatted_traceback(self, obj):
        if not obj.traceback:
            return "-"
        return format_html(
            '<pre style="background: #0f172a; color: #e2e8f0; padding: 16px; border-radius: 8px; font-family: monospace; font-size: 12px; line-height: 1.5; overflow-x: auto; max-height: 500px; white-space: pre-wrap;">{}</pre>',
            obj.traceback,
        )

    @admin.action(permissions=['change'], description="Ausgewählte Fehler als 'Behoben' markieren")
    def mark_as_resolved(self, request, queryset):
        count = queryset.update(resolved=True, resolved_at=timezone.now())
        self.message_user(request, f"{count} Fehlerprotokoll(e) als behoben markiert.")

    @admin.action(permissions=['change'], description="Ausgewählte Fehler als 'Offen' markieren")
    def mark_as_unresolved(self, request, queryset):
        count = queryset.update(resolved=False, resolved_at=None)
        self.message_user(request, f"{count} Fehlerprotokoll(e) wieder auf offen gesetzt.")

    @admin.action(
        description="Ausgewählte behobene Fehlerprotokolle unwiderruflich löschen",
        permissions=['delete'],
    )
    def delete_resolved_logs(self, request, queryset):
        deleted, _ = queryset.filter(resolved=True).delete()
        self.message_user(request, f"{deleted} ausgewählte behobene(s) Fehlerprotokoll(e) erfolgreich gelöscht.")




from .models import ClanSeatConfiguration
from seating.clan_admin_forms import ClanSeatConfigurationForm


@admin.register(ClanSeatConfiguration)
class ClanSeatConfigurationAdmin(admin.ModelAdmin):
    form = ClanSeatConfigurationForm
    fields = ('enabled', 'default_limit', 'duration', 'days', 'deadline', 'payment_ticket_type',
              'payment_days', 'payment_review_days', 'release_seats', 'confirm_release')

    def has_add_permission(self, request):
        return super().has_add_permission(request) and not ClanSeatConfiguration.objects.exists()

    def has_delete_permission(self, request, obj=None):
        return False

    def changeform_view(self, request, *args, **kwargs):
        from django.db import transaction
        from seating.clan_services import lock_configuration
        if request.method == 'POST':
            with transaction.atomic():
                lock_configuration()
                return super().changeform_view(request, *args, **kwargs)
        return super().changeform_view(request, *args, **kwargs)

    def save_model(self, request, obj, form, change):
        super().save_model(request, obj, form, change)
        form.apply_releases()
