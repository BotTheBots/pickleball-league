import datetime
import random
from collections import Counter

from django.contrib.auth.models import User
from django.test import TestCase

from leagues.models import Competition, Division, Player
from leagues.services import effective_caps, generate_teams, suggest_court_split

from .engine import build_plan, circle_round, save_plan
from .models import Game


def make_comp(**kw):
    user = User.objects.get_or_create(username="org")[0]
    defaults = dict(name="L", owner=user, start_date=datetime.date(2026, 1, 1), weeks=4,
                    start_time=datetime.time(18), end_time=datetime.time(22))
    defaults.update(kw)
    return Competition.objects.create(**defaults)


def add_players(division, n, gender=None):
    for i in range(n):
        g = gender or ("M" if i % 2 == 0 else "F")
        Player.objects.create(division=division, name=f"{division.kind}{division.level}{i}", gender=g)


class CircleTests(TestCase):
    def test_every_pair_meets_once_per_cycle(self):
        items = list(range(6))
        pairs = Counter()
        for r in range(5):
            for a, b in circle_round(items, r):
                pairs[frozenset((a, b))] += 1
        self.assertEqual(len(pairs), 15)
        self.assertTrue(all(v == 1 for v in pairs.values()))


class EngineTests(TestCase):
    def assert_valid(self, comp):
        """No court or person is booked for two overlapping matches; caps are respected."""
        caps = effective_caps(comp)
        for s in comp.sessions.all():
            games = list(s.games.select_related("a1", "a2", "b1", "b2", "division"))
            for g in games:
                self.assertTrue(1 <= g.court <= comp.num_courts)
                self.assertEqual(g.duration, g.division.minutes)
                during = [h for h in games if h.start_minute < g.end_minute and g.start_minute < h.end_minute]
                self.assertEqual(sum(1 for h in during if h.court == g.court), 1, "court double booked")
                mine = {p.person_key for p in (g.a1, g.a2, g.b1, g.b2) if p}
                for h in during:
                    if h.pk != g.pk:
                        theirs = {p.person_key for p in (h.a1, h.a2, h.b1, h.b2) if p}
                        self.assertFalse(mine & theirs, f"person double booked: {mine & theirs}")
                at_start = Counter(h.division_id for h in games if h.start_minute <= g.start_minute < h.end_minute)
                for d, n in at_start.items():
                    self.assertLessEqual(n, caps[d])

    def test_many_random_setups(self):
        rng = random.Random(0)
        combos = [(lvl, k) for lvl, _ in Division.LEVEL_CHOICES for k, _ in Division.KIND_CHOICES]
        for trial in range(6):
            comp = make_comp(name=f"T{trial}", num_courts=rng.choice([4, 6, 8]))
            for lvl, kind in rng.sample(combos, rng.randint(1, 8)):
                d = Division.objects.create(competition=comp, level=lvl, kind=kind,
                                            games_per_session=rng.randint(1, 4),
                                            court_cap=rng.choice([0, 0, 1, 2, 3]))
                gender = {"mens": "M", "womens": "F"}.get(kind)
                add_players(d, rng.randint(3, 18), gender)
                generate_teams(d, seed=trial)
            save_plan(comp, build_plan(comp, seed=trial))
            self.assert_valid(comp)

    def test_teams_stay_fixed_and_opponents_rotate(self):
        comp = make_comp()
        d = Division.objects.create(competition=comp, level="beginner", kind="mens", games_per_session=2)
        add_players(d, 12, "M")
        generate_teams(d)
        save_plan(comp, build_plan(comp, seed=1))
        for g in Game.objects.filter(division=d):
            self.assertEqual({g.a1_id, g.a2_id}, set(g.team_a.players.values_list("pk", flat=True)))
        # 6 teams, 8 rounds -> every pair meets at least once
        pairs = {frozenset((g.team_a_id, g.team_b_id)) for g in Game.objects.filter(division=d)}
        self.assertEqual(len(pairs), 15)

    def test_mixed_teams_are_one_man_one_woman(self):
        comp = make_comp()
        d = Division.objects.create(competition=comp, level="beginner", kind="mixed")
        add_players(d, 10)
        generate_teams(d)
        for t in d.teams.all():
            self.assertEqual(sorted(t.players.values_list("gender", flat=True)), ["F", "M"])

    def scramble_night(self, n):
        comp = make_comp(name=f"S{n}", weeks=1)
        d = Division.objects.create(competition=comp, level="beginner", kind="scramble")
        add_players(d, n)
        save_plan(comp, build_plan(comp, seed=n))
        self.assert_valid(comp)
        return d, list(Game.objects.filter(division=d))

    def test_scramble_everyone_partners_everyone_once(self):
        from itertools import combinations
        for n in (8, 9, 12, 13):          # sizes where an exact rotation exists
            d, games = self.scramble_night(n)
            partners = Counter(frozenset(x) for g in games for x in ((g.a1_id, g.a2_id), (g.b1_id, g.b2_id)))
            everyone = {frozenset(p) for p in combinations(d.players.values_list("pk", flat=True), 2)}
            self.assertEqual(set(partners), everyone, f"{n} players: some pair never partnered")
            self.assertEqual(max(partners.values()), 1, f"{n} players: a pair partnered twice")
            self.assertEqual(len(games), n * (n - 1) // 4)
            self.assertTrue(all(g.rounds_count == 1 for g in games), "scramble matches are one game")
            per_player = Counter(p for g in games for p in (g.a1_id, g.a2_id, g.b1_id, g.b2_id))
            self.assertEqual(set(per_player.values()), {n - 1})

    def test_scramble_awkward_sizes_still_cover_everyone(self):
        from itertools import combinations
        for n in (6, 7, 10, 11):          # one partnership may repeat; nobody is missed
            d, games = self.scramble_night(n)
            partners = Counter(frozenset(x) for g in games for x in ((g.a1_id, g.a2_id), (g.b1_id, g.b2_id)))
            everyone = {frozenset(p) for p in combinations(d.players.values_list("pk", flat=True), 2)}
            self.assertEqual(set(partners) & everyone, everyone, f"{n} players: some pair never partnered")
            self.assertLessEqual(sum(v - 1 for v in partners.values()), 1)

    def test_fixed_team_matches_are_best_of_three(self):
        comp = make_comp(weeks=1)
        d = Division.objects.create(competition=comp, level="beginner", kind="womens")
        add_players(d, 8, "F")
        generate_teams(d)
        save_plan(comp, build_plan(comp, seed=1))
        self.assertTrue(all(g.rounds_count == 3 for g in Game.objects.filter(division=d)))

    def test_unavailable_team_sits_out(self):
        comp = make_comp(weeks=2)
        comp.sync_sessions()
        d = Division.objects.create(competition=comp, level="beginner", kind="womens")
        add_players(d, 8, "F")
        generate_teams(d)
        week2 = comp.sessions.get(number=2)
        away = d.players.first()
        away.unavailable_sessions.add(week2)
        save_plan(comp, build_plan(comp, seed=1))
        self.assertFalse(Game.objects.filter(session=week2, team_a=away.team).exists())
        self.assertFalse(Game.objects.filter(session=week2, team_b=away.team).exists())
        self.assertTrue(Game.objects.filter(session__number=1, division=d).filter(team_a=away.team).exists()
                        or Game.objects.filter(session__number=1, division=d, team_b=away.team).exists())

    def test_big_division_capped_still_everyone_plays(self):
        comp = make_comp(weeks=1)
        d = Division.objects.create(competition=comp, level="advanced", kind="mens", court_cap=3,
                                    games_per_session=3)
        add_players(d, 20, "M")  # 10 teams want 5 courts, capped at 3
        generate_teams(d)
        plan = build_plan(comp, seed=1)
        save_plan(comp, plan)
        self.assert_valid(comp)
        played = Counter()
        for g in Game.objects.filter(division=d):
            played[g.team_a_id] += 1
            played[g.team_b_id] += 1
        self.assertEqual(set(played.values()), {3})

    def test_court_split_suggestion(self):
        comp = make_comp()
        men = Division.objects.create(competition=comp, level="beginner", kind="mens")
        women = Division.objects.create(competition=comp, level="beginner", kind="womens")
        add_players(men, 24, "M")    # 12 teams -> 6 courts wanted
        add_players(women, 8, "F")   # 4 teams -> 2 courts wanted
        generate_teams(men)
        generate_teams(women)
        comp.num_courts = 6
        split = suggest_court_split(comp)
        self.assertEqual(sum(split.values()), 6)
        self.assertGreater(split[men.pk], split[women.pk])
        self.assertGreaterEqual(split[women.pk], 1)


class TimingTests(TestCase):
    """Different match lengths per division, and people in more than one division."""

    def test_scramble_uses_its_own_shorter_match_length(self):
        comp = make_comp(weeks=1)
        teams = Division.objects.create(competition=comp, level="beginner", kind="mens", games_per_session=2)
        scr = Division.objects.create(competition=comp, level="beginner", kind="scramble", match_minutes=15)
        add_players(teams, 8, "M")
        add_players(scr, 8)
        generate_teams(teams)
        save_plan(comp, build_plan(comp, seed=1))
        self.assertEqual(set(Game.objects.filter(division=scr).values_list("duration", flat=True)), {15})
        self.assertEqual(set(Game.objects.filter(division=teams).values_list("duration", flat=True)), {30})
        EngineTests.assert_valid(self, comp)

    def test_same_person_in_two_divisions_is_never_double_booked(self):
        from leagues.testutils import player_client
        comp = make_comp(weeks=1, num_courts=8)
        men = Division.objects.create(competition=comp, level="beginner", kind="mens", games_per_session=3)
        scr = Division.objects.create(competition=comp, level="beginner", kind="scramble", match_minutes=15)
        # Eight people play both divisions: same account in each, or the same name typed by the organizer.
        for i in range(8):
            _, user = player_client(f"both{i}", f"Both{i}", "Player")
            Player.objects.create(division=men, name=f"Both{i} Player", gender="M", user=user)
            Player.objects.create(division=scr, name=f"Both{i} Player", gender="M", user=user)
        for i in range(4):  # typed in by name only, in both divisions
            Player.objects.create(division=men, name=f"Typed {i}", gender="M")
            Player.objects.create(division=scr, name=f"typed  {i}", gender="M")
        generate_teams(men, seed=4)
        save_plan(comp, build_plan(comp, seed=4))
        self.assertTrue(Game.objects.filter(division=men).exists())
        self.assertTrue(Game.objects.filter(division=scr).exists())
        EngineTests.assert_valid(self, comp)

    def test_rebuild_keeps_played_weeks(self):
        comp = make_comp(weeks=3)
        d = Division.objects.create(competition=comp, level="beginner", kind="womens", games_per_session=1)
        add_players(d, 8, "F")
        generate_teams(d)
        save_plan(comp, build_plan(comp, seed=1))
        from scoring.services import admin_set_score
        week1 = list(Game.objects.filter(session__number=1))
        admin_set_score(week1[0], [[11, 3], [11, 4]], comp.owner)
        kept_ids = {g.pk for g in week1}
        plan = build_plan(comp, seed=2)
        self.assertEqual([s.number for s in plan.kept], [1])
        self.assertEqual([sp.session.number for sp in plan.sessions], [2, 3])
        save_plan(comp, plan)
        self.assertEqual(set(Game.objects.filter(session__number=1).values_list("pk", flat=True)), kept_ids)
        self.assertEqual(Game.objects.get(pk=week1[0].pk).status, Game.FINAL)
        self.assertTrue(Game.objects.filter(session__number=3).exists())


class SchedulePageTests(TestCase):
    """The schedule groups games by start time; only the slot being played (or next) starts open."""

    def setUp(self):
        from leagues.testutils import organizer_client
        self.client, org = organizer_client("orgsched")
        self.comp = make_comp(weeks=1, owner=org)
        div = Division.objects.create(competition=self.comp, level="beginner", kind="scramble")
        add_players(div, 8)
        save_plan(self.comp, build_plan(self.comp, seed=1))
        self.games = Game.objects.filter(session__competition=self.comp)
        self.url = f"/c/{self.comp.pk}/schedule/?week=1"

    def slots(self):
        r = self.client.get(self.url)
        self.assertEqual(r.status_code, 200)
        return r.context["slots"]

    def test_first_unfinished_slot_is_the_only_open_one(self):
        slots = self.slots()
        self.assertGreater(len(slots), 1)
        self.assertEqual([s["open"] for s in slots], [True] + [False] * (len(slots) - 1))
        # Finish the first time slot: the next one opens instead.
        first = min(g.start_minute for g in self.games)
        self.games.filter(start_minute=first).update(status=Game.FINAL)
        slots = self.slots()
        self.assertEqual(slots[0]["left"], 0)
        self.assertEqual([s["open"] for s in slots][:2], [False, True])

    def test_finished_week_starts_collapsed(self):
        self.games.update(status=Game.FINAL)
        self.assertFalse(any(s["open"] for s in self.slots()))

    def test_players_see_their_own_games_on_top(self):
        from leagues.testutils import player_client
        c, user = player_client("schedp")
        p = Player.objects.filter(division__competition=self.comp).first()
        p.user = user
        p.save()
        s = c.session
        s["spectating"] = [self.comp.pk]
        s.save()
        r = c.get(self.url)
        self.assertEqual(r.status_code, 200)
        mine = r.context["my_games"]
        self.assertTrue(mine)
        self.assertTrue(all(p.pk in {g.a1_id, g.a2_id, g.b1_id, g.b2_id} for g in mine))
        self.assertContains(r, "Your games")
        # Organizers aren't on a roster, so they don't get the section.
        self.assertNotContains(self.client.get(self.url), "Your games")
