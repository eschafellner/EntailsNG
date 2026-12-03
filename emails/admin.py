from datetime import datetime, timedelta

from django import forms
from django.contrib import admin, messages
from django.core import signing
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.shortcuts import redirect, render
from django.template.response import TemplateResponse
from django.urls import path, reverse
from django.utils import timezone
from django.utils.decorators import method_decorator
from django.utils.html import format_html
from django.utils.safestring import mark_safe
from django.views.decorators.csrf import csrf_protect

from configuration.translations import get_translation as tr
from .dns_checker import check_domain_dns_health
from .models import SENSITIVE_TEMPLATE_KEYS, EmailTemplate, GeneralEmailSettings, OutgoingEmail
from .services import send_test_email


class GeneralEmailSettingsForm(forms.ModelForm):
    smtp_password = forms.CharField(
        widget=forms.PasswordInput(render_value=False),
        required=False,
        label="SMTP-Passwort",
    )
    clear_smtp_password = forms.BooleanField(
        required=False,
        label="Gespeichertes Passwort löschen",
    )

    class Meta:
        model = GeneralEmailSettings
        exclude = (
            'last_test_at', 'last_test_ok', 'last_test_message',
            'last_send_error_at', 'last_send_error', 'credentials_broken',
        )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        has_password = bool(self.instance and self.instance.smtp_password)
        if has_password:
            if self.instance.credentials_broken:
                self.fields['smtp_password'].help_text = (
                    "⚠️ Das gespeicherte Passwort kann nicht gelesen werden. "
                    "Bitte neu eingeben."
                )
            else:
                self.fields['smtp_password'].help_text = (
                    "🔒 Ein Passwort ist verschlüsselt hinterlegt. "
                    "Leer lassen, um es beizubehalten."
                )
            self.fields['clear_smtp_password'].widget = forms.CheckboxInput()
        else:
            self.fields['smtp_password'].help_text = (
                "Kein Passwort hinterlegt. Wird beim Speichern verschlüsselt."
            )
            self.fields['clear_smtp_password'].widget = forms.HiddenInput()

    def clean(self):
        cleaned = super().clean()
        self._raw_password = cleaned.get('smtp_password') or ''
        self._clear_password = cleaned.get('clear_smtp_password', False)
        # Feld aus cleaned_data entfernen, damit ModelForm es nicht direkt im Klartext setzt
        cleaned.pop('smtp_password', None)
        return cleaned

    def save(self, commit=True):
        obj = super().save(commit=False)
        if self._clear_password:
            obj.set_smtp_password('')
        elif self._raw_password:
            obj.set_smtp_password(self._raw_password)
        if commit:
            obj.save()
        return obj


