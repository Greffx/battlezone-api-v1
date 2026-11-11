"""
@module e2e.test_tournament_batch_e2e

End-to-end of the pre-release batch: the real app and the real database, no
mocks. Skips when there is no Postgres.

What only the database can say is whether "all or none" holds, so every
refusal is checked by counting the tournaments of the run in the table. The
tournaments of each test carry a name of their own, and each one is deleted
afterwards.
"""

import threading
import unittest
import uuid
from datetime import datetime, timedelta

from fastapi.testclient import TestClient

from main import app
from tests.e2e.e2e_support import (
    ORGANIZER_EMAIL,
    STRANGER_EMAIL,
    E2ETestCase,
    auth_header,
    create_stranger_organizer,
    database_available,
    delete_stranger_organizer,
    disconnect_test_payment_account,
    free_tournament_slots_left,
    purge_tournament,
    seeded_organizer_plan,
    stamp,
    tournament_payload,
)
from utils import datetime_utils
from utils.sql_db_utils import DbUtils

HAS_DATABASE = database_available()

ROUTE = "/organizers/me/tournaments/batch"
EN_DASH = "–"


def _sql(query: str, params: dict = None, fetch: str = None):
    """Run one statement on a connection of its own and commit it."""
    connection = DbUtils.connect()

    try:
        with connection.cursor() as cur:
            cur.execute(query, params or {})
            result = (
                cur.fetchall() if fetch == "all" else cur.fetchone() if fetch == "one" else None
            )
            connection.commit()

            return result
    finally:
        connection.close()


def _days(count: int, first: int = 20, **overrides) -> list[dict]:
    """Build `count` consecutive days, the first one `first` days from now."""
    now = datetime_utils.now().replace(hour=14, minute=0, second=0, microsecond=0)
    days = []

    for offset in range(count):
        starts_at = now + timedelta(days=first + offset)
        days.append(
            {
                "startsAt": stamp(starts_at),
                "endsAt": stamp(starts_at + timedelta(hours=6)),
                "registrationClosesAt": stamp(starts_at - timedelta(minutes=30)),
                **overrides,
            }
        )

    return days


