"""
@module: test_subscriptions_controller
"""
from datetime import datetime
from unittest import TestCase
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient

from api.controllers import subscriptions_controller
from api.validation.user_auth import get_current_user
from application.domain.enums.subscription_status import SubscriptionStatus
from application.domain.models.organizer import Organizer
from application.domain.models.plan import Plan
from application.domain.models.subscription import Subscription
from application.domain.models.user import User
from main import app
from utils.exceptions.common_exceptions import SubscriptionException


@pytest.mark.usefixtures(
    "user",
    "plan",
    "organizer",
    "subscription",
    "subscription_with_joins",
)
class TestSubscriptionsController(TestCase):
    """Test class for the subscriptions controller"""

    def setUp(self):
        self.subscription_service = MagicMock()
        self.organizer_service = MagicMock()

        self.client = TestClient(app)

        app.dependency_overrides[get_current_user] = lambda: User(
            id=1,
            name="Gilson",
            email="gilson@email.com",
            phone="555199999999",
            status=True,
        )

        subscriptions_controller.SubscriptionsService = (
            lambda: self.subscription_service
        )

        subscriptions_controller.OrganizersService = lambda: self.organizer_service

    def tearDown(self):
        app.dependency_overrides.clear()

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
            "checkout": None,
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

    def test_get_my_subscription_success(self):
        """Test GET /subscriptions/me returns 200"""

        self.organizer_service.require_profile.return_value = Organizer.model_validate(self.organizer)

        subscription = Subscription(
            id=1,
            organizer=Organizer.model_validate(self.organizer),
            plan=Plan.model_validate(self.plan),
            status=SubscriptionStatus.ACTIVE,
            started_at=datetime(2026, 1, 1),
            expires_at=datetime(2026, 2, 1),
            created_at=datetime(2026, 1, 1),
            payment_reference=None,
        )

        self.subscription_service.get_subscription_by_organizer_id.return_value = (
            subscription
        )

        response = self.client.get("/subscriptions/me")

        self.assertEqual(response.status_code, 200)

        self.subscription_service.get_subscription_by_organizer_id.assert_called_once_with(
            self.organizer["id"]
        )

    def test_get_my_subscription_not_found(self):
        """Test GET /subscriptions/me returns 400"""

        self.organizer_service.require_profile.return_value = Organizer.model_validate(self.organizer)

        self.subscription_service.get_subscription_by_organizer_id.side_effect = (
            SubscriptionException("Subscription not found.")
        )

        response = self.client.get("/subscriptions/me")

        self.assertEqual(response.status_code, 400)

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
