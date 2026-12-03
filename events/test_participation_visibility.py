"""Audit 2026-11, Funde 4 und 5: Teilnahmedaten nur bei veröffentlichten Events (F-025)."""
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from clans.models import Clan, ClanMembership
from configuration.models import NavigationItem
from seating.models import SeatingCell, SeatingPlan
from tournaments.models import Game, Team, TeamMember

from .models import Event, EventRegistration

User = get_user_model()
HIDDEN_STATES = ('DRAFT', 'CANCELLED', 'FINISHED')


@override_settings(SECURE_SSL_REDIRECT=False)
class ParticipationVisibilityTests(TestCase):
    def setUp(self):
        now = timezone.now()
        self.event = Event.objects.create(title='Sichtbarkeits-LAN', slug='sicht-lan', is_active=True,
            status=Event.Status.REGISTRATION_OPEN, start_date=now + timedelta(days=5), end_date=now + timedelta(days=6))
        self.player = User.objects.create_user('pv-player')
        self.viewer = User.objects.create_user('pv-viewer')
        self.staff = User.objects.create_user('pv-staff', is_staff=True)
        registration = EventRegistration.objects.create(user=self.player, event=self.event,
                                                        payment_status=EventRegistration.PaymentStatus.PAID)
        plan = SeatingPlan.objects.create(event=self.event, name='Halle', columns=3, rows=1)
        SeatingCell.objects.create(plan=plan, x=1, y=1, cell_type='SEAT', seat_label='Q-77', registration=registration)
        self.clan = Clan.objects.create(name='Sichtbar Clan', tag='SC')
        ClanMembership.objects.create(clan=self.clan, user=self.player, role=ClanMembership.Role.ADMIN)
        game = Game.objects.create(name='Sichtbar Game', team_size=1)
        self.team = Team.objects.create(name='Sichtbar Team', captain=self.player, game=game, event=self.event)
        TeamMember.objects.create(team=self.team, user=self.player, role=TeamMember.Role.CAPTAIN)
        NavigationItem.objects.get_or_create(url_name='team_list', defaults={'title': 'Teams'})

    def set_state(self, state):
        now = timezone.now()
        if state == 'FINISHED':
            # Auch ein offenes Event mit überschrittenem Enddatum gilt als beendet.
            Event.objects.filter(pk=self.event.pk).update(status=Event.Status.REGISTRATION_OPEN,
                start_date=now - timedelta(days=3), end_date=now - timedelta(days=2))
        else:
            Event.objects.filter(pk=self.event.pk).update(status=getattr(Event.Status, state))

    def seat_cell(self):
        data = self.client.get(reverse('api_event_seating', args=[self.event.pk])).json()
        return next(c for c in data['cells'] if c['seat_label'] == 'Q-77')

    def test_seat_api_hides_names_for_unpublished_events(self):
        self.client.force_login(self.viewer)
        self.assertEqual(self.seat_cell()['occupied_by'], 'pv-player')
        for state in HIDDEN_STATES:
            with self.subTest(state=state):
                self.set_state(state)
                cell = self.seat_cell()
                self.assertEqual(cell['status'], 'RESERVED')
                self.assertIsNone(cell['occupied_by'])
                self.assertIsNone(cell['clan_name'])
                self.assertFalse(cell['is_checked_in'])
        # Staff und der Platzinhaber selbst sehen den Namen weiterhin.
        self.client.force_login(self.staff)
        self.assertEqual(self.seat_cell()['occupied_by'], 'pv-player')
        self.client.force_login(self.player)
        self.assertEqual(self.seat_cell()['occupied_by'], 'pv-player')

    def test_clan_and_team_pages_hide_participation_for_unpublished_events(self):
        clan_url = reverse('clan_detail', args=[self.clan.slug])
        team_url = reverse('team_detail', args=[self.team.slug])
        self.assertContains(self.client.get(clan_url), 'Q-77')
        self.assertEqual(self.client.get(reverse('clan_list')).context['clan_data'][0]['event_registered_members'], 1)
        self.assertTrue(self.client.get(team_url).context['roster_with_event_status'][0]['is_registered'])
        for state in HIDDEN_STATES:
            for user in (None, self.viewer):
                with self.subTest(state=state, user=user):
                    self.set_state(state)
                    if user:
                        self.client.force_login(user)
                    else:
                        self.client.logout()
                    self.assertNotContains(self.client.get(clan_url), 'Q-77')
                    listing = self.client.get(reverse('clan_list'))
                    self.assertIsNone(listing.context['active_event'])
                    self.assertNotContains(listing, 'angemeldet')
                    team = self.client.get(team_url)
                    self.assertFalse(team.context['show_event_status'])
                    self.assertNotContains(team, 'registriert')
        self.client.force_login(self.staff)
        self.assertContains(self.client.get(clan_url), 'Q-77')
        self.assertTrue(self.client.get(team_url).context['show_event_status'])

    def test_team_page_does_not_count_cancelled_registration(self):
        EventRegistration.objects.filter(user=self.player).update(payment_status=EventRegistration.PaymentStatus.CANCELLED)
        response = self.client.get(reverse('team_detail', args=[self.team.slug]))
        self.assertFalse(response.context['roster_with_event_status'][0]['is_registered'])
