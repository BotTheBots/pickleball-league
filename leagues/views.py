import io
import zoneinfo

import qrcode
import qrcode.image.svg
from django.conf import settings
from django.contrib import messages
from django.contrib.auth import login, logout
from django.contrib.auth.decorators import login_required
from django.contrib.auth.models import User
from django.db import transaction
from django.db.models import Count, Q
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST

from scheduling.models import Game
from scoring import services as scoring
from scoring.history import player_history
from scoring.standings import division_standings

from . import access, security
from .forms import CompetitionForm, CourtCapsForm, PlayerForm, RosterForm, SignupForm, TeamForm
from .models import Competition, Division, Player, is_organizer, is_player
from .services import (JoinError, TeamError, make_team, swap_players, waiting_players, account_deletion_plan, delete_account, reinstate_player, remove_player, generate_teams, import_roster, join_roster, suggest_court_split,
                       validate_player_for_division)


# ------------------------------------------------------------------ public / players
def home(request):
    """Public front page: enter a code, log in or sign up. Logged-in people go to their own home."""
    if request.method == "POST":
        code = request.POST.get("code", "").strip().upper().replace("-", "").replace(" ", "")
        if code:
            return redirect("join", code=code)
    if request.user.is_authenticated:
        return redirect(access.account_home_url(request.user))
    return render(request, "leagues/home.html", {
        "spectating": Competition.objects.filter(pk__in=request.session.get("spectating", [])),
    })


def join(request, code):
    if security.is_blocked("join", request, settings.JOIN_CODE_ATTEMPT_LIMIT):
        return security.too_many(request)
    code = code.upper()[:12]
    division = Division.objects.filter(join_code=code).select_related("competition").first()
    if division:
        context = {"division": division, "competition": division.competition, "code": code}
        if not request.user.is_authenticated:
            # Players need an account so their history follows them from league to league.
            return render(request, "leagues/join_account.html", context)
        if not is_player(request.user):
            context["organizer_signed_in"] = True
            return render(request, "leagues/join_account.html", context)
        mine = division.players.filter(user=request.user).first()
        if mine:
            return redirect(f"{reverse('player_dashboard')}?p={mine.pk}")
        profile = getattr(request.user, "profile", None)
        need_gender = not (profile and profile.gender) and not division.allowed_gender()
        problem = None
        if profile and profile.gender:
            problem = validate_player_for_division(division, profile.gender)
        return render(request, "leagues/join_confirm.html", {
            **context, "name": request.user.get_full_name() or request.user.username,
            "need_gender": need_gender, "problem": problem,
            "closed": not division.competition.signups_open,
        })
    comp = Competition.objects.filter(spectator_code=code).first()
    if comp:
        access.remember_spectator(request, comp)
        messages.success(request, f"You're following {comp.name} as a spectator.")
        return redirect("overview", pk=comp.pk)
    security.record_failure("join", request)
    messages.error(request, f"No league found for code “{code}”. Check the code and try again.")
    return redirect("home")


@access.player_required
@require_POST
def join_confirm(request, code):
    """Add the logged-in player to the roster under their account name."""
    division = get_object_or_404(Division.objects.select_related("competition"), join_code=code.upper())
    gender = request.POST.get("gender", "")
    if gender not in ("", "M", "F"):
        gender = ""
    try:
        player, created = join_roster(request.user, division, gender)
    except JoinError as e:
        messages.error(request, str(e))
        return redirect("join", code=code)
    messages.success(request, f"You're in! {division.competition.name} · {division} is now on your account."
                     + ("" if created else " (We matched you to the name your organizer added.)"))
    return redirect(f"{reverse('player_dashboard')}?p={player.pk}")


