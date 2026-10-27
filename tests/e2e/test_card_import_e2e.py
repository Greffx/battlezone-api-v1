"""
@module e2e.test_card_import_e2e

End-to-end of the import of a pasted list (BP-56, emenda 1) against the real
database. No test reaches a card API: the terms and the cards are seeded in the
cache, and the HTTP call of the client is patched to fail, so a name that would
need the API shows up as a 502 instead of a call.

Skips when there is no Postgres or the database has not got changeSet 041.
"""

import gc
import unittest
from unittest import TestCase
from unittest.mock import patch

import requests
from fastapi.testclient import TestClient

from main import app
from utils import datetime_utils
from utils.sql_db_utils import DbUtils

from tests.e2e.e2e_support import PLAYER_EMAIL, auth_header, table_exists

HAS_CARD_TABLES = table_exists("card") and table_exists("card_search")

# Literal and unique, so the cleanup deletes by equality and never by pattern.
GAME = "yugioh"
API_ID = "e2e-zz-import-1"
NAME_PT = "E2E ZZ Import Mago"
NAME_EN = "E2E ZZ Import Magician"
PARTIAL = "E2E ZZ Import Mag"
# The name as an export writes it, with the printing at the end.
PRINTED = f"{NAME_PT} LOB 5"
TERMS = [NAME_PT.lower(), NAME_EN.lower(), PARTIAL.lower(), PRINTED.lower()]

YGO_GET = "infrastructure.clients.ygoprodeck_client.requests.get"


def _seed() -> None:
    """Remember the three terms in both languages and one Portuguese card."""
    moment = datetime_utils.now()
    connection = DbUtils.connect()

    try:
        with connection.cursor() as cur:
            for term in TERMS:
                for lang in ("pt", "en"):
                    cur.execute(
                        "INSERT INTO card_search (game, term, lang, searched_at) "
                        "VALUES (%(game)s, %(term)s, %(lang)s, %(at)s)",
                        {"game": GAME, "term": term, "lang": lang, "at": moment},
                    )
            cur.execute(
                "INSERT INTO card "
                "(game, api_id, name, name_en, image_url, type, set_name, lang, fetched_at) "
                "VALUES (%(game)s, %(api_id)s, %(name)s, %(name_en)s, %(image)s, "
                "'Normal Monster', 'E2E', 'pt', %(at)s)",
                {
                    "game": GAME,
                    "api_id": API_ID,
                    "name": NAME_PT,
                    "name_en": NAME_EN,
                    "image": f"https://images.ygoprodeck.com/images/cards_small/{API_ID}.jpg",
                    "at": moment,
                },
            )
        connection.commit()
    finally:
        connection.close()


def _purge() -> None:
    """Delete the seeded terms and card, matched by equality."""
    connection = DbUtils.connect()

    try:
        with connection.cursor() as cur:
            cur.execute(
                "DELETE FROM card_search WHERE game = %(game)s AND term = ANY(%(terms)s)",
                {"game": GAME, "terms": TERMS},
            )
            cur.execute(
                "DELETE FROM card WHERE game = %(game)s AND api_id = %(api_id)s",
                {"game": GAME, "api_id": API_ID},
            )
        connection.commit()
    finally:
        connection.close()


@unittest.skipUnless(HAS_CARD_TABLES, "needs a live database with changeSet 041 applied")
class TestCardImportE2E(TestCase):
    """POST /cards/import, answered from the card cache"""

    def setUp(self):
        self.addCleanup(gc.collect)
        self.client = TestClient(app)
        self.player = auth_header(PLAYER_EMAIL)
        _purge()
        _seed()
        self.addCleanup(_purge)
        patcher = patch(YGO_GET, side_effect=requests.ConnectionError("no API in the e2e"))
        self.api = patcher.start()
        self.addCleanup(patcher.stop)

    def test_lines_find_the_card_by_either_name_and_never_guess(self):
        """Both names of the card add up in the Main, the Side keeps its own,
        and the name only contained in the card goes to notFound"""
        text = "\n".join(
            [
                "# lista de teste",
                f"2x {NAME_PT.upper()}",
                f"1 {NAME_EN.lower()}",
                f"3 {PARTIAL}",
                "Side:",
                NAME_PT,
            ]
        )

        response = self.client.post(
            "/cards/import", json={"game": GAME, "text": text}, headers=self.player
        )

        self.assertEqual(response.status_code, 200, response.text)
        card = {
            "apiId": API_ID,
            "name": NAME_PT,
            "imageUrl": f"https://images.ygoprodeck.com/images/cards_small/{API_ID}.jpg",
        }
        self.assertEqual(
            response.json(),
            {
                "cards": [
                    {**card, "section": "main", "qty": 3},
                    {**card, "section": "side", "qty": 1},
                ],
                "notFound": [{"line": 4, "name": PARTIAL}],
            },
        )
        self.api.assert_not_called()

    def test_an_exported_list(self):
        """Category lines are skipped, and a name with its printing at the end
        finds the card of the name before it"""
        text = "\n".join(["Monsters: 3", f"3 {PRINTED}", "Spells: 0"])

        response = self.client.post(
            "/cards/import", json={"game": GAME, "text": text}, headers=self.player
        )

        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(
            [(c["apiId"], c["qty"]) for c in response.json()["cards"]], [(API_ID, 3)]
        )
        self.assertEqual(response.json()["notFound"], [])
        self.api.assert_not_called()

    def test_json_by_section(self):
        """The object by section imports through the same lookup"""
        text = f'{{"extra": [{{"name": "{NAME_EN}", "qty": 2}}], "main": ["{PARTIAL}"]}}'

        response = self.client.post(
            "/cards/import", json={"game": GAME, "text": text}, headers=self.player
        )

        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(
            [(c["section"], c["qty"]) for c in response.json()["cards"]], [("extra", 2)]
        )
        self.assertEqual(response.json()["notFound"], [{"line": 2, "name": PARTIAL}])

    def test_refusals(self):
        """A count out of range names its line; a section the game has not
        names the section; both before any search"""
        bad_qty = self.client.post(
            "/cards/import",
            json={"game": GAME, "text": f"1 {NAME_PT}\n100 {NAME_PT}"},
            headers=self.player,
        )
        self.assertEqual(bad_qty.status_code, 422, bad_qty.text)
        self.assertEqual(bad_qty.json()["resultData"]["details"], {"line": 2})

        no_side = self.client.post(
            "/cards/import",
            json={"game": "pokemon", "text": "Side\n1 Pikachu"},
            headers=self.player,
        )
        self.assertEqual(no_side.status_code, 422, no_side.text)
        self.assertEqual(no_side.json()["resultData"]["reason"], "section_not_in_game")
        self.assertEqual(
            no_side.json()["resultData"]["details"], {"line": 2, "sections": ["side"]}
        )

    def test_requires_login(self):
        """Without a token the import answers 401"""
        response = self.client.post("/cards/import", json={"game": GAME, "text": NAME_PT})

        self.assertEqual(response.status_code, 401)
