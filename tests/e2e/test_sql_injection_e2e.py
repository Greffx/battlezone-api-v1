"""
@module e2e.test_sql_injection_e2e

SQL injection against the real app and the real database, on the three doors open
without a login: sign in, player search and ranking filters. Skips when there is
no Postgres.

Every payload only reads: if one of them ever got through, nothing would be lost.
"""

import time
import unittest
from unittest import TestCase

from fastapi.testclient import TestClient

from main import app
from tests.e2e.e2e_support import database_available
from tests.e2e.test_player_search_e2e import a_named_player

HAS_DATABASE = database_available()

SLEEP_SECONDS = 5


@unittest.skipUnless(HAS_DATABASE, "needs a live database")
class TestSqlInjectionE2E(TestCase):
    """What is typed reaches the database as text, never as SQL"""

    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(app)

    def test_login_is_not_bypassed(self):
        """A tautology or a comment in the credentials signs nobody in"""
        tautology = "' OR '1'='1' --"

        for body in (
            {"username": tautology, "password": tautology},
            {"email": tautology, "password": tautology},
            {"username": "admin' --", "password": "x"},
        ):
            with self.subTest(body=body):
                response = self.client.post("/login", json=body)

                self.assertEqual(401, response.status_code)
                self.assertNotIn("token", response.json())

    def test_player_search_takes_the_payload_literally(self):
        """No payload widens the search, reads another table or runs a command"""
        player = a_named_player()

        if not player:
            self.skipTest("needs a named player")

        # Control: the search finds somebody, so an empty answer below means something.
        control = self.client.get("/players/search", params={"q": player["name"]})
        self.assertTrue(control.json()["items"])

        piece = player["name"][:4]

        for payload in (
            "' OR '1'='1",
            f"{piece}' OR 1=1 --",
            "' UNION SELECT 1,2,3,4 --",
            f"'; SELECT pg_sleep({SLEEP_SECONDS}) --",
        ):
            with self.subTest(payload=payload):
                start = time.monotonic()
                response = self.client.get("/players/search", params={"q": payload})

                self.assertEqual(200, response.status_code)
                self.assertEqual([], response.json()["items"])
                self.assertLess(time.monotonic() - start, SLEEP_SECONDS)

    def test_ranking_filters_refuse_the_payload(self):
        """The filters accept only known values"""
        for params in (
            {"state": "' OR '1'='1"},
            {"game": "' OR 1=1 --"},
            {"game": f"pokemon'; SELECT pg_sleep({SLEEP_SECONDS}) --"},
        ):
            with self.subTest(params=params):
                response = self.client.get("/players/ranking", params=params)

                self.assertEqual(422, response.status_code)
