import datetime

from django.contrib.auth.models import User
from django.test import TestCase
from django.utils import timezone

from leagues.models import Competition, Division, Player
from leagues.services import generate_teams
from scheduling.engine import build_plan, save_plan
from scheduling.models import Game

from . import services
from .standings import division_standings

R = [[11, 5], [11, 7], [9, 11], [11, 3]]  # A wins 3 rounds to 1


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
            data[f"round_{i}_a"], data[f"round_{i}_b"] = x, y
        return client.post(f"/game/{self.game.pk}/", data)

    def claim(self, player):
        c = self.client_class()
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
        self.assertEqual((top.wins, top.losses, top.points_for), (3, 1, 42))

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
        with self.assertRaises(services.ScoreError):
            services.parse_scores(self.game, {"round_1_a": "11", "round_1_b": "11"})
        with self.assertRaises(services.ScoreError):
            services.parse_scores(self.game, {"round_1_a": "11", "round_1_b": "4"})  # needs 4 rounds

    def test_ranking_by_points(self):
        services.admin_set_score(self.game, [[11, 0], [0, 11], [0, 11], [11, 10]], self.admin)
        by_wins = division_standings(self.div, "wins")
        by_points = division_standings(self.div, "points")
        self.assertEqual(by_wins[0].wins, 2)
        self.assertGreaterEqual(by_points[0].points_for, by_points[1].points_for)
