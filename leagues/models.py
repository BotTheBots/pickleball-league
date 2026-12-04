import datetime
import secrets
import zoneinfo

from django.conf import settings
from django.db import models
from django.urls import reverse
from django.utils import timezone

# Letters/digits that are hard to confuse when read aloud or typed on a phone.
CODE_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"


def generate_code(length=6):
    """Return a code that is unique across division join codes and spectator codes."""
    while True:
        code = "".join(secrets.choice(CODE_ALPHABET) for _ in range(length))
        if not Division.objects.filter(join_code=code).exists() and \
                not Competition.objects.filter(spectator_code=code).exists():
            return code


TIME_ZONE_CHOICES = [
    ("America/Chicago", "Central (most of Texas)"),
    ("America/Denver", "Mountain (El Paso)"),
    ("America/New_York", "Eastern"),
    ("America/Phoenix", "Arizona"),
    ("America/Los_Angeles", "Pacific"),
    ("America/Anchorage", "Alaska"),
    ("Pacific/Honolulu", "Hawaii"),
]


class Competition(models.Model):
    LEAGUE = "league"
    TOURNAMENT = "tournament"
    KIND_CHOICES = [(LEAGUE, "League"), (TOURNAMENT, "Tournament")]

    BO1 = 1
    BO3 = 3
    BRACKET_CHOICES = [(BO1, "Single game"), (BO3, "Best 2 out of 3")]

    name = models.CharField(max_length=120)
    kind = models.CharField(max_length=20, choices=KIND_CHOICES, default=LEAGUE)
    location = models.CharField(max_length=200, blank=True)
    start_date = models.DateField()
    weeks = models.PositiveSmallIntegerField(
        default=4, help_text="Number of weekly sessions (1 for a one-day tournament).")
    start_time = models.TimeField(default=datetime.time(18, 0))
    end_time = models.TimeField(default=datetime.time(21, 0))
    game_minutes = models.PositiveSmallIntegerField(
        default=30, help_text="How long one time slot lasts (a full 4-round game).")
    num_courts = models.PositiveSmallIntegerField(default=8)
    time_zone = models.CharField(
        max_length=40, choices=TIME_ZONE_CHOICES, default="America/Chicago",
        help_text="Decides when game day starts and ends for player score entry.")
    notes = models.TextField(blank=True, help_text="Rules or info shown to players and spectators.")

    signups_open = models.BooleanField(
        default=True, help_text="Players can join with the code. Closing sign-ups builds the teams.")
    allow_player_scores = models.BooleanField(
        default=False,
        help_text="Let players enter scores on game day (an opponent must confirm).")

    # Brackets: always used by tournaments; optional end-of-season playoffs for leagues.
    playoffs = models.BooleanField(
        default=False,
        help_text="Leagues only: finish the season with a playoff bracket seeded from the standings.")
    playoff_night = models.BooleanField(
        default=False,
        help_text="Play the bracket on an extra night one week after the last week "
                  "(otherwise it's played after the last week's games).")
    playoffs_declined = models.BooleanField(
        default=False, editable=False,
        help_text="Organizer chose to finish with standings only (hides the end-of-season offer).")
    advance_count = models.PositiveSmallIntegerField(
        default=4, help_text="How many teams per division advance to the bracket.")
    bracket_format = models.PositiveSmallIntegerField(choices=BRACKET_CHOICES, default=BO1)
    BRONZE_BOTH, BRONZE_BETTER_SEED = "both", "better_seed"
    BRONZE_CHOICES = [(BRONZE_BOTH, "Both semifinal losers get bronze"),
                      (BRONZE_BETTER_SEED, "Only the better-seeded semifinal loser gets bronze")]
    bronze_rule = models.CharField(max_length=12, choices=BRONZE_CHOICES, default=BRONZE_BOTH,
                                   help_text="There's no 3rd-place match, so who gets the bronze medal?")

    spectator_code = models.CharField(max_length=8, unique=True, editable=False)
    # Empty when the organizer deleted their account and no co-admin could take over: the
    # competition then stays visible (results, standings, player stats) but is read-only.
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                              related_name="owned_competitions")
    co_admins = models.ManyToManyField(settings.AUTH_USER_MODEL, blank=True,
                                       related_name="co_admin_competitions")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-start_date"]

    def __str__(self):
        return self.name

    def save(self, *args, **kwargs):
        if not self.spectator_code:
            self.spectator_code = generate_code()
        super().save(*args, **kwargs)

    def get_absolute_url(self):
        return reverse("competition_detail", args=[self.pk])

    @property
    def is_tournament(self):
        return self.kind == self.TOURNAMENT

    @property
    def has_bracket(self):
        """Tournaments always end in a bracket; leagues only if playoffs are turned on."""
        return self.is_tournament or self.playoffs

    @property
    def bracket_label(self):
        return "Bracket" if self.is_tournament else "Playoffs"

    def season_complete(self):
        """Every regular-season game has a final score, or the last regular week has passed."""
        from scheduling.models import Game
        games = Game.objects.filter(session__competition=self, stage=Game.ROUND_ROBIN)
        if not games.exists():
            return False
        if not games.exclude(status=Game.FINAL).exists():
            return True
        last = self.sessions.filter(is_playoff=False).order_by("-number").first()
        return bool(last and self.today() > last.date)

    def today(self):
        """Today's date where the league plays."""
        return timezone.localdate(timezone=zoneinfo.ZoneInfo(self.time_zone))

    @property
    def read_only(self):
        """No organizer left (their account was deleted and there was no co-admin)."""
        return self.owner_id is None

    def is_admin(self, user):
        """Admins and co-admins have exactly the same rights."""
        if not user.is_authenticated or self.read_only:
            return False
        return self.owner_id == user.id or self.co_admins.filter(pk=user.pk).exists()

    def session_dates(self):
        return [self.start_date + datetime.timedelta(weeks=i) for i in range(self.weeks)]

    def sync_sessions(self):
        """One Session per week, plus an extra playoff night when that option is on."""
        from scheduling.models import Session
        for i, d in enumerate(self.session_dates(), start=1):
            Session.objects.update_or_create(competition=self, number=i,
                                             defaults={"date": d, "is_playoff": False})
        extra = Session.objects.filter(competition=self, number__gt=self.weeks)
        keep = None
        if self.has_bracket and self.playoff_night:
            date = self.start_date + datetime.timedelta(weeks=self.weeks)
            night = extra.order_by("number").first()
            if night:
                Session.objects.filter(pk=night.pk).update(number=self.weeks + 1, date=date, is_playoff=True)
            else:
                night = Session.objects.create(competition=self, number=self.weeks + 1, date=date,
                                               is_playoff=True)
            keep = night.pk
        # Remove leftover nights, but never the playoff night or one that already has games on it.
        leftovers = extra.exclude(pk=keep) if keep else extra
        leftovers.filter(games__isnull=True).delete()

    def regular_sessions(self):
        return self.sessions.filter(is_playoff=False)


