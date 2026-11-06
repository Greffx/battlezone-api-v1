"""
@module e2e.test_achievements_e2e

End-to-end of the achievements, the yearly Champion award and the public profile of a player:
the real app, the real database, no mocks of the SQL. Skips when there is no Postgres.

The counting is tested on players made for the suite (email `bp68-e2e-...`), with tournaments
written straight through SQL, so each metric has a number that nothing else in the database can
change. The closing of a tournament by the API is tested on the seeded players, and whatever it
hands out is taken back afterwards.
"""

import json
import unittest
from datetime import datetime
from itertools import count
from unittest.mock import patch

from application.domain.enums.card_game import CardGame
from application.domain.models.card import Card
from application.services.achievements_service import AchievementsService
from application.services.annual_awards_service import AnnualAwardsService
from infrastructure.clients.digimon_client import DigimonClient
from infrastructure.repositories.achievement_rules_repository import AchievementRulesRepository
from jobs import grant_annual_award
from tests.e2e.e2e_support import (
    E2ETestCase,
    active_company_id,
    auth_header,
    database_available,
    put_under_way,
    purge_tournament,
    restore_cosmetics,
    seed_active_registrations,
    snapshot_cosmetics,
)
from utils.exceptions.common_exceptions import ConflictException
from utils.sql_db_utils import DbUtils

HAS_DATABASE = database_available()

# A year no real tournament is in, so the ranking of it holds the fixtures and nothing else.
AWARD_YEAR = 2088
EMAIL = "bp68-e2e-{n}@example.com"
_NUMBERS = count(1)


class _Fixtures:
    """Players, tournaments and registrations written through SQL, and the way to remove them."""

    def __init__(self, company_id: int):
        self.company_id = company_id
        self.user_ids: list[int] = []
        self.player_ids: list[int] = []
        self.tournament_ids: list[int] = []

    def _run(self, sql: str, params: dict, *, fetch: bool = False):
        """Run one statement on its own connection, committed."""
        connection = DbUtils.connect()

        try:
            with connection.cursor() as cur:
                cur.execute(sql, params)
                row = cur.fetchone() if fetch else None
                connection.commit()

                return row
        finally:
            connection.close()

    def player(self) -> int:
        """A new user with a player profile; returns the player id."""
        number = next(_NUMBERS)
        email = EMAIL.format(n=f"{datetime.now():%H%M%S%f}-{number}")
        user = self._run(
            "INSERT INTO users (name, email, phone, password) "
            "VALUES (%(name)s, %(email)s, '51999990000', 'x') RETURNING id",
            {"name": f"BP68 e2e {number}", "email": email},
            fetch=True,
        )
        self.user_ids.append(user["id"])
        player = self._run(
            "INSERT INTO player (user_id, name, email) "
            "VALUES (%(user)s, %(name)s, %(email)s) RETURNING id",
            {"user": user["id"], "name": f"BP68 e2e {number}", "email": email},
            fetch=True,
        )
        self.player_ids.append(player["id"])

        return player["id"]

    def email_of(self, player_id: int) -> str:
        """The account email of a fixture player."""
        return self._run(
            "SELECT u.email FROM users u JOIN player p ON p.user_id = u.id WHERE p.id = %(id)s",
            {"id": player_id},
            fetch=True,
        )["email"]

    def tournament(
        self, *, game="magic", category="cup", status="finished", starts_at="2088-06-01 12:00"
    ) -> int:
        """A tournament of the seeded store; returns its id."""
        row = self._run(
            """
            INSERT INTO tournament (
                name, category, max_players, starts_at, ends_at, company_id, game, structure,
                registration_closes_at, status, card_format
            )
            VALUES (
                'BP68 e2e', %(category)s, 8, %(starts)s::timestamp,
                %(starts)s::timestamp + INTERVAL '5 hours', %(company)s, %(game)s, 'swiss',
                %(starts)s::timestamp - INTERVAL '1 day', %(status)s, %(format)s
            )
            RETURNING id
            """,
            {
                "category": category,
                "starts": starts_at,
                "company": self.company_id,
                "game": game,
                "status": status,
                "format": f"{game}_standard",
            },
            fetch=True,
        )
        self.tournament_ids.append(row["id"])

        return row["id"]

    def register(self, player_id, tournament_id, *, placement=None, points=0, status="confirmed"):
        """A registration, with the placement it ended in."""
        self._run(
            """
            INSERT INTO registration (player_id, tournament_id, status, placement, points_awarded)
            VALUES (%(player)s, %(tournament)s, %(status)s, %(placement)s, %(points)s)
            """,
            {
                "player": player_id,
                "tournament": tournament_id,
                "status": status,
                "placement": placement,
                "points": points,
            },
        )

    def won(self, player_id, times, *, game="magic", **tournament) -> None:
        """`times` finished tournaments of a game that the player won."""
        for _ in range(times):
            self.register(
                player_id, self.tournament(game=game, **tournament), placement=1, points=100
            )

    def owned_slugs(self, player_id: int) -> set[str]:
        """The slugs of the items a fixture player owns."""
        connection = DbUtils.connect()

        try:
            with connection.cursor() as cur:
                cur.execute(
                    """
                    SELECT i.slug
                    FROM player_item pi JOIN customization_item i ON i.id = pi.item_id
                    WHERE pi.player_id = %(id)s
                    """,
                    {"id": player_id},
                )

                return {row["slug"] for row in cur.fetchall()}
        finally:
            connection.close()

    def cleanup(self) -> None:
        """Delete everything the suite wrote, notifications and possessions included."""
        connection = DbUtils.connect()

        try:
            with connection.cursor() as cur:
                params = {"users": self.user_ids, "players": self.player_ids}
                cur.execute("DELETE FROM notification WHERE user_id = ANY(%(users)s)", params)
                cur.execute(
                    "DELETE FROM player_customization WHERE player_id = ANY(%(players)s)", params
                )
                cur.execute("DELETE FROM saved_decklist WHERE player_id = ANY(%(players)s)", params)
                cur.execute("DELETE FROM player_item WHERE player_id = ANY(%(players)s)", params)
                connection.commit()
                for tournament_id in self.tournament_ids:
                    purge_tournament(tournament_id, connection=connection)
                cur.execute("DELETE FROM registration WHERE player_id = ANY(%(players)s)", params)
                cur.execute("DELETE FROM player WHERE id = ANY(%(players)s)", params)
                cur.execute("DELETE FROM users WHERE id = ANY(%(users)s)", params)
                connection.commit()
        finally:
            connection.close()


