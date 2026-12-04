"""Site designs a visitor can switch between: Pocket App (the default), Sports News and Timeline.
Internally they keep the keys "a", "b" and "c" (template folders and stylesheets use them).

The choice is kept in a cookie, so it works for guests and spectators too. For a signed-in
account it is also saved in the database (DesignChoice), and that saved choice wins, so the
design someone last picked comes back whenever they log in, on any device. Every page uses the
same views; a design only swaps the navigation, the stylesheet and, for the front page and a
player's home, the page layout.
"""
from django.shortcuts import redirect
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST

COOKIE = "rally_design"
DEFAULT = "a"
DESIGNS = {
    "a": {"name": "Pocket App", "blurb": "Tab bar at the bottom, big next-match card.", "theme_color": "#0f5b3a"},
    "b": {"name": "Sports News", "blurb": "Dark TV-sports look with a live score ticker.", "theme_color": "#0d0f12"},
    "c": {"name": "Timeline", "blurb": "Your season as a feed, with a podium for standings.", "theme_color": "#ffffff"},
}


def _saved(request):
    """The design saved on the signed-in account, or None. Looked up once per request."""
    user = getattr(request, "user", None)
    if not user or not user.is_authenticated:
        return None
    if not hasattr(request, "_rally_saved_design"):
        from .models import DesignChoice
        request._rally_saved_design = (DesignChoice.objects.filter(user=user)
                                       .values_list("design", flat=True).first())
    return request._rally_saved_design


def current(request):
    for value in (_saved(request), request.COOKIES.get(COOKIE, "")):
        if value in DESIGNS:
            return value
    return DEFAULT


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
        if request.user.is_authenticated:
            from .models import DesignChoice
            DesignChoice.objects.update_or_create(user=request.user, defaults={"design": key})
        response.set_cookie(COOKIE, key, max_age=60 * 60 * 24 * 365, samesite="Lax",
                            secure=request.is_secure(), httponly=True)
    return response
