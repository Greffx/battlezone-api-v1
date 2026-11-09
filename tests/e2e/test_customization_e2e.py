"""
@module e2e.test_customization_e2e

End-to-end of the shop and of the customization of the profile (BP-67): the seeded catalog,
the states of the items, the atomic purchase (with simultaneous requests on real connections),
the partial save, and the photo. The real app and the real database. Skips when there is no
Postgres or when migration 034 was not applied.

The players are seeded straight through SQL with the prefix `bp67e-`. The photos go to a
folder of their own, never to the `media` of the app.
"""

import itertools
import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

import cv2
import numpy
from fastapi.testclient import TestClient

from application.domain.models.player_customization import PlayerCustomization
from infrastructure.repositories.customization_repository import CustomizationRepository
from main import app
from tests.e2e.e2e_support import (
    ORGANIZER_EMAIL,
    auth_header,
    database_available,
    plain_image,
    table_exists,
)
from utils.sql_db_utils import DbUtils

HAS_DATABASE = database_available() and table_exists("customization_item")
PREFIX = "bp67e-"
PNG = plain_image(".png")
JPEG = plain_image(".jpg")
WEBP = plain_image(".webp")
SHOWCASES = ["emblems", "stats", "decklist", "results"]
KINDS = ("background", "emblem", "border", "frame", "title")


def _execute(sql: str, params: dict = None) -> list:
    """Run one statement on a connection of its own and answer its rows."""
    connection = DbUtils.open()

    try:
        with connection.cursor() as cur:
            cur.execute(sql, params or {})
            rows = cur.fetchall() if cur.description else []
            connection.commit()

            return rows
    finally:
        connection.close()


def _purge() -> None:
    """Delete everything the suite created, by the literal prefix of the e-mail."""
    ids = [
        row["id"]
        for row in _execute(
            "SELECT id FROM users WHERE left(email, %(n)s) = %(prefix)s",
            {"prefix": PREFIX, "n": len(PREFIX)},
        )
    ]

    if not ids:
        return

    players = "(SELECT id FROM player WHERE user_id = ANY(%(ids)s))"
    for table in ("player_customization", "player_item", "saved_decklist"):
        _execute(f"DELETE FROM {table} WHERE player_id IN {players}", {"ids": ids})

    _execute("DELETE FROM player WHERE user_id = ANY(%(ids)s)", {"ids": ids})
    _execute("DELETE FROM users WHERE id = ANY(%(ids)s)", {"ids": ids})


def _item_id(slug: str) -> int:
    """Id of an item of the seed."""
    return _execute("SELECT id FROM customization_item WHERE slug = %(slug)s", {"slug": slug})[0][
        "id"
    ]


@unittest.skipUnless(HAS_DATABASE, "needs a live database with migration 034")
class CustomizationE2ETestCase(unittest.TestCase):
    """Players with a balance, made fresh for each test"""

    counter = itertools.count()

    @classmethod
    def setUpClass(cls):
        _purge()
        cls._media = tempfile.TemporaryDirectory()  # pylint: disable=consider-using-with
        cls._env = patch.dict(os.environ, {"MEDIA_DIR": cls._media.name})
        cls._env.start()

    @classmethod
    def tearDownClass(cls):
        cls._env.stop()
        cls._media.cleanup()
        _purge()

    def setUp(self):
        self.client = TestClient(app)

    def _user(self, coins=None) -> dict:
        """A user; with `coins` it is also a player holding that balance."""
        n = next(self.counter)
        email = f"{PREFIX}{n}-{threading.get_ident()}@example.com"
        [user] = _execute(
            "INSERT INTO users (name, email, phone, status, password) "
            "VALUES (%(name)s, %(email)s, '11999990000', TRUE, 'not-a-usable-hash') "
            "RETURNING id",
            {"name": f"BP67E {n}", "email": email},
        )
        account = {"user_id": user["id"], "email": email, "headers": auth_header(email)}

        if coins is not None:
            [player] = _execute(
                "INSERT INTO player (user_id, name, email, coins) "
                "VALUES (%(id)s, %(name)s, %(email)s, %(coins)s) RETURNING id",
                {"id": user["id"], "name": f"Jogador {n}", "email": email, "coins": coins},
            )
            account["player_id"] = player["id"]
            account["player_name"] = f"Jogador {n}"

        return account

    @staticmethod
    def _players_of(account: dict) -> list:
        return _execute("SELECT 1 FROM player WHERE user_id = %(id)s", {"id": account["user_id"]})

    @staticmethod
    def _avatar_url(account: dict) -> str:
        player_id = account["player_id"]

        return f"/players/{player_id}/avatar"

    @staticmethod
    def _coins(account: dict) -> int:
        return _execute("SELECT coins FROM player WHERE id = %(id)s", {"id": account["player_id"]})[
            0
        ]["coins"]

    @staticmethod
    def _possessions(account: dict) -> list:
        return _execute(
            "SELECT item_id, source, price_paid, variant FROM player_item "
            "WHERE player_id = %(id)s ORDER BY id",
            {"id": account["player_id"]},
        )

    def _buy(self, account: dict, slug: str, client=None):
        return (client or self.client).post(
            f"/customization/items/{_item_id(slug)}/purchase", headers=account["headers"]
        )

    def _catalog(self, account: dict, query: str = "") -> dict:
        return self.client.get(f"/customization/catalog{query}", headers=account["headers"]).json()

    def _state(self, account: dict, slug: str) -> dict:
        items = self._catalog(account)["items"]

        return next(item for item in items if item["slug"] == slug)


