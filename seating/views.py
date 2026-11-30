import json
import logging

from django.contrib.admin.views.decorators import staff_member_required
from django.contrib.auth.decorators import login_required
from django.db import IntegrityError, transaction
from django.http import JsonResponse, HttpResponseForbidden
from django.shortcuts import get_object_or_404, render
from django.views.decorators.http import require_POST

from clans.models import Clan, ClanMembership
from configuration.cache import invalidate_event_capacity_cache
from configuration.translations import get_translation
from events.models import Event, EventRegistration
from .models import SeatingCell, SeatingPlan
from .services import SeatingPlanService, SeatingPlanValidationError

from .clan_services import (ClanSeatError, seating_write, update_selection,
    selection_status, open_holds, check_clan_access, release_holds, clan_seats_enabled)
from .models import ClanSeatHold

logger = logging.getLogger(__name__)


def _json_positive_integer(value):
    if isinstance(value, str) and len(value) <= 19 and value.isascii() and value.isdecimal():
        value = int(value)
    if type(value) is not int or not 0 < value <= 2**63 - 1:
        raise ValueError('Positive integer required')
    return value


def seating_plan_view(request):
    """Rendert die öffentliche Sitzplanseite für das aktive Event."""
    event = Event.objects.get_active()
    return render(request, 'seating/seating.html', {'event': event})


@staff_member_required
def seating_editor(request, plan_id):
    """Rendert die Editor-Spezialseite für Admins/Staff"""
    plan = get_object_or_404(SeatingPlan, pk=plan_id)

    # Alle bestehenden Kacheln als Dictionary laden
    cells_data = list(
        plan.cells.values(
            'x',
            'y',
            'cell_type',
            'seat_label',
            'text_label',
            'reservation_status',
        )
    )

    context = {
        'plan': plan,
        'cells_data': cells_data,
    }
    return render(request, 'seating/editor.html', context)


@staff_member_required
@require_POST
def save_seating_plan(request, plan_id):
    """Speichert das geänderte Raster per AJAX-Call über den SeatingPlanService."""
    if not request.user.has_perm('seating.change_seatingplan'):
        return JsonResponse({'status': 'error', 'message': 'Keine Berechtigung zum Bearbeiten von Sitzplänen.'}, status=403)

    plan = get_object_or_404(SeatingPlan, pk=plan_id)

    try:
        data = json.loads(request.body)
        if not isinstance(data, dict):
            return JsonResponse({'status': 'error', 'message': 'Ungültiges JSON: Objekt erwartet.'}, status=400)
        if 'cells' not in data:
            return JsonResponse({'status': 'error', 'message': 'Ungültige Anfrage: "cells" fehlt im Payload.'}, status=400)
        cells_to_save = data['cells']
        if not isinstance(cells_to_save, list):
            return JsonResponse({'status': 'error', 'message': 'Ungültiges Format: "cells" muss eine Liste sein.'}, status=400)
        expected_version = data.get('version')
    except (json.JSONDecodeError, AttributeError):
        return JsonResponse({'status': 'error', 'message': 'Ungültiges JSON übermittelt.'}, status=400)

    try:
        success, message = SeatingPlanService.save_grid(
            plan, cells_to_save, expected_version=expected_version
        )
        return JsonResponse({
            'status': 'success',
            'message': message,
            'version': plan.version,
        })
    except SeatingPlanValidationError as e:
        return JsonResponse({'status': 'error', 'message': str(e)}, status=400)
    except Exception as e:
        logger.error("Interner Fehler beim Speichern des Sitzplans (ID: %s): %s", plan_id, e, exc_info=True)
        return JsonResponse({'status': 'error', 'message': 'Beim Speichern des Sitzplans ist ein interner Fehler aufgetreten.'}, status=500)


