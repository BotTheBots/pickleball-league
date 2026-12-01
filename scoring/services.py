"""Score entry rules.

* Admins and co-admins can enter or change any score at any time. Their scores are final.
* If the competition allows it, a player in the game can submit a score **on game day only**.
  The score stays pending until a player from the other team confirms it. The other team
  can also dispute it, which flags the game for an admin.
* Spectators can never enter scores.
"""
from django.db import transaction
from django.utils import timezone

from scheduling.models import Game

from .models import ScoreReport


class ScoreError(Exception):
    pass


def parse_scores(game, data):
    """Read round_1_a / round_1_b ... from POST data and validate them."""
    scores = []
    for i in range(1, game.rounds_count + 1):
        a, b = data.get(f"round_{i}_a", "").strip(), data.get(f"round_{i}_b", "").strip()
        if a == "" and b == "":
            continue
        try:
            a, b = int(a), int(b)
        except ValueError:
            raise ScoreError(f"Round {i}: enter both scores as numbers.")
        if a < 0 or b < 0 or a > 30 or b > 30:
            raise ScoreError(f"Round {i}: scores must be between 0 and 30.")
        if a == b:
            raise ScoreError(f"Round {i}: a round can't end in a tie.")
        scores.append([a, b])

    if game.stage == Game.ROUND_ROBIN:
        if len(scores) != game.rounds_count:
            raise ScoreError(f"Enter all {game.rounds_count} rounds.")
    elif game.rounds_count == 1:
        if len(scores) != 1:
            raise ScoreError("Enter the game score.")
    else:  # best 2 of 3
        a_wins = sum(1 for x, y in scores if x > y)
        b_wins = len(scores) - a_wins
        if max(a_wins, b_wins) != 2 or len(scores) > 3:
            raise ScoreError("Best 2 of 3: one team must win exactly 2 games.")
        if len(scores) == 3 and (scores[0][0] > scores[0][1]) == (scores[1][0] > scores[1][1]):
            raise ScoreError("Game 3 is only played when the first two games are split.")
    return scores


def is_game_day(game):
    return game.session.competition.today() == game.session.date


def player_can_submit(game, player):
    comp = game.session.competition
    return bool(player and comp.allow_player_scores and game.side_of(player)
                and is_game_day(game) and game.status != Game.FINAL
                and game.a1_id and game.b1_id)


def pending_report(game):
    return game.reports.filter(status=ScoreReport.PENDING).first()


def player_can_respond(game, player):
    report = pending_report(game)
    comp = game.session.competition
    if not (report and player and comp.allow_player_scores and is_game_day(game)):
        return False
    side = game.side_of(player)
    return side is not None and side != report.submitter_side


def _finalize(game, scores):
    game.scores = scores
    game.status = Game.FINAL
    game.save(update_fields=["scores", "status"])
    from tournaments.services import on_game_final
    on_game_final(game)


@transaction.atomic
def admin_set_score(game, scores, user):
    game.reports.filter(status__in=[ScoreReport.PENDING, ScoreReport.DISPUTED]) \
        .update(status=ScoreReport.SUPERSEDED)
    ScoreReport.objects.create(game=game, scores=scores, submitted_by_admin=user,
                               status=ScoreReport.CONFIRMED)
    _finalize(game, scores)


@transaction.atomic
def admin_clear_score(game):
    game.reports.filter(status__in=[ScoreReport.PENDING, ScoreReport.DISPUTED]) \
        .update(status=ScoreReport.SUPERSEDED)
    game.scores, game.status = [], Game.SCHEDULED
    game.save(update_fields=["scores", "status"])


@transaction.atomic
def player_submit(game, player, scores):
    if not player_can_submit(game, player):
        raise ScoreError("You can't submit a score for this game right now.")
    game.reports.filter(status__in=[ScoreReport.PENDING, ScoreReport.DISPUTED]) \
        .update(status=ScoreReport.SUPERSEDED)
    ScoreReport.objects.create(game=game, scores=scores, submitted_by_player=player,
                               submitter_side=game.side_of(player))
    game.scores, game.status = scores, Game.PENDING
    game.save(update_fields=["scores", "status"])


@transaction.atomic
def player_respond(game, player, accept, note=""):
    if not player_can_respond(game, player):
        raise ScoreError("Only a player on the other team can confirm this score, on game day.")
    report = pending_report(game)
    report.responded_by = player
    if accept:
        report.status = ScoreReport.CONFIRMED
        report.save()
        _finalize(game, report.scores)
    else:
        report.status = ScoreReport.DISPUTED
        report.dispute_note = note[:200]
        report.save()
        game.status = Game.DISPUTED
        game.save(update_fields=["status"])


@transaction.atomic
def admin_accept_report(game, report, user):
    admin_set_score(game, report.scores, user)