class TestSeed(CustomizationE2ETestCase):
    """The catalog the migration plants"""

    def test_the_counts_of_the_seed(self):
        styles = {
            row["slug"]: row
            for row in _execute("SELECT id, slug, game, is_launch FROM customization_style")
        }
        per_style = {
            row["slug"]: row["total"]
            for row in _execute(
                "SELECT s.slug, count(*) AS total FROM customization_item i "
                "JOIN customization_style s ON s.id = i.style_id GROUP BY s.slug"
            )
        }
        shop = [slug for slug, row in styles.items() if row["game"] is None and slug != "champion"]
        cardgame = [slug for slug, row in styles.items() if row["game"] is not None]

        self.assertEqual(len(styles), 18)
        self.assertEqual(len(shop), 12)
        self.assertEqual(len(cardgame), 5)
        # cosmic and draconic carry a sixth item: their mythic.
        for slug in shop:
            self.assertEqual(per_style[slug], 6 if slug in ("cosmic", "draconic") else 5, slug)
        for slug in cardgame:
            self.assertEqual(per_style[slug], 5, slug)
            self.assertTrue(styles[slug]["is_launch"], slug)
        self.assertEqual(per_style["champion"], 11)
        self.assertEqual(sum(per_style.values()), 98)

    def test_the_games_of_the_collections(self):
        games = {
            row["slug"]: row["game"]
            for row in _execute("SELECT slug, game FROM customization_style WHERE game IS NOT NULL")
        }

        self.assertEqual(
            games,
            {
                "trilha": "pokemon",
                "rede": "digimon",
                "farao": "yugioh",
                "arcano": "magic",
                "corsarios": "one_piece",
            },
        )

    def test_prices_and_rarities_of_the_contract(self):
        rows = {
            row["slug"]: row
            for row in _execute("SELECT slug, rarity, price, name FROM customization_item")
        }

        self.assertEqual(
            [rows["steel-" + kind]["price"] for kind in KINDS],
            [300, 200, 120, 80, 40],
        )
        self.assertEqual(rows["steel-border"]["rarity"], "common")
        self.assertEqual(rows["cosmic-emblem"]["price"], 3000)
        self.assertEqual(rows["draconic-emblem"]["price"], 3500)
        self.assertEqual(rows["trilha-background"]["price"], 6000)
        self.assertEqual(rows["trilha-border"]["price"], 2500)
        self.assertEqual(rows["trilha-frame"]["price"], 1800)
        self.assertEqual(rows["trilha-title"]["price"], 1000)
        self.assertEqual(rows["trilha-background"]["rarity"], "legendary")
        self.assertEqual(rows["kawaii-title"]["name"], "Pura Fofura")
        self.assertEqual(rows["pixel-title"]["name"], "PLAYER 1")

    def test_every_mythic_has_no_price_but_the_draconic_border_and_only_the_award_is_hidden(self):
        mythic = _execute(
            "SELECT slug, price, is_hidden FROM customization_item WHERE rarity = 'mythic'"
        )

        self.assertEqual(len(mythic), 5 + 11 + 2)
        self.assertEqual(
            {row["slug"]: row["price"] for row in mythic if row["price"] is not None},
            {"draconic-border-mythic": 5000},
        )
        self.assertEqual(
            sorted(row["slug"] for row in mythic if row["is_hidden"]),
            ["award-background", "award-border", "award-frame", "award-title"],
        )
        self.assertEqual(
            {row["slug"] for row in mythic if row["slug"].endswith("-mythic")},
            {"cosmic-frame-mythic", "draconic-border-mythic"},
        )

    def test_the_possession_cannot_be_written_twice(self):
        account = self._user(coins=0)
        item = _item_id("steel-title")
        sql = (
            "INSERT INTO player_item (player_id, item_id, variant, source) "
            "VALUES (%(p)s, %(i)s, '', 'purchase')"
        )
        _execute(sql, {"p": account["player_id"], "i": item})

        with self.assertRaises(Exception):
            _execute(sql, {"p": account["player_id"], "i": item})


class TestCatalogE2E(CustomizationE2ETestCase):
    """The shop for one player"""

    def test_each_state(self):
        account = self._user(coins=300)
        self.assertEqual(self._buy(account, "steel-title").status_code, 200)

        catalog = self._catalog(account)
        by_slug = {item["slug"]: item for item in catalog["items"]}

        self.assertEqual(catalog["coins"], 260)
        self.assertEqual(by_slug["steel-title"]["state"], "equipped")
        self.assertEqual(by_slug["steel-frame"]["state"], "buy")
        self.assertEqual(by_slug["steel-background"]["state"], "short")
        self.assertEqual(by_slug["steel-background"]["missing"], 40)
        self.assertEqual(by_slug["title-estreante"]["state"], "locked")
        # A mythic with a rule says how it is won (BP-68); a shop item has no rule.
        unlock = by_slug["title-estreante"]["unlock"]
        self.assertEqual((unlock["metric"], unlock["target"]), ("tournaments_played", 1))
        self.assertIsNone(by_slug["steel-title"]["unlock"])
        self.assertEqual(len(by_slug["steel-title"]["owned"]), 1)
        self.assertEqual(by_slug["steel-title"]["owned"][0]["variant"], "")
        self.assertEqual(by_slug["steel-frame"]["owned"], [])

    def test_a_possession_that_is_not_equipped_is_owned(self):
        account = self._user(coins=1000)
        self._buy(account, "steel-title")
        possession = self._possessions(account)[0]
        self.assertEqual(possession["price_paid"], 40)
        mine = self.client.patch(
            "/players/me/customization", headers=account["headers"], json={"title": None}
        )
        self.assertEqual(mine.status_code, 200)

        self.assertEqual(self._state(account, "steel-title")["state"], "owned")

    def test_the_filters(self):
        account = self._user(coins=0)

        borders = self._catalog(account, "?kind=border")["items"]
        epic = self._catalog(account, "?rarity=epic")["items"]
        cardgame = self._catalog(account, "?collection=cardgame")
        regular = self._catalog(account, "?collection=regular")

        self.assertTrue(borders and all(item["kind"] == "border" for item in borders))
        self.assertEqual({item["styleSlug"] for item in epic}, {"grove", "neon"})
        self.assertEqual(
            {style["slug"] for style in cardgame["styles"]},
            {"trilha", "rede", "farao", "arcano", "corsarios"},
        )
        self.assertTrue(all(style["isLaunch"] for style in cardgame["styles"]))
        self.assertTrue(all(item["game"] is not None for item in cardgame["items"]))
        self.assertTrue(all(item["game"] is None for item in regular["items"]))
        self.assertFalse({"trilha", "rede"} & {style["slug"] for style in regular["styles"]})

    def test_the_items_come_style_by_style_in_the_order_of_the_seed(self):
        account = self._user(coins=0)

        items = self._catalog(account)["items"]

        expected = [
            row["slug"]
            for row in _execute(
                "SELECT i.slug FROM customization_item i JOIN customization_style s "
                "ON s.id = i.style_id WHERE i.is_active AND NOT i.is_hidden "
                "ORDER BY s.sort_order, i.sort_order, i.id"
            )
        ]
        self.assertEqual([item["slug"] for item in items], expected)
        self.assertEqual(items[0]["slug"], "steel-background")
        self.assertEqual(items[1]["slug"], "steel-emblem")
        self.assertEqual(items[2]["slug"], "steel-border")

    def test_a_filter_value_that_does_not_exist_is_422(self):
        account = self._user(coins=0)

        for query in ("kind=banner", "rarity=godly", "collection=nope"):
            with self.subTest(query):
                response = self.client.get(
                    f"/customization/catalog?{query}", headers=account["headers"]
                )
                self.assertEqual(response.status_code, 422)

    def test_the_hidden_award_shows_only_to_who_owns_it(self):
        owner = self._user(coins=0)
        other = self._user(coins=0)
        _execute(
            "INSERT INTO player_item (player_id, item_id, variant, source) "
            "VALUES (%(p)s, %(i)s, '2026', 'award')",
            {"p": owner["player_id"], "i": _item_id("award-frame")},
        )

        mine = {item["slug"]: item for item in self._catalog(owner)["items"]}
        theirs = {item["slug"] for item in self._catalog(other)["items"]}

        self.assertEqual(mine["award-frame"]["state"], "owned")
        self.assertEqual(mine["award-frame"]["owned"][0]["variant"], "2026")
        self.assertNotIn("award-border", mine)
        self.assertFalse({"award-frame", "award-border", "award-title"} & theirs)

    def test_an_inactive_item_shows_to_nobody_not_even_its_owner(self):
        account = self._user(coins=100)
        self._buy(account, "steel-title")
        _execute("UPDATE customization_item SET is_active = FALSE WHERE slug = 'steel-title'")
        self.addCleanup(
            _execute, "UPDATE customization_item SET is_active = TRUE WHERE slug = 'steel-title'"
        )

        slugs = {item["slug"] for item in self._catalog(account)["items"]}
        owned = self.client.get("/players/me/customization", headers=account["headers"]).json()

        self.assertNotIn("steel-title", slugs)
        self.assertEqual([item["slug"] for item in owned["owned"]], [])
        self.assertIsNone(owned["equipped"]["title"])

    def test_who_has_no_player_row_sees_the_shop_with_a_zero_balance_and_gets_no_row(self):
        account = self._user()

        catalog = self._catalog(account)

        self.assertEqual(catalog["coins"], 0)
        self.assertEqual(
            next(i for i in catalog["items"] if i["slug"] == "steel-title")["missing"], 40
        )
        self.assertEqual(
            _execute("SELECT 1 FROM player WHERE user_id = %(id)s", {"id": account["user_id"]}), []
        )

    def test_an_organizer_gets_404(self):
        response = self.client.get("/customization/catalog", headers=auth_header(ORGANIZER_EMAIL))

        self.assertEqual(response.status_code, 404)

    def test_no_token_is_401(self):
        self.assertEqual(self.client.get("/customization/catalog").status_code, 401)


