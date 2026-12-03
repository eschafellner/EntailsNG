"""Audit 2026-11, Funde 9 und 10: Invite-Code nach Kick, Turnierhistorie beim Verlassen."""
from datetime import timedelta

from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from configuration.models import NavigationItem
from events.models import Event
from tournaments.models import (
    Game, Team, TeamMember, Tournament, TournamentMatch, TournamentRegistration,
)
from tournaments.services import TournamentPodiumService
from users.models import User


class TeamKickAndHistoryTests(TestCase):
    def setUp(self):
        cache.clear()
        now = timezone.now()
        self.event = Event.objects.create(title='Kick LAN', slug='kick-lan', is_active=True,
            status=Event.Status.REGISTRATION_OPEN, start_date=now + timedelta(days=1), end_date=now + timedelta(days=3))
        self.game = Game.objects.create(name='Kick Game', team_size=3)
        self.solo_game = Game.objects.create(name='Solo Game', team_size=1)
        self.captain = User.objects.create_user('kick-captain')
        self.member = User.objects.create_user('kick-member')
        self.team = Team.objects.create(name='Kick Team', captain=self.captain, game=self.game, event=self.event)
        TeamMember.objects.create(team=self.team, user=self.captain, role=TeamMember.Role.CAPTAIN)
        TeamMember.objects.create(team=self.team, user=self.member)
        NavigationItem.objects.get_or_create(url_name='team_list', defaults={'title': 'Teams'})

    def tearDown(self):
        cache.clear()

    def test_kick_rotates_invite_code(self):
        old_code = self.team.invite_code
        self.client.force_login(self.captain)
        self.client.post(reverse('team_kick_member', args=[self.team.slug, self.member.pk]))
        self.team.refresh_from_db()
        self.assertNotEqual(self.team.invite_code, old_code)
        self.assertFalse(TeamMember.objects.filter(team=self.team, user=self.member).exists())

        self.client.force_login(self.member)
        self.client.post(reverse('team_join_by_code'), {'invite_code': old_code})
        self.assertFalse(TeamMember.objects.filter(team=self.team, user=self.member).exists())

    def finished_final(self, team, opponent):
        now = timezone.now()
        tournament = Tournament.objects.create(
            title='Abgeschlossenes Finale', event=self.event, game=self.solo_game,
            mode=Tournament.Mode.SINGLE_ELIMINATION, status=Tournament.Status.FINISHED, is_generated=True,
            registration_start=now - timedelta(days=2), registration_end=now - timedelta(days=1),
        )
        for t in (team, opponent):
            TournamentRegistration.objects.create(tournament=tournament, team=t)
        TournamentMatch.objects.create(
            tournament=tournament, bracket_type=TournamentMatch.BracketType.FINAL,
            status=TournamentMatch.Status.COMPLETED, team1=team, team2=opponent, winner=team, loser=opponent,
        )
        return tournament

    def test_last_member_leaving_keeps_finished_tournament_history(self):
        player = User.objects.create_user('solo-player')
        rival = User.objects.create_user('solo-rival')
        solo = Team.objects.create(name='Solo A', captain=player, game=self.solo_game, event=self.event)
        TeamMember.objects.create(team=solo, user=player, role=TeamMember.Role.CAPTAIN)
        other = Team.objects.create(name='Solo B', captain=rival, game=self.solo_game, event=self.event)
        TeamMember.objects.create(team=other, user=rival, role=TeamMember.Role.CAPTAIN)
        tournament = self.finished_final(solo, other)

        self.assertEqual(solo.leave_team(player), 'archived')
        solo.refresh_from_db()
        self.assertTrue(solo.is_archived)
        self.assertEqual(tournament.registrations.count(), 2)
        final = tournament.matches.get()
        self.assertEqual(final.winner_id, solo.pk)
        self.assertEqual(tuple(TournamentPodiumService.calculate(tournament).values())[0], solo)

    def test_last_member_leaving_without_history_still_deletes(self):
        player = User.objects.create_user('solo-fresh')
        solo = Team.objects.create(name='Solo Fresh', captain=player, game=self.solo_game, event=self.event)
        TeamMember.objects.create(team=solo, user=player, role=TeamMember.Role.CAPTAIN)
        self.assertEqual(solo.leave_team(player), 'deleted')
        self.assertFalse(Team.objects.filter(pk=solo.pk).exists())
