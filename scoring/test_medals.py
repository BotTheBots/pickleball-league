import datetime

from django.contrib.auth.models import User
from django.test import TestCase
from django.utils import timezone

from leagues.models import Competition, Division, Player
from leagues.services import generate_teams
from leagues.testutils import player_client
from scheduling.engine import build_plan, save_plan
from scheduling.models import Game
from tournaments.models import BracketMatch
from tournaments.services import generate_bracket

from .medals import entry_result
from .services import admin_set_score

A_WINS = [[11, 4], [11, 6]]


class MedalTests(TestCase):
    def setUp(self):
        self.org = User.objects.create_user("org")

    def division(self, kind="tournament", start=None, players=12, advance=4):
        comp = Competition.objects.create(name="Cup", kind=kind, owner=self.org, weeks=1, advance_count=advance,
                                          start_date=start or timezone.localdate(), signups_open=False)
        d = Division.objects.create(competition=comp, level="advanced", kind="womens", games_per_session=3)
        for i in range(players):
            Player.objects.create(division=d, name=f"W{i}", gender="F")
        generate_teams(d, seed=1)
        save_plan(comp, build_plan(comp, seed=1))
        for g in Game.objects.filter(division=d):
            admin_set_score(g, A_WINS, self.org)
        return comp, d

    def play_bracket(self, d):
        generate_bracket(d)
        for rnd in (1, 2):
            for m in BracketMatch.objects.filter(division=d, round_no=rnd, is_bye=False):
                m.refresh_from_db()
                admin_set_score(m.game, A_WINS, self.org)   # side A (better seed) wins
        return {m.round_no: m for m in BracketMatch.objects.filter(division=d)}

    def member(self, team_id):
        return Player.objects.filter(team_id=team_id).first()

    def test_bracket_medals_both_semifinal_losers_get_bronze(self):
        comp, d = self.division()
        self.play_bracket(d)
        final = BracketMatch.objects.get(division=d, round_no=2)
        semis = list(BracketMatch.objects.filter(division=d, round_no=1))
        self.assertEqual(entry_result(self.member(final.winner_id)).medal, "gold")
        loser = final.team_b_id if final.winner_id == final.team_a_id else final.team_a_id
        self.assertEqual(entry_result(self.member(loser)).medal, "silver")
        bronzes = [m.team_b_id for m in semis]
        self.assertEqual([entry_result(self.member(t)).medal for t in bronzes], ["bronze", "bronze"])

    def test_bracket_bronze_only_for_better_seed(self):
        comp, d = self.division()
        comp.bronze_rule = Competition.BRONZE_BETTER_SEED
        comp.save()
        self.play_bracket(d)
        semis = list(BracketMatch.objects.filter(division=d, round_no=1))
        by_seed = sorted((m.seed_b, m.team_b_id) for m in semis)        # losers' seeds
        self.assertEqual(entry_result(self.member(by_seed[0][1])).medal, "bronze")
        self.assertIsNone(entry_result(self.member(by_seed[1][1])).medal)

    def test_no_medals_until_the_final_is_played(self):
        comp, d = self.division()
        generate_bracket(d)
        r = entry_result(d.players.filter(team__isnull=False).first())
        self.assertEqual(r.status, "ongoing")
        self.assertIsNone(r.medal)

    def test_league_without_playoffs_uses_final_standings(self):
        comp, d = self.division(kind="league", start=timezone.localdate() - datetime.timedelta(days=14))
        self.assertTrue(comp.season_complete())
        results = {p.team_id: entry_result(p) for p in d.players.all()}
        medals = sorted((r.place, r.medal) for r in results.values() if r.medal)
        self.assertEqual({m for _, m in medals}, {"gold", "silver", "bronze"})
        self.assertTrue(all(r.status == "finished" for r in results.values()))

    def test_ongoing_shows_neighbours_and_links_to_my_row(self):
        comp, d = self.division(kind="league")
        Game.objects.filter(division=d).update(status=Game.SCHEDULED, scores=[])
        g = Game.objects.filter(division=d).first()
        admin_set_score(g, A_WINS, self.org)
        c, me = player_client("pat")
        entry = d.players.filter(team__isnull=False).order_by("pk")[2]
        entry.user = me
        entry.save()
        r = entry_result(entry)
        self.assertEqual(r.status, "ongoing")
        self.assertIn(0, [dist for _, dist in r.window])
        self.assertLessEqual(len(r.window), 5)
        page = c.get("/me/stats/")
        self.assertContains(page, "Where you stand now")
        self.assertContains(page, f"?division={d.pk}#row-{entry.team_id}")
        self.assertContains(c.get(f"/c/{comp.pk}/standings/?division={d.pk}"), f'id="row-{entry.team_id}"')

    def test_stats_page_trophy_case(self):
        comp, d = self.division()
        self.play_bracket(d)
        champ = self.member(BracketMatch.objects.get(division=d, round_no=2).winner_id)
        c, me = player_client("champ")
        champ.user = me
        champ.save()
        page = c.get("/me/stats/")
        self.assertContains(page, "Trophy case")
        self.assertContains(page, "Won the final")
