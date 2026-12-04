"""Create demo data: python manage.py seed_demo"""
import datetime
import random

from django.contrib.auth.models import User
from django.core.management.base import BaseCommand
from django.utils import timezone

from leagues.models import Competition, Division, Player, Profile
from leagues.services import auto_team_name, generate_teams, import_roster
from scheduling.engine import build_plan, save_plan
from scheduling.models import Game
from scoring.services import admin_set_score
from tournaments.models import BracketMatch
from tournaments.services import generate_bracket

MEN = ["Bill", "Bob", "Tom", "Timmy", "John", "Mike", "Dave", "Steve", "Chris", "Paul", "Mark", "Gary",
       "Ray", "Joe", "Ken", "Sam", "Ed", "Rick", "Dan", "Phil"]
WOMEN = ["Anne", "Mary", "Sue", "Linda", "Karen", "Lisa", "Nancy", "Beth", "Carol", "Jill", "Kim", "Amy",
         "Pam", "Rose", "Tina", "Jen"]
LAST = ["Smith", "Jones", "Brown", "Lee", "Clark", "Hall", "Young", "King", "Wright", "Green", "Baker",
        "Adams", "Nelson", "Hill", "Moore", "Reed", "Cook", "Ward", "Gray", "Hayes"]


def random_game(rng, games=3):
    """A valid result: one game, or best 2 of 3 (third game only when the first two split)."""
    def one():
        loser = rng.randint(3, 9)
        return [11, loser] if rng.random() < .5 else [loser, 11]
    if games == 1:
        return [one()]
    first, second = one(), one()
    if (first[0] > first[1]) == (second[0] > second[1]):
        return [first, second]
    return [first, second, one()]


def add_demo_player(organizer, rng, today=None):
    """A demo *player* account ("demo_player") with history: a finished October league plus a
    spot in the Fall Classic, so My stats has several days to chart."""
    today = today or timezone.localdate()
    player, _ = User.objects.get_or_create(username="demo_player", defaults={
        "first_name": "Pat", "last_name": "Player", "email": "demo_player@example.com"})
    player.set_password("pickleball")
    player.save()
    Profile.objects.update_or_create(user=player, defaults={"role": Profile.PLAYER, "gender": "M"})
    Player.objects.filter(user=player).update(user=None)

    past = Competition.objects.create(
        name="October Rec League", location="Riverside Courts", owner=organizer,
        start_date=today - datetime.timedelta(weeks=9), weeks=4,
        start_time=datetime.time(18, 0), end_time=datetime.time(21, 0))
    lines = ["Pat Player, M, Intermediate"] + [f"{n} {LAST[-i - 1]}, M, Intermediate"
                                               for i, n in enumerate(MEN[4:11])]
    import_roster(past, "\n".join(lines))
    d = past.divisions.get()
    d.games_per_session = 2
    d.save()
    generate_teams(d, seed=3)
    past.signups_open = False
    past.save()
    save_plan(past, build_plan(past, seed=3))
    for g in Game.objects.filter(session__competition=past):
        admin_set_score(g, random_game(rng, g.rounds_count), organizer)
    Player.objects.filter(division=d, name="Pat Player").update(user=player)

    # Also put Pat on a Fall Classic team (that roster spot is renamed to match the account).
    tourney = Competition.objects.filter(owner=organizer, name="Fall Classic").first()
    if tourney:
        spot = (Player.objects.filter(division__competition=tourney, division__kind="mens",
                                      team__isnull=False, user__isnull=True).order_by("pk").first())
        if spot:
            spot.name, spot.user = "Pat Player", player
            spot.save()
            auto_team_name(spot.team)   # e.g. "Dave & Bill" becomes "Dave & Pat"
    return player


