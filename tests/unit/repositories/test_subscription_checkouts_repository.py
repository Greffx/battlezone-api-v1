"""
@module: test_subscription_checkouts_repository
"""

from datetime import datetime

from application.domain.models.plan import Plan
from application.domain.models.subscription_checkout import SubscriptionCheckout
from infrastructure.db.queries.subscription_checkout_queries import (
    CREATE_SUBSCRIPTION_CHECKOUT,
    GET_SUBSCRIPTION_CHECKOUT_BY_REFERENCE,
)
from infrastructure.repositories.subscription_checkouts_repository import (
    SubscriptionCheckoutsRepository,
)
from utils.exceptions.common_exceptions import RepositoryException

from tests.unit.unit_support import RepositoryTestCase

ROW = {
    "id": 5,
    "organizer_id": 7,
    "reference": "ref-1",
    "amount_cents": 4990,
    "created_at": datetime(2026, 11, 5, 12),
    "paid_at": None,
    "payment_id": None,
    "plan_id": 2,
    "plan_name": "Normal",
    "plan_price": 4990,
    "plan_billing_period": "monthly",
    "plan_company_limit": 3,
    "plan_free_tournament_limit": 2,
    "plan_active": True,
}


class TestSubscriptionCheckoutsRepository(RepositoryTestCase):
    """Tests for SubscriptionCheckoutsRepository"""

    repository = SubscriptionCheckoutsRepository

    def test_create_writes_the_checkout_and_commits(self):
        """The plan is stored by id, with the amount of the moment"""
        checkout = SubscriptionCheckout(
            organizer_id=7,
            plan=Plan(id=2, name="Normal", price=4990, billing_period="monthly"),
            reference="ref-1",
            amount_cents=4990,
            created_at=datetime(2026, 11, 5, 12),
        )

        self.sut.create(checkout)

        self.assertEqual(
            self._executed(CREATE_SUBSCRIPTION_CHECKOUT),
            [
                {
                    "organizer_id": 7,
                    "plan_id": 2,
                    "reference": "ref-1",
                    "amount_cents": 4990,
                    "created_at": datetime(2026, 11, 5, 12),
                }
            ],
        )
        self._conn_mock.commit.assert_called_once()

    def test_get_by_reference_builds_the_checkout_with_its_plan(self):
        """The row of the join becomes a checkout holding the plan"""
        self._cursor_mock.fetchone.return_value = ROW

        result = self.sut.get_by_reference("ref-1")

        self.assertEqual(result.id, 5)
        self.assertEqual(result.amount_cents, 4990)
        self.assertEqual(result.plan.name, "Normal")
        self.assertEqual(result.plan.company_limit, 3)
        self.assertIsNone(result.paid_at)
        self.assertEqual(
            self._executed(GET_SUBSCRIPTION_CHECKOUT_BY_REFERENCE), [{"reference": "ref-1"}]
        )

    def test_get_by_reference_unknown(self):
        """No row, no checkout"""
        self._cursor_mock.fetchone.return_value = None

        self.assertIsNone(self.sut.get_by_reference("nope"))

    def test_a_database_error_is_raised_as_a_repository_exception(self):
        """A failed write rolls back; a failed read only raises"""
        self._cursor_mock.execute.side_effect = Exception("DB error")

        with self.assertRaises(RepositoryException):
            self.sut.get_by_reference("ref-1")

        self._conn_mock.rollback.assert_not_called()

        with self.assertRaises(RepositoryException):
            self.sut.create(
                SubscriptionCheckout(
                    organizer_id=7,
                    plan=Plan(id=2, name="Normal", price=4990, billing_period="monthly"),
                    reference="ref-1",
                    amount_cents=4990,
                    created_at=datetime(2026, 11, 5, 12),
                )
            )

        self._conn_mock.rollback.assert_called_once()