@access.player_required
def player_dashboard(request):
    players = access.claimed_players(request)
    chosen = request.GET.get("p")
    if not chosen or not players:
        return player_home(request, players)
    player = next((p for p in players if str(p.pk) == chosen), players[0])
    division, comp = player.division, player.division.competition
    today = comp.today()
    games = (Game.objects.filter(Q(a1=player) | Q(a2=player) | Q(b1=player) | Q(b2=player))
             .select_related("session", "team_a", "team_b", "a1", "a2", "b1", "b2", "division"))
    upcoming = [g for g in games if g.status != Game.FINAL and g.session.date >= today]
    results = [g for g in games if g.status == Game.FINAL]
    action_games = [g for g in games if scoring.player_can_submit(g, player)
                    or scoring.player_can_respond(g, player)]
    standings = division_standings(division)
    key = player.pk if division.is_scramble else player.team_id
    my_row = next((r for r in standings if r.key == key), None)
    for g in list(upcoming) + results:
        g.my_side = g.side_of(player)
    return render(request, "leagues/player_dashboard.html", {
        "player": player, "players": players, "division": division, "competition": comp,
        "upcoming": upcoming, "results": results[::-1], "action_games": action_games,
        "my_row": my_row, "standings_count": len(standings),
    })


def player_home(request, players):
    """A player's home: join a league, what's next, what needs attention, their leagues."""
    ids = [p.pk for p in players]
    by_id = {p.pk: p for p in players}
    games = list(Game.objects.filter(Q(a1_id__in=ids) | Q(a2_id__in=ids) | Q(b1_id__in=ids) | Q(b2_id__in=ids))
                 .select_related("session__competition", "division", "team_a", "team_b", "a1", "a2", "b1", "b2"))
    upcoming, attention = [], []
    for g in games:
        me = next(by_id[i] for i in (g.a1_id, g.a2_id, g.b1_id, g.b2_id) if i in by_id)
        g.me, g.my_side = me, g.side_of(me)
        if g.status != Game.FINAL and g.session.date >= g.session.competition.today():
            upcoming.append(g)
        if scoring.player_can_submit(g, me) or scoring.player_can_respond(g, me):
            attention.append(g)
    upcoming.sort(key=lambda g: (g.session.date, g.start_minute))
    history = player_history(request.user)
    records = {r.entry.pk: r for r in history["records"]}
    for p in players:
        p.next_game = next((g for g in upcoming if g.me.pk == p.pk), None)
        p.record = records.get(p.pk)
    recent = history["matches"][:6]
    return render(request, "leagues/player_home.html", {
        "players": players, "upcoming": upcoming[:5], "attention": attention,
        "career": history["career"],
        # Used by the B and C designs: latest results, last-five form (oldest first) and medals.
        "recent": recent, "form": [m.won for m in reversed(recent[:5])],
        "medals": history["medals"], "medal_counts": history["medal_counts"],
    })


@access.player_required
@require_POST
def player_leave(request, player_id):
    player = get_object_or_404(Player.objects.select_related("division__competition"),
                               pk=player_id, user=request.user, withdrawn=False)
    comp = player.division.competition
    if remove_player(player) == "deleted":
        messages.info(request, f"You left {comp.name}. Your name was taken off the roster.")
    else:
        messages.info(request, f"You left {comp.name}. Your past results stay in your stats; "
                               "you won't be scheduled for more games.")
    return redirect("player_dashboard")


@access.player_required
def player_stats(request):
    comp_filter = request.GET.get("competition")
    comp_id = int(comp_filter) if comp_filter and comp_filter.isdigit() else None
    data = player_history(request.user, comp_id)
    return render(request, "leagues/player_stats.html", {**data, "comp_filter": comp_id})


@login_required
def account(request):
    """Account details and account deletion (password required)."""
    user = request.user
    handed, read_only = account_deletion_plan(user)
    error = None
    if request.method == "POST" and request.POST.get("action") == "delete":
        if user.is_superuser:
            error = "The superuser account can't be deleted here."
        elif not user.check_password(request.POST.get("password", "")):
            error = "That password isn't right."
        elif not request.POST.get("confirm"):
            error = "Tick the box to confirm."
        else:
            name = user.get_full_name() or user.username
            logout(request)
            delete_account(user)
            messages.success(request, f"The account for {name} has been deleted.")
            return redirect("home")
    return render(request, "leagues/account.html", {
        "role": "organizer" if is_organizer(user) else "player",
        "entries": Player.objects.filter(user=user).select_related("division__competition"),
        "handed": handed, "read_only": read_only, "error": error,
    })


