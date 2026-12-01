from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST

from leagues import access
from scheduling.models import Game

from . import services
from .models import ScoreReport
from .standings import division_standings


def _game(pk):
    return get_object_or_404(Game.objects.select_related(
        "session__competition", "division", "team_a", "team_b", "a1", "a2", "b1", "b2"), pk=pk)


def game_detail(request, pk):
    game = _game(pk)
    comp = game.session.competition
    if not access.can_view(request, comp):
        raise PermissionDenied
    is_admin = comp.is_admin(request.user)
    players = access.players_for(request, comp)
    player = next((p for p in players if game.side_of(p)), None)
    can_submit = is_admin or services.player_can_submit(game, player)
    can_respond = services.player_can_respond(game, player)
    error = None

    if request.method == "POST" and can_submit and "submit" in request.POST:
        try:
            scores = services.parse_scores(game, request.POST)
            if is_admin:
                services.admin_set_score(game, scores, request.user)
                messages.success(request, "Score saved and final.")
            else:
                services.player_submit(game, player, scores)
                messages.success(request, "Score sent. Someone on the other team needs to confirm it.")
            return redirect("game_detail", pk=game.pk)
        except services.ScoreError as e:
            error = str(e)

    rounds = []
    existing = request.POST if error else None
    for i in range(1, game.rounds_count + 1):
        if existing:
            a, b = existing.get(f"round_{i}_a", ""), existing.get(f"round_{i}_b", "")
        elif len(game.scores) >= i:
            a, b = game.scores[i - 1]
        else:
            a = b = ""
        rounds.append((i, a, b))

    return render(request, "scoring/game_detail.html", {
        "game": game, "competition": comp, "is_admin": is_admin, "player": player,
        "can_submit": can_submit, "can_respond": can_respond, "rounds": rounds, "error": error,
        "pending": services.pending_report(game),
        "reports": game.reports.select_related("submitted_by_player", "submitted_by_admin", "responded_by"),
        "role": access.role_for(request, comp), "game_day": services.is_game_day(game),
        "round_word": "Round" if game.stage == Game.ROUND_ROBIN else "Game",
    })


@require_POST
def respond(request, pk):
    game = _game(pk)
    comp = game.session.competition
    player = next((p for p in access.players_for(request, comp) if game.side_of(p)), None)
    accept = request.POST.get("action") == "confirm"
    try:
        services.player_respond(game, player, accept, request.POST.get("note", ""))
        if accept:
            messages.success(request, "Score confirmed — standings updated.")
        else:
            messages.warning(request, "Score disputed. The organizer has been flagged to sort it out.")
    except services.ScoreError as e:
        messages.error(request, str(e))
    return redirect("game_detail", pk=game.pk)


@login_required
@require_POST
def admin_action(request, pk):
    game = _game(pk)
    if not game.session.competition.is_admin(request.user):
        raise PermissionDenied
    action = request.POST.get("action")
    if action == "accept":
        report_id = request.POST.get("report", "")
        if not report_id.isdigit():
            raise Http404
        report = get_object_or_404(game.reports, pk=int(report_id))
        services.admin_accept_report(game, report, request.user)
        messages.success(request, "Submitted score accepted.")
    elif action == "clear":
        services.admin_clear_score(game)
        messages.info(request, "Score cleared.")
    nxt = request.POST.get("next", "")
    if nxt and url_has_allowed_host_and_scheme(nxt, allowed_hosts={request.get_host()}):
        return redirect(nxt)
    return redirect("game_detail", pk=game.pk)


@login_required
def review(request, pk):
    comp = access.admin_competition(request, pk)
    games = (Game.objects.filter(session__competition=comp, status__in=[Game.PENDING, Game.DISPUTED])
             .select_related("session", "division", "team_a", "team_b", "a1", "a2", "b1", "b2"))
    for g in games:
        g.report = g.reports.exclude(status=ScoreReport.SUPERSEDED).first()
    return render(request, "scoring/review.html", {"competition": comp, "games": games})


def standings(request, pk):
    comp = access.viewable_competition(request, pk)
    sort = "points" if request.GET.get("sort") == "points" else "wins"
    divisions = list(comp.divisions.all())
    chosen = request.GET.get("division")
    current = next((d for d in divisions if str(d.pk) == chosen), None)
    if current is None:
        me = access.player_for(request, comp)
        current = me.division if me else (divisions[0] if divisions else None)
    rows = division_standings(current, sort) if current else []
    me = access.players_for(request, comp)
    my_keys = {p.pk if p.division.is_scramble else p.team_id for p in me if p.division_id == getattr(current, "pk", None)}
    advance = comp.advance_count if comp.has_bracket and current and not current.is_scramble else 0
    return render(request, "scoring/standings.html", {
        "competition": comp, "divisions": divisions, "current": current, "rows": rows, "sort": sort,
        "my_keys": my_keys, "advance": advance, "role": access.role_for(request, comp),
        "offer_playoffs": (comp.is_admin(request.user) and not comp.has_bracket
                           and not comp.playoffs_declined and comp.season_complete()),
    })