@admin.register(GeneralEmailSettings)
class GeneralEmailSettingsAdmin(admin.ModelAdmin):
    form = GeneralEmailSettingsForm
    list_display = ('__str__', 'transport_mode', 'sender_email', 'is_enabled', 'is_sandbox', 'test_state')

    fieldsets = (
        ('Status & Diagnose', {
            'fields': ('status_panel',),
        }),
        ('1. Versandweg', {
            'fields': ('transport_mode',),
            'description': (
                "Wähle, woher die Zugangsdaten kommen. 'Vom Server vorgegeben' "
                "nutzt die Konfiguration aus der .env-Datei."
            ),
        }),
        ('2. Absender', {
            'fields': ('sender_email', 'sender_name', 'reply_to_email'),
            'description': (
                "Die Absenderdomain muss bei deinem Mailanbieter verifiziert sein, "
                "sonst lehnt er den Versand ab."
            ),
        }),
        ('3. Eigener SMTP-Server', {
            'fields': (
                'smtp_host', 'smtp_port', 'smtp_username', 'smtp_password',
                'clear_smtp_password', 'smtp_use_tls', 'smtp_use_ssl',
                'smtp_timeout',
            ),
            'description': (
                "Nur nötig, wenn oben 'Eigener SMTP-Server' gewählt ist. "
                "Port 587 mit TLS, Port 465 mit SSL."
            ),
        }),
        ('4. Versand freigeben', {
            'fields': ('is_enabled',),
            'description': (
                "Erst einschalten, wenn der Verbindungstest erfolgreich war."
            ),
        }),
        ('Testmodus (Sandbox)', {
            'fields': ('is_sandbox', 'sandbox_redirect_email'),
            'description': (
                "Im Testmodus gehen ALLE E-Mails an die Weiterleitungsadresse — "
                "auch Registrierungsbestätigungen echter Gäste."
            ),
        }),
        ('Zustellbarkeit (DNS)', {
            'fields': ('domain_name',),
            'classes': ('collapse',),
            'description': 'Eure Haupt-Domain für die DNS-Zustellbarkeitsprüfung (SPF, DMARC, MX, DKIM).',
        }),
    )
    readonly_fields = ('status_panel',)

    @admin.display(boolean=True, description="Letzter Test")
    def test_state(self, obj):
        return obj.last_test_ok

    @admin.display(description="Aktueller Zustand")
    def status_panel(self, obj):
        rows = []

        reason = obj.blocking_reason
        if reason is None:
            rows.append(('ok', "E-Mail-Versand ist eingerichtet und aktiv."))
        elif obj.is_sandbox and obj.is_operational:
            rows.append(('info', reason))
        else:
            rows.append(('problem', reason))

        if obj.last_test_at:
            state = 'ok' if obj.last_test_ok else 'problem'
            when = obj.last_test_at.strftime('%d.%m.%Y %H:%M')
            rows.append((state, f"Letzter Verbindungstest ({when}): {obj.last_test_message}"))
        else:
            rows.append(('info', "Es wurde noch kein Verbindungstest durchgeführt."))

        if obj.last_send_error_at:
            when = obj.last_send_error_at.strftime('%d.%m.%Y %H:%M')
            rows.append(('problem', f"Letzter Versandfehler ({when}): {obj.last_send_error}"))

        colors = {'ok': '#166534', 'info': '#0369a1', 'problem': '#991b1b'}
        bg_colors = {'ok': 'rgba(22, 101, 52, 0.1)', 'info': 'rgba(3, 105, 161, 0.1)', 'problem': 'rgba(153, 27, 27, 0.1)'}
        
        html = ''.join(
            format_html(
                '<p style="margin:.4em 0;padding:.6em .8em;border-left:4px solid {};'
                'background:{};border-radius:4px;font-size:13px;">{}</p>',
                colors[state], bg_colors[state], text,
            )
            for state, text in rows
        )
        html += format_html(
            '<div style="margin-top:1.2em;display:flex;gap:10px;flex-wrap:wrap;">'
            '<a class="button" href="{}" style="padding:6px 12px;font-weight:600;">🔌 Verbindung testen</a> '
            '<a class="button" href="{}" style="padding:6px 12px;font-weight:600;">🌐 Zustellbarkeit (DNS) prüfen</a>'
            '</div>',
            reverse('admin:emails_send_test_email'),
            reverse('admin:emails_check_dns_health'),
        )
        return mark_safe(html)

    def has_add_permission(self, request):
        try:
            if self.model.objects.exists():
                return False
        except Exception:
            pass
        return super().has_add_permission(request)

    def has_delete_permission(self, request, obj=None):
        return False

    def get_urls(self):
        urls = super().get_urls()
        custom_urls = [
            path(
                'send-test-email/',
                self.admin_site.admin_view(self.send_test_email_view),
                name='emails_send_test_email',
            ),
            path(
                'check-dns-health/',
                self.admin_site.admin_view(self.check_dns_health_view),
                name='emails_check_dns_health',
            ),
        ]
        return custom_urls + urls

    def check_dns_health_view(self, request):
        if not (request.user.is_superuser or request.user.has_perm('emails.change_generalemailsettings')):
            raise PermissionDenied("Keine Berechtigung zur DNS-Diagnose.")

        settings = GeneralEmailSettings.load()
        domain = settings.domain_name or (settings.sender_email.split('@')[-1] if '@' in settings.sender_email else '')
        dns_result = check_domain_dns_health(domain)

        context = {
            'title': 'Domain-Health Check & DNS-Assistent',
            'domain': domain,
            'dns_result': dns_result,
            'opts': self.model._meta,
        }
        return render(request, 'emails/admin_dns_check.html', context)

    def send_test_email_view(self, request):
        if not (request.user.is_superuser or request.user.has_perm('emails.change_generalemailsettings')):
            raise PermissionDenied("Keine Berechtigung zum E-Mail-Testversand.")

        settings = GeneralEmailSettings.load()
        target = settings.sandbox_redirect_email or settings.sender_email or (request.user.email if request.user.email else '')

        if request.method == 'POST':
            target_input = request.POST.get('target_email', '').strip()
            if target_input:
                target = target_input

            success, msg = send_test_email(target)
            if success:
                messages.success(request, f"✓ {msg}")
            else:
                messages.error(request, f"✗ {msg}")
            return redirect('admin:emails_generalemailsettings_changelist')

        context = {
            'title': 'Verbindung testen',
            'target_email': target,
            'transport_mode': settings.get_transport_mode_display(),
            'sender_email': settings.sender_email or "(Keine Absenderadresse hinterlegt)",
            'opts': self.model._meta,
        }
        return render(request, 'emails/admin_send_test_email.html', context)


