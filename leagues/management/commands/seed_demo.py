"""Create demo data: python manage.py seed_demo"""
import datetime
import random

from django.contrib.auth.models import User
from django.core.management.base import BaseCommand
from django.utils import timezone

from leagues.models import Competition, Division
from leagues.services import generate_teams, import_roster
from scheduling.engine import build_plan, save_plan
from scheduling.models import Game
from scoring.services import admin_set_score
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


class Command(BaseCommand):
    help = "Create a demo organizer, a 4-week league and a one-day tournament."

    def handle(self, *args, **opts):
        rng = random.Random(7)
        user, created = User.objects.get_or_create(username="demo")
        if created:
            user.first_name, user.last_name, user.email = "Demo", "Organizer", "demo@example.com"
            user.set_password("pickleball")
            user.save()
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
        save_plan(tourney, build_plan(tourney, seed=5))
        for g in Game.objects.filter(session__competition=tourney):
            admin_set_score(g, random_game(rng, g.rounds_count), user)
        for d in tourney.divisions.all():
            generate_bracket(d)

        self.stdout.write(self.style.SUCCESS(
            "Demo ready. Organizer login: demo / pickleball\n"
            + "\n".join(f"  {d.competition.name} · {d}: join code {d.join_code}"
                        for d in Division.objects.filter(competition__owner=user))
            + f"\n  Spectator codes: {league.spectator_code} (league), {tourney.spectator_code} (tournament)"))
