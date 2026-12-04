import datetime

from django.contrib.auth.models import User
from django.test import TestCase
from django.utils import timezone

from leagues.models import Competition, Division, Player
from leagues.services import generate_teams
from scheduling.engine import build_plan, save_plan
from scheduling.models import Game

from leagues.testutils import player_client

from . import services
from .standings import division_standings

R = [[11, 5], [9, 11], [11, 3]]  # side A wins the match 2 games to 1 (31 points to 19)


class ScoreFlowTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_user("org", password="x")
        self.comp = Competition.objects.create(
            name="L", owner=self.admin, start_date=timezone.localdate(), weeks=1,
            allow_player_scores=True)
        self.div = Division.objects.create(competition=self.comp, level="beginner", kind="mens",
                                           games_per_session=1)
        for i in range(4):
            Player.objects.create(division=self.div, name=f"P{i}", gender="M")
        generate_teams(self.div, seed=1)
        save_plan(self.comp, build_plan(self.comp, seed=1))
        self.game = Game.objects.get()
        self.a, self.b = self.game.a1, self.game.b1

    def post_scores(self, client, scores):
        data = {"submit": "1"}
        for i, (x, y) in enumerate(scores, 1):
            data[f"game_{i}_a"], data[f"game_{i}_b"] = x, y
        return client.post(f"/game/{self.game.pk}/", data)

    def claim(self, player):
        c, _ = player_client(f"user{player.pk}")
        c.post(f"/join/{self.div.join_code}/claim/{player.pk}/")
        return c

    def test_player_submit_then_opponent_confirms(self):
        services.player_submit(self.game, self.a, R)
        self.game.refresh_from_db()
        self.assertEqual(self.game.status, Game.PENDING)
        self.assertEqual(division_standings(self.div)[0].played, 0, "pending scores don't count")
        teammate = self.game.a2
        self.assertFalse(services.player_can_respond(self.game, teammate))
        services.player_respond(self.game, self.b, accept=True)
        self.game.refresh_from_db()
        self.assertEqual(self.game.status, Game.FINAL)
        top = division_standings(self.div)[0]
        self.assertEqual((top.played, top.wins, top.losses, top.points_for), (1, 1, 0, 31))

    def test_dispute_flags_game(self):
        services.player_submit(self.game, self.a, R)
        services.player_respond(self.game, self.b, accept=False, note="We won round 2")
        self.game.refresh_from_db()
        self.assertEqual(self.game.status, Game.DISPUTED)
        services.admin_set_score(self.game, R, self.admin)
        self.game.refresh_from_db()
        self.assertEqual(self.game.status, Game.FINAL)

    def test_players_locked_out_after_game_day(self):
        session = self.game.session
        session.date = timezone.localdate() - datetime.timedelta(days=1)
        session.save()
        self.game.refresh_from_db()
        self.assertFalse(services.player_can_submit(self.game, self.a))
        with self.assertRaises(services.ScoreError):
            services.player_submit(self.game, self.a, R)

    def test_player_scores_disabled(self):
        self.comp.allow_player_scores = False
        self.comp.save()
        self.game.refresh_from_db()
        self.assertFalse(services.player_can_submit(self.game, self.a))

    def test_views_enforce_roles(self):
        # spectator can view but not submit
        spec = self.client_class()
        spec.get(f"/join/{self.comp.spectator_code}/")
        self.assertEqual(spec.get(f"/game/{self.game.pk}/").status_code, 200)
        self.post_scores(spec, R)
        self.game.refresh_from_db()
        self.assertEqual(self.game.status, Game.SCHEDULED)
        # stranger can't even view
        self.assertEqual(self.client_class().get(f"/game/{self.game.pk}/").status_code, 403)
        # player submits via the page, opponent confirms via the page
        self.post_scores(self.claim(self.a), R)
        self.game.refresh_from_db()
        self.assertEqual(self.game.status, Game.PENDING)
        self.claim(self.b).post(f"/game/{self.game.pk}/respond/", {"action": "confirm"})
        self.game.refresh_from_db()
        self.assertEqual(self.game.status, Game.FINAL)

    def test_validation(self):
        bad = [
            {"game_1_a": "11", "game_1_b": "11"},                                   # tie
            {"game_1_a": "11", "game_1_b": "4"},                                    # nobody won 2
            {"game_1_a": "11", "game_1_b": "4", "game_2_a": "11", "game_2_b": "6",
             "game_3_a": "11", "game_3_b": "2"},                                    # game 3 not needed
        ]
        for data in bad:
            with self.assertRaises(services.ScoreError):
                services.parse_scores(self.game, data)
        ok = services.parse_scores(self.game, {"game_1_a": "11", "game_1_b": "4",
                                               "game_2_a": "11", "game_2_b": "9"})
        self.assertEqual(ok, [[11, 4], [11, 9]])
        self.assertEqual(self.game.rounds_count, 3, "men's round robin is best 2 of 3")

    def test_standings_wins_first_then_points(self):
        from .standings import Row, rank_rows
        rows = [Row(1, "A", wins=2, losses=1, points_for=60), Row(2, "B", wins=2, losses=1, points_for=75),
                Row(3, "C", wins=3, losses=0, points_for=50), Row(4, "D", wins=1, losses=2, points_for=99)]
        self.assertEqual([r.name for r in rank_rows(list(rows), "wins")], ["C", "B", "A", "D"])
        self.assertEqual([r.name for r in rank_rows(list(rows), "points")], ["D", "B", "A", "C"])
