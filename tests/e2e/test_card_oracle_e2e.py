"""
@module e2e.test_card_oracle_e2e

End-to-end of BP-74, Emenda 5, items B1 and B5, against the real database. No card API is reached
(the HTTP call of the Scryfall client is patched to fail, and the test asserts it was never made).

B1: a Magic card stored in English and in Portuguese (two ids) is answered with the same
`oracleName` by the search and by the import, and the import joins its lines into one.
B5: the cleanup of a refused load keeps a card that a search stamped before the load began.

Everything it writes has `bp74zz` in its id, and is deleted by that literal prefix. The Magic row
of `card_catalog` is put aside and given back. Skips when there is no Postgres or no
`card_catalog`.
"""

import gc
import unittest
from datetime import datetime, timedelta
from unittest import TestCase
from unittest.mock import MagicMock, patch

import requests
from fastapi.testclient import TestClient

from application.domain.enums.card_game import CardGame
from infrastructure.repositories.cards_repository import CardsRepository
from main import app
from utils import datetime_utils
from utils.sql_db_utils import DbUtils

from tests.e2e.catalog_support import _run, put_aside, restore
from tests.e2e.e2e_support import PLAYER_EMAIL, auth_header, table_exists

HAS_TABLES = table_exists("card") and table_exists("card_catalog") and table_exists("card_search")
BACKUP = "card_catalog_bak_oracle_e2e"
ENGLISH = "bp74zz Tavern Swindler"
PORTUGUESE = "bp74zz Vigarista da Taverna"
EN_ID = "bp74zz-oracle-en"
PT_ID = "bp74zz-oracle-pt"
ORACLE = "bp74zz tavern swindler"
SHARP_ID = "bp74zz-oracle-sharp"
LONG_ID = "bp74zz-oracle-200"
LORCANA_PURGE = "DELETE FROM card WHERE game = 'lorcana' AND left(api_id, 6) = 'bp74zz'"
SCRYFALL_GET = "infrastructure.clients.scryfall_client.requests.get"


def _plant_english() -> None:
    """The English card of the game and the English catalog, complete: what a database has
    after the job and before anyone searched the name in Portuguese."""
    moment = datetime_utils.now()
    _run(
        "INSERT INTO card (game, api_id, name, image_url, type, set_name, lang, fetched_at) "
        "VALUES ('magic', %(api_id)s, %(name)s, %(image)s, 'Creature', 'Set', 'en', %(at)s)",
        {
            "api_id": EN_ID, "name": ENGLISH, "at": moment,
            "image": "https://cards.scryfall.io/normal/bp74zz-en.jpg",
        },
    )
    _run(
        "INSERT INTO card_catalog (game, lang, synced_at, cards) VALUES ('magic', 'en', %(at)s, 1)",
        {"at": moment},
    )


def _scryfall(url, params=None, **_):
    """Scryfall: the Portuguese printing for a search in Portuguese, nothing for the rest."""
    response = MagicMock()
    response.headers = {}

    if str((params or {}).get("q", "")).startswith("lang:pt"):
        response.status_code = 200
        response.json.return_value = {
            "has_more": False,
            "data": [
                {
                    "id": PT_ID, "name": ENGLISH, "printed_name": PORTUGUESE, "layout": "normal",
                    "set_name": "Set", "type_line": "Creature",
                    "image_uris": {"normal": "https://cards.scryfall.io/normal/bp74zz-pt.jpg"},
                }
            ],
        }
    else:
        response.status_code = 404

    response.url = url

    return response


def _purge_planted() -> None:
    """Delete the cards and the searches the tests wrote, by equality and by their prefix."""
    _run(
        "DELETE FROM card WHERE game = 'magic' AND api_id = ANY(%(ids)s)",
        {"ids": [EN_ID, PT_ID, SHARP_ID, LONG_ID]},
    )
    _run("DELETE FROM card_search WHERE game = 'magic' AND left(term, 6) = 'bp74zz'")


def _purge_magic() -> None:
    """Delete what the tests wrote, then the catalog row they planted, and give the real one
    back (only the row of the test is deleted: the real one is in `BACKUP` by then)."""
    _purge_planted()
    _run("DELETE FROM card_catalog WHERE game = 'magic'")
    restore(BACKUP)