class TestPurchaseE2E(CustomizationE2ETestCase):
    """The purchase, one request at a time"""

    def test_exact_balance_buys_debits_and_equips(self):
        account = self._user(coins=300)

        response = self._buy(account, "steel-background")

        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual((body["coins"], body["equipped"]), (0, True))
        self.assertEqual(self._coins(account), 0)
        [possession] = self._possessions(account)
        self.assertEqual(
            (possession["source"], possession["price_paid"], possession["variant"]),
            ("purchase", 300, ""),
        )
        mine = self.client.get("/players/me/customization", headers=account["headers"]).json()
        self.assertEqual(mine["equipped"]["background"]["playerItemId"], body["playerItemId"])
        self.assertEqual(mine["equipped"]["background"]["slug"], "steel-background")

    def test_who_has_no_player_is_refused_for_lack_of_coins_and_no_player_is_created(self):
        """Creating it would close the onboarding of an account that may become an organizer"""
        account = self._user()

        response = self._buy(account, "steel-title")

        result = response.json()["resultData"]
        self.assertEqual(response.status_code, 409)
        self.assertEqual(
            (result["reason"], result["details"]), ("insufficient_coins", {"missing": 40})
        )
        self.assertEqual(self._players_of(account), [])

    def test_who_has_no_player_still_gets_404_and_403_for_the_item(self):
        account = self._user()

        mythic = self._buy(account, "title-estreante")
        hidden = self._buy(account, "award-frame")
        missing = self.client.post(
            "/customization/items/999999999/purchase", headers=account["headers"]
        )

        self.assertEqual(
            (mythic.status_code, hidden.status_code, missing.status_code), (403, 404, 404)
        )
        self.assertEqual(self._players_of(account), [])

    def test_the_possessions_come_with_the_latest_year_first(self):
        """Of the Champion award there is one possession per year; the screens equip the first.

        Written in both orders: 2026 inserted before 2025 tells the year from the id descending,
        and 2025 before 2026 tells it from the id ascending.
        """
        crown = _item_id("award-frame")

        for years in (("2026", "2025"), ("2025", "2026")):
            with self.subTest(inserted=years):
                account = self._user(coins=0)
                for year in years:
                    _execute(
                        "INSERT INTO player_item (player_id, item_id, variant, source) "
                        "VALUES (%(p)s, %(i)s, %(v)s, 'award')",
                        {"p": account["player_id"], "i": crown, "v": year},
                    )

                catalog = next(
                    i for i in self._catalog(account)["items"] if i["slug"] == "award-frame"
                )
                mine = self.client.get(
                    "/players/me/customization", headers=account["headers"]
                ).json()

                self.assertEqual([o["variant"] for o in catalog["owned"]], ["2026", "2025"])
                self.assertEqual([o["variant"] for o in mine["owned"]], ["2026", "2025"])

    def test_without_enough_coins_it_says_how_many_are_missing_and_writes_nothing(self):
        account = self._user(coins=299)

        response = self._buy(account, "steel-background")

        result = response.json()["resultData"]
        self.assertEqual(response.status_code, 409)
        self.assertEqual(
            (result["reason"], result["details"]), ("insufficient_coins", {"missing": 1})
        )
        self.assertEqual(self._coins(account), 299)
        self.assertEqual(self._possessions(account), [])

    def test_buying_twice_is_already_owned_and_charges_once(self):
        account = self._user(coins=1000)
        self._buy(account, "steel-title")

        response = self._buy(account, "steel-title")

        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.json()["resultData"]["reason"], "already_owned")
        self.assertEqual(self._coins(account), 960)
        self.assertEqual(len(self._possessions(account)), 1)

    def test_a_mythic_is_not_for_sale(self):
        account = self._user(coins=10**6)

        for slug in ("title-estreante", "cosmic-frame-mythic", "trilha-emblem"):
            with self.subTest(slug):
                response = self._buy(account, slug)

                self.assertEqual(response.status_code, 403)
                self.assertEqual(response.json()["resultData"]["reason"], "not_for_sale")

        self.assertEqual(self._coins(account), 10**6)

    def test_an_item_that_does_not_exist_is_inactive_or_hidden_is_404(self):
        account = self._user(coins=10**6)
        _execute("UPDATE customization_item SET is_active = FALSE WHERE slug = 'steel-frame'")
        self.addCleanup(
            _execute, "UPDATE customization_item SET is_active = TRUE WHERE slug = 'steel-frame'"
        )

        for item_id in (_item_id("steel-frame"), _item_id("award-frame"), 999_999_999):
            with self.subTest(item_id=item_id):
                response = self.client.post(
                    f"/customization/items/{item_id}/purchase", headers=account["headers"]
                )

                self.assertEqual(response.status_code, 404)

        self.assertEqual(self._possessions(account), [])

    def test_an_organizer_is_refused(self):
        item_id = _item_id("steel-title")

        response = self.client.post(
            f"/customization/items/{item_id}/purchase", headers=auth_header(ORGANIZER_EMAIL)
        )

        self.assertEqual(response.status_code, 403)

    def test_the_draconic_mythic_border_is_bought_with_5000_coins_and_equipped(self):
        account = self._user(coins=5000)

        response = self._buy(account, "draconic-border-mythic")

        body = response.json()
        self.assertEqual(response.status_code, 200)
        self.assertEqual((body["coins"], body["equipped"]), (0, True))
        [possession] = self._possessions(account)
        self.assertEqual((possession["source"], possession["price_paid"]), ("purchase", 5000))
        mine = self.client.get("/players/me/customization", headers=account["headers"]).json()
        self.assertEqual(mine["equipped"]["border"]["slug"], "draconic-border-mythic")
        self.assertEqual(self._state(account, "draconic-border-mythic")["state"], "equipped")

    def test_the_draconic_mythic_border_with_4999_coins_is_short_by_one(self):
        account = self._user(coins=4999)

        response = self._buy(account, "draconic-border-mythic")

        result = response.json()["resultData"]
        self.assertEqual(response.status_code, 409)
        self.assertEqual(
            (result["reason"], result["details"]), ("insufficient_coins", {"missing": 1})
        )
        item = self._state(account, "draconic-border-mythic")
        self.assertEqual((item["state"], item["missing"], item["price"]), ("short", 1, 5000))
        self.assertEqual((self._coins(account), self._possessions(account)), (4999, []))

    def test_the_fourth_emblem_stays_in_the_possessions(self):
        account = self._user(coins=1000)
        for slug in ("steel-emblem", "crystal-emblem"):
            self.assertTrue(self._buy(account, slug).json()["equipped"])
        # Raise the balance: only the equipping rule is under test here.
        _execute("UPDATE player SET coins = 100000 WHERE id = %(id)s", {"id": account["player_id"]})
        self.assertTrue(self._buy(account, "royal-emblem").json()["equipped"])

        fourth = self._buy(account, "pixel-emblem").json()

        self.assertFalse(fourth["equipped"])
        mine = self.client.get("/players/me/customization", headers=account["headers"]).json()
        self.assertEqual(
            [emblem["slug"] for emblem in mine["equipped"]["emblems"]],
            ["steel-emblem", "crystal-emblem", "royal-emblem"],
        )
        self.assertEqual(len(mine["owned"]), 4)


