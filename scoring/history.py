"""A player account's match history and progress, across every league and tournament.

Only final scores count. Every match is seen from the player's own side, so "won", "points for"
and the game scores are always "mine first".
"""
from collections import OrderedDict
from dataclasses import dataclass, field

from django.db.models import Q

from leagues.models import Player
from scheduling.models import Game

from .medals import entry_result, medal_summary
from .standings import division_standings


@dataclass
class Match:
    game: Game
    entry: Player
    date: object
    competition: object
    division: object
    stage: str
    partner: str
    opponents: str
    my_scores: list          # [[mine, theirs], ...]
    won: bool
    opponent_name: str = ""   # just the team name (or the two names in scramble), for short labels

    @property
    def points_for(self):
        return sum(m for m, _ in self.my_scores)

    @property
    def points_against(self):
        return sum(t for _, t in self.my_scores)

    @property
    def games_won(self):
        return sum(1 for m, t in self.my_scores if m > t), sum(1 for m, t in self.my_scores if t > m)

    @property
    def score_text(self):
        return ", ".join(f"{m}–{t}" for m, t in self.my_scores)


@dataclass
class Totals:
    played: int = 0
    wins: int = 0
    losses: int = 0
    points_for: int = 0
    points_against: int = 0

    def add(self, m):
        self.played += 1
        self.wins += m.won
        self.losses += not m.won
        self.points_for += m.points_for
        self.points_against += m.points_against

    @property
    def win_pct(self):
        return round(100 * self.wins / self.played) if self.played else 0

    @property
    def avg_points(self):
        return round(self.points_for / self.played, 1) if self.played else 0


@dataclass
class CompetitionRecord:
    entry: Player
    rank: int | None
    out_of: int
    totals: Totals = field(default_factory=Totals)
    result: object = None        # medals.EntryResult: medal if finished, current standing if not


def _matches(entries):
    ids = [e.pk for e in entries]
    by_id = {e.pk: e for e in entries}
    games = (Game.objects.filter(status=Game.FINAL)
             .filter(Q(a1_id__in=ids) | Q(a2_id__in=ids) | Q(b1_id__in=ids) | Q(b2_id__in=ids))
             .select_related("session__competition", "division", "team_a", "team_b", "a1", "a2", "b1", "b2"))
    out = []
    for g in games:
        side = "A" if (g.a1_id in by_id or g.a2_id in by_id) else "B"
        mine = [g.a1, g.a2] if side == "A" else [g.b1, g.b2]
        me = next(p for p in mine if p and p.pk in by_id)
        partner = " & ".join(p.name for p in mine if p and p.pk != me.pk) or "—"
        other = "B" if side == "A" else "A"
        scores = g.scores if side == "A" else [[b, a] for a, b in g.scores]
        out.append(Match(game=g, entry=me, date=g.session.date, competition=g.session.competition,
                         division=g.division, stage=g.stage, partner=partner,
                         opponents=g.side_label(other) + (f" ({g.side_names(other)})" if g.team_a else ""),
                         my_scores=scores, won=g.winner_side == side, opponent_name=g.side_label(other)))
    out.sort(key=lambda m: (m.date, m.game.start_minute), reverse=True)
    return out


def player_history(user, competition_id=None):
    entries = list(Player.objects.filter(user=user)
                   .select_related("division__competition", "team")
                   .order_by("-division__competition__start_date"))
    matches = _matches(entries)

    career = Totals()
    for m in matches:
        career.add(m)

    records = []
    for e in entries:
        standings = division_standings(e.division)
        key = e.pk if e.division.is_scramble else e.team_id
        row = next((r for r in standings if r.key == key), None)
        rec = CompetitionRecord(entry=e, rank=row.rank if row else None, out_of=len(standings),
                                result=entry_result(e))
        for m in matches:
            if m.entry.pk == e.pk:
                rec.totals.add(m)
        records.append(rec)

    # Progress: one point per day played, oldest first.
    by_day = OrderedDict()
    for m in sorted(matches, key=lambda m: (m.date, m.game.start_minute)):
        by_day.setdefault(m.date, []).append(m)
    progress, running = [], Totals()
    for day, day_matches in by_day.items():
        day_totals = Totals()
        for m in day_matches:
            running.add(m)
            day_totals.add(m)
        progress.append({"date": day, "win_pct": running.win_pct, "avg_points": day_totals.avg_points,
                         "played": day_totals.played, "wins": day_totals.wins})

    shown = [m for m in matches if competition_id is None or m.competition.pk == competition_id]
    competitions = list(OrderedDict((e.division.competition.pk, e.division.competition) for e in entries).values())
    medals = [r.result for r in records if r.result.medal]
    ongoing = [r.result for r in records if r.result.status == "ongoing"]
    return {"entries": entries, "matches": shown, "career": career, "records": records,
            "progress": progress, "competitions": competitions,
            "medals": medals, "medal_counts": medal_summary(medals), "ongoing": ongoing}