class Division(models.Model):
    BEGINNER, INTERMEDIATE, ADVANCED = "beginner", "intermediate", "advanced"
    LEVEL_CHOICES = [(BEGINNER, "Beginner"), (INTERMEDIATE, "Intermediate"), (ADVANCED, "Advanced")]

    MENS, WOMENS, MIXED, SCRAMBLE = "mens", "womens", "mixed", "scramble"
    KIND_CHOICES = [(MENS, "Men's"), (WOMENS, "Women's"), (MIXED, "Mixed"), (SCRAMBLE, "Scramble")]

    RULES = {
        MENS: "Teams of two men, the same all season. Matches are best 2 out of 3 games.",
        WOMENS: "Teams of two women, the same all season. Matches are best 2 out of 3 games.",
        MIXED: "Each team is one man and one woman, the same all season. "
               "Matches are best 2 out of 3 games.",
        SCRAMBLE: "No fixed teams: each night you partner with every other player once, "
                  "one game per match. Standings are individual.",
    }

    competition = models.ForeignKey(Competition, on_delete=models.CASCADE, related_name="divisions")
    level = models.CharField(max_length=20, choices=LEVEL_CHOICES)
    kind = models.CharField(max_length=20, choices=KIND_CHOICES)
    join_code = models.CharField(max_length=8, unique=True, editable=False)
    court_cap = models.PositiveSmallIntegerField(
        default=0, help_text="Max courts this division may use at once (0 = let the app decide).")
    games_per_session = models.PositiveSmallIntegerField(
        default=3, help_text="Matches each team plays per session (scramble: automatic).")
    match_minutes = models.PositiveSmallIntegerField(
        default=0, help_text="Minutes a match takes in this division (0 = the competition's setting).")

    class Meta:
        unique_together = [("competition", "level", "kind")]
        ordering = ["level", "kind"]

    def __str__(self):
        return f"{self.get_level_display()} {self.get_kind_display()}"

    def save(self, *args, **kwargs):
        if not self.join_code:
            self.join_code = generate_code()
        super().save(*args, **kwargs)

    @property
    def minutes(self):
        """How long one match in this division is booked for."""
        return self.match_minutes or self.competition.game_minutes

    @property
    def is_scramble(self):
        return self.kind == self.SCRAMBLE

    @property
    def rules(self):
        return self.RULES[self.kind]

    @property
    def level_order(self):
        return [c[0] for c in self.LEVEL_CHOICES].index(self.level)

    def allowed_gender(self):
        return {self.MENS: "M", self.WOMENS: "F"}.get(self.kind)


