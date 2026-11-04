"""
@module e2e.test_request_connections_e2e

End-to-end of the connections (BP-64, amendment 4): every route of the app answers
on the one connection of its request and gives it back, so a burst of anonymous
reads cannot use up the server. The number is read from pg_stat_activity, the real
app and the real database. Skips when there is no Postgres.
"""

import threading
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from infrastructure.clients.turnstile_client import TurnstileClient
from main import app
from tests.e2e.e2e_support import (
    ORGANIZER_EMAIL,
    PLAYER_EMAIL,
    E2ETestCase,
    database_available,
)
from utils.sql_db_utils import DbUtils

HAS_DATABASE = database_available()
PARALLEL_READS = 20


def _connections() -> int:
    """How many connections the server holds for the database, this query apart."""
    connection = DbUtils.open()

    try:
        with connection.cursor() as cur:
            cur.execute(
                "SELECT COUNT(*) AS n FROM pg_stat_activity "
                "WHERE datname = current_database() AND pid <> pg_backend_pid()"
            )

            return cur.fetchone()["n"]
    finally:
        connection.close()


def _read(url: str, answers: list) -> None:
    """One anonymous read, with a client of its own, kept in the list."""
    try:
        answers.append(TestClient(app).get(url).status_code)
    except Exception as exc:  # pylint: disable=broad-exception-caught
        answers.append(repr(exc))


@unittest.skipUnless(HAS_DATABASE, "needs a live database")
class TestRequestConnectionsE2E(E2ETestCase):
    """Routes that had no scope: public, login and the ones behind a guard"""

    def setUp(self):
        super().setUp()
        self.tournament_id = self.open_tournament()

    def test_each_route_opens_one_connection_and_the_server_holds_none_more_after_it(self):
        """The two public reads, the refused login and a route behind each guard"""
        stranger = {"email": ORGANIZER_EMAIL, "password": "not-the-password"}
        routes = (
            ("tournament", lambda: self.client.get(f"/tournaments/{self.tournament_id}")),
            ("listing", lambda: self.client.get("/tournaments")),
            ("login with a wrong password", lambda: self.client.post("/login", json=stranger)),
            ("organizer guard", lambda: self.client.get(
                "/organizers/me/tournaments", headers=self.organizer)),
            ("player guard", lambda: self.client.get(
                "/players/me/decklists", headers=self.player)),
            ("missing tournament", lambda: self.client.get("/tournaments/0")),
        )
        before = _connections()
        opened = []
        real_open = DbUtils.open

        def counting_open():
            opened.append(1)
            return real_open()

        # The captcha, when the environment has a key, would refuse the login before the database.
        with patch.object(DbUtils, "open", side_effect=counting_open), patch.object(
            TurnstileClient, "verify", return_value=None
        ):
            for label, call in routes:
                with self.subTest(route=label):
                    opened.clear()
                    call()

                    self.assertEqual(len(opened), 1)
                    self.assertEqual(_connections(), before)

    def test_twenty_anonymous_reads_at_once_do_not_exhaust_the_server(self):
        """Before: thirteen connections each, left open, and every route answering 500"""
        before = _connections()
        peak = {"n": 0}
        stop = threading.Event()

        def watch():
            while not stop.is_set():
                peak["n"] = max(peak["n"], _connections())

        watcher = threading.Thread(target=watch)
        watcher.start()
        answers = []
        readers = [
            threading.Thread(target=_read, args=(f"/tournaments/{self.tournament_id}", answers))
            for _ in range(PARALLEL_READS)
        ]
        for reader in readers:
            reader.start()
        for reader in readers:
            reader.join(timeout=120)
        stop.set()
        watcher.join(timeout=30)

        self.assertEqual(answers, [200] * PARALLEL_READS)
        self.assertLessEqual(peak["n"], before + PARALLEL_READS + 1)
        self.assertEqual(_connections(), before)

    def test_a_wrong_password_leaves_no_connection_behind(self):
        """Twenty refusals in a row: the count of the server is the one it had"""
        before = _connections()

        with patch.object(TurnstileClient, "verify", return_value=None):
            for _ in range(PARALLEL_READS):
                refused = self.client.post(
                    "/login", json={"email": PLAYER_EMAIL, "password": "not-the-password"}
                )
                self.assertEqual(refused.status_code, 401)

        self.assertEqual(_connections(), before)

    def test_a_scope_that_ends_with_work_pending_saves_none_of_it(self):
        """The end of a request throws away what nobody committed: a row written inside the
        scope and never committed is not in the table afterwards"""
        email = "bp64e5-uncommitted@example.com"

        def forget() -> None:
            connection = DbUtils.open()

            try:
                with connection.cursor() as cur:
                    cur.execute("DELETE FROM users WHERE email = %(email)s", {"email": email})
                    connection.commit()
            finally:
                connection.close()

        self.addCleanup(forget)

        with DbUtils.shared():
            with DbUtils.connect().cursor() as cur:
                cur.execute(
                    "INSERT INTO users (name, email, phone, status, password) "
                    "VALUES ('BP64 e5', %(email)s, '11999990000', TRUE, 'not-a-usable-hash')",
                    {"email": email},
                )

        connection = DbUtils.open()

        try:
            with connection.cursor() as cur:
                cur.execute(
                    "SELECT COUNT(*) AS n FROM users WHERE email = %(email)s", {"email": email}
                )

                self.assertEqual(cur.fetchone()["n"], 0)
        finally:
            connection.close()
