"""Helpers shared by the tests."""
from django.contrib.auth.models import User
from django.test import Client

from .models import Profile

PASSWORD = "Court-Time-2468"


def player_client(username, first="Pat", last="Player", gender="M"):
    """A test browser logged in with a brand-new *player* account."""
    user = User.objects.create_user(username, email=f"{username}@example.com", password=PASSWORD,
                                    first_name=first, last_name=last)
    Profile.objects.create(user=user, role=Profile.PLAYER, gender=gender)
    c = Client()
    c.login(username=username, password=PASSWORD)
    return c, user


def organizer_client(username):
    user = User.objects.create_user(username, email=f"{username}@example.com", password=PASSWORD)
    Profile.objects.create(user=user, role=Profile.ORGANIZER)
    c = Client()
    c.login(username=username, password=PASSWORD)
    return c, user
