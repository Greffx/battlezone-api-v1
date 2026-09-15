"""
@module: test_plans_service
"""
from decimal import Decimal
from unittest import TestCase
from unittest.mock import MagicMock

from application.domain.models.plan import Plan
from application.services.plans_service import PlansService
from utils.exceptions.common_exceptions import ConflictException, NotFoundException


def _plan(plan_id: int = 1, **overrides) -> Plan:
    """Build a plan row the repository would answer with."""
    data = {
        "id": plan_id,
        "name": "Normal",
        "price": Decimal("39.00"),
        "billing_period": "monthly",
        "company_limit": 1,
        "active": True,
    }
    data.update(overrides)
    return Plan(**data)


class TestPlansService(TestCase):
    """Test PlansService class"""

    def setUp(self):
        self.repo = MagicMock()
        self.sut = PlansService(repo=self.repo)

    def test_list_active_passes_through(self):
        """The active list comes straight from the repository"""
        self.repo.list_active.return_value = [_plan(), _plan(2, name="Gold")]

        result = self.sut.list_active()

        self.assertEqual([p.name for p in result], ["Normal", "Gold"])

    def test_get_available_success(self):
        """An active plan can be chosen"""
        self.repo.get_by_id.return_value = _plan(2, name="Gold", company_limit=3)

        result = self.sut.get_available(plan_id=2)

        self.assertEqual(result.company_limit, 3)

    def test_get_available_unknown_plan(self):
        """An id that does not exist answers 404"""
        self.repo.get_by_id.return_value = None

        with self.assertRaises(NotFoundException):
            self.sut.get_available(plan_id=404)

    def test_get_available_inactive_plan(self):
        """A plan taken off the catalogue cannot be chosen anymore"""
        self.repo.get_by_id.return_value = _plan(9, name="Legacy", active=False)

        with self.assertRaises(ConflictException):
            self.sut.get_available(plan_id=9)

    def test_get_default_success(self):
        """The cheapest active plan is the default"""
        self.repo.get_default.return_value = _plan()

        self.assertEqual(self.sut.get_default().name, "Normal")

    def test_get_default_without_active_plans(self):
        """With nothing active the service refuses instead of guessing"""
        self.repo.get_default.return_value = None

        with self.assertRaises(NotFoundException):
            self.sut.get_default()
