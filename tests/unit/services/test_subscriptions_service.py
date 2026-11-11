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
from application.domain.models.subscription_checkout import SubscriptionCheckout
from application.services.subscriptions_service import (
    SubscriptionsService,
)
from utils.datetime_utils import now
from utils.exceptions.common_exceptions import (
    ConflictException,
    DuplicateRecordException,
    ExternalServiceException,
    SubscriptionException,
    SubscriptionInactiveException,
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
        self.checkouts_repository = MagicMock()

        self.sut = SubscriptionsService(
            subscriptions_repository=self.subscriptions_repository,
            organizers_repository=self.organizers_repository,
            plans_service=self.plans_service,
            mercado_pago_client=self.mercado_pago_client,
            checkouts_repository=self.checkouts_repository,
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
        """The external_reference of the checkout is the reference of the row saved"""

        self.plans_service.get_available.return_value = self.plan_model
        self.subscriptions_repository.get_by_organizer_id.return_value = None
        self.subscriptions_repository.create.side_effect = lambda subscription: subscription

        self.sut.create_subscription(
            organizer=self.organizer_model,
            plan_id=self.plan_model.id,
        )

        _, kwargs = self.mercado_pago_client.create_preference.call_args
        checkout = self.checkouts_repository.create.call_args.args[0]
        self.assertEqual(kwargs["external_reference"], checkout.reference)
        self.assertEqual(checkout.organizer_id, self.organizer_model.id)
        self.assertEqual(checkout.plan, self.plan_model)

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
        self.assertEqual(self.checkouts_repository.create.call_args.args[0].amount_cents, 4990)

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

    def _existing(self, status: SubscriptionStatus, expires_in: timedelta) -> Subscription:
        """The subscription the organizer already has, expiring this far from now"""
        existing = Subscription(
            **{
                **self.subscription,
                "status": status,
                "expires_at": now() + expires_in,
            },
            organizer=self.organizer_model,
            plan=Plan(**{**self.plan, "price": 4990}),
        )
        self.subscriptions_repository.get_by_organizer_id.return_value = existing

        return existing

    def _ask(self, price: int):
        """Ask for a plan of this price, as the organizer who already has a subscription"""
        plan = Plan(**{**self.plan, "price": price})
        self.plans_service.get_available.return_value = plan

        return self.sut.create_subscription(organizer=self.organizer_model, plan_id=plan.id)

    def test_a_plan_in_order_cannot_be_paid_again(self):
        """More than 5 days left: 409 subscription_active, and the gateway is not called"""
        self._existing(SubscriptionStatus.ACTIVE, timedelta(days=6))

        with self.assertRaises(ConflictException) as raised:
            self._ask(price=4990)

        self.assertEqual(raised.exception.reason, "subscription_active")
        self.assertEqual(
            raised.exception.error_message,
            "Seu plano está em dia. A renovação abre 5 dias antes do vencimento.",
        )
        self.mercado_pago_client.create_preference.assert_not_called()
        self.checkouts_repository.create.assert_not_called()

    def test_the_free_plan_on_a_plan_in_order_is_the_in_order_conflict(self):
        """Rule 2 comes before rule 3"""
        self._existing(SubscriptionStatus.TRIAL, timedelta(days=20))

        with self.assertRaises(ConflictException) as raised:
            self._ask(price=0)

        self.assertEqual(raised.exception.reason, "subscription_active")

    def test_the_free_plan_is_only_for_the_first_time(self):
        """Expiring and expired are 409 trial_used: a plan was used, so the free one is gone"""
        cases = (
            (SubscriptionStatus.ACTIVE, timedelta(days=2)),
            (SubscriptionStatus.ACTIVE, timedelta(days=-2)),
            (SubscriptionStatus.EXPIRED, timedelta(days=20)),
            (SubscriptionStatus.CANCELLED, timedelta(days=20)),
        )

        for status, expires_in in cases:
            with self.subTest(status=status, expires_in=expires_in):
                self._existing(status, expires_in)

                with self.assertRaises(ConflictException) as raised:
                    self._ask(price=0)

                self.assertEqual(raised.exception.reason, "trial_used")
                self.assertEqual(
                    raised.exception.error_message,
                    "O plano gratuito é só para começar. Escolha um plano pago.",
                )
                self.subscriptions_repository.create.assert_not_called()

    def test_a_paid_checkout_opens_for_expiring_expired_and_pending_plans(self):
        """The checkout is its own row: the subscription is neither created nor changed"""
        cases = (
            (SubscriptionStatus.ACTIVE, timedelta(days=5)),
            (SubscriptionStatus.TRIAL, timedelta(days=1)),
            (SubscriptionStatus.ACTIVE, timedelta(days=-1)),
            (SubscriptionStatus.EXPIRED, timedelta(days=20)),
            (SubscriptionStatus.CANCELLED, timedelta(days=20)),
            (SubscriptionStatus.PENDING, timedelta(0)),
        )

        for status, expires_in in cases:
            with self.subTest(status=status, expires_in=expires_in):
                self.checkouts_repository.reset_mock()
                existing = self._existing(status, expires_in)
                before = existing.model_copy()

                result = self._ask(price=19900)

                self.assertEqual(result["checkout_url"], PREFERENCE["init_point"])
                self.assertIs(result["subscription"], existing)
                self.assertEqual(existing, before)
                self.subscriptions_repository.create.assert_not_called()
                self.subscriptions_repository.update.assert_not_called()
                checkout = self.checkouts_repository.create.call_args.args[0]
                self.assertEqual(checkout.amount_cents, 19900)

    def test_the_pending_row_of_a_first_checkout_cannot_use_the_platform(self):
        """No subscription yet: one is written pending, expiring at the moment it is created"""
        self.plans_service.get_available.return_value = self.plan_model
        self.subscriptions_repository.get_by_organizer_id.return_value = None
        self.subscriptions_repository.create.side_effect = lambda subscription: subscription

        result = self.sut.create_subscription(
            organizer=self.organizer_model, plan_id=self.plan_model.id
        )

        pending = result["subscription"]
        self.assertEqual(pending.status, SubscriptionStatus.PENDING)
        self.assertEqual(pending.expires_at, pending.started_at)
        self.assertFalse(pending.can_use_platform())
        self.assertIsNone(pending.payment_reference)

    def test_the_free_plan_is_stored_for_exactly_30_days(self):
        """started_at + 30 days, to the second: a free plan that lasts 31 is a gift"""
        started = datetime(2026, 11, 5, 12, 0)
        free_plan = Plan(**{**self.plan, "price": 0})
        self.plans_service.get_available.return_value = free_plan
        self.subscriptions_repository.get_by_organizer_id.return_value = None
        self.subscriptions_repository.create.side_effect = lambda subscription: subscription

        with patch("application.services.subscriptions_service.now", return_value=started):
            result = self.sut.create_subscription(
                organizer=self.organizer_model, plan_id=free_plan.id
            )

        self.assertEqual(result["subscription"].started_at, started)
        self.assertEqual(result["subscription"].expires_at, started + timedelta(days=30))
        self.assertEqual(result["subscription"].status, SubscriptionStatus.ACTIVE)

    def test_the_free_plan_turns_a_pending_subscription_into_an_active_one(self):
        """Whoever only opened a checkout and gave up never used a plan: the free one is theirs"""
        started = datetime(2026, 11, 5, 12, 0)
        pending = self._existing(SubscriptionStatus.PENDING, timedelta(0))
        started_row = pending.model_copy(update={"status": SubscriptionStatus.ACTIVE})
        self.subscriptions_repository.start_trial.return_value = started_row

        with patch("application.services.subscriptions_service.now", return_value=started):
            result = self._ask(price=0)

        self.subscriptions_repository.start_trial.assert_called_once_with(
            subscription_id=pending.id,
            plan_id=self.plan_model.id,
            started_at=started,
            expires_at=started + timedelta(days=30),
        )
        self.assertIs(result["subscription"], started_row)
        self.assertIsNone(result["checkout_url"])
        self.subscriptions_repository.create.assert_not_called()
        self.mercado_pago_client.create_preference.assert_not_called()

    def test_the_free_plan_loses_to_a_payment_applied_at_the_same_time(self):
        """The row stopped being pending between the read and the write: trial_used"""
        self._existing(SubscriptionStatus.PENDING, timedelta(0))
        self.subscriptions_repository.start_trial.return_value = None

        with self.assertRaises(ConflictException) as raised:
            self._ask(price=0)

        self.assertEqual(raised.exception.reason, "trial_used")

    def test_the_free_plan_loses_the_race_for_the_row_to_another_request(self):
        """The unique constraint of the organizer fired on create: trial_used, not a 500"""
        self.subscriptions_repository.get_by_organizer_id.return_value = None
        self.subscriptions_repository.create.side_effect = DuplicateRecordException("taken")

        with self.assertRaises(ConflictException) as raised:
            self._ask(price=0)

        self.assertEqual(raised.exception.reason, "trial_used")

    def test_a_paid_checkout_that_loses_the_race_for_the_row_reads_the_winner(self):
        """Two first checkouts at once: the loser uses the row the other wrote and still opens
        its own"""
        winner = Subscription(
            **{**self.subscription, "status": SubscriptionStatus.PENDING},
            organizer=self.organizer_model,
            plan=self.plan_model,
        )
        self.plans_service.get_available.return_value = self.plan_model
        self.subscriptions_repository.get_by_organizer_id.side_effect = [None, winner]
        self.subscriptions_repository.create.side_effect = DuplicateRecordException("taken")

        result = self.sut.create_subscription(
            organizer=self.organizer_model, plan_id=self.plan_model.id
        )

        self.assertIs(result["subscription"], winner)
        self.assertEqual(result["checkout_url"], PREFERENCE["init_point"])
        self.checkouts_repository.create.assert_called_once()

    def test_the_link_of_a_plan_checkout_is_valid_for_7_days(self):
        """expires_at is 7 days from now, timezone aware, as the gateway asks"""
        started = datetime(2026, 11, 5, 12, 0)
        self.plans_service.get_available.return_value = self.plan_model
        self.subscriptions_repository.get_by_organizer_id.return_value = None
        self.subscriptions_repository.create.side_effect = lambda subscription: subscription

        with patch("application.services.subscriptions_service.now", return_value=started):
            self.sut.create_subscription(
                organizer=self.organizer_model, plan_id=self.plan_model.id
            )

        expires_at = self.mercado_pago_client.create_preference.call_args.kwargs["expires_at"]
        self.assertEqual(expires_at.replace(tzinfo=None), started + timedelta(days=7))
        self.assertIsNotNone(expires_at.tzinfo)

    def test_a_gateway_outage_leaves_no_checkout_behind(self):
        """The preference comes first, so nothing is stored when it fails"""
        self._existing(SubscriptionStatus.EXPIRED, timedelta(days=20))
        self.mercado_pago_client.create_preference.side_effect = requests.Timeout("timeout")

        with self.assertRaises(ExternalServiceException):
            self._ask(price=4990)

        self.checkouts_repository.create.assert_not_called()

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

        with self.assertRaises(SubscriptionInactiveException) as raised:
            self.sut.get_subscription_by_organizer_id(
                self.organizer_model.id
            )

        self.assertEqual(raised.exception.reason, "subscription_inactive")
        self.assertEqual(
            raised.exception.error_message,
            "Você ainda não tem um plano. Escolha um plano para criar torneios e lojas.",
        )

    def _held(self, status=SubscriptionStatus.EXPIRED, expires_at=None) -> Subscription:
        """The subscription the checkout renews"""
        held = Subscription(
            **{
                **self.subscription,
                "status": status,
                "expires_at": expires_at or datetime(2026, 1, 31),
            },
            organizer=self.organizer_model,
            plan=Plan(**{**self.plan, "id": 2, "price": 4990}),
        )
        self.subscriptions_repository.get_by_organizer_id.return_value = held
        self.subscriptions_repository.apply_payment.return_value = held

        return held

    def _checkout(self, **overrides) -> SubscriptionCheckout:
        """The open checkout the payment refers to"""
        checkout = SubscriptionCheckout(
            **{
                "id": 5,
                "organizer_id": self.organizer_model.id,
                "plan": Plan(**{**self.plan, "id": 2, "price": 4990}),
                "reference": "mock_payment_reference",
                "amount_cents": 4990,
                "created_at": datetime(2026, 10, 1),
                **overrides,
            }
        )
        self.checkouts_repository.get_by_reference.return_value = checkout

        return checkout

    @staticmethod
    def _payment(**overrides) -> dict:
        """A gateway payment for the checkout"""
        return {
            "id": 123,
            "status": "approved",
            "external_reference": "mock_payment_reference",
            "transaction_amount": 49.9,
            **overrides,
        }

    def _confirm(self, confirmed_at=datetime(2026, 10, 25, 12, 0)):
        """Confirm payment 123 at this moment"""
        with patch(
            "application.services.subscriptions_service.now", return_value=confirmed_at
        ):
            return self.sut.confirm_payment(payment_id="123")

    def test_confirm_payment_approved_activates(self):
        """An approved payment of the right amount activates the subscription"""

        self.mercado_pago_client.get_payment.return_value = self._payment()
        held = self._held()
        self._checkout()

        result = self._confirm()

        self.assertIs(result, held)
        self.mercado_pago_client.get_payment.assert_called_once_with(payment_id="123")
        self.checkouts_repository.get_by_reference.assert_called_once_with(
            reference="mock_payment_reference"
        )
        # The expiry is not worked out here: the repository does it on the locked row.
        self.subscriptions_repository.apply_payment.assert_called_once_with(
            subscription_id=held.id,
            plan_id=2,
            checkout_id=5,
            payment_id="123",
            paid_at=datetime(2026, 10, 25, 12, 0),
        )

    def test_confirm_payment_not_approved_changes_nothing(self):
        """A pending, rejected or cancelled payment activates nothing"""

        for status in ("pending", "in_process", "rejected", "cancelled", "refunded"):
            with self.subTest(status=status):
                self.subscriptions_repository.reset_mock()
                self.mercado_pago_client.get_payment.return_value = self._payment(
                    status=status
                )
                self._held()
                self._checkout()

                self.assertIsNone(self.sut.confirm_payment(payment_id="123"))
                self.subscriptions_repository.apply_payment.assert_not_called()

    def test_confirm_payment_of_the_wrong_amount_is_not_applied(self):
        """Any amount other than the one in the checkout is logged as an error, applies nothing"""
        for paid in (49.89, 0.0, 4990.0, None):
            with self.subTest(paid=paid):
                self.subscriptions_repository.reset_mock()
                self.mercado_pago_client.get_payment.return_value = self._payment(
                    transaction_amount=paid
                )
                self._held()
                self._checkout()

                with self.assertLogs(
                    "application.services.subscriptions_service", level="ERROR"
                ):
                    self.assertIsNone(self.sut.confirm_payment(payment_id="123"))

                self.subscriptions_repository.apply_payment.assert_not_called()

    def test_confirm_payment_compares_the_amount_in_cents(self):
        """A price with float noise in reais (19.9 * 100) is still the same cents"""
        self.mercado_pago_client.get_payment.return_value = self._payment(
            transaction_amount=19.9
        )
        self._held()
        self._checkout(amount_cents=1990)

        self._confirm()

        self.subscriptions_repository.apply_payment.assert_called_once()

    def test_confirm_payment_a_repriced_plan_does_not_matter(self):
        """The checkout remembers the amount: the plan price changed afterwards"""
        self.mercado_pago_client.get_payment.return_value = self._payment()
        self._held()
        self._checkout(plan=Plan(**{**self.plan, "id": 2, "price": 5990}))

        self._confirm()

        self.subscriptions_repository.apply_payment.assert_called_once()

    def test_confirm_payment_already_applied_is_idempotent(self):
        """A resent notification extends nothing"""
        self.mercado_pago_client.get_payment.return_value = self._payment()
        held = self._held(SubscriptionStatus.ACTIVE, datetime(2026, 11, 20))
        self._checkout(paid_at=datetime(2026, 10, 25), payment_id="123")

        result = self._confirm()

        self.assertIs(result, held)
        self.assertEqual(held.expires_at, datetime(2026, 11, 20))
        self.subscriptions_repository.apply_payment.assert_not_called()

    def test_confirm_payment_applied_at_the_same_time_by_another_notification(self):
        """The guard of the repository answers None: nothing was activated here"""
        self.mercado_pago_client.get_payment.return_value = self._payment()
        self._held()
        self._checkout()
        self.subscriptions_repository.apply_payment.side_effect = None
        self.subscriptions_repository.apply_payment.return_value = None

        self.assertIsNone(self._confirm())

    def test_confirm_payment_unknown_reference(self):
        """A payment that matches no checkout activates nothing"""

        self.mercado_pago_client.get_payment.return_value = self._payment()
        self.checkouts_repository.get_by_reference.return_value = None

        self.assertIsNone(self.sut.confirm_payment(payment_id="123"))
        self.subscriptions_repository.apply_payment.assert_not_called()

    def test_confirm_payment_checkout_without_subscription(self):
        """Not expected, since the checkout is opened with the row: nothing is applied"""
        self.mercado_pago_client.get_payment.return_value = self._payment()
        self._checkout()
        self.subscriptions_repository.get_by_organizer_id.return_value = None

        self.assertIsNone(self.sut.confirm_payment(payment_id="123"))
        self.subscriptions_repository.apply_payment.assert_not_called()

    def test_confirm_payment_unknown_to_the_gateway(self):
        """A payment the gateway does not know is not an outage: nothing to do"""

        response = MagicMock(status_code=404)
        self.mercado_pago_client.get_payment.side_effect = requests.HTTPError(
            "404", response=response
        )

        self.assertIsNone(self.sut.confirm_payment(payment_id="123"))
        self.checkouts_repository.get_by_reference.assert_not_called()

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

        self.subscriptions_repository.apply_payment.assert_not_called()

    def test_confirm_payment_hands_the_plan_of_the_checkout_to_the_repository(self):
        """Switching plan is immediate: the plan that is written is the one that was paid"""
        self.mercado_pago_client.get_payment.return_value = self._payment(
            transaction_amount=199.0
        )
        self._held(SubscriptionStatus.TRIAL, datetime(2026, 11, 4))
        self._checkout(
            plan=Plan(**{**self.plan, "id": 3, "name": "Gold", "price": 19900}),
            amount_cents=19900,
        )

        self._confirm()

        self.assertEqual(
            self.subscriptions_repository.apply_payment.call_args.kwargs["plan_id"], 3
        )

    def test_find_subscription_answers_none_when_there_is_none(self):
        """The state none is no row, and it is not an error"""
        self.subscriptions_repository.get_by_organizer_id.return_value = None

        self.assertIsNone(self.sut.find_subscription_by_organizer_id(7))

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
