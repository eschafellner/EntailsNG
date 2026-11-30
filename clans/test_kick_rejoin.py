"""Audit 2026-11, Fund 8: Ein gekicktes Mitglied tritt nicht per Clan-Passwort wieder bei."""
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse

from .models import Clan, ClanMembership, ClanRemoval
from .services import manage_member, manage_request


class ClanKickRejoinTests(TestCase):
    def setUp(self):
        cache.clear()
        User = get_user_model()
        self.clan = Clan.objects.create(name='Kick Clan', password='Clan-Passwort-1')
        self.admin = User.objects.create_user('kick-admin')
        self.member = User.objects.create_user('kick-member')
        ClanMembership.objects.create(clan=self.clan, user=self.admin, role=ClanMembership.Role.ADMIN)
        self.membership = ClanMembership.objects.create(clan=self.clan, user=self.member)

    def tearDown(self):
        cache.clear()

    def join(self, user):
        self.client.force_login(user)
        return self.client.post(reverse('clan_join_password', args=[self.clan.slug]),
                                {'password': 'Clan-Passwort-1'}, follow=True)

    def test_kicked_member_cannot_rejoin_with_password_but_can_request(self):
        manage_member(self.clan.pk, self.admin.pk, self.membership.pk, 'kick')
        removal = ClanRemoval.objects.get(clan=self.clan, user=self.member)
        self.assertEqual(removal.removed_by, self.admin)

        response = self.join(self.member)
        self.assertContains(response, 'entfernt')
        self.assertFalse(ClanMembership.objects.filter(clan=self.clan, user=self.member).exists())

        # Andere Gäste treten mit demselben Passwort weiterhin bei.
        other = get_user_model().objects.create_user('kick-other')
        self.join(other)
        self.assertTrue(ClanMembership.objects.filter(clan=self.clan, user=other,
                                                      status=ClanMembership.Status.ACCEPTED).exists())

        # Beitrittsanfrage bleibt möglich; nach Annahme ist die Sperre aufgehoben.
        self.client.force_login(self.member)
        self.client.post(reverse('clan_request_join', args=[self.clan.slug]))
        request = ClanMembership.objects.get(clan=self.clan, user=self.member, status=ClanMembership.Status.PENDING)
        manage_request(self.clan.pk, self.admin.pk, request.pk, 'accept')
        self.assertFalse(ClanRemoval.objects.filter(clan=self.clan, user=self.member).exists())

    def test_voluntary_leave_does_not_block_rejoin(self):
        from .services import leave_clan
        leave_clan(self.clan.pk, self.member.pk)
        self.join(self.member)
        self.assertTrue(ClanMembership.objects.filter(clan=self.clan, user=self.member,
                                                      status=ClanMembership.Status.ACCEPTED).exists())
