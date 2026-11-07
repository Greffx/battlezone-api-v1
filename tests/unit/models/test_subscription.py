"""
@module: test_subscription

The state of the plan, calculated from the status and the expiry, never stored.
"""

from datetime import datetime, timedelta
from unittest import TestCase
from unittest.mock import patch

from application.domain.enums.plan_state import PlanState
from application.domain.enums.subscription_status import SubscriptionStatus
from application.domain.models.organizer import Organizer
from application.domain.models.plan import Plan
from application.domain.models.subscription import Subscription

NOW = datetime(2026, 11, 5, 12)


def _subscription(status: SubscriptionStatus, expires_at: datetime) -> Subscription:
    """A subscription with this status and expiry"""
    return Subscription(
        organizer=Organizer(id=7, user_id=1, name="Gilson", email="g@email.com"),
        plan=Plan(id=2, name="Normal", price=4990, billing_period="monthly"),
        status=status,
        started_at=NOW - timedelta(days=30),
        expires_at=expires_at,
        created_at=NOW - timedelta(days=30),
    )


class TestSubscriptionState(TestCase):
    """Subscription.state, days_left"""

    def test_a_usable_plan_with_more_than_5_days_is_active(self):
        """5 days and one second is still active"""
        for status in (SubscriptionStatus.ACTIVE, SubscriptionStatus.TRIAL):
            with self.subTest(status=status):
                plan = _subscription(status, NOW + timedelta(days=5, seconds=1))

                self.assertEqual(plan.state(NOW), PlanState.ACTIVE)

    def test_exactly_5_days_left_is_already_expiring(self):
        """The window is inclusive"""
        plan = _subscription(SubscriptionStatus.ACTIVE, NOW + timedelta(days=5))

        self.assertEqual(plan.state(NOW), PlanState.EXPIRING)

    def test_one_second_left_is_expiring(self):
        """Usable until the very end"""
        plan = _subscription(SubscriptionStatus.ACTIVE, NOW + timedelta(seconds=1))

        self.assertEqual(plan.state(NOW), PlanState.EXPIRING)

    def test_a_plan_that_expires_exactly_now_cannot_use_the_platform(self):
        """The door of every 403: expires_at == now is closed, one second before is open"""
        for status in (SubscriptionStatus.ACTIVE, SubscriptionStatus.TRIAL):
            with self.subTest(status=status):
                at_the_limit = _subscription(status, NOW)
                one_second_left = _subscription(status, NOW + timedelta(seconds=1))

                with patch("application.domain.models.subscription.now", return_value=NOW):
                    self.assertFalse(at_the_limit.can_use_platform())
                    self.assertTrue(one_second_left.can_use_platform())

    def test_expiring_exactly_now_is_expired(self):
        """expires_at == now is not usable, as can_use_platform says"""
        plan = _subscription(SubscriptionStatus.ACTIVE, NOW)

        self.assertEqual(plan.state(NOW), PlanState.EXPIRED)

    def test_a_plan_past_its_expiry_is_expired(self):
        """Whatever the status says"""
        plan = _subscription(SubscriptionStatus.ACTIVE, NOW - timedelta(days=1))

        self.assertEqual(plan.state(NOW), PlanState.EXPIRED)

    def test_expired_and_cancelled_are_expired_even_with_days_ahead(self):
        """The status wins over the clock"""
        for status in (SubscriptionStatus.EXPIRED, SubscriptionStatus.CANCELLED):
            with self.subTest(status=status):
                plan = _subscription(status, NOW + timedelta(days=20))

                self.assertEqual(plan.state(NOW), PlanState.EXPIRED)

    def test_a_pending_plan_is_pending_not_expired(self):
        """It expires at the moment it was created, and still it never was paid"""
        for expires_at in (NOW, NOW + timedelta(days=20)):
            with self.subTest(expires_at=expires_at):
                plan = _subscription(SubscriptionStatus.PENDING, expires_at)

                self.assertEqual(plan.state(NOW), PlanState.PENDING)

    def test_days_left_rounds_up_and_stops_at_zero(self):
        """1 second is 1 day left, 2 days and 1 hour is 3, and a past expiry is 0"""
        cases = {
            timedelta(seconds=1): 1,
            timedelta(days=2, hours=1): 3,
            timedelta(days=5): 5,
            timedelta(0): 0,
            timedelta(days=-3): 0,
        }

        for delta, expected in cases.items():
            with self.subTest(delta=delta):
                plan = _subscription(SubscriptionStatus.ACTIVE, NOW + delta)

                self.assertEqual(plan.days_left(NOW), expected)
