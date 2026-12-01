from django.urls import path

from . import views

urlpatterns = [
    path("game/<int:pk>/", views.game_detail, name="game_detail"),
    path("game/<int:pk>/respond/", views.respond, name="game_respond"),
    path("game/<int:pk>/admin/", views.admin_action, name="game_admin_action"),
    path("c/<int:pk>/standings/", views.standings, name="standings"),
    path("c/<int:pk>/review/", views.review, name="review"),
]
