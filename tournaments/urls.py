from django.urls import path

from . import views

urlpatterns = [
    path("c/<int:pk>/bracket/", views.bracket, name="bracket"),
    path("c/<int:pk>/bracket/generate-all/", views.bracket_generate_all, name="bracket_generate_all"),
    path("c/<int:pk>/playoffs/", views.playoffs_setup, name="playoffs_setup"),
    path("d/<int:pk>/bracket/generate/", views.bracket_generate, name="bracket_generate"),
]