def account_home(request):
    """Where 'Log in' lands: organizers go to their dashboard, players to their home."""
    if not request.user.is_authenticated:
        return redirect("login")
    return redirect(access.account_home_url(request.user))


def overview(request, pk):
    comp = access.viewable_competition(request, pk)
    today = comp.today()
    next_session = comp.sessions.filter(date__gte=today).first()
    return render(request, "leagues/overview.html", {
        "competition": comp, "role": access.role_for(request, comp),
        "divisions": comp.divisions.annotate(n_players=Count("players")),
        "next_session": next_session,
        "today_games": Game.objects.filter(session__competition=comp, session__date=today)
        .select_related("division", "team_a", "team_b", "a1", "a2", "b1", "b2", "session"),
    })


@login_required
def qr_svg(request, code):
    """QR code for a join/spectator code. Only that competition's organizers can fetch it."""
    code = code.upper()
    comp = (Competition.objects.filter(spectator_code=code).first()
            or getattr(Division.objects.filter(join_code=code).select_related("competition").first(),
                       "competition", None))
    if comp is None or not comp.is_admin(request.user):
        raise Http404
    url = request.build_absolute_uri(reverse("join", args=[code.upper()]))
    img = qrcode.make(url, image_factory=qrcode.image.svg.SvgPathImage, box_size=12, border=2)
    buf = io.BytesIO()
    img.save(buf)
    return HttpResponse(buf.getvalue(), content_type="image/svg+xml")


# ------------------------------------------------------------------ admin
def signup(request):
    nxt = request.POST.get("next") or request.GET.get("next") or ""
    if not url_has_allowed_host_and_scheme(nxt, allowed_hosts={request.get_host()}):
        nxt = ""
    initial = {"account_type": "organizer" if request.GET.get("type") == "organizer" else "player"}
    form = SignupForm(request.POST or None, initial=initial)
    if request.method == "POST" and form.is_valid():
        user = form.save()
        login(request, user)
        messages.success(request, f"Welcome, {user.first_name}! Your "
                                  f"{form.cleaned_data['account_type']} account is ready.")
        return redirect(nxt or access.account_home_url(user))
    return render(request, "registration/signup.html", {"form": form, "next": nxt})


@access.organizer_required
def dashboard(request):
    comps = (Competition.objects.filter(Q(owner=request.user) | Q(co_admins=request.user)).distinct()
             .annotate(n_divisions=Count("divisions", distinct=True),
                       n_players=Count("divisions__players", distinct=True)))
    attention = Game.objects.filter(session__competition__in=comps,
                                    status__in=[Game.PENDING, Game.DISPUTED]).count()
    return render(request, "leagues/dashboard.html", {"competitions": comps, "attention": attention})


@access.organizer_required
def competition_create(request):
    form = CompetitionForm(request.POST or None, initial={"start_date": timezone.localdate(timezone=zoneinfo.ZoneInfo("America/Chicago"))})
    if request.method == "POST" and form.is_valid():
        comp = form.save(commit=False)
        comp.owner = request.user
        comp.save()
        comp.sync_sessions()
        messages.success(request, f"{comp.name} created. Next: choose its levels and divisions.")
        return redirect(comp)
    return render(request, "leagues/competition_form.html", {"form": form})


@login_required
def competition_edit(request, pk):
    comp = access.admin_competition(request, pk)
    form = CompetitionForm(request.POST or None, instance=comp)
    if request.method == "POST" and form.is_valid():
        comp = form.save()
        comp.sync_sessions()
        messages.success(request, "Settings saved.")
        return redirect(comp)
    return render(request, "leagues/competition_form.html", {"form": form, "competition": comp})


@login_required
@require_POST
def competition_delete(request, pk):
    comp = access.admin_competition(request, pk)
    if comp.owner_id != request.user.id:
        messages.error(request, "Only the original organizer can delete a competition.")
        return redirect(comp)
    comp.delete()
    messages.success(request, "Competition deleted.")
    return redirect("dashboard")


