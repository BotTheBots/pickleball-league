from django.contrib import admin

from .models import Competition, Division, Player, Profile, Team


@admin.register(Competition)
class CompetitionAdmin(admin.ModelAdmin):
    list_display = ["name", "kind", "start_date", "weeks", "owner", "spectator_code"]


@admin.register(Division)
class DivisionAdmin(admin.ModelAdmin):
    list_display = ["__str__", "competition", "join_code", "court_cap"]
    list_filter = ["competition", "level", "kind"]


admin.site.register(Team)


@admin.register(Player)
class PlayerAdmin(admin.ModelAdmin):
    list_display = ["name", "gender", "division", "team", "user"]
    list_filter = ["division__competition"]


@admin.register(Profile)
class ProfileAdmin(admin.ModelAdmin):
    list_display = ["user", "role"]
    list_filter = ["role"]
