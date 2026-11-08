"""
@module e2e.test_card_search_e2e

End-to-end of the card search of the deck builder against the real database.
No test reaches a card API: the terms and the cards are seeded in the database,
and the HTTP call of the client is patched — to fail, where the route must not
need it, and to answer a canned body, where it must.

Skips when there is no Postgres or the database has not got changeSet 038.
"""

import gc
import unittest
from datetime import timedelta
from unittest import TestCase
from unittest.mock import MagicMock, patch

import requests
from fastapi.testclient import TestClient

from main import app
from utils import datetime_utils
from utils.sql_db_utils import DbUtils

from tests.e2e.catalog_support import put_aside, restore
from tests.e2e.e2e_support import PLAYER_EMAIL, auth_header, table_exists

HAS_CARD_TABLES = table_exists("card") and table_exists("card_search")

# Literal and unique, so the cleanup deletes by equality and never by pattern.
GAME = "yugioh"
FRESH_TERM = "e2e-zz-fresh"
STALE_TERM = "e2e-zz-stale"
NEW_TERM = "e2e-zz-never"
TERMS = [FRESH_TERM, STALE_TERM, NEW_TERM]
API_IDS = ["e2e-zz-1", "e2e-zz-2", "e2e-zz-3"]

YGO_GET = "infrastructure.clients.ygoprodeck_client.requests.get"


def _seed(term: str, *, days_ago: int, lang: str = "pt", cards: bool = True) -> None:
    """Remember a term and two cards whose names contain it.

    Yu-Gi-Oh! is searched in Portuguese first, so that is the default language.

    Args:
        term (str): normalized term
        days_ago (int): how long ago it was searched
        lang (str): language of the search and of the cards
        cards (bool): whether to store the two cards, or only the term
    """
    moment = datetime_utils.now() - timedelta(days=days_ago)
    connection = DbUtils.connect()

    try:
        with connection.cursor() as cur:
            cur.execute(
                "INSERT INTO card_search (game, term, lang, searched_at) "
                "VALUES (%(game)s, %(term)s, %(lang)s, %(at)s)",
                {"game": GAME, "term": term, "lang": lang, "at": moment},
            )
            seeded = ((API_IDS[0], f"Card {term.upper()} A"), (API_IDS[1], f"card {term} b"))
            for api_id, name in seeded if cards else ():
                cur.execute(
                    "INSERT INTO card "
                    "(game, api_id, name, image_url, type, set_name, lang, fetched_at) "
                    "VALUES (%(game)s, %(api_id)s, %(name)s, %(image)s, 'Spell Card', 'E2E', "
                    "%(lang)s, %(at)s)",
                    {
                        "game": GAME,
                        "lang": lang,
                        "api_id": api_id,
                        "name": name,
                        "image": f"https://images.ygoprodeck.com/images/cards_small/{api_id}.jpg",
                        "at": moment,
                    },
                )
        connection.commit()
    finally:
        connection.close()


def _purge() -> None:
    """Delete the seeded terms and cards, matched by equality."""
    connection = DbUtils.connect()

    try:
        with connection.cursor() as cur:
            cur.execute(
                "DELETE FROM card_search WHERE game = %(game)s AND term = ANY(%(terms)s)",
                {"game": GAME, "terms": TERMS},
            )
            cur.execute(
                "DELETE FROM card WHERE game = %(game)s AND api_id = ANY(%(ids)s)",
                {"game": GAME, "ids": API_IDS},
            )
        connection.commit()
    finally:
        connection.close()


def _count(query: str, params: dict) -> int:
    """Run a COUNT(*) AS total query."""
    connection = DbUtils.connect()

    try:
        with connection.cursor() as cur:
            cur.execute(query, params)

            return cur.fetchone()["total"]
    finally:
        connection.close()


def _api_answer(*cards: tuple) -> MagicMock:
    """A canned YGOPRODeck answer with the given (api_id, name) cards."""
    response = MagicMock()
    response.status_code = 200
    response.json.return_value = {
        "data": [
            {
                "id": api_id,
                "name": name,
                "type": "Spell Card",
                "card_images": [
                    {"image_url_small": f"https://images.ygoprodeck.com/x/{api_id}.jpg"}
                ],
            }
            for api_id, name in cards
        ]
    }

    return response


CATALOG_BACKUP = "card_catalog_bak_e2e_search"