@login_required
def competition_detail(request, pk):
    comp = access.admin_competition(request, pk)
    divisions = list(comp.divisions.annotate(
        n_players=Count("players", distinct=True), n_teams=Count("teams", distinct=True),
        n_unpaired=Count("players", filter=Q(players__team__isnull=True), distinct=True)))
    existing = {(d.level, d.kind) for d in divisions}
    grid = [(lvl, label, [(kind, klabel, (lvl, kind) in existing) for kind, klabel in Division.KIND_CHOICES])
            for lvl, label in Division.LEVEL_CHOICES]
    n_games = Game.objects.filter(session__competition=comp).count()
    attention = Game.objects.filter(session__competition=comp,
                                    status__in=[Game.PENDING, Game.DISPUTED]).count()
    has_players = any(d.n_players for d in divisions)
    teams_ready = all(d.is_scramble or (d.n_unpaired == 0) for d in divisions if d.n_players)
    steps = [
        ("Levels & divisions", bool(divisions)),
        ("Players", has_players),
        ("Teams", has_players and teams_ready),
        ("Schedule", n_games > 0),
    ]
    return render(request, "leagues/competition_detail.html", {
        "competition": comp, "divisions": divisions, "grid": grid, "n_games": n_games,
        "attention": attention, "steps": steps,
        "season_offer": not comp.has_bracket and not comp.playoffs_declined and comp.season_complete(),
        "waiting": [(d, waiting_players(d)) for d in comp.divisions.all() if waiting_players(d)],
        "joined_count": Player.objects.filter(division__competition=comp, user__isnull=False).count(),
    })


@login_required
@require_POST
def add_divisions(request, pk):
    comp = access.admin_competition(request, pk)
    added = 0
    for combo in request.POST.getlist("combo"):
        level, _, kind = combo.partition(":")
        if level in dict(Division.LEVEL_CHOICES) and kind in dict(Division.KIND_CHOICES):
            _, created = Division.objects.get_or_create(competition=comp, level=level, kind=kind)
            added += created
    messages.success(request, f"Added {added} division{'s' if added != 1 else ''}.")
    return redirect(comp)


@login_required
def roster(request, pk):
    comp = access.admin_competition(request, pk)
    form = RosterForm(request.POST or None)
    errors = []
    if request.method == "POST" and form.is_valid():
        added, errors = import_roster(comp, form.cleaned_data["roster"])
        messages.success(request, f"Added {added} player{'s' if added != 1 else ''}.")
        if not errors:
            return redirect(comp)
    return render(request, "leagues/roster.html", {"competition": comp, "form": form, "errors": errors})


@login_required
def co_admins(request, pk):
    comp = access.admin_competition(request, pk)
    if request.method == "POST":
        if "remove" in request.POST:
            if request.POST["remove"].isdigit():
                comp.co_admins.remove(int(request.POST["remove"]))
            messages.info(request, "Co-admin removed.")
        else:
            username = request.POST.get("username", "").strip()
            matches = (User.objects.filter(email__iexact=username) if "@" in username
                       else User.objects.filter(username__iexact=username))
            user = next((u for u in matches if is_organizer(u)), None)
            if not user:
                messages.error(request, f"No organizer account found for “{username}” (player accounts can't be co-admins). "
                                        "Ask them to sign up first.")
            elif user == comp.owner:
                messages.info(request, "That's the main organizer already.")
            else:
                comp.co_admins.add(user)
                messages.success(request, f"{user.get_full_name() or user.username} is now a co-admin with full rights.")
        return redirect("co_admins", pk=comp.pk)
    return render(request, "leagues/co_admins.html", {"competition": comp})