def get_event_seating_api(request, event_id):
    """
    Liefert den Sitzplan einer Veranstaltung inkl. Belegung, dynamischem Bezahlstatus & Check-in-Status als JSON.
    Datenschutz / DSGVO:
    Personenbezogene Daten (Benutzername, Clan-Name, Check-in-Status) werden NUR an eingeloggte Benutzer ausgeliefert.
    Nicht eingeloggte Besucher sehen ausschließlich den aggregierten Status (FREE, PRE_RESERVED, RESERVED, BLOCKED).
    """
    try:
        plan = SeatingPlan.objects.select_related('event').get(event_id=event_id)
    except SeatingPlan.DoesNotExist:
        return JsonResponse(
            {
                'status': 'error',
                'error':'Kein Sitzplan für diese Veranstaltung vorhanden.',
                'message': 'Kein Sitzplan für diese Veranstaltung vorhanden.',
            },
            status=404,
        )

    is_authenticated = request.user.is_authenticated
    # F-025: Namen, Clans und Check-in nur bei veröffentlichten Events (Staff immer);
    # sonst nur Belegt/Frei. Der eigene Platz bleibt erkennbar.
    show_names = bool(is_authenticated and plan.event and plan.event.participation_visible_to(request.user))
    user_clan_map = {}
    current_user_clan_name = None
    user_clan_id = None

    cells_qs = plan.cells.select_related('registration__user').order_by('y', 'x')

    if is_authenticated:
        # Performance: Nur User-IDs sammeln, die tatsächlich auf diesem Saalplan platziert sind + aktueller User
        seated_user_ids = {
            c.registration.user_id
            for c in cells_qs
            if c.registration and c.registration.user_id
        }
        seated_user_ids.add(request.user.id)

        if seated_user_ids:
            active_memberships = ClanMembership.objects.filter(
                user_id__in=seated_user_ids,
                status=ClanMembership.Status.ACCEPTED
            ).values('user_id', 'clan__name', 'clan_id')

            for m in active_memberships:
                user_clan_map[m['user_id']] = m['clan__name']
                if m['user_id'] == request.user.id:
                    user_clan_id = m['clan_id']

        current_user_clan_name = user_clan_map.get(request.user.id)

    seat_selection_open = bool(plan.event and plan.event.is_seat_selection_open)
    hold_map = {h.cell_id: h for h in open_holds(event_id).select_related('allocation__clan', 'payment')}
    cells = []
    for c in cells_qs:
        username = None
        clan_name = None
        is_checked_in = False

        # Dynamische Statusbestimmung für das Frontend:
        if c.reservation_status == SeatingCell.ReservationStatus.BLOCKED:
            computed_status = 'BLOCKED'
        elif c.registration and c.registration.event_id == plan.event_id:
            if show_names or (is_authenticated and c.registration.user_id == request.user.id):
                user = c.registration.user
                username = user.username if user else None
                if user:
                    clan_name = user_clan_map.get(user.id)
                is_checked_in = c.registration.is_checked_in

            # Differenzierung: Bezahlt vs. Vorgemerkt (Unbezahlt)
            if (
                c.registration.payment_status
                == EventRegistration.PaymentStatus.PAID
            ):
                computed_status = 'RESERVED'  # Rot / Belegt
            else:
                computed_status = 'PRE_RESERVED'  # Gelb / Vorreserviert
        else:
            computed_status = 'FREE'  # Grün / Frei

        hold = hold_map.get(c.pk)
        if hold and computed_status == 'FREE':
            computed_status = ('CLAN_PAID' if hold.payment.status == 'PAID' else 'CLAN_PAYMENT_PENDING') if hold.payment_id else 'CLAN_HELD'
        cells.append({
            'id': c.pk,
            'hold_clan_id': hold.allocation.clan_id if hold else None,
            'hold_tooltip': get_translation('clan_payment_paid_tooltip' if hold.payment.status == 'PAID' else 'clan_payment_pending_tooltip', clan=hold.allocation.clan.name) if hold and hold.payment_id else None,
            'hold_clan_name': hold.allocation.clan.name if hold else None,
            'hold_clan_logo': hold.allocation.clan.logo.url if hold and hold.allocation.clan.logo else None,
            'hold_clan_tag': (hold.allocation.clan.tag or hold.allocation.clan.name[:2]) if hold else None,
            'can_claim_hold': bool(seat_selection_open and hold and not hold.payment_id and is_authenticated and user_clan_id == hold.allocation.clan_id),
            'x': c.x,
            'y': c.y,
            'cell_type': c.cell_type,
            'seat_label': c.seat_label,
            'text_label': c.text_label,
            'status': computed_status,
            'occupied_by': username,
            'clan_name': clan_name,
            'is_checked_in': is_checked_in,
        })

    selection = None
    if request.GET.get('clan'):
        try:
            clan_id = int(request.GET['clan'])
        except (ValueError, TypeError):
            return JsonResponse({'status': 'error', 'message': get_translation('clan_seat_invalid')}, status=400)
        clan = get_object_or_404(Clan, pk=clan_id)
        if not clan.is_admin(request.user):
            return JsonResponse({'status': 'error', 'message': get_translation('clan_seat_permission')}, status=403)
        selection = selection_status(clan, plan.event)
    return JsonResponse({
        'clan_selection': selection,
        'status': 'success',
        'plan_id': plan.id,
        'name': plan.name,
        'columns': plan.columns,
        'rows': plan.rows,
        'user_clan_name': current_user_clan_name,
        'seat_selection_open': seat_selection_open,
        'seat_selection_closed_message': get_translation('msg_seat_selection_closed')
            if plan.event and plan.event.effective_status == Event.Status.RUNNING else None,
        'cells': cells,
    })


