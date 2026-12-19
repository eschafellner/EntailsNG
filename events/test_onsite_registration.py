"""Abendkasse und Zahlungsbuchung im Admin (Go-Live-Test 12/2026)."""
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.contrib.messages import get_messages
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from .models import Event, EventRegistration, TicketType

PaymentStatus = EventRegistration.PaymentStatus


@override_settings(PASSWORD_HASHERS=['django.contrib.auth.hashers.MD5PasswordHasher'])
class RegistrationAdminTests(TestCase):
    def setUp(self):
        cache.clear()
        User = get_user_model()
        self.cashier = User.objects.create_user('kasse', 'kasse@example.org', 'password', is_staff=True)
        self.cashier.user_permissions.set(Permission.objects.filter(
            content_type__app_label='events', codename__in=[
                'add_eventregistration', 'change_eventregistration', 'view_eventregistration']))
        self.guest = User.objects.create_user('spontan', 'spontan@example.org', 'password',
                                              first_name='Vor', last_name='Ort')
        now = timezone.now()
        self.event = Event.objects.create(
            title='Laufende LAN', is_active=True, status=Event.Status.REGISTRATION_OPEN, max_guests=5,
            start_date=now - timedelta(hours=1), end_date=now + timedelta(days=2))
        self.ticket = TicketType.objects.create(event=self.event, name='Standard', price=35)
        self.client.force_login(self.cashier)

    def add(self):
        return self.client.post(reverse('admin:events_eventregistration_add'), {
            'user': self.guest.pk, 'event': self.event.pk, 'ticket_type': self.ticket.pk,
            'payment_status': PaymentStatus.PAID, 'paid_amount': '35.00'})

    def registration(self):
        return EventRegistration.objects.filter(user=self.guest).first()

    def test_cashier_adds_walk_in_guest_while_event_is_running(self):
        self.assertEqual(self.event.effective_status, Event.Status.RUNNING)
        response = self.add()
        self.assertEqual(response.status_code, 302, getattr(response, 'context', None) and response.context['errors'])
        self.assertEqual(self.registration().payment_status, PaymentStatus.PAID)
        self.assertTrue(self.registration().check_in(target_event=self.event))

    def test_guests_still_cannot_register_themselves_while_event_is_running(self):
        self.client.force_login(self.guest)
        self.client.post(reverse('register_for_event', args=[self.event.pk]), {'ticket_type': self.ticket.pk})
        self.assertIsNone(self.registration())
        self.assertFalse(self.event.can_register()[0])

    def test_walk_in_respects_capacity_end_and_status(self):
        other = get_user_model().objects.create_user('anderer', 'anderer@example.org', 'password')
        EventRegistration.objects.create(user=other, event=self.event, ticket_type=self.ticket)
        for changes in ({'max_guests': 1}, {'end_date': timezone.now() - timedelta(minutes=1)},
                        {'status': Event.Status.FINISHED}, {'status': Event.Status.CANCELLED},
                        {'status': Event.Status.DRAFT}):
            with self.subTest(**changes):
                before = {name: getattr(self.event, name) for name in changes}
                Event.objects.filter(pk=self.event.pk).update(**changes)
                self.assertEqual(self.add().status_code, 200)
                self.assertIsNone(self.registration())
                Event.objects.filter(pk=self.event.pk).update(**before)

    def test_payment_for_deleted_account_is_refused_without_server_error(self):
        User = get_user_model()
        deleted = EventRegistration.objects.create(user=self.guest, event=self.event, ticket_type=self.ticket,
                                                   payment_status=PaymentStatus.CANCELLED)
        User.objects.filter(pk=self.guest.pk).update(deleted_at=timezone.now(), is_active=False)
        other = EventRegistration.objects.create(
            user=User.objects.create_user('zahlt', 'zahlt@example.org', 'password'),
            event=self.event, ticket_type=self.ticket)

        response = self.client.post(reverse('admin:events_eventregistration_change', args=[deleted.pk]), {
            'user': self.guest.pk, 'event': self.event.pk, 'ticket_type': self.ticket.pk,
            'payment_status': PaymentStatus.PAID, 'paid_amount': '0'})
        self.assertEqual(response.status_code, 302)
        self.assertIn('gelöschten Account', ' '.join(str(m) for m in get_messages(response.wsgi_request)))

        # Die übrigen ausgewählten Anmeldungen werden trotzdem verbucht.
        response = self.client.post(reverse('admin:events_eventregistration_changelist'), {
            'action': 'action_mark_as_paid', '_selected_action': [deleted.pk, other.pk]}, follow=True)
        self.assertContains(response, deleted.short_code)
        self.assertContains(response, 'gelöschten Account')
        deleted.refresh_from_db()
        other.refresh_from_db()
        self.assertEqual(deleted.payment_status, PaymentStatus.CANCELLED)
        self.assertEqual(other.payment_status, PaymentStatus.PAID)