def add_demo_trophy(organizer, player, rng, today=None):
    """A finished one-day tournament ("Summer Shootout") that the demo player's team wins,
    so My stats has a gold medal to show."""
    today = today or timezone.localdate()
    cup = Competition.objects.create(
        name="Summer Shootout", kind=Competition.TOURNAMENT, location="Riverside Courts", owner=organizer,
        start_date=today - datetime.timedelta(weeks=20), weeks=1, start_time=datetime.time(9, 0),
        end_time=datetime.time(15, 0), advance_count=4, bracket_format=Competition.BO1, signups_open=False)
    lines = ["Pat Player, M, Intermediate"] + [f"{n} {LAST[i]}, M, Intermediate" for i, n in enumerate(MEN[11:18])]
    import_roster(cup, "\n".join(lines))
    d = cup.divisions.get()
    d.games_per_session = 3
    d.save()
    generate_teams(d, seed=5)
    pat = Player.objects.get(division=d, name="Pat Player")
    pat.user = player
    pat.save()
    auto_team_name(pat.team)
    save_plan(cup, build_plan(cup, seed=5))

    def score(game):
        """Pat's team wins its matches; every other match is random."""
        result = random_game(rng, game.rounds_count)
        if pat.team_id in (game.team_a_id, game.team_b_id):
            won_a = sum(1 for a, b in result if a > b) > len(result) / 2
            if won_a != (game.team_a_id == pat.team_id):
                result = [[b, a] for a, b in result]
        admin_set_score(game, result, organizer)

    for g in Game.objects.filter(division=d):
        score(g)
    generate_bracket(d)
    for rnd in (1, 2):
        for m in BracketMatch.objects.filter(division=d, round_no=rnd, is_bye=False):
            m.refresh_from_db()
            if m.game and m.game.status != Game.FINAL:
                score(m.game)
    return cup


class Command(BaseCommand):
    help = "Create a demo organizer, a 4-week league and a one-day tournament."

    def handle(self, *args, **opts):
        rng = random.Random(7)
        user, created = User.objects.get_or_create(username="demo")
        if created:
            user.first_name, user.last_name, user.email = "Demo", "Organizer", "demo@example.com"
            user.set_password("pickleball")
            user.save()
        Profile.objects.update_or_create(user=user, defaults={"role": Profile.ORGANIZER})
        Competition.objects.filter(owner=user).delete()
        today = timezone.localdate()

        league = Competition.objects.create(
            name="Thursday Night League", location="Riverside Courts", owner=user,
            start_date=today - datetime.timedelta(days=7), weeks=4,
            start_time=datetime.time(18, 0), end_time=datetime.time(21, 0), game_minutes=30,
            allow_player_scores=True, notes="Bring water! Courts 1-8 at the north end.")
        lines = []
        for i, n in enumerate(MEN[:12]):
            lines.append(f"{n} {LAST[i]}, M, Intermediate" + (", Men/Mixed" if i < 5 else ""))
        for i, n in enumerate(WOMEN[:8]):
            lines.append(f"{n} {LAST[-i-1]}, F, Intermediate" + (", Women/Mixed" if i < 5 else ""))
        for i, n in enumerate(MEN[12:18] + WOMEN[8:14]):
            lines.append(f"{n} {LAST[i]}, {'M' if i < 6 else 'F'}, Beginner, Scramble")
        import_roster(league, "\n".join(lines))
        for d in league.divisions.all():
            generate_teams(d, seed=1)
            if d.is_scramble:
                d.match_minutes = 15   # single scramble games are shorter than best-of-3 matches
                d.save()
        league.signups_open = False
        league.save()
        save_plan(league, build_plan(league, seed=42))
        # Week 1 already played
        for g in Game.objects.filter(session__competition=league, session__number=1):
            admin_set_score(g, random_game(rng, g.rounds_count), user)

        tourney = Competition.objects.create(
            name="Fall Classic", kind=Competition.TOURNAMENT, location="Riverside Courts", owner=user,
            start_date=today, weeks=1, start_time=datetime.time(9, 0), end_time=datetime.time(17, 0),
            advance_count=4, bracket_format=Competition.BO3)
        lines = [f"{n} {LAST[i]}, M, Advanced" for i, n in enumerate(MEN[:16])]
        lines += [f"{n} {LAST[i]}, F, Advanced" for i, n in enumerate(WOMEN[:12])]
        import_roster(tourney, "\n".join(lines))
        for d in tourney.divisions.all():
            d.games_per_session = 3
            d.save()
            generate_teams(d, seed=2)
        tourney.signups_open = False
        tourney.save()
        save_plan(tourney, build_plan(tourney, seed=5))
        for g in Game.objects.filter(session__competition=tourney):
            admin_set_score(g, random_game(rng, g.rounds_count), user)
        for d in tourney.divisions.all():
            generate_bracket(d)
        demo_player = add_demo_player(user, rng, today)
        add_demo_trophy(user, demo_player, rng, today)

        self.stdout.write(self.style.SUCCESS(
            "Demo ready. Organizer login: demo / pickleball · Player login: demo_player / pickleball\n"
            + "\n".join(f"  {d.competition.name} · {d}: join code {d.join_code}"
                        for d in Division.objects.filter(competition__owner=user))
            + f"\n  Spectator codes: {league.spectator_code} (league), {tourney.spectator_code} (tournament)"))
