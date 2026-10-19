"""
@module e2e.test_finish_tournament_e2e

End-to-end of the organizer closing a tournament and the ranking points
landing on the score of the player: the real app, the real database, no mocks.
Skips when there is no Postgres, which is the case on the pipeline runner.

The score of the seeded player is read before and put back afterwards, so a
run of this suite leaves the development database as it found it.
"""

import unittest
from datetime import timedelta
from typing import Optional
from unittest import TestCase

from fastapi.testclient import TestClient
from httpx import Response

from main import app
from tests.e2e.e2e_support import (
    ORGANIZER_EMAIL,
    PLAYER_EMAIL,
    active_company_id,
    auth_header,
    database_available,
    purge_tournament,
    shift_tournament_dates,
    tournament_payload,
)
from utils import datetime_utils
from utils.sql_db_utils import DbUtils

HAS_DATABASE = database_available()

# The tournament of this suite is a cup, which doubles the base of every
# placement: first place is worth 100 x 2. The expected gain is written out
# instead of imported from the domain, so a change to the table of points
# fails this test instead of travelling through it unnoticed.
FIRST_PLACE_POINTS_IN_A_CUP = 200
CUP_RANKING_POINTS = [
    {"placement": 1, "points": 200},
    {"placement": 2, "points": 140},
    {"placement": 3, "points": 100},
    {"placement": 4, "points": 70},
    {"placement": 5, "points": 50},
]


def player_score(email: str) -> Optional[int]:
    """Score of the player behind an account, straight from the database.

    No route answers it today, and the whole point of closing a tournament is
    what it does to this number.

    Args:
        email (str): account of the player
    Returns:
        Optional[int]: score, or None when the account has no player profile
    """
    connection = DbUtils.connect()

    try:
        with connection.cursor() as cur:
            cur.execute(
                """
                SELECT p.score
                FROM player p
                JOIN users u ON u.id = p.user_id
                WHERE u.email = %(email)s
                """,
                {"email": email},
            )
            row = cur.fetchone()

            return row["score"] if row else None
    finally:
        connection.close()


def set_player_score(email: str, score: int) -> None:
    """Put the score of a player back to what the test found.

    The points are paid for real, and the seeded player is shared with every
    other suite and with whoever is using the development database.

    Args:
        email (str): account of the player
        score (int): score to restore
    """
    connection = DbUtils.connect()

    try:
        with connection.cursor() as cur:
            cur.execute(
                """
                UPDATE player p
                SET score = %(score)s
                FROM users u
                WHERE u.id = p.user_id AND u.email = %(email)s
                """,
                {"email": email, "score": score},
            )
            connection.commit()
    finally:
        connection.close()


