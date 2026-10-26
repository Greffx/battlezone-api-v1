"""
@module: test_subscriptions_service
"""

from datetime import datetime, timedelta
from unittest import TestCase
from unittest.mock import MagicMock, patch

import pytest
import requests

from application.domain.enums.subscription_status import SubscriptionStatus
from application.domain.models.organizer import Organizer
from application.domain.models.plan import Plan
from application.domain.models.subscription import Subscription
from application.services.subscriptions_service import (
    SubscriptionsService,
)
from utils.exceptions.common_exceptions import (
    ExternalServiceException,
    SubscriptionException,
)

PREFERENCE = {
    "id": "pref-1",
    "init_point": "https://www.mercadopago.com.br/checkout/v1/redirect?pref_id=pref-1",
}


@pytest.mark.usefixtures(
    "user",
    "plan",
    "organizer",
    "subscription",
    "subscription_with_joins",
)
class TestSubscriptionsService(TestCase):
    """Test SubscriptionsService class"""

    def setUp(self):
        self.subscriptions_repository = MagicMock()
        self.organizers_repository = MagicMock()
        self.plans_service = MagicMock()
        self.mercado_pago_client = MagicMock()
        self.mercado_pago_client.create_preference.return_value = PREFERENCE

        self.sut = SubscriptionsService(
            subscriptions_repository=self.subscriptions_repository,
            organizers_repository=self.organizers_repository,
            plans_service=self.plans_service,
            mercado_pago_client=self.mercado_pago_client,
        )

        self.plan_model = Plan(**self.plan)
        self.organizer_model = Organizer(**self.organizer)

        self.subscription_model = Subscription(
            **{
                **self.subscription,
                "status": self.subscription["status"],
            },
            organizer=self.organizer_model,
            plan=self.plan_model,
        )

    def test_create_subscription_success(self):
        """Test creating subscription successfully"""

        self.plans_service.get_available.return_value = self.plan_model

        self.subscriptions_repository.get_by_organizer_id.return_value = None

        self.subscriptions_repository.create.return_value = (
            self.subscription_model
        )

        result = self.sut.create_subscription(
            organizer=self.organizer_model,
            plan_id=self.plan_model.id,
        )

        self.assertIsNotNone(result)

        self.plans_service.get_available.assert_called_once_with(
            plan_id=self.plan_model.id
        )

        self.subscriptions_repository.create.assert_called_once()

    def test_create_subscription_paid_plan_returns_the_checkout_url(self):
        """A paid plan opens a checkout and keeps the subscription pending"""

        self.plans_service.get_available.return_value = self.plan_model
        self.subscriptions_repository.get_by_organizer_id.return_value = None
        self.subscriptions_repository.create.side_effect = lambda subscription: subscription

        result = self.sut.create_subscription(
            organizer=self.organizer_model,
            plan_id=self.plan_model.id,
        )

        self.assertEqual(result["checkout_url"], PREFERENCE["init_point"])
        self.assertEqual(result["subscription"].status, SubscriptionStatus.PENDING)

    def test_create_subscription_sends_the_reference_it_stores(self):
        """The external_reference of the checkout is the payment_reference saved"""

        self.plans_service.get_available.return_value = self.plan_model
        self.subscriptions_repository.get_by_organizer_id.return_value = None
        self.subscriptions_repository.create.side_effect = lambda subscription: subscription

        result = self.sut.create_subscription(
            organizer=self.organizer_model,
            plan_id=self.plan_model.id,
        )

        _, kwargs = self.mercado_pago_client.create_preference.call_args
        self.assertIsNotNone(result["subscription"].payment_reference)
        self.assertEqual(
            kwargs["external_reference"], result["subscription"].payment_reference
        )

    def test_create_subscription_sends_the_price_in_reais(self):
        """The plan price is stored in cents and the gateway takes reais"""

        paid_plan = Plan(**{**self.plan, "price": 4990})
        self.plans_service.get_available.return_value = paid_plan
        self.subscriptions_repository.get_by_organizer_id.return_value = None

        self.sut.create_subscription(
            organizer=self.organizer_model,
            plan_id=paid_plan.id,
        )

        _, kwargs = self.mercado_pago_client.create_preference.call_args
        self.assertEqual(kwargs["unit_price"], 49.9)

    def test_create_subscription_free_plan_skips_the_gateway(self):
        """A plan with price zero is activated at once, with no checkout"""

        free_plan = Plan(**{**self.plan, "price": 0})
        self.plans_service.get_available.return_value = free_plan
        self.subscriptions_repository.get_by_organizer_id.return_value = None
        self.subscriptions_repository.create.side_effect = lambda subscription: subscription

        result = self.sut.create_subscription(
            organizer=self.organizer_model,
            plan_id=free_plan.id,
        )

        self.assertIsNone(result["checkout_url"])
        self.assertEqual(result["subscription"].status, SubscriptionStatus.ACTIVE)
        self.mercado_pago_client.create_preference.assert_not_called()

    def test_create_subscription_gateway_unavailable(self):
        """A gateway outage is a 503 and no subscription is written"""

        self.plans_service.get_available.return_value = self.plan_model
        self.subscriptions_repository.get_by_organizer_id.return_value = None
        self.mercado_pago_client.create_preference.side_effect = requests.Timeout("timeout")

        with self.assertRaises(ExternalServiceException):
            self.sut.create_subscription(
                organizer=self.organizer_model,
                plan_id=self.plan_model.id,
            )

        self.subscriptions_repository.create.assert_not_called()

    def test_create_subscription_plan_not_found(self):
        """Test create subscription with nonexistent plan"""

        self.plans_service.get_available.return_value = None

        with self.assertRaises(SubscriptionException):
            self.sut.create_subscription(
                organizer=self.organizer_model,
                plan_id=999,
            )

    def test_create_subscription_plan_inactive(self):
        """Test create subscription with inactive plan"""

        inactive_plan = Plan(
            **{
                **self.plan,
                "active": False,
            }
        )

        self.plans_service.get_available.return_value = (
            inactive_plan
        )

        with self.assertRaises(SubscriptionException):
            self.sut.create_subscription(
                organizer=self.organizer_model,
                plan_id=inactive_plan.id,
            )

    def test_create_subscription_already_exists(self):
        """Test organizer already has subscription"""

        self.plans_service.get_available.return_value = self.plan_model

        self.subscriptions_repository.get_by_organizer_id.return_value = (
            self.subscription_model
        )

        with self.assertRaises(SubscriptionException):
            self.sut.create_subscription(
                organizer=self.organizer_model,
                plan_id=self.plan_model.id,
            )

    def test_get_subscription_by_id_success(self):
        """Test get subscription by id"""

        self.subscriptions_repository.get_by_id.return_value = (
            self.subscription_model
        )

        result = self.sut.get_subscription_by_id(1)

        self.assertIsNotNone(result)

        self.subscriptions_repository.get_by_id.assert_called_once_with(
            subscription_id=1
        )

    def test_get_subscription_by_id_not_found(self):
        """Test get subscription by id not found"""

        self.subscriptions_repository.get_by_id.return_value = None

        with self.assertRaises(SubscriptionException):
            self.sut.get_subscription_by_id(1)

    def test_get_subscription_by_organizer_success(self):
        """Test get subscription by organizer"""

        self.subscriptions_repository.get_by_organizer_id.return_value = (
            self.subscription_model
        )

        result = self.sut.get_subscription_by_organizer_id(
            self.organizer_model.id
        )

        self.assertIsNotNone(result)

        self.subscriptions_repository.get_by_organizer_id.assert_called_once_with(
            organizer_id=self.organizer_model.id
        )

    def test_get_subscription_by_organizer_not_found(self):
        """Test get subscription by organizer not found"""

        self.subscriptions_repository.get_by_organizer_id.return_value = None

        with self.assertRaises(SubscriptionException):
            self.sut.get_subscription_by_organizer_id(
                self.organizer_model.id
            )

    def _pending_subscription(self) -> Subscription:
        """A subscription waiting for its payment"""
        return Subscription(
            **{**self.subscription, "status": SubscriptionStatus.PENDING},
            organizer=self.organizer_model,
            plan=Plan(**{**self.plan, "price": 4990}),
        )

    @staticmethod
    def _payment(**overrides) -> dict:
        """A gateway payment for the pending subscription"""
        return {
            "id": 123,
            "status": "approved",
            "external_reference": "mock_payment_reference",
            "transaction_amount": 49.9,
            **overrides,
        }

    def test_confirm_payment_approved_activates(self):
        """An approved payment of the right amount activates the subscription"""

        self.mercado_pago_client.get_payment.return_value = self._payment()
        self.subscriptions_repository.get_by_payment_reference.return_value = (
            self._pending_subscription()
        )
        self.subscriptions_repository.update.side_effect = lambda subscription: subscription

        result = self.sut.confirm_payment(payment_id="123")

        self.assertEqual(result.status, SubscriptionStatus.ACTIVE)
        self.mercado_pago_client.get_payment.assert_called_once_with(payment_id="123")
        self.subscriptions_repository.get_by_payment_reference.assert_called_once_with(
            payment_reference="mock_payment_reference"
        )
        self.subscriptions_repository.update.assert_called_once()

    def test_confirm_payment_not_approved_changes_nothing(self):
        """A pending, rejected or cancelled payment activates nothing"""

        for status in ("pending", "in_process", "rejected", "cancelled"):
            with self.subTest(status=status):
                self.subscriptions_repository.reset_mock()
                self.mercado_pago_client.get_payment.return_value = self._payment(
                    status=status
                )

                result = self.sut.confirm_payment(payment_id="123")

                self.assertIsNone(result)
                self.subscriptions_repository.update.assert_not_called()

    def test_confirm_payment_already_active_is_idempotent(self):
        """A resent notification leaves an active subscription as it is"""

        active = self._pending_subscription()
        active.status = SubscriptionStatus.ACTIVE
        self.mercado_pago_client.get_payment.return_value = self._payment()
        self.subscriptions_repository.get_by_payment_reference.return_value = active

        result = self.sut.confirm_payment(payment_id="123")

        self.assertIs(result, active)
        self.subscriptions_repository.update.assert_not_called()

    def test_confirm_payment_unknown_reference(self):
        """A payment that matches no subscription activates nothing"""

        self.mercado_pago_client.get_payment.return_value = self._payment()
        self.subscriptions_repository.get_by_payment_reference.return_value = None

        self.assertIsNone(self.sut.confirm_payment(payment_id="123"))
        self.subscriptions_repository.update.assert_not_called()

    def test_confirm_payment_price_changed_after_checkout(self):
        """A plan repriced while the checkout was open still activates on payment"""

        pending = self._pending_subscription()
        pending.plan = Plan(**{**self.plan, "price": 5990})
        self.mercado_pago_client.get_payment.return_value = self._payment(
            transaction_amount=49.9
        )
        self.subscriptions_repository.get_by_payment_reference.return_value = pending
        self.subscriptions_repository.update.side_effect = lambda subscription: subscription

        result = self.sut.confirm_payment(payment_id="123")

        self.assertEqual(result.status, SubscriptionStatus.ACTIVE)

    def test_confirm_payment_unknown_to_the_gateway(self):
        """A payment the gateway does not know is not an outage: nothing to do"""

        response = MagicMock(status_code=404)
        self.mercado_pago_client.get_payment.side_effect = requests.HTTPError(
            "404", response=response
        )

        self.assertIsNone(self.sut.confirm_payment(payment_id="123"))
        self.subscriptions_repository.get_by_payment_reference.assert_not_called()

    def test_confirm_payment_gateway_error_is_unavailable(self):
        """A gateway error other than 404 is a 503, so the notification is resent"""

        response = MagicMock(status_code=500)
        self.mercado_pago_client.get_payment.side_effect = requests.HTTPError(
            "500", response=response
        )

        with self.assertRaises(ExternalServiceException):
            self.sut.confirm_payment(payment_id="123")

    def test_confirm_payment_gateway_unavailable(self):
        """A gateway outage is a 503, so the notification is resent later"""

        self.mercado_pago_client.get_payment.side_effect = requests.ConnectionError("down")

        with self.assertRaises(ExternalServiceException):
            self.sut.confirm_payment(payment_id="123")

        self.subscriptions_repository.update.assert_not_called()

    def test_confirm_payment_not_approved_with_matching_subscription(self):
        """Only the status stops a payment of the right amount for a pending subscription"""

        for status in ("pending", "in_process", "rejected", "cancelled", "refunded"):
            with self.subTest(status=status):
                self.subscriptions_repository.reset_mock()
                self.mercado_pago_client.get_payment.return_value = self._payment(
                    status=status
                )
                self.subscriptions_repository.get_by_payment_reference.return_value = (
                    self._pending_subscription()
                )

                self.assertIsNone(self.sut.confirm_payment(payment_id="123"))
                self.subscriptions_repository.update.assert_not_called()

    def test_confirm_payment_renews_the_expiry_for_30_days(self):
        """The activated subscription expires 30 days after the payment is confirmed"""

        confirmed_at = datetime(2026, 10, 25, 12, 0)
        pending = self._pending_subscription()
        pending.expires_at = datetime(2026, 1, 31)
        self.mercado_pago_client.get_payment.return_value = self._payment()
        self.subscriptions_repository.get_by_payment_reference.return_value = pending
        self.subscriptions_repository.update.side_effect = lambda subscription: subscription

        with patch(
            "application.services.subscriptions_service.now", return_value=confirmed_at
        ):
            result = self.sut.confirm_payment(payment_id="123")

        self.assertEqual(result.expires_at, confirmed_at + timedelta(days=30))

    def test_validate_subscription_true(self):
        """Test validate active subscription"""

        self.subscriptions_repository.get_by_organizer_id.return_value = (
            self.subscription_model
        )

        with patch.object(
            Subscription,
            "can_use_platform",
            return_value=True,
        ):
            result = self.sut.validate_subscription(
                organizer_id=self.organizer_model.id
            )

        self.assertTrue(result)

    def test_validate_subscription_false(self):
        """Test validate invalid subscription"""

        self.subscriptions_repository.get_by_organizer_id.return_value = (
            self.subscription_model
        )

        with patch.object(
            Subscription,
            "can_use_platform",
            return_value=False,
        ):
            result = self.sut.validate_subscription(
                organizer_id=self.organizer_model.id
            )

        self.assertFalse(result)
