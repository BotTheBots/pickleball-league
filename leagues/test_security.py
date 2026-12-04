import io
import re

from django.contrib.auth.models import User
from django.core.cache import cache
from django.core.management import call_command
from django.test import TestCase, override_settings

from scheduling.models import Game

from .models import Competition, Division
from .testutils import organizer_client, player_client


class SecurityTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("seed_demo", stdout=io.StringIO())
        cls.comp = Competition.objects.get(name="Thursday Night League")
        cls.div = cls.comp.divisions.get(kind="mens")
        cls.outsider = User.objects.create_user("outsider", password="Secret-pass-123")

    def setUp(self):
        cache.clear()

    def admin_urls(self):
        c, d = self.comp, self.div
        game = Game.objects.filter(session__competition=c).first()
        team = d.teams.first()
        player = d.players.first()
        gets = [f"/c/{c.pk}/", f"/c/{c.pk}/edit/", f"/c/{c.pk}/roster/", f"/c/{c.pk}/co-admins/",
                f"/c/{c.pk}/courts/", f"/c/{c.pk}/plan/", f"/c/{c.pk}/review/", f"/d/{d.pk}/",
                f"/d/{d.pk}/teams/{team.pk}/", f"/qr/{d.join_code}.svg"]
        posts = [f"/c/{c.pk}/delete/", f"/c/{c.pk}/divisions/", f"/d/{d.pk}/delete/",
                 f"/d/{d.pk}/teams/generate/", f"/d/{d.pk}/availability/",
                 f"/d/{d.pk}/players/{player.pk}/delete/", f"/d/{d.pk}/players/{player.pk}/release/",
                 f"/d/{d.pk}/bracket/generate/", f"/game/{game.pk}/admin/"]
        return gets, posts

    def test_anonymous_redirected_to_login(self):
        gets, posts = self.admin_urls()
        for url in gets + ["/dashboard/", "/c/new/"]:
            r = self.client.get(url)
            self.assertEqual(r.status_code, 302, url)
            self.assertIn("/accounts/login/", r["Location"])
        for url in posts:
            self.assertEqual(self.client.post(url).status_code, 302, url)
        self.assertTrue(Competition.objects.filter(pk=self.comp.pk).exists())

    def test_other_organizer_cannot_touch_league(self):
        self.client.login(username="outsider", password="Secret-pass-123")
        gets, posts = self.admin_urls()
        for url in gets:
            self.assertIn(self.client.get(url).status_code, (403, 404), url)
        for url in posts:
            self.assertIn(self.client.post(url).status_code, (403, 404), url)
        self.assertTrue(Division.objects.filter(pk=self.div.pk).exists())
        # Viewer pages are also closed without a code
        self.assertEqual(self.client.get(f"/c/{self.comp.pk}/standings/").status_code, 403)

    def test_error_pages_do_not_leak_code(self):
        r = self.client.get("/dashboard/admin")
        self.assertEqual(r.status_code, 404)
        self.assertContains(r, "Page not found", status_code=404)
        for leak in ("URLconf", "urlpatterns", "Traceback", "settings.py", "DEBUG"):
            self.assertNotContains(r, leak, status_code=404)
        r = self.client.get(f"/c/{self.comp.pk}/view/")
        self.assertContains(r, "join code", status_code=403)

    def test_security_headers_and_no_inline_script(self):
        self.client.get(f"/join/{self.comp.spectator_code}/")
        r = self.client.get(f"/c/{self.comp.pk}/view/")
        self.assertIn("script-src 'self'", r["Content-Security-Policy"])
        self.assertEqual(r["X-Frame-Options"], "DENY")
        self.assertEqual(r["X-Content-Type-Options"], "nosniff")
        html = r.content.decode()
        self.assertNotRegex(html, r"\son(click|submit|load)=")
        self.assertIsNone(re.search(r"<script(?![^>]*\ssrc=)[^>]*>", html), "inline <script> found")

    def test_released_name_is_unlinked_from_the_account(self):
        phone, me = player_client("pat")
        phone.post(f"/join/{self.div.join_code}/confirm/")
        player = self.div.players.get(user=me)
        self.assertContains(phone.get("/me/"), self.comp.name)
        self.client.login(username="demo", password="pickleball")
        self.client.post(f"/d/{self.div.pk}/players/{player.pk}/release/")
        self.assertContains(phone.get("/me/"), "haven't joined a league yet")
        self.assertEqual(phone.get(f"/c/{self.comp.pk}/schedule/").status_code, 403)

    def test_one_roster_spot_per_account_per_division(self):
        c, me = player_client("pat")
        c.post(f"/join/{self.div.join_code}/confirm/")
        c.post(f"/join/{self.div.join_code}/confirm/")
        self.assertEqual(self.div.players.filter(user=me).count(), 1)

    def test_joining_needs_a_player_account(self):
        before = self.div.players.count()
        r = self.client.post(f"/join/{self.div.join_code}/confirm/")                 # anonymous
        self.assertIn("/accounts/login/", r["Location"])
        org, _ = organizer_client("boss")
        org.post(f"/join/{self.div.join_code}/confirm/")                             # organizer account
        self.assertContains(org.get(f"/join/{self.div.join_code}/"), "organizer")
        self.assertEqual(self.div.players.count(), before)

    def test_wrong_gender_cannot_join(self):
        c, me = player_client("pam", "Pam", "Smith", gender="F")
        self.assertContains(c.get(f"/join/{self.div.join_code}/"), "can't join")     # men's division
        c.post(f"/join/{self.div.join_code}/confirm/")
        self.assertFalse(self.div.players.filter(user=me).exists())

    def test_player_accounts_cannot_use_organizer_pages(self):
        c, _ = player_client("pat")
        self.assertRedirects(c.get("/dashboard/"), "/me/", fetch_redirect_response=False)
        self.assertRedirects(c.get("/c/new/"), "/me/", fetch_redirect_response=False)
        self.assertIn(c.get(f"/c/{self.comp.pk}/").status_code, (403, 404))

    def test_stats_page_is_private(self):
        self.assertEqual(self.client.get("/me/stats/").status_code, 302)        # login required
        org, _ = organizer_client("boss")
        self.assertRedirects(org.get("/me/stats/"), "/dashboard/", fetch_redirect_response=False)

    @override_settings(JOIN_CODE_ATTEMPT_LIMIT=5)
    def test_join_code_guessing_is_throttled(self):
        for i in range(5):
            self.client.get(f"/join/WRONG{i}/")
        self.assertEqual(self.client.get(f"/join/{self.div.join_code}/").status_code, 429)

    @override_settings(LOGIN_ATTEMPT_LIMIT=3)
    def test_login_guessing_is_throttled(self):
        for _ in range(3):
            self.client.post("/accounts/login/", {"username": "demo", "password": "nope"})
        r = self.client.post("/accounts/login/", {"username": "demo", "password": "pickleball"})
        self.assertEqual(r.status_code, 429)
        r = self.client.post("/django-admin/login/", {"username": "demo", "password": "x"})
        self.assertEqual(r.status_code, 429)

    def test_spectator_cannot_score(self):
        self.client.get(f"/join/{self.comp.spectator_code}/")
        game = Game.objects.filter(session__competition=self.comp, status=Game.SCHEDULED).first()
        self.client.post(f"/game/{game.pk}/", {"submit": "1", "game_1_a": 11, "game_1_b": 0,
                                               "game_2_a": 11, "game_2_b": 0})
        self.client.post(f"/game/{game.pk}/respond/", {"action": "confirm"})
        game.refresh_from_db()
        self.assertEqual(game.status, Game.SCHEDULED)


