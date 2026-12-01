"""Single-elimination brackets seeded from round-robin standings.

Seeds are placed the standard way (1 v 8, 4 v 5, 2 v 7, 3 v 6 ...). If the number of
advancing teams isn't a power of two, the top seeds get byes. When a bracket game is
final, the winner moves on automatically and the next game is scheduled.
"""
from django.db import transaction

from leagues.services import effective_caps
from scheduling.engine import place_game
from scheduling.models import Game
from scoring.standings import division_standings

from .models import BracketMatch


class BracketError(Exception):
    pass


def seed_order(size):
    order = [1]
    while len(order) < size:
        n = len(order) * 2
        order = [x for s in order for x in (s, n + 1 - s)]
    return order


def total_rounds(division):
    last = division.bracket.order_by("-round_no").first()
    return last.round_no if last else 0


@transaction.atomic
def generate_bracket(division):
    comp = division.competition
    if not comp.has_bracket:
        raise BracketError("Playoffs are turned off for this league. Turn them on first.")
    if division.is_scramble:
        raise BracketError("Scramble divisions have no fixed teams, so they can't have a bracket.")
    standings = division_standings(division)
    n = min(comp.advance_count, len(standings))
    if n < 2:
        raise BracketError("At least two teams are needed for a bracket.")

    # Start fresh
    Game.objects.filter(division=division, stage=Game.BRACKET).delete()
    division.bracket.all().delete()

    seeds = {i + 1: standings[i].key for i in range(n)}
    size = 1
    while size < n:
        size *= 2
    rounds = size.bit_length() - 1

    for r in range(1, rounds + 1):
        for pos in range(size // (2 ** r)):
            BracketMatch.objects.create(division=division, round_no=r, position=pos)

    order = seed_order(size)
    for pos in range(size // 2):
        sa, sb = order[2 * pos], order[2 * pos + 1]
        m = BracketMatch.objects.get(division=division, round_no=1, position=pos)
        m.seed_a, m.team_a_id = (sa, seeds[sa]) if sa in seeds else (None, None)
        m.seed_b, m.team_b_id = (sb, seeds[sb]) if sb in seeds else (None, None)
        if m.team_a_id and not m.team_b_id:
            m.is_bye, m.winner_id = True, m.team_a_id
        elif m.team_b_id and not m.team_a_id:
            m.is_bye, m.winner_id = True, m.team_b_id
        m.save()

    for m in division.bracket.filter(round_no=1):
        if m.is_bye:
            _advance(m)
    for m in division.bracket.filter(round_no=1, is_bye=False):
        _schedule(m)


def _seed_of(match, team_id):
    return match.seed_a if team_id == match.team_a_id else match.seed_b


def _advance(match):
    nxt = BracketMatch.objects.filter(division=match.division, round_no=match.round_no + 1,
                                      position=match.position // 2).first()
    if not nxt:
        return
    seed = _seed_of(match, match.winner_id)
    if match.position % 2 == 0:
        nxt.team_a_id, nxt.seed_a = match.winner_id, seed
    else:
        nxt.team_b_id, nxt.seed_b = match.winner_id, seed
    nxt.save()
    if nxt.game_id and nxt.game.status != Game.FINAL:
        # Winner changed after an admin correction: update the scheduled game.
        g = nxt.game
        g.team_a_id, g.team_b_id = nxt.team_a_id, nxt.team_b_id
        _set_players(g, nxt)
        g.save()
    elif nxt.team_a_id and nxt.team_b_id and not nxt.game_id:
        _schedule(nxt)


def _set_players(game, match):
    from leagues.models import Team
    a = list(Team.objects.get(pk=match.team_a_id).players.all()) if match.team_a_id else []
    b = list(Team.objects.get(pk=match.team_b_id).players.all()) if match.team_b_id else []
    game.a1_id = a[0].pk if a else None
    game.a2_id = a[1].pk if len(a) > 1 else None
    game.b1_id = b[0].pk if b else None
    game.b2_id = b[1].pk if len(b) > 1 else None


def _schedule(match):
    """Create the Game for a bracket match after the round robin / previous round."""
    division = match.division
    comp = division.competition
    session = comp.sessions.order_by("-number").first()
    # Start after the division's last round-robin game, and after the feeder games.
    prior = Game.objects.filter(session=session, division=division)
    feeders = BracketMatch.objects.filter(division=division, round_no=match.round_no - 1,
                                          position__in=[match.position * 2, match.position * 2 + 1],
                                          game__isnull=False)
    if match.round_no == 1:
        rr_last = prior.filter(stage=Game.ROUND_ROBIN).order_by("-slot").first()
        min_slot = rr_last.slot + 1 if rr_last else 0
    else:
        min_slot = max([f.game.slot + 1 for f in feeders] or [0])
    tmp = Game(rounds_count=comp.bracket_format)
    _set_players(tmp, match)
    game = place_game(session, division, effective_caps(comp).get(division.pk, 1), min_slot,
                      stage=Game.BRACKET, team_a_id=match.team_a_id, team_b_id=match.team_b_id,
                      a1_id=tmp.a1_id, a2_id=tmp.a2_id, b1_id=tmp.b1_id, b2_id=tmp.b2_id,
                      rounds_count=comp.bracket_format)
    match.game = game
    match.save(update_fields=["game"])


def on_game_final(game):
    if game.stage != Game.BRACKET:
        return
    match = BracketMatch.objects.filter(game=game).first()
    if not match:
        return
    side = game.winner_side
    if not side:
        return
    match.winner_id = game.team_a_id if side == "A" else game.team_b_id
    match.save(update_fields=["winner"])
    _advance(match)
