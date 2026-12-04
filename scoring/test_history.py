import datetime

from django.contrib.auth.models import User
from django.test import TestCase
from django.utils import timezone

from leagues.models import Competition, Division, Player
from leagues.services import generate_teams
from leagues.testutils import player_client
from scheduling.engine import build_plan, save_plan
from scheduling.models import Game

from .history import player_history
from .services import admin_set_score


class HistoryTests(TestCase):
    def setUp(self):
        self.org = User.objects.create_user("org")
        self.client, self.user = player_client("pat")

    def league(self, name, start, kind="mens", n=4, weeks=1):
        comp = Competition.objects.create(name=name, owner=self.org, start_date=start, weeks=weeks)
        d = Division.objects.create(competition=comp, level="beginner", kind=kind, games_per_session=1)
        for i in range(n):
            Player.objects.create(division=d, name=f"{name}-{i}", gender="M")
        generate_teams(d, seed=1)
        save_plan(comp, build_plan(comp, seed=1))
        return comp, d

    def test_history_follows_the_account_across_competitions(self):
        today = timezone.localdate()
        c1, d1 = self.league("Spring", today - datetime.timedelta(days=60))
        c2, d2 = self.league("Fall", today - datetime.timedelta(days=7))
        g1 = Game.objects.get(division=d1)
        g2 = Game.objects.get(division=d2)
        # The account plays on side A in Spring and side B in Fall.
        g1.a1.user = self.user
        g1.a1.save()
        g2.b1.user = self.user
        g2.b1.save()
        admin_set_score(g1, [[11, 5], [9, 11], [11, 3]], self.org)   # side A wins 2-1 -> W, 31 pts
        admin_set_score(g2, [[11, 4], [11, 6]], self.org)            # side A wins -> L for side B, 10 pts

        h = player_history(self.user)
        self.assertEqual((h["career"].played, h["career"].wins, h["career"].losses), (2, 1, 1))
        self.assertEqual(h["career"].points_for, 31 + 10)
        self.assertEqual(h["career"].win_pct, 50)
        self.assertEqual([m.competition.name for m in h["matches"]], ["Fall", "Spring"])  # newest first
        fall = h["matches"][0]
        self.assertFalse(fall.won)
        self.assertEqual(fall.my_scores, [[4, 11], [6, 11]])                          # seen from my side
        self.assertEqual([p["win_pct"] for p in h["progress"]], [100, 50])          # oldest first
        self.assertEqual(len(h["records"]), 2)
        self.assertEqual(len(player_history(self.user, c1.pk)["matches"]), 1)       # filter

        r = self.client.get("/me/stats/")
        self.assertContains(r, "1–1")
        self.assertContains(r, "<svg class=\"chart\"", count=2)
        self.assertContains(r, "Spring")
        self.assertContains(self.client.get(f"/me/stats/?competition={c2.pk}"), "4–11, 6–11")

    def test_unfinished_games_are_not_history(self):
        c, d = self.league("Now", timezone.localdate())
        g = Game.objects.get(division=d)
        g.a1.user = self.user
        g.a1.save()
        self.assertEqual(player_history(self.user)["career"].played, 0)
        self.assertContains(self.client.get("/me/stats/"), "No finished matches yet")