class SignupTests(TestCase):
    def signup(self, **over):
        data = {"account_type": "organizer", "first_name": "Jane", "last_name": "Doe", "email": "Jane@Example.com",
                "username": "jane", "password1": "Sturdy-pass-981", "password2": "Sturdy-pass-981"}
        data.update(over)
        return self.client.post("/accounts/signup/", data)

    def test_signup_requires_name_and_email(self):
        for missing in ("first_name", "last_name", "email"):
            self.signup(**{missing: ""})
        self.assertFalse(User.objects.exists())
        self.signup(email="not-an-email")
        self.assertFalse(User.objects.exists())

    def test_signup_saves_name_and_email_and_shows_display_name(self):
        r = self.signup()
        self.assertEqual(r.status_code, 302)
        u = User.objects.get(username="jane")
        self.assertEqual((u.first_name, u.last_name, u.email), ("Jane", "Doe", "jane@example.com"))
        self.assertContains(self.client.get("/dashboard/"), "Jane Doe")

    def test_email_must_be_unique(self):
        self.signup()
        self.client.logout()
        self.signup(username="jane2", email="JANE@example.com")
        self.assertEqual(User.objects.count(), 1)

    def test_add_co_admin_by_email(self):
        self.signup()
        owner = User.objects.get(username="jane")
        other = User.objects.create_user("bob", email="bob@example.com", first_name="Bob", last_name="Ray")
        comp = Competition.objects.create(name="L", owner=owner, start_date="2026-01-01")
        self.client.post(f"/c/{comp.pk}/co-admins/", {"username": "BOB@example.com"})
        self.assertTrue(comp.co_admins.filter(pk=other.pk).exists())
        self.assertContains(self.client.get(f"/c/{comp.pk}/co-admins/"), "Bob Ray")


