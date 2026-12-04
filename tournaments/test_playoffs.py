import datetime

from django.contrib.auth.models import User
from django.test import TestCase
from django.utils import timezone

from leagues.models import Competition, Division, Player
from leagues.services import generate_teams
from scheduling.engine import build_plan, save_plan
from scheduling.models import Game
from scoring.services import admin_set_score

from .models import BracketMatch
from .services import BracketError, generate_bracket

WIN = [[11, 4], [6, 11], [11, 5]]


class PlayoffTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_user("org", password="Pw-123456-xyz")
        self.client.login(username="org", password="Pw-123456-xyz")
        self.comp = Competition.objects.create(
            name="League", owner=self.admin, weeks=2,
            start_date=timezone.localdate() - datetime.timedelta(days=14))
        self.div = Division.objects.create(competition=self.comp, level="beginner", kind="mixed",
                                           games_per_session=2)
        for i in range(5):
            Player.objects.create(division=self.div, name=f"M{i}", gender="M")
            Player.objects.create(division=self.div, name=f"W{i}", gender="F")
        generate_teams(self.div, seed=1)
        save_plan(self.comp, build_plan(self.comp, seed=1))

    def finish_season(self):
        for g in Game.objects.filter(session__competition=self.comp, stage=Game.ROUND_ROBIN):
            admin_set_score(g, WIN, self.admin)

    def test_league_without_playoffs_has_no_bracket(self):
        self.finish_season()
        with self.assertRaises(BracketError):
            generate_bracket(self.div)
        r = self.client.get(f"/c/{self.comp.pk}/standings/")
        self.assertContains(r, "The regular season is done")
        self.assertContains(r, "final standings decide the winner")
        # Spectators are told plainly, not shown a broken page
        spec = self.client_class()
        spec.get(f"/join/{self.comp.spectator_code}/")
        self.assertRedirects(spec.get(f"/c/{self.comp.pk}/bracket/"), f"/c/{self.comp.pk}/standings/")

    def test_no_offer_until_season_is_done(self):
        self.comp.start_date = timezone.localdate()
        self.comp.save()
        self.comp.sync_sessions()
        r = self.client.get(f"/c/{self.comp.pk}/standings/")
        self.assertNotContains(r, "The regular season is done")
        self.assertContains(r, "Add playoffs")  # still possible any time

    def test_decline_hides_the_offer(self):
        self.finish_season()
        self.client.post(f"/c/{self.comp.pk}/playoffs/", {"action": "decline"})
        self.comp.refresh_from_db()
        self.assertTrue(self.comp.playoffs_declined)
        self.assertNotContains(self.client.get(f"/c/{self.comp.pk}/standings/"), "The regular season is done")

    def test_add_playoffs_at_end_on_extra_night(self):
        self.finish_season()
        r = self.client.post(f"/c/{self.comp.pk}/playoffs/", {
            "action": "enable", "advance_count": 4, "bracket_format": 3, "bronze_rule": "both", "playoff_night": "on"})
        self.assertRedirects(r, f"/c/{self.comp.pk}/bracket/")
        self.comp.refresh_from_db()
        self.assertTrue(self.comp.playoffs)
        night = self.comp.sessions.get(is_playoff=True)
        self.assertEqual(night.number, 3)
        self.assertEqual(night.date, self.comp.start_date + datetime.timedelta(weeks=2))

        self.client.post(f"/c/{self.comp.pk}/bracket/generate-all/")
        semis = BracketMatch.objects.filter(division=self.div, round_no=1, is_bye=False)
        self.assertEqual(semis.count(), 2)
        for m in semis:
            self.assertEqual(m.game.session, night)
            self.assertEqual(m.game.rounds_count, 3)
        r = self.client.get(f"/c/{self.comp.pk}/bracket/")
        self.assertContains(r, "Playoffs")

        # Regenerating the regular schedule never puts games on the playoff night
        save_plan(self.comp, build_plan(self.comp, seed=2))
        self.assertFalse(Game.objects.filter(session=night, stage=Game.ROUND_ROBIN).exists())

    def test_playoffs_chosen_at_start_play_after_last_week(self):
        self.comp.playoffs = True
        self.comp.save()
        self.comp.sync_sessions()
        self.assertFalse(self.comp.sessions.filter(is_playoff=True).exists())
        self.finish_season()
        generate_bracket(self.div)
        last_week = self.comp.sessions.get(number=2)
        rr_end = max(g.end_minute for g in Game.objects.filter(session=last_week, stage=Game.ROUND_ROBIN))
        for m in BracketMatch.objects.filter(division=self.div, round_no=1, is_bye=False):
            self.assertEqual(m.game.session, last_week)
            self.assertGreaterEqual(m.game.start_minute, rr_end)

    def test_turning_playoffs_off_removes_them(self):
        self.comp.playoffs, self.comp.playoff_night = True, True
        self.comp.save()
        self.comp.sync_sessions()
        self.finish_season()
        generate_bracket(self.div)
        self.client.post(f"/c/{self.comp.pk}/playoffs/", {"action": "disable"})
        self.comp.refresh_from_db()
        self.assertFalse(self.comp.playoffs)
        self.assertFalse(Game.objects.filter(stage=Game.BRACKET).exists())
        self.assertFalse(self.comp.sessions.filter(is_playoff=True).exists())

    def test_create_form_offers_playoffs(self):
        r = self.client.get("/c/new/")
        self.assertContains(r, "End-of-season playoffs")
