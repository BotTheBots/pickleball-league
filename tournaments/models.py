from django.db import models

from leagues.models import Division, Team
from scheduling.models import Game


class BracketMatch(models.Model):
    """One slot in a single-elimination bracket. round_no 1 = first round."""
    division = models.ForeignKey(Division, on_delete=models.CASCADE, related_name="bracket")
    round_no = models.PositiveSmallIntegerField()
    position = models.PositiveSmallIntegerField()
    team_a = models.ForeignKey(Team, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    team_b = models.ForeignKey(Team, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    seed_a = models.PositiveSmallIntegerField(null=True, blank=True)
    seed_b = models.PositiveSmallIntegerField(null=True, blank=True)
    winner = models.ForeignKey(Team, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    game = models.OneToOneField(Game, null=True, blank=True, on_delete=models.SET_NULL,
                                related_name="bracket_match")
    is_bye = models.BooleanField(default=False)

    class Meta:
        ordering = ["round_no", "position"]
        unique_together = [("division", "round_no", "position")]

    def round_name(self, total_rounds):
        left = total_rounds - self.round_no
        return {0: "Final", 1: "Semifinals", 2: "Quarterfinals"}.get(left, f"Round {self.round_no}")