@login_required
def courts(request, pk):
    comp = access.admin_competition(request, pk)
    divisions = list(comp.divisions.all())
    suggested = suggest_court_split(comp)
    if request.method == "POST" and "use_suggested" in request.POST:
        for d in divisions:
            d.court_cap = suggested.get(d.pk, 0)
            d.save(update_fields=["court_cap"])
        messages.success(request, "Applied the suggested court split.")
        return redirect("courts", pk=comp.pk)
    form = CourtCapsForm(request.POST or None, divisions=divisions, suggested=suggested)
    if request.method == "POST" and form.is_valid():
        for d in divisions:
            d.court_cap = form.cleaned_data[f"cap_{d.pk}"]
            d.games_per_session = form.cleaned_data.get(f"games_{d.pk}", d.games_per_session)
            d.match_minutes = form.cleaned_data.get(f"minutes_{d.pk}") or 0
            d.save(update_fields=["court_cap", "games_per_session", "match_minutes"])
        messages.success(request, "Court settings saved.")
        return redirect("plan", pk=comp.pk)
    rows = [(d, form[f"cap_{d.pk}"], None if d.is_scramble else form[f"games_{d.pk}"],
             suggested.get(d.pk, 0), form[f"minutes_{d.pk}"]) for d in divisions]
    return render(request, "leagues/courts.html", {"competition": comp, "form": form, "rows": rows,
                                                   "suggested_total": sum(suggested.values())})


@login_required
def division_detail(request, pk):
    division = access.admin_division(request, pk)
    comp = division.competition
    comp.sync_sessions()
    form = PlayerForm(request.POST or None, division=division)
    if request.method == "POST" and form.is_valid():
        p = form.save(commit=False)
        p.division = division
        p.save()
        messages.success(request, f"Added {p.name}.")
        return redirect("division_detail", pk=division.pk)
    sessions = list(comp.regular_sessions())
    players = list(division.players.select_related("team").prefetch_related("unavailable_sessions"))
    for p in players:
        away = {s.pk for s in p.unavailable_sessions.all()}
        p.availability = [(s, s.pk in away) for s in sessions]
    return render(request, "leagues/division_detail.html", {
        "division": division, "competition": comp, "form": form, "players": players,
        "teams": division.teams.prefetch_related("players"), "sessions": sessions,
        "has_scores": division.games.filter(status=Game.FINAL).exists(),
        "waiting": waiting_players(division),
        "active_players": division.players.filter(withdrawn=False).select_related("team"),
    })


@login_required
@require_POST
def player_delete(request, pk, player_id):
    """Organizer removes a player. Anyone who already played is kept as 'withdrawn'."""
    division = access.admin_division(request, pk)
    player = get_object_or_404(Player, pk=player_id, division=division)
    outcome = remove_player(player)
    if outcome == "deleted":
        messages.info(request, f"{player.name} was removed from the roster.")
    else:
        messages.info(request, f"{player.name} has played, so they're marked withdrawn: past results stay, "
                               "upcoming games no longer include them."
                      + ("" if division.is_scramble else " Their team needs a substitute: click the team to add one."))
    return redirect("division_detail", pk=division.pk)


@login_required
@require_POST
def signups_close(request, pk):
    """Everyone is in: stop new sign-ups, make random teams, then preview the schedule."""
    comp = access.admin_competition(request, pk)
    comp.signups_open = False
    comp.save(update_fields=["signups_open"])
    made = []
    for d in comp.divisions.exclude(kind=Division.SCRAMBLE):
        if d.games.exclude(status=Game.SCHEDULED).exists():
            continue  # already playing: keep its teams; late joiners wait for the organizer
        leftover = generate_teams(d)
        made.append(f"{d} ({d.teams.count()} teams" + (f", unpaired: {', '.join(p.name for p in leftover)}"
                                                         if leftover else "") + ")")
    messages.success(request, "Sign-ups closed." + (f" Random teams made: {'; '.join(made)}." if made else "")
                     + " Check the schedule preview, then save it.")
    return redirect("plan", pk=comp.pk)


@login_required
@require_POST
def signups_open(request, pk):
    comp = access.admin_competition(request, pk)
    comp.signups_open = True
    comp.save(update_fields=["signups_open"])
    messages.info(request, "Sign-ups are open again. Anyone who joins now waits for you to put them on a team.")
    return redirect(comp)


