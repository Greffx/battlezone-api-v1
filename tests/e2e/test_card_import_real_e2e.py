"""
@module e2e.test_card_import_real_e2e

End-to-end of the improvements of the import of BP-58, against the real card
APIs: the Yu-Gi-Oh! list over in two sections, the One Piece list by card code
with its Leader, and a real Lorcana export by "Name - Version". The other
import suite seeds the cache and forbids the API; this one needs it.

The cards and the terms these lists touch are taken out of the card cache
before each test, so the lookup really goes to the API, and put back after it:
a stale empty term (the dash of Lorcana used to leave one) would otherwise
answer for the fix. Skips when there is no Postgres.
"""

import gc
import unittest
from unittest import TestCase

from fastapi.testclient import TestClient

from main import app
from utils.sql_db_utils import DbUtils

from tests.e2e.catalog_support import put_aside, restore
from tests.e2e.e2e_support import PLAYER_EMAIL, auth_header, database_available, table_exists

HAS_CARD_TABLES = (
    database_available() and table_exists("card") and table_exists("card_search")
)

CARD_COLUMNS = "game, api_id, name, image_url, type, set_name, lang, name_en, fetched_at"


class _CacheGuard:
    """Takes the rows of a few cards and terms out of the cache, and puts them back.

    Args:
        game (str): game of the rows
        api_ids (list[str]): ids of the cards to take out
        terms (list[str]): search terms to take out, in any language
    """

    def __init__(self, game: str, api_ids: list[str], terms: list[str]):
        self._game = game
        self._api_ids = api_ids
        self._terms = terms
        self._cards: list[dict] = []
        self._searches: list[dict] = []
        self._demoted: list[dict] = []

    def _run(self, work):
        """Run work(cursor) on a connection of its own and commit."""
        connection = DbUtils.connect()

        try:
            with connection.cursor() as cur:
                result = work(cur)
            connection.commit()

            return result
        finally:
            connection.close()

    @staticmethod
    def _set_complete(cur, searches: list[dict], complete: bool) -> None:
        """Set the flag of searches, found by game, term and language."""
        for search in searches:
            cur.execute(
                "UPDATE card_search SET complete = %(complete)s "
                "WHERE game = %(game)s AND term = %(term)s AND lang = %(lang)s",
                {**search, "complete": complete},
            )

    def _delete(self, cur) -> None:
        """Delete the rows by equality of game, id and term."""
        cur.execute(
            "DELETE FROM card WHERE game = %(game)s AND api_id = ANY(%(ids)s)",
            {"game": self._game, "ids": self._api_ids},
        )
        cur.execute(
            "DELETE FROM card_search WHERE game = %(game)s AND term = ANY(%(terms)s)",
            {"game": self._game, "terms": self._terms},
        )

    def take_out(self) -> None:
        """Remember the rows, then delete them.

        A complete search of a shorter term inside one of the terms would answer it from
        the database (BP-61) once the cards are gone: those searches are marked as not
        complete while the test runs, and put back as they were.
        """

        def work(cur):
            cur.execute(
                f"SELECT {CARD_COLUMNS} FROM card WHERE game = %(game)s AND api_id = ANY(%(ids)s)",
                {"game": self._game, "ids": self._api_ids},
            )
            self._cards = cur.fetchall()
            cur.execute(
                "SELECT game, term, lang, searched_at, complete FROM card_search "
                "WHERE game = %(game)s AND term = ANY(%(terms)s)",
                {"game": self._game, "terms": self._terms},
            )
            self._searches = cur.fetchall()
            cur.execute(
                "SELECT game, term, lang FROM card_search WHERE game = %(game)s AND complete "
                "AND NOT term = ANY(%(terms)s) "
                "AND EXISTS "
                "(SELECT 1 FROM unnest(%(terms)s::text[]) AS t WHERE strpos(t, term) > 0)",
                {"game": self._game, "terms": self._terms},
            )
            self._demoted = cur.fetchall()
            self._set_complete(cur, self._demoted, False)
            self._delete(cur)

        self._run(work)

    def put_back(self) -> None:
        """Delete what the test stored for the same keys, then restore the saved rows."""

        def work(cur):
            self._delete(cur)

            for card in self._cards:
                cur.execute(
                    f"INSERT INTO card ({CARD_COLUMNS}) VALUES "
                    "(%(game)s, %(api_id)s, %(name)s, %(image_url)s, %(type)s, %(set_name)s, "
                    "%(lang)s, %(name_en)s, %(fetched_at)s)",
                    card,
                )

            for search in self._searches:
                cur.execute(
                    "INSERT INTO card_search (game, term, lang, searched_at, complete) "
                    "VALUES (%(game)s, %(term)s, %(lang)s, %(searched_at)s, %(complete)s)",
                    search,
                )

            self._set_complete(cur, self._demoted, True)

        self._run(work)


CATALOG_BACKUP = "card_catalog_bak_e2e_import"


