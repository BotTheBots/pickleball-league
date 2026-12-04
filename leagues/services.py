"""Roster parsing, team generation and court-split suggestions."""
import random

from django.db import transaction

from .models import Division, Player, Team

LEVEL_ALIASES = {
    "b": Division.BEGINNER, "beg": Division.BEGINNER, "beginner": Division.BEGINNER,
    "i": Division.INTERMEDIATE, "int": Division.INTERMEDIATE, "intermediate": Division.INTERMEDIATE,
    "a": Division.ADVANCED, "adv": Division.ADVANCED, "advanced": Division.ADVANCED,
}
KIND_ALIASES = {
    "men": Division.MENS, "mens": Division.MENS, "men's": Division.MENS, "m": Division.MENS,
    "women": Division.WOMENS, "womens": Division.WOMENS, "women's": Division.WOMENS, "w": Division.WOMENS,
    "mixed": Division.MIXED, "mix": Division.MIXED, "x": Division.MIXED,
    "scramble": Division.SCRAMBLE, "s": Division.SCRAMBLE,
}
GENDER_ALIASES = {"m": "M", "male": "M", "man": "M", "f": "F", "female": "F", "woman": "F", "w": "F"}


def validate_player_for_division(division, gender):
    allowed = division.allowed_gender()
    if allowed and gender != allowed:
        return f"{division} is for {'men' if allowed == 'M' else 'women'} only"
    return None


@transaction.atomic
def import_roster(competition, text):
    """Parse lines of `Name, Gender, Level[, Division/Division]`.

    If no division is given the player goes into the men's or women's division at their
    level. Missing divisions are created. Returns (added_count, errors).
    """
    added, errors = 0, []
    for lineno, raw in enumerate(text.splitlines(), start=1):
        line = raw.strip()
        if not line:
            continue
        parts = [p.strip() for p in line.split(",")]
        if len(parts) < 3:
            errors.append(f"Line {lineno}: expected 'Name, Gender, Level' — got “{line}”")
            continue
        name, gender_raw, level_raw = parts[0], parts[1].lower(), parts[2].lower()
        gender = GENDER_ALIASES.get(gender_raw)
        level = LEVEL_ALIASES.get(level_raw)
        if not name or not gender or not level:
            errors.append(f"Line {lineno}: couldn't read gender or level in “{line}”")
            continue
        if len(parts) >= 4 and parts[3]:
            tokens = [t.strip().lower() for t in parts[3].replace("+", "/").split("/") if t.strip()]
            kinds = [KIND_ALIASES.get(t) for t in tokens]
            if None in kinds:
                errors.append(f"Line {lineno}: unknown division in “{parts[3]}”")
                continue
        else:
            kinds = [Division.MENS if gender == "M" else Division.WOMENS]

        for kind in kinds:
            division, _ = Division.objects.get_or_create(competition=competition, level=level, kind=kind)
            problem = validate_player_for_division(division, gender)
            if problem:
                errors.append(f"Line {lineno}: {name} — {problem}")
                continue
            _, created = Player.objects.get_or_create(division=division, name=name,
                                                      defaults={"gender": gender})
            if created:
                added += 1
            else:
                errors.append(f"Line {lineno}: {name} is already in {division} (skipped)")
    return added, errors


def _team_name(p1, p2):
    return f"{p1.name.split()[0]} & {p2.name.split()[0]}"


@transaction.atomic
def generate_teams(division, seed=None):
    """Randomly pair the division's players into fixed teams of two.

    Mixed divisions pair one man with one woman. Scramble divisions have no fixed teams.
    Returns the list of players left without a partner.
    """
    rng = random.Random(seed)
    division.teams.all().delete()  # SET_NULL clears player.team
    if division.is_scramble:
        return []

    players = list(division.players.filter(withdrawn=False))
    pairs, leftover = [], []
    if division.kind == Division.MIXED:
        men = [p for p in players if p.gender == "M"]
        women = [p for p in players if p.gender == "F"]
        rng.shuffle(men)
        rng.shuffle(women)
        pairs = list(zip(men, women))
        leftover = men[len(pairs):] + women[len(pairs):]
    else:
        rng.shuffle(players)
        for i in range(0, len(players) - 1, 2):
            pairs.append((players[i], players[i + 1]))
        if len(players) % 2:
            leftover = [players[-1]]

    for p1, p2 in pairs:
        team = Team.objects.create(division=division, name=_team_name(p1, p2))
        Player.objects.filter(pk__in=[p1.pk, p2.pk]).update(team=team)
    return leftover


def simultaneous_need(division):
    """How many courts a division could fill at once."""
    if division.is_scramble:
        return division.players.filter(withdrawn=False).count() // 4
    return division.teams.count() // 2


