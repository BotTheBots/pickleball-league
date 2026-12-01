from collections import defaultdict

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import redirect, render
from django.utils import timezone

from leagues import access
from leagues.models import Division, Player, Team

from .engine import build_plan, save_plan
from .models import Game


@login_required
def plan(request, pk):
    """Feasibility preview: dry-run the schedule, then save it with the same random seed."""
    comp = access.admin_competition(request, pk)
    if request.method == "POST":
        try:
            seed = int(request.POST.get("seed"))
        except (TypeError, ValueError):
            seed = None
        played = Game.objects.filter(session__competition=comp, stage=Game.ROUND_ROBIN,
                                     status=Game.FINAL).count()
        if played and not request.POST.get("confirm_overwrite"):
            messages.error(request, f"{played} games already have final scores. Tick the box to confirm "
                                    "replacing the schedule (those scores will be deleted).")
            return redirect(f"{request.path}?seed={seed}")
        n = save_plan(comp, build_plan(comp, seed))
        messages.success(request, f"Schedule generated: {n} games.")
        return redirect("schedule", pk=comp.pk)

    seed = request.GET.get("seed")
    p = build_plan(comp, int(seed) if seed and seed.isdigit() else None)
    divisions = {d.pk: d for d in comp.divisions.all()}
    names = dict(Player.objects.filter(division__competition=comp).values_list("pk", "name"))
    teams = dict(Team.objects.filter(division__competition=comp).values_list("pk", "name"))
    for sp in p.sessions:
        for g in sp.games:
            g.division = divisions[g.division_id]
            g.label_a = teams.get(g.team_a_id) or " & ".join(names[i] for i in g.a)
            g.label_b = teams.get(g.team_b_id) or " & ".join(names[i] for i in g.b)
            g.time = sp.session.slot_time(g.slot)
        sp.sitting_named = [(divisions[d], who) for d, who in sp.sitting_out.items()]
    fairness = [(divisions[d], counts) for d, counts in p.games_per_unit.items()]
    return render(request, "scheduling/plan.html", {
        "competition": comp, "plan": p, "fairness": fairness,
        "caps": [(d, p.caps.get(d.pk, 0)) for d in divisions.values()],
        "has_schedule": Game.objects.filter(session__competition=comp).exists(),
        "preview_session": p.sessions[0] if p.sessions else None,
    })


def _games(comp):
    return (Game.objects.filter(session__competition=comp)
            .select_related("session", "division", "team_a", "team_b", "a1", "a2", "b1", "b2"))


def _pick_session(request, comp):
    sessions = list(comp.sessions.all())
    chosen = request.GET.get("week")
    if chosen and chosen.isdigit():
        current = next((s for s in sessions if s.number == int(chosen)), None)
    else:
        today = comp.today()
        current = next((s for s in sessions if s.date >= today), sessions[-1] if sessions else None)
    return sessions, current


def schedule(request, pk):
    comp = access.viewable_competition(request, pk)
    sessions, current = _pick_session(request, comp)
    games = _games(comp).filter(session=current) if current else Game.objects.none()
    div_filter = request.GET.get("division")
    if div_filter and div_filter.isdigit():
        games = games.filter(division_id=int(div_filter))
    me = access.players_for(request, comp)
    my_ids = {p.pk for p in me}
    by_time = defaultdict(list)
    for g in games:
        g.mine = bool(my_ids & {g.a1_id, g.a2_id, g.b1_id, g.b2_id})
        by_time[g.slot].append(g)
    slots = [(current.slot_time(s), gs) for s, gs in sorted(by_time.items())]
    return render(request, "scheduling/schedule.html", {
        "competition": comp, "sessions": sessions, "current": current, "slots": slots,
        "divisions": comp.divisions.all(), "div_filter": div_filter,
        "role": access.role_for(request, comp),
    })


def board(request, pk):
    """Court board: time slots down the side, courts across the top."""
    comp = access.viewable_competition(request, pk)
    sessions, current = _pick_session(request, comp)
    grid, courts = [], list(range(1, comp.num_courts + 1))
    if current:
        games = list(_games(comp).filter(session=current))
        my_ids = {p.pk for p in access.players_for(request, comp)}
        for g in games:
            g.mine = bool(my_ids & {g.a1_id, g.a2_id, g.b1_id, g.b2_id})
        by_cell = {(g.slot, g.court): g for g in games}
        last_slot = max((g.slot for g in games), default=-1)
        for s in range(last_slot + 1):
            grid.append((current.slot_time(s), [by_cell.get((s, c)) for c in courts]))
    return render(request, "scheduling/board.html", {
        "competition": comp, "sessions": sessions, "current": current, "grid": grid,
        "courts": courts, "divisions": comp.divisions.all(), "role": access.role_for(request, comp),
        "kinds": Division.KIND_CHOICES,
    })
