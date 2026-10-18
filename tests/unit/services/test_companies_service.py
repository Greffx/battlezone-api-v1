"""
@module: test_companies_service
"""
from datetime import datetime, timedelta
from unittest import TestCase
from decimal import Decimal
from unittest.mock import MagicMock

import pytest

from application.domain.enums.subscription_status import SubscriptionStatus
from application.domain.models.address import Address
from application.domain.models.company import Company
from application.domain.models.organizer import Organizer
from application.domain.models.plan import Plan
from application.domain.models.subscription import Subscription
from application.domain.models.user import User
from application.services.companies_service import CompaniesService
from utils import datetime_utils
from utils.exceptions.common_exceptions import (
    ConflictException,
    ExternalServiceException,
    ForbiddenException,
    NotFoundException,
    PlanLimitException,
)

ORGANIZER_ID = 7
OTHER_ORGANIZER_ID = 99
ADDRESS = Address(
    street="Av Ipiranga, 100", city="Porto Alegre", state="RS", zip_code="90160091"
)
LATITUDE = Decimal("-30.048233")
LONGITUDE = Decimal("-51.225717")


def _plan(company_limit, name="Normal") -> Plan:
    """Build a plan with the given company limit, None meaning unlimited."""
    return Plan(id=1, name=name, price=Decimal("39.00"), billing_period="monthly",
                company_limit=company_limit, active=True)


NORMAL = _plan(1)
GOLD = _plan(3, "Gold")
DIAMOND = _plan(None, "Diamante")


