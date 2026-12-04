import io

from django.contrib.auth.models import User
from django.core.management import call_command
from django.test import TestCase

from scheduling.models import Game

from .models import Competition, Division, Player
from .testutils import player_client
from .services import import_roster


class RosterTests(TestCase):
    def test_import_roster_routes_players(self):
        comp = Competition.objects.create(name="L", owner=User.objects.create_user("o"),
                                          start_date="2026-01-01")
        added, errors = import_roster(comp, "Bill Jones, M, Beginner, Men/Mixed\n"
                                            "Anne Lee, F, int\n"
                                            "Bob, M, Advanced, Women\n"
                                            "garbage line")
        self.assertEqual(added, 3)
        self.assertEqual(len(errors), 2)  # man in women's division + bad line
        self.assertTrue(Division.objects.filter(competition=comp, level="beginner", kind="mixed").exists())
        self.assertEqual(Player.objects.get(name="Anne Lee").division.kind, "womens")

    def test_codes_are_unique(self):
        comp = Competition.objects.create(name="L", owner=User.objects.create_user("o"),
                                          start_date="2026-01-01")
        codes = {comp.spectator_code}
        for lvl, _ in Division.LEVEL_CHOICES:
            for kind, _ in Division.KIND_CHOICES:
                codes.add(Division.objects.create(competition=comp, level=lvl, kind=kind).join_code)
        self.assertEqual(len(codes), 13)


class PageSmokeTests(TestCase):
    """Every page renders for each role, using the demo data."""

    @classmethod
    def setUpTestData(cls):
        call_command("seed_demo", stdout=io.StringIO())
        Competition.objects.update(signups_open=True)  # these tests join the demo leagues

    def pages(self, comp):
        game = Game.objects.filter(session__competition=comp).first()
        pages = [f"/c/{comp.pk}/view/", f"/c/{comp.pk}/schedule/", f"/c/{comp.pk}/board/",
                 f"/c/{comp.pk}/standings/", f"/c/{comp.pk}/standings/?sort=points", f"/game/{game.pk}/"]
        if comp.has_bracket:  # a league without playoffs redirects instead
            pages.append(f"/c/{comp.pk}/bracket/")
        return pages

    def test_admin_pages(self):
        self.client.login(username="demo", password="pickleball")
        for comp in Competition.objects.all():
            div = comp.divisions.first()
            team = div.teams.first()
            urls = self.pages(comp) + [
                "/dashboard/", f"/c/{comp.pk}/", f"/c/{comp.pk}/edit/", f"/c/{comp.pk}/roster/",
                f"/c/{comp.pk}/co-admins/", f"/c/{comp.pk}/courts/", f"/c/{comp.pk}/plan/",
                f"/c/{comp.pk}/review/", f"/d/{div.pk}/", f"/qr/{div.join_code}.svg"]
            if not comp.is_tournament:
                urls.append(f"/c/{comp.pk}/playoffs/")
            if team:
                urls.append(f"/d/{div.pk}/teams/{team.pk}/")
            for url in urls:
                self.assertEqual(self.client.get(url).status_code, 200, url)

    def test_player_join_flow(self):
        div = Division.objects.get(competition__name="Thursday Night League", kind="mens")
        self.assertEqual(self.client.get("/").status_code, 200)
        # Without an account the code asks you to log in or sign up
        self.assertContains(self.client.get(f"/join/{div.join_code.lower()}/"), "Create a player account")
        # With a player account you're added under your own name
        self.client, me = player_client("pat", "Pat", "Player")
        r = self.client.get(f"/join/{div.join_code.lower()}/")
        self.assertContains(r, "added to the roster as <b>Pat Player</b>")
        before = div.players.count()
        self.client.post(f"/join/{div.join_code}/confirm/")
        player = div.players.get(user=me)
        self.assertEqual((player.name, player.gender, div.players.count()), ("Pat Player", "M", before + 1))
        # A name the organizer already typed in is matched instead of duplicated
        typed = div.players.filter(user__isnull=True).first()
        first, last = typed.name.split(" ", 1)
        other, them = player_client("sam", first, last)
        other.post(f"/join/{div.join_code}/confirm/")
        typed.refresh_from_db()
        self.assertEqual(typed.user, them)
        self.assertEqual(div.players.count(), before + 1)
        # A different account with a name that's already taken is refused
        twin, twin_user = player_client("pat2", "Pat", "Player")
        twin.post(f"/join/{div.join_code}/confirm/")
        self.assertFalse(div.players.filter(user=twin_user).exists())
        # Home page lists the league and still offers a join box
        r = self.client.get("/me/")
        self.assertContains(r, div.competition.name)
        self.assertContains(r, "Join a league or tournament")
        self.assertContains(self.client.get(f"/me/?p={player.pk}"), "Pat Player")
        for url in self.pages(div.competition):
            self.assertEqual(self.client.get(url).status_code, 200, url)
        # Admin-only pages are blocked
        self.assertNotEqual(self.client.get(f"/c/{div.competition.pk}/").status_code, 200)

    def test_spectator(self):
        comp = Competition.objects.get(name="Fall Classic")
        self.assertEqual(self.client.get(f"/c/{comp.pk}/view/").status_code, 403)
        self.client.get(f"/join/{comp.spectator_code}/")
        for url in self.pages(comp):
            self.assertEqual(self.client.get(url).status_code, 200, url)
        self.assertEqual(self.client.get(f"/c/{comp.pk}/plan/").status_code, 302)  # login redirect
