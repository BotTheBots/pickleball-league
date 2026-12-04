import datetime

from django.db import models

from leagues.models import Competition, Division, Player, Team


class Session(models.Model):
    """One league night (one per week)."""
    competition = models.ForeignKey(Competition, on_delete=models.CASCADE, related_name="sessions")
    number = models.PositiveSmallIntegerField()
    date = models.DateField()
    is_playoff = models.BooleanField(default=False, help_text="Extra night for the playoff bracket")

    class Meta:
        ordering = ["number"]
        unique_together = [("competition", "number")]

    def __str__(self):
        if self.is_playoff:
            return f"Playoffs · {self.date:%a %b %d}"
        return f"Week {self.number} · {self.date:%a %b %d}"

    @property
    def short_label(self):
        return "Playoffs" if self.is_playoff else f"Wk {self.number}"

    def time_at(self, minute):
        """Clock time `minute` minutes after the night starts."""
        start = datetime.datetime.combine(self.date, self.competition.start_time)
        return (start + datetime.timedelta(minutes=minute)).time()


class Game(models.Model):
    ROUND_ROBIN, BRACKET = "rr", "bracket"
    STAGE_CHOICES = [(ROUND_ROBIN, "Round robin"), (BRACKET, "Bracket")]

    SCHEDULED, PENDING, DISPUTED, FINAL = "scheduled", "pending", "disputed", "final"
    STATUS_CHOICES = [(SCHEDULED, "Scheduled"), (PENDING, "Awaiting confirmation"),
                      (DISPUTED, "Disputed"), (FINAL, "Final")]

    division = models.ForeignKey(Division, on_delete=models.CASCADE, related_name="games")
    session = models.ForeignKey(Session, on_delete=models.CASCADE, related_name="games")
    # When the match starts (minutes after the night's start time) and how long it is booked for.
    # Divisions can have different match lengths, so these are real minutes, not slot numbers.
    start_minute = models.PositiveIntegerField(default=0, help_text="Minutes after the night starts")
    duration = models.PositiveSmallIntegerField(default=30, help_text="Minutes the court is booked")
    court = models.PositiveSmallIntegerField()
    stage = models.CharField(max_length=10, choices=STAGE_CHOICES, default=ROUND_ROBIN)

    # Fixed-team divisions fill team_a/team_b. Every game also stores the four players,
    # which is how scramble games (new partners each game) are represented.
    team_a = models.ForeignKey(Team, null=True, blank=True, on_delete=models.CASCADE, related_name="+")
    team_b = models.ForeignKey(Team, null=True, blank=True, on_delete=models.CASCADE, related_name="+")
    a1 = models.ForeignKey(Player, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    a2 = models.ForeignKey(Player, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    b1 = models.ForeignKey(Player, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    b2 = models.ForeignKey(Player, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")

    # A match is best 2 of 3 games (rounds_count=3) or a single game (rounds_count=1).
    # Men's/women's/mixed round robin: 3. Scramble: 1. Brackets: the competition's setting.
    rounds_count = models.PositiveSmallIntegerField(default=3, help_text="Games in the match: 1 or 3 (best 2 of 3)")
    scores = models.JSONField(default=list, blank=True, help_text="[[a, b], ...] one pair per game played")
    status = models.CharField(max_length=12, choices=STATUS_CHOICES, default=SCHEDULED)

    class Meta:
        ordering = ["session__number", "start_minute", "court"]

    def __str__(self):
        return f"{self.side_label('A')} vs {self.side_label('B')}"

    # ---- helpers -------------------------------------------------------
    def side_players(self, side):
        ps = [self.a1, self.a2] if side == "A" else [self.b1, self.b2]
        return [p for p in ps if p]

    def side_label(self, side):
        team = self.team_a if side == "A" else self.team_b
        names = " & ".join(p.name for p in self.side_players(side))
        if team:
            return team.name
        return names or "TBD"

    def side_names(self, side):
        return " & ".join(p.name for p in self.side_players(side))

    def side_of(self, player):
        if player.pk in (self.a1_id, self.a2_id):
            return "A"
        if player.pk in (self.b1_id, self.b2_id):
            return "B"
        return None

    @property
    def end_minute(self):
        return self.start_minute + self.duration

    @property
    def start_time(self):
        return self.session.time_at(self.start_minute)

    @property
    def end_time(self):
        return self.session.time_at(self.end_minute)

    def needs_sub(self, side=None):
        """A team game where a player withdrew and no substitute has been added yet."""
        if self.status != self.SCHEDULED or not (self.team_a_id or self.team_b_id):
            return False
        sides = [side] if side else ["A", "B"]
        return any(len(self.side_players(s)) < 2 for s in sides)

    @property
    def needs_sub_any(self):
        return self.needs_sub()

    @property
    def is_best_of_three(self):
        return self.rounds_count == 3

    @property
    def format_label(self):
        return "Best 2 of 3" if self.is_best_of_three else "Single game"

    @property
    def games_won(self):
        a = sum(1 for x, y in self.scores if x > y)
        b = sum(1 for x, y in self.scores if y > x)
        return a, b

    @property
    def points(self):
        return sum(x for x, _ in self.scores), sum(y for _, y in self.scores)

    @property
    def winner_side(self):
        """Side that won more games (best 2 of 3), or won the single game."""
        if self.status != self.FINAL or not self.scores:
            return None
        a, b = self.games_won
        if a == b:  # only possible with bad data
            a, b = self.points
        return "A" if a > b else "B" if b > a else None

    @property
    def score_summary(self):
        return "  ".join(f"{x}-{y}" for x, y in self.scores)