class TestPurchaseRaceE2E(CustomizationE2ETestCase):
    """Simultaneous purchases on real connections: the lock of the row of the player"""

    def _race(self, account: dict, slugs: list) -> list:
        """One purchase per thread, released together; the (status, reason) of each answer."""
        barrier = threading.Barrier(len(slugs))
        answers = []

        def buy(slug):
            try:
                barrier.wait(timeout=30)
                response = self._buy(account, slug, client=TestClient(app))
                result = response.json().get("resultData", {})
                answers.append((response.status_code, result.get("reason")))
            except Exception as exc:  # pylint: disable=broad-exception-caught
                answers.append((repr(exc), None))

        threads = [threading.Thread(target=buy, args=(slug,)) for slug in slugs]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=120)

        return answers

    def test_two_different_items_when_the_balance_pays_only_one(self):
        """Before: both read 1000 coins, both paid 800 and the balance went to -600"""
        for _ in range(5):
            account = self._user(coins=1000)

            answers = self._race(account, ["crystal-background", "royal-background"])

            self.assertEqual(sorted(code for code, _ in answers), [200, 409], answers)
            self.assertIn((409, "insufficient_coins"), answers)
            self.assertEqual(self._coins(account), 200)
            self.assertEqual(len(self._possessions(account)), 1)

    def test_the_same_item_twice_charges_once(self):
        for _ in range(5):
            account = self._user(coins=2000)

            answers = self._race(account, ["crystal-background", "crystal-background"])

            self.assertEqual(sorted(code for code, _ in answers), [200, 409], answers)
            self.assertIn((409, "already_owned"), answers)
            self.assertEqual(self._coins(account), 1200)
            self.assertEqual(len(self._possessions(account)), 1)

    def test_many_purchases_never_take_the_balance_below_zero(self):
        account = self._user(coins=1000)
        slugs = [
            "crystal-background",
            "royal-background",
            "pixel-background",
            "crystal-emblem",
            "royal-emblem",
            "pixel-emblem",
            "grove-border",
            "neon-border",
        ]

        answers = self._race(account, slugs)

        paid = sum(row["price_paid"] for row in self._possessions(account))
        self.assertEqual([code for code, _ in answers if code not in (200, 409)], [])
        self.assertGreaterEqual(self._coins(account), 0)
        self.assertEqual(self._coins(account), 1000 - paid)
        won = sum(1 for code, _ in answers if code == 200)
        self.assertEqual(len(self._possessions(account)), won)

    def test_two_players_buying_the_same_item_do_not_block_each_other(self):
        first, second = self._user(coins=300), self._user(coins=300)
        barrier = threading.Barrier(2)
        answers = []

        def buy(account):
            barrier.wait(timeout=30)
            response = self._buy(account, "steel-background", client=TestClient(app))
            answers.append(response.status_code)

        threads = [threading.Thread(target=buy, args=(account,)) for account in (first, second)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=120)

        self.assertEqual(answers, [200, 200])
        self.assertEqual((self._coins(first), self._coins(second)), (0, 0))


