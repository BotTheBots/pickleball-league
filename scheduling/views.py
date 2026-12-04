import math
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
    """Preview the schedule for the weeks not played yet, then save it with the same random seed.

    Weeks that already have a played match are never rebuilt, so no score is ever lost.
    """
    comp = access.admin_competition(request, pk)
    if request.method == "POST":
        try:
            seed = int(request.POST.get("seed"))
        except (TypeError, ValueError):
            seed = None
        p = build_plan(comp, seed)
        if not p.sessions:
            messages.info(request, "Every week already has results, so there's nothing left to schedule.")
            return redirect("schedule", pk=comp.pk)
        n = save_plan(comp, p)
        weeks = f"week {p.sessions[0].session.number}" + (
            f"–{p.sessions[-1].session.number}" if len(p.sessions) > 1 else "")
        messages.success(request, f"Schedule saved for {weeks}: {n} games."
                         + (" Weeks with results were kept as they are." if p.kept else ""))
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
            g.time = sp.session.time_at(g.start)
        sp.sitting_named = [(divisions[d], who) for d, who in sp.sitting_out.items()]
        sp.length = f"{sp.minutes_used // 60}h {sp.minutes_used % 60:02d}m"
    fairness = [(divisions[d], counts) for d, counts in p.games_per_unit.items()]
    return render(request, "scheduling/plan.html", {
        "competition": comp, "plan": p, "fairness": fairness,
        "caps": [(d, p.caps.get(d.pk, 0)) for d in divisions.values()],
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
        by_time[g.start_minute].append(g)
    # On phones a full night is dozens of games, so each start time is a collapsible group.
    # Only the first group that still has unfinished games starts open (the one being played
    # or up next); a finished week starts fully collapsed.
    slots, open_found = [], False
    for m, gs in sorted(by_time.items()):
        left = sum(g.status != Game.FINAL for g in gs)
        is_open = bool(left) and not open_found
        open_found = open_found or is_open
        slots.append({"time": current.time_at(m), "games": gs, "left": left, "open": is_open,
                      "mine": any(g.mine for g in gs)})
    my_games = [g for s in slots for g in s["games"] if g.mine]
    return render(request, "scheduling/schedule.html", {
        "competition": comp, "sessions": sessions, "current": current, "slots": slots,
        "my_games": my_games,
        "divisions": comp.divisions.all(), "div_filter": div_filter,
        "role": access.role_for(request, comp),
    })


def board(request, pk):
    """Court board: a timeline down the side, courts across the top.

    Each match fills as many rows as it lasts, so a 15-minute scramble game is half the height
    of a 30-minute team match.
    """
    comp = access.viewable_competition(request, pk)
    sessions, current = _pick_session(request, comp)
    courts = list(range(1, comp.num_courts + 1))
    rows, cells, empties = [], [], []
    if current:
        games = list(_games(comp).filter(session=current))
        my_ids = {p.pk for p in access.players_for(request, comp)}
        if games:
            step = math.gcd(*[g.duration for g in games], *[g.start_minute for g in games])
            end = max(g.end_minute for g in games)
            n_rows = end // step
            covered = set()
            for g in games:
                g.mine = bool(my_ids & {g.a1_id, g.a2_id, g.b1_id, g.b2_id})
                first, span = g.start_minute // step, max(1, g.duration // step)
                cells.append({"game": g, "col": g.court + 1, "row": first + 2, "span": span})
                covered |= {(first + i, g.court) for i in range(span)}
            rows = [(r + 2, current.time_at(r * step)) for r in range(n_rows)]
            empties = [(r + 2, c + 1) for r in range(n_rows) for c in courts if (r, c) not in covered]
    return render(request, "scheduling/board.html", {
        "competition": comp, "sessions": sessions, "current": current, "rows": rows,
        "cells": cells, "empties": empties, "courts": courts, "divisions": comp.divisions.all(),
        "role": access.role_for(request, comp), "kinds": Division.KIND_CHOICES,
    })