@login_required
@require_POST
@seating_write
def reserve_seat_api(request, event_id):
    """API fürs Frontend:

    Ermöglicht einem angemeldeten User, sich genau EINEN freien Platz
    auszusuchen. Falls bereits ein Platz reserviert wurde, wird dieser
    automatisch freigegeben. Transaktionssicher mit DB-Locks.
    """
    try:
        data = json.loads(request.body)
        if not isinstance(data, dict):
            raise ValueError('JSON object required')
        x = _json_positive_integer(data.get('x'))
        y = _json_positive_integer(data.get('y'))
    except (json.JSONDecodeError, UnicodeDecodeError, ValueError, TypeError):
        return JsonResponse({'status': 'error', 'message': 'Ungültige Koordinaten übermittelt.'}, status=400)

    try:
        # 1. Prüfen, ob der User für das Event angemeldet ist (zentraler Sperrpunkt mit DB-Lock)
        from django.contrib.auth import get_user_model
        get_user_model().objects.select_for_update().get(pk=request.user.pk)
        Event.objects.select_for_update().get(pk=event_id)
        registration = EventRegistration.objects.select_for_update().get(
            event_id=event_id, user=request.user
        )
    except Event.DoesNotExist:
        return JsonResponse({'status': 'error', 'message': get_translation('msg_event_not_found')}, status=404)
    except EventRegistration.DoesNotExist:
        return JsonResponse(
            {
                'status': 'error',
                'message': 'Du bist für diese Veranstaltung nicht angemeldet.',
            },
            status=403,
        )

    try:
        # 2. Ziel-Sitzplatz mit DB-Lock holen (select_for_update)
        cell = SeatingCell.objects.select_for_update().get(
            plan__event_id=event_id, x=x, y=y
        )
    except SeatingCell.DoesNotExist:
        return JsonResponse(
            {'status': 'error', 'message': 'Ungültiger Sitzplatz.'}, status=404
        )

    try:
        # 3. Vorab-Prüfung: Ist der Zielplatz überhaupt reservierbar?
        can_res, err_msg = cell.can_reserve_for_user(registration)
        if not can_res:
            transaction.set_rollback(True)
            return JsonResponse({'status': 'error', 'message': err_msg}, status=400)

        # 4. Bisherige Sitzplätze des Users mit DB-Lock freigeben
        previous_seats = list(
            SeatingCell.objects.select_for_update().filter(
                plan__event_id=event_id, registration=registration
            )
        )
        for prev in previous_seats:
            if prev.pk != cell.pk:
                prev.registration = None
                prev.reservation_status = SeatingCell.ReservationStatus.FREE
                prev.save(update_fields=['registration', 'reservation_status'])

        # 5. Neuen Platz über die Geschäftslogik reservieren
        success, message = cell.reserve_for_user(registration)
        if success:
            invalidate_event_capacity_cache(event_id)
            return JsonResponse({'status': 'success', 'message': message})
        else:
            transaction.set_rollback(True)
            return JsonResponse({'status': 'error', 'message': message}, status=400)

    except IntegrityError as ie:
        transaction.set_rollback(True)
        logger.warning("IntegrityError in reserve_seat_api: %s", ie)
        return JsonResponse(
            {
                'status': 'error',
                'message': get_translation(
                    'msg_seat_one_per_user',
                    'Platzreservierung fehlgeschlagen: Jeder Teilnehmer kann nur einen Sitzplatz belegen.',
                ),
            },
            status=400,
        )
    except Exception as e:
        transaction.set_rollback(True)
        logger.exception("Fehler in reserve_seat_api: %s", e)
        return JsonResponse(
            {
                'status': 'error',
                'message': get_translation(
                    'msg_seat_action_failed',
                    'Die Aktion konnte nicht ausgeführt werden. Bitte versuche es erneut.',
                ),
            },
            status=500,
        )


