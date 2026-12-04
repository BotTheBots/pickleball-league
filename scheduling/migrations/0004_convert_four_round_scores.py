"""Convert games saved under the old "4 rounds per game" rule to the new match formats.

* Scramble games become a single game: the first recorded game is kept.
* Men's / women's / mixed round-robin games become best 2 of 3: games are kept in order
  until one side has won two of them.
Bracket games already used 1 or 3 and are left alone.
"""
from django.db import migrations


def best_of_three(scores):
    kept, a, b = [], 0, 0
    for x, y in scores:
        if a == 2 or b == 2:
            break
        kept.append([x, y])
        a, b = a + (x > y), b + (y > x)
    return kept if max(a, b) == 2 else []


def convert(apps, schema_editor):
    Game = apps.get_model("scheduling", "Game")
    for g in Game.objects.filter(rounds_count=4).select_related("division"):
        if g.division.kind == "scramble":
            g.rounds_count, g.scores = 1, g.scores[:1]
        else:
            g.rounds_count, g.scores = 3, best_of_three(g.scores)
        if not g.scores and g.status != "scheduled":
            g.status = "scheduled"  # nothing valid left to keep
        g.save(update_fields=["rounds_count", "scores", "status"])


class Migration(migrations.Migration):
    dependencies = [
        ("scheduling", "0003_match_format"),
        ("leagues", "0005_playoffs"),
    ]

    operations = [migrations.RunPython(convert, migrations.RunPython.noop)]