@unittest.skipUnless(HAS_CARD_TABLES, "needs a live database with the card cache")
class _ImportCase(TestCase):
    """The base of the suites: a client, a player, and the cache guard of the game."""

    game = ""
    api_ids: list[str] = []
    terms: list[str] = []

    def setUp(self):
        self.addCleanup(gc.collect)
        self.client = TestClient(app)
        self.player = auth_header(PLAYER_EMAIL)
        guard = _CacheGuard(self.game, self.api_ids, self.terms)
        guard.take_out()
        self.addCleanup(guard.put_back)
        # With the catalogs loaded the import answers from them and never asks the API, which is
        # what these tests are about: no catalog rows while they run, given back at the end.
        put_aside(CATALOG_BACKUP)
        self.addCleanup(restore, CATALOG_BACKUP, "TRUE")

    def _import(self, text: str):
        """POST the list as the player."""
        return self.client.post(
            "/cards/import", json={"game": self.game, "text": text}, headers=self.player
        )


class TestYugiohOverInTwoSections(_ImportCase):
    """A Main of 61 and an Extra of 16: both sections are named in one answer"""

    game = "yugioh"
    terms = ["dark magician", "dark magician girl"]
    api_ids = ["46986414", "38033121"]

    def test_both_sections_over_are_listed(self):
        """422 import_over_limit with the first at the top and `over` with the two"""
        response = self._import("61 Dark Magician\nExtra\n16 Dark Magician Girl")

        self.assertEqual(response.status_code, 422, response.text)
        result = response.json()["resultData"]
        self.assertEqual(result["reason"], "import_over_limit")
        self.assertEqual(
            result["details"],
            {
                "section": "main",
                "limit": 60,
                "count": 61,
                "over": [
                    {"section": "main", "limit": 60, "count": 61},
                    {"section": "extra", "limit": 15, "count": 16},
                ],
            },
        )


class TestOnePieceByCode(_ImportCase):
    """The list of OPTCGSim: counts glued to the card code, and the Leader apart"""

    game = "one_piece"
    # Leader, then twelve cards of four copies and one of two: the 50 of the Main.
    codes = [f"OP01-{number:03d}" for number in (4, 5, 6, 13, 14, 16, 17, 24, 25, 26, 27, 30)]
    api_ids = ["OP01-001", "OP01-029", "ST01-001", *codes]

    def _list(self, extra: str = "") -> str:
        """The export: the Leader, four copies of twelve cards and two of one more."""
        lines = ["1xOP01-001", *(f"4x{code}" for code in self.codes), "2xOP01-029"]

        return "\n".join(lines) + extra

    def test_a_leader_and_fifty_cards_enter_whole(self):
        """Every code is read at its exact printing, the Leader does not count in the 50"""
        response = self._import(self._list())

        self.assertEqual(response.status_code, 200, response.text)
        cards = response.json()["cards"]
        self.assertEqual(response.json()["notFound"], [])
        self.assertEqual(
            [card["apiId"] for card in cards], ["OP01-001", *self.codes, "OP01-029"]
        )
        self.assertEqual(sum(card["qty"] for card in cards), 51)
        self.assertEqual(cards[0]["name"], "Roronoa Zoro (001)")

    def test_a_main_of_fifty_two_is_refused(self):
        """One more Leader-less copy past the 50: 422 with the count of the Main"""
        response = self._import(self._list("\n2xOP01-016"))

        self.assertEqual(response.status_code, 422, response.text)
        result = response.json()["resultData"]
        self.assertEqual(result["reason"], "import_over_limit")
        self.assertEqual(
            (result["details"]["section"], result["details"]["limit"], result["details"]["count"]),
            ("main", 50, 52),
        )

    def test_two_leaders_are_refused(self):
        """A second Leader (Luffy of the starter deck, found in the decks list)"""
        response = self._import("1xOP01-001\n1xST01-001")

        self.assertEqual(response.status_code, 422, response.text)
        self.assertEqual(
            response.json()["resultData"]["details"],
            {
                "section": "leader",
                "limit": 1,
                "count": 2,
                "over": [{"section": "leader", "limit": 1, "count": 2}],
            },
        )

    def test_a_name_with_its_code_and_a_code_nobody_has(self):
        """"4 Nami OP01-016" is the printing of the code; OP99-999 is not found"""
        response = self._import("4 Nami OP01-016\n1xOP99-999")

        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(
            [(card["apiId"], card["qty"]) for card in response.json()["cards"]],
            [("OP01-016", 4)],
        )
        self.assertEqual(
            [(line["line"], line["name"]) for line in response.json()["notFound"]],
            [(2, "OP99-999")],
        )


class TestLorcanaRealExport(_ImportCase):
    """An export of Lorcana writes "Name - Version", which Lorcast reads without the dash"""

    game = "lorcana"
    terms = [
        "elsa - snow queen",
        "elsa snow queen",
        "mickey mouse - brave little tailor",
        "mickey mouse brave little tailor",
    ]
    api_ids = ["crd_285e5cadf23a4b2b836effe0550a237a", "crd_e74ef94562b9440e8dd95ada098728d6"]

    def test_the_cards_of_a_real_export_are_found(self):
        """Both lines resolve to their card, with the copies of the line"""
        response = self._import("4 Elsa - Snow Queen\n4 Mickey Mouse - Brave Little Tailor")

        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["notFound"], [])
        self.assertEqual(
            [(card["name"], card["qty"]) for card in response.json()["cards"]],
            [("Elsa - Snow Queen", 4), ("Mickey Mouse - Brave Little Tailor", 4)],
        )
