"""
@module: test_plan_controller
"""
from decimal import Decimal
from unittest import TestCase
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient

from application.domain.models.plan import Plan
from main import app


class TestPlanController(TestCase):
    """Test class for the plans controller"""

    def setUp(self):
        self.client = TestClient(app)

    @patch("api.controllers.plan_controller.PlansService")
    def test_get_plans_is_public_and_camel_cased(self, mock_service_cls):
        """GET /plans needs no token and exposes the limit of each plan"""
        mock_service = MagicMock()
        mock_service.list_active.return_value = [
            Plan(id=1, name="Normal", price=Decimal("39.00"), billing_period="monthly",
                 company_limit=1, active=True),
            Plan(id=3, name="Diamante", price=Decimal("199.00"), billing_period="monthly",
                 company_limit=None, active=True),
        ]
        mock_service_cls.return_value = mock_service

        response = self.client.get("/plans")

        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(len(body), 2)
        self.assertEqual(body[0]["companyLimit"], 1)
        self.assertEqual(body[0]["price"], 39.0)
        self.assertIsNone(body[1]["companyLimit"])
        self.assertEqual(body[1]["billingPeriod"], "monthly")
