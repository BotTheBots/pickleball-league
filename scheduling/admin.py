from django.contrib import admin

from .models import Game, Session

admin.site.register(Session)


@admin.register(Game)
class GameAdmin(admin.ModelAdmin):
    list_display = ["__str__", "division", "session", "start_minute", "duration", "court", "stage", "status"]
    list_filter = ["session__competition", "division", "status", "stage"]
