"""Audit 2026-11, Fund 11: Clan auflösen und neu gründen setzt Kontingent und Frist nicht zurück."""
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone

from clans.models import Clan, ClanMembership
from clans.services import leave_clan
from configuration.models import ClanSeatConfiguration
from events.models import Event

from .clan_services import ClanSeatError, update_selection
from .models import ClanSeatAllocation, ClanSeatRestriction, SeatingCell, SeatingPlan


class ClanRecreateTests(TestCase):
    def setUp(self):
        now = timezone.now()
        config = ClanSeatConfiguration.load()
        config.enabled = True
        config.duration = 'DAYS'
        config.days = 14
        config.save()
        self.event = Event.objects.create(title='Recreate LAN', slug='recreate-lan', is_active=True,
            status='OPEN', start_date=now + timedelta(days=60), end_date=now + timedelta(days=63))
        plan = SeatingPlan.objects.create(event=self.event, name='Hall', columns=12, rows=1)
        self.seats = [SeatingCell.objects.create(plan=plan, x=i, y=1, cell_type='SEAT', seat_label=f'R{i}')
                      for i in range(1, 13)]
        self.admin = get_user_model().objects.create_user('recreate-admin', first_name='Re', last_name='Create')
        self.clan = self.new_clan('Erster Clan')

    def new_clan(self, name, admin=None):
        clan = Clan.objects.create(name=name)
        ClanMembership.objects.create(clan=clan, user=admin or self.admin, role=ClanMembership.Role.ADMIN)
        return clan

    def select(self, clan, seats, actor=None):
        return update_selection(clan.pk, (actor or self.admin).pk, self.event.pk, [s.pk for s in seats])

    def test_recreated_clan_gets_no_fresh_quota_or_deadline(self):
        self.select(self.clan, self.seats[:2])
        ClanSeatAllocation.objects.filter(clan=self.clan).update(expires_at=timezone.now() - timedelta(minutes=1))
        with self.assertRaises(ClanSeatError):
            self.select(self.clan, self.seats[2:4])

        leave_clan(self.clan.pk, self.admin.pk)
        self.assertFalse(Clan.objects.filter(pk=self.clan.pk).exists())
        self.assertTrue(ClanSeatRestriction.objects.filter(user=self.admin, event=self.event).exists())

        second = self.new_clan('Zweiter Clan')
        with self.assertRaises(ClanSeatError):
            self.select(second, self.seats[4:6])
        self.assertFalse(ClanSeatAllocation.objects.filter(clan=second).exists())

        # Ein anderer Admin ohne Vorgeschichte kann weiterhin vormerken.
        other = get_user_model().objects.create_user('recreate-other')
        third = self.new_clan('Dritter Clan', admin=other)
        self.select(third, self.seats[6:8], actor=other)
        self.assertTrue(ClanSeatAllocation.objects.filter(clan=third).exists())

    def test_orga_block_survives_dissolution(self):
        Clan.objects.filter(pk=self.clan.pk).update(seat_limit_override=0)
        self.clan.refresh_from_db()
        leave_clan(self.clan.pk, self.admin.pk)
        restriction = ClanSeatRestriction.objects.get(user=self.admin, reason=ClanSeatRestriction.Reason.QUOTA_BLOCKED)
        self.assertIsNone(restriction.event)
        second = self.new_clan('Neuer Clan')
        with self.assertRaises(ClanSeatError):
            self.select(second, self.seats[:2])
        # Die Orga hebt die Sperre auf.
        restriction.delete()
        self.select(second, self.seats[:2])

    def test_admin_with_allocation_in_other_clan_cannot_start_second(self):
        self.select(self.clan, self.seats[:2])
        ClanMembership.objects.filter(clan=self.clan, user=self.admin).delete()
        second = self.new_clan('Parallel Clan')
        with self.assertRaises(ClanSeatError):
            self.select(second, self.seats[2:4])
