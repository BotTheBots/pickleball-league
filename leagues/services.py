"""Roster parsing, team generation and court-split suggestions."""
import math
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

    players = list(division.players.all())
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
        return division.players.count() // 4
    return division.teams.count() // 2


def suggest_court_split(competition):
    """Split the courts between divisions in proportion to how many courts each could use.

    Every division with players gets at least one court. If there are more divisions than
    courts, each gets one and the scheduler shares courts across time slots.
    """
    divisions = list(competition.divisions.all())
    needs = {d.pk: simultaneous_need(d) for d in divisions}
    active = [d for d in divisions if needs[d.pk] > 0]
    courts = competition.num_courts
    result = {d.pk: 0 for d in divisions}
    if not active:
        return result
    if sum(needs[d.pk] for d in active) <= courts:
        for d in active:
            result[d.pk] = needs[d.pk]
        return result
    if len(active) >= courts:
        for d in active:
            result[d.pk] = 1
        return result

    # Largest-remainder method with a minimum of one court per division.
    for d in active:
        result[d.pk] = 1
    remaining = courts - len(active)
    extra_need = {d.pk: needs[d.pk] - 1 for d in active}
    total_extra = sum(extra_need.values())
    shares = {pk: remaining * n / total_extra for pk, n in extra_need.items()} if total_extra else {}
    for pk, share in shares.items():
        result[pk] += math.floor(share)
    leftover = courts - sum(result.values())
    for pk in sorted(shares, key=lambda k: shares[k] - math.floor(shares[k]), reverse=True)[:leftover]:
        result[pk] += 1
    return result


def effective_caps(competition):
    """Court cap per division: the admin's value, or the suggestion when left at 0."""
    suggested = suggest_court_split(competition)
    return {d.pk: (d.court_cap or suggested.get(d.pk) or 1) for d in competition.divisions.all()}
