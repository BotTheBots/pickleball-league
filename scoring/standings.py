"""Standings.

W / L count rounds won and lost (each game has 4 rounds played to 11).
Points = points scored across all rounds (at most 44 per game).

Ranking by wins:   wins → head-to-head (two-way ties) → point difference → points scored
Ranking by points: points scored → wins → point difference
"""
from dataclasses import dataclass, field

from scheduling.models import Game


@dataclass
class Row:
    key: int
    name: str
    detail: str = ""
    played: int = 0
    wins: int = 0
    losses: int = 0
    points_for: int = 0
    points_against: int = 0
    h2h: dict = field(default_factory=dict)  # opponent key -> rounds won minus lost
    rank: int = 0

    @property
    def diff(self):
        return self.points_for - self.points_against


def _apply(row, my_scores, opp_key):
    row.played += 1
    for mine, theirs in my_scores:
        row.points_for += mine
        row.points_against += theirs
        won = mine > theirs
        row.wins += won
        row.losses += not won
        if opp_key is not None:
            row.h2h[opp_key] = row.h2h.get(opp_key, 0) + (1 if won else -1)


def division_standings(division, sort="wins"):
    games = Game.objects.filter(division=division, stage=Game.ROUND_ROBIN, status=Game.FINAL)
    rows = {}
    if division.is_scramble:
        for p in division.players.all():
            rows[p.pk] = Row(p.pk, p.name)
        for g in games:
            for side, other in (("A", "B"), ("B", "A")):
                mine = g.scores if side == "A" else [[b, a] for a, b in g.scores]
                for pk in (g.a1_id, g.a2_id) if side == "A" else (g.b1_id, g.b2_id):
                    if pk in rows:
                        _apply(rows[pk], mine, None)
    else:
        for t in division.teams.prefetch_related("players"):
            rows[t.pk] = Row(t.pk, t.name, t.member_names)
        for g in games:
            if g.team_a_id in rows:
                _apply(rows[g.team_a_id], g.scores, g.team_b_id)
            if g.team_b_id in rows:
                _apply(rows[g.team_b_id], [[b, a] for a, b in g.scores], g.team_a_id)

    ordered = rank_rows(list(rows.values()), sort)
    return ordered


def rank_rows(rows, sort="wins"):
    if sort == "points":
        rows.sort(key=lambda r: (-r.points_for, -r.wins, -r.diff, r.name))
    else:
        rows.sort(key=lambda r: (-r.wins, -r.diff, -r.points_for, r.name))
        # Head-to-head for exactly two teams tied on wins.
        i = 0
        while i < len(rows):
            j = i
            while j + 1 < len(rows) and rows[j + 1].wins == rows[i].wins:
                j += 1
            if j == i + 1:
                a, b = rows[i], rows[j]
                if a.h2h.get(b.key, 0) < 0:
                    rows[i], rows[j] = b, a
            i = j + 1
    for n, r in enumerate(rows, start=1):
        r.rank = n
    return rows