@login_required
@require_POST
@seating_write
def release_seat_api(request, event_id):
    """
    API fürs Frontend:
    Ermöglicht einem angemeldeten User, seinen aktuell reservierten Platz wieder freizugeben.
    """
    try:
        registration = EventRegistration.objects.select_for_update().get(
            event_id=event_id, user=request.user
        )
    except EventRegistration.DoesNotExist:
        return JsonResponse(
            {
                'status': 'error',
                'message': get_translation(
                    'msg_seat_not_registered',
                    'Du bist für diese Veranstaltung nicht angemeldet.',
                ),
            },
            status=403,
        )

    try:
        # Finde den aktuellen Platz des Users mit DB-Lock
        cell = SeatingCell.objects.select_for_update().filter(
            plan__event_id=event_id, registration=registration
        ).first()

        if not cell:
            return JsonResponse(
                {
                    'status': 'error',
                    'message': get_translation(
                        'msg_seat_none_reserved',
                        'Du hast aktuell keinen Sitzplatz reserviert.',
                    ),
                },
                status=400,
            )

        # Freigabe-Methode des Modells aufrufen
        success, message = cell.release_seat(registration=registration)
        if success:
            invalidate_event_capacity_cache(event_id)
            return JsonResponse({
                'status': 'success',
                'message': get_translation(
                    'msg_seat_released_success',
                    'Sitzplatz erfolgreich freigegeben.',
                ),
            })
        else:
            transaction.set_rollback(True)
            return JsonResponse(
                {'status': 'error', 'message': message}, status=400
            )

    except Exception as e:
        transaction.set_rollback(True)
        logger.exception("Fehler in release_seat_api: %s", e)
        return JsonResponse(
            {
                'status': 'error',
                'message': get_translation(
                    'msg_seat_release_error',
                    'Die Freigabe konnte nicht durchgeführt werden. Bitte versuche es erneut.',
                ),
            },
            status=500,
        )


