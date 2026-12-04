"""Leaving a league / removing a player, before and after they've played."""
from django.contrib.auth.models import User
from django.test import TestCase
from django.utils import timezone

from scheduling.engine import build_plan, save_plan
from scheduling.models import Game
from scoring.history import player_history
from scoring.services import admin_set_score
from scoring.standings import division_standings

from .models import Competition, Division, Player, Team
from .services import generate_teams
from .testutils import PASSWORD, player_client


class WithdrawTests(TestCase):
    def setUp(self):
        self.org = User.objects.create_user("org", password=PASSWORD)
        self.comp = Competition.objects.create(name="L", owner=self.org, weeks=2,
                                               start_date=timezone.localdate())
        self.div = Division.objects.create(competition=self.comp, level="beginner", kind="mens",
                                           games_per_session=1)
        for i in range(6):
            Player.objects.create(division=self.div, name=f"P{i}", gender="M")
        generate_teams(self.div, seed=1)
        save_plan(self.comp, build_plan(self.comp, seed=1))
        self.client.login(username="org", password=PASSWORD)

    def games_of(self, player):
        return [g for g in Game.objects.filter(division=self.div) if player.pk in (g.a1_id, g.a2_id, g.b1_id, g.b2_id)]

    def test_removing_someone_who_never_played_deletes_them(self):
        p = self.div.players.first()
        self.client.post(f"/d/{self.div.pk}/players/{p.pk}/delete/")
        self.assertFalse(Player.objects.filter(pk=p.pk).exists())
        team = Team.objects.get(pk=p.team_id) if p.team_id else None
        if team:
            self.assertEqual(team.players.count(), 1)       # teammate left waiting for a sub

    def test_removing_someone_who_played_keeps_their_results(self):
        week1 = Game.objects.filter(division=self.div, session__number=1).first()
        p = week1.a1
        admin_set_score(week1, [[11, 4], [11, 6]], self.org)
        before = {r.key: (r.wins, r.points_for) for r in division_standings(self.div)}
        self.client.post(f"/d/{self.div.pk}/players/{p.pk}/delete/")
        p.refresh_from_db()
        self.assertTrue(p.withdrawn)
        week1.refresh_from_db()
        self.assertEqual(week1.a1_id, p.pk)                  # the played match still names them
        after = {r.key: (r.wins, r.points_for) for r in division_standings(self.div)}
        self.assertEqual(before, after)                      # standings unchanged
        upcoming = [g for g in Game.objects.filter(division=self.div, status=Game.SCHEDULED)]
        self.assertFalse(any(p.pk in (g.a1_id, g.a2_id, g.b1_id, g.b2_id) for g in upcoming))
        self.assertTrue(any(g.needs_sub_any for g in upcoming), "their team's next game needs a sub")
        self.assertContains(self.client.get(f"/d/{self.div.pk}/"), "Withdrawn")
        self.assertContains(self.client.get(f"/d/{self.div.pk}/"), "Needs a sub")

    def test_adding_a_substitute_fills_upcoming_games(self):
        week1 = Game.objects.filter(division=self.div, session__number=1).first()
        p, mate = week1.a1, week1.a2
        team = week1.team_a
        admin_set_score(week1, [[11, 4], [11, 6]], self.org)
        self.client.post(f"/d/{self.div.pk}/players/{p.pk}/delete/")
        sub = Player.objects.create(division=self.div, name="Sub Stitute", gender="M")
        self.client.post(f"/d/{self.div.pk}/teams/{team.pk}/",
                         {"name": "New pair", "player_1": mate.pk, "player_2": sub.pk})
        nxt = Game.objects.filter(status=Game.SCHEDULED).filter(team_a=team).first() or \
            Game.objects.filter(status=Game.SCHEDULED, team_b=team).first()
        self.assertIn(sub.pk, (nxt.a1_id, nxt.a2_id, nxt.b1_id, nxt.b2_id))
        self.assertFalse(nxt.needs_sub_any)
        week1.refresh_from_db()
        self.assertEqual(week1.a1_id, p.pk)                  # history still credits the original player

    def test_player_can_leave_and_keeps_their_stats(self):
        c, me = player_client("pat")
        week1 = Game.objects.filter(division=self.div, session__number=1).first()
        entry = week1.a1
        entry.user = me
        entry.save()
        admin_set_score(week1, [[11, 4], [11, 6]], self.org)
        self.assertContains(c.get(f"/me/?p={entry.pk}"), "Leave this league")
        c.post(f"/me/leave/{entry.pk}/")
        entry.refresh_from_db()
        self.assertTrue(entry.withdrawn)
        self.assertEqual(player_history(me)["career"].played, 1)
        # Can't rejoin with the code; the organizer can reinstate
        c.post(f"/join/{self.div.join_code}/confirm/")
        self.assertEqual(self.div.players.filter(user=me).count(), 1)
        self.client.post(f"/d/{self.div.pk}/players/{entry.pk}/reinstate/")
        entry.refresh_from_db()
        self.assertFalse(entry.withdrawn)

    def test_player_who_never_played_leaves_cleanly(self):
        c, me = player_client("pat")
        c.post(f"/join/{self.div.join_code}/confirm/")
        entry = self.div.players.get(user=me)
        c.post(f"/me/leave/{entry.pk}/")
        self.assertFalse(Player.objects.filter(pk=entry.pk).exists())

    def test_players_can_only_leave_their_own_entries(self):
        c, me = player_client("pat")
        other = self.div.players.first()
        self.assertEqual(c.post(f"/me/leave/{other.pk}/").status_code, 404)

    def test_scramble_withdrawal_removes_upcoming_games(self):
        d = Division.objects.create(competition=self.comp, level="advanced", kind="scramble")
        for i in range(8):
            Player.objects.create(division=d, name=f"S{i}", gender="M")
        save_plan(self.comp, build_plan(self.comp, seed=2))
        first = Game.objects.filter(division=d).first()
        quitter = first.a1
        admin_set_score(first, [[11, 7]], self.org)
        self.client.post(f"/d/{d.pk}/players/{quitter.pk}/delete/")
        quitter.refresh_from_db()
        self.assertTrue(quitter.withdrawn)
        left = Game.objects.filter(division=d, status=Game.SCHEDULED)
        self.assertFalse(any(quitter.pk in (g.a1_id, g.a2_id, g.b1_id, g.b2_id) for g in left))
        self.assertTrue(Game.objects.filter(pk=first.pk).exists())   # played game kept
        # Re-planning leaves withdrawn players out
        plan = build_plan(self.comp, seed=3)
        ids = {i for sp in plan.sessions for g in sp.games for i in g.player_ids}
        self.assertNotIn(quitter.pk, ids)
