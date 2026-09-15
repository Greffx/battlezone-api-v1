"""
@module: test_organizers_service
"""
from decimal import Decimal
from unittest import TestCase
from unittest.mock import MagicMock

import pytest

from application.domain.models.organizer import Organizer
from application.domain.models.plan import Plan
from application.domain.models.user import User
from application.services.organizers_service import OrganizersService
from utils.exceptions.common_exceptions import ConflictException, ForbiddenException

NORMAL = Plan(id=1, name="Normal", price=Decimal("39.00"), billing_period="monthly",
              company_limit=1, active=True)
GOLD = Plan(id=2, name="Gold", price=Decimal("79.00"), billing_period="monthly",
            company_limit=3, active=True)
DIAMOND = Plan(id=3, name="Diamante", price=Decimal("199.00"), billing_period="monthly",
               company_limit=None, active=True)


@pytest.mark.usefixtures("user")
class TestOrganizersService(TestCase):
    """Test OrganizersService class"""

    def setUp(self):
        self.repo = MagicMock()
        self.plans = MagicMock()
        self.plans.get_default.return_value = NORMAL
        self.sut = OrganizersService(repo=self.repo, plans_service=self.plans)

    def _user(self) -> User:
        """Build the logged in user from the shared fixture."""
        return User(**self.user)

    def _organizer(self, plan: Plan = NORMAL) -> Organizer:
        """Build an organizer owned by the fixture user."""
        return Organizer(
            id=7,
            user_id=self.user["id"],
            name=self.user["name"],
            email=self.user["email"],
            phone=self.user["phone"],
            plan=plan,
        )

    def test_create_profile_defaults_to_cheapest_plan(self):
        """Without a plan the organizer lands on the default one"""
        self.repo.get_by_user_id.return_value = None
        self.repo.create.side_effect = lambda organizer: organizer

        result = self.sut.create_profile(self._user())

        self.assertEqual(result.user_id, self.user["id"])
        self.assertEqual(result.name, self.user["name"])
        self.assertEqual(result.plan, NORMAL)
        self.plans.get_available.assert_not_called()

    def test_create_profile_with_chosen_plan(self):
        """A chosen plan goes through availability check"""
        self.repo.get_by_user_id.return_value = None
        self.repo.create.side_effect = lambda organizer: organizer
        self.plans.get_available.return_value = GOLD

        result = self.sut.create_profile(self._user(), plan_id=2)

        self.assertEqual(result.plan, GOLD)
        self.plans.get_available.assert_called_once_with(plan_id=2)

    def test_create_profile_already_exists(self):
        """A user cannot have two organizer profiles"""
        self.repo.get_by_user_id.return_value = self._organizer()

        with self.assertRaises(ConflictException):
            self.sut.create_profile(self._user())

        self.repo.create.assert_not_called()

    def test_require_profile_refuses_non_organizer(self):
        """A plain player gets 403 instead of an empty answer"""
        self.repo.get_by_user_id.return_value = None

        with self.assertRaises(ForbiddenException):
            self.sut.require_profile(user=self._user())

    def test_update_profile_only_changes_given_fields(self):
        """Omitted fields keep the stored value"""
        self.repo.get_by_user_id.return_value = self._organizer()
        self.repo.update.side_effect = lambda organizer: organizer

        result = self.sut.update_profile(self._user(), name="Loja Ferro")

        self.assertEqual(result.name, "Loja Ferro")
        self.assertEqual(result.email, self.user["email"])

    def test_change_plan_success(self):
        """Changing the plan validates it and stores the id"""
        self.repo.get_by_user_id.return_value = self._organizer()
        self.plans.get_available.return_value = DIAMOND
        self.repo.update_plan.return_value = self._organizer(plan=DIAMOND)

        result = self.sut.change_plan(user=self._user(), plan_id=3)

        self.assertIsNone(result.plan.company_limit)
        self.repo.update_plan.assert_called_once_with(organizer_id=7, plan_id=3)