@staff_member_required
@require_POST
@seating_write
def admin_assign_seat(request):
    """
    API für Admins:
    Weist einem Benutzer gezielt einen Sitzplatz zu mit strikter Validierung von Zelltyp, Sperrstatus und Belegung.
    """
    if not request.user.has_perm('seating.change_seatingcell'):
        return JsonResponse({'status': 'error', 'message': 'Keine Berechtigung zum Zuweisen von Sitzplätzen.'}, status=403)

    try:
        data = json.loads(request.body)
        if not isinstance(data, dict):
            return JsonResponse({'status': 'error', 'message': 'Ungültiges JSON: Objekt erwartet.'}, status=400)
        registration_id = int(data.get('registration_id'))
        x = int(data.get('x'))
        y = int(data.get('y'))
        raw_force = data.get('force', False)
        force = raw_force in (True, 'true', 'True', 1, '1')
    except (json.JSONDecodeError, ValueError, TypeError, AttributeError):
        return JsonResponse(
            {'status': 'error', 'message': 'Ungültige oder unvollständige Parameter übergeben.'},
            status=400,
        )

    try:
        from django.contrib.auth import get_user_model
        user_id, event_id = EventRegistration.objects.values_list('user_id', 'event_id').get(pk=registration_id)
        get_user_model().objects.select_for_update().get(pk=user_id)
        Event.objects.select_for_update().get(pk=event_id)
        registration = EventRegistration.objects.select_for_update().get(pk=registration_id)
    except EventRegistration.DoesNotExist:
        return JsonResponse({'status': 'error', 'message': 'Anmeldung nicht gefunden.'}, status=404)

    if registration.payment_status == EventRegistration.PaymentStatus.CANCELLED:
        return JsonResponse(
            {'status': 'error', 'message': 'Zuweisung fehlgeschlagen: Die Anmeldung wurde storniert.'},
            status=400,
        )

    if ClanSeatHold.objects.filter(funded_registration=registration).exists():
        return JsonResponse({'status': 'error', 'message': get_translation('clan_payment_managed_hint')}, status=400)

    try:
        plan = SeatingPlan.objects.get(event=registration.event)
    except SeatingPlan.DoesNotExist:
        return JsonResponse({'status': 'error', 'message': 'Kein Sitzplan für diese Veranstaltung vorhanden.'}, status=404)

    try:
        # 1. Zielzelle mit DB-Lock laden
        target_cell = SeatingCell.objects.select_for_update().filter(plan=plan, x=x, y=y).first()
        if not target_cell:
            return JsonResponse(
                {'status': 'error', 'message': 'Ziel-Kachel existiert nicht auf diesem Sitzplan.'},
                status=404,
            )

        # 2. Prüfen, ob die Zielkachel überhaupt ein Sitzplatz ist
        if target_cell.cell_type != SeatingCell.CellType.SEAT:
            return JsonResponse(
                {
                    'status': 'error',
                    'message': f'Zuweisung fehlgeschlagen: Die gewählte Kachel ist kein Sitzplatz (Typ: {target_cell.get_cell_type_display()}).',
                },
                status=400,
            )

        # 3. Prüfen, ob der Platz gesperrt ist
        if target_cell.reservation_status == SeatingCell.ReservationStatus.BLOCKED and not force:
            return JsonResponse(
                {
                    'status': 'error',
                    'message': f"Platz '{target_cell.seat_label or f'Pos ({x},{y})'}' ist gesperrt (Status: Blockiert).",
                },
                status=400,
            )

        # 4. Prüfen, ob der Platz bereits von einem anderen Gast belegt ist
        if target_cell.registration and target_cell.registration != registration and not force:
            occupied_username = target_cell.registration.user.username
            return JsonResponse(
                {
                    'status': 'error',
                    'message': f"Platz '{target_cell.seat_label or f'Pos ({x},{y})'}' ist bereits von '{occupied_username}' belegt.",
                },
                status=400,
            )

        allowed, reason = check_clan_access(target_cell, registration.user)
        if not allowed:
            return JsonResponse({'status': 'error', 'message': reason}, status=400)

        # 5. Bisherigen Platz des Users freigeben (falls vorhanden)
        SeatingCell.objects.select_for_update().filter(
            plan=plan, registration=registration
        ).update(
            registration=None,
            reservation_status=SeatingCell.ReservationStatus.FREE,
        )

        # 6. Neuen Platz zuweisen und Bezahlstatus korrekt auswerten
        has_paid = (
            registration.payment_status == EventRegistration.PaymentStatus.PAID
        )

        target_cell.registration = registration
        target_cell.reservation_status = (
            SeatingCell.ReservationStatus.RESERVED
            if has_paid
            else SeatingCell.ReservationStatus.PRE_RESERVED
        )
        target_cell.save()

        # Cache-Invalidierung für Kapazitätsanzeige
        invalidate_event_capacity_cache(registration.event_id)

        return JsonResponse(
            {'status': 'success', 'message': f"Platz '{target_cell.seat_label or f'Pos ({x},{y})'}' erfolgreich an {registration.user.username} zugewiesen!"}
        )

    except IntegrityError as ie:
        transaction.set_rollback(True)
        logger.warning("IntegrityError in admin_assign_seat: %s", ie)
        return JsonResponse({'status': 'error', 'message': 'Zuweisung fehlgeschlagen: Der Teilnehmer belegt bereits einen Sitzplatz.'}, status=400)
    except Exception as e:
        transaction.set_rollback(True)
        logger.exception("Fehler in admin_assign_seat: %s", e)
        return JsonResponse({'status': 'error', 'message': 'Die Zuweisung konnte nicht gespeichert werden. Bitte versuche es erneut.'}, status=500)


