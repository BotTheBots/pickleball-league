"""The scheduling engine.

Building a schedule happens in three steps:

1. **Matchups**: fixed-team divisions use a round-robin "circle" rotation that continues
   from week to week, so opponents change while teams stay the same. An odd team count adds
   a dummy opponent, which spreads byes evenly. Scramble divisions use the same rotation
   on players so that, each night, every player partners with every other player once.
2. **Availability**: a team sits out a week if one of its players marked that week
   unavailable. A scramble player who is away simply isn't drawn that week.
3. **Court packing**: each week the games of every division share the courts. Time slot by
   time slot, divisions take turns claiming courts until they hit their court cap, the
   courts run out, or every remaining game involves someone already playing in that slot.
   Nobody plays twice in one slot and no court is double-booked. Games that don't fit wait
   for the next slot, so every team still plays.

`build_plan()` is a dry run that changes nothing, which is what the preview page uses.
`save_plan()` writes the result to the database.
"""
import datetime
import itertools
import random
from collections import Counter
from dataclasses import dataclass, field

from django.db import transaction

from leagues.services import effective_caps

from .models import Game, Session

MAX_SLOTS = 200


@dataclass
class PlannedGame:
    division_id: int
    a: tuple  # player ids
    b: tuple
    team_a_id: int | None = None
    team_b_id: int | None = None
    slot: int | None = None
    court: int | None = None

    @property
    def player_ids(self):
        return set(self.a) | set(self.b)


@dataclass
class SessionPlan:
    session: Session
    games: list = field(default_factory=list)
    slots_used: int = 0
    finish: datetime.time | None = None
    fits: bool = True
    sitting_out: dict = field(default_factory=dict)  # division_id -> [names]


@dataclass
class Plan:
    sessions: list
    caps: dict
    warnings: list
    games_per_unit: dict  # division_id -> {team/player name: games in season}
    seed: int

    @property
    def all_fit(self):
        return all(s.fits for s in self.sessions)

    @property
    def total_games(self):
        return sum(len(s.games) for s in self.sessions)


