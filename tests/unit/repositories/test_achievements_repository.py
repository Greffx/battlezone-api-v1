"""
@module: test_achievements_repository
"""

from datetime import datetime
from unittest import TestCase
from unittest.mock import MagicMock

from infrastructure.db.queries.achievement_queries import LIST_ACHIEVEMENTS_BY_PLAYER
from infrastructure.repositories.achievements_repository import AchievementsRepository
from utils.exceptions.common_exceptions import RepositoryException

ACHIEVEMENT_ROW = {
    "id": 4,
    "player_id": 2,
    "name": "Primeira vitoria",
    "description": "Ganhou o primeiro torneio",
    "acquired_at": datetime(2026, 10, 3, 15),
}


class TestListByPlayer(TestCase):
    """The badges a public profile draws, read from the table that holds them"""

    def setUp(self):
        self._conn_mock = MagicMock()
        self._cursor_mock = MagicMock()
        self._conn_mock.cursor.return_value.__enter__.return_value = self._cursor_mock

        self.sut = AchievementsRepository(connection=self._conn_mock)

    def test_the_badges_are_read_with_the_player_alone(self):
        """One player, one named parameter: the profile already knows who it
        is about, and nothing else narrows a list of badges."""
        self._cursor_mock.fetchall.return_value = [ACHIEVEMENT_ROW]

        achievements = self.sut.list_by_player(player_id=2)

        self.assertEqual(len(achievements), 1)
        self.assertEqual(achievements[0].name, "Primeira vitoria")
        self.assertEqual(achievements[0].acquired_at, datetime(2026, 10, 3, 15))
        self.assertEqual(
            self._cursor_mock.execute.call_args.args[1], {"player_id": 2}
        )

    def test_a_player_with_no_badge_is_an_empty_list(self):
        """Which is every player today: nothing in the platform awards an
        achievement yet. An empty list is the answer, and it is read from the
        table rather than assumed, so the first row ever written shows up."""
        self._cursor_mock.fetchall.return_value = []

        self.assertEqual(self.sut.list_by_player(player_id=2), [])

    def test_a_half_filled_row_is_still_a_badge(self):
        """Every column of the table but the id is nullable, and the table is
        older than anything that writes to it. A model that demanded a name
        would turn the first incomplete row into a 500 on a public page."""
        self._cursor_mock.fetchall.return_value = [
            {
                "id": 9,
                "player_id": 2,
                "name": None,
                "description": None,
                "acquired_at": None,
            }
        ]

        achievements = self.sut.list_by_player(player_id=2)

        self.assertEqual(achievements[0].id, 9)
        self.assertIsNone(achievements[0].name)
        self.assertIsNone(achievements[0].acquired_at)

    def test_list_by_player_exception(self):
        """A failed query is a RepositoryException and never a 500 of its own"""
        self._cursor_mock.execute.side_effect = Exception("DB error")

        with self.assertRaises(RepositoryException):
            self.sut.list_by_player(player_id=2)


class TestAchievementQueries(TestCase):
    """What the statement promises, which no mocked cursor can show"""

    def test_the_badges_come_newest_first(self):
        """A profile shows what somebody just earned before what they earned a
        year ago, and the order is the query's job and not a sort in Python."""
        self.assertIn("ORDER BY acquired_at DESC", LIST_ACHIEVEMENTS_BY_PLAYER)

    def test_a_badge_with_no_date_does_not_claim_to_be_the_newest(self):
        """The column is nullable, and in Postgres a DESC sort puts nulls
        first by default: without NULLS LAST a row nobody dated would head
        the list of what the player just achieved."""
        self.assertIn("NULLS LAST", LIST_ACHIEVEMENTS_BY_PLAYER)

    def test_the_statement_never_touches_the_player_row(self):
        """The player row holds the e-mail and the phone copied from the
        account, and this list is printed on a page served to anyone. There is
        nothing to join it for and a contact leak to lose."""
        self.assertNotIn("JOIN", LIST_ACHIEVEMENTS_BY_PLAYER)
        self.assertNotIn("email", LIST_ACHIEVEMENTS_BY_PLAYER)
        self.assertNotIn("coins", LIST_ACHIEVEMENTS_BY_PLAYER)
