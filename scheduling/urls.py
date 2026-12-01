from django.urls import path

from . import views

urlpatterns = [
    path("c/<int:pk>/plan/", views.plan, name="plan"),
    path("c/<int:pk>/schedule/", views.schedule, name="schedule"),
    path("c/<int:pk>/board/", views.board, name="board"),
]