@unittest.skipUnless(HAS_TABLES, "needs a live database with the card tables")
class TestOracleNameE2E(TestCase):
    """GET /cards/search and POST /cards/import, answered by the database and a fake Scryfall"""

    def setUp(self):
        self.addCleanup(gc.collect)
        self.client = TestClient(app)
        self.player = auth_header(PLAYER_EMAIL)
        restore(BACKUP)
        _purge_planted()
        put_aside(BACKUP, "game = 'magic'")
        self.addCleanup(_purge_magic)
        _plant_english()
        patcher = patch(SCRYFALL_GET, side_effect=_scryfall)
        self.api = patcher.start()
        self.addCleanup(patcher.stop)
        pace = patch("infrastructure.clients.scryfall_client._PACE")
        pace.start()
        self.addCleanup(pace.stop)

    def _import(self, text: str) -> dict:
        response = self.client.post(
            "/cards/import", json={"game": "magic", "text": text}, headers=self.player
        )
        self.assertEqual(response.status_code, 200, response.text)

        return response.json()

    def test_the_search_and_the_import_answer_the_same_card_with_two_ids_and_one_oracle_name(self):
        """The import comes first and takes the English printing (the catalog has no Portuguese);
        then the Portuguese one is stored, the search shows it and the import takes it. Two ids,
        one `oracleName`, so the screen joins them"""
        imported = self._import(f"1 {ENGLISH}")["cards"]
        self.assertEqual([card["apiId"] for card in imported], [EN_ID])
        self.assertEqual(self.api.call_count, 0)

        searched = self.client.get(
            "/cards/search", params={"game": "magic", "q": PORTUGUESE}, headers=self.player
        )
        self.assertEqual(searched.status_code, 200, searched.text)
        [found] = searched.json()

        self.assertEqual(found["apiId"], PT_ID)
        self.assertEqual(found["oracleName"], ORACLE)
        self.assertEqual(imported[0]["oracleName"], ORACLE)

    def test_a_line_in_english_and_one_in_portuguese_are_one_line_of_four(self):
        """`3` of the English name, found in the database, and `1` of the Portuguese one, which
        only the API has: the search stores the printing and the line takes it, and the two
        lines are one (the id, name and picture of the first)"""
        result = self._import(f"3 {ENGLISH}\n1 {PORTUGUESE}")

        self.assertGreaterEqual(self.api.call_count, 1)
        self.assertEqual(
            [
                (card["apiId"], card["name"], card["qty"], card["oracleName"])
                for card in result["cards"]
            ],
            [(EN_ID, ENGLISH, 4, ORACLE)],
        )
        self.assertEqual(result["notFound"], [])
        stored = _run(
            "SELECT api_id FROM card WHERE game = 'magic' AND lang = 'pt' AND api_id = %(id)s",
            {"id": PT_ID},
            fetch=True,
        )
        self.assertEqual(len(stored), 1)

    def test_a_card_whose_oracle_name_the_deck_would_refuse_is_never_answered(self):
        """B3: the source sends a name of 150 `ss`-sharp letters (a key of 300) and one of exactly
        200 letters. The first is not stored nor answered; the second is, and a deck takes back
        what the search gave it"""
        sharp_name = "ß" * 150
        long_name = "bp74zz" + "a" * 194

        def source(url, params=None, **_):
            response = _scryfall(url, params)

            if str((params or {}).get("q", "")).startswith("lang:pt"):
                response.json.return_value["data"] = [
                    {**response.json.return_value["data"][0], "id": api_id, "name": name,
                     "printed_name": f"bp74zz {api_id}"}
                    for api_id, name in ((SHARP_ID, sharp_name), (LONG_ID, long_name))
                ]

            return response

        self.api.side_effect = source
        searched = self.client.get(
            "/cards/search", params={"game": "magic", "q": "bp74zz"}, headers=self.player
        )

        self.assertEqual(searched.status_code, 200, searched.text)
        found = {card["apiId"]: card for card in searched.json()}
        self.assertIn(LONG_ID, found)
        self.assertNotIn(SHARP_ID, found)
        self.assertEqual(len(found[LONG_ID]["oracleName"]), 200)
        stored = _run(
            "SELECT api_id FROM card WHERE game = 'magic' AND api_id = ANY(%(ids)s)",
            {"ids": [SHARP_ID, LONG_ID]},
            fetch=True,
        )
        self.assertEqual([row["api_id"] for row in stored], [LONG_ID])
        self._put_back(found[LONG_ID])

    def _put_back(self, card: dict) -> None:
        """A saved list of Magic takes the card as the search answered it (`oracleName` and all)."""
        created = self.client.post(
            "/players/me/decklists",
            json={"name": "E2E BP74 oracle 200", "game": "magic"},
            headers=self.player,
        )
        self.assertEqual(created.status_code, 201, created.text)
        path = f"/players/me/decklists/{created.json()["id"]}"
        self.addCleanup(self.client.delete, path, headers=self.player)
        body = {
            "apiId": card["apiId"], "name": card["name"], "imageUrl": card["imageUrl"],
            "section": "main", "qty": 1, "oracleName": card["oracleName"],
        }
        saved = self.client.put(path, json={"cards": [body], "savedAt": 5000}, headers=self.player)

        self.assertEqual(saved.status_code, 200, saved.text[:200])

    def test_the_other_games_answer_null(self):
        """A Yu-Gi-Oh! card has no oracle name: the screen joins it by `apiId`"""
        moment = datetime_utils.now()
        _run(
            "INSERT INTO card (game, api_id, name, image_url, type, set_name, lang, fetched_at) "
            "VALUES ('yugioh', 'bp74zz-ygo', 'bp74zz Kuriboh', '', 'T', 'S', 'en', %(at)s)",
            {"at": moment},
        )
        self.addCleanup(_run, "DELETE FROM card WHERE game = 'yugioh' AND api_id = 'bp74zz-ygo'")

        for lang in ("en", "pt"):
            _run(
                "INSERT INTO card_search (game, term, lang, searched_at, complete) "
                "VALUES ('yugioh', 'bp74zz kuriboh', %(lang)s, %(at)s, TRUE)",
                {"lang": lang, "at": moment},
            )

        self.addCleanup(_run, "DELETE FROM card_search WHERE term = 'bp74zz kuriboh'")

        with patch("infrastructure.clients.ygoprodeck_client.requests.get") as get:
            get.side_effect = requests.ConnectionError("no API in the e2e")
            searched = self.client.get(
                "/cards/search",
                params={"game": "yugioh", "q": "bp74zz kuriboh"},
                headers=self.player,
            )

        self.assertEqual(searched.status_code, 200, searched.text)
        self.assertEqual([card["oracleName"] for card in searched.json()], [None])