class TestUpdateE2E(CustomizationE2ETestCase):
    """GET and PATCH of /players/me/customization"""

    URL = "/players/me/customization"

    def _patch(self, account: dict, body: dict):
        return self._patch_with(account, body, self.client)

    def _patch_with(self, account: dict, body: dict, client):
        return client.patch(self.URL, headers=account["headers"], json=body)

    def test_a_user_with_no_player_reads_the_defaults_and_nothing_is_created(self):
        account = self._user()

        response = self.client.get(self.URL, headers=account["headers"])

        body = response.json()
        self.assertEqual(response.status_code, 200)
        self.assertTrue(body["name"].startswith("BP67E"))  # the account: there is no player yet
        self.assertEqual(
            (body["coins"], body["dimPercent"], body["motion"], body["accent"], body["hasAvatar"]),
            (0, 35, "live", 0, False),
        )
        self.assertEqual([s["key"] for s in body["showcases"]], SHOWCASES)
        self.assertEqual(body["equipped"]["emblems"], [])
        self.assertEqual(body["owned"], [])
        self.assertEqual(
            _execute("SELECT 1 FROM player WHERE user_id = %(id)s", {"id": account["user_id"]}), []
        )

    def test_the_first_save_creates_the_player_and_the_row_and_only_changes_what_was_sent(self):
        account = self._user()

        response = self._patch(account, {"dimPercent": 50, "bio": "  Jogo Magic  "})

        body = response.json()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            (body["dimPercent"], body["bio"], body["motion"]), (50, "Jogo Magic", "live")
        )
        row = _execute(
            "SELECT c.dim_percent, c.bio FROM player_customization c "
            "JOIN player p ON p.id = c.player_id WHERE p.user_id = %(id)s",
            {"id": account["user_id"]},
        )
        self.assertEqual((row[0]["dim_percent"], row[0]["bio"]), (50, "Jogo Magic"))

    def test_a_second_partial_save_keeps_what_the_first_set(self):
        account = self._user(coins=0)
        self._patch(account, {"accent": 2, "motion": "calm"})

        body = self._patch(account, {"dimPercent": 10}).json()

        self.assertEqual((body["accent"], body["motion"], body["dimPercent"]), (2, "calm", 10))

    def test_equips_a_possession_of_his_own_and_unequips_with_null(self):
        account = self._user(coins=1000)
        bought = self._buy(account, "steel-border").json()
        self._patch(account, {"border": None})

        body = self._patch(account, {"border": bought["playerItemId"]}).json()
        cleared = self._patch(account, {"border": None}).json()

        self.assertEqual(body["equipped"]["border"]["slug"], "steel-border")
        self.assertIsNone(cleared["equipped"]["border"])

    def test_the_response_of_the_patch_is_the_body_of_the_get(self):
        account = self._user(coins=1000)
        self._buy(account, "steel-title")

        patched = self._patch(account, {"motion": "still"}).json()
        read = self.client.get(self.URL, headers=account["headers"]).json()

        self.assertEqual(patched, read)

    def test_a_possession_of_somebody_else_is_404_and_nothing_changes(self):
        mine, theirs = self._user(coins=1000), self._user(coins=1000)
        other = self._buy(theirs, "steel-border").json()["playerItemId"]

        response = self._patch(mine, {"border": other, "accent": 1})

        self.assertEqual(response.status_code, 404)
        self.assertEqual(self.client.get(self.URL, headers=mine["headers"]).json()["accent"], 0)

    def test_the_name_read_is_the_one_of_the_player_not_the_one_of_the_account(self):
        account = self._user(coins=0)

        body = self.client.get(self.URL, headers=account["headers"]).json()
        saved = self._patch(account, {"accent": 1}).json()

        self.assertTrue(account["player_name"].startswith("Jogador"))
        self.assertEqual(body["name"], account["player_name"])
        self.assertEqual(saved["name"], account["player_name"])

    def test_null_where_there_is_nothing_to_clear_is_422_and_nothing_is_written(self):
        """Before: a 500 in four of them and a NULL name in the fifth"""
        account = self._user(coins=0)
        self._patch(account, {"dimPercent": 50, "accent": 2, "motion": "calm"})
        before = self.client.get(self.URL, headers=account["headers"]).json()

        for field in ("name", "dimPercent", "accent", "motion", "showcases"):
            with self.subTest(field):
                response = self._patch(account, {field: None})

                self.assertEqual(response.status_code, 422)

        after = self.client.get(self.URL, headers=account["headers"]).json()
        self.assertEqual(after, before)
        self.assertEqual((after["name"], after["dimPercent"]), (account["player_name"], 50))

    def test_null_still_clears_the_bio_the_emblems_the_slots_and_the_favorite(self):
        account = self._user(coins=100000)
        self._buy(account, "steel-emblem")
        self._buy(account, "steel-border")
        self._patch(account, {"bio": "oi"})

        response = self._patch(
            account,
            {"bio": None, "emblems": None, "border": None, "favoriteDecklistId": None},
        )

        body = response.json()
        self.assertEqual(response.status_code, 200)
        self.assertIsNone(body["bio"])
        self.assertEqual(body["equipped"]["emblems"], [])
        self.assertIsNone(body["equipped"]["border"])

    def test_a_name_or_a_bio_with_invisible_characters_is_422_and_the_name_stays(self):
        account = self._user(coins=0)
        zero_width, override, nel = chr(0x200B), chr(0x202E), chr(0x85)

        for body in (
            {"name": zero_width * 2},
            {"name": "ab" + override},
            {"name": nel + "ab"},
            {"name": "a" + zero_width + "b"},
            {"bio": "oi" + override},
        ):
            with self.subTest(body=body):
                self.assertEqual(self._patch(account, body).status_code, 422)

        self.assertEqual(
            _execute("SELECT name FROM player WHERE id = %(id)s", {"id": account["player_id"]})[0][
                "name"
            ],
            account["player_name"],
        )

    def test_a_name_or_a_bio_that_prints_as_nothing_is_422_and_the_profile_is_unchanged(self):
        account = self._user(coins=0)
        self._patch(account, {"bio": "antes", "accent": 1})
        before = self.client.get(self.URL, headers=account["headers"]).json()

        for body in (
            {"name": chr(0x3164) * 2},  # Hangul fillers: a letter that prints as blank
            {"name": chr(0x2800) * 2},  # braille blank
            {"name": "a" + chr(0xFE0F)},  # one letter and a variation selector
            {"bio": chr(0xFE0F) * 2},  # not empty, with nothing to see
            {"bio": chr(0x85) + "ab"},  # NEL at the edge, where the trim would hide it
        ):
            with self.subTest(body=body):
                self.assertEqual(self._patch(account, body).status_code, 422)

        self.assertEqual(self.client.get(self.URL, headers=account["headers"]).json(), before)
        self.assertEqual(
            _execute("SELECT name FROM player WHERE id = %(id)s", {"id": account["player_id"]})[0][
                "name"
            ],
            account["player_name"],
        )

    def test_a_lone_surrogate_in_the_bio_is_422_and_the_profile_is_unchanged(self):
        """Raw JSON: the escape is what a client can send, and it used to end in a 500"""
        account = self._user(coins=0)
        self._patch(account, {"bio": "antes"})
        before = self.client.get(self.URL, headers=account["headers"]).json()

        response = self.client.patch(
            self.URL,
            headers={**account["headers"], "Content-Type": "application/json"},
            content=b'{"bio": "ab\\ud800"}',
        )

        self.assertEqual(response.status_code, 422)
        self.assertEqual(self.client.get(self.URL, headers=account["headers"]).json(), before)

    def test_an_accented_name_and_a_compound_emoji_are_saved(self):
        account = self._user(coins=0)
        family = chr(0x1F469) + chr(0x200D) + chr(0x1F469) + chr(0x200D) + chr(0x1F467)

        for name in ("João", "Ana Lú", "Ana " + family):
            with self.subTest(name=name):
                response = self._patch(account, {"name": name})

                self.assertEqual((response.status_code, response.json()["name"]), (200, name))

    def test_a_save_of_the_bio_alone_keeps_the_emblems_and_the_other_slots(self):
        account = self._user(coins=100000)
        first = self._buy(account, "steel-emblem").json()["playerItemId"]
        second = self._buy(account, "crystal-emblem").json()["playerItemId"]
        self._buy(account, "steel-border")

        body = self._patch(account, {"bio": "so a bio"}).json()

        self.assertEqual([e["playerItemId"] for e in body["equipped"]["emblems"]], [first, second])
        self.assertEqual(body["equipped"]["border"]["slug"], "steel-border")
        self.assertEqual(body["bio"], "so a bio")

    def test_zero_is_saved_in_the_dim_percent_and_in_the_accent(self):
        account = self._user(coins=0)
        self._patch(account, {"dimPercent": 60, "accent": 2})

        body = self._patch(account, {"dimPercent": 0, "accent": 0}).json()
        read = self.client.get(self.URL, headers=account["headers"]).json()

        self.assertEqual((body["dimPercent"], body["accent"]), (0, 0))
        self.assertEqual((read["dimPercent"], read["accent"]), (0, 0))

    def test_seventeen_showcases_are_422(self):
        account = self._user(coins=0)

        response = self._patch(account, {"showcases": [{"key": "stats", "visible": True}] * 17})

        self.assertEqual(response.status_code, 422)

    def test_the_save_waits_for_the_lock_on_the_player_and_then_reads_what_the_other_wrote(self):
        """Another connection holds the row of the player and writes the bio before letting go.

        The save reads the row of customization under the lock, so it finds that bio and keeps
        it. Without the lock it would read the bio as it was and write it back over the other.
        """
        account = self._user(coins=0)
        self._patch(account, {"accent": 1})
        holder = DbUtils.open()
        done = threading.Event()
        answers = []

        def save():
            answers.append(self._patch_with(account, {"accent": 2}, TestClient(app)))
            done.set()

        try:
            with holder.cursor() as cur:
                cur.execute(
                    "SELECT id FROM player WHERE id = %(id)s FOR UPDATE",
                    {"id": account["player_id"]},
                )
            thread = threading.Thread(target=save)
            thread.start()

            self.assertFalse(done.wait(timeout=1.5), "the save went through a locked row")
            with holder.cursor() as cur:
                cur.execute(
                    "UPDATE player_customization SET bio = 'from the other' "
                    "WHERE player_id = %(id)s",
                    {"id": account["player_id"]},
                )
            holder.commit()
            self.assertTrue(done.wait(timeout=30))
            thread.join(timeout=30)
        finally:
            holder.close()

        self.assertEqual(answers[0].status_code, 200)
        body = self.client.get(self.URL, headers=account["headers"]).json()
        self.assertEqual((body["accent"], body["bio"]), (2, "from the other"))

    def test_a_title_saved_while_an_emblem_is_bought_loses_neither(self):
        """Both read-modify-write the same row of customization, under the same player lock"""
        for _ in range(3):
            account = self._user(coins=1000)
            self._buy(account, "steel-title")

            answers = self._together(
                lambda client, acc=account: self._buy(acc, "steel-emblem", client=client),
                lambda client, acc=account: self._patch_with(acc, {"title": None}, client),
            )

            mine = self.client.get(self.URL, headers=account["headers"]).json()
            self.assertEqual(sorted(r.status_code for r in answers), [200, 200])
            self.assertEqual([e["slug"] for e in mine["equipped"]["emblems"]], ["steel-emblem"])
            self.assertIsNone(mine["equipped"]["title"])

    @staticmethod
    def _together(*calls) -> list:
        """Run each call on a thread and a client of its own, released at the same instant."""
        barrier = threading.Barrier(len(calls))
        answers = []

        def run(call):
            barrier.wait(timeout=30)
            answers.append(call(TestClient(app)))

        threads = [threading.Thread(target=run, args=(call,)) for call in calls]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=60)

        return answers

    def test_a_possession_that_does_not_exist_is_404(self):
        account = self._user(coins=0)

        self.assertEqual(self._patch(account, {"title": 999_999_999}).status_code, 404)

    def test_a_possession_of_the_wrong_kind_is_422_wrong_kind(self):
        account = self._user(coins=1000)
        frame = self._buy(account, "steel-frame").json()["playerItemId"]

        response = self._patch(account, {"border": frame})

        self.assertEqual(response.status_code, 422)
        self.assertEqual(response.json()["resultData"]["reason"], "wrong_kind")

    def test_up_to_three_emblems_in_order_and_four_are_422(self):
        account = self._user(coins=100000)
        ids = [
            self._buy(account, slug).json()["playerItemId"]
            for slug in ("steel-emblem", "crystal-emblem", "royal-emblem", "pixel-emblem")
        ]

        ordered = self._patch(account, {"emblems": [ids[2], ids[0], ids[1]]})
        too_many = self._patch(account, {"emblems": ids})
        repeated = self._patch(account, {"emblems": [ids[0], ids[0]]})

        self.assertEqual(
            [e["playerItemId"] for e in ordered.json()["equipped"]["emblems"]],
            [ids[2], ids[0], ids[1]],
        )
        self.assertEqual(too_many.status_code, 422)
        self.assertEqual(too_many.json()["resultData"]["reason"], "too_many_emblems")
        self.assertEqual(repeated.status_code, 422)

    def test_an_emblem_of_somebody_else_is_404(self):
        mine, theirs = self._user(coins=0), self._user(coins=1000)
        other = self._buy(theirs, "steel-emblem").json()["playerItemId"]

        self.assertEqual(self._patch(mine, {"emblems": [other]}).status_code, 404)

    def test_showcases_must_hold_the_four_keys_once(self):
        account = self._user(coins=0)
        order = ["results", "stats", "emblems", "decklist"]

        def showcases(keys, hidden=None):
            return {"showcases": [{"key": k, "visible": k != hidden} for k in keys]}

        ok = self._patch(account, showcases(order, hidden="stats"))
        missing = self._patch(account, showcases(order[:3]))
        repeated = self._patch(account, showcases(order[:3] + ["stats"]))

        self.assertEqual([s["key"] for s in ok.json()["showcases"]], order)
        self.assertFalse(ok.json()["showcases"][1]["visible"])
        for refusal in (missing, repeated):
            self.assertEqual(refusal.status_code, 422)
            self.assertEqual(refusal.json()["resultData"]["reason"], "invalid_showcases")

    def test_name_goes_to_the_player_and_must_have_two_to_thirty_characters(self):
        account = self._user(coins=0)

        ok = self._patch(account, {"name": "  Novo Nome  "})

        self.assertEqual(ok.json()["name"], "Novo Nome")
        self.assertEqual(
            _execute("SELECT name FROM player WHERE id = %(id)s", {"id": account["player_id"]})[0][
                "name"
            ],
            "Novo Nome",
        )
        for name in (" a ", "x" * 31, "  "):
            with self.subTest(name=name):
                self.assertEqual(self._patch(account, {"name": name}).status_code, 422)

    def test_a_blank_bio_clears_it_and_a_long_one_is_422(self):
        account = self._user(coins=0)
        self._patch(account, {"bio": "oi"})

        cleared = self._patch(account, {"bio": "   "}).json()

        self.assertIsNone(cleared["bio"])
        self.assertEqual(self._patch(account, {"bio": "x" * 161}).status_code, 422)
        self.assertEqual(self._patch(account, {"bio": "x" * 160}).status_code, 200)

    def test_the_favorite_decklist_must_be_his_own(self):
        mine, theirs = self._user(coins=0), self._user(coins=0)
        [deck] = _execute(
            "INSERT INTO saved_decklist (player_id, game, name, created_at, updated_at) "
            "VALUES (%(p)s, 'magic', 'Deck', now(), now()) RETURNING id",
            {"p": theirs["player_id"]},
        )
        # The purge of the suite deletes the decklist and the row that points at it goes with
        # the player, so there is nothing to undo here.

        refused = self._patch(mine, {"favoriteDecklistId": deck["id"]})
        own = self._patch(theirs, {"favoriteDecklistId": deck["id"]})
        cleared = self._patch(theirs, {"favoriteDecklistId": None})

        self.assertEqual(refused.status_code, 404)
        self.assertEqual(own.json()["favoriteDecklistId"], deck["id"])
        self.assertIsNone(cleared.json()["favoriteDecklistId"])

    def test_deleting_the_favorite_decklist_clears_the_setting(self):
        account = self._user(coins=0)
        [deck] = _execute(
            "INSERT INTO saved_decklist (player_id, game, name, created_at, updated_at) "
            "VALUES (%(p)s, 'magic', 'Deck', now(), now()) RETURNING id",
            {"p": account["player_id"]},
        )
        self._patch(account, {"favoriteDecklistId": deck["id"]})

        _execute("DELETE FROM saved_decklist WHERE id = %(id)s", {"id": deck["id"]})

        mine = self.client.get(self.URL, headers=account["headers"]).json()
        self.assertIsNone(mine["favoriteDecklistId"])

    def test_values_out_of_range_are_422(self):
        account = self._user(coins=0)

        for body in ({"dimPercent": 81}, {"accent": 3}, {"motion": "wild"}):
            with self.subTest(body=body):
                self.assertEqual(self._patch(account, body).status_code, 422)

    def test_an_organizer_cannot_save_and_has_no_screen(self):
        headers = auth_header(ORGANIZER_EMAIL)

        refused = self.client.patch(self.URL, headers=headers, json={"accent": 1})
        self.assertEqual(refused.status_code, 403)
        self.assertEqual(self.client.get(self.URL, headers=headers).status_code, 404)

    def test_no_token_is_401(self):
        self.assertEqual(self.client.get(self.URL).status_code, 401)
        self.assertEqual(self.client.patch(self.URL, json={}).status_code, 401)