class _FixtureCase(unittest.TestCase):
    """A test with fixtures and a fresh service on a connection of its own."""

    def setUp(self):
        company_id = active_company_id()
        if company_id is None:
            raise unittest.SkipTest("the seeded organizer has no active company")

        self.fx = _Fixtures(company_id)
        # Cleanups run last in, first out: the fixtures go before the sweep of what is left.
        self.addCleanup(restore_cosmetics, snapshot_cosmetics())
        self.addCleanup(self.fx.cleanup)


@unittest.skipUnless(HAS_DATABASE, "needs a live database")
class TestMetricsE2E(_FixtureCase):
    """Each metric counts what it says and nothing else"""

    def setUp(self):
        super().setUp()
        self.repo = AchievementRulesRepository()
        self.addCleanup(self.repo._conn.close)  # pylint: disable=protected-access

    def _current(self, player_id) -> dict:
        """The raw count behind each rule, by item slug."""
        return {p.slug: p.current for p in self.repo.list_progress(player_id)}

    def test_each_metric_counts_only_finished_tournaments_really_played(self):
        """4 played (one lost, one podium only), 3 won in 2 games, 1 regional; a tournament
        under way and a cancelled seat count for nothing"""
        player = self.fx.player()
        self.fx.won(player, 2, game="magic")
        self.fx.won(player, 1, game="pokemon", category="regional")
        self.fx.register(player, self.fx.tournament(game="yugioh"), placement=3, points=40)
        self.fx.register(player, self.fx.tournament(game="magic", status="started"), placement=1)
        self.fx.register(
            player, self.fx.tournament(game="magic"), placement=1, status="cancelled"
        )
        self.fx.register(player, self.fx.tournament(game="lorcana", status="draft"))

        current = self._current(player)

        self.assertEqual(current["title-estreante"], 4)
        self.assertEqual(current["title-campeao"], 3)
        self.assertEqual(current["frame-podio"], 4)
        self.assertEqual(current["cosmic-frame-mythic"], 2)
        # The Dracônica border is sold now: a regional win is no rule of any item.
        self.assertNotIn("draconic-border-mythic", current)
        self.assertEqual(current["arcano-emblem"], 2)
        self.assertEqual(current["trilha-emblem"], 1)
        self.assertEqual(current["farao-emblem"], 0)

    def test_grant_gives_what_was_reached_and_a_second_run_gives_nothing(self):
        """Estreante and Campeão; not the podium frame (4 of 10), and not the Dracônica border,
        which a regional win no longer gives"""
        player = self.fx.player()
        self.fx.won(player, 2, game="magic")
        self.fx.won(player, 1, game="pokemon", category="regional")
        self.fx.register(player, self.fx.tournament(game="yugioh"), placement=3, points=40)

        first = self.repo.grant([player])

        self.assertEqual(
            {item.slug for item in first},
            {"title-estreante", "title-campeao"},
        )
        self.assertEqual(self.fx.owned_slugs(player), {item.slug for item in first})
        self.assertEqual(self.repo.grant([player]), [])
        self.assertTrue(all(item.user_id for item in first))

    def test_wins_of_other_games_never_count_toward_the_emblem_of_one(self):
        """4 wins at Magic and 4 at Pokémon give no emblem; the 5th at Magic gives the
        Grimório and not the Selo"""
        player = self.fx.player()
        self.fx.won(player, 4, game="magic")
        self.fx.won(player, 4, game="pokemon")

        emblems = {"arcano-emblem", "trilha-emblem"}

        self.assertFalse(emblems & {item.slug for item in self.repo.grant([player])})

        self.fx.won(player, 1, game="magic")

        granted = {item.slug for item in self.repo.grant([player])}

        self.assertEqual(emblems & granted, {"arcano-emblem"})
        self.assertEqual(emblems & self.fx.owned_slugs(player), {"arcano-emblem"})

    def test_the_regional_metric_still_counts_for_a_rule_that_uses_it(self):
        """No seed rule uses regional_won, but the metric works: with a rule on an item, a win of
        a cup is not enough and a win of a regional gives it"""
        player = self.fx.player()
        self._temporary_rule("draconic-border-mythic", "regional_won", 1)
        self.fx.won(player, 1, game="magic")

        self.assertNotIn("draconic-border-mythic", {i.slug for i in self.repo.grant([player])})

        self.fx.won(player, 1, game="pokemon", category="regional")

        self.assertIn("draconic-border-mythic", {i.slug for i in self.repo.grant([player])})

    def _temporary_rule(self, slug: str, metric: str, target: int) -> None:
        """A rule on an item for the length of the test; it is deleted afterwards."""
        self._run_sql(
            "INSERT INTO achievement_rule (item_id, metric, target) "
            "SELECT id, %(metric)s, %(target)s FROM customization_item WHERE slug = %(slug)s",
            {"slug": slug, "metric": metric, "target": target},
        )
        self.addCleanup(
            self._run_sql,
            "DELETE FROM achievement_rule WHERE item_id = "
            "(SELECT id FROM customization_item WHERE slug = %(slug)s)",
            {"slug": slug},
        )

    @staticmethod
    def _run_sql(sql: str, params: dict) -> None:
        """One statement on its own connection, committed."""
        connection = DbUtils.connect()
        try:
            with connection.cursor() as cur:
                cur.execute(sql, params)
                connection.commit()
        finally:
            connection.close()

    def test_digimon_wins_unlock_the_core_of_data(self):
        """Digimon is a game like the others: 5 wins, the Núcleo de Dados"""
        player = self.fx.player()
        self.fx.won(player, 5, game="digimon")

        self.assertIn("rede-emblem", {i.slug for i in self.repo.grant([player])})

    def test_the_progress_marks_the_possession_not_the_count(self):
        """unlocked comes from the possession; an item once given stays given"""
        player = self.fx.player()
        self.fx.won(player, 1, game="magic")
        self.repo.grant([player])

        progress = {p.slug: p for p in self.repo.list_progress(player)}

        self.assertTrue(progress["title-estreante"].unlocked)
        self.assertIsNotNone(progress["title-estreante"].acquired_at)
        self.assertFalse(progress["frame-podio"].unlocked)
        self.assertEqual(progress["title-campeao"].unlock().current, 1)

    def test_a_player_with_no_row_has_everything_at_zero(self):
        """None asks for nobody: every active rule, all at zero"""
        progress = self.repo.list_progress(None)

        self.assertEqual(len(progress), 13)
        self.assertEqual({p.current for p in progress}, {0})
        self.assertFalse(any(p.unlocked for p in progress))


