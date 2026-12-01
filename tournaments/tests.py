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
            admin_set_score(g, [[11, 4]] * 3 + [[4, 11]], self.admin)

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
        rr_last = Game.objects.filter(stage="rr").order_by("-slot").first().slot
        self.assertGreater(semi.game.slot, rr_last)
        admin_set_score(semi.game, [[11, 5], [7, 11], [11, 9]], self.admin)  # side A wins 2-1
        final.refresh_from_db()
        self.assertEqual(final.team_b_id, semi.team_a_id)
        self.assertIsNotNone(final.game)
        self.assertGreater(final.game.slot, semi.game.slot)

        admin_set_score(final.game, [[11, 2], [11, 3]], self.admin)
        final.refresh_from_db()
        self.assertEqual(final.winner_id, final.team_a_id)
