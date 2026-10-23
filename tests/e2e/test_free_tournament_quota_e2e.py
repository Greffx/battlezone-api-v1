"""
@module e2e.test_free_tournament_quota_e2e

End-to-end of the monthly quota of free tournaments each store gets from the
plan of its owner: the real app, the real database, no mocks. Skips when there
is no Postgres, or when changeSet 037 was not applied.

The count is SQL, so this is the one place that sees the rules the unit tests
can only read off the query text: a draft takes a slot, a cancelled tournament
gives it back. The seeded store may already hold free tournaments of the
month, so the suite reads how many are used and fills only what is left.
Every tournament it creates is deleted afterwards.
"""

import unittest

from psycopg2 import errors

from infrastructure.repositories.tournaments_repository import TournamentsRepository
from tests.e2e.e2e_support import (
    ORGANIZER_EMAIL,
    E2ETestCase,
    database_available,
    purge_tournament,
    tournament_payload,
)
from utils import datetime_utils
from utils.sql_db_utils import DbUtils

HAS_DATABASE = database_available()

ROUTE = "/organizers/me/tournaments"


def _plan_of_seeded_organizer() -> dict:
    """Name and free tournament limit of the plan of the seeded organizer.

    Returns:
        dict: `name` and `free_tournament_limit`
    Raises:
        unittest.SkipTest: the column of changeSet 037 is not there yet
    """
    connection = DbUtils.connect()

    try:
        with connection.cursor() as cur:
            cur.execute(
                """
                SELECT p.name, p.free_tournament_limit
                FROM subscription s
                JOIN plan p ON p.id = s.plan_id
                JOIN organizer o ON o.id = s.organizer_id
                JOIN users u ON u.id = o.user_id
                WHERE u.email = %(email)s
                """,
                {"email": ORGANIZER_EMAIL},
            )

            return cur.fetchone()
    except errors.UndefinedColumn as exc:
        raise unittest.SkipTest("changeSet 037 was not applied") from exc
    finally:
        connection.close()


@unittest.skipUnless(HAS_DATABASE, "needs a live database")
class TestFreeTournamentQuotaE2E(E2ETestCase):
    """A draft takes a slot, cancelling gives it back, a paid one is never refused"""

    def setUp(self):
        super().setUp()
        self.plan = _plan_of_seeded_organizer()

        if self.plan["free_tournament_limit"] is None:
            raise unittest.SkipTest("the seeded organizer is on an unlimited plan")

        used = TournamentsRepository().count_free_by_company_in_month(
            company_id=self.company_id, moment=datetime_utils.now()
        )
        self.left = self.plan["free_tournament_limit"] - used

        if self.left < 1:
            raise unittest.SkipTest(
                "the seeded store already used its free tournaments of the month"
            )

    def _create(self, **overrides) -> int:
        """Create a draft of the seeded store and delete it after the test."""
        tournament_id = self.create_tournament(**overrides)
        self.addCleanup(purge_tournament, tournament_id)

        return tournament_id

    def _fill_the_month(self) -> list[int]:
        """Create free drafts until the store has no free slot left."""
        return [self._create(entryFee=0) for _ in range(self.left)]

    def _post_free(self):
        """Try one more free tournament."""
        return self.client.post(
            ROUTE,
            json=tournament_payload(self.company_id, entryFee=0),
            headers=self.organizer,
        )

    def test_drafts_use_up_the_month_and_the_next_free_one_is_refused(self):
        """The refusal is a 409 with the identifier and the numbers of the plan"""
        self._fill_the_month()

        refused = self._post_free()

        self.assertEqual(refused.status_code, 409, refused.text)
        result = refused.json()["resultData"]
        self.assertEqual(result["reason"], "free_tournament_limit_reached")
        self.assertEqual(
            result["details"],
            {
                "planName": self.plan["name"],
                "freeTournamentLimit": self.plan["free_tournament_limit"],
            },
        )

    def test_cancelling_a_free_tournament_gives_the_slot_back(self):
        """Cancelled ones are left out of the count, so one more fits"""
        free = self._fill_the_month()

        cancelled = self.client.delete(f"{ROUTE}/{free[0]}", headers=self.organizer)
        self.assertEqual(cancelled.status_code, 204, cancelled.text)

        again = self._post_free()
        self.assertEqual(again.status_code, 201, again.text)
        self.addCleanup(purge_tournament, again.json()["id"])

    def test_a_paid_tournament_is_created_with_the_month_used_up(self):
        """The quota only ever looks at a zero entry fee"""
        self._fill_the_month()

        self._create(entryFee=1000)

    def test_editing_a_paid_draft_to_free_with_the_month_used_up(self):
        """Paid to free takes a slot, and a full month refuses it"""
        self._fill_the_month()
        paid = self._create(entryFee=1000)

        edited = self.client.put(
            f"{ROUTE}/{paid}", json={"entryFee": 0}, headers=self.organizer
        )

        self.assertEqual(edited.status_code, 409, edited.text)
        self.assertEqual(
            edited.json()["resultData"]["reason"], "free_tournament_limit_reached"
        )