@unittest.skipUnless(HAS_DATABASE, "needs a live database")
class TestAchievementsOfThePastE2E(_FixtureCase):
    """The job of the past: everybody, idempotent, no bell"""

    def test_the_job_gives_to_everybody_tells_nobody_and_runs_again_for_nothing(self):
        """The fixture player gets Estreante, has no notification, and a second run adds none"""
        player = self.fx.player()
        self.fx.won(player, 1)
        service = AchievementsService()

        first = service.grant_everyone()
        second = service.grant_everyone()

        self.assertIn("title-estreante", {i.slug for i in first if i.player_id == player})
        self.assertEqual(second, [])
        connection = DbUtils.connect()
        try:
            with connection.cursor() as cur:
                cur.execute(
                    "SELECT COUNT(*) AS total FROM notification WHERE user_id = ANY(%(ids)s)",
                    {"ids": self.fx.user_ids},
                )
                self.assertEqual(cur.fetchone()["total"], 0)
        finally:
            connection.close()


@unittest.skipUnless(HAS_DATABASE, "needs a live database")
class TestClosingAndAchievementsE2E(E2ETestCase):
    """Closing a tournament through the API counts the players"""

    snapshots_players = True

    def setUp(self):
        super().setUp()
        self.tournament_id = self.open_tournament()
        self.registration_id = self.seat_player()
        if len(seed_active_registrations(self.tournament_id, 4)) < 4:
            raise unittest.SkipTest("not enough seeded players to reach the floor")

    def _close(self):
        """Play the tournament and close it with the seeded player in first place."""
        self.move_to_the_past()
        started = put_under_way(self.client, self.organizer, self.tournament_id)
        self.assertEqual(started.status_code, 200)

        return self.client.post(
            f"/organizers/me/tournaments/{self.tournament_id}/finish",
            json={"placements": [{"registrationId": self.registration_id, "placement": 1}]},
            headers=self.organizer,
        )

    def _bell(self) -> list:
        """The cosmetic notices of the seeded player."""
        listing = self.client.get("/notifications/me?pageSize=100", headers=self.player)

        return [n for n in listing.json()["items"] if n["type"] == "cosmetic_unlocked"]

    def test_closing_gives_the_item_tells_the_player_once_and_the_screen_shows_it(self):
        """Estreante is won on the first close: a bell with the link, the item in the list
        of achievements as unlocked, and no second bell for it"""
        self.assertEqual(self._close().status_code, 200)

        titles = [n["title"] for n in self._bell()]
        achievements = self.client.get("/players/me/achievements", headers=self.player)
        by_slug = {a["slug"]: a for a in achievements.json()}

        self.assertEqual(titles.count("Você desbloqueou Estreante!"), 1)
        self.assertTrue(by_slug["title-estreante"]["unlocked"])
        self.assertEqual(by_slug["title-estreante"]["current"], 1)
        self.assertIn("/perfil/conquistas", {n["link"] for n in self._bell()})

    def test_a_failure_in_the_count_does_not_undo_the_close(self):
        """The tournament stays finished, the player is paid, and nothing was given"""
        with patch.object(
            AchievementsService, "grant_for_players", side_effect=RuntimeError("boom")
        ):
            response = self._close()

        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["status"], "finished")
        self.assertEqual(self._bell(), [])

    def test_the_catalog_shows_the_progress_of_the_items_with_a_rule(self):
        """unlock is filled on the items with a rule and null on the others"""
        catalog = self.client.get("/customization/catalog", headers=self.player).json()
        items = {item["slug"]: item for item in catalog["items"]}

        self.assertEqual(
            set(items["trilha-emblem"]["unlock"]), {"metric", "target", "current", "game"}
        )
        self.assertEqual(items["trilha-emblem"]["unlock"]["game"], "pokemon")
        self.assertEqual(items["trilha-emblem"]["unlock"]["target"], 5)
        self.assertIsNone(items["steel-border"]["unlock"])

    def test_an_organizer_gets_404_on_the_achievements(self):
        """Same as the shop"""
        response = self.client.get("/players/me/achievements", headers=self.organizer)

        self.assertEqual(response.status_code, 404)