@unittest.skipUnless(HAS_TABLES, "needs a live database with the card tables")
class TestRefusedLoadKeepsTheRowsOfEarlierSearchesE2E(TestCase):
    """B5: `since=moment` on the cleanup of a refused load"""

    MOMENT = datetime(2001, 2, 3, 4, 5, 6, 123456)

    def setUp(self):
        self.addCleanup(gc.collect)
        self.addCleanup(_run, LORCANA_PURGE)
        _run(LORCANA_PURGE)

    def test_only_the_rows_stamped_by_the_load_itself_go(self):
        """Three rows above the highest id: 10 ms before the moment stays (a search stamped it
        before the load began), the moment itself goes, 3 s after stays"""
        repo = CardsRepository(DbUtils.connect())
        self.addCleanup(repo._conn.close)  # pylint: disable=protected-access
        first_id = repo.last_card_id()
        stamps = {
            "bp74zz-before": self.MOMENT - timedelta(milliseconds=10),
            "bp74zz-own": self.MOMENT,
            "bp74zz-after": self.MOMENT + timedelta(seconds=3),
        }

        for api_id, stamp in stamps.items():
            _run(
                "INSERT INTO card (game, api_id, name, image_url, type, set_name, lang, fetched_at)"
                " VALUES ('lorcana', %(api_id)s, %(api_id)s, '', 'T', 'S', 'en', %(at)s)",
                {"api_id": api_id, "at": stamp},
            )

        deleted = repo.delete_stale_cards(
            CardGame.LORCANA,
            "en",
            before=self.MOMENT + timedelta(microseconds=1),
            limit=100,
            after_id=first_id,
            since=self.MOMENT,
        )

        left = _run(
            "SELECT api_id FROM card WHERE game = 'lorcana' AND left(api_id, 6) = 'bp74zz' "
            "ORDER BY api_id",
            fetch=True,
        )
        self.assertEqual(deleted, 1)
        self.assertEqual([row["api_id"] for row in left], ["bp74zz-after", "bp74zz-before"])