@pytest.mark.usefixtures("user")
class TestCompaniesService(TestCase):
    """Test CompaniesService class"""

    def setUp(self):
        self.repo = MagicMock()
        self.organizers_service = MagicMock()
        self.subscriptions_service = MagicMock()
        self.addresses_service = MagicMock()
        self.addresses_service.locate.return_value = (LATITUDE, LONGITUDE)

        self.sut = CompaniesService(
            repo=self.repo,
            organizers_service=self.organizers_service,
            subscriptions_service=self.subscriptions_service,
            addresses_service=self.addresses_service,
        )

    def _login_as(self, plan: Plan = NORMAL) -> User:
        """Make require_profile answer with an organizer on the given plan."""
        self.organizers_service.require_profile.return_value = Organizer(
            id=ORGANIZER_ID,
            user_id=self.user["id"],
            name=self.user["name"],
            email=self.user["email"],
        )
        self.subscriptions_service.get_subscription_by_organizer_id.return_value = (
            Subscription(
                id=1,
                organizer=self.organizers_service.require_profile.return_value,
                plan=plan,
                status=SubscriptionStatus.ACTIVE,
                started_at=datetime_utils.now(),
                expires_at=datetime_utils.now() + timedelta(days=30),
                created_at=datetime_utils.now(),
            )
        )

        return User(**self.user)

    @staticmethod
    def _company(company_id: int = 1, **overrides) -> Company:
        """Build a company owned by the logged in organizer."""
        data = {
            "id": company_id,
            "organizer_id": ORGANIZER_ID,
            "name": "Loja Ferro",
            "cnpj": "12345678000199",
            "is_headquarters": False,
            "active": True,
            "address": ADDRESS,
        }
        data.update(overrides)
        return Company(**data)

    def test_first_company_becomes_headquarters(self):
        """With no companies yet, the new one is promoted to headquarters"""
        user = self._login_as()
        self.repo.count_active_by_organizer.return_value = 0
        self.repo.cnpj_exists.return_value = False
        self.repo.create.side_effect = lambda company: company

        result = self.sut.create_company(user, name="Loja Ferro", cnpj="12345678000199", address=ADDRESS)

        self.assertTrue(result.is_headquarters)
        self.repo.clear_other_headquarters.assert_called_once()

    def test_create_company_with_address(self):
        """The address travels to the repository alongside the company"""
        user = self._login_as()
        self.repo.count_active_by_organizer.return_value = 0
        self.repo.cnpj_exists.return_value = False
        self.repo.create.side_effect = lambda company: company
        self.sut.create_company(
            user, name="Loja Ferro", cnpj="12345678000199", address=ADDRESS
        )

        stored = self.repo.create.call_args.kwargs["company"].address

        self.assertEqual(stored.street, ADDRESS.street)
        self.assertEqual(stored.zip_code, ADDRESS.zip_code)

    def test_create_company_stores_the_geocoded_coordinates(self):
        """The server geocodes the full address and stores the point it answers"""
        user = self._login_as()
        self.repo.count_active_by_organizer.return_value = 0
        self.repo.cnpj_exists.return_value = False
        self.repo.create.side_effect = lambda company: company

        self.sut.create_company(
            user, name="Loja Ferro", cnpj="12345678000199", address=ADDRESS
        )

        stored = self.repo.create.call_args.kwargs["company"].address

        self.assertEqual(stored.latitude, LATITUDE)
        self.assertEqual(stored.longitude, LONGITUDE)
        self.addresses_service.locate.assert_called_once_with(address=ADDRESS)

    def test_create_company_ignores_coordinates_sent_by_the_client(self):
        """A store cannot place itself: the geocoder wins over the request body"""
        user = self._login_as()
        self.repo.count_active_by_organizer.return_value = 0
        self.repo.cnpj_exists.return_value = False
        self.repo.create.side_effect = lambda company: company
        forged = ADDRESS.model_copy(
            update={"latitude": Decimal("0.0"), "longitude": Decimal("0.0")}
        )

        self.sut.create_company(
            user, name="Loja Ferro", cnpj="12345678000199", address=forged
        )

        stored = self.repo.create.call_args.kwargs["company"].address

        self.assertEqual(stored.latitude, LATITUDE)
        self.assertEqual(stored.longitude, LONGITUDE)

    def test_create_company_when_the_geocoder_is_down(self):
        """A geocoder outage cannot block a store registration"""
        user = self._login_as()
        self.repo.count_active_by_organizer.return_value = 0
        self.repo.cnpj_exists.return_value = False
        self.repo.create.side_effect = lambda company: company
        self.addresses_service.locate.side_effect = ExternalServiceException(
            "The geocoding service is unavailable. Try again later."
        )

        result = self.sut.create_company(
            user, name="Loja Ferro", cnpj="12345678000199", address=ADDRESS
        )

        self.assertEqual(result.name, "Loja Ferro")
        self.assertIsNone(result.address.latitude)
        self.assertIsNone(result.address.longitude)

    def test_create_company_when_the_address_is_not_found(self):
        """An address the geocoder does not know leaves the coordinates empty"""
        user = self._login_as()
        self.repo.count_active_by_organizer.return_value = 0
        self.repo.cnpj_exists.return_value = False
        self.repo.create.side_effect = lambda company: company
        self.addresses_service.locate.return_value = (None, None)

        result = self.sut.create_company(
            user, name="Loja Ferro", cnpj="12345678000199", address=ADDRESS
        )

        self.assertIsNone(result.address.latitude)
        self.assertIsNone(result.address.longitude)

    def test_create_company_never_falls_back_to_the_zip_code(self):
        """A coarse position is worse than none, so there is no second source"""
        user = self._login_as()
        self.repo.count_active_by_organizer.return_value = 0
        self.repo.cnpj_exists.return_value = False
        self.repo.create.side_effect = lambda company: company
        self.addresses_service.locate.return_value = (None, None)

        result = self.sut.create_company(
            user, name="Loja Ferro", cnpj="12345678000199", address=ADDRESS
        )

        self.assertIsNone(result.address.latitude)
        self.assertIsNone(result.address.longitude)
        self.addresses_service.find_by_zip_code.assert_not_called()

    def test_update_company_locates_the_new_address(self):
        """Moving a store moves its position too"""
        user = self._login_as(GOLD)
        self.repo.get_by_id.return_value = self._company()
        self.repo.update.side_effect = lambda company, address: company

        self.sut.update_company(user, 1, address=ADDRESS)

        stored = self.repo.update.call_args.kwargs["address"]

        self.assertEqual(stored.latitude, LATITUDE)
        self.assertEqual(stored.longitude, LONGITUDE)

    def test_update_company_without_an_address_skips_the_lookup(self):
        """Renaming a store does not call the geocoder"""
        user = self._login_as(GOLD)
        self.repo.get_by_id.return_value = self._company()
        self.repo.update.side_effect = lambda company, address: company

        self.sut.update_company(user, 1, name="Loja Ferro 2")

        self.addresses_service.locate.assert_not_called()
        self.assertIsNone(self.repo.update.call_args.kwargs["address"])

    def test_normal_plan_blocks_second_company(self):
        """Normal allows a single active company"""
        user = self._login_as(NORMAL)
        self.repo.count_active_by_organizer.return_value = 1

        with self.assertRaises(PlanLimitException):
            self.sut.create_company(user, name="Unidade 2", cnpj="12345678000200", address=ADDRESS)

        self.repo.create.assert_not_called()

    def test_gold_plan_allows_three_companies(self):
        """Gold allows the third company but refuses the fourth"""
        user = self._login_as(GOLD)
        self.repo.cnpj_exists.return_value = False
        self.repo.create.side_effect = lambda company: company

        self.repo.count_active_by_organizer.return_value = 2
        self.sut.create_company(user, name="Unidade 3", cnpj="12345678000200", address=ADDRESS)

        self.repo.count_active_by_organizer.return_value = 3
        with self.assertRaises(PlanLimitException):
            self.sut.create_company(user, name="Unidade 4", cnpj="12345678000300", address=ADDRESS)

    def test_diamante_plan_has_no_limit(self):
        """Diamante never trips the limit"""
        user = self._login_as(DIAMOND)
        self.repo.count_active_by_organizer.return_value = 42
        self.repo.cnpj_exists.return_value = False
        self.repo.create.side_effect = lambda company: company

        result = self.sut.create_company(user, name="Unidade 43", cnpj="12345678000200", address=ADDRESS)

        self.assertEqual(result.name, "Unidade 43")

    def test_duplicated_cnpj_is_refused(self):
        """A cnpj identifies a company across the whole platform"""
        user = self._login_as(GOLD)
        self.repo.count_active_by_organizer.return_value = 0
        self.repo.cnpj_exists.return_value = True

        with self.assertRaises(ConflictException):
            self.sut.create_company(user, name="Loja Ferro", cnpj="12345678000199", address=ADDRESS)

    def test_company_of_another_organizer_is_not_found(self):
        """Ownership is checked, and a foreign company reads as missing"""
        user = self._login_as()
        self.repo.get_by_id.return_value = self._company(organizer_id=OTHER_ORGANIZER_ID)

        with self.assertRaises(NotFoundException):
            self.sut.get_company(user=user, company_id=1)

    def test_missing_company_is_not_found(self):
        """An id that does not exist answers 404"""
        user = self._login_as()
        self.repo.get_by_id.return_value = None

        with self.assertRaises(NotFoundException):
            self.sut.get_company(user=user, company_id=404)

    def test_update_company_only_changes_given_fields(self):
        """Omitted fields keep the stored value"""
        user = self._login_as()
        self.repo.get_by_id.return_value = self._company(name="Loja Ferro")
        self.repo.update.side_effect = lambda company, address: company

        result = self.sut.update_company(user, 1, phone="5551999999999")

        self.assertEqual(result.name, "Loja Ferro")
        self.assertEqual(result.phone, "5551999999999")

    def test_headquarters_cannot_be_demoted_directly(self):
        """Demoting the headquarters would leave the organizer without one"""
        user = self._login_as(GOLD)
        self.repo.get_by_id.return_value = self._company(is_headquarters=True)

        with self.assertRaises(ConflictException):
            self.sut.update_company(user, 1, is_headquarters=False)

        self.repo.update.assert_not_called()

    def test_plain_company_accepts_false_headquarters(self):
        """Sending false on a company that is not the headquarters is a no-op"""
        user = self._login_as(GOLD)
        self.repo.get_by_id.return_value = self._company(is_headquarters=False)
        self.repo.update.side_effect = lambda company, address: company

        result = self.sut.update_company(user, 1, is_headquarters=False)

        self.assertFalse(result.is_headquarters)

    def test_promoting_another_company_clears_the_previous(self):
        """Promotion keeps a single headquarters per organizer"""
        user = self._login_as(GOLD)
        self.repo.get_by_id.return_value = self._company(company_id=2)
        self.repo.update.side_effect = lambda company, address: company

        self.sut.update_company(user, 2, is_headquarters=True)

        self.repo.clear_other_headquarters.assert_called_once_with(
            organizer_id=ORGANIZER_ID, company_id=2
        )

    def test_deactivate_headquarters_with_siblings_is_refused(self):
        """The headquarters cannot leave while other units are active"""
        user = self._login_as(GOLD)
        self.repo.get_by_id.return_value = self._company(is_headquarters=True)
        self.repo.count_active_by_organizer.return_value = 3

        with self.assertRaises(ConflictException):
            self.sut.deactivate_company(user=user, company_id=1)

        self.repo.deactivate.assert_not_called()

    def test_deactivate_last_company_succeeds(self):
        """The only company can be deactivated even being the headquarters"""
        user = self._login_as()
        self.repo.get_by_id.return_value = self._company(is_headquarters=True)
        self.repo.count_active_by_organizer.return_value = 1

        self.sut.deactivate_company(user=user, company_id=1)

        self.repo.deactivate.assert_called_once_with(company_id=1)

    def test_activate_only_company_becomes_headquarters(self):
        """With no other active company, the reactivated one is the headquarters"""
        user = self._login_as(GOLD)
        self.repo.count_active_by_organizer.return_value = 0
        self.repo.get_by_id.return_value = self._company(active=False, is_headquarters=False)

        self.sut.activate_company(user=user, company_id=1)

        self.repo.activate.assert_called_once_with(company_id=1)
        self.repo.set_headquarters.assert_called_once_with(company_id=1, is_headquarters=True)
        self.repo.clear_other_headquarters.assert_called_once_with(
            organizer_id=ORGANIZER_ID, company_id=1
        )

    def test_activate_old_headquarters_keeps_the_current_one(self):
        """An old headquarters comes back as a plain company when another one is active"""
        user = self._login_as(GOLD)
        self.repo.count_active_by_organizer.return_value = 2
        self.repo.get_by_id.return_value = self._company(active=False, is_headquarters=True)

        self.sut.activate_company(user=user, company_id=1)

        self.repo.activate.assert_called_once_with(company_id=1)
        self.repo.set_headquarters.assert_called_once_with(company_id=1, is_headquarters=False)
        self.repo.clear_other_headquarters.assert_not_called()

    def test_activate_plain_company_with_siblings_keeps_headquarters(self):
        """A plain company joining active siblings does not touch the headquarters"""
        user = self._login_as(GOLD)
        self.repo.count_active_by_organizer.return_value = 1
        self.repo.get_by_id.return_value = self._company(active=False, is_headquarters=False)

        self.sut.activate_company(user=user, company_id=1)

        self.repo.activate.assert_called_once_with(company_id=1)
        self.repo.set_headquarters.assert_not_called()

    def test_list_companies_uses_the_logged_organizer(self):
        """Listing never leaks companies of other organizers"""
        user = self._login_as()
        self.repo.list_by_organizer.return_value = [self._company()]

        result = self.sut.list_companies(user=user)

        self.assertEqual(len(result), 1)
        self.repo.list_by_organizer.assert_called_once_with(organizer_id=ORGANIZER_ID)

    def test_activate_company_succeeds(self):
        """An inactive company can be activated."""

        user = self._login_as(GOLD)
        self.repo.count_active_by_organizer.return_value = 0

        company = self._company(
            company_id=1,
            active=False,
            is_headquarters=False,
        )

        self.repo.get_by_id.return_value = company

        self.sut.activate_company(
            user=user,
            company_id=1,
        )

        self.repo.activate.assert_called_once_with(
            company_id=1,
        )

    def test_activate_company_of_another_organizer_is_not_found(self):
        """A foreign company cannot be activated."""

        user = self._login_as(GOLD)

        self.repo.get_by_id.return_value = self._company(
            organizer_id=OTHER_ORGANIZER_ID,
            active=False,
        )

        with self.assertRaises(NotFoundException):
            self.sut.activate_company(
                user=user,
                company_id=1,
            )

        self.repo.activate.assert_not_called()

    def test_activate_missing_company_is_not_found(self):
        """An unknown company id returns 404."""

        user = self._login_as(GOLD)

        self.repo.get_by_id.return_value = None

        with self.assertRaises(NotFoundException):
            self.sut.activate_company(
                user=user,
                company_id=999,
            )

        self.repo.activate.assert_not_called()

    def test_activate_company_over_plan_limit_is_refused(self):
        """Reactivating cannot bypass the plan limit"""
        user = self._login_as(NORMAL)
        self.repo.count_active_by_organizer.return_value = 1
        self.repo.get_by_id.return_value = self._company(active=False)

        with self.assertRaises(PlanLimitException):
            self.sut.activate_company(user=user, company_id=1)

        self.repo.activate.assert_not_called()

    def test_activate_company_with_inactive_subscription_is_refused(self):
        """An expired subscription cannot reactivate companies"""
        user = self._login_as(GOLD)
        subscription = self.subscriptions_service.get_subscription_by_organizer_id.return_value
        subscription.expires_at = datetime_utils.now() - timedelta(days=1)
        self.repo.get_by_id.return_value = self._company(active=False)

        with self.assertRaises(ForbiddenException):
            self.sut.activate_company(user=user, company_id=1)

        self.repo.activate.assert_not_called()

    def test_activate_already_active_company_is_a_no_op(self):
        """An active company is left alone and does not count against the limit"""
        user = self._login_as(NORMAL)
        self.repo.count_active_by_organizer.return_value = 1
        self.repo.get_by_id.return_value = self._company(active=True)

        self.sut.activate_company(user=user, company_id=1)

        self.repo.activate.assert_not_called()