@unittest.skipUnless(HAS_DATABASE, "needs a live database")
class TestAnnualAwardE2E(_FixtureCase):
    """The yearly Champion set for the top 3 of the Brazil ranking of a year"""

    def setUp(self):
        super().setUp()
        self.players = [self.fx.player() for _ in range(5)]
        a, b, c, d, e = self.players
        # Points inside the year: a 900, b 500, c and d tied on 300 and 1 win, e 100.
        for player, points in ((a, 900), (b, 500), (c, 300), (d, 300), (e, 100)):
            self.fx.register(player, self.fx.tournament(game="magic"), placement=1, points=points)
        # The turn of the year, as the store wall clock says it: 31/12 at 23:30 is 2088 and
        # 01/01 at 00:30 is 2089. e wins big the minute after, which is another year.
        last_minutes = self.fx.tournament(starts_at="2088-12-31 23:30")
        next_year = self.fx.tournament(starts_at="2089-01-01 00:30")
        self.fx.register(e, last_minutes, placement=1, points=250)
        self.fx.register(e, next_year, placement=1, points=9000)
        self.service = AnnualAwardsService()

    def _run(self, day: str, **kwargs):
        """A run with the clock of the platform at that day."""
        with patch(
            "application.services.annual_awards_service.now",
            return_value=datetime.fromisoformat(day),
        ):
            return self.service.run(AWARD_YEAR, **kwargs)

    def test_the_ranking_of_the_year_cuts_at_new_year_in_store_time(self):
        """e has 100 + 250 in 2088 and the 9000 of 00:30 of 2089 is not counted: e is 3rd"""
        top = AchievementRulesRepository().list_top_of_year(AWARD_YEAR, 5)

        self.assertEqual(
            [entry.player_id for entry in top][:3],
            [self.players[0], self.players[1], self.players[4]],
        )
        self.assertEqual(top[2].score, 350)

    def test_outside_the_last_two_weeks_it_refuses_and_writes_nothing(self):
        """17/12 is out, nothing is given and nobody is told"""
        with self.assertRaises(ConflictException):
            self._run("2088-12-17 23:59")

        self.assertEqual(self.fx.owned_slugs(self.players[0]), set())

    def test_the_set_goes_to_the_top_3_with_the_year_and_a_second_run_gives_nothing(self):
        """Four items each with the year, one bell each, a repeat is silent, and the
        tie for the 4th place and below gets nothing"""
        first = self._run("2088-12-20 10:00")

        winners = [self.players[0], self.players[1], self.players[4]]
        self.assertEqual([w.player_id for w in first.winners], winners)
        self.assertEqual(len(first.granted), 12)
        self.assertEqual(first.notified, winners)
        for player in winners:
            self.assertEqual(
                self.fx.owned_slugs(player),
                {"award-background", "award-border", "award-frame", "award-title"},
            )
        self.assertEqual(self.fx.owned_slugs(self.players[2]), set())

        again = self._run("2088-12-31 23:00")

        self.assertEqual((again.granted, again.notified), ([], []))
        connection = DbUtils.connect()
        try:
            with connection.cursor() as cur:
                cur.execute(
                    "SELECT COUNT(*) AS total FROM notification "
                    "WHERE type = 'cosmetic_awarded' AND user_id = ANY(%(ids)s)",
                    {"ids": self.fx.user_ids},
                )
                self.assertEqual(cur.fetchone()["total"], 3)
                cur.execute(
                    "SELECT DISTINCT variant FROM player_item WHERE player_id = ANY(%(ids)s)",
                    {"ids": self.fx.player_ids},
                )
                self.assertEqual([row["variant"] for row in cur.fetchall()], [str(AWARD_YEAR)])
                cur.execute(
                    "SELECT DISTINCT source FROM player_item WHERE player_id = ANY(%(ids)s)",
                    {"ids": self.fx.player_ids},
                )
                self.assertEqual([row["source"] for row in cur.fetchall()], ["award"])
        finally:
            connection.close()

    def test_a_dry_run_reports_the_same_and_writes_nothing(self):
        """The 12 possessions are reported, none exists afterwards, no bell"""
        dry = self._run("2088-12-20 10:00", dry_run=True)

        self.assertEqual(len(dry.granted), 12)
        self.assertEqual(dry.notified, [])
        self.assertEqual(self.fx.owned_slugs(self.players[0]), set())

        real = self._run("2088-12-20 10:00")

        self.assertEqual(len(real.granted), 12)

    def test_the_command_in_november_prints_the_top_3_on_a_dry_run_and_refuses_the_real_one(self):
        """05/11 is outside the window: --dry-run prints the winners and writes nothing (exit 0);
        without it the command is refused (exit 1) and nothing is written either"""
        winners = [self.players[0], self.players[1], self.players[4]]

        with patch(
            "application.services.annual_awards_service.now",
            return_value=datetime(2026, 11, 5, 10, 0),
        ), patch("builtins.print") as printed, patch(
            # The command configures the root logger; that must not outlive the test.
            "jobs.grant_annual_award.logging.basicConfig"
        ):
            dry = grant_annual_award.main(["--year", str(AWARD_YEAR), "--dry-run"])
            real = grant_annual_award.main(["--year", str(AWARD_YEAR)])

        text = " ".join(str(call.args) for call in printed.call_args_list)
        self.assertEqual((dry, real), (0, 1))
        for player in winners:
            self.assertIn(f"player {player} ", text)
        self.assertIn("DRY RUN", text)
        for player in self.players:
            self.assertEqual(self.fx.owned_slugs(player), set())

    def test_the_award_is_hidden_in_the_catalog_until_it_is_won(self):
        """Nobody sees the items before; the winner sees all four afterwards, with the year"""
        winner = self.players[0]
        headers = auth_header(self.fx.email_of(winner))
        client = _client()

        shop = client.get("/customization/catalog", headers=headers)
        before = {i["slug"] for i in shop.json()["items"]}
        self._run("2088-12-20 10:00")
        after = client.get("/customization/catalog", headers=headers).json()["items"]

        self.assertFalse({s for s in before if s.startswith("award-")})
        awards = {i["slug"]: i for i in after if i["slug"].startswith("award-")}
        self.assertEqual(len(awards), 4)
        self.assertEqual(awards["award-frame"]["owned"][0]["variant"], str(AWARD_YEAR))

    def test_two_years_are_two_possessions_of_the_same_item(self):
        """Winning again another year adds a possession with that year"""
        winner = self.players[0]
        self._run("2088-12-20 10:00")
        # The year after: the same player is first again.
        self.fx.register(
            winner, self.fx.tournament(starts_at="2089-03-01 12:00"), placement=1, points=999
        )

        with patch(
            "application.services.annual_awards_service.now",
            return_value=datetime(2089, 12, 25),
        ):
            AnnualAwardsService().run(2089)

        connection = DbUtils.connect()
        try:
            with connection.cursor() as cur:
                cur.execute(
                    "SELECT variant FROM player_item pi JOIN customization_item i "
                    "ON i.id = pi.item_id WHERE pi.player_id = %(id)s AND i.slug = 'award-frame' "
                    "ORDER BY variant",
                    {"id": winner},
                )
                self.assertEqual([r["variant"] for r in cur.fetchall()], ["2088", "2089"])
        finally:
            connection.close()