def _editable_templates(request, queryset):
    """Vorlagen mit Zugangsgeheimnissen ändern nur Superuser; übrige Treffer meldet die Aktion."""
    if request.user.is_superuser:
        return queryset
    skipped = queryset.filter(key__in=SENSITIVE_TEMPLATE_KEYS).count()
    if skipped:
        messages.warning(request, f"{skipped} geschützte Vorlage(n) übersprungen: nur Superuser dürfen sie ändern.")
    return queryset.exclude(key__in=SENSITIVE_TEMPLATE_KEYS)


@admin.action(permissions=['change'], description="Ausgewählte Vorlagen aktivieren")
def activate_templates(modeladmin, request, queryset):
    updated = _editable_templates(request, queryset).update(is_active=True)
    messages.success(request, f"{updated} Template(s) erfolgreich aktiviert.")


@admin.action(permissions=['change'], description="Ausgewählte Vorlagen deaktivieren")
def deactivate_templates(modeladmin, request, queryset):
    updated = _editable_templates(request, queryset).update(is_active=False)
    messages.warning(request, f"{updated} Template(s) deaktiviert.")


@admin.register(EmailTemplate)
class EmailTemplateAdmin(admin.ModelAdmin):
    list_display = ('name', 'key', 'subject', 'is_active', 'updated_at')
    list_editable = ('is_active',)
    list_filter = ('is_active',)
    search_fields = ('name', 'key', 'subject')
    actions = [activate_templates, deactivate_templates]

    fieldsets = (
        (
            'Template Eigenschaften',
            {
                'fields': ('name', 'key', 'is_active'),
            },
        ),
        (
            'Inhalt & Editor',
            {
                'fields': ('subject', 'content', 'placeholder_info'),
                'description': 'Bearbeite die Betreffzeile und den HTML-Inhalt. Beachte die unten stehenden Platzhalter.',
            },
        ),
    )
    readonly_fields = ('key', 'placeholder_info')

    # Vorlagen mit Zugangsgeheimnissen (Reset-Link, Bestätigungscode) könnten sonst von
    # delegierten Redakteuren so umgebaut werden, dass das Geheimnis abfließt.
    def _protected(self, request, obj):
        return obj is not None and obj.is_sensitive and not request.user.is_superuser

    def has_change_permission(self, request, obj=None):
        return not self._protected(request, obj) and super().has_change_permission(request, obj)

    def has_delete_permission(self, request, obj=None):
        return not self._protected(request, obj) and super().has_delete_permission(request, obj)

    def get_changelist_form(self, request, **kwargs):
        form = super().get_changelist_form(request, **kwargs)
        if request.user.is_superuser:
            return form

        class ProtectedRowsForm(form):
            def __init__(self, *args, **inner):
                super().__init__(*args, **inner)
                if self.instance.pk and self.instance.is_sensitive:
                    for field in self.fields.values():
                        field.disabled = True

        return ProtectedRowsForm


@admin.action(permissions=['change'], description="Ausgewählte E-Mails erneut zur Warteschlange hinzufügen")
def retry_outgoing_emails(modeladmin, request, queryset):
    retryable = queryset.filter(status__in=[
        OutgoingEmail.Status.PENDING,
        OutgoingEmail.Status.FAILED,
        OutgoingEmail.Status.EXPIRED,
    ])
    count = 0
    for email_obj in retryable:
        if email_obj.reset_for_retry():
            count += 1
    messages.success(request, f"{count} E-Mail(s) wurden für erneuten Versand vorgemerkt.")


