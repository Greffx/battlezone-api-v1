"""
@module e2e.test_organizer_registrations_ranking_e2e

End-to-end of the RANKING column of the screen where an organizer manages the
players of their tournament: the real app, the real database, no mocks. Skips
when there is no Postgres, which is the case on the pipeline runner.

The list of who signed up prints, next to every name, the place that player
holds in the public ranking — "#41 geral", or "sem ranking" for somebody who
has never scored. Two things have to be true for that column to be worth
anything, and neither can be proved against a mocked cursor:

The number has to be the number the public table shows. It is, because the
listing joins the ranking's own fragment instead of ordering players by score
again on its own. Two ways of counting would eventually disagree, and the
organizer and the player would read different places for the same person.

Nobody may fall out of the list for having no points. The join is a LEFT one,
so a newcomer is listed with a null position: an inner join would hand the
organizer a list shorter than their own tournament, and they would go looking
for players who were never shown.

The registrations are seeded straight through SQL. What is under test is what
the listing reads, and signing eight players up through the API would mean one
account and one password each; the seeded players are already in the
development database. The tournament this suite creates is deleted afterwards
and no player total is ever written, so a run leaves the database as it found
it.
"""

import unittest
from unittest import TestCase

from fastapi.testclient import TestClient

from main import app
from tests.e2e.e2e_support import (
    ORGANIZER_EMAIL,
    PLAYER_EMAIL,
    active_company_id,
    auth_header,
    database_available,
    purge_tournament,
    tournament_payload,
)
from utils import datetime_utils
from utils.sql_db_utils import DbUtils

HAS_DATABASE = database_available()


def seat_player(tournament_id: int, player_id: int, *, status: str) -> int:
    """Put one player in a tournament, in the status the test needs.

    Args:
        tournament_id (int): tournament the registration belongs to
        player_id (int): player who signed up
        status (str): status the row carries, `confirmed` or `waitlisted`
    Returns:
        int: id of the registration created
    """
    connection = DbUtils.connect()

    try:
        with connection.cursor() as cur:
            cur.execute(
                """
                INSERT INTO registration (
                    player_id,
                    tournament_id,
                    status,
                    registered_at
                )
                VALUES (
                    %(player_id)s,
                    %(tournament_id)s,
                    %(status)s,
                    %(registered_at)s
                )
                RETURNING id
                """,
                {
                    "player_id": player_id,
                    "tournament_id": tournament_id,
                    "status": status,
                    "registered_at": datetime_utils.now(),
                },
            )
            created = cur.fetchone()["id"]
            connection.commit()

            return created
    finally:
        connection.close()


