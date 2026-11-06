"""
@module: test_achievement_rules_repository

The writes of the achievements and of the yearly award: what is committed, what is undone, and
what is asked of the database.
"""

from application.domain.models.achievement_rule import UnlockedItem
from infrastructure.db.queries.achievement_rule_queries import (
    GRANT_ACHIEVEMENTS,
    GRANT_ANNUAL_AWARD,
    LIST_ACHIEVEMENT_PROGRESS,
)
from infrastructure.db.queries.player_queries import LIST_RANKING_OF_YEAR
from infrastructure.repositories.achievement_rules_repository import AchievementRulesRepository
from utils.exceptions.common_exceptions import RepositoryException

from tests.unit.unit_support import RepositoryTestCase

GRANTED_ROW = {"player_id": 7, "user_id": 70, "item_id": 3, "slug": "title-campeao", "name": "C"}
PROGRESS_ROW = {
    "item_id": 3,
    "slug": "title-campeao",
    "style_slug": "champion",
    "kind": "title",
    "name": "Campeão",
    "rarity": "mythic",
    "metric": "tournaments_won",
    "target": 1,
    "game": None,
    "current": 2,
    "unlocked": True,
    "acquired_at": None,
}


class TestGrant(RepositoryTestCase):
    """grant: one statement, committed, and undone when it fails"""

    repository = AchievementRulesRepository

    def test_it_asks_for_the_players_and_commits_what_was_written(self):
        """The ids go to the statement and the answer is the possessions written"""
        self._cursor_mock.fetchall.return_value = [GRANTED_ROW]

        result = self.sut.grant([7, 8])

        self.assertEqual(result, [UnlockedItem(**GRANTED_ROW)])
        self._cursor_mock.execute.assert_called_once_with(
            GRANT_ACHIEVEMENTS, {"player_ids": [7, 8]}
        )
        self._conn_mock.commit.assert_called_once()
        self._conn_mock.rollback.assert_not_called()

    def test_none_means_everybody(self):
        """The job of the past sends NULL"""
        self._cursor_mock.fetchall.return_value = []

        self.sut.grant(None)

        self.assertEqual(self._cursor_mock.execute.call_args.args[1], {"player_ids": None})

    def test_a_failure_rolls_back_and_is_a_repository_exception(self):
        """The transaction is undone: nothing half written stays open on the connection"""
        self._cursor_mock.execute.side_effect = Exception("db down")

        with self.assertRaises(RepositoryException):
            self.sut.grant([7])

        self._conn_mock.rollback.assert_called_once()
        self._conn_mock.commit.assert_not_called()


class TestGrantAnnualAward(RepositoryTestCase):
    """grant_annual_award: the year goes as text, a dry run is undone and a real one committed"""

    repository = AchievementRulesRepository

    def setUp(self):
        super().setUp()
        self._cursor_mock.fetchall.return_value = [GRANTED_ROW]

    def test_a_real_run_commits_and_sends_the_year_as_text(self):
        """variant is a VARCHAR: 2026 goes as "2026\""""
        result = self.sut.grant_annual_award([7, 8, 9], 2026)

        self.assertEqual(len(result), 1)
        self._cursor_mock.execute.assert_called_once_with(
            GRANT_ANNUAL_AWARD, {"player_ids": [7, 8, 9], "year": "2026"}
        )
        self._conn_mock.commit.assert_called_once()
        self._conn_mock.rollback.assert_not_called()

    def test_a_dry_run_answers_the_same_and_undoes_the_write(self):
        """Rollback and no commit, with the possessions that would have been written"""
        result = self.sut.grant_annual_award([7], 2026, dry_run=True)

        self.assertEqual(len(result), 1)
        self._conn_mock.rollback.assert_called_once()
        self._conn_mock.commit.assert_not_called()

    def test_a_failure_rolls_back_and_is_a_repository_exception(self):
        """Nothing stays open"""
        self._cursor_mock.execute.side_effect = Exception("db down")

        with self.assertRaises(RepositoryException):
            self.sut.grant_annual_award([7], 2026)

        self._conn_mock.rollback.assert_called_once()
        self._conn_mock.commit.assert_not_called()


class TestReads(RepositoryTestCase):
    """The progress and the ranking of a year"""

    repository = AchievementRulesRepository

    def test_the_progress_of_a_player_is_asked_with_that_player_only(self):
        """One id in the list, or an empty list for who has no row"""
        self._cursor_mock.fetchall.return_value = [PROGRESS_ROW]

        progress = self.sut.list_progress(44)

        self.assertEqual(progress[0].current, 2)
        self._cursor_mock.execute.assert_called_once_with(
            LIST_ACHIEVEMENT_PROGRESS, {"player_ids": [44]}
        )

        self.sut.list_progress(None)

        self.assertEqual(self._cursor_mock.execute.call_args.args[1], {"player_ids": []})

    def test_the_top_of_a_year_is_the_overall_slice(self):
        """year and limit as sent, game and state NULL"""
        self._cursor_mock.fetchall.return_value = [
            {"position": 1, "player_id": 7, "name": "Ash", "score": 900, "wins": 3}
        ]

        top = self.sut.list_top_of_year(2026, 3)

        self.assertEqual(top[0].player_id, 7)
        self._cursor_mock.execute.assert_called_once_with(
            LIST_RANKING_OF_YEAR, {"year": 2026, "limit": 3, "game": None, "state": None}
        )

    def test_a_failed_read_is_a_repository_exception(self):
        """Both reads"""
        self._cursor_mock.execute.side_effect = Exception("db down")

        with self.assertRaises(RepositoryException):
            self.sut.list_progress(1)

        with self.assertRaises(RepositoryException):
            self.sut.list_top_of_year(2026, 3)