class TestPublicTextE2E(CustomizationE2ETestCase):
    """The name and the bio of the profile: the swear word first, and nothing saved when refused"""

    URL = "/players/me/customization"

    def _refused(self, body: dict):
        account = self._user(coins=0)
        before = self.client.get(self.URL, headers=account["headers"]).json()
        response = self.client.patch(self.URL, headers=account["headers"], json=body)
        after = self.client.get(self.URL, headers=account["headers"]).json()

        self.assertEqual(before, after)

        return response

    def test_an_offensive_bio_is_422_with_the_type_and_the_loc_of_the_bio(self):
        response = self._refused({"bio": "Heil Hitler white power 1488"})

        self.assertEqual(response.status_code, 422, response.text)
        (detail,) = response.json()["detail"]
        self.assertEqual((detail["type"], detail["loc"]), ("offensive_name", ["body", "bio"]))

    def test_a_swear_word_hidden_by_a_line_separator_answers_with_the_swear_word(self):
        response = self._refused({"name": "Maria\u2028Puta"})

        self.assertEqual(response.status_code, 422, response.text)
        self.assertEqual(response.json()["detail"][0]["type"], "offensive_name")

    def test_a_tab_in_the_name_is_the_sentence_of_the_invisible_character(self):
        response = self._refused({"name": "Maria\tSilva"})

        self.assertEqual(response.status_code, 422, response.text)
        self.assertEqual(response.json()["detail"][0]["type"], "hidden_characters")

    def test_a_name_past_the_limit_is_string_too_long_with_the_limit(self):
        response = self._refused({"name": "a" * 60})

        self.assertEqual(response.status_code, 422, response.text)
        detail = response.json()["detail"][0]
        self.assertEqual((detail["type"], detail["ctx"]), ("string_too_long", {"max_length": 30}))

    def test_a_bio_past_the_limit_is_string_too_long_with_the_limit(self):
        response = self._refused({"bio": "x" * 500})

        self.assertEqual(response.status_code, 422, response.text)
        detail = response.json()["detail"][0]
        self.assertEqual((detail["type"], detail["ctx"]), ("string_too_long", {"max_length": 160}))

    def test_a_bio_with_a_line_break_is_saved_as_one_line(self):
        account = self._user(coins=0)

        response = self.client.patch(
            self.URL, headers=account["headers"], json={"bio": "Jogo TCG.\nMoro em Cuiab\u00e1."}
        )

        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["bio"], "Jogo TCG. Moro em Cuiab\u00e1.")

    def test_a_bio_takes_the_marks_of_direction_and_turns_a_line_separator_into_a_space(self):
        account = self._user(coins=0)

        for bio, expected in (
            ("x\u200ey", "x\u200ey"),
            ("x\u200fy", "x\u200fy"),
            ("x\u2028y", "x y"),
            ("x\u2029y", "x y"),
        ):
            with self.subTest(bio=ascii(bio)):
                response = self.client.patch(
                    self.URL, headers=account["headers"], json={"bio": bio}
                )

                self.assertEqual(response.status_code, 200, response.text)
                self.assertEqual(response.json()["bio"], expected)

    def test_a_row_of_tags_in_a_bio_and_in_a_name_is_hidden_characters(self):
        tags = "".join(chr(0xE0000 + ord(letter)) for letter in "hitler")

        for body in ({"bio": "Oi " + tags}, {"name": "Maria " + tags}):
            with self.subTest(body=list(body)):
                response = self._refused(body)

                self.assertEqual(response.status_code, 422, response.text)
                self.assertEqual(response.json()["detail"][0]["type"], "hidden_characters")

    def test_a_name_of_the_limit_with_blanks_around_it_is_taken(self):
        account = self._user(coins=0)

        response = self.client.patch(
            self.URL, headers=account["headers"], json={"name": "  " + "a" * 30 + "  "}
        )

        self.assertEqual(response.status_code, 200, response.text)

    def test_a_bio_with_a_nul_or_a_bidi_override_is_hidden_characters(self):
        for bio in ("x\x00y", "ab\u202ecd"):
            with self.subTest(bio=ascii(bio)):
                response = self._refused({"bio": bio})

                self.assertEqual(response.status_code, 422, response.text)
                self.assertEqual(response.json()["detail"][0]["type"], "hidden_characters")

    def test_a_name_with_no_letter_or_number_is_422(self):
        for name in ("\ufdfa" * 20, "!!!!!", "\U0001f525" * 5):
            with self.subTest(name=ascii(name)):
                response = self._refused({"name": name})

                self.assertEqual(response.status_code, 422, response.text)


