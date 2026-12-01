from django.contrib import admin
from django.contrib.auth import views as auth_views
from django.urls import include, path

from leagues.security import throttle_login

admin.site.login = throttle_login(admin.site.login)

urlpatterns = [
    path("django-admin/", admin.site.urls),
    path("accounts/login/", throttle_login(auth_views.LoginView.as_view(redirect_authenticated_user=True)), name="login"),
    path("accounts/logout/", auth_views.LogoutView.as_view(), name="logout"),
    path("", include("leagues.urls")),
    path("", include("scheduling.urls")),
    path("", include("scoring.urls")),
    path("", include("tournaments.urls")),
]