@unittest.skipUnless(HAS_DATABASE, "needs a live database")
class TestFinishTournamentE2E(TestCase):
    """The organizer closes the tournament and the standings become points"""

    def setUp(self):
        self.client = TestClient(app)
        self.organizer = auth_header(ORGANIZER_EMAIL)
        self.player = auth_header(PLAYER_EMAIL)
        self.tournament_id = None
        self.score_before = None

        company_id = active_company_id()
        if company_id is None:
            raise unittest.SkipTest("the seeded organizer has no active company")

        created = self.client.post(
            "/organizers/me/tournaments",
            json=tournament_payload(company_id),
            headers=self.organizer,
        )
        self.assertEqual(created.status_code, 201, created.text)
        self.tournament_id = created.json()["id"]

        published = self.client.post(
            f"/organizers/me/tournaments/{self.tournament_id}/publish",
            headers=self.organizer,
        )
        self.assertEqual(published.status_code, 200, published.text)

        registered = self.client.post(
            f"/tournaments/{self.tournament_id}/registrations",
            headers=self.player,
        )
        self.assertIn(registered.status_code, (200, 201), registered.text)
        self.registration_id = registered.json()["id"]
        self.score_before = player_score(PLAYER_EMAIL)

    def tearDown(self):
        if self.score_before is not None:
            set_player_score(PLAYER_EMAIL, self.score_before)

        if self.tournament_id:
            purge_tournament(self.tournament_id)

    def _move_to_the_past(self) -> None:
        """Put the tournament two days behind, so it reads as already played.

        The API refuses to create a tournament that started, which is right,
        and the standings of a tournament are typed after it was played.
        """
        now = datetime_utils.now()
        shift_tournament_dates(
            self.tournament_id,
            (now - timedelta(days=2)).strftime("%Y-%m-%dT%H:%M:%S"),
            (now - timedelta(days=2) + timedelta(hours=6)).strftime("%Y-%m-%dT%H:%M:%S"),
            (now - timedelta(days=3)).strftime("%Y-%m-%dT%H:%M:%S"),
        )

    def _finish(self, placements: list) -> Response:
        """Call the closing route with these standings."""
        return self.client.post(
            f"/organizers/me/tournaments/{self.tournament_id}/finish",
            json={"placements": placements},
            headers=self.organizer,
        )

    def test_finishing_pays_the_ranking_points_of_the_standings(self):
        """The whole point: first place in a cup is worth 200 on the score"""
        self._move_to_the_past()

        response = self._finish([{"registrationId": self.registration_id, "placement": 1}])

        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["status"], "finished")
        self.assertEqual(response.json()["storedStatus"], "finished")
        self.assertEqual(
            player_score(PLAYER_EMAIL),
            self.score_before + FIRST_PLACE_POINTS_IN_A_CUP,
        )

    def test_finishing_writes_the_placement_on_the_registration(self):
        """The organizer screen reads the standings back from the registrations"""
        self._move_to_the_past()

        self._finish([{"registrationId": self.registration_id, "placement": 1}])

        registrations = self.client.get(
            f"/organizers/me/tournaments/{self.tournament_id}/registrations",
            headers=self.organizer,
        )

        self.assertEqual(registrations.status_code, 200, registrations.text)
        placed = [
            item for item in registrations.json() if item["id"] == self.registration_id
        ]
        self.assertEqual(placed[0]["placement"], 1)

    def test_finishing_twice_pays_nothing_the_second_time(self):
        """A double click cannot hand the same player 400 points"""
        self._move_to_the_past()
        placements = [{"registrationId": self.registration_id, "placement": 1}]

        first = self._finish(placements)
        again = self._finish(placements)

        self.assertEqual(first.status_code, 200, first.text)
        self.assertEqual(again.status_code, 409, again.text)
        self.assertEqual(
            player_score(PLAYER_EMAIL),
            self.score_before + FIRST_PLACE_POINTS_IN_A_CUP,
        )

    def test_an_open_tournament_cannot_be_finished(self):
        """The dates were left alone: nobody has played this one yet"""
        response = self._finish(
            [{"registrationId": self.registration_id, "placement": 1}]
        )

        self.assertEqual(response.status_code, 409, response.text)
        self.assertEqual(player_score(PLAYER_EMAIL), self.score_before)

    def test_a_player_who_gave_the_seat_back_cannot_be_placed(self):
        """Somebody who cancelled did not play, so there is nothing to pay"""
        self._move_to_the_past()
        cancelled = self.client.delete(
            f"/tournaments/{self.tournament_id}/registrations/me",
            headers=self.player,
        )
        self.assertIn(cancelled.status_code, (200, 204), cancelled.text)

        response = self._finish(
            [{"registrationId": self.registration_id, "placement": 1}]
        )

        self.assertEqual(response.status_code, 409, response.text)
        self.assertEqual(player_score(PLAYER_EMAIL), self.score_before)

    def test_an_empty_list_closes_the_tournament_without_paying(self):
        """A tournament nobody scored in is still a tournament that ended"""
        self._move_to_the_past()

        response = self._finish([])

        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["storedStatus"], "finished")
        self.assertEqual(player_score(PLAYER_EMAIL), self.score_before)

    def test_the_public_detail_tells_the_player_what_the_places_are_worth(self):
        """What the registration screen shows before the player signs up"""
        response = self.client.get(f"/tournaments/{self.tournament_id}")

        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["rankingPoints"], CUP_RANKING_POINTS)