@unittest.skipUnless(HAS_DATABASE, "needs a live database")
class TestOrganizerRegistrationsRankingE2E(TestCase):
    """The RANKING column of the organizer's list of who signed up"""

    def setUp(self):
        self.client = TestClient(app)
        self.organizer = auth_header(ORGANIZER_EMAIL)
        self.tournament_id = None

        company_id = active_company_id()
        if company_id is None:
            raise unittest.SkipTest("the seeded organizer has no active company")

        me = self.client.get("/players/me", headers=auth_header(PLAYER_EMAIL))
        if me.status_code != 200:
            raise unittest.SkipTest("the seeded player has no profile yet")
        self.unranked_id = me.json()["id"]

        ranking = self._ranking()
        if not ranking:
            raise unittest.SkipTest("nobody has scored in this database yet")

        if self.unranked_id in {row["playerId"] for row in ranking}:
            raise unittest.SkipTest("the seeded player already scores")

        # Whoever leads the table: the one player whose place the suite can
        # name without reading the ranking again.
        self.scorer = ranking[0]

        created = self.client.post(
            "/organizers/me/tournaments",
            json=tournament_payload(company_id),
            headers=self.organizer,
        )
        self.assertEqual(created.status_code, 201, created.text)
        self.tournament_id = created.json()["id"]

    def tearDown(self):
        if self.tournament_id:
            purge_tournament(self.tournament_id)

    def _ranking(self) -> list:
        """The public ranking, read without a token."""
        response = self.client.get("/players/ranking")

        self.assertEqual(response.status_code, 200, response.text)

        return response.json()["items"]

    def _registrations(self, status: str = None) -> list:
        """The list the organizer reads of who signed up for the tournament."""
        url = f"/organizers/me/tournaments/{self.tournament_id}/registrations"
        response = self.client.get(
            f"{url}?status={status}" if status else url, headers=self.organizer
        )

        self.assertEqual(response.status_code, 200, response.text)

        return response.json()

    def _row_of(self, player_id: int, status: str = None) -> dict:
        """The row of one player in that list, asserting there is exactly one."""
        rows = [
            row for row in self._registrations(status) if row["playerId"] == player_id
        ]

        self.assertEqual(len(rows), 1, rows)

        return rows[0]

    def test_the_position_on_the_list_is_the_one_the_ranking_shows(self):
        """The organizer reads a place beside a name, and the player reads the
        same place in the public table. One fragment counts both, so the two
        cannot drift: a second ordering written for this screen would answer
        its own number the first time the tie-breaking rules changed."""
        seat_player(self.tournament_id, self.scorer["playerId"], status="confirmed")

        row = self._row_of(self.scorer["playerId"])

        self.assertEqual(row["playerPosition"], self.scorer["position"])
        self.assertEqual(
            row["playerPosition"],
            next(
                entry["position"]
                for entry in self._ranking()
                if entry["playerId"] == self.scorer["playerId"]
            ),
        )

    def test_a_player_who_never_scored_is_listed_with_no_position(self):
        """The proof that the join is a LEFT one, which is the difference
        between a list of who signed up and a list of who has points. Most of
        a field has never placed in anything; they are on the list, with a
        null position the screen prints as "sem ranking"."""
        seat_player(self.tournament_id, self.unranked_id, status="confirmed")

        row = self._row_of(self.unranked_id)

        self.assertIsNone(row["playerPosition"])
        self.assertEqual(row["playerScore"], 0)

    def test_both_kinds_of_player_come_back_in_the_same_single_list(self):
        """The two cases together, which is what an organizer actually opens:
        a tournament is a handful of ranked players and a crowd of newcomers,
        and all of them have to be in the one list the screen draws."""
        seat_player(self.tournament_id, self.scorer["playerId"], status="confirmed")
        seat_player(self.tournament_id, self.unranked_id, status="confirmed")

        positions = {
            row["playerId"]: row["playerPosition"] for row in self._registrations()
        }

        self.assertEqual(len(positions), 2)
        self.assertEqual(positions[self.scorer["playerId"]], self.scorer["position"])
        self.assertIsNone(positions[self.unranked_id])

    def test_the_status_filter_still_narrows_the_list(self):
        """The ranking join was added to the read the screen already used, and
        it changed nothing else about it: the organizer still opens the
        waitlist and the confirmed players separately, and each of those rows
        still carries its position."""
        seat_player(self.tournament_id, self.scorer["playerId"], status="waitlisted")
        seat_player(self.tournament_id, self.unranked_id, status="confirmed")

        waitlisted = self._registrations("waitlisted")
        confirmed = self._registrations("confirmed")

        self.assertEqual(len(waitlisted), 1)
        self.assertEqual(waitlisted[0]["playerId"], self.scorer["playerId"])
        self.assertEqual(waitlisted[0]["playerPosition"], self.scorer["position"])
        self.assertEqual(len(confirmed), 1)
        self.assertEqual(confirmed[0]["playerId"], self.unranked_id)

    def test_the_organizer_still_reads_the_contact_data(self):
        """Nothing was traded for the ranking column. This is the organizer
        reading their own tournament and they have to be able to reach the
        people in it, which is why the e-mail and the phone are here and in no
        public answer."""
        seat_player(self.tournament_id, self.unranked_id, status="confirmed")

        row = self._row_of(self.unranked_id)

        self.assertEqual(row["playerEmail"], PLAYER_EMAIL)
        self.assertIsNotNone(row["playerName"])
        self.assertIn("playerPhone", row)