class AccountTypeTests(TestCase):
    def signup(self, client, **over):
        data = {"account_type": "player", "gender": "M", "first_name": "Bill", "last_name": "Jones", "email": "bill@example.com",
                "username": "bill", "password1": "Sturdy-pass-981", "password2": "Sturdy-pass-981"}
        data.update(over)
        return client.post("/accounts/signup/", data)

    def test_player_signup_returns_to_join_code(self):
        from leagues.models import Profile
        r = self.signup(self.client, next="/join/ABC123/")
        self.assertRedirects(r, "/join/ABC123/", fetch_redirect_response=False)
        self.assertEqual(User.objects.get(username="bill").profile.role, Profile.PLAYER)

    def test_same_email_allowed_once_per_account_type(self):
        self.signup(self.client)
        self.signup(self.client_class(), username="bill2")                       # second player: no
        self.signup(self.client_class(), username="bill_org", account_type="organizer")  # organizer: yes
        self.assertEqual(sorted(User.objects.values_list("username", flat=True)), ["bill", "bill_org"])

    def test_signup_next_cannot_leave_the_site(self):
        r = self.signup(self.client, next="https://evil.example/")
        self.assertRedirects(r, "/me/", fetch_redirect_response=False)

    def test_players_must_give_gender_organizers_need_not(self):
        self.signup(self.client, gender="")
        self.assertFalse(User.objects.filter(username="bill").exists())
        self.signup(self.client_class(), username="boss", account_type="organizer", gender="")
        self.assertTrue(User.objects.filter(username="boss").exists())

    def test_logged_in_people_skip_the_public_home_page(self):
        p, _ = player_client("pat")
        self.assertRedirects(p.get("/"), "/me/", fetch_redirect_response=False)
        o, _ = organizer_client("boss")
        self.assertRedirects(o.get("/"), "/dashboard/", fetch_redirect_response=False)
        home = self.client.get("/")
        self.assertContains(home, "Join your league")
        self.assertNotContains(home, "Automatic schedules")

    def test_login_lands_on_the_right_page(self):
        self.signup(self.client)
        self.client.logout()
        r = self.client.post("/accounts/login/", {"username": "bill", "password": "Sturdy-pass-981"})
        self.assertRedirects(r, "/account/", fetch_redirect_response=False)
        self.assertRedirects(self.client.get("/account/"), "/me/", fetch_redirect_response=False)
