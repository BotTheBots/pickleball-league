from django.conf import settings
from django.db import models

from leagues.models import Player
from scheduling.models import Game


class ScoreReport(models.Model):
    """A score submitted by a player (needs opponent confirmation) or by an admin (final)."""
    PENDING, CONFIRMED, DISPUTED, SUPERSEDED = "pending", "confirmed", "disputed", "superseded"
    STATUS_CHOICES = [(PENDING, "Pending"), (CONFIRMED, "Confirmed"),
                      (DISPUTED, "Disputed"), (SUPERSEDED, "Superseded")]

    game = models.ForeignKey(Game, on_delete=models.CASCADE, related_name="reports")
    scores = models.JSONField()
    submitted_by_player = models.ForeignKey(Player, null=True, blank=True, on_delete=models.SET_NULL,
                                            related_name="+")
    submitted_by_admin = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True,
                                           on_delete=models.SET_NULL, related_name="+")
    submitter_side = models.CharField(max_length=1, blank=True)
    responded_by = models.ForeignKey(Player, null=True, blank=True, on_delete=models.SET_NULL,
                                     related_name="+")
    dispute_note = models.CharField(max_length=200, blank=True)
    status = models.CharField(max_length=12, choices=STATUS_CHOICES, default=PENDING)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    @property
    def submitter_name(self):
        if self.submitted_by_admin:
            u = self.submitted_by_admin
            return f"{u.get_full_name() or u.username} (admin)"
        return self.submitted_by_player.name if self.submitted_by_player else "?"
