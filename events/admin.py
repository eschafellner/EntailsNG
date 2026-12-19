from django import forms
from django.contrib import admin, messages
from django.core.exceptions import ValidationError
from django.db import transaction
from django.template.response import TemplateResponse
from django.utils import timezone
from django.utils.safestring import mark_safe
from configuration.cache import invalidate_active_event_cache
from configuration.translations import get_translation
from seating.models import SeatingPlan
from users.admin_filters import RegistrationRealNameFilter
from .models import Event, EventRegistration, TicketType
from .exceptions import EventFullError, EventLifecycleError
from .services import EventLifecycleService



def csv_safe(value):
    """Verhindert Formel-Injection in Excel (Security-Audit 2026-11, Härtung 40)."""
    if isinstance(value, str) and value[:1] in ('=', '+', '-', '@', '\t', '\r'):
        return "'" + value
    return value

class EventAdminForm(forms.ModelForm):
    clone_seating_from = forms.ModelChoiceField(
        queryset=SeatingPlan.objects.all(),
        required=False,
        label="📋 Sitzplan-Layout übernehmen von",
        help_text=(
            "Optional: Wähle eine bestehende Vorlage oder den Sitzplan eines vergangenen Events. "
            "Das Raumlayout (Wände, Türen, Tische, Sitzplatznummern) wird automatisch mit leeren/freien Plätzen "
            "für dieses Event kopiert."
        ),
    )
    clone_tickets_from = forms.ModelChoiceField(
        queryset=Event.objects.all(),
        required=False,
        label="🎟️ Ticket-Kategorien übernehmen von",
        help_text="Optional: Kopiert alle Ticket-Kategorien (Namen, Preise, Hinweise) eines anderen Events für dieses Event. Zahlungsfristen werden nicht übernommen und müssen neu gesetzt werden.",
    )

    class Meta:
        model = Event
        fields = '__all__'

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance and self.instance.pk and hasattr(self.instance, 'seating_plan') and self.instance.seating_plan:
            self.fields['clone_seating_from'].help_text = (
                f"ℹ️ Dieses Event hat bereits einen Sitzplan ('{self.instance.seating_plan.name}'). "
                f"Eine neue Auswahl hier ersetzt den aktuellen Plan durch eine frische Kopie des gewählten Layouts."
            )
        if self.instance and self.instance.pk and self.instance.ticket_types.exists():
            count = self.instance.ticket_types.count()
            self.fields['clone_tickets_from'].help_text = (
                f"ℹ️ Dieses Event hat bereits {count} Ticket-Kategorie(n). "
                f"Eine Auswahl hier kopiert zusätzliche Ticketkategorien aus dem gewählten Event hinzu."
            )
        if 'allow_unpaid_seat_overwrite' in self.fields:
            self.fields['allow_unpaid_seat_overwrite'].required = False

    def clean_allow_unpaid_seat_overwrite(self):
        val = self.cleaned_data.get('allow_unpaid_seat_overwrite')
        if val is None or val == '':
            if self.instance and self.instance.pk and self.instance.allow_unpaid_seat_overwrite is not None:
                return self.instance.allow_unpaid_seat_overwrite
            return True
        return val

    def clean_status(self):
        status = self.cleaned_data['status']
        old_status = (
            Event.objects.filter(pk=self.instance.pk).values_list('status', flat=True).first()
            if self.instance.pk else None
        )
        if status == Event.Status.REGISTRATION_OPEN and old_status != Event.Status.REGISTRATION_OPEN:
            raise forms.ValidationError(get_translation(
                'msg_event_open_use_action',
                'Bitte öffne die Anmeldung über die Aktion „Anmeldung öffnen“ in der Eventliste.',
            ))
        if status == Event.Status.FINISHED:
            if old_status != Event.Status.FINISHED:
                raise forms.ValidationError(get_translation(
                    'msg_event_finish_use_action',
                    'Bitte schließe die Veranstaltung über die Aktion „Veranstaltung abschließen“ in der Eventliste ab.',
                ))
        elif old_status == Event.Status.FINISHED:
            raise forms.ValidationError(get_translation(
                'msg_event_finish_no_reopen',
                'Eine abgeschlossene Veranstaltung kann nicht über dieses Formular wieder geöffnet werden.',
            ))
        return status

    def clean(self):
        cleaned_data = super().clean()
        if cleaned_data.get('status') == Event.Status.FINISHED and cleaned_data.get('is_active'):
            self.add_error('is_active', get_translation(
                'msg_event_finish_no_reactivate',
                'Eine abgeschlossene Veranstaltung kann nicht als aktive Hauptveranstaltung gesetzt werden.',
            ))
        return cleaned_data