@admin.action(permissions=['change'], description="Ausgewählte E-Mails jetzt sofort versenden")
def process_outgoing_emails_now(modeladmin, request, queryset):
    from .services import process_email_queue
    retryable = queryset.filter(status__in=[
        OutgoingEmail.Status.PENDING,
        OutgoingEmail.Status.FAILED,
        OutgoingEmail.Status.EXPIRED,
    ])
    selected_ids = []
    for email_obj in retryable:
        if email_obj.reset_for_retry():
            selected_ids.append(email_obj.id)

    if not selected_ids:
        messages.warning(request, "Keine geeigneten (ausstehenden oder fehlgeschlagenen) E-Mails ausgewählt.")
        return

    sent, failed = process_email_queue(limit=len(selected_ids), email_ids=selected_ids)
    messages.info(request, f"Verarbeitung von {len(selected_ids)} ausgewählten E-Mail(s) abgeschlossen: {sent} gesendet, {failed} fehlgeschlagen.")


@admin.register(OutgoingEmail)
class OutgoingEmailAdmin(admin.ModelAdmin):
    list_display = (
        'id', 'status_badge', 'template_key', 'recipient_email',
        'subject_display', 'attempts_display', 'scheduled_at', 'sent_at', 'created_at'
    )
    list_filter = ('status', 'template_key', 'created_at')
    search_fields = ('recipient_email', 'last_error', 'template_key', 'worker_id')
    readonly_fields = (
        'created_at', 'sent_at', 'status', 'attempts',
        'reply_to_email', 'submitted_by', 'contact_submission_id', 'contact_ip_hash',
        'last_error', 'body_text', 'body_html', 'scheduled_at',
        'expires_at', 'worker_id', 'lease_expires_at'
    )
    cleanup_actions = {
        'delete_older_than_30_days': 30,
        'delete_older_than_90_days': 90,
        'delete_older_than_180_days': 180,
        'delete_older_than_365_days': 365,
    }
    actions = [retry_outgoing_emails, process_outgoing_emails_now, *cleanup_actions]

    @method_decorator(csrf_protect)
    def changelist_view(self, request, extra_context=None):
        # These global actions intentionally work without selected rows. Other
        # actions keep Django's normal selection and confirmation behaviour.
        if request.method == 'POST' and '_save' not in request.POST:
            try:
                index = int(request.POST.get('index', 0))
                action = request.POST.getlist('action')[index] if index >= 0 else None
            except (ValueError, IndexError):
                action = None
            if action in self.cleanup_actions:
                if not self.has_view_or_change_permission(request) or not self.has_delete_permission(request):
                    raise PermissionDenied
                return self._cleanup_old_emails(request, action)
        return super().changelist_view(request, extra_context)

    @admin.action(description="Alle Emails älter als 30 Tage löschen", permissions=['delete'])
    def delete_older_than_30_days(self, request, queryset):
        return self._cleanup_old_emails(request, 'delete_older_than_30_days')

    @admin.action(description="Alle Emails älter als 90 Tage löschen", permissions=['delete'])
    def delete_older_than_90_days(self, request, queryset):
        return self._cleanup_old_emails(request, 'delete_older_than_90_days')

    @admin.action(description="Alle Emails älter als 180 Tage löschen", permissions=['delete'])
    def delete_older_than_180_days(self, request, queryset):
        return self._cleanup_old_emails(request, 'delete_older_than_180_days')

    @admin.action(description="Alle Emails älter als 365 Tage löschen", permissions=['delete'])
    def delete_older_than_365_days(self, request, queryset):
        return self._cleanup_old_emails(request, 'delete_older_than_365_days')

    def _cleanup_old_emails(self, request, action):
        if not self.has_delete_permission(request):
            raise PermissionDenied
        days = self.cleanup_actions[action]
        cutoff = timezone.now() - timedelta(days=days)
        token = signing.dumps({
            'cutoff': cutoff.isoformat(), 'days': days, 'user': request.user.pk,
        }, salt='emails.admin.cleanup')
        if request.POST.get('confirm_cleanup') == 'yes':
            try:
                data = signing.loads(
                    request.POST.get('cleanup_token', ''),
                    salt='emails.admin.cleanup', max_age=3600,
                )
                if data['days'] != days or data['user'] != request.user.pk:
                    raise signing.BadSignature
                cutoff = datetime.fromisoformat(data['cutoff'])
            except (signing.BadSignature, KeyError, ValueError, TypeError):
                self.message_user(request, "Die Löschbestätigung ist ungültig oder abgelaufen. Bitte starte die Aktion erneut.", messages.ERROR)
                return redirect(request.get_full_path())

        old_emails = self.get_queryset(request).filter(created_at__lt=cutoff)
        deletable = old_emails.exclude(status=OutgoingEmail.Status.PROCESSING)
        if request.POST.get('confirm_cleanup') == 'yes':
            with transaction.atomic():
                # The worker claims rows under the same lock. Skip any it holds
                # and never delete records for a send already in progress.
                objects = list(deletable.select_for_update(skip_locked=True))
                count = len(objects)
                if count:
                    self.log_deletions(request, objects)
                    self.delete_queryset(request, self.get_queryset(request).filter(pk__in=[obj.pk for obj in objects]))
            self.message_user(request, f"{count} E-Mail(s) älter als {days} Tage wurden gelöscht.", messages.SUCCESS)
            return redirect(request.get_full_path())

        count = deletable.count()
        if not count:
            self.message_user(request, f"Keine löschbaren E-Mails älter als {days} Tage vorhanden. Gerade versendete E-Mails bleiben erhalten.", messages.INFO)
            return redirect(request.get_full_path())

        request.current_app = self.admin_site.name
        return TemplateResponse(request, 'admin/emails/outgoingemail/cleanup_confirmation.html', {
            **self.admin_site.each_context(request),
            'title': f"Alle Emails älter als {days} Tage löschen",
            'opts': self.model._meta,
            'days': days,
            'cutoff': cutoff,
            'count': count,
            'processing_count': old_emails.filter(status=OutgoingEmail.Status.PROCESSING).count(),
            'preview': deletable.order_by('created_at', 'pk')[:50],
            'action': action,
            'cleanup_token': token,
            'cancel_url': request.get_full_path(),
        })

    fieldsets = (
        ('Status & Metadaten', {
            'fields': (
                'status', 'template_key', 'recipient_email',
                'attempts', 'max_attempts', 'scheduled_at', 'expires_at',
                'worker_id', 'lease_expires_at', 'sent_at', 'created_at'
            )
        }),
        ('Fehlerprotokoll', {
            'fields': ('last_error',),
            'classes': ('collapse',),
        }),
        ('Inhalt', {
            'fields': ('subject', 'body_text', 'body_html'),
        }),
    )

    def get_fieldsets(self, request, obj=None):
        fieldsets = super().get_fieldsets(request, obj)
        if obj is None or not obj.has_sensitive_content:
            return fieldsets
        # Auch der Betreff kann ein Geheimnis tragen (z. B. den Bestätigungscode).
        hidden = {'fields': (), 'description': tr('admin_outgoing_email_sensitive_hidden')}
        return [(name, hidden if name == 'Inhalt' else options) for name, options in fieldsets]

    def get_search_results(self, request, queryset, search_term):
        results, may_have_duplicates = super().get_search_results(request, queryset, search_term)
        terms = search_term.split()
        if terms:
            # Betreffe geheimnistragender Mails sind nicht durchsuchbar (sonst Suche als Orakel).
            by_subject = queryset.exclude(template_key__in=SENSITIVE_TEMPLATE_KEYS)
            for term in terms:
                by_subject = by_subject.filter(subject__icontains=term)
            results = results | by_subject
        return results, may_have_duplicates

    @admin.display(description="Betreff")
    def subject_display(self, obj):
        return tr('admin_outgoing_email_subject_hidden') if obj.has_sensitive_content else obj.subject

    def has_add_permission(self, request):
        return False

    @admin.display(description="Status")
    def status_badge(self, obj):
        colors = {
            OutgoingEmail.Status.PENDING: ('#92400e', '#fef3c7'),      # amber
            OutgoingEmail.Status.PROCESSING: ('#1e40af', '#dbeafe'),   # blue
            OutgoingEmail.Status.SENT: ('#166534', '#dcfce7'),         # green
            OutgoingEmail.Status.FAILED: ('#991b1b', '#fee2e2'),       # red
            OutgoingEmail.Status.EXPIRED: ('#4b5563', '#f3f4f6'),      # gray
        }
        color, bg = colors.get(obj.status, ('#374151', '#f3f4f6'))
        return format_html(
            '<span style="display:inline-block;padding:3px 8px;border-radius:4px;'
            'font-size:12px;font-weight:600;color:{};background:{};">{}</span>',
            color, bg, obj.get_status_display()
        )

    @admin.display(description="Versuche")
    def attempts_display(self, obj):
        return f"{obj.attempts} / {obj.max_attempts}"
