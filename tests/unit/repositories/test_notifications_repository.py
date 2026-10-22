"""
@module: test_notifications_repository
"""

from datetime import datetime

import pytest

from application.domain.enums.notification_type import NotificationType
from application.domain.models.notification import Notification
from infrastructure.repositories.notifications_repository import NotificationsRepository
from utils.exceptions.common_exceptions import RepositoryException

from tests.unit.unit_support import RepositoryTestCase

NOW = datetime(2099, 10, 1, 12)


@pytest.mark.usefixtures("notification_row")
class TestNotificationsRepository(RepositoryTestCase):
    """Tests for NotificationsRepository"""

    repository = NotificationsRepository

    def test_create_notification_success(self):
        """Create inserts, reloads the row and commits"""
        self._cursor_mock.fetchone.side_effect = [{"id": 70}, self.notification_row]

        result = self.sut.create(
            notification=Notification(
                user_id=1,
                type=NotificationType.WAITLIST_SEAT_OPEN,
                title="Abriu uma vaga",
                body="Uma vaga abriu em Cup do Bairro - Etapa 1.",
                link="/tournaments/30",
            )
        )

        self.assertEqual(result.id, 70)
        self.assertEqual(result.type, NotificationType.WAITLIST_SEAT_OPEN)
        self.assertIsNone(result.read_at)
        params = self._cursor_mock.execute.call_args_list[0].args[1]
        self.assertEqual(params["user_id"], 1)
        self.assertEqual(params["type"], "waitlist_seat_open")
        self.assertEqual(params["link"], "/tournaments/30")
        self._conn_mock.commit.assert_called_once()

    def test_list_by_user_sends_the_page(self):
        """The page becomes limit and offset"""
        self._cursor_mock.fetchall.return_value = [self.notification_row]

        result = self.sut.list_by_user(user_id=1, limit=20, offset=40)

        self.assertEqual(len(result), 1)
        self.assertEqual(result[0].title, "Abriu uma vaga")
        params = self._cursor_mock.execute.call_args.args[1]
        self.assertEqual(params, {"user_id": 1, "limit": 20, "offset": 40})

    def test_count_unread(self):
        """The badge is counted by user"""
        self._cursor_mock.fetchone.return_value = {"total": 5}

        self.assertEqual(self.sut.count_unread(user_id=1), 5)
        params = self._cursor_mock.execute.call_args.args[1]
        self.assertEqual(params, {"user_id": 1})

    def test_mark_all_as_read_answers_how_many_were_unread(self):
        """Only the unread rows are touched, and the count comes from the cursor"""
        self._cursor_mock.rowcount = 3

        result = self.sut.mark_all_as_read(user_id=1, read_at=NOW)

        self.assertEqual(result, 3)
        query, params = self._cursor_mock.execute.call_args.args
        self.assertEqual(params, {"user_id": 1, "read_at": NOW})
        self.assertIn("read_at IS NULL", query)
        self._conn_mock.commit.assert_called_once()

    def test_a_database_error_is_raised_as_a_repository_exception(self):
        """A database error surfaces as RepositoryException, and a failed write rolls back"""
        for method, call, rolls_back in (
            (
                "create",
                lambda: self.sut.create(
                    notification=Notification(
                        user_id=1,
                        type=NotificationType.TOURNAMENT_CANCELLED,
                        title="Torneio cancelado",
                    )
                ),
                True,
            ),
            ("list_by_user", lambda: self.sut.list_by_user(user_id=1, limit=20, offset=0), False),
            ("count_unread", lambda: self.sut.count_unread(user_id=1), False),
            (
                "mark_all_as_read",
                lambda: self.sut.mark_all_as_read(user_id=1, read_at=NOW),
                True,
            ),
        ):
            with self.subTest(method=method):
                # Each round starts from a clean slate. The calls recorded by
                # the previous one would make `rollback.assert_called_once()`
                # fail from the second write on, and dropping that assertion
                # is exactly the coverage this loop cannot afford to lose.
                self._conn_mock.reset_mock()
                self._cursor_mock.reset_mock()
                self._cursor_mock.execute.side_effect = Exception("DB error")

                with self.assertRaises(RepositoryException):
                    call()

                # It gives up on the first statement.
                self._cursor_mock.execute.assert_called_once()

                if rolls_back:
                    self._conn_mock.rollback.assert_called_once()
