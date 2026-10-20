"""
@module e2e.test_ranking_cancelled_registration_e2e

End-to-end of what a cancelled registration is worth in the public ranking:
nothing at all. The real app, the real database, no mocks. Skips when there is
no Postgres, which is the case on the pipeline runner.

The ranking sums `points_awarded` over the registrations of finished
tournaments, and it used to sum every row it found. The public history of a
profile reads the very same registrations and has always counted only the ones
somebody really sat down for. A tournament a player cancelled therefore
vanished from their history and went on paying points in the ranking: two
screens telling two stories about the same afternoon. This suite holds both to
one rule.

The awards are written straight through SQL instead of by closing a tournament
through the API. What has to be proved is what the ranking does with a row
that says `cancelled` and carries points, and the closing transaction will
never write one: it only pays registrations that are confirmed or checked in.
Reaching that state honestly is impossible, which is exactly why the filter
belongs in the query and not in the service.

Every tournament the suite creates is deleted afterwards and no player total
is ever written, so a run leaves the development database as it found it.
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

# Enough points to lead the ranking on its own, so a test that expects no
# movement is not passing because the award was too small to notice.
A_WINNING_AWARD = 10_000

# What the never-ranked player is given: big enough to be visible in the table,
# small enough to leave the order of everybody above them alone.
A_MODEST_AWARD = 300


def finish_tournament(tournament_id: int) -> None:
    """Close a tournament straight in the database, paying nobody.

    The ranking counts finished tournaments only, and the route that closes one
    also pays every placement into `player.score`. This suite is about what the
    ranking reads off the registrations, so it moves the status itself and
    writes the awards by hand.

    Args:
        tournament_id (int): tournament created by the test
    """
    connection = DbUtils.connect()

    try:
        with connection.cursor() as cur:
            cur.execute(
                "UPDATE tournament SET status = 'finished' WHERE id = %(id)s",
                {"id": tournament_id},
            )
            connection.commit()
    finally:
        connection.close()


def seed_award(
    tournament_id: int,
    player_id: int,
    *,
    status: str,
    placement: int,
    points: int,
) -> int:
    """Put one registration of a closed tournament in, with what it earned.

    Args:
        tournament_id (int): tournament the registration belongs to
        player_id (int): player who signed up
        status (str): status the row carries, `cancelled` or `confirmed`
        placement (int): where the player finished
        points (int): ranking points written on the row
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
                    registered_at,
                    placement,
                    points_awarded,
                    coins_awarded
                )
                VALUES (
                    %(player_id)s,
                    %(tournament_id)s,
                    %(status)s,
                    %(registered_at)s,
                    %(placement)s,
                    %(points)s,
                    0
                )
                RETURNING id
                """,
                {
                    "player_id": player_id,
                    "tournament_id": tournament_id,
                    "status": status,
                    "registered_at": datetime_utils.now(),
                    "placement": placement,
                    "points": points,
                },
            )
            created = cur.fetchone()["id"]
            connection.commit()

            return created
    finally:
        connection.close()


@unittest.skipUnless(HAS_DATABASE, "needs a live database")
class TestCancelledRegistrationInRankingE2E(TestCase):
    """A seat given back pays no points, wins nothing and moves nobody"""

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

        self.ranking_before = self._ranking()
        if not self.ranking_before:
            raise unittest.SkipTest("nobody has scored in this database yet")

        if self.unranked_id in self._scores(self.ranking_before):
            raise unittest.SkipTest("the seeded player already scores")

        # The last place of the table: whatever this suite hands them, a
        # ranking that counted it would have to reorder the whole list.
        self.scorer = self.ranking_before[-1]

        created = self.client.post(
            "/organizers/me/tournaments",
            json=tournament_payload(company_id),
            headers=self.organizer,
        )
        self.assertEqual(created.status_code, 201, created.text)
        self.tournament_id = created.json()["id"]

        finish_tournament(self.tournament_id)

    def tearDown(self):
        if self.tournament_id:
            purge_tournament(self.tournament_id)

    def _ranking(self) -> list:
        """The public ranking, read without a token."""
        response = self.client.get("/players/ranking")

        self.assertEqual(response.status_code, 200, response.text)

        return response.json()["items"]

    @staticmethod
    def _scores(ranking: list) -> dict:
        """Score by player id, out of a ranking payload."""
        return {row["playerId"]: row["score"] for row in ranking}

    @staticmethod
    def _wins(ranking: list) -> dict:
        """Wins by player id, out of a ranking payload."""
        return {row["playerId"]: row["wins"] for row in ranking}

    @staticmethod
    def _positions(ranking: list) -> dict:
        """Position by player id, out of a ranking payload."""
        return {row["playerId"]: row["position"] for row in ranking}

    def _profile(self, player_id: int) -> dict:
        """The public profile of a player, read without a token."""
        response = self.client.get(f"/players/{player_id}")

        self.assertEqual(response.status_code, 200, response.text)

        return response.json()

    def _history_rows(self, player_id: int) -> list:
        """The rows of a public history that are about this tournament."""
        return [
            row
            for row in self._profile(player_id)["history"]
            if row["tournamentId"] == self.tournament_id
        ]

    def test_a_cancelled_registration_pays_no_ranking_points(self):
        """The ranking is the public measure of how somebody plays, and a seat
        given back was never disputed. If the sum counted the row anyway,
        cancelling out of a tournament would be a way of keeping its points,
        and of taking a place in the table from somebody who turned up."""
        seed_award(
            self.tournament_id,
            self.scorer["playerId"],
            status="cancelled",
            placement=1,
            points=A_WINNING_AWARD,
        )

        after = self._scores(self._ranking())

        self.assertEqual(after[self.scorer["playerId"]], self.scorer["score"])
        self.assertEqual(after, self._scores(self.ranking_before))

    def test_a_cancelled_first_place_is_not_counted_as_a_win(self):
        """Wins come from the same rows as the points, counted by a FILTER on
        `placement = 1`. The status filter sits in the WHERE precisely so the
        two cannot disagree: a record of one win and no points would be a
        player who won a tournament they did not play."""
        seed_award(
            self.tournament_id,
            self.scorer["playerId"],
            status="cancelled",
            placement=1,
            points=A_WINNING_AWARD,
        )

        after = self._wins(self._ranking())

        self.assertEqual(after[self.scorer["playerId"]], self.scorer["wins"])
        self.assertEqual(after, self._wins(self.ranking_before))

    def test_a_cancelled_registration_cannot_move_a_position(self):
        """The position a player reads about themselves is counted over the
        same totals as the table, by a query of its own. Both have to ignore
        the cancelled row, or the profile would announce a place the ranking
        does not show, and everybody honestly above them would be pushed
        down."""
        seed_award(
            self.tournament_id,
            self.scorer["playerId"],
            status="cancelled",
            placement=1,
            points=A_WINNING_AWARD,
        )

        self.assertEqual(
            self._positions(self._ranking()),
            self._positions(self.ranking_before),
        )
        self.assertEqual(
            self._profile(self.scorer["playerId"])["position"],
            self.scorer["position"],
        )

    def test_a_player_whose_only_tournament_was_cancelled_is_not_ranked(self):
        """Their whole total is the cancelled row, so it falls to zero and the
        HAVING drops them: the ranking lists who has points, and padding it
        with people who have none would bury it. The position has to come back
        null for the same reason, because there is no place to report."""
        seed_award(
            self.tournament_id,
            self.unranked_id,
            status="cancelled",
            placement=1,
            points=A_MODEST_AWARD,
        )

        self.assertNotIn(self.unranked_id, self._scores(self._ranking()))
        self.assertIsNone(self._profile(self.unranked_id)["position"])

    def test_the_ranking_and_the_public_history_agree_on_a_cancelled_seat(self):
        """The bug this filter closes, stated as one assertion: both reads look
        at the same registration, so either both count it or neither does.
        While only the history filtered, a cancelled tournament was missing
        from the very profile that was supposed to explain the points."""
        seed_award(
            self.tournament_id,
            self.unranked_id,
            status="cancelled",
            placement=1,
            points=A_MODEST_AWARD,
        )

        self.assertEqual(self._history_rows(self.unranked_id), [])
        self.assertNotIn(self.unranked_id, self._scores(self._ranking()))

    def test_a_confirmed_registration_still_counts_exactly_as_before(self):
        """The guard against fixing one screen by breaking the other: the
        filter is here to drop a cancelled seat and nothing else. A player who
        turned up, placed first and was paid for it has to enter the ranking
        with those points, that win and a place in the table."""
        seed_award(
            self.tournament_id,
            self.unranked_id,
            status="confirmed",
            placement=1,
            points=A_MODEST_AWARD,
        )

        ranking = self._ranking()

        self.assertEqual(self._scores(ranking)[self.unranked_id], A_MODEST_AWARD)
        self.assertEqual(self._wins(ranking)[self.unranked_id], 1)
        self.assertEqual(
            self._profile(self.unranked_id)["position"],
            self._positions(ranking)[self.unranked_id],
        )

    def test_a_confirmed_registration_reaches_the_history_too(self):
        """The other half of the agreement: the row the ranking counted is the
        row the profile prints. One criterion, so the table and the page it
        links to are always talking about the same tournaments."""
        seed_award(
            self.tournament_id,
            self.unranked_id,
            status="confirmed",
            placement=1,
            points=A_MODEST_AWARD,
        )

        rows = self._history_rows(self.unranked_id)

        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["placement"], 1)
        self.assertEqual(rows[0]["pointsAwarded"], A_MODEST_AWARD)