@staff_member_required
@require_POST
@seating_write
def admin_toggle_block_seat(request):
    """
    API für Admins:
    Sperrt einen Platz ohne Anmeldung (Status BLOCKED) oder gibt ihn wieder frei (Status FREE).
    Transaktionssicher mit DB-Row-Lock.
    """
    if not request.user.has_perm('seating.change_seatingcell'):
        return JsonResponse({'status': 'error', 'message': 'Keine Berechtigung zum Ändern des Sperrstatus.'}, status=403)

    try:
        data = json.loads(request.body)
        if not isinstance(data, dict):
            raise ValueError('JSON object required')
        event_id = _json_positive_integer(data.get('event_id'))
        x = _json_positive_integer(data.get('x'))
        y = _json_positive_integer(data.get('y'))
    except (json.JSONDecodeError, UnicodeDecodeError, ValueError, TypeError):
        return JsonResponse({'status': 'error', 'message': 'Ungültige Koordinaten oder Parameter übermittelt.'}, status=400)

    try:
        plan = SeatingPlan.objects.get(event_id=event_id)
        cell = SeatingCell.objects.select_for_update().get(plan=plan, x=x, y=y)
    except (SeatingPlan.DoesNotExist, SeatingCell.DoesNotExist):
        return JsonResponse(
            {'status': 'error', 'message': 'Sitzplatz nicht gefunden.'},
            status=404,
        )

    try:
        if cell.cell_type != SeatingCell.CellType.SEAT:
            return JsonResponse(
                {
                    'status': 'error',
                    'message': 'Nur Sitzplätze können gesperrt werden.',
                },
                status=400,
            )

        from .clan_payments import committed_holds
        if committed_holds().filter(cell=cell).exists():
            return JsonResponse({'status': 'error', 'message': get_translation('clan_payment_managed_hint')}, status=400)

        # Switchen zwischen BLOCKED und FREE
        if cell.reservation_status == SeatingCell.ReservationStatus.BLOCKED:
            cell.reservation_status = SeatingCell.ReservationStatus.FREE
            cell.registration = None
            message = f"Platz '{cell.seat_label or f'Pos ({x},{y})'}' wurde wieder FREIGEGEBEN."
        else:
            cell.reservation_status = SeatingCell.ReservationStatus.BLOCKED
            cell.registration = None  # Keine Anmeldung nötig
            message = f"Platz '{cell.seat_label or f'Pos ({x},{y})'}' wurde GESPERRT."

        release_holds(ClanSeatHold.objects.filter(cell=cell, protection_active=True))
        cell.save(update_fields=['reservation_status', 'registration'])
        invalidate_event_capacity_cache(event_id)

        return JsonResponse({
            'status': 'success',
            'message': message,
            'new_status': cell.reservation_status,
        })

    except Exception as e:
        transaction.set_rollback(True)
        logger.exception("Fehler in admin_toggle_block_seat: %s", e)
        return JsonResponse({'status': 'error', 'message': 'Der Sperrstatus konnte nicht geändert werden. Bitte versuche es erneut.'}, status=500)


def _optional_id(value):
    if value is None or value == '':
        return None
    if isinstance(value, bool):
        raise ValueError(value)
    if isinstance(value, str) and value.isascii() and value.isdecimal():
        value = int(value)
    if type(value) is not int or not 0 < value <= 2 ** 63 - 1:
        raise ValueError(value)
    return value


