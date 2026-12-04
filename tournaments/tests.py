from django.contrib.auth.models import User
from django.test import TestCase
from django.utils import timezone

from leagues.models import Competition, Division, Player
from leagues.services import generate_teams
from scheduling.engine import build_plan, save_plan
from scheduling.models import Game
from scoring.services import admin_set_score

from .models import BracketMatch
from .services import generate_bracket, seed_order


class BracketTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_user("org")
        self.comp = Competition.objects.create(
            name="T", kind="tournament", owner=self.admin, start_date=timezone.localdate(), weeks=1,
            advance_count=3, bracket_format=3)
        self.div = Division.objects.create(competition=self.comp, level="advanced", kind="womens",
                                           games_per_session=3)
        for i in range(10):
            Player.objects.create(division=self.div, name=f"W{i}", gender="F")
        generate_teams(self.div, seed=1)
        save_plan(self.comp, build_plan(self.comp, seed=1))
        for g in Game.objects.all():
            admin_set_score(g, [[11, 4], [11, 6]], self.admin)

    def test_seed_order(self):
        self.assertEqual(seed_order(4), [1, 4, 2, 3])
        self.assertEqual(seed_order(8), [1, 8, 4, 5, 2, 7, 3, 6])

    def test_three_teams_top_seed_gets_bye_and_winner_advances(self):
        generate_bracket(self.div)
        r1 = list(BracketMatch.objects.filter(division=self.div, round_no=1))
        bye = next(m for m in r1 if m.is_bye)
        self.assertEqual(bye.seed_a, 1)
        final = BracketMatch.objects.get(division=self.div, round_no=2)
        self.assertEqual(final.seed_a, 1)
        self.assertIsNone(final.game)

        semi = next(m for m in r1 if not m.is_bye)
        self.assertEqual(semi.game.rounds_count, 3)
        rr_end = max(g.end_minute for g in Game.objects.filter(stage="rr"))
        self.assertGreaterEqual(semi.game.start_minute, rr_end)
        admin_set_score(semi.game, [[11, 5], [7, 11], [11, 9]], self.admin)  # side A wins 2-1
        final.refresh_from_db()
        self.assertEqual(final.team_b_id, semi.team_a_id)
        self.assertIsNotNone(final.game)
        self.assertGreaterEqual(final.game.start_minute, semi.game.end_minute)

        admin_set_score(final.game, [[11, 2], [11, 3]], self.admin)
        final.refresh_from_db()
        self.assertEqual(final.winner_id, final.team_a_id)


class BracketCourtTests(TestCase):
    def test_bracket_games_stay_on_the_divisions_own_courts(self):
        admin = User.objects.create_user("org2")
        comp = Competition.objects.create(name="Courts", kind="tournament", owner=admin,
                                          start_date=timezone.localdate(), weeks=1, advance_count=4)
        for kind, g in (("mens", "M"), ("womens", "F")):
            d = Division.objects.create(competition=comp, level="advanced", kind=kind, games_per_session=3)
            for i in range(12):
                Player.objects.create(division=d, name=f"{kind}{i}", gender=g)
            generate_teams(d, seed=1)
        save_plan(comp, build_plan(comp, seed=1))
        for g in Game.objects.filter(session__competition=comp):
            admin_set_score(g, [[11, 4], [11, 6]], admin)
        for d in comp.divisions.all():
            generate_bracket(d)
        for d in comp.divisions.all():
            rr = set(Game.objects.filter(division=d, stage="rr").values_list("court", flat=True))
            bracket = set(Game.objects.filter(division=d, stage="bracket").values_list("court", flat=True))
            self.assertTrue(bracket, f"{d} has bracket games")
            self.assertLessEqual(bracket, rr, f"{d}: bracket courts {bracket} outside its courts {rr}")
