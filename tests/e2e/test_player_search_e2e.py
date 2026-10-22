"""
@module e2e.test_player_search_e2e

End-to-end of the player search behind the magnifier in the navbar: the real
app, the real database, no mocks. Skips when there is no Postgres, which is
the case on the pipeline runner.

Nothing here writes, so there is nothing to put back. The suite reads a name
out of the database first and searches for pieces of it, instead of hardcoding
a player who may not be seeded.
"""

import unittest
from typing import Optional
from unittest import TestCase

from fastapi.testclient import TestClient

from main import app
from tests.e2e.e2e_support import database_available
from utils.sql_db_utils import DbUtils

HAS_DATABASE = database_available()

# The cap the API answers with. Written out so a change to it fails here
# rather than travelling through unnoticed.
PLAYER_SEARCH_SIZE = 10


def a_named_player() -> Optional[dict]:
    """One player whose name is long enough to search pieces of.

    Returns:
        Optional[dict]: `id` and `name`, or None when the database holds no
            player with a name of at least four characters
    """
    connection = DbUtils.connect()

    try:
        with connection.cursor() as cur:
            cur.execute(
                """
                SELECT id, name
                FROM player
                WHERE name IS NOT NULL AND LENGTH(name) >= 4
                ORDER BY id
                LIMIT 1
                """
            )
            row = cur.fetchone()

            return dict(row) if row else None
    finally:
        connection.close()


def a_player_without_points() -> Optional[dict]:
    """One player who has never scored, if the database holds one.

    Returns:
        Optional[dict]: `id` and `name`, or None when everybody has points
    """
    connection = DbUtils.connect()

    try:
        with connection.cursor() as cur:
            cur.execute(
                """
                SELECT id, name
                FROM player
                WHERE score = 0 AND name IS NOT NULL AND LENGTH(name) >= 3
                ORDER BY id
                LIMIT 1
                """
            )
            row = cur.fetchone()

            return dict(row) if row else None
    finally:
        connection.close()


@unittest.skipUnless(HAS_DATABASE, "needs a live database")
class TestPlayerSearchE2E(TestCase):
    """What the search box finds, and what it refuses to answer"""

    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(app)

        player = a_named_player()
        if player is None:
            raise unittest.SkipTest("the database holds no player with a name")

        cls.player_id = player["id"]
        cls.name = player["name"]

    def _search(self, term: str) -> list:
        """The hits of a search, which has to answer 200."""
        response = self.client.get("/players/search", params={"q": term})
        self.assertEqual(response.status_code, 200, response.text)

        return response.json()["items"]

    def test_a_piece_of_the_name_finds_the_player(self):
        """Nobody types a full name into a navbar: the box is reached mid
        thought, with the three letters somebody remembers from the store."""
        hits = self._search(self.name[:3])

        self.assertIn(self.player_id, [hit["playerId"] for hit in hits])

    def test_the_search_ignores_case(self):
        """Whoever types into a navbar does not capitalise, and the stored
        name does. The same letters have to find the same person either way."""
        term = self.name[:3]

        self.assertEqual(self._search(term.lower()), self._search(term.upper()))

    def test_the_search_needs_no_token(self):
        """It leads to a public profile from a public ranking, so a visitor
        who has not signed up can look somebody up."""
        response = self.client.get("/players/search", params={"q": self.name[:3]})

        self.assertEqual(response.status_code, 200, response.text)
        self.assertNotIn("Authorization", response.request.headers)

    def test_a_search_of_one_letter_is_refused(self):
        """One keystroke matches most of the platform, and with a capped
        answer that would be arbitrary people presented as results."""
        response = self.client.get("/players/search", params={"q": self.name[0]})

        self.assertEqual(response.status_code, 422, response.text)

    def test_a_lone_wildcard_cannot_list_the_platform(self):
        """`%` is a LIKE wildcard, and a search box takes free text. Unescaped
        it would match every row, which is exactly what the minimum length and
        the cap are there to prevent."""
        refused = self.client.get("/players/search", params={"q": "%"})
        self.assertEqual(refused.status_code, 422, refused.text)

        # Long enough to be accepted, and still a pattern nobody is named.
        self.assertEqual(self._search("%%%"), [])

    def test_the_answer_is_capped(self):
        """It feeds a dropdown nobody scrolls, so the answer has to stay the
        same size as the platform grows."""
        hits = self._search(self.name[:2])

        self.assertLessEqual(len(hits), PLAYER_SEARCH_SIZE)

    def test_a_player_without_points_is_found_with_no_position(self):
        """They exist and they have a profile, and this box is the only way
        anybody will reach it. The ranking has no place for them yet, which is
        a null position and not a reason to hide them."""
        player = a_player_without_points()
        if player is None:
            raise unittest.SkipTest("every seeded player has scored")

        hits = self._search(player["name"][:3])

        found = [hit for hit in hits if hit["playerId"] == player["id"]]
        self.assertEqual(len(found), 1, hits)
        self.assertIsNone(found[0]["position"])
        self.assertEqual(found[0]["score"], 0)

    def test_a_hit_carries_nothing_but_what_the_row_needs(self):
        """The search answers without a login, and the player row holds the
        e-mail, the phone and the coin balance next to the name."""
        response = self.client.get("/players/search", params={"q": self.name[:3]})

        for hit in response.json()["items"]:
            with self.subTest(player=hit["playerId"]):
                self.assertEqual(
                    sorted(hit), ["name", "playerId", "position", "score"]
                )
        self.assertNotIn("coins", response.text)
        self.assertNotIn("email", response.text)
        self.assertNotIn("phone", response.text)

    def test_a_hit_leads_to_the_profile_it_names(self):
        """The whole reason the box exists: the id it answers with is the one
        the profile route opens. A search that found somebody unreachable
        would be a dead end."""
        hits = self._search(self.name[:3])
        player_id = hits[0]["playerId"]

        profile = self.client.get(f"/players/{player_id}")

        self.assertEqual(profile.status_code, 200, profile.text)
        self.assertEqual(profile.json()["playerId"], hits[0]["playerId"])
        self.assertEqual(profile.json()["name"], hits[0]["name"])