@staff_member_required
@require_POST
@seating_write
def admin_release_seat(request):
    """
    API für Admins:
    Gibt den Sitzplatz einer bestimmten Anmeldung frei ODER gibt eine Kachel per Koordinate frei.
    Transaktionssicher mit DB-Row-Lock.
    """
    if not request.user.has_perm('seating.change_seatingcell'):
        return JsonResponse({'status': 'error', 'message': 'Keine Berechtigung zum Freigeben von Sitzplätzen.'}, status=403)

    try:
        data = json.loads(request.body)
        registration_id = data.get('registration_id')
        event_id = data.get('event_id')
        x = data.get('x')
        y = data.get('y')
    except (json.JSONDecodeError, AttributeError):
        return JsonResponse({'status': 'error', 'message': 'Ungültiges JSON-Format.'}, status=400)
    # Ungültige IDs als 400 statt als 500 (Security-Audit 2026-11, Härtung 38).
    try:
        registration_id = _optional_id(registration_id)
        event_id = _optional_id(event_id)
    except ValueError:
        return JsonResponse({'status': 'error', 'message': 'Ungültige Anmeldungs- oder Veranstaltungs-ID.'}, status=400)

    try:
        # Fall 1: Freigabe über Registration-ID
        if registration_id:
            try:
                registration = EventRegistration.objects.select_for_update().get(pk=registration_id)
            except EventRegistration.DoesNotExist:
                return JsonResponse({'status': 'error', 'message': 'Anmeldung nicht gefunden.'}, status=404)

            if ClanSeatHold.objects.filter(funded_registration=registration).exists():
                return JsonResponse({'status': 'error', 'message': get_translation('clan_payment_managed_hint')}, status=400)

            seats = list(
                SeatingCell.objects.select_for_update().filter(
                    registration=registration,
                    plan__event_id=registration.event_id
                )
            )
            for seat in seats:
                seat.registration = None
                seat.reservation_status = SeatingCell.ReservationStatus.FREE
                seat.save(update_fields=['registration', 'reservation_status'])
            invalidate_event_capacity_cache(registration.event_id)
            return JsonResponse({
                'status': 'success',
                'message': 'Sitzplatzzuweisung erfolgreich aufgehoben.',
            })

        # Fall 2: Freigabe über Event-ID & Koordinaten
        elif event_id and x is not None and y is not None:
            try:
                x_coord = int(x)
                y_coord = int(y)
            except (ValueError, TypeError):
                return JsonResponse({'status': 'error', 'message': 'Ungültige Koordinaten.'}, status=400)

            try:
                plan = SeatingPlan.objects.get(event_id=event_id)
                cell = SeatingCell.objects.select_for_update().get(plan=plan, x=x_coord, y=y_coord)
            except (SeatingPlan.DoesNotExist, SeatingCell.DoesNotExist):
                return JsonResponse({'status': 'error', 'message': 'Sitzplatz nicht gefunden.'}, status=404)

            from .clan_payments import committed_holds
            if committed_holds().filter(cell=cell).exists():
                return JsonResponse({'status': 'error', 'message': get_translation('clan_payment_managed_hint')}, status=400)

            release_holds(ClanSeatHold.objects.filter(cell=cell, protection_active=True))
            cell.registration = None
            cell.reservation_status = SeatingCell.ReservationStatus.FREE
            cell.save(update_fields=['registration', 'reservation_status'])
            invalidate_event_capacity_cache(event_id)
            return JsonResponse({
                'status': 'success',
                'message': f'Platz {cell.seat_label or f"Pos ({x_coord},{y_coord})"} wurde freigegeben.',
            })

        return JsonResponse(
            {'status': 'error', 'message': 'Ungültige Parameter.'}, status=400
        )

    except Exception as e:
        transaction.set_rollback(True)
        logger.exception("Fehler in admin_release_seat: %s", e)
        return JsonResponse({'status': 'error', 'message': 'Die Freigabe konnte nicht durchgeführt werden. Bitte versuche es erneut.'}, status=500)






@login_required
def clan_seat_selection(request, slug):
    clan = get_object_or_404(Clan, slug=slug)
    if not clan.is_admin(request.user):
        return HttpResponseForbidden(get_translation('clan_seat_permission'))
    event = Event.objects.get_active()
    from django.urls import reverse
    context = {'event': event, 'selection_clan': clan, 'clan_payment_available': clan_seats_enabled(clan), 'clan_selection_config': {
        'clanId': clan.pk, 'saveUrl': reverse('clan_seat_update', args=[clan.slug]),
        'counter': get_translation('clan_seat_counter'), 'until': get_translation('clan_seat_until'),
        'tooltip': get_translation('clan_seat_tooltip'),
        'disabled': get_translation('clan_seat_disabled'), 'closed': get_translation('clan_seat_selection_closed'),
        'saved': get_translation('clan_seat_saved'),
        'network': get_translation('clan_seat_network'), 'limitMessage': get_translation('clan_seat_limit'),
    }}
    return render(request, 'seating/seating.html', context)


@login_required
@require_POST
def clan_seat_update(request, slug):
    clan = get_object_or_404(Clan, slug=slug)
    try:
        data = json.loads(request.body)
        if not isinstance(data, dict) or type(data.get('event_id')) is not int or not isinstance(data.get('revision'), str):
            raise ClanSeatError('clan_seat_invalid')
        result = update_selection(clan.pk, request.user.pk, data['event_id'], data.get('cell_ids'), expected_revision=data['revision'])
        return JsonResponse({'status': 'success', 'clan_selection': result, 'message': get_translation('clan_seat_saved')})
    except json.JSONDecodeError:
        return JsonResponse({'status': 'error', 'message': get_translation('clan_seat_invalid')}, status=400)
    except ClanSeatError as exc:
        return JsonResponse({'status': 'error', 'message': str(exc)}, status=400)
    except (Clan.DoesNotExist, Event.DoesNotExist):
        return JsonResponse({'status': 'error', 'message': get_translation('clan_seat_event')}, status=404)
