"""Standings.

Every scheduled game is one *match*:
  * men's / women's / mixed round robin: best 2 of 3 games
  * scramble: a single game

W / L  = matches won and lost.
Points = every point scored in every game of those matches.

Default ranking ("By W/L"):  most wins → fewest losses → most points scored
"By points" ranking:          most points scored → most wins → fewest losses
"""
from dataclasses import dataclass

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
    rank: int = 0

    @property
    def diff(self):
        return self.points_for - self.points_against


def _apply(row, my_scores):
    """Add one finished match, seen from this team's / player's side."""
    row.played += 1
    mine_games = sum(1 for m, t in my_scores if m > t)
    theirs_games = len(my_scores) - mine_games
    if mine_games == theirs_games:  # can't happen with valid scores; fall back to points
        mine_games = sum(m for m, _ in my_scores) > sum(t for _, t in my_scores)
        theirs_games = not mine_games
    if mine_games > theirs_games:
        row.wins += 1
    else:
        row.losses += 1
    for mine, theirs in my_scores:
        row.points_for += mine
        row.points_against += theirs


def division_standings(division, sort="wins"):
    games = Game.objects.filter(division=division, stage=Game.ROUND_ROBIN, status=Game.FINAL)
    rows = {}
    if division.is_scramble:
        for p in division.players.all():
            rows[p.pk] = Row(p.pk, p.name, "withdrawn" if p.withdrawn else "")
        for g in games:
            flipped = [[b, a] for a, b in g.scores]
            for pk in (g.a1_id, g.a2_id):
                if pk in rows:
                    _apply(rows[pk], g.scores)
            for pk in (g.b1_id, g.b2_id):
                if pk in rows:
                    _apply(rows[pk], flipped)
    else:
        for t in division.teams.prefetch_related("players"):
            rows[t.pk] = Row(t.pk, t.name, t.member_names)
        for g in games:
            if g.team_a_id in rows:
                _apply(rows[g.team_a_id], g.scores)
            if g.team_b_id in rows:
                _apply(rows[g.team_b_id], [[b, a] for a, b in g.scores])
    return rank_rows(list(rows.values()), sort)


def rank_rows(rows, sort="wins"):
    if sort == "points":
        rows.sort(key=lambda r: (-r.points_for, -r.wins, r.losses, r.name))
    else:
        rows.sort(key=lambda r: (-r.wins, r.losses, -r.points_for, r.name))
    for n, r in enumerate(rows, start=1):
        r.rank = n
    return rows
