"""
@module e2e.test_register_race_e2e

End-to-end of simultaneous sign-ups (BP-64, amendment 4, item 3): eight players
sign up at the same instant for a tournament of three seats, free and paid, and
exactly three of them end up holding a seat. The real app and the real database.
Skips when there is no Postgres.

The players are seeded straight through SQL with the prefix `bp64e4-`.
"""

import threading
import unittest

from fastapi.testclient import TestClient

from main import app
from tests.e2e.e2e_support import E2ETestCase, auth_header, database_available
from utils.sql_db_utils import DbUtils

HAS_DATABASE = database_available()
PREFIX = "bp64e4-"
PLAYERS = 8
SEATS = 3
HOLDING = ("awaiting_payment", "requires_decklist", "confirmed")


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


def _purge_players() -> None:
    """Delete the players of the suite, by the literal prefix."""
    ids = [
        row["id"]
        for row in _execute(
            "SELECT id FROM users WHERE left(email, %(n)s) = %(prefix)s",
            {"prefix": PREFIX, "n": len(PREFIX)},
        )
    ]

    if not ids:
        return

    _execute("DELETE FROM notification WHERE user_id = ANY(%(ids)s)", {"ids": ids})
    _execute(
        "DELETE FROM registration WHERE player_id IN "
        "(SELECT id FROM player WHERE user_id = ANY(%(ids)s))",
        {"ids": ids},
    )
    _execute("DELETE FROM player WHERE user_id = ANY(%(ids)s)", {"ids": ids})
    _execute("DELETE FROM users WHERE id = ANY(%(ids)s)", {"ids": ids})


def _sign_up(barrier, answers, tournament_id, headers, body) -> None:
    """One player signing up, started together with the others."""
    try:
        barrier.wait(timeout=30)
        answer = TestClient(app).post(
            f"/tournaments/{tournament_id}/registrations", headers=headers, json=body
        )
        answers.append((answer.status_code, answer.json()))
    except Exception as exc:  # pylint: disable=broad-exception-caught
        answers.append((repr(exc), None))


@unittest.skipUnless(HAS_DATABASE, "needs a live database")
class TestRegisterRaceE2E(E2ETestCase):
    """The seats are counted under the lock of the tournament row"""

    @classmethod
    def setUpClass(cls):
        _purge_players()
        cls.headers = []

        for n in range(PLAYERS):
            email = f"{PREFIX}p{n}@example.com"
            [user] = _execute(
                "INSERT INTO users (name, email, phone, status, password) "
                "VALUES (%(name)s, %(email)s, '11999990000', TRUE, 'not-a-usable-hash') "
                "RETURNING id",
                {"name": f"BP64E4 {n}", "email": email},
            )
            _execute(
                "INSERT INTO player (user_id, name, email) VALUES (%(id)s, %(name)s, %(email)s)",
                {"id": user["id"], "name": f"BP64E4 {n}", "email": email},
            )
            cls.headers.append(auth_header(email))

    @classmethod
    def tearDownClass(cls):
        _purge_players()

    def _race(self, entry_fee: int, accepting: bool) -> tuple[list, list]:
        """Eight simultaneous sign-ups; the answers and the stored rows by arrival at the lock."""
        if entry_fee == 0:
            self.require_free_tournament_slot()

        self.tournament_id = self.open_tournament(maxPlayers=SEATS, entryFee=entry_fee)
        barrier = threading.Barrier(PLAYERS)
        answers = []
        body = {"acceptWaitlistRules": True} if accepting else {}
        threads = [
            threading.Thread(
                target=_sign_up, args=(barrier, answers, self.tournament_id, headers, body)
            )
            for headers in self.headers
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=120)

        rows = _execute(
            "SELECT status, registered_at FROM registration WHERE tournament_id = %(id)s "
            "ORDER BY registered_at, id",
            {"id": self.tournament_id},
        )

        return answers, rows

    def _assert_exactly_the_seats(self, answers: list, rows: list) -> None:
        """Three hold a seat, the earliest ones; nobody got a 500 and the queue is bounded."""
        self.assertEqual([code for code, _ in answers if code not in (201, 409)], [])
        holding = [row for row in rows if row["status"] in HOLDING]
        queued = [row for row in rows if row["status"] == "waitlisted"]

        self.assertEqual(len(holding), SEATS)
        self.assertLessEqual(len(queued), SEATS // 2)
        # The queue keeps the order of arrival at the lock: nobody queued before a seat holder.
        for waiting in queued:
            self.assertTrue(all(row["registered_at"] <= waiting["registered_at"]
                                for row in holding))

    def test_eight_at_once_in_a_free_tournament_fill_exactly_the_seats(self):
        """Before: six confirmed in a tournament of three"""
        for accepting in (True, False):
            with self.subTest(accepting=accepting):
                answers, rows = self._race(entry_fee=0, accepting=accepting)

                self._assert_exactly_the_seats(answers, rows)
                statuses = sorted(row["status"] for row in rows)
                print(f"\n[bp64e4] free, accepting={accepting}: {statuses}")

                if not accepting:
                    self.assertEqual([row for row in rows if row["status"] == "waitlisted"], [])

                self._purge_tournament()
                self.tournament_id = None

    def test_eight_at_once_in_a_paid_tournament_hold_exactly_the_seats(self):
        """Before: eight awaiting payment in a tournament of three"""
        for accepting in (True, False):
            with self.subTest(accepting=accepting):
                answers, rows = self._race(entry_fee=1000, accepting=accepting)

                self._assert_exactly_the_seats(answers, rows)
                statuses = sorted(row["status"] for row in rows)
                print(f"\n[bp64e4] paid, accepting={accepting}: {statuses}")

                self._purge_tournament()
                self.tournament_id = None
