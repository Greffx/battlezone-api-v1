"""
@module: test_plan_controller
"""
from decimal import Decimal
from unittest.mock import patch

from application.domain.models.plan import Plan

from tests.helpers import service_mock
from tests.unit.unit_support import ApiTestCase


class TestPlanController(ApiTestCase):
    """Test class for the plans controller"""

    @patch("api.controllers.plan_controller.PlansService")
    def test_get_plans_is_public_and_camel_cased(self, mock_service_cls):
        """GET /plans needs no token and exposes the limit of each plan"""
        service_mock(
            mock_service_cls,
            list_active=[
                Plan(id=1, name="Normal", price=Decimal("39.00"), billing_period="monthly",
                     company_limit=1, free_tournament_limit=2, active=True),
                Plan(id=3, name="Diamante", price=Decimal("199.00"), billing_period="monthly",
                     company_limit=None, active=True),
            ],
        )

        response = self.client.get("/plans")

        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(len(body), 2)
        self.assertEqual(body[0]["companyLimit"], 1)
        self.assertEqual(body[0]["price"], 39.0)
        self.assertIsNone(body[1]["companyLimit"])
        self.assertEqual(body[0]["freeTournamentLimit"], 2)
        self.assertIsNone(body[1]["freeTournamentLimit"])
        self.assertEqual(body[1]["billingPeriod"], "monthly")
