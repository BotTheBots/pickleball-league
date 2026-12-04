from django.test import TestCase

from .design import COOKIE
from .testutils import organizer_client, player_client


class DesignPickerTests(TestCase):
    def test_default_is_design_a(self):
        r = self.client.get("/")
        self.assertContains(r, 'data-design="a"')
        self.assertContains(r, "css/design-a.css")

    def test_choosing_a_design_sets_a_cookie_and_returns_to_the_page(self):
        r = self.client.post("/design/", {"design": "b", "next": "/accounts/login/"})
        self.assertRedirects(r, "/accounts/login/", fetch_redirect_response=False)
        self.assertEqual(r.cookies[COOKIE].value, "b")
        self.assertContains(self.client.get("/"), 'data-design="b"')

    def test_unknown_design_and_outside_redirect_are_ignored(self):
        r = self.client.post("/design/", {"design": "zzz", "next": "https://evil.example/"})
        self.assertEqual(r["Location"], "/")
        self.assertNotIn(COOKIE, r.cookies)
        self.client.cookies[COOKIE] = "zzz"
        self.assertContains(self.client.get("/"), 'data-design="a"')

    def test_get_is_not_allowed(self):
        self.assertEqual(self.client.get("/design/?design=b").status_code, 405)

    def test_every_design_renders_the_main_pages(self):
        player, _ = player_client("pat")
        organizer, _ = organizer_client("boss")
        for key in "abc":
            for c in (self.client, player, organizer):
                c.cookies[COOKIE] = key
            self.assertContains(self.client.get("/"), f'data-design="{key}"')
            for url in ("/me/", "/me/stats/", "/account/settings/"):
                self.assertContains(player.get(url), f'data-design="{key}"')
            for url in ("/dashboard/", "/account/settings/"):
                self.assertContains(organizer.get(url), f'data-design="{key}"')


class SavedDesignTests(TestCase):
    def test_signed_in_choice_is_saved_and_comes_back_after_logging_in_again(self):
        player, user = player_client("sam")
        player.post("/design/", {"design": "c", "next": "/me/"})
        from .models import DesignChoice
        self.assertEqual(DesignChoice.objects.get(user=user).design, "c")
        # A fresh browser (no cookie) gets the saved design as soon as they log in.
        from django.test import Client
        from .testutils import PASSWORD
        fresh = Client()
        self.assertContains(fresh.get("/"), 'data-design="a"')
        fresh.login(username="sam", password=PASSWORD)
        self.assertContains(fresh.get("/me/"), 'data-design="c"')
        # The saved choice beats whatever this browser's cookie says.
        fresh.cookies[COOKIE] = "b"
        self.assertContains(fresh.get("/me/"), 'data-design="c"')

    def test_guest_choice_is_not_saved_to_any_account(self):
        from .models import DesignChoice
        self.client.post("/design/", {"design": "b"})
        self.assertFalse(DesignChoice.objects.exists())

    def test_names_have_no_letters(self):
        r = self.client.get("/")
        for name in ("Pocket App", "Sports News", "Timeline"):
            self.assertContains(r, name)
        self.assertNotContains(r, "A · ")
