from django.urls import path

from . import views

urlpatterns = [
    path("c/<int:pk>/bracket/", views.bracket, name="bracket"),
    path("d/<int:pk>/bracket/generate/", views.bracket_generate, name="bracket_generate"),
]