class TicketTypeInline(admin.TabularInline):
    model = TicketType
    extra = 1


@admin.register(Event)
class EventAdmin(admin.ModelAdmin):
    form = EventAdminForm
    list_display = (
        'title',
        'status',
        'start_date',
        'end_date',
        'location',
        'max_guests',
        'registered_count',
        'last_payment_check',
        'is_active',
    )
    list_filter = ('status', 'is_active', 'start_date')
    search_fields = ('title', 'location')
    inlines = [TicketTypeInline]
    actions = ['action_open_registration', 'action_set_payment_check_now', 'action_finish_event']

    def has_delete_permission(self, request, obj=None):
        # F-024: Events mit Anmeldungen (Zahlungs-/Check-in-Historie) bleiben erhalten.
        if obj is not None and obj.registrations.exists():
            return False
        return super().has_delete_permission(request, obj)

    @admin.action(description="📋 Bereitschaft prüfen und Anmeldung öffnen", permissions=['change'])
    def action_open_registration(self, request, queryset):
        if queryset.count() != 1:
            self.message_user(
                request,
                get_translation('msg_event_open_select_one', 'Bitte wähle genau eine Veranstaltung aus.'),
                level=messages.ERROR,
            )
            return None

        event = queryset.get()
        if request.POST.get('confirm_open'):
            try:
                EventLifecycleService.open_registration(event.pk)
            except EventLifecycleError as exc:
                self.message_user(request, str(exc), level=messages.ERROR)
                event.refresh_from_db()
            else:
                self.message_user(
                    request,
                    get_translation('msg_event_open_success', 'Anmeldung für „{event_title}“ geöffnet.', event_title=event.title),
                    level=messages.SUCCESS,
                )
                return None

        report = EventLifecycleService.registration_readiness(event)
        return TemplateResponse(request, 'admin/events/open_registration.html', {
            **self.admin_site.each_context(request),
            'title': get_translation('event_open_title', 'Bereitschaftsprüfung vor Anmeldestart'),
            'event': event,
            'report': report,
            'opts': self.model._meta,
        })

    @admin.action(description="🏁 Veranstaltung abschließen", permissions=['change'])
    def action_finish_event(self, request, queryset):
        if queryset.count() != 1:
            self.message_user(
                request,
                get_translation('msg_event_finish_select_one', 'Bitte wähle genau eine Veranstaltung aus.'),
                level=messages.ERROR,
            )
            return None

        event = queryset.get()
        if not request.POST.get('confirm_finish'):
            if event.status in (Event.Status.DRAFT, Event.Status.CANCELLED):
                self.message_user(
                    request,
                    get_translation(
                        'msg_event_finish_invalid_status',
                        'Entwürfe und abgesagte Veranstaltungen können nicht abgeschlossen werden.',
                    ),
                    level=messages.ERROR,
                )
                return None
            from tournaments.models import Tournament
            open_tournaments = event.tournaments.exclude(
                status__in=[Tournament.Status.FINISHED, Tournament.Status.CANCELLED]
            ).order_by('title')
            return TemplateResponse(request, 'admin/events/finish_event.html', {
                **self.admin_site.each_context(request),
                'title': get_translation('event_finish_title', 'Veranstaltung abschließen'),
                'event': event,
                'open_tournaments': open_tournaments,
                'opts': self.model._meta,
            })

        try:
            _, archived_count = EventLifecycleService.finish_event(event.pk)
        except EventLifecycleError as exc:
            self.message_user(request, str(exc), level=messages.ERROR)
        else:
            self.message_user(
                request,
                get_translation(
                    'msg_event_finish_success',
                    'Veranstaltung „{event_title}“ abgeschlossen. {count} Teams archiviert.',
                    event_title=event.title,
                    count=archived_count,
                ),
                level=messages.SUCCESS,
            )
        return None

    @admin.action(permissions=['change'], description="🏦 Letzten Kontocheck für ausgewählte Events auf JETZT setzen")
    def action_set_payment_check_now(self, request, queryset):
        now = timezone.now()
        updated = queryset.update(last_payment_check=now)
        invalidate_active_event_cache()
        self.message_user(
            request,
            f"Zeitpunkt des letzten Kontochecks für {updated} Event(s) auf {now.strftime('%d.%m.%Y, %H:%M Uhr')} gesetzt.",
            level=messages.SUCCESS,
        )

    @admin.display(description="Ang. Teilnehmer")
    def registered_count(self, obj):
        return obj.registrations.count()

    def changelist_view(self, request, extra_context=None):
        _check_overbooking(request)
        return super().changelist_view(request, extra_context=extra_context)

    def save_model(self, request, obj, form, change):
        super().save_model(request, obj, form, change)
        source_plan = form.cleaned_data.get('clone_seating_from')
        if source_plan:
            if hasattr(obj, 'seating_plan') and obj.seating_plan:
                obj.seating_plan.delete()
            cloned = source_plan.clone_for_event(
                new_event=obj,
                new_name=f"{source_plan.name} ({obj.title})"
            )
            messages.success(
                request,
                f"🎉 Sitzplan-Layout '{source_plan.name}' wurde erfolgreich mit {cloned.cells.count()} leeren Kacheln für '{obj.title}' eingerichtet!"
            )

        source_ticket_event = form.cleaned_data.get('clone_tickets_from')
        if source_ticket_event:
            copied_count = 0
            for tt in source_ticket_event.ticket_types.all():
                TicketType.objects.create(
                    event=obj,
                    name=tt.name,
                    price=tt.price,
                    description=tt.description,
                    is_active=tt.is_active,
                )
                copied_count += 1
            if copied_count > 0:
                messages.success(
                    request,
                    f"🎟️ {copied_count} Ticket-Kategorie(n) von '{source_ticket_event.title}' erfolgreich für '{obj.title}' übernommen!"
                )

    def save_related(self, request, form, formsets, change):
        super().save_related(request, form, formsets, change)
        obj = form.instance
        # Inlines sind erst jetzt gespeichert. Ein Standardticket nur ohne Kategorien anlegen.
        if not obj.ticket_types.exists():
            TicketType.objects.create(
                event=obj,
                name="Standard",
                price=obj.price,
                description="",
                is_active=True,
            )