def nightly_games(division):
    """How many games this division plays in one night (its workload)."""
    if division.is_scramble:
        n = division.players.filter(withdrawn=False).count()
        return -(-n * (n - 1) // 4) if n >= 4 else 0   # everyone partners everyone once
    return (division.teams.count() // 2) * division.games_per_session


def suggest_court_split(competition):
    """Split the courts between divisions by workload.

    Each division can use at most `simultaneous_need` courts at once. If everything fits,
    every division gets that. Otherwise every division gets one court, and each remaining
    court goes, one at a time, to the division with the most games per court still to play
    (the D'Hondt method). That evens out how long each division takes, so the night ends
    as early as possible. If there are more divisions than courts, each gets one and the
    scheduler shares courts across time slots.
    """
    divisions = list(competition.divisions.all())
    need = {d.pk: simultaneous_need(d) for d in divisions}
    load = {d.pk: nightly_games(d) for d in divisions}
    active = [d.pk for d in divisions if need[d.pk] > 0]
    courts = competition.num_courts
    result = {d.pk: 0 for d in divisions}
    if not active:
        return result
    if sum(need[pk] for pk in active) <= courts:
        for pk in active:
            result[pk] = need[pk]
        return result
    for pk in active:
        result[pk] = 1
    remaining = courts - len(active)
    while remaining > 0:
        eligible = [pk for pk in active if result[pk] < need[pk]]
        if not eligible:
            break
        best = max(eligible, key=lambda pk: load[pk] / result[pk])
        result[best] += 1
        remaining -= 1
    return result


def effective_caps(competition):
    """Court cap per division: the admin's value, or the suggestion when left at 0."""
    suggested = suggest_court_split(competition)
    return {d.pk: (d.court_cap or suggested.get(d.pk) or 1) for d in competition.divisions.all()}


def auto_team_name(team):
    """Rename a team after its players, e.g. "Dave & Pat"."""
    members = list(team.players.order_by("pk"))
    if len(members) == 2:
        team.name = _team_name(*members)
        team.save(update_fields=["name"])
    return team.name


class JoinError(Exception):
    pass


def join_roster(user, division, gender=""):
    """Put a player account on a division's roster under its first + last name.

    If the organizer already added someone with exactly that name who isn't linked to an
    account yet, that roster entry is linked instead of making a duplicate.
    Returns (player, created).
    """
    from .models import Profile

    name = user.get_full_name().strip() or user.username
    profile, _ = Profile.objects.get_or_create(user=user, defaults={"role": Profile.PLAYER})
    if gender and not profile.gender:
        profile.gender = gender
        profile.save(update_fields=["gender"])
    gender = profile.gender or division.allowed_gender() or ""
    if not gender:
        raise JoinError("Choose your gender so you can be placed in this division.")
    problem = validate_player_for_division(division, gender)
    if problem:
        raise JoinError(f"You can't join: {problem}.")

    if not division.competition.signups_open:
        raise JoinError("Sign-ups for this league are closed. Ask the organizer if you'd like to join.")
    with transaction.atomic():
        mine = division.players.filter(user=user).first()
        if mine and mine.withdrawn:
            raise JoinError("You left this league. Ask the organizer if you'd like to be reinstated.")
        if mine:
            raise JoinError("You're already on this roster.")
        existing = division.players.select_for_update().filter(name__iexact=name).first()
        if existing:
            if existing.user_id:
                raise JoinError(f"Someone named {name} is already on this roster. "
                                "Ask the organizer to sort it out.")
            existing.user = user
            existing.save(update_fields=["user"])
            return existing, False
        return Player.objects.create(division=division, name=name, gender=gender, user=user), True


def account_deletion_plan(user):
    """What deleting this account would do to the competitions it owns.

    Returns (handed_over, read_only): a competition with a co-admin is handed to its
    longest-standing co-admin; one without becomes read-only. Nothing is ever deleted, so
    results, standings and every player's stats stay intact.
    """
    from .models import Competition

    handed, read_only = [], []
    for comp in Competition.objects.filter(owner=user).prefetch_related("co_admins"):
        heir = comp.co_admins.exclude(pk=user.pk).order_by("pk").first()
        (handed if heir else read_only).append((comp, heir))
    return handed, read_only


@transaction.atomic
def delete_account(user):
    """Delete an account without touching any results.

    * Player: roster entries stay (unlinked), so past results and standings are intact.
    * Organizer: each league goes to a co-admin, or becomes read-only if there is none.
    """
    handed, read_only = account_deletion_plan(user)
    for comp, heir in handed:
        comp.owner = heir
        comp.save(update_fields=["owner"])
        comp.co_admins.remove(heir)
    # read-only leagues: owner becomes empty automatically when the user is deleted (SET_NULL)
    Player.objects.filter(user=user).update(user=None)
    user.delete()
    return handed, read_only


def has_played(player):
    """True once the player is in a match that has a score (final, pending or disputed)."""
    from django.db.models import Q

    from scheduling.models import Game
    return (Game.objects.filter(Q(a1=player) | Q(a2=player) | Q(b1=player) | Q(b2=player))
            .exclude(status=Game.SCHEDULED).exists())


@transaction.atomic
def remove_player(player):
    """A player leaves, or the organizer removes them.

    * Never played: the roster entry is deleted.
    * Has played: marked withdrawn. Past results, standings and their stats stay; they're taken
      out of every game that hasn't been played yet.
    Fixed-team divisions: their team keeps its upcoming games and shows "needs a sub" until the
    organizer puts another player on the team. Scramble: their upcoming games are removed.
    Returns "deleted" or "withdrawn".
    """
    from django.db.models import Q

    from scheduling.models import Game

    upcoming = (Game.objects.filter(status=Game.SCHEDULED)
                .filter(Q(a1=player) | Q(a2=player) | Q(b1=player) | Q(b2=player)))
    if player.division.is_scramble:
        upcoming.delete()
    else:
        for g in upcoming:
            for slot in ("a1", "a2", "b1", "b2"):
                if getattr(g, f"{slot}_id") == player.pk:
                    setattr(g, slot, None)
            g.save()
    if has_played(player):
        player.withdrawn, player.team = True, None
        player.save(update_fields=["withdrawn", "team"])
        return "withdrawn"
    player.delete()
    return "deleted"


def reinstate_player(player):
    player.withdrawn = False
    player.save(update_fields=["withdrawn"])


class TeamError(Exception):
    pass


def waiting_players(division):
    """Active players with no team in a division that already has teams (joined late)."""
    if division.is_scramble or not division.teams.exists():
        return []
    return list(division.players.filter(team__isnull=True, withdrawn=False))


def _check_pair(division, p1, p2):
    if p1.pk == p2.pk:
        raise TeamError("Pick two different players.")
    if division.kind == Division.MIXED and p1.gender == p2.gender:
        raise TeamError("Mixed teams need one man and one woman.")


def _was_auto_named(team, members):
    if len(members) != 2:
        return False
    a, b = members
    return team.name in (_team_name(a, b), _team_name(b, a))


@transaction.atomic
def make_team(division, p1, p2):
    """Pair two players who don't have a team yet (e.g. late joiners) into a new team."""
    for p in (p1, p2):
        if p.division_id != division.pk or p.withdrawn or p.team_id:
            raise TeamError(f"{p.name} isn't available (already on a team or withdrawn).")
    _check_pair(division, p1, p2)
    team = Team.objects.create(division=division, name=_team_name(p1, p2))
    Player.objects.filter(pk__in=[p1.pk, p2.pk]).update(team=team)
    return team


@transaction.atomic
def swap_players(division, p1, p2):
    """Swap two players between their teams (either may be on the waiting list).

    Both teams stay full. Games not played yet are updated straight away; played games keep
    the original players, so results and history don't change.
    """
    from scheduling.models import Game

    p1.refresh_from_db()
    p2.refresh_from_db()
    for p in (p1, p2):
        if p.division_id != division.pk or p.withdrawn:
            raise TeamError(f"{p.name} can't be moved (not active in this division).")
    if not p1.team_id and not p2.team_id:
        raise TeamError("Neither player is on a team yet. Use \"Make a team\" to pair them.")
    if p1.team_id == p2.team_id:
        raise TeamError("Those two are already on the same team.")
    t1, t2 = p1.team, p2.team
    before = {t.pk: (t, list(t.players.order_by("pk"))) for t in (t1, t2) if t}
    # Check mixed teams still have one man and one woman after the swap.
    for team, leaving, joining in ((t1, p1, p2), (t2, p2, p1)):
        if team and division.kind == Division.MIXED:
            mate = next((m for m in before[team.pk][1] if m.pk != leaving.pk), None)
            if mate and mate.gender == joining.gender:
                raise TeamError("Mixed teams need one man and one woman.")
    p1.team, p2.team = t2, t1
    p1.save(update_fields=["team"])
    p2.save(update_fields=["team"])
    swap = {p1.pk: p2.pk, p2.pk: p1.pk}
    for g in Game.objects.filter(division=division, status=Game.SCHEDULED):
        changed = False
        for slot in ("a1_id", "a2_id", "b1_id", "b2_id"):
            pid = getattr(g, slot)
            if pid in swap:
                setattr(g, slot, swap[pid])
                changed = True
        if changed:
            g.save()
    for team, members in before.values():
        if _was_auto_named(team, members):
            auto_team_name(team)
