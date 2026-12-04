from django.urls import path

from . import design, views

urlpatterns = [
    path("", views.home, name="home"),
    path("design/", design.choose, name="choose_design"),
    path("join/<str:code>/", views.join, name="join"),
    path("join/<str:code>/confirm/", views.join_confirm, name="join_confirm"),
    path("qr/<str:code>.svg", views.qr_svg, name="qr"),
    path("me/", views.player_dashboard, name="player_dashboard"),
    path("me/stats/", views.player_stats, name="player_stats"),
    path("me/leave/<int:player_id>/", views.player_leave, name="player_leave"),
    path("account/", views.account_home, name="account_home"),
    path("account/settings/", views.account, name="account"),
    path("c/<int:pk>/view/", views.overview, name="overview"),

    path("accounts/signup/", views.signup, name="signup"),
    path("dashboard/", views.dashboard, name="dashboard"),
    path("c/new/", views.competition_create, name="competition_create"),
    path("c/<int:pk>/", views.competition_detail, name="competition_detail"),
    path("c/<int:pk>/edit/", views.competition_edit, name="competition_edit"),
    path("c/<int:pk>/delete/", views.competition_delete, name="competition_delete"),
    path("c/<int:pk>/divisions/", views.add_divisions, name="add_divisions"),
    path("c/<int:pk>/roster/", views.roster, name="roster"),
    path("c/<int:pk>/co-admins/", views.co_admins, name="co_admins"),
    path("c/<int:pk>/courts/", views.courts, name="courts"),
    path("c/<int:pk>/signups/close/", views.signups_close, name="signups_close"),
    path("c/<int:pk>/signups/open/", views.signups_open, name="signups_open"),
    path("d/<int:pk>/", views.division_detail, name="division_detail"),
    path("d/<int:pk>/delete/", views.division_delete, name="division_delete"),
    path("d/<int:pk>/teams/generate/", views.teams_generate, name="teams_generate"),
    path("d/<int:pk>/teams/new/", views.team_make, name="team_make"),
    path("d/<int:pk>/teams/swap/", views.team_swap, name="team_swap"),
    path("d/<int:pk>/teams/<int:team_id>/", views.team_edit, name="team_edit"),
    path("d/<int:pk>/availability/", views.availability, name="availability"),
    path("d/<int:pk>/players/<int:player_id>/delete/", views.player_delete, name="player_delete"),
    path("d/<int:pk>/players/<int:player_id>/reinstate/", views.player_reinstate, name="player_reinstate"),
]
