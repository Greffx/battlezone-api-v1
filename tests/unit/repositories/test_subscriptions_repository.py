"""
@module: test_subscriptions_repository
"""


from datetime import datetime

import pytest
from psycopg2 import errors

from application.domain.enums.subscription_status import SubscriptionStatus
from application.domain.models.organizer import Organizer
from application.domain.models.plan import Plan
from application.domain.models.subscription import Subscription
from infrastructure.db.queries.subscription_checkout_queries import (
    MARK_SUBSCRIPTION_CHECKOUT_PAID,
)
from infrastructure.db.queries.subscription_queries import (
    APPLY_PAYMENT_TO_SUBSCRIPTION,
    GET_SUBSCRIPTION_BY_ID,
    START_TRIAL_ON_PENDING_SUBSCRIPTION,
)
from infrastructure.repositories.subscriptions_repository import (
    SubscriptionsRepository,
)
from utils.exceptions.common_exceptions import DuplicateRecordException, RepositoryException

from tests.unit.unit_support import RepositoryTestCase


@pytest.mark.usefixtures(
    "user",
    "plan",
    "organizer",
    "subscription",
    "subscription_with_joins"
)
class TestSubscriptionsRepository(RepositoryTestCase):
    """Tests for SubscriptionsRepository"""

    repository = SubscriptionsRepository

    def setUp(self):
        super().setUp()

        self.plan = Plan(**self.plan)
        self.organizer = Organizer(**self.organizer)

        subscription_data = type(self).subscription.copy()

        subscription_data["status"] = SubscriptionStatus(subscription_data["status"])

        self.subscription = Subscription(
            **subscription_data,
            organizer=self.organizer,
            plan=self.plan,
        )

    def test_create_subscription_success(self):
        """Test creating a subscriptions.json"""

        self._cursor_mock.fetchone.return_value = (
            self.subscription_with_joins
        )

        result = self.sut.create(self.subscription)

        self.assertIsNotNone(result)

        self.assertEqual(self._cursor_mock.execute.call_count, 2)
        self._conn_mock.commit.assert_called_once()

    def test_get_by_id_success(self):
        """Test get_by_id returns subscriptions.json"""

        self._cursor_mock.fetchone.return_value = (
            self.subscription_with_joins
        )

        result = self.sut.get_by_id(1)

        self.assertIsNotNone(result)
        self.assertEqual(result.plan.free_tournament_limit, 1)

        self._cursor_mock.execute.assert_called_once()

    def test_get_by_id_not_found(self):
        """Test get_by_id returns None"""

        self._cursor_mock.fetchone.return_value = None

        result = self.sut.get_by_id(999)

        self.assertIsNone(result)

    def test_get_by_organizer_id_success(self):
        """Test finding a subscriptions.json by organizer"""

        self._cursor_mock.fetchone.return_value = (
            self.subscription_with_joins
        )

        result = self.sut.get_by_organizer_id(
            self.organizer.id
        )

        self.assertIsNotNone(result)

        self._cursor_mock.execute.assert_called_once()

    def test_get_by_organizer_id_not_found(self):
        """Test no subscriptions.json found for organizer"""

        self._cursor_mock.fetchone.return_value = None

        result = self.sut.get_by_organizer_id(
            self.organizer.id
        )

        self.assertIsNone(result)

    def test_update_subscription_success(self):
        """Test updating a subscription"""

        self._cursor_mock.fetchone.return_value = self.subscription_with_joins

        result = self.sut.update(self.subscription)

        self.assertIsNotNone(result)

        self.assertEqual(
            self._cursor_mock.execute.call_count,
            2,
        )

        self._conn_mock.commit.assert_called_once()

    def test_apply_payment_marks_the_checkout_and_saves_the_subscription_together(self):
        """One transaction: the checkout row is taken first, then the subscription is updated"""
        self._cursor_mock.rowcount = 1
        self._cursor_mock.fetchone.return_value = self.subscription_with_joins
        paid_at = datetime(2026, 11, 5, 12)

        result = self.sut.apply_payment(7, 2, 5, "123", paid_at)

        self.assertIsNotNone(result)
        self.assertEqual(
            self._queries(),
            [
                MARK_SUBSCRIPTION_CHECKOUT_PAID,
                APPLY_PAYMENT_TO_SUBSCRIPTION,
                GET_SUBSCRIPTION_BY_ID,
            ],
        )
        # No expiry travels to the database: it is worked out by the update, on the locked row.
        self.assertEqual(
            self._executed(APPLY_PAYMENT_TO_SUBSCRIPTION),
            [{"id": 7, "plan_id": 2, "moment": paid_at}],
        )
        self.assertEqual(
            self._executed(MARK_SUBSCRIPTION_CHECKOUT_PAID),
            [{"id": 5, "payment_id": "123", "paid_at": paid_at}],
        )
        self._conn_mock.commit.assert_called_once()
        self._conn_mock.rollback.assert_not_called()

    def test_apply_payment_of_a_checkout_already_taken_changes_nothing(self):
        """The guard on paid_at matched no row: the subscription is not touched"""
        self._cursor_mock.rowcount = 0

        result = self.sut.apply_payment(7, 2, 5, "123", datetime(2026, 11, 5))

        self.assertIsNone(result)
        self.assertEqual(self._queries(), [MARK_SUBSCRIPTION_CHECKOUT_PAID])
        self._conn_mock.commit.assert_not_called()
        self._conn_mock.rollback.assert_called_once()

    def test_the_update_that_applies_a_payment_works_the_expiry_out_itself(self):
        """The row it holds the lock of decides: 30 days from its own expiry while usable, else
        from now"""
        sql = " ".join(APPLY_PAYMENT_TO_SUBSCRIPTION.split())

        self.assertIn("status IN ('trial', 'active') AND expires_at > %(moment)s", sql)
        self.assertIn("THEN expires_at ELSE %(moment)s END ) + INTERVAL '30 days'", sql)
        self.assertNotIn("%(expires_at)s", sql)

    def test_start_trial_updates_a_pending_row_and_reads_it_back(self):
        """The guard on the status is in the statement; the row comes back on success"""
        self._cursor_mock.rowcount = 1
        self._cursor_mock.fetchone.return_value = self.subscription_with_joins
        started = datetime(2026, 11, 5, 12)
        ends = datetime(2026, 12, 5, 12)

        result = self.sut.start_trial(7, 1, started, ends)

        self.assertIsNotNone(result)
        self.assertEqual(
            self._executed(START_TRIAL_ON_PENDING_SUBSCRIPTION),
            [{"id": 7, "plan_id": 1, "started_at": started, "expires_at": ends}],
        )
        self.assertIn("status = 'pending'", START_TRIAL_ON_PENDING_SUBSCRIPTION)
        self._conn_mock.commit.assert_called_once()

    def test_start_trial_on_a_row_that_is_no_longer_pending_changes_nothing(self):
        """No row matched: None, and the transaction is let go"""
        self._cursor_mock.rowcount = 0

        result = self.sut.start_trial(7, 1, datetime(2026, 11, 5), datetime(2026, 12, 5))

        self.assertIsNone(result)
        self._conn_mock.commit.assert_not_called()
        self._conn_mock.rollback.assert_called_once()

    def test_create_with_the_organizer_already_holding_a_row_is_a_duplicate(self):
        """The unique constraint of the organizer is a duplicate, not a failure"""
        self._cursor_mock.execute.side_effect = errors.UniqueViolation("uq_subscription_organizer")

        with self.assertRaises(DuplicateRecordException):
            self.sut.create(self.subscription)

        self._conn_mock.rollback.assert_called_once()

    def test_a_database_error_is_raised_as_a_repository_exception(self):
        """A database error surfaces as RepositoryException, and a failed write rolls back"""
        for method, call, rolls_back in (
            ("create", lambda: self.sut.create(self.subscription), True),
            ("get_by_id", lambda: self.sut.get_by_id(1), False),
            (
                "get_by_organizer_id",
                lambda: self.sut.get_by_organizer_id(self.organizer.id),
                False,
            ),
            ("update", lambda: self.sut.update(self.subscription), True),
            (
                "apply_payment",
                lambda: self.sut.apply_payment(7, 2, 5, "123", datetime(2026, 11, 5)),
                True,
            ),
            (
                "start_trial",
                lambda: self.sut.start_trial(7, 1, datetime(2026, 11, 5), datetime(2026, 12, 5)),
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
