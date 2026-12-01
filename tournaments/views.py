from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import redirect, render
from django.views.decorators.http import require_POST

from leagues import access
from scheduling.models import Game

from .services import BracketError, generate_bracket


def bracket(request, pk):
    comp = access.viewable_competition(request, pk)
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
    })


@login_required
@require_POST
def bracket_generate(request, pk):
    division = access.admin_division(request, pk)
    try:
        generate_bracket(division)
        messages.success(request, f"Bracket created for {division} from the round-robin seeds.")
    except BracketError as e:
        messages.error(request, str(e))
    return redirect("bracket", pk=division.competition_id)
