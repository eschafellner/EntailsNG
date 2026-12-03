"""Audit 2026-11, Härtung 8, 15, 33, 36, 38, 39/62, 40 und 52."""
import json
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from clans.models import Clan, ClanMembership
from tournaments.models import Game, Tournament

from .admin import csv_safe
from .models import Event, EventRegistration

User = get_user_model()


@override_settings(SECURE_SSL_REDIRECT=False)
class MiscHardeningTests(TestCase):
    def setUp(self):
        cache.clear()
        now = timezone.now()
        self.event = Event.objects.create(title='Aktiv', slug='aktiv', is_active=True, status=Event.Status.REGISTRATION_OPEN,
                                          start_date=now + timedelta(days=3), end_date=now + timedelta(days=4))
        self.other = Event.objects.create(title='Anders', slug='anders', status=Event.Status.REGISTRATION_OPEN,
                                          start_date=now + timedelta(days=30), end_date=now + timedelta(days=31))
        self.staff = User.objects.create_superuser('misc-staff', 'staff@example.org', 'Password123!')
        self.guest = User.objects.create_user('misc-guest', 'guest@example.org', 'Password123!',
                                              first_name='Geheim', last_name='Name')

    def test_csv_cells_cannot_start_formulas(self):
        self.assertEqual(csv_safe('=HYPERLINK("x")'), '\'=HYPERLINK("x")')
        self.assertEqual(csv_safe('@SUM(1)'), "'@SUM(1)")
        self.assertEqual(csv_safe('normal'), 'normal')
        self.assertEqual(csv_safe(5), 5)

    def test_scanner_reveals_no_details_for_other_event(self):
        registration = EventRegistration.objects.create(user=self.guest, event=self.other)
        self.client.force_login(self.staff)
        response = self.client.post(reverse('api_toggle_check_in'), json.dumps({'registration_id': registration.pk}),
                                    content_type='application/json')
        self.assertEqual(response.status_code, 400)
        self.assertNotContains(response, 'Geheim', status_code=400)

    def test_admin_release_seat_rejects_bad_ids(self):
        self.client.force_login(self.staff)
        for payload in ({'registration_id': 'abc'}, {'registration_id': [1]}, {'event_id': True, 'x': 1, 'y': 1}):
            with self.subTest(payload=payload):
                response = self.client.post(reverse('admin_release_seat'), json.dumps(payload), content_type='application/json')
                self.assertEqual(response.status_code, 400)

    def test_seat_selection_requires_active_event(self):
        self.assertTrue(self.event.is_seat_selection_open)
        self.assertFalse(self.other.is_seat_selection_open)

    def test_tournaments_of_draft_events_are_internal(self):
        draft = Event.objects.create(title='Entwurf', slug='entwurf', status=Event.Status.DRAFT,
                                     start_date=timezone.now() + timedelta(days=60), end_date=timezone.now() + timedelta(days=61))
        game = Game.objects.create(name='Misc Game', team_size=1)
        now = timezone.now()
        tournament = Tournament.objects.create(title='Geheimes Turnier', event=draft, game=game,
                                               status=Tournament.Status.REGISTRATION_OPEN,
                                               registration_start=now, registration_end=now + timedelta(days=1))
        self.assertEqual(self.client.get(reverse('tournament_detail', args=[tournament.slug])).status_code, 404)
        self.client.force_login(self.staff)
        self.assertEqual(self.client.get(reverse('tournament_detail', args=[tournament.slug])).status_code, 200)

    def test_clan_join_requests_are_rate_limited(self):
        clan = Clan.objects.create(name='Anfrage Clan')
        admin = User.objects.create_user('clan-boss')
        ClanMembership.objects.create(clan=clan, user=admin, role=ClanMembership.Role.ADMIN)
        self.client.force_login(self.guest)
        for _ in range(6):
            self.client.post(reverse('clan_request_join', args=[clan.slug]))
            ClanMembership.objects.filter(clan=clan, user=self.guest).delete()  # wie eine Ablehnung
        response = self.client.post(reverse('clan_request_join', args=[clan.slug]), follow=True)
        self.assertContains(response, 'Zu viele Beitrittsversuche')
        self.assertFalse(ClanMembership.objects.filter(clan=clan, user=self.guest).exists())

    def test_game_logo_rejects_non_raster_extension(self):
        game = Game(name='Logo Game', team_size=1, logo=SimpleUploadedFile('logo.eps', b'%!PS'))
        with self.assertRaises(ValidationError):
            game.full_clean()
