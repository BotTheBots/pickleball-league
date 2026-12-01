from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.shortcuts import redirect, render
from django.views.decorators.http import require_POST

from leagues import access
from leagues.forms import PlayoffForm
from scheduling.models import Game

from .models import BracketMatch
from .services import BracketError, generate_bracket


def bracket(request, pk):
    comp = access.viewable_competition(request, pk)
    if not comp.has_bracket:
        if comp.is_admin(request.user):
            return redirect("playoffs_setup", pk=comp.pk)
        messages.info(request, "This league has no playoffs. The final standings decide the winner.")
        return redirect("standings", pk=comp.pk)
    sections = []
    for d in comp.divisions.exclude(kind="scramble"):
        matches = list(d.bracket.select_related("team_a", "team_b", "winner", "game__session"))
        n_rounds = max((m.round_no for m in matches), default=0)
        rounds = []
        for r in range(1, n_rounds + 1):
            ms = [m for m in matches if m.round_no == r]
            rounds.append((ms[0].round_name(n_rounds), ms))
        rr_left = d.games.filter(stage=Game.ROUND_ROBIN).exclude(status=Game.FINAL).count()
        sections.append({"division": d, "rounds": rounds, "rr_left": rr_left,
                         "champion": matches[-1].winner if matches and matches[-1].winner else None})
    return render(request, "tournaments/bracket.html", {
        "competition": comp, "sections": sections, "role": access.role_for(request, comp),
        "is_admin": comp.is_admin(request.user),
        "any_missing": any(not s["rounds"] for s in sections),
    })


@login_required
@require_POST
def bracket_generate(request, pk):
    division = access.admin_division(request, pk)
    try:
        generate_bracket(division)
        messages.success(request, f"{division.competition.bracket_label} created for {division} "
                                  "from the standings.")
    except BracketError as e:
        messages.error(request, str(e))
    return redirect("bracket", pk=division.competition_id)


@login_required
@require_POST
def bracket_generate_all(request, pk):
    """Create the bracket for every team division that doesn't have one yet."""
    comp = access.admin_competition(request, pk)
    made, problems = [], []
    for d in comp.divisions.exclude(kind="scramble"):
        if d.bracket.exists() or d.teams.count() < 2:
            continue
        try:
            generate_bracket(d)
            made.append(str(d))
        except BracketError as e:
            problems.append(f"{d}: {e}")
    if made:
        messages.success(request, f"Created for: {', '.join(made)}.")
    for p in problems:
        messages.error(request, p)
    if not made and not problems:
        messages.info(request, "Every division with teams already has a bracket.")
    return redirect("bracket", pk=comp.pk)


@login_required
def playoffs_setup(request, pk):
    """Leagues: turn end-of-season playoffs on (any time), turn them off, or decline them."""
    comp = access.admin_competition(request, pk)
    if comp.is_tournament:
        return redirect("bracket", pk=comp.pk)
    form = PlayoffForm(request.POST or None, instance=comp)
    action = request.POST.get("action")
    if request.method == "POST":
        if action == "decline":
            comp.playoffs_declined = True
            comp.save(update_fields=["playoffs_declined"])
            messages.info(request, "No playoffs: the final standings decide the winner. "
                                   "You can still add playoffs later from this page.")
            return redirect("standings", pk=comp.pk)
        if action == "disable":
            with transaction.atomic():
                Game.objects.filter(session__competition=comp, stage=Game.BRACKET).delete()
                BracketMatch.objects.filter(division__competition=comp).delete()
                comp.playoffs = False
                comp.save(update_fields=["playoffs"])
                comp.sync_sessions()
            messages.info(request, "Playoffs turned off. Any playoff games were removed.")
            return redirect(comp)
        if form.is_valid():
            comp = form.save(commit=False)
            comp.playoffs, comp.playoffs_declined = True, False
            comp.save()
            comp.sync_sessions()
            messages.success(request, "Playoffs are on. Create the brackets below when the regular season is done.")
            return redirect("bracket", pk=comp.pk)
    return render(request, "tournaments/playoffs_setup.html", {
        "competition": comp, "form": form, "role": "admin",
        "season_complete": comp.season_complete(),
        "has_bracket_games": Game.objects.filter(session__competition=comp, stage=Game.BRACKET).exists(),
    })