# ---------------------------------------------------------------- matchups
def circle_round(items, k):
    """Pairs for round k of a round robin (circle method). `items` has an even length."""
    n = len(items)
    rot = k % (n - 1)
    fixed, rest = items[0], items[1:]
    rest = rest[rot:] + rest[:rot]
    order = [fixed] + rest
    return [(order[i], order[n - 1 - i]) for i in range(n // 2)]


def fixed_team_games(division, teams, sessions, unavailable):
    """Return {session.pk: [PlannedGame]} and {session.pk: [teams sitting out]}."""
    out, sitting = {}, {}
    if len(teams) < 2:
        return out, sitting
    items = list(teams) + ([None] if len(teams) % 2 else [])
    per = division.games_per_session
    for s_idx, session in enumerate(sessions):
        away = unavailable.get(session.pk, set())
        out_teams = {t.pk for t in teams if any(p.pk in away for p in t.members)}
        games = []
        for r in range(s_idx * per, s_idx * per + per):
            for t1, t2 in circle_round(items, r):
                if t1 is None or t2 is None or t1.pk in out_teams or t2.pk in out_teams:
                    continue
                if r % 2:
                    t1, t2 = t2, t1  # alternate sides for variety
                games.append(PlannedGame(division.pk,
                                         tuple(p.pk for p in t1.members),
                                         tuple(p.pk for p in t2.members),
                                         t1.pk, t2.pk))
        out[session.pk] = games
        sitting[session.pk] = [t.name for t in teams if t.pk in out_teams]
    return out, sitting


def partner_rotation(player_ids, rng):
    """Scramble night: every player partners with every other player exactly once.

    Uses the circle method on the *players* (not teams): each circle round pairs everyone
    up, and those pairs are partnerships. Two partnerships on one court make a game, so
    over all rounds every possible partnership appears once. With a number of players that
    is a multiple of 4 (or one more), this is exact. Otherwise a round has one partnership
    left over; leftovers from different rounds are combined into extra games, and if one
    is still alone it plays against two players who need the fewest games (the only case
    where somebody partners the same person twice).
    """
    ids = list(player_ids)
    rng.shuffle(ids)
    items = ids + ([None] if len(ids) % 2 else [])
    opp = Counter()

    def opp_cost(p, q):
        return sum(opp[frozenset((x, y))] for x in p for y in q)

    def add(games, p, q):
        games.append((p, q))
        for x, y in itertools.product(p, q):
            opp[frozenset((x, y))] += 1

    games, waiting = [], None
    for r in range(len(items) - 1):
        pairs = [(a, b) for a, b in circle_round(items, r) if a is not None and b is not None]
        rng.shuffle(pairs)
        if len(pairs) % 2:
            # One partnership is left over this round. Pick one that shares no player with the
            # partnership already waiting, so the two can play each other on another court.
            spare = next(p for p in pairs if not (waiting and set(p) & set(waiting)))
            pairs.remove(spare)
            if waiting:
                add(games, waiting, spare)
                waiting = None
            else:
                waiting = spare
        while pairs:  # put partnerships together, spreading opponents around
            p = pairs.pop(0)
            i = min(range(len(pairs)), key=lambda k: opp_cost(p, pairs[k]))
            add(games, p, pairs.pop(i))
    if waiting:  # odd number of leftovers: the only time a partnership repeats
        played = Counter(x for g in games for pair in g for x in pair)
        others = sorted((x for x in ids if x not in waiting), key=lambda x: (played[x], rng.random()))
        add(games, waiting, (others[0], others[1]))
    return games


def scramble_games(division, players, sessions, unavailable, rng):
    """Each night, every available player partners with every other available player once."""
    out, sitting = {}, {}
    for session in sessions:
        away = unavailable.get(session.pk, set())
        here = [p.pk for p in players if p.pk not in away]
        sitting[session.pk] = [p.name for p in players if p.pk in away]
        if len(here) < 4:
            out[session.pk] = []
            continue
        out[session.pk] = [PlannedGame(division.pk, p, q) for p, q in partner_rotation(here, rng)]
    return out, sitting


# ---------------------------------------------------------------- court packing
def preferred_courts(divisions, caps, num_courts):
    """Give each division its own block of courts (e.g. Men 1-3, Women 4-5, ...)."""
    prefs, start = {}, 0
    for d in divisions:
        cap = caps[d.pk]
        prefs[d.pk] = [((start + i) % num_courts) + 1 for i in range(cap)]
        start += cap
    return prefs


def pack_session(games_by_div, division_order, caps, prefs, num_courts):
    """Assign slot and court to every game. Returns the number of slots used."""
    queues = {d: list(games_by_div.get(d, [])) for d in division_order}
    slot = 0
    while any(queues.values()) and slot < MAX_SLOTS:
        busy, free = set(), set(range(1, num_courts + 1))
        used = Counter()
        # Rotate who picks first each slot so no division always waits.
        order = division_order[slot % len(division_order):] + division_order[:slot % len(division_order)]
        progress = True
        while progress and free:
            progress = False
            for d in order:
                if not free or used[d] >= caps[d] or not queues[d]:
                    continue
                for i, g in enumerate(queues[d]):
                    if not (g.player_ids & busy):
                        court = next((c for c in prefs[d] if c in free), min(free))
                        g.slot, g.court = slot, court
                        free.discard(court)
                        busy |= g.player_ids
                        used[d] += 1
                        queues[d].pop(i)
                        progress = True
                        break
        slot += 1
    return slot


# ---------------------------------------------------------------- public API
class _TeamView:
    def __init__(self, team):
        self.pk, self.name = team.pk, team.name
        self.members = list(team.players.all())


def build_plan(competition, seed=None):
    """Dry-run the whole season's schedule. Nothing is saved."""
    if seed is None:
        seed = random.randint(1, 999_999)
    rng = random.Random(seed)
    competition.sync_sessions()
    sessions = list(competition.regular_sessions())  # the playoff night is not round robin
    divisions = list(competition.divisions.prefetch_related("players", "teams__players"))
    caps = effective_caps(competition)
    prefs = preferred_courts(divisions, caps, competition.num_courts)
    warnings, games_per_unit = [], {}

    # Unavailability: session.pk -> set(player ids)
    unavailable = {}
    for s in sessions:
        unavailable[s.pk] = set(s.unavailable_players.values_list("pk", flat=True))

    per_div_games, per_div_sitting = {}, {}
    for d in divisions:
        if d.is_scramble:
            players = list(d.players.filter(withdrawn=False))
            if len(players) < 4:
                if players:
                    warnings.append(f"{d}: needs at least 4 players for scramble (has {len(players)}).")
                continue
            games, sitting = scramble_games(d, players, sessions, unavailable, rng)
        else:
            teams = [_TeamView(t) for t in d.teams.all()]
            unpaired = [p.name for p in d.players.filter(withdrawn=False) if p.team_id is None]
            if unpaired:
                warnings.append(f"{d}: {', '.join(unpaired)} not on a team yet — generate teams or edit a team.")
            short = [t.name for t in teams if len(t.members) < 2]
            if short:
                warnings.append(f"{d}: {', '.join(short)} needs a substitute (a player withdrew).")
            if len(teams) < 2:
                if d.players.exists():
                    warnings.append(f"{d}: needs at least 2 teams to schedule games.")
                continue
            games, sitting = fixed_team_games(d, teams, sessions, unavailable)
        per_div_games[d.pk] = games
        per_div_sitting[d.pk] = sitting

        # Season totals per team / player (for the fairness table)
        names = {p.pk: p.name for p in d.players.all()}
        team_names = {t.pk: t.name for t in d.teams.all()}
        tally = Counter()
        for g_list in games.values():
            for g in g_list:
                if d.is_scramble:
                    for pk in g.player_ids:
                        tally[names[pk]] += 1
                else:
                    tally[team_names[g.team_a_id]] += 1
                    tally[team_names[g.team_b_id]] += 1
        games_per_unit[d.pk] = dict(sorted(tally.items()))

    order = [d.pk for d in divisions if d.pk in per_div_games]
    session_plans = []
    end_dt = datetime.datetime.combine(datetime.date.today(), competition.end_time)
    for s in sessions:
        sp = SessionPlan(session=s)
        by_div = {d: per_div_games[d].get(s.pk, []) for d in order}
        if order:
            sp.slots_used = pack_session(by_div, order, caps, prefs, competition.num_courts)
        for d in order:
            sp.games.extend(by_div[d])
            if per_div_sitting[d].get(s.pk):
                sp.sitting_out[d] = per_div_sitting[d][s.pk]
        sp.games.sort(key=lambda g: (g.slot, g.court))
        start_dt = datetime.datetime.combine(datetime.date.today(), competition.start_time)
        finish_dt = start_dt + datetime.timedelta(minutes=sp.slots_used * competition.game_minutes)
        sp.finish = finish_dt.time()
        sp.fits = finish_dt <= end_dt
        session_plans.append(sp)

    return Plan(session_plans, caps, warnings, games_per_unit, seed)


@transaction.atomic
def save_plan(competition, plan):
    """Replace the round-robin schedule with the plan. Bracket games are kept."""
    Game.objects.filter(session__competition=competition, stage=Game.ROUND_ROBIN).delete()
    scramble = set(competition.divisions.filter(kind="scramble").values_list("pk", flat=True))
    rows = []
    for sp in plan.sessions:
        for g in sp.games:
            rows.append(Game(
                division_id=g.division_id, session=sp.session, slot=g.slot, court=g.court,
                team_a_id=g.team_a_id, team_b_id=g.team_b_id,
                a1_id=g.a[0], a2_id=g.a[1] if len(g.a) > 1 else None,
                b1_id=g.b[0], b2_id=g.b[1] if len(g.b) > 1 else None,
                # Scramble: a single game. Men's/women's/mixed: best 2 of 3.
                rounds_count=1 if g.division_id in scramble else 3,
            ))
    Game.objects.bulk_create(rows)
    return len(rows)


def division_courts(division):
    """The courts this division normally plays on, most used first.

    Taken from its round-robin games so bracket / playoff games stay in the same area. Falls
    back to the block the scheduler would give it if it hasn't played anywhere yet.
    """
    used = Counter(Game.objects.filter(division=division, stage=Game.ROUND_ROBIN)
                   .values_list("court", flat=True))
    if used:
        return [c for c, _ in used.most_common()]
    competition = division.competition
    divisions = list(competition.divisions.all())
    return preferred_courts(divisions, effective_caps(competition), competition.num_courts).get(division.pk, [])


def place_game(session, division, cap, min_slot=0, **game_fields):
    """Put one extra game (e.g. a bracket match) in the earliest slot with a free court.

    The division's own courts are used first (the same courts as its round robin); another
    free court is borrowed only when all of its own courts are busy in that slot.
    """
    competition = session.competition
    players = {game_fields.get(k) for k in ("a1_id", "a2_id", "b1_id", "b2_id")} - {None}
    own = division_courts(division)
    existing = list(session.games.all())
    slot = min_slot
    while slot < MAX_SLOTS:
        in_slot = [g for g in existing if g.slot == slot]
        courts_taken = {g.court for g in in_slot}
        busy = set()
        for g in in_slot:
            busy |= {g.a1_id, g.a2_id, g.b1_id, g.b2_id}
        div_used = sum(1 for g in in_slot if g.division_id == division.pk)
        free = [c for c in range(1, competition.num_courts + 1) if c not in courts_taken]
        if free and div_used < cap and not (players & busy):
            court = next((c for c in own if c in free), free[0])
            return Game.objects.create(division=division, session=session, slot=slot,
                                       court=court, **game_fields)
        slot += 1
    raise RuntimeError("No free court found")