@admin.register(TicketType)
class TicketTypeAdmin(admin.ModelAdmin):
    list_display = ('name', 'event', 'price', 'is_active')
    list_filter = ('event', 'is_active')


class EventRegistrationAdminForm(forms.ModelForm):
    class Meta:
        model = EventRegistration
        fields = '__all__'

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.instance.created_by_staff = True

    def clean(self):
        data = super().clean()
        event = data.get('event')
        status = data.get('payment_status')
        old = EventRegistration.objects.filter(pk=self.instance.pk).first() if self.instance.pk else None
        consumes_place = not old or old.payment_status == EventRegistration.PaymentStatus.CANCELLED or (event and old.event_id != event.pk)
        if event and status != EventRegistration.PaymentStatus.CANCELLED and consumes_place:
            event = Event.objects.get(pk=event.pk)
            if event.is_full:
                raise forms.ValidationError(f"Die Veranstaltung '{event.title}' ist bereits ausgebucht.")
        return data


@admin.register(EventRegistration)
class EventRegistrationAdmin(admin.ModelAdmin):
    form = EventRegistrationAdminForm

    def changeform_view(self, request, object_id=None, form_url='', extra_context=None):
        if request.method != 'POST':
            return super().changeform_view(request, object_id, form_url, extra_context)
        from django.contrib.auth import get_user_model
        from django.shortcuts import redirect
        try:
            with transaction.atomic():
                previous = self.get_object(request, object_id) if object_id else None
                # Use the same User -> Event -> Registration order as the services.
                id_field = forms.IntegerField(min_value=1, max_value=2**63 - 1, required=False)
                user_ids = {previous.user_id} if previous else set()
                event_ids = {previous.event_id} if previous else set()
                for key, targets in [('user', user_ids), ('event', event_ids)]:
                    try:
                        value = id_field.clean(request.POST.get(key))
                    except forms.ValidationError:
                        continue  # The ModelForm reports invalid input.
                    if value:
                        targets.add(value)
                list(get_user_model().objects.select_for_update(no_key=True).filter(pk__in=user_ids).order_by('pk'))
                list(Event.objects.select_for_update().filter(pk__in=event_ids).order_by('pk'))
                if previous:
                    EventRegistration.objects.select_for_update().get(pk=previous.pk)
                return super().changeform_view(request, object_id, form_url, extra_context)
        except (EventFullError, ValidationError) as exc:
            # ValidationError: PaymentService lehnt ab, z. B. bei einem gelöschten Account.
            text = ' '.join(exc.messages) if isinstance(exc, ValidationError) else str(exc)
            self.message_user(request, text, level=messages.ERROR)
            return redirect(request.path)

    def get_readonly_fields(self, request, obj=None):
        fields = super().get_readonly_fields(request, obj)
        from seating.models import ClanSeatHold
        if obj and ClanSeatHold.objects.filter(funded_registration=obj).exists():
            return tuple(dict.fromkeys((*fields, 'user', 'event', 'ticket_type', 'booking_price', 'payment_status', 'paid_amount')))
        return fields

    def has_delete_permission(self, request, obj=None):
        from seating.models import ClanSeatHold
        if obj and ClanSeatHold.objects.filter(funded_registration=obj).exists():
            return False
        return super().has_delete_permission(request, obj)

    list_display = (
        'user',
        'real_name',
        'short_code',
        'event',
        'ticket_type',
        'booking_price',
        'payment_status_badge',
        'check_in_badge',  # <-- NEU: Badge für Check-in
        'assigned_seat',
        'created_at',
    )
    list_filter = (
        'event',
        'is_checked_in',
        'payment_status',
        'ticket_type',
        RegistrationRealNameFilter,
    )  # <-- NEU: Filter nach Check-in
    search_fields = ('user__username', 'user__first_name', 'user__last_name', 'short_code')
    readonly_fields = ('short_code', 'checkin_token', 'assigned_seat_picker', 'checked_in_at', 'paid_at', 'cancelled_at')
    actions = ['action_mark_as_paid', 'action_check_in_guests', 'action_check_out_guests', 'export_as_csv']

    def get_queryset(self, request):
        return super().get_queryset(request).select_related('clan_funding__payment')

    def formfield_for_foreignkey(self, db_field, request, **kwargs):
        if db_field.name == "ticket_type":
            object_id = request.resolver_match.kwargs.get('object_id') if request.resolver_match else None
            if object_id:
                try:
                    reg = self.get_object(request, object_id)
                    if reg and reg.event:
                        kwargs["queryset"] = TicketType.objects.filter(event=reg.event)
                except Exception:
                    pass
            else:
                active = Event.objects.get_active()
                if active:
                    kwargs["queryset"] = TicketType.objects.filter(event=active)
        return super().formfield_for_foreignkey(db_field, request, **kwargs)


    @admin.action(permissions=['view'], description="📊 CSV-Export für Kasse / Einlass (Excel-kompatibel)")
    def export_as_csv(self, request, queryset):
        import csv
        from django.http import HttpResponse

        response = HttpResponse(content_type='text/csv; charset=utf-8')
        response['Content-Disposition'] = 'attachment; filename="teilnehmerliste.csv"'
        response.write('\ufeff'.encode('utf-8'))

        writer = csv.writer(response, delimiter=';')
        safe_row = lambda row: writer.writerow([csv_safe(value) for value in row])  # noqa: E731
        safe_row([
            'Username',
            'Ticket-Code',
            'Vorname',
            'Nachname',
            'E-Mail',
            'Veranstaltung',
            'Ticket',
            'Bezahlstatus',
            'Sitzplatz',
            'Eingecheckt',
            'Check-in Zeit',
            'Angemeldet am',
            'Clan-Zahlungsreferenz (zugeordneter Ticketanteil)',
        ])

        for reg in queryset.select_related('user', 'event', 'ticket_type', 'clan_funding__payment').prefetch_related('seats'):
            seat = reg.seats.first()
            seat_label = (
                seat.seat_label or f'Pos ({seat.x},{seat.y})'
                if seat
                else 'Kein Platz'
            )
            checked_in_time = (
                reg.checked_in_at.strftime('%Y-%m-%d %H:%M:%S')
                if reg.checked_in_at
                else ''
            )

            safe_row([
                reg.user.username,
                reg.short_code,
                reg.user.first_name,
                reg.user.last_name,
                reg.user.email,
                reg.event.title,
                reg.ticket_type.name if reg.ticket_type else 'Standard',
                reg.get_payment_status_display(),
                seat_label,
                'Ja' if reg.is_checked_in else 'Nein',
                checked_in_time,
                reg.created_at.strftime('%Y-%m-%d %H:%M:%S'),
                reg.clan_funding.payment.reference if hasattr(reg, 'clan_funding') else '',
            ])

        return response

    @transaction.atomic
    def save_model(self, request, obj, form, change):
        """Prüft Orga-Sperren, Check-in und Zahlungsstatus unter derselben Usersperre."""
        from django.contrib.auth import get_user_model
        owner = get_user_model().objects.select_for_update(no_key=True).get(pk=obj.user_id)
        if owner.is_banned and obj.is_checked_in:
            messages.error(request, get_translation('ban_checkin_failed'))
            obj.is_checked_in = False
            obj.checked_in_at = None
        became_paid = (
            obj.payment_status == EventRegistration.PaymentStatus.PAID
            and (not change or 'payment_status' in form.changed_data)
        )
        became_cancelled = (
            obj.payment_status == EventRegistration.PaymentStatus.CANCELLED
            and (not change or 'payment_status' in form.changed_data)
        )

        if obj.is_checked_in and obj.payment_status != EventRegistration.PaymentStatus.PAID:
            messages.error(
                request,
                f"Check-in für '{obj.user.username}' verweigert: Die Anmeldung ist nicht bezahlt (Status: {obj.get_payment_status_display()})."
            )
            obj.is_checked_in = False
            obj.checked_in_at = None
        elif obj.is_checked_in and not obj.checked_in_at:
            obj.checked_in_at = timezone.now()
        elif not obj.is_checked_in:
            obj.checked_in_at = None

        # Preserve the database payment state until the service checks the transition.
        if became_paid:
            previous = EventRegistration.objects.select_for_update().filter(pk=obj.pk).first() if change else None
            obj.payment_status = previous.payment_status if previous else EventRegistration.PaymentStatus.UNPAID
        super().save_model(request, obj, form, change)

        if became_paid:
            try:
                obj.mark_as_paid(amount=obj.paid_amount or None, send_email=True)
                self.message_user(
                    request,
                    f"Zahlungsbestätigung für '{obj.user.username}' wurde erfolgreich verbucht und per E-Mail versendet.",
                    level=messages.SUCCESS,
                )
            except EventFullError:
                raise  # Roll back the complete admin form transaction.
        elif became_cancelled:
            obj.mark_as_cancelled()
        else:
            from seating.services import sync_seat_status_with_payment
            sync_seat_status_with_payment(obj)

    @admin.action(permissions=['change'], description="💶 Ausgewählte Anmeldungen als BEZAHLT markieren (inkl. E-Mail)")
    def action_mark_as_paid(self, request, queryset):
        success_count = 0
        skipped_count = 0
        for reg in queryset:
            if reg.payment_status != EventRegistration.PaymentStatus.PAID:
                try:
                    reg.mark_as_paid(send_email=True)
                    success_count += 1
                except EventFullError as e:
                    skipped_count += 1
                    self.message_user(request, str(e), level=messages.ERROR)
                except ValidationError as e:
                    skipped_count += 1
                    self.message_user(request, f"{reg.short_code}: {' '.join(e.messages)}", level=messages.ERROR)
        if success_count > 0:
            self.message_user(
                request,
                f"{success_count} Anmeldung(en) erfolgreich als bezahlt markiert und Zahlungsbestätigung per E-Mail versendet.",
                level=messages.SUCCESS,
            )
        elif skipped_count == 0:
            self.message_user(
                request,
                "Alle ausgewählten Anmeldungen waren bereits als bezahlt markiert.",
                level=messages.INFO,
            )


    @admin.display(description="Name", ordering="user__last_name")
    def real_name(self, obj):
        return obj.user.get_full_name() or '—'

    @admin.display(description="Einlass-Status", ordering="is_checked_in")
    def check_in_badge(self, obj):
        """Rendert ein Badge für den Check-in Status"""
        if obj.is_checked_in:
            time_str = (
                obj.checked_in_at.strftime("%H:%M")
                if obj.checked_in_at
                else ""
            )
            return mark_safe(
                f'<span style="background-color: #dbeafe; color: #1e40af; padding: 3px 8px; border-radius: 12px; font-weight: bold; font-size: 12px; display: inline-flex; align-items: center; gap: 4px;">'
                f'🎧 Eingecheckt {f"({time_str})" if time_str else ""}</span>'
            )
        else:
            return mark_safe(
                '<span style="background-color: #f3f4f6; color: #6b7280; padding: 3px 8px; border-radius: 12px; font-weight: bold; font-size: 12px;">'
                '⏳ Ausstehend</span>'
            )

    @admin.action(permissions=['change'], description="🎧 Ausgewählte Gäste EINCHECKENT")
    def action_check_in_guests(self, request, queryset):
        from django.core.exceptions import ValidationError
        success_count = 0
        failed_users = []

        for reg in queryset:
            try:
                reg.check_in()
                success_count += 1
            except ValidationError as exc:
                failed_users.append(f'{reg.user.username}: {"; ".join(exc.messages)}')

        if success_count > 0:
            self.message_user(
                request, f"{success_count} Gäste erfolgreich eingecheckt!", level=messages.SUCCESS
            )
        if failed_users:
            self.message_user(
                request,
                f"Check-in für folgende {len(failed_users)} Gast/Gäste verweigert: {', '.join(failed_users)}.",
                level=messages.ERROR
            )

    @admin.action(permissions=['change'], description="⏳ Ausgewählten Check-in RÜCKGÄNGIG machen")
    def action_check_out_guests(self, request, queryset):
        for reg in queryset:
            reg.check_out()
        self.message_user(
            request,
            f"Check-in für {queryset.count()} Gäste wieder aufgehoben.",
        )


    @admin.display(description="Sitzplatz")
    def assigned_seat(self, obj):
        seat = obj.seats.first()
        if seat:
            return f"🪑 {seat.seat_label or f'Pos ({seat.x},{seat.y})'}"
        return "Kein Platz"

    @admin.display(description="Sitzplatz-Zuweisung")
    def assigned_seat_picker(self, obj):
        """Rendert den aktuellen Platz + Buttons für Auswahl & Löschen"""
        if not obj.pk:
            return "Bitte speichere die Anmeldung zuerst ab."

        current_seat = obj.seats.first()
        seat_text = (
            f"🪑 {current_seat.seat_label or f'Pos ({current_seat.x},{current_seat.y})'}"
            if current_seat
            else "Kein Sitzplatz zugewiesen"
        )

        has_plan = (
            hasattr(obj.event, "seating_plan") and bool(obj.event.seating_plan)
        )

        if not has_plan:
            return f"{seat_text} (Für dieses Event existiert noch kein Sitzplan)"

        from django.template.loader import render_to_string
        context = {
            'obj': obj,
            'current_seat': current_seat,
            'seat_text': seat_text,
            'has_plan': has_plan,
            'event_id': obj.event.id if obj.event else None,
        }
        return mark_safe(render_to_string('admin/events/assigned_seat_picker.html', context))


    @admin.display(description="Bezahlstatus", ordering="payment_status")
    def payment_status_badge(self, obj):
        if obj.payment_status == EventRegistration.PaymentStatus.PAID:
            return mark_safe(
                '<span style="background-color: #dcfce7; color: #166534; padding: 3px 8px; border-radius: 12px; font-weight: bold; font-size: 12px; display: inline-flex; align-items: center; gap: 4px;">'
                '✔ Bezahlt</span>'
            )
        elif obj.payment_status == EventRegistration.PaymentStatus.UNPAID:
            return mark_safe(
                '<span style="background-color: #fee2e2; color: #991b1b; padding: 3px 8px; border-radius: 12px; font-weight: bold; font-size: 12px; display: inline-flex; align-items: center; gap: 4px;">'
                '✖ Offen</span>'
            )
        else:
            return mark_safe(
                f'<span style="background-color: #f3f4f6; color: #374151; padding: 3px 8px; border-radius: 12px; font-weight: bold; font-size: 12px;">'
                f'{obj.get_payment_status_display()}</span>'
            )


def _check_overbooking(request):
    from seating.clan_payments import reserved_ticket_count
    overbooked_events = []
    for event in Event.objects.filter(is_active=True):
        if event.effective_status in [Event.Status.FINISHED, Event.Status.CANCELLED]:
            continue
        if not event.max_guests:
            continue
        # Wie Event.is_full: aktive (nicht stornierte) Anmeldungen plus reservierte Clan-Tickets.
        booked = event.active_registrations_count + reserved_ticket_count(event.pk)
        if booked > event.max_guests:
            overbooked_events.append(
                f"'{event.title}' ({booked}/{event.max_guests} Plätze)"
            )

    if overbooked_events:
        messages.warning(
            request,
            f"⚠️ Achtung! Es wurden mehr Plätze gebucht als Kapazität vorhanden: "
            f"{', '.join(overbooked_events)}. Bitte prüfen!",
        )
