"""Medals and current standing for one roster entry (a player in one division).

Finished competitions award gold / silver / bronze:
  * With a bracket (tournaments, or leagues with playoffs) once the final has a winner:
    gold = won the final, silver = lost the final, bronze = lost a semifinal. The organizer
    chooses whether both semifinal losers get bronze or only the better-seeded one.
  * Without a bracket (leagues without playoffs, and scramble divisions) once the regular
    season is complete: 1st, 2nd and 3rd in the standings.
Ongoing competitions show where the player stands right now, with the rows around them.
"""
from dataclasses import dataclass, field

from leagues.models import Competition

from .standings import division_standings

MEDALS = {1: "gold", 2: "silver", 3: "bronze"}


@dataclass
class EntryResult:
    entry: object
    status: str                  # "finished", "ongoing" or "none"
    medal: str | None = None     # "gold", "silver", "bronze"
    place: int | None = None     # 1, 2 or 3 for medals
    how: str = ""                # e.g. "Won the final", "1st in the standings"
    rank: int | None = None
    out_of: int = 0
    window: list = field(default_factory=list)   # [(row, distance from me)]
    key: int | None = None

    @property
    def standings_url_fragment(self):
        return f"row-{self.key}" if self.key is not None else ""


def _bracket_medal(division, team_id):
    """(medal place, how) from a finished bracket, or (None, "") if no medal."""
    comp = division.competition
    matches = list(division.bracket.all())
    final = max(matches, key=lambda m: m.round_no)
    other = final.team_b_id if final.winner_id == final.team_a_id else final.team_a_id
    if team_id == final.winner_id:
        return 1, "Won the final"
    if team_id == other:
        return 2, "Lost the final"
    semis = [m for m in matches if m.round_no == final.round_no - 1 and m.winner_id and not m.is_bye]
    losers = []
    for m in semis:
        loser = m.team_b_id if m.winner_id == m.team_a_id else m.team_a_id
        seed = m.seed_b if loser == m.team_b_id else m.seed_a
        losers.append((seed or 999, loser))
    if comp.bronze_rule == Competition.BRONZE_BETTER_SEED and losers:
        losers = [min(losers)]
    if team_id in {loser for _, loser in losers}:
        return 3, "Lost a semifinal"
    return None, ""


def entry_result(entry):
    division = entry.division
    comp = division.competition
    if entry.withdrawn:
        return EntryResult(entry, "none", how="Left this league")
    key = entry.pk if division.is_scramble else entry.team_id
    standings = division_standings(division)
    row = next((r for r in standings if r.key == key), None) if key is not None else None
    result = EntryResult(entry, "ongoing", rank=row.rank if row else None, out_of=len(standings), key=key)

    uses_bracket = comp.has_bracket and not division.is_scramble
    matches = list(division.bracket.all()) if uses_bracket else []
    finished = (bool(matches) and max(matches, key=lambda m: m.round_no).winner_id is not None) if uses_bracket \
        else comp.season_complete()

    if finished and row:
        result.status = "finished"
        if uses_bracket:
            result.place, result.how = _bracket_medal(division, key)
        elif row.played and row.rank <= 3:
            result.place = row.rank
            result.how = f"{['1st', '2nd', '3rd'][row.rank - 1]} in the standings"
        result.medal = MEDALS.get(result.place)
        return result

    if row is None:
        result.status = "none"
        return result
    i = standings.index(row)
    result.window = [(standings[j], j - i) for j in range(max(0, i - 2), min(len(standings), i + 3))]
    return result


def medal_summary(results):
    counts = {"gold": 0, "silver": 0, "bronze": 0}
    for r in results:
        if r.medal:
            counts[r.medal] += 1
    return counts