@unittest.skipUnless(HAS_DATABASE, "needs a live database")
class TestTournamentBatchE2E(E2ETestCase):
    """The batch creates every day or none, and answers where it broke"""

    def setUp(self):
        super().setUp()
        self.prefix = f"E2E lote {uuid.uuid4().hex[:8]}"
        self.addCleanup(self._purge_batch)

    def _purge_batch(self) -> None:
        """Delete every tournament this test created, found by its name."""
        for row in self._stored():
            purge_tournament(row["id"])

    def _stored(self) -> list[dict]:
        """The tournaments of this test that are in the table, earliest first."""
        return _sql(
            "SELECT id, name, status, starts_at, entry_fee FROM tournament "
            "WHERE name LIKE %(prefix)s ORDER BY starts_at",
            {"prefix": f"{self.prefix}%"},
            fetch="all",
        )

    def _body(self, days: list[dict], **overrides) -> dict:
        """Body of a batch of paid pre-releases of the seeded store."""
        body = tournament_payload(
            self.company_id, **{"name": self.prefix, "category": "pre_release", **overrides}
        )

        for key in ("startsAt", "endsAt", "registrationClosesAt"):
            del body[key]

        return {**body, "days": days}

    def _require_slots(self, low: int, high: int) -> int:
        """Fail, saying why, unless the store has from `low` to `high` free slots left.

        A test that skips proves nothing and reads as passed, so it fails instead.
        """
        left = free_tournament_slots_left(self.company_id)

        self.assertTrue(
            left is not None and low <= left <= high,
            f"this test needs {low} to {high} free slots left in the seeded store, "
            f"it has {left}: run it on a copy where the plan limits free tournaments",
        )

        return left

    def _race(self, requests: list[tuple[dict, str]]) -> list:
        """Send every (body, route) at the same instant, each on a client of its own."""
        start = threading.Barrier(len(requests))
        answers = []

        def send(json: dict, route: str) -> None:
            client = TestClient(app)
            start.wait()
            answers.append(client.post(route, json=json, headers=self.organizer))

        threads = [threading.Thread(target=send, args=request) for request in requests]

        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()

        return answers

    def _post(self, days: list[dict], headers: dict = None, **overrides):
        """Send a batch as the seeded organizer unless told otherwise."""
        return self.client.post(
            ROUTE, json=self._body(days, **overrides), headers=headers or self.organizer
        )

    def test_three_days_create_three_drafts_with_the_date_in_the_name(self):
        """Names, dates and status of each day, answered earliest first"""
        days = _days(3)

        response = self._post(days[::-1])

        self.assertEqual(response.status_code, 201, response.text)
        created = response.json()
        stored = self._stored()
        self.assertEqual(len(created), 3)
        self.assertEqual([t["id"] for t in created], [row["id"] for row in stored])

        for day, tournament, row in zip(days, created, stored):
            date = datetime.strptime(day["startsAt"], "%Y-%m-%dT%H:%M:%S")
            self.assertEqual(tournament["name"], f"{self.prefix} {EN_DASH} {date:%d/%m}")
            self.assertEqual(row["name"], tournament["name"])
            self.assertEqual(tournament["status"], "draft")
            self.assertEqual(row["status"], "draft")
            self.assertEqual(tournament["startsAt"], day["startsAt"])
            self.assertEqual(tournament["registrationClosesAt"], day["registrationClosesAt"])
            self.assertEqual(tournament["category"], "pre_release")
            self.assertEqual(tournament["entryFee"], 1000)

    def test_prizes_are_stored_for_every_day(self):
        """Each tournament has its own copy of the prize rows"""
        prizes = [{"placement": 1, "kind": "money", "amountCents": 5000}]

        response = self._post(_days(2), prizes=prizes)

        self.assertEqual(response.status_code, 201, response.text)
        for tournament in response.json():
            self.assertEqual(
                [(p["placement"], p["amountCents"]) for p in tournament["prizes"]],
                [(1, 5000)],
            )

    def test_an_invalid_second_day_creates_nothing_and_says_which(self):
        """Day 0 is fine, day 1 ends before it starts: nothing is stored, dayIndex is 1"""
        days = _days(3)
        days[1]["endsAt"] = days[1]["startsAt"]

        response = self._post(days)

        self.assertEqual(response.status_code, 400, response.text)
        result = response.json()["resultData"]
        self.assertEqual(result["description"], "The tournament must end after it starts.")
        self.assertEqual(result["details"], {"dayIndex": 1})
        self.assertEqual(self._stored(), [])

    def test_a_repeated_day_creates_nothing(self):
        """Two days on the same date are a 422 that points at the second one"""
        days = _days(2)
        days.append({**days[0], "startsAt": days[0]["startsAt"].replace("T14", "T15")})

        response = self._post(days)

        self.assertEqual(response.status_code, 422, response.text)
        result = response.json()["resultData"]
        self.assertEqual(result["reason"], "batch_duplicate_day")
        self.assertEqual(result["details"], {"dayIndex": 2})
        self.assertEqual(self._stored(), [])

    def test_a_category_other_than_pre_release_is_a_422(self):
        """Casual has no batch"""
        response = self._post(_days(2), category="casual")

        self.assertEqual(response.status_code, 422, response.text)
        self.assertEqual(response.json()["resultData"]["reason"], "batch_only_for_pre_release")
        self.assertEqual(self._stored(), [])

    def test_one_day_and_sixteen_days_are_a_422_of_the_schema(self):
        """The range of the list is checked before anything else"""
        for count in (1, 16):
            with self.subTest(days=count):
                response = self._post(_days(count))

                self.assertEqual(response.status_code, 422, response.text)

        self.assertEqual(self._stored(), [])

    def test_fifteen_days_are_created(self):
        """The upper end of the range, with the longest name that fits"""
        response = self._post(_days(15, first=40))

        self.assertEqual(response.status_code, 201, response.text)
        self.assertEqual(len(self._stored()), 15)

    def test_a_paid_batch_without_the_payment_account_creates_nothing(self):
        """The store has no Mercado Pago account: refused once, nothing stored"""
        disconnect_test_payment_account(self.company_id)

        self.assertIsNone(
            _sql(
                "SELECT 1 FROM company_payment_account WHERE company_id = %(id)s",
                {"id": self.company_id},
                fetch="one",
            ),
            "the seeded store has a real Mercado Pago account, so a store without one "
            "cannot be checked: run it on a copy where the store has no account",
        )

        response = self._post(_days(2))

        self.assertEqual(response.status_code, 409, response.text)
        self.assertEqual(response.json()["resultData"]["reason"], "payment_account_missing")
        self.assertEqual(self._stored(), [])

    def test_a_free_batch_does_not_need_the_payment_account(self):
        """Free days take no payment, so no account is asked for"""
        left = free_tournament_slots_left(self.company_id)

        self.assertTrue(
            left is None or left >= 2,
            f"this test needs 2 free slots left in the seeded store, it has {left}: "
            "run it on a copy where the store has room for two free tournaments",
        )

        disconnect_test_payment_account(self.company_id)

        response = self._post(_days(2), entryFee=0)

        self.assertEqual(response.status_code, 201, response.text)

    def test_a_free_batch_bigger_than_the_slots_left_creates_nothing(self):
        """The whole batch is counted: one slot too many refuses all of it"""
        left = free_tournament_slots_left(self.company_id)

        self.assertTrue(
            left is not None and left + 1 <= 15,
            f"this test needs a plan that limits free tournaments and at most 14 free "
            f"slots left in the seeded store, it has {left}: run it on a copy where "
            "the plan limits free tournaments",
        )

        response = self._post(_days(max(left + 1, 2)), entryFee=0)

        self.assertEqual(response.status_code, 409, response.text)
        result = response.json()["resultData"]
        plan = seeded_organizer_plan()
        self.assertEqual(result["reason"], "free_tournament_limit_reached")
        self.assertEqual(
            result["details"],
            {"planName": plan["name"], "freeTournamentLimit": plan["free_tournament_limit"]},
        )
        self.assertEqual(self._stored(), [])

    def test_a_free_batch_that_fits_exactly_is_created_and_the_next_is_refused(self):
        """The slots are used up by the batch itself"""
        left = self._require_slots(2, 15)

        created = self._post(_days(left), entryFee=0)
        refused = self._post(_days(2, first=60), entryFee=0)

        self.assertEqual(created.status_code, 201, created.text)
        self.assertEqual(refused.status_code, 409, refused.text)
        self.assertEqual(len(self._stored()), left)

    def test_two_free_batches_at_once_do_not_pass_the_limit(self):
        """Each batch fits alone, both do not: one wins and the other is refused"""
        left = self._require_slots(2, 15)

        answers = self._race(
            [(self._body(_days(left, first=first), entryFee=0), ROUTE) for first in (20, 60)]
        )

        self.assertEqual(
            sorted(a.status_code for a in answers), [201, 409], [a.text for a in answers]
        )
        self.assertEqual(len(self._stored()), left)

    def test_single_creations_and_a_batch_at_once_do_not_pass_the_limit(self):
        """A free batch of 2 and 2 free single creations at once, limit 2: never more than 2

        Six rounds, each one starting from an empty month of the store.
        """
        left = self._require_slots(2, 2)

        for round_number in range(6):
            requests = [
                (self._body(_days(2), entryFee=0), ROUTE),
                *(
                    (
                        tournament_payload(
                            self.company_id, name=f"{self.prefix} avulso {n}", entryFee=0
                        ),
                        "/organizers/me/tournaments",
                    )
                    for n in range(2)
                ),
            ]
            answers = self._race(requests)

            stored = self._stored()
            with self.subTest(round=round_number):
                self.assertEqual(len(stored), left, [a.text for a in answers])
                self.assertTrue(
                    all(a.status_code in (201, 409) for a in answers),
                    [a.text for a in answers],
                )

            self._purge_batch()

    def test_a_card_format_of_another_game_is_a_422_without_a_day(self):
        """A rule of the terms is the same on every day, so it points at none"""
        response = self._post(_days(2), cardFormat="yugioh_advanced")

        self.assertEqual(response.status_code, 422, response.text)
        result = response.json()["resultData"]
        self.assertEqual(result["reason"], "card_format_not_in_game")
        self.assertNotIn("dayIndex", result["details"])
        self.assertEqual(self._stored(), [])

    def test_a_store_of_another_organizer_is_a_404(self):
        """The ownership check of a single creation holds for the batch"""
        create_stranger_organizer()
        self.addCleanup(delete_stranger_organizer)
        _sql("INSERT INTO address (street, city, state, zip_code) "
             "VALUES ('E2E rua do lote', 'Porto Alegre', 'RS', '90160091')")
        _sql(
            "INSERT INTO company (organizer_id, address_id, name, is_headquarters, active) "
            "VALUES ((SELECT o.id FROM organizer o JOIN users u ON u.id = o.user_id "
            "WHERE u.email = %(email)s), "
            "(SELECT max(id) FROM address WHERE street = 'E2E rua do lote'), "
            "'E2E loja do lote', FALSE, TRUE)",
            {"email": STRANGER_EMAIL},
        )
        self.addCleanup(
            _sql,
            "DELETE FROM address WHERE street = 'E2E rua do lote'",
        )
        self.addCleanup(_sql, "DELETE FROM company WHERE name = 'E2E loja do lote'")

        response = self._post(_days(2), headers=auth_header(STRANGER_EMAIL))

        self.assertEqual(response.status_code, 404, response.text)
        self.assertEqual(self._stored(), [])

    def test_an_expired_plan_is_a_403(self):
        """The plan of the organizer is checked like in a single creation"""
        before = _sql(
            "SELECT s.id, s.expires_at FROM subscription s "
            "JOIN organizer o ON o.id = s.organizer_id JOIN users u ON u.id = o.user_id "
            "WHERE u.email = %(email)s",
            {"email": ORGANIZER_EMAIL},
            fetch="one",
        )
        self.addCleanup(
            _sql,
            "UPDATE subscription SET expires_at = %(at)s WHERE id = %(id)s",
            {"at": before["expires_at"], "id": before["id"]},
        )
        _sql(
            "UPDATE subscription SET expires_at = %(at)s WHERE id = %(id)s",
            {"at": datetime_utils.now() - timedelta(days=1), "id": before["id"]},
        )

        response = self._post(_days(2))

        self.assertEqual(response.status_code, 403, response.text)
        self.assertEqual(response.json()["resultData"]["reason"], "subscription_inactive")
        self.assertEqual(self._stored(), [])

    def test_the_route_of_one_tournament_is_untouched(self):
        """A single creation keeps working next to the batch"""
        body = tournament_payload(self.company_id, name=f"{self.prefix} avulso")

        response = self.client.post("/organizers/me/tournaments", json=body, headers=self.organizer)

        self.assertEqual(response.status_code, 201, response.text)
        self.assertEqual(response.json()["name"], f"{self.prefix} avulso")
