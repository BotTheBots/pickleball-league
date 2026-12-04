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
        caps = effective_caps(comp)
        for s in comp.sessions.all():
            games = list(s.games.all())
            self.assertEqual(max(Counter((g.slot, g.court) for g in games).values(), default=1), 1)
            for slot in {g.slot for g in games}:
                in_slot = [g for g in games if g.slot == slot]
                people = [p for g in in_slot for p in (g.a1_id, g.a2_id, g.b1_id, g.b2_id) if p]
                self.assertEqual(len(people), len(set(people)), "player double booked")
                self.assertLessEqual(len(in_slot), comp.num_courts)
                for d, n in Counter(g.division_id for g in in_slot).items():
                    self.assertLessEqual(n, caps[d])
                for g in in_slot:
                    self.assertTrue(1 <= g.court <= comp.num_courts)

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
