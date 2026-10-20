"""
@module e2e.test_ranking_e2e

End-to-end of the public ranking and its filters: the real app, the real
database, no mocks. Skips when there is no Postgres, which is the case on the
pipeline runner.

What it leans on is the backfill of changeSet 031: the development database
holds two cup tournaments of Magic, closed before `points_awarded` existed,
whose points are in `player.score`. If the filtered ranking can report them,
the backfill did its job; if the overall ranking reports the same totals as
`player.score`, the two sources agree.

Nothing here writes, so there is nothing to put back.
"""

import unittest
from unittest import TestCase

from fastapi.testclient import TestClient

from application.domain.enums.card_game import CardGame
from main import app
from tests.e2e.e2e_support import database_available
from utils.sql_db_utils import DbUtils

HAS_DATABASE = database_available()


def cached_totals() -> dict:
    """The denormalized score of every player who has one, by player id.

    The ranking is summed from the awards of each registration, and this is
    the cache the navbar reads. They have to agree.

    Returns:
        dict: score by player id, for the players above zero
    """
    connection = DbUtils.connect()

    try:
        with connection.cursor() as cur:
            cur.execute("SELECT id, score FROM player WHERE score > 0")

            return {row["id"]: row["score"] for row in cur.fetchall()}
    finally:
        connection.close()


def a_finished_tournament() -> dict:
    """One closed tournament that paid somebody, with its game and its state.

    Returns:
        dict: `game` of the tournament and `state` of the host store, or an
            empty dict when the database holds no such tournament
    """
    connection = DbUtils.connect()

    try:
        with connection.cursor() as cur:
            cur.execute(
                """
                SELECT t.game, a.state
                FROM tournament t
                JOIN company c ON c.id = t.company_id
                JOIN address a ON a.id = c.address_id
                JOIN registration r ON r.tournament_id = t.id
                WHERE t.status = 'finished'
                  AND r.points_awarded > 0
                GROUP BY t.game, a.state
                ORDER BY SUM(r.points_awarded) DESC
                LIMIT 1
                """
            )
            row = cur.fetchone()

            return dict(row) if row else {}
    finally:
        connection.close()


@unittest.skipUnless(HAS_DATABASE, "needs a live database")
class TestRankingE2E(TestCase):
    """The ranking the whole platform reads, filters and all"""

    def setUp(self):
        self.client = TestClient(app)
        played = a_finished_tournament()

        if not played:
            raise unittest.SkipTest("no finished tournament has paid anybody")

        self.game = played["game"]
        self.state = played["state"]

    def _ranking(self, query: str = "") -> list:
        """Read the ranking and give back its rows."""
        response = self.client.get(f"/players/ranking{query}")

        self.assertEqual(response.status_code, 200, response.text)

        return response.json()["items"]

    def test_the_ranking_is_public(self):
        """A visitor deciding whether to play here reads it signed out"""
        self.assertTrue(self._ranking())

    def test_the_overall_ranking_agrees_with_the_cached_totals(self):
        """Two sources for one number is how two screens start disagreeing"""
        summed = {row["playerId"]: row["score"] for row in self._ranking()}

        self.assertEqual(summed, cached_totals())

    def test_the_ranking_is_ordered_by_score(self):
        """It is read from the top, so the top has to be the top"""
        scores = [row["score"] for row in self._ranking()]

        self.assertEqual(scores, sorted(scores, reverse=True))

    def test_the_positions_run_without_a_gap(self):
        """ROW_NUMBER, not RANK: never "3rd" twice and then a jump to 5th"""
        positions = [row["position"] for row in self._ranking()]

        self.assertEqual(positions, list(range(1, len(positions) + 1)))

    def test_no_row_carries_a_coin_balance(self):
        """Coins are a personal balance, and this table needs no login"""
        for row in self._ranking():
            with self.subTest(player=row["playerId"]):
                self.assertNotIn("coins", row)

    def test_the_history_was_backfilled_and_the_game_filter_finds_it(self):
        """Without the backfill this would answer that nobody ever scored"""
        filtered = self._ranking(f"?game={self.game}")

        self.assertTrue(
            filtered,
            f"no player scored at {self.game}: the backfill of "
            "points_awarded did not run",
        )

    def test_the_games_add_up_to_the_overall_ranking(self):
        """Every award belongs to exactly one game, so the slices tile it"""
        overall = sum(row["score"] for row in self._ranking())
        by_game = sum(
            row["score"]
            for game in CardGame
            for row in self._ranking(f"?game={game.value}")
        )

        self.assertEqual(by_game, overall)

    def test_the_state_filter_finds_the_store_that_hosted_it(self):
        """The state is the UF of the address of the host company"""
        filtered = self._ranking(f"?state={self.state}")

        self.assertTrue(filtered)

    def test_a_state_nobody_played_in_is_an_empty_ranking(self):
        """No tournament of this database is hosted in Acre"""
        self.assertEqual(self._ranking("?state=AC"), [])

    def test_a_filter_never_reports_more_than_the_overall_ranking(self):
        """One slice of the awards cannot be worth more than all of them"""
        overall = {row["playerId"]: row["score"] for row in self._ranking()}
        filtered = self._ranking(f"?game={self.game}")

        for row in filtered:
            with self.subTest(player=row["playerId"]):
                self.assertLessEqual(row["score"], overall[row["playerId"]])

    def test_both_filters_narrow_together(self):
        """The best player of one game in one state is a single request"""
        both = self._ranking(f"?game={self.game}&state={self.state}")
        by_game = self._ranking(f"?game={self.game}")

        self.assertEqual(
            {row["playerId"]: row["score"] for row in both},
            {row["playerId"]: row["score"] for row in by_game},
        )

    def test_a_lowercase_state_finds_the_same_players(self):
        """A client that does not shout is answered all the same"""
        upper = self._ranking(f"?state={self.state.upper()}")
        lower = self._ranking(f"?state={self.state.lower()}")

        self.assertEqual(upper, lower)

    def test_a_game_that_does_not_exist_is_refused(self):
        """A typo must not quietly come back as the overall ranking"""
        response = self.client.get("/players/ranking?game=xadrez")

        self.assertEqual(response.status_code, 422, response.text)

    def test_a_state_that_is_not_a_uf_is_refused(self):
        """Two letters, which is what the address column holds"""
        response = self.client.get("/players/ranking?state=RioGrandeDoSul")

        self.assertEqual(response.status_code, 422, response.text)

    def test_the_ranking_carries_no_contact_data(self):
        """It is readable without a login, and the player row holds e-mails"""
        for row in self._ranking():
            with self.subTest(player=row["playerId"]):
                self.assertNotIn("email", row)
                self.assertNotIn("phone", row)