@unittest.skipUnless(HAS_CARD_TABLES, "needs a live database with changeSet 038 applied")
class TestCardSearchE2E(TestCase):
    """GET /cards/search, answered from the database"""

    def setUp(self):
        # Same reason as E2ETestCase: each request leaves its connection open
        # until garbage collection.
        self.addCleanup(gc.collect)
        self.client = TestClient(app)
        self.player = auth_header(PLAYER_EMAIL)
        _purge()
        self.addCleanup(_purge)
        # A database with the catalogs loaded answers a search from them and never reaches the
        # API these tests watch: no catalog rows while they run, given back at the end.
        put_aside(CATALOG_BACKUP)
        self.addCleanup(restore, CATALOG_BACKUP, "TRUE")

    def _search(self, term: str):
        """Search the test game as the seeded player."""
        return self.client.get(
            "/cards/search", params={"game": GAME, "q": term}, headers=self.player
        )

    @patch(YGO_GET, side_effect=AssertionError("the card API must not be called"))
    def test_term_already_searched_answers_from_the_database(self, mock_get):
        """A fresh term answers the stored cards whose name contains it, any case,
        without calling the API in either language"""
        _seed(FRESH_TERM, days_ago=1)
        _seed(FRESH_TERM, days_ago=1, lang="en", cards=False)

        response = self._search(f"  {FRESH_TERM.upper()} ")

        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(
            sorted(card["apiId"] for card in response.json()), API_IDS[:2]
        )
        self.assertEqual(
            set(response.json()[0]), {"apiId", "name", "imageUrl", "type", "set", "oracleName"}
        )
        mock_get.assert_not_called()

    @patch(YGO_GET, side_effect=AssertionError("the card API must not be called"))
    def test_nothing_in_portuguese_answers_the_english_cards(self, mock_get):
        """A fresh Portuguese term with no card, joined with the English one with
        cards, answers the English cards without calling the API"""
        _seed(FRESH_TERM, days_ago=1, lang="pt", cards=False)
        _seed(FRESH_TERM, days_ago=1, lang="en")

        response = self._search(FRESH_TERM)

        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(sorted(card["apiId"] for card in response.json()), API_IDS[:2])
        mock_get.assert_not_called()

    @patch(YGO_GET, side_effect=requests.ConnectionError("down"))
    def test_stale_term_with_the_api_down_answers_from_the_database(self, mock_get):
        """A term past 30 days tries the API, and its outage falls back to what is
        stored; English, never stored, fails on its own without hiding it"""
        _seed(STALE_TERM, days_ago=40)

        response = self._search(STALE_TERM)

        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(sorted(card["apiId"] for card in response.json()), API_IDS[:2])
        self.assertEqual(mock_get.call_count, 2)

    @patch(YGO_GET, side_effect=requests.ConnectionError("down"))
    def test_new_term_with_the_api_down_is_a_502(self, mock_get):
        """Nothing stored and the API down: 502 card_api_unavailable, nothing written"""
        response = self._search(NEW_TERM)

        self.assertEqual(response.status_code, 502, response.text)
        self.assertEqual(response.json()["resultData"]["reason"], "card_api_unavailable")
        self.assertEqual(
            _count(
                "SELECT COUNT(*) AS total FROM card_search WHERE game = %(g)s AND term = %(t)s",
                {"g": GAME, "t": NEW_TERM},
            ),
            0,
        )
        # Both languages were tried before giving up.
        self.assertEqual(mock_get.call_count, 2)
        self.assertEqual(mock_get.call_args_list[0].kwargs["params"]["language"], "pt")
        self.assertNotIn("language", mock_get.call_args_list[1].kwargs["params"])

    @patch(YGO_GET)
    def test_new_term_is_stored_once_and_then_answered_from_the_database(self, mock_get):
        """The first search asks both languages, and the Portuguese names of the
        English result, and stores them; the same card in both comes once; the
        second search does not call the API; an expired term searched again
        updates the card instead of duplicating it"""
        mock_get.return_value = _api_answer((API_IDS[2], f"Card {NEW_TERM}"))

        first = self._search(NEW_TERM)
        second = self._search(NEW_TERM)

        self.assertEqual(first.status_code, 200, first.text)
        self.assertEqual([card["apiId"] for card in first.json()], [API_IDS[2]])
        self.assertEqual(second.json(), first.json())
        # Portuguese, English, and the Portuguese names of the English result.
        self.assertEqual(mock_get.call_count, 3)
        self.assertEqual(mock_get.call_args_list[0].kwargs["params"]["language"], "pt")
        self.assertNotIn("language", mock_get.call_args_list[1].kwargs["params"])
        self.assertEqual(
            mock_get.call_args_list[2].kwargs["params"], {"id": API_IDS[2], "language": "pt"}
        )

        connection = DbUtils.connect()
        try:
            with connection.cursor() as cur:
                cur.execute(
                    "UPDATE card_search SET searched_at = searched_at - INTERVAL '31 days' "
                    "WHERE game = %(g)s AND term = %(t)s",
                    {"g": GAME, "t": NEW_TERM},
                )
            connection.commit()
        finally:
            connection.close()

        mock_get.return_value = _api_answer((API_IDS[2], f"Card {NEW_TERM} (renamed)"))
        third = self._search(NEW_TERM)

        self.assertEqual(third.json()[0]["name"], f"Card {NEW_TERM} (renamed)")
        self.assertEqual(mock_get.call_count, 6)
        self.assertEqual(
            _count(
                "SELECT COUNT(*) AS total FROM card "
                "WHERE game = %(g)s AND api_id = %(a)s AND lang = 'pt'",
                {"g": GAME, "a": API_IDS[2]},
            ),
            1,
        )
