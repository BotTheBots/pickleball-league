from django.contrib.auth.models import User
from django.test import TestCase

from .models import Competition, Division, Player
from .testutils import PASSWORD, organizer_client, player_client


class DeleteAccountTests(TestCase):
    def setUp(self):
        self.org_client, self.org = organizer_client("boss")
        self.comp = Competition.objects.create(name="Kept", owner=self.org, start_date="2026-01-01")
        self.div = Division.objects.create(competition=self.comp, level="beginner", kind="mens")

    def delete(self, client, password=PASSWORD, confirm=True):
        data = {"action": "delete", "password": password}
        if confirm:
            data["confirm"] = "1"
        return client.post("/account/settings/", data)

    def test_needs_login(self):
        self.assertIn("/accounts/login/", self.client.get("/account/settings/")["Location"])

    def test_wrong_password_or_no_tick_keeps_the_account(self):
        c, user = player_client("pat")
        self.assertContains(self.delete(c, password="nope"), "That password isn")
        self.assertContains(self.delete(c, confirm=False), "Tick the box")
        self.assertTrue(User.objects.filter(pk=user.pk).exists())

    def test_player_deletion_keeps_roster_and_results(self):
        c, user = player_client("pat")
        c.post(f"/join/{self.div.join_code}/confirm/")
        entry = Player.objects.get(user=user)
        r = self.delete(c)
        self.assertRedirects(r, "/", fetch_redirect_response=False)
        self.assertFalse(User.objects.filter(pk=user.pk).exists())
        entry.refresh_from_db()
        self.assertIsNone(entry.user)                       # name stays on the roster, unlinked
        self.assertEqual(entry.name, "Pat Player")
        self.assertIn("/accounts/login/", c.get("/me/")["Location"])   # logged out

    def test_organizer_deletion_never_deletes_a_league(self):
        helper_client, helper = organizer_client("helper")
        self.comp.co_admins.add(helper)
        lonely = Competition.objects.create(name="Lonely", owner=self.org, start_date="2026-01-01")
        page = self.org_client.get("/account/settings/")
        self.assertContains(page, "Kept → ")
        self.assertContains(page, "read-only")
        self.delete(self.org_client)
        # A co-admin takes over and can keep editing
        self.comp.refresh_from_db()
        self.assertEqual(self.comp.owner, helper)
        self.assertFalse(self.comp.co_admins.filter(pk=helper.pk).exists())
        self.assertEqual(helper_client.get(f"/c/{self.comp.pk}/").status_code, 200)
        # No co-admin: the league stays, read-only, and is still viewable
        lonely.refresh_from_db()
        self.assertTrue(lonely.read_only)
        self.assertFalse(lonely.is_admin(helper))
        self.client.get(f"/join/{lonely.spectator_code}/")
        r = self.client.get(f"/c/{lonely.pk}/view/")
        self.assertContains(r, "Read-only")

    def test_superuser_cannot_be_deleted_here(self):
        admin = User.objects.create_superuser("root", "root@example.com", PASSWORD)
        self.client.login(username="root", password=PASSWORD)
        self.assertContains(self.delete(self.client), "This is the superuser account")
        self.assertTrue(User.objects.filter(pk=admin.pk).exists())
