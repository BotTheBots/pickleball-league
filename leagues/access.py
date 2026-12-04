"""Who is looking at the page?

* Organizers / co-admins: organizer accounts. They manage the competitions they own or co-run.
* Players: player accounts. After entering a join code they pick their name from the roster,
  which links that roster entry to their account. The same account is used in every league
  and tournament, so their match history follows them.
* Spectators: no account. Entering a spectator code stores the competition id in the session.
"""
import functools

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.shortcuts import get_object_or_404, redirect

from .models import Competition, Division, Player, is_organizer, is_player


def claimed_players(request):
    """Every roster entry (one per division) linked to the logged-in player account."""
    if not is_player(request.user):
        return []
    return list(Player.objects.filter(user=request.user)
                .select_related("division__competition", "team")
                .order_by("-division__competition__start_date", "division__level"))


def player_for(request, competition):
    """The logged-in player's entry in this competition (first one if they're in several divisions)."""
    for p in claimed_players(request):
        if p.division.competition_id == competition.pk:
            return p
    return None


def players_for(request, competition):
    return [p for p in claimed_players(request) if p.division.competition_id == competition.pk]


def remember_spectator(request, competition):
    ids = request.session.get("spectating", [])
    if competition.pk not in ids:
        ids.append(competition.pk)
    request.session["spectating"] = ids


def can_view(request, competition):
    return (competition.is_admin(request.user)
            or competition.pk in request.session.get("spectating", [])
            or player_for(request, competition) is not None)


def viewable_competition(request, pk):
    comp = get_object_or_404(Competition, pk=pk)
    if not can_view(request, comp):
        raise PermissionDenied("Enter a join or spectator code to view this competition.")
    return comp


def admin_competition(request, pk):
    comp = get_object_or_404(Competition, pk=pk)
    if not comp.is_admin(request.user):
        raise PermissionDenied
    return comp


def admin_division(request, pk):
    division = get_object_or_404(Division.objects.select_related("competition"), pk=pk)
    if not division.competition.is_admin(request.user):
        raise PermissionDenied
    return division


def role_for(request, competition):
    if competition.is_admin(request.user):
        return "admin"
    if player_for(request, competition):
        return "player"
    return "spectator"


def organizer_required(view):
    """Logged in with an organizer account; player accounts are sent to their own page."""
    @login_required
    @functools.wraps(view)
    def wrapper(request, *args, **kwargs):
        if not is_organizer(request.user):
            messages.error(request, "That page is for organizer accounts. You're signed in with a player account.")
            return redirect("player_dashboard")
        return view(request, *args, **kwargs)
    return wrapper


def player_required(view):
    """Logged in with a player account; organizers are sent to their dashboard."""
    @login_required
    @functools.wraps(view)
    def wrapper(request, *args, **kwargs):
        if not is_player(request.user):
            messages.error(request, "That page is for player accounts. You're signed in as an organizer.")
            return redirect("dashboard")
        return view(request, *args, **kwargs)
    return wrapper


def account_home_url(user):
    if is_organizer(user):
        return "dashboard"
    return "player_dashboard"
