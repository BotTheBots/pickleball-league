"""Who is looking at the page?

* Admins / co-admins: Django user accounts.
* Players: no account. After entering a join code and picking their name, the player id and a
  random secret token are stored in the (server-side) session, so this phone stays remembered
  for the season. Releasing the name clears the token and signs that phone out.
* Spectators: entering a spectator code stores the competition id in the session.
"""
import secrets

from django.core.exceptions import PermissionDenied
from django.shortcuts import get_object_or_404

from .models import Competition, Division, Player


def _tokens(request):
    return request.session.get("player_tokens", {})


def claimed_players(request):
    """Players claimed on this device. A player counts only while the device's secret token
    still matches, so an organizer releasing the name signs the old device out."""
    tokens = _tokens(request)
    players = Player.objects.filter(pk__in=[int(k) for k in tokens]).select_related(
        "division__competition", "team")
    valid = [p for p in players if p.claim_token and secrets.compare_digest(p.claim_token, tokens[str(p.pk)])]
    if len(valid) != len(tokens):  # drop stale entries
        request.session["player_tokens"] = {str(p.pk): tokens[str(p.pk)] for p in valid}
    return valid


def player_for(request, competition):
    """The claimed player on this device in this competition (first match)."""
    for p in claimed_players(request):
        if p.division.competition_id == competition.pk:
            return p
    return None


def players_for(request, competition):
    return [p for p in claimed_players(request) if p.division.competition_id == competition.pk]


def remember_player(request, player, token):
    tokens = dict(_tokens(request))
    tokens[str(player.pk)] = token
    request.session["player_tokens"] = tokens


def forget_player(request, player_id):
    request.session["player_tokens"] = {k: v for k, v in _tokens(request).items() if k != str(player_id)}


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