class TestAvatarE2E(CustomizationE2ETestCase):
    """The photo"""

    def _put(self, account: dict, content: bytes, content_type: str):
        return self.client.put(
            "/players/me/avatar",
            headers=account["headers"],
            files={"file": ("photo", content, content_type)},
        )

    @staticmethod
    def _photo(account: dict, extension: str) -> Path:
        player_id = account["player_id"]

        return Path(os.environ["MEDIA_DIR"]) / "players" / f"{player_id}.{extension}"

    def test_upload_then_read_it_back_with_the_right_type(self):
        account = self._user(coins=0)

        response = self._put(account, PNG, "image/png")
        read = self.client.get(self._avatar_url(account))

        self.assertEqual(response.status_code, 204)
        self.assertEqual(
            (read.status_code, read.headers["content-type"], read.content),
            (200, "image/png", PNG),
        )
        mine = self.client.get("/players/me/customization", headers=account["headers"]).json()
        self.assertTrue(mine["hasAvatar"])
        self.assertGreater(mine["avatarVersion"], 0)

    def test_the_photo_is_public_without_a_token(self):
        account = self._user(coins=0)
        self._put(account, JPEG, "image/jpeg")

        read = TestClient(app).get(self._avatar_url(account))

        self.assertEqual((read.status_code, read.headers["content-type"]), (200, "image/jpeg"))

    def test_the_upload_creates_the_player_of_a_user_who_has_none(self):
        account = self._user()

        self.assertEqual(self._put(account, WEBP, "image/webp").status_code, 204)
        self.assertEqual(len(self._players_of(account)), 1)

    def test_a_new_format_replaces_the_old_file_and_changes_the_version(self):
        account = self._user(coins=0)
        self._put(account, PNG, "image/png")
        before = self.client.get("/players/me/customization", headers=account["headers"]).json()
        _execute("SELECT pg_sleep(0.05)")

        self._put(account, WEBP, "image/webp")

        after = self.client.get("/players/me/customization", headers=account["headers"]).json()
        read = self.client.get(self._avatar_url(account))
        self.assertFalse(self._photo(account, "png").exists())
        # The file is written again from its pixels, in the format it came in
        self.assertEqual(read.headers["content-type"], "image/webp")
        self.assertEqual(read.content[:4], b"RIFF")
        self.assertEqual(
            cv2.imdecode(numpy.frombuffer(read.content, numpy.uint8), 1).shape,
            cv2.imdecode(numpy.frombuffer(WEBP, numpy.uint8), 1).shape,
        )
        self.assertGreater(after["avatarVersion"], before["avatarVersion"])

    def test_twenty_two_uploads_in_two_formats_leave_one_file_the_row_points_at(self):
        """The race of the avatar: two formats of the same player at once, the file and the row.

        Eleven at a time is what the moderation holds (1 place and 10 waiting): the twelfth is
        turned away with a 503 on purpose, which another test covers. The first upload, before the
        threads, loads the model.
        """
        account = self._user(coins=0)
        statuses = []
        readings = []
        jpeg = plain_image(".jpg")
        first = self.client.put(
            "/players/me/avatar",
            headers=account["headers"],
            files={"file": ("p", PNG, "image/png")},
        )
        self.assertEqual(first.status_code, 204, first.text)

        def upload(index: int) -> None:
            content_type, content = (("image/png", PNG), ("image/jpeg", jpeg))[index % 2]
            statuses.append(
                TestClient(app)
                .put(
                    "/players/me/avatar",
                    headers=account["headers"],
                    files={"file": ("photo", content, content_type)},
                )
                .status_code
            )
            readings.append(TestClient(app).get(self._avatar_url(account)).status_code)

        for _ in range(2):
            threads = [threading.Thread(target=upload, args=(index,)) for index in range(11)]

            for thread in threads:
                thread.start()

            for thread in threads:
                thread.join()

        folder = Path(os.environ["MEDIA_DIR"]) / "players"
        prefix = str(account["player_id"]) + "."
        mine = [path.name for path in folder.iterdir() if path.name.startswith(prefix)]

        self.assertEqual(statuses, [204] * 22)
        self.assertEqual(len(mine), 1, mine)
        self.assertEqual(set(readings), {200})
        self.assertEqual(self.client.get(self._avatar_url(account)).status_code, 200)

    def test_a_png_with_the_bytes_of_a_text_is_415_and_changes_nothing(self):
        account = self._user(coins=0)
        self._put(account, PNG, "image/png")

        response = self._put(account, b"this is plain text, not an image", "image/png")

        self.assertEqual(response.status_code, 415)
        self.assertEqual(response.json()["resultData"]["reason"], "invalid_format")
        self.assertEqual(self.client.get(self._avatar_url(account)).content, PNG)

    def test_a_type_that_is_not_accepted_is_415(self):
        account = self._user(coins=0)

        self.assertEqual(self._put(account, b"GIF89a" + b"0" * 64, "image/gif").status_code, 415)

    def test_more_than_two_megabytes_is_413(self):
        account = self._user(coins=0)

        response = self._put(account, PNG + b"0" * (2 * 1024 * 1024), "image/png")

        self.assertEqual(response.status_code, 413)
        self.assertEqual(response.json()["resultData"]["reason"], "too_large")

    def test_delete_removes_the_file_and_the_flag_and_is_204_even_with_no_photo(self):
        account = self._user(coins=0)
        self._put(account, PNG, "image/png")

        first = self.client.delete("/players/me/avatar", headers=account["headers"])
        again = self.client.delete("/players/me/avatar", headers=account["headers"])

        self.assertEqual((first.status_code, again.status_code), (204, 204))
        self.assertFalse(self._photo(account, "png").exists())
        self.assertEqual(self.client.get(self._avatar_url(account)).status_code, 404)
        self.assertFalse(
            self.client.get("/players/me/customization", headers=account["headers"]).json()[
                "hasAvatar"
            ]
        )

    def test_delete_of_a_user_with_no_player_is_204(self):
        account = self._user()

        response = self.client.delete("/players/me/avatar", headers=account["headers"])
        self.assertEqual(response.status_code, 204)

    def test_the_photo_of_a_player_without_one_or_that_does_not_exist_is_404(self):
        account = self._user(coins=0)

        self.assertEqual(self.client.get(self._avatar_url(account)).status_code, 404)
        self.assertEqual(self.client.get("/players/999999999/avatar").status_code, 404)

    def _against_a_held_player(self, account: dict, send) -> tuple:
        """Another connection holds the row of a new player and then writes its customization.

        `send` makes the request under test on a client of its own. The other connection locks
        the player, waits for the request to be on its way, writes the first row of customization
        (the bio) and commits: the order a purchase or a save of the profile has. A request that
        writes the same row without taking the lock first meets that one halfway, and Postgres
        gives up on one of the two (`deadlock detected`).

        Returns:
            tuple: the answer of the request, the errors of the other connection and the final row
        """
        player_id = account["player_id"]
        holder = DbUtils.open()
        repo = CustomizationRepository(connection=holder)
        answers, errors, done = [], [], threading.Event()

        def request():
            answers.append(send(TestClient(app)))
            done.set()

        repo.lock_player(player_id)
        thread = threading.Thread(target=request)
        thread.start()

        went_through = done.wait(timeout=0.5)

        try:
            repo.save_customization(PlayerCustomization(player_id=player_id, bio="from the other"))
            repo.commit()
        except Exception as exc:  # pylint: disable=broad-exception-caught
            errors.append(repr(exc))
        finally:
            holder.close()

        thread.join(timeout=60)
        self.assertFalse(went_through, "the request went through a locked player")
        row = _execute(
            "SELECT avatar_ext, bio FROM player_customization WHERE player_id = %(id)s",
            {"id": player_id},
        )

        return answers, errors, row

    def test_a_new_player_uploading_while_another_connection_writes_does_not_deadlock(self):
        """Before: the upload wrote the row without the lock of the player, and one of the two
        died with `deadlock detected` (a 500 for the upload, or an error in the other)"""
        account = self._user(coins=0)

        answers, errors, row = self._against_a_held_player(
            account,
            lambda client: client.put(
                "/players/me/avatar",
                headers=account["headers"],
                files={"file": ("photo", PNG, "image/png")},
            ),
        )

        self.assertEqual(errors, [])
        self.assertEqual([a.status_code for a in answers], [204])
        self.assertEqual([(r["avatar_ext"], r["bio"]) for r in row], [("png", "from the other")])

    def test_a_new_player_deleting_while_another_connection_writes_does_not_deadlock(self):
        account = self._user(coins=0)

        answers, errors, row = self._against_a_held_player(
            account,
            lambda client: client.delete("/players/me/avatar", headers=account["headers"]),
        )

        self.assertEqual(errors, [])
        self.assertEqual([a.status_code for a in answers], [204])
        self.assertEqual([(r["avatar_ext"], r["bio"]) for r in row], [(None, "from the other")])

    def test_saving_the_profile_does_not_undo_the_photo(self):
        account = self._user(coins=0)
        self._put(account, PNG, "image/png")

        body = self.client.patch(
            "/players/me/customization", headers=account["headers"], json={"accent": 1}
        ).json()

        self.assertTrue(body["hasAvatar"])

    def test_the_route_of_the_public_profile_still_answers(self):
        account = self._user(coins=0)

        self.assertEqual(self.client.get("/players/" + str(account["player_id"])).status_code, 200)

    def test_an_organizer_cannot_upload(self):
        response = self.client.put(
            "/players/me/avatar",
            headers=auth_header(ORGANIZER_EMAIL),
            files={"file": ("photo", PNG, "image/png")},
        )

        self.assertEqual(response.status_code, 403)