def _client():
    """A client of the app."""
    from fastapi.testclient import TestClient  # pylint: disable=import-outside-toplevel
    from main import app  # pylint: disable=import-outside-toplevel

    return TestClient(app)


@unittest.skipUnless(HAS_DATABASE, "needs a live database")
class TestPublicProfileE2E(_FixtureCase):
    """What a visitor reads of a dressed page"""

    def setUp(self):
        super().setUp()
        self.client = _client()
        self.player = self.fx.player()
        self.fx.won(self.player, 2)

    def _dress(self, *, showcases: str, decklist_id=None) -> None:
        """Equip the award frame of 2087 and a title, with these showcases."""
        connection = DbUtils.connect()
        try:
            with connection.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO player_item (player_id, item_id, variant, source)
                    SELECT %(p)s, id, '2087', 'award' FROM customization_item
                    WHERE slug = 'award-frame'
                    RETURNING id
                    """,
                    {"p": self.player},
                )
                frame = cur.fetchone()["id"]
                cur.execute(
                    """
                    INSERT INTO player_item (player_id, item_id, source)
                    SELECT %(p)s, id, 'achievement' FROM customization_item
                    WHERE slug = 'title-estreante'
                    RETURNING id
                    """,
                    {"p": self.player},
                )
                title = cur.fetchone()["id"]
                cur.execute(
                    """
                    INSERT INTO player_customization (
                        player_id, frame_id, title_id, bio, avatar_ext, dim_percent, motion,
                        accent, showcases, favorite_decklist_id, updated_at
                    )
                    VALUES (%(p)s, %(frame)s, %(title)s, 'Bio publica', 'webp', 40, 'calm', 1,
                            %(showcases)s::jsonb, %(deck)s, LOCALTIMESTAMP)
                    """,
                    {
                        "p": self.player,
                        "frame": frame,
                        "title": title,
                        "showcases": showcases,
                        "deck": decklist_id,
                    },
                )
                connection.commit()
        finally:
            connection.close()

    def _decklist(self) -> int:
        """A saved Magic decklist of 8 distinct cards."""
        cards = [
            {"apiId": f"id{n}", "name": f"Card {n}", "imageUrl": "", "section": "main", "qty": 4}
            for n in range(1, 9)
        ]
        connection = DbUtils.connect()
        try:
            with connection.cursor() as cur:
                cur.execute(
                    "INSERT INTO saved_decklist "
                    "(player_id, game, name, cards, created_at, updated_at) "
                    "VALUES (%(p)s, 'magic', 'Deck de teste', %(cards)s::jsonb, "
                    "LOCALTIMESTAMP, LOCALTIMESTAMP) RETURNING id",
                    {"p": self.player, "cards": json.dumps(cards)},
                )
                created = cur.fetchone()["id"]
                connection.commit()

                return created
        finally:
            connection.close()

    def _profile(self) -> dict:
        """The public profile, without a token."""
        response = self.client.get(f"/players/{self.player}")
        self.assertEqual(response.status_code, 200, response.text)

        return response.json()

    def test_a_player_who_never_personalized_has_a_null_customization(self):
        """The old fields are all there, and customization is null"""
        body = self._profile()

        self.assertIsNone(body["customization"])
        self.assertEqual(body["tournamentsPlayed"], 2)
        # The level does not depend on the page: 2 played and 2 podiums are 70 XP.
        self.assertEqual(
            body["prestige"], {"level": 1, "xp": 70, "levelXp": 70, "nextLevelXp": 100}
        )

    def test_the_dressed_page_shows_equipped_items_visible_sections_and_a_cut_decklist(self):
        """Frame with the year, title, only the visible sections in order, 4 cards of 8, and the
        prestige; no email, phone, balance or id of a possession anywhere"""
        deck = self._decklist()
        self._dress(
            showcases='[{"key": "results", "visible": true}, {"key": "stats", "visible": false},'
            ' {"key": "decklist", "visible": true}, {"key": "emblems", "visible": true}]',
            decklist_id=deck,
        )

        response = self.client.get(f"/players/{self.player}")
        body = response.json()
        custom = body["customization"]

        self.assertEqual(custom["equipped"]["frame"]["slug"], "award-frame")
        self.assertEqual(custom["equipped"]["frame"]["variant"], "2087")
        self.assertEqual(custom["equipped"]["title"]["name"], "Estreante")
        self.assertIsNone(custom["equipped"]["background"])
        self.assertEqual(
            [s["key"] for s in custom["showcases"]], ["results", "decklist", "emblems"]
        )
        self.assertEqual(
            (custom["bio"], custom["hasAvatar"], custom["motion"]), ("Bio publica", True, "calm")
        )
        self.assertEqual((custom["dimPercent"], custom["accent"]), (40, 1))
        favorite = custom["favoriteDecklist"]
        self.assertEqual(
            (favorite["name"], favorite["game"], favorite["cardCount"]),
            ("Deck de teste", "magic", 32),
        )
        self.assertEqual([c["id"] for c in favorite["cards"]], ["id1", "id2", "id3", "id4"])
        # 2 played (20) + 2 podiums (50) + wins of the row (0): the player row was not scored.
        self.assertEqual(
            body["prestige"], {"level": 1, "xp": 70, "levelXp": 70, "nextLevelXp": 100}
        )
        for forbidden in ("@example.com", "coins", "playerItemId", "price"):
            self.assertNotIn(forbidden, response.text)

    def test_a_hidden_decklist_section_hides_the_favorite_even_of_another_game(self):
        """The favorite is a Magic list on a page of whoever; hidden, it is null"""
        deck = self._decklist()
        self._dress(
            showcases='[{"key": "emblems", "visible": true}, {"key": "stats", "visible": true},'
            ' {"key": "decklist", "visible": false}, {"key": "results", "visible": true}]',
            decklist_id=deck,
        )

        custom = self._profile()["customization"]

        self.assertIsNone(custom["favoriteDecklist"])
        self.assertEqual(
            [s["key"] for s in custom["showcases"]], ["emblems", "stats", "results"]
        )

    def test_the_possessions_that_are_not_equipped_do_not_appear(self):
        """The page lists what is worn, not what the player owns"""
        self._dress(showcases='[{"key": "stats", "visible": true}]')
        connection = DbUtils.connect()
        try:
            with connection.cursor() as cur:
                cur.execute(
                    "INSERT INTO player_item (player_id, item_id, source) "
                    "SELECT %(p)s, id, 'achievement' FROM customization_item "
                    "WHERE slug = 'title-campeao'",
                    {"p": self.player},
                )
                connection.commit()
        finally:
            connection.close()

        self.assertNotIn("title-campeao", self.client.get(f"/players/{self.player}").text)


@unittest.skipUnless(HAS_DATABASE, "needs a live database")
class TestDigimonE2E(E2ETestCase):
    """Digimon is a game of tournament"""

    def test_a_digimon_tournament_is_created_with_its_format_and_listed(self):
        """201 with digimon_standard, and the public listing by game finds it"""
        self.tournament_id = self.open_tournament(game="digimon", name="E2E Digimon")

        detail = self.client.get(f"/tournaments/{self.tournament_id}")
        listing = self.client.get("/tournaments", params={"game": "digimon", "pageSize": 100})

        self.assertEqual(detail.status_code, 200, detail.text)
        self.assertEqual(detail.json()["cardFormat"], "digimon_standard")
        self.assertEqual(listing.status_code, 200, listing.text)
        self.assertIn(self.tournament_id, [t["id"] for t in listing.json()])
        self.assertEqual({t["game"] for t in listing.json()}, {"digimon"})


@unittest.skipUnless(HAS_DATABASE, "needs a live database")
class TestRulesOfTheCountE2E(_FixtureCase):
    """The edges of the count: who is a podium, what a win is, what is active, in what order"""

    def setUp(self):
        super().setUp()
        self.repo = AchievementRulesRepository()
        self.addCleanup(self.repo._conn.close)  # pylint: disable=protected-access

    def _current(self, player_id) -> dict:
        """The raw count behind each rule, by item slug."""
        return {p.slug: p.current for p in self.repo.list_progress(player_id)}

    def test_only_the_first_three_places_are_a_podium(self):
        """1st, 2nd and 3rd count; 4th and 5th do not"""
        player = self.fx.player()
        for place in (1, 2, 3, 4, 5):
            self.fx.register(player, self.fx.tournament(), placement=place, points=10)

        current = self._current(player)

        self.assertEqual(current["frame-podio"], 3)
        self.assertEqual(current["title-estreante"], 5)
        self.assertEqual(current["title-campeao"], 1)

    def test_only_a_first_place_is_a_win_of_a_game(self):
        """Three seconds at Magic are not wins: the emblem count stays at the 2 real ones"""
        player = self.fx.player()
        self.fx.won(player, 2, game="magic")
        for _ in range(3):
            self.fx.register(player, self.fx.tournament(game="magic"), placement=2, points=10)

        self.assertEqual(self._current(player)["arcano-emblem"], 2)
        self.assertNotIn("arcano-emblem", {item.slug for item in self.repo.grant([player])})

    def test_an_inactive_item_is_not_given_listed_or_counted(self):
        """is_active false: no possession, and the rule is gone from the progress"""
        player = self.fx.player()
        self.fx.won(player, 1)
        self._set_active("title-estreante", False)

        granted = {item.slug for item in self.repo.grant([player])}
        listed = {p.slug for p in self.repo.list_progress(player)}

        self.assertNotIn("title-estreante", granted)
        self.assertIn("title-campeao", granted)
        self.assertNotIn("title-estreante", listed)
        self.assertEqual(len(listed), 12)
        self.assertNotIn("title-estreante", self.fx.owned_slugs(player))

    def _set_active(self, slug: str, active: bool) -> None:
        """Turn an item on or off for the length of the test; it is put back afterwards."""
        self.addCleanup(self._put_back, slug)
        connection = DbUtils.connect()
        try:
            with connection.cursor() as cur:
                cur.execute(
                    "UPDATE customization_item SET is_active = %(value)s WHERE slug = %(slug)s",
                    {"value": active, "slug": slug},
                )
                connection.commit()
        finally:
            connection.close()

    @staticmethod
    def _put_back(slug: str) -> None:
        """Make the item active again."""
        connection = DbUtils.connect()
        try:
            with connection.cursor() as cur:
                cur.execute(
                    "UPDATE customization_item SET is_active = TRUE WHERE slug = %(slug)s",
                    {"slug": slug},
                )
                connection.commit()
        finally:
            connection.close()

    def test_what_is_given_is_an_achievement_possession_with_no_year_and_no_price(self):
        """source achievement, variant empty, price_paid 0"""
        player = self.fx.player()
        self.fx.won(player, 1)
        self.repo.grant([player])

        connection = DbUtils.connect()
        try:
            with connection.cursor() as cur:
                cur.execute(
                    "SELECT DISTINCT source, variant, price_paid FROM player_item "
                    "WHERE player_id = %(id)s",
                    {"id": player},
                )
                self.assertEqual(
                    [dict(row) for row in cur.fetchall()],
                    [{"source": "achievement", "variant": "", "price_paid": 0}],
                )
        finally:
            connection.close()

    def test_the_progress_comes_in_the_order_of_the_shop(self):
        """By sort_order, the order of the screen: not by id and not reversed"""
        self.assertEqual(
            [p.slug for p in self.repo.list_progress(None)],
            [
                "cosmic-frame-mythic",
                "trilha-emblem",
                "rede-emblem",
                "farao-emblem",
                "arcano-emblem",
                "corsarios-emblem",
                "title-estreante",
                "title-campeao",
                "frame-podio",
                "border-veterana",
                "title-lenda-arena",
                "title-imortal",
                "border-imortal",
            ],
        )

    def test_a_tie_for_the_third_place_of_the_year_goes_to_the_lower_player_id(self):
        """Same score, same wins: the ranking breaks it by id, so the 3rd is the older player"""
        a, b, c, d = (self.fx.player() for _ in range(4))
        for player, points in ((a, 900), (b, 500), (c, 300), (d, 300)):
            tournament = self.fx.tournament(starts_at="2087-06-01 12:00")
            self.fx.register(player, tournament, placement=1, points=points)

        top = self.repo.list_top_of_year(2087, 3)

        self.assertEqual([entry.player_id for entry in top], [a, b, c])
        self.assertEqual([entry.position for entry in top], [1, 2, 3])


@unittest.skipUnless(HAS_DATABASE, "needs a live database")
class TestDigimonDecklistE2E(E2ETestCase):
    """The send of a Digimon list: the Main is exact and the Digi-Egg Deck takes 5"""

    @staticmethod
    def _card(api_id: str, section: str, qty: int) -> dict:
        """A card as the screen sends it."""
        return {"apiId": api_id, "name": api_id, "imageUrl": "", "section": section, "qty": qty}

    def _main(self, copies: int = 50) -> list:
        """A Main of `copies` cards, four of each number and the rest on one more."""
        rows = [self._card(f"BT1-{n:03d}", "main", 4) for n in range(10, 10 + copies // 4)]
        if copies % 4:
            rows.append(self._card("BT1-099", "main", copies % 4))

        return rows

    def _eggs(self, total: int) -> list:
        """`total` distinct Digi-Eggs."""
        return [self._card(f"BT1-{n:03d}", "extra", 1) for n in range(1, total + 1)]

    def setUp(self):
        super().setUp()
        self.tournament_id = self.open_tournament(game="digimon", requiresDecklist=True)
        self.seat_player()
        self.url = f"/tournaments/{self.tournament_id}/registrations/me/decklist"

    def _api(self, cards: list) -> list:
        """What digimoncard.io would say of these cards, with no call to it."""
        return [
            Card(
                game=CardGame.DIGIMON,
                api_id=card["apiId"],
                name=card["apiId"],
                image_url="",
                type="Digi-Egg" if card["section"] == "extra" else "Digimon",
                set_name="BT-01",
            )
            for card in cards
        ]

    def test_six_digi_eggs_are_refused_on_the_send_but_kept_in_the_draft(self):
        """The draft takes them (200); sending is 409 digi_egg_deck_too_big with the count; the
        registration is not confirmed"""
        cards = [*self._main(), *self._eggs(6)]

        draft = self.client.put(self.url, json={"cards": cards}, headers=self.player)
        sent = self.client.post(f"{self.url}/submit", json={"cards": cards}, headers=self.player)

        self.assertEqual(draft.status_code, 200, draft.text)
        self.assertEqual(sent.status_code, 409, sent.text)
        result = sent.json()["resultData"]
        self.assertEqual(result["reason"], "digi_egg_deck_too_big")
        self.assertEqual(result["details"], {"maximum": 5, "current": 6})
        status = self.client.get(
            f"/tournaments/{self.tournament_id}/registrations/me", headers=self.player
        )
        self.assertEqual(status.json()["status"], "requires_decklist")

    def test_five_digi_eggs_and_fifty_cards_are_sent(self):
        """With the upstream replaced, the list of the rules is confirmed"""
        cards = [*self._main(), *self._eggs(5)]

        with patch.object(DigimonClient, "get_cards", return_value=self._api(cards)):
            sent = self.client.post(
                f"{self.url}/submit", json={"cards": cards}, headers=self.player
            )

        self.assertEqual(sent.status_code, 200, sent.text)
        self.assertIsNotNone(sent.json()["submittedAt"])

    def test_a_main_of_fifty_one_is_refused(self):
        """decklist_too_big with the ceiling and the count"""
        cards = [*self._main(51), *self._eggs(5)]

        sent = self.client.post(f"{self.url}/submit", json={"cards": cards}, headers=self.player)

        self.assertEqual(sent.status_code, 409, sent.text)
        self.assertEqual(sent.json()["resultData"]["reason"], "decklist_too_big")
        self.assertEqual(sent.json()["resultData"]["details"], {"maximum": 50, "current": 51})
