"""
@module: test_tournaments_batch_repository

The batch write and the lock of the store, which are what make a batch of
tournaments all or none.
"""

import pytest

from application.domain.enums.prize_kind import PrizeKind
from application.domain.enums.tournament_status import TournamentStatus
from application.domain.models.tournament_prize import TournamentPrize
from infrastructure.db.queries.tournament_queries import (
    CREATE_TOURNAMENT,
    CREATE_TOURNAMENT_PRIZE,
    GET_TOURNAMENT_BY_ID,
    LIST_PRIZES_BY_TOURNAMENT,
    LOCK_COMPANY,
)
from infrastructure.repositories.tournaments_repository import TournamentsRepository
from utils.exceptions.common_exceptions import RepositoryException

from tests.unit.unit_support import RepositoryTestCase


@pytest.mark.usefixtures("tournament_row")
class TestTournamentsBatchRepository(RepositoryTestCase):
    """Tests for TournamentsRepository.create_batch and lock_company"""

    repository = TournamentsRepository

    def _drafts(self, count: int):
        """Build `count` tournaments, as the service hands them over."""
        self._cursor_mock.fetchone.return_value = self.tournament_row
        base = self.sut.get_by_id(tournament_id=30)
        prizes = [TournamentPrize(placement=1, kind=PrizeKind.MONEY, amount_cents=5000)]
        self._cursor_mock.reset_mock()

        return [
            base.model_copy(
                update={
                    "id": None,
                    "name": f"Dia {n}",
                    "prizes": prizes,
                    "status": TournamentStatus.DRAFT,
                }
            )
            for n in range(count)
        ]

    def _ids_in_order(self, ids):
        """Make the cursor answer each insert with the next id, then the reload row."""
        answers = []
        for new_id in ids:
            answers += [{"id": new_id}, {**self.tournament_row, "id": new_id}]
        self._cursor_mock.fetchone.side_effect = answers

    def test_every_tournament_is_written_and_there_is_one_commit(self):
        """Three days, three inserts, three reloads, a single commit at the end"""
        drafts = self._drafts(3)
        self._ids_in_order([41, 42, 43])

        result = self.sut.create_batch(tournaments=drafts)

        self.assertEqual([t.id for t in result], [41, 42, 43])
        self.assertEqual(
            [p["name"] for p in self._executed(CREATE_TOURNAMENT)],
            ["Dia 0", "Dia 1", "Dia 2"],
        )
        self.assertEqual(
            [p["id"] for p in self._executed(GET_TOURNAMENT_BY_ID)], [41, 42, 43]
        )
        self.assertEqual(
            [p["tournament_id"] for p in self._executed(CREATE_TOURNAMENT_PRIZE)],
            [41, 42, 43],
        )
        self.assertEqual(len(self._executed(LIST_PRIZES_BY_TOURNAMENT)), 3)
        self.assertEqual(
            {p["status"] for p in self._executed(CREATE_TOURNAMENT)}, {"draft"}
        )
        self._conn_mock.commit.assert_called_once()
        self._conn_mock.rollback.assert_not_called()

    def test_the_commit_comes_after_the_last_write(self):
        """Nothing is committed while a tournament is still to be written"""
        drafts = self._drafts(2)
        self._ids_in_order([41, 42])
        order = []
        self._cursor_mock.execute.side_effect = lambda *_: order.append("execute")
        self._conn_mock.commit.side_effect = lambda: order.append("commit")

        self.sut.create_batch(tournaments=drafts)

        self.assertEqual(order[-1], "commit")
        self.assertEqual(order.count("commit"), 1)

    def test_a_failure_in_the_middle_rolls_back_and_never_commits(self):
        """The second tournament fails to insert: the first one is undone with it"""
        drafts = self._drafts(3)
        self._cursor_mock.fetchone.side_effect = [{"id": 41}, self.tournament_row]
        inserts = []

        def execute(query, *_):
            if query == CREATE_TOURNAMENT:
                inserts.append(query)

                if len(inserts) == 2:
                    raise Exception("boom")  # pylint: disable=broad-exception-raised

        self._cursor_mock.execute.side_effect = execute

        with self.assertRaises(RepositoryException):
            self.sut.create_batch(tournaments=drafts)

        self.assertEqual(len(inserts), 2)
        self._conn_mock.rollback.assert_called_once()
        self._conn_mock.commit.assert_not_called()

    def test_a_failed_commit_rolls_back_too(self):
        """The error of the commit itself is a repository error, with a rollback"""
        drafts = self._drafts(2)
        self._ids_in_order([41, 42])
        self._conn_mock.commit.side_effect = Exception("boom")

        with self.assertRaises(RepositoryException):
            self.sut.create_batch(tournaments=drafts)

        self._conn_mock.rollback.assert_called_once()

    def test_lock_company_locks_the_row_of_the_store(self):
        """FOR UPDATE on the company, without ending the transaction"""
        self.sut.lock_company(company_id=10)

        self.assertEqual(self._executed(LOCK_COMPANY), [{"id": 10}])
        self.assertIn("FOR UPDATE", LOCK_COMPANY)
        self.assertIn("FROM company", LOCK_COMPANY)
        self._conn_mock.commit.assert_not_called()
        self._conn_mock.rollback.assert_not_called()

    def test_a_failed_lock_rolls_back_and_is_a_repository_exception(self):
        """Nothing is left holding the row"""
        self._cursor_mock.execute.side_effect = Exception("boom")

        with self.assertRaises(RepositoryException):
            self.sut.lock_company(company_id=10)

        self._conn_mock.rollback.assert_called_once()