@login_required
@require_POST
def team_make(request, pk):
    division = access.admin_division(request, pk)
    ids = [request.POST.get("player_1", ""), request.POST.get("player_2", "")]
    players = list(division.players.filter(pk__in=[int(i) for i in ids if i.isdigit()]))
    try:
        if len(players) != 2:
            raise TeamError("Pick two players.")
        team = make_team(division, *players)
        messages.success(request, f"New team {team.name}. Rebuild the unplayed weeks to give them games.")
    except TeamError as e:
        messages.error(request, str(e))
    return redirect("division_detail", pk=division.pk)


@login_required
@require_POST
def team_swap(request, pk):
    division = access.admin_division(request, pk)
    ids = [request.POST.get("player_1", ""), request.POST.get("player_2", "")]
    by_id = {p.pk: p for p in division.players.filter(pk__in=[int(i) for i in ids if i.isdigit()])}
    try:
        if len(by_id) != 2:
            raise TeamError("Pick two different players.")
        p1, p2 = (by_id[int(i)] for i in ids)
        swap_players(division, p1, p2)
        messages.success(request, f"Swapped {p1.name} and {p2.name}. Upcoming games are updated; played "
                                  "results still show the original teams.")
    except TeamError as e:
        messages.error(request, str(e))
    return redirect("division_detail", pk=division.pk)


@login_required
@require_POST
def player_reinstate(request, pk, player_id):
    division = access.admin_division(request, pk)
    player = get_object_or_404(Player, pk=player_id, division=division, withdrawn=True)
    reinstate_player(player)
    messages.success(request, f"{player.name} is back on the roster. Add them to a team or re-generate the "
                              "schedule to give them games.")
    return redirect("division_detail", pk=division.pk)


@login_required
@require_POST
def teams_generate(request, pk):
    division = access.admin_division(request, pk)
    leftover = generate_teams(division)
    msg = f"Generated {division.teams.count()} teams."
    if leftover:
        msg += f" Without a partner: {', '.join(p.name for p in leftover)}."
    messages.success(request, msg + " Re-generate the schedule to use the new teams.")
    return redirect("division_detail", pk=division.pk)


@login_required
def team_edit(request, pk, team_id):
    division = access.admin_division(request, pk)
    team = get_object_or_404(division.teams, pk=team_id)
    form = TeamForm(request.POST or None, instance=team)
    if request.method == "POST" and form.is_valid():
        with transaction.atomic():
            form.save()
            team.players.update(team=None)
            p1, p2 = form.cleaned_data["player_1"], form.cleaned_data["player_2"]
            Player.objects.filter(pk__in=[p1.pk, p2.pk]).update(team=team)
            # Keep players on scheduled (unplayed) games in sync with the team.
            for g in Game.objects.filter(Q(team_a=team) | Q(team_b=team)).exclude(status=Game.FINAL):
                if g.team_a_id == team.pk:
                    g.a1, g.a2 = p1, p2
                else:
                    g.b1, g.b2 = p1, p2
                g.save()
        # Teams left with fewer than 2 players are removed.
        for t in division.teams.annotate(n=Count("players")).filter(n=0):
            t.delete()
        messages.success(request, "Team updated.")
        return redirect("division_detail", pk=division.pk)
    return render(request, "leagues/team_form.html", {"division": division, "team": team, "form": form,
                                                      "competition": division.competition})


@login_required
@require_POST
def availability(request, pk):
    division = access.admin_division(request, pk)
    sessions = list(division.competition.regular_sessions())
    for p in division.players.all():
        away = [s for s in sessions if request.POST.get(f"away_{p.pk}_{s.pk}")]
        p.unavailable_sessions.set(away)
    messages.success(request, "Availability saved. Re-generate the schedule to apply it.")
    return redirect("division_detail", pk=division.pk)


@login_required
@require_POST
def division_delete(request, pk):
    division = access.admin_division(request, pk)
    comp = division.competition
    division.delete()
    messages.info(request, "Division deleted.")
    return redirect(comp)
