"""
@module: test_subscriptions_controller
"""
from datetime import datetime, timedelta
from unittest.mock import MagicMock, patch

import pytest
from api.controllers import subscriptions_controller
from api.validation.user_auth import get_current_user
from application.domain.enums.subscription_status import SubscriptionStatus
from application.domain.models.organizer import Organizer
from application.domain.models.plan import Plan
from application.domain.models.subscription import Subscription
from application.domain.models.user import User
from main import app
from utils.datetime_utils import now
from utils.exceptions.common_exceptions import (
    ConflictException,
    ExternalServiceException,
    SubscriptionException,
)

from tests.unit.unit_support import ApiTestCase


@pytest.mark.usefixtures(
    "user",
    "plan",
    "organizer",
    "subscription",
    "subscription_with_joins",
)
class TestSubscriptionsController(ApiTestCase):
    """Test class for the subscriptions controller"""

    overrides = {
        get_current_user: lambda: User(
            id=1,
            name="Gilson",
            email="gilson@email.com",
            phone="555199999999",
            status=True,
        )
    }

    def setUp(self):
        super().setUp()
        self.subscription_service = MagicMock()
        self.organizer_service = MagicMock()

        subscriptions_controller.SubscriptionsService = (
            lambda: self.subscription_service
        )

        subscriptions_controller.OrganizersService = lambda: self.organizer_service

    def test_create_subscription_success(self):
        """Test POST /subscriptions returns 201"""
        self.organizer_service.require_profile.return_value = Organizer.model_validate(
            self.organizer
        )

        self.subscription_service.create_subscription.return_value = {
            "subscription": Subscription(
                id=1,
                organizer=Organizer.model_validate(self.organizer),
                plan=Plan.model_validate(self.plan),
                status=SubscriptionStatus.ACTIVE,
                started_at=datetime(2026, 1, 1),
                expires_at=datetime(2026, 2, 1),
                created_at=datetime(2026, 1, 1),
                payment_reference=None,
            ),
            "checkout_url": None,
        }

        response = self.client.post(
            "/subscriptions",
            json={"planId": 1},
        )

        self.assertEqual(response.status_code, 201)

    def test_create_subscription_invalid_body(self):
        """Test POST /subscriptions returns 422"""

        response = self.client.post(
            "/subscriptions",
            json={},
        )

        self.assertEqual(response.status_code, 422)

    def test_create_subscription_plan_not_found(self):
        """Test POST /subscriptions returns 400"""

        self.organizer_service.require_profile.return_value = self.organizer

        self.subscription_service.create_subscription.side_effect = (
            SubscriptionException("Plan not found.")
        )

        response = self.client.post(
            "/subscriptions",
            json={"planId": 999},
        )

        self.assertEqual(response.status_code, 400)

    def _mine(self, status, expires_at, price=4990):
        """Answer GET /subscriptions/me with a subscription in this status and expiry"""
        organizer = Organizer.model_validate(self.organizer)
        self.organizer_service.require_profile.return_value = organizer
        self.subscription_service.find_subscription_by_organizer_id.return_value = Subscription(
            id=1,
            organizer=organizer,
            plan=Plan.model_validate({**self.plan, "price": price}),
            status=status,
            started_at=datetime(2026, 1, 1),
            expires_at=expires_at,
            created_at=datetime(2026, 1, 1),
            payment_reference=None,
        )

        return self.client.get("/subscriptions/me")

    def test_get_my_subscription_success(self):
        """GET /subscriptions/me returns 200 with the state of the plan"""

        response = self._mine(SubscriptionStatus.ACTIVE, now() + timedelta(days=12, hours=1))

        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["state"], "active")
        self.assertEqual(body["daysLeft"], 13)
        self.assertFalse(body["canRenew"])
        self.assertEqual(body["planName"], self.plan["name"])
        self.assertEqual(body["planPrice"], 49.9)
        self.assertEqual(body["status"], "active")
        self.assertEqual(body["planId"], self.plan["id"])
        self.subscription_service.find_subscription_by_organizer_id.assert_called_once_with(
            self.organizer["id"]
        )

    def test_get_my_subscription_expiring_can_be_renewed(self):
        """Up to 5 days left: expiring, and the renewal is open"""

        body = self._mine(SubscriptionStatus.ACTIVE, now() + timedelta(days=4)).json()

        self.assertEqual(body["state"], "expiring")
        self.assertEqual(body["daysLeft"], 4)
        self.assertTrue(body["canRenew"])

    def test_get_my_subscription_expired(self):
        """Past its expiry: expired, 0 days left, renewal open"""

        body = self._mine(SubscriptionStatus.ACTIVE, now() - timedelta(days=3)).json()

        self.assertEqual(body["state"], "expired")
        self.assertEqual(body["daysLeft"], 0)
        self.assertTrue(body["canRenew"])

    def test_get_my_subscription_pending(self):
        """A plan never paid: pending, renewal open"""

        body = self._mine(SubscriptionStatus.PENDING, now()).json()

        self.assertEqual(body["state"], "pending")
        self.assertEqual(body["daysLeft"], 0)
        self.assertTrue(body["canRenew"])

    def test_get_my_subscription_without_a_plan_is_200_with_state_none(self):
        """GET /subscriptions/me answers 200 and not 400 when there is no row"""

        self.organizer_service.require_profile.return_value = Organizer.model_validate(
            self.organizer
        )
        self.subscription_service.find_subscription_by_organizer_id.return_value = None

        response = self.client.get("/subscriptions/me")

        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["state"], "none")
        self.assertTrue(body["canRenew"])
        for field in ("id", "planId", "status", "expiresAt", "daysLeft", "planName", "planPrice"):
            self.assertIsNone(body[field], field)

    def test_create_subscription_conflict_carries_its_reason(self):
        """POST /subscriptions answers 409 with the reason the screen acts on"""
        self.organizer_service.require_profile.return_value = Organizer.model_validate(
            self.organizer
        )
        self.subscription_service.create_subscription.side_effect = ConflictException(
            "O plano gratuito é só para começar. Escolha um plano pago.", reason="trial_used"
        )

        response = self.client.post("/subscriptions", json={"planId": 1})

        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.json()["resultData"]["reason"], "trial_used")
        self.assertEqual(
            response.json()["resultData"]["description"],
            "O plano gratuito é só para começar. Escolha um plano pago.",
        )

    def test_create_subscription_requires_auth(self):
        """Without authentication returns 401"""

        app.dependency_overrides.clear()

        response = self.client.post(
            "/subscriptions",
            json={"planId": 1},
        )

        self.assertEqual(response.status_code, 401)

    def test_get_my_subscription_requires_auth(self):
        """Without authentication returns 401"""

        app.dependency_overrides.clear()

        response = self.client.get("/subscriptions/me")

        self.assertEqual(response.status_code, 401)

    @patch("api.controllers.subscriptions_controller.OrganizersService")
    @patch("api.controllers.subscriptions_controller.SubscriptionsService")
    def test_create_subscription_paid_plan_returns_checkout_url(
        self, mock_subscriptions_service, mock_organizers_service
    ):
        """POST /subscriptions on a paid plan answers the checkout url, pending"""
        organizer = Organizer.model_validate(self.organizer)
        checkout_url = "https://www.mercadopago.com.br/checkout/v1/redirect?pref_id=pref-1"
        mock_organizers_service.return_value.require_profile.return_value = organizer
        mock_subscriptions_service.return_value.create_subscription.return_value = {
            "subscription": Subscription(
                id=1,
                organizer=organizer,
                plan=Plan.model_validate(self.plan),
                status=SubscriptionStatus.PENDING,
                started_at=datetime(2026, 1, 1),
                expires_at=datetime(2026, 1, 31),
                created_at=datetime(2026, 1, 1),
                payment_reference="ref-1",
            ),
            "checkout_url": checkout_url,
        }

        response = self.client.post("/subscriptions", json={"planId": 2})

        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.json()["checkoutUrl"], checkout_url)
        self.assertEqual(response.json()["subscription"]["status"], "pending")
        mock_subscriptions_service.return_value.create_subscription.assert_called_once_with(
            organizer=organizer,
            plan_id=2,
        )

    @patch("api.controllers.subscriptions_controller.OrganizersService")
    @patch("api.controllers.subscriptions_controller.SubscriptionsService")
    def test_create_subscription_gateway_unavailable_returns_503(
        self, mock_subscriptions_service, mock_organizers_service
    ):
        """POST /subscriptions answers 503 when the payment gateway is down"""
        mock_organizers_service.return_value.require_profile.return_value = (
            Organizer.model_validate(self.organizer)
        )
        mock_subscriptions_service.return_value.create_subscription.side_effect = (
            ExternalServiceException("The payment gateway is unavailable. Try again later.")
        )

        response = self.client.post("/subscriptions", json={"planId": 2})

        self.assertEqual(response.status_code, 503)
