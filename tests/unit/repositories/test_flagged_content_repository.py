"""
@module: test_flagged_content_repository

The listing only reads: no commit, no write.
"""

from infrastructure.db.queries.flagged_content_queries import LIST_PUBLIC_NAMES
from infrastructure.repositories.flagged_content_repository import FlaggedContentRepository
from utils.exceptions.common_exceptions import RepositoryException

from tests.unit.unit_support import RepositoryTestCase

ROW = {"kind": "company", "id": 4, "name": "Loja do Pinto"}


class TestListPublicNames(RepositoryTestCase):
    """list_public_names: one read statement"""

    repository = FlaggedContentRepository

    def test_it_asks_for_the_names_and_changes_nothing(self):
        self._cursor_mock.fetchall.return_value = [ROW]

        self.assertEqual(self.sut.list_public_names(), [ROW])
        self._cursor_mock.execute.assert_called_once_with(LIST_PUBLIC_NAMES)
        self._conn_mock.commit.assert_not_called()

    def test_the_statement_reads_the_six_kinds_and_writes_nothing(self):
        for table in ("users", "player", "organizer", "company", "tournament", "saved_decklist"):
            with self.subTest(table):
                self.assertIn(f"FROM {table}", LIST_PUBLIC_NAMES)

        for verb in ("INSERT", "UPDATE", "DELETE"):
            self.assertNotIn(verb, LIST_PUBLIC_NAMES)

    def test_a_failure_is_a_repository_exception(self):
        self._cursor_mock.execute.side_effect = Exception("db down")

        with self.assertRaises(RepositoryException):
            self.sut.list_public_names()
