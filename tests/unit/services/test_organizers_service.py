"""
@module: test_organizers_service
"""
from unittest import TestCase
from unittest.mock import MagicMock

import pytest

from application.domain.enums.planos import Plano
from application.domain.models.organizer import Organizer
from application.domain.models.user import User
from application.services.organizers_service import OrganizersService
from utils.exceptions.common_exceptions import ConflictException, ForbiddenException


@pytest.mark.usefixtures("user")
class TestOrganizersService(TestCase):
    """Test OrganizersService class"""

    def setUp(self):
        self.repo = MagicMock()
        self.sut = OrganizersService(repo=self.repo)

    def _user(self) -> User:
        """Build the logged in user from the shared fixture."""
        return User(**self.user)

    def _organizer(self, plan: Plano = Plano.NORMAL) -> Organizer:
        """Build an organizer owned by the fixture user."""
        return Organizer(
            id=7,
            user_id=self.user["id"],
            name=self.user["name"],
            email=self.user["email"],
            phone=self.user["phone"],
            plan=plan,
        )

    def test_create_profile_success(self):
        """Fields left out fall back to the data on the user account"""
        self.repo.get_by_user_id.return_value = None
        self.repo.create.side_effect = lambda organizer: organizer

        result = self.sut.create_profile(self._user())

        self.assertEqual(result.user_id, self.user["id"])
        self.assertEqual(result.name, self.user["name"])
        self.assertEqual(result.plan, Plano.NORMAL)

    def test_create_profile_keeps_given_plan(self):
        """A plan sent by the caller wins over the default"""
        self.repo.get_by_user_id.return_value = None
        self.repo.create.side_effect = lambda organizer: organizer

        result = self.sut.create_profile(self._user(), plan=Plano.GOLD)

        self.assertEqual(result.plan, Plano.GOLD)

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
        """Changing the plan goes through the repository"""
        self.repo.get_by_user_id.return_value = self._organizer()
        self.repo.update_plan.return_value = self._organizer(plan=Plano.DIAMANTE)

        result = self.sut.change_plan(user=self._user(), plan=Plano.DIAMANTE)

        self.assertEqual(result.plan, Plano.DIAMANTE)
        self.repo.update_plan.assert_called_once_with(organizer_id=7, plan=Plano.DIAMANTE)
