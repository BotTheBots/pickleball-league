"""Sign-ups, the waiting list, making teams from late joiners and swapping players."""
from django.contrib.auth.models import User
from django.test import TestCase
from django.utils import timezone

from scheduling.engine import build_plan, save_plan
from scheduling.models import Game
from scoring.services import admin_set_score

from .models import Competition, Division, Player
from .testutils import PASSWORD, player_client


class TeamToolTests(TestCase):
    def setUp(self):
        self.org = User.objects.create_user("org", password=PASSWORD)
        self.client.login(username="org", password=PASSWORD)
        self.comp = Competition.objects.create(name="New", owner=self.org, weeks=2,
                                               start_date=timezone.localdate())
        self.div = Division.objects.create(competition=self.comp, level="beginner", kind="mens",
                                           games_per_session=1)

    def join(self, n, start=0):
        for i in range(start, start + n):
            c, _ = player_client(f"p{i}", f"P{i}", "Joiner")
            c.post(f"/join/{self.div.join_code}/confirm/")

    def test_nothing_is_scheduled_until_sign_ups_close(self):
        self.join(8)
        self.assertEqual(self.div.players.count(), 8)
        self.assertFalse(self.div.teams.exists())
        self.assertFalse(Game.objects.exists())
        r = self.client.post(f"/c/{self.comp.pk}/signups/close/")
        self.assertRedirects(r, f"/c/{self.comp.pk}/plan/", fetch_redirect_response=False)
        self.comp.refresh_from_db()
        self.assertFalse(self.comp.signups_open)
        self.assertEqual(self.div.teams.count(), 4)                 # random teams made
        # The code no longer adds people
        c, me = player_client("late", "Late", "Comer")
        self.assertContains(c.get(f"/join/{self.div.join_code}/"), "Sign-ups for this league are closed")
        c.post(f"/join/{self.div.join_code}/confirm/")
        self.assertFalse(self.div.players.filter(user=me).exists())

    def test_late_joiners_wait_and_can_be_made_a_team(self):
        self.join(8)
        self.client.post(f"/c/{self.comp.pk}/signups/close/")
        save_plan(self.comp, build_plan(self.comp, seed=1))
        admin_set_score(Game.objects.filter(session__number=1).first(), [[11, 2], [11, 3]], self.org)
        self.client.post(f"/c/{self.comp.pk}/signups/open/")
        self.join(2, start=8)
        page = self.client.get(f"/c/{self.comp.pk}/")
        self.assertContains(page, "Waiting for a team")
        # Closing again must not reshuffle a division that has started playing
        teams_before = set(self.div.teams.values_list("pk", flat=True))
        self.client.post(f"/c/{self.comp.pk}/signups/close/")
        self.assertEqual(set(self.div.teams.values_list("pk", flat=True)), teams_before)
        late = list(self.div.players.filter(team__isnull=True))
        self.client.post(f"/d/{self.div.pk}/teams/new/", {"player_1": late[0].pk, "player_2": late[1].pk})
        self.assertEqual(self.div.teams.count(), 5)
        self.assertNotContains(self.client.get(f"/c/{self.comp.pk}/"), "Waiting for a team")

    def test_swap_two_players_updates_upcoming_games_only(self):
        self.join(8)
        self.client.post(f"/c/{self.comp.pk}/signups/close/")
        save_plan(self.comp, build_plan(self.comp, seed=1))
        played = Game.objects.filter(session__number=1).first()
        admin_set_score(played, [[11, 2], [11, 3]], self.org)
        p1, p2 = played.a1, played.b1                                  # on opposing teams
        t1, t2 = p1.team_id, p2.team_id
        self.client.post(f"/d/{self.div.pk}/teams/swap/", {"player_1": p1.pk, "player_2": p2.pk})
        p1.refresh_from_db()
        p2.refresh_from_db()
        self.assertEqual((p1.team_id, p2.team_id), (t2, t1))
        played.refresh_from_db()
        self.assertEqual((played.a1_id, played.b1_id), (p1.pk, p2.pk))   # history unchanged
        for g in Game.objects.filter(status=Game.SCHEDULED):
            if g.team_a_id == t1 or g.team_b_id == t1:
                ids = {g.a1_id, g.a2_id} if g.team_a_id == t1 else {g.b1_id, g.b2_id}
                self.assertIn(p2.pk, ids)
                self.assertNotIn(p1.pk, ids)

    def test_mixed_swap_must_keep_one_man_one_woman(self):
        mixed = Division.objects.create(competition=self.comp, level="advanced", kind="mixed")
        people = [Player.objects.create(division=mixed, name=f"X{i}", gender="M" if i < 2 else "F")
                  for i in range(4)]
        from .services import TeamError, make_team, swap_players
        make_team(mixed, people[0], people[2])
        make_team(mixed, people[1], people[3])
        with self.assertRaises(TeamError):
            swap_players(mixed, people[0], people[3])                 # man for woman: breaks both teams
        swap_players(mixed, people[0], people[1])                     # man for man: fine
