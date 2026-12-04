"""Games get real times: a start minute and a duration, instead of a slot number.

Divisions can now have different match lengths, so one shared "slot" no longer works.
Existing games keep exactly the same times: start = slot × the competition's game length.
"""
from django.db import migrations, models


def slots_to_minutes(apps, schema_editor):
    Game = apps.get_model("scheduling", "Game")
    for g in Game.objects.select_related("session__competition"):
        minutes = g.session.competition.game_minutes
        g.start_minute = g.slot * minutes
        g.duration = minutes
        g.save(update_fields=["start_minute", "duration"])


class Migration(migrations.Migration):

    dependencies = [
        ('scheduling', '0004_convert_four_round_scores'),
        ('leagues', '0010_timed_matches'),
    ]

    operations = [
        migrations.AddField(
            model_name='game',
            name='duration',
            field=models.PositiveSmallIntegerField(default=30, help_text='Minutes the court is booked'),
        ),
        migrations.AddField(
            model_name='game',
            name='start_minute',
            field=models.PositiveIntegerField(default=0, help_text='Minutes after the night starts'),
        ),
        migrations.RunPython(slots_to_minutes, migrations.RunPython.noop),
        migrations.RemoveField(
            model_name='game',
            name='slot',
        ),
        migrations.AlterModelOptions(
            name='game',
            options={'ordering': ['session__number', 'start_minute', 'court']},
        ),
    ]
