"""Brute-force protection for logins and join codes (per IP address, using the cache)."""
import functools
import logging

from django.conf import settings
from django.core.cache import cache
from django.shortcuts import render

logger = logging.getLogger("security")
WINDOW_SECONDS = 15 * 60


def client_ip(request):
    return request.META.get("REMOTE_ADDR", "unknown")


def _key(kind, request):
    return f"throttle:{kind}:{client_ip(request)}"


def is_blocked(kind, request, limit):
    return cache.get(_key(kind, request), 0) >= limit


def record_failure(kind, request):
    key = _key(kind, request)
    if not cache.add(key, 1, WINDOW_SECONDS):
        try:
            cache.incr(key)
        except ValueError:
            cache.set(key, 1, WINDOW_SECONDS)
    logger.warning("Failed %s attempt from %s", kind, client_ip(request))


def reset(kind, request):
    cache.delete(_key(kind, request))


def too_many(request):
    return render(request, "429.html", status=429)


def throttle_login(view):
    """Wrap a login view: block an IP after too many wrong passwords."""
    @functools.wraps(view)
    def wrapper(request, *args, **kwargs):
        limit = settings.LOGIN_ATTEMPT_LIMIT
        if request.method == "POST" and is_blocked("login", request, limit):
            return too_many(request)
        response = view(request, *args, **kwargs)
        if request.method == "POST":
            if response.status_code == 200:   # form re-displayed = wrong credentials
                record_failure("login", request)
            elif response.status_code in (301, 302):
                reset("login", request)
        return response
    return wrapper
