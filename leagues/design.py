"""Site designs a visitor can switch between: A (Pocket app, the default), B (Broadcast), C (Timeline).

The choice is a cookie, so it works for players, organizers and spectators alike, and needs no
database change. Every page uses the same views; a design only swaps the navigation, the
stylesheet and, for the front page and a player's home, the page layout.
"""
from django.shortcuts import redirect
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST

COOKIE = "rally_design"
DEFAULT = "a"
DESIGNS = {
    "a": {"name": "Pocket app", "blurb": "Tab bar at the bottom, big next-match card.", "theme_color": "#0f5b3a"},
    "b": {"name": "Broadcast", "blurb": "Dark TV-sports look with a live score ticker.", "theme_color": "#0d0f12"},
    "c": {"name": "Timeline", "blurb": "Your season as a feed, with a podium for standings.", "theme_color": "#ffffff"},
}


def current(request):
    value = request.COOKIES.get(COOKIE, "")
    return value if value in DESIGNS else DEFAULT


def context(request):
    """Template context: `design` ('a', 'b' or 'c') and the list for the picker."""
    key = current(request)
    match = getattr(request, "resolver_match", None)
    return {
        "design": key,
        "design_info": DESIGNS[key],
        "designs": [{"key": k, **v} for k, v in DESIGNS.items()],
        "url_name": match.url_name if match else "",
        "ticker": _ticker(request) if key == "b" else [],
    }


def _ticker(request):
    """Design B's score ticker: the latest results and next games in the player's competitions."""
    user = getattr(request, "user", None)
    if not user or not user.is_authenticated:
        return []
    from scheduling.models import Game
    from .models import Player, is_player
    if not is_player(user):
        return []
    comp_ids = list(Player.objects.filter(user=user).values_list("division__competition_id", flat=True))
    if not comp_ids:
        return []
    base = (Game.objects.filter(session__competition_id__in=comp_ids)
            .select_related("session", "team_a", "team_b", "a1", "a2", "b1", "b2"))
    finals = list(base.filter(status=Game.FINAL).order_by("-session__date", "-start_minute")[:6])
    nxt = list(base.exclude(status=Game.FINAL).order_by("session__date", "start_minute")[:4])
    return nxt + finals


@require_POST
def choose(request):
    key = request.POST.get("design", "")
    nxt = request.POST.get("next") or "/"
    if not url_has_allowed_host_and_scheme(nxt, allowed_hosts={request.get_host()},
                                           require_https=request.is_secure()):
        nxt = "/"
    response = redirect(nxt)
    if key in DESIGNS:
        response.set_cookie(COOKIE, key, max_age=60 * 60 * 24 * 365, samesite="Lax",
                            secure=request.is_secure(), httponly=True)
    return response