class Team(models.Model):
    division = models.ForeignKey(Division, on_delete=models.CASCADE, related_name="teams")
    name = models.CharField(max_length=80)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name

    @property
    def member_names(self):
        return " & ".join(p.name for p in self.players.all())


class Player(models.Model):
    GENDER_CHOICES = [("M", "Male"), ("F", "Female")]

    division = models.ForeignKey(Division, on_delete=models.CASCADE, related_name="players")
    name = models.CharField(max_length=80)
    gender = models.CharField(max_length=1, choices=GENDER_CHOICES)
    team = models.ForeignKey(Team, on_delete=models.SET_NULL, null=True, blank=True,
                             related_name="players")
    # The player account that picked this roster name (None = not joined yet). One person keeps
    # the same account across every league and tournament, which is what builds their history.
    user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                             related_name="player_entries")
    # Left (or was removed) after playing: kept for past results and stats, out of future games.
    withdrawn = models.BooleanField(default=False)
    unavailable_sessions = models.ManyToManyField("scheduling.Session", blank=True,
                                                  related_name="unavailable_players")

    class Meta:
        ordering = ["name"]
        unique_together = [("division", "name")]

    def __str__(self):
        return self.name

    @property
    def claimed(self):
        return self.user_id is not None

    @property
    def person_key(self):
        """Identifies the real person behind this roster entry across divisions: their account,
        or (if an organizer typed them in) their name. Used so one person is never booked on
        two courts at the same time."""
        return ("user", self.user_id) if self.user_id else ("name", " ".join(self.name.lower().split()))


class Profile(models.Model):
    """Every account is either a player account or an organizer account.

    They are kept separate on purpose: someone who organizes and also plays uses two accounts
    (the same email address is allowed once per account type).
    """
    PLAYER, ORGANIZER = "player", "organizer"
    ROLE_CHOICES = [(PLAYER, "Player"), (ORGANIZER, "Organizer")]

    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="profile")
    role = models.CharField(max_length=12, choices=ROLE_CHOICES, default=PLAYER)
    # Players only: needed so they can be added straight to men's / women's / mixed rosters.
    gender = models.CharField(max_length=1, choices=[("M", "Male"), ("F", "Female")], blank=True)

    def __str__(self):
        return f"{self.user.username} ({self.get_role_display()})"


def account_role(user):
    """'organizer', 'player' or None. Accounts made before player accounts existed (and ones
    created with createsuperuser) have no profile and count as organizers."""
    if not user.is_authenticated:
        return None
    if user.is_superuser:
        return Profile.ORGANIZER
    profile = Profile.objects.filter(user=user).first()
    return profile.role if profile else Profile.ORGANIZER


def is_organizer(user):
    return account_role(user) == Profile.ORGANIZER


def is_player(user):
    return account_role(user) == Profile.PLAYER


class DesignChoice(models.Model):
    """The site design an account last picked (see leagues/design.py), so it follows them to
    any device they log in on. Guests keep theirs in a cookie only."""
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="design_choice")
    design = models.CharField(max_length=1)

    def __str__(self):
        return f"{self.user.username}: {self.design}"
