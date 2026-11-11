"""
@module: test_companies_service
"""
from datetime import timedelta
from decimal import Decimal
from unittest import TestCase
from unittest.mock import MagicMock

import pytest

from application.domain.enums.audit_action import AuditAction
from application.domain.enums.audit_entity import AuditEntity
from application.domain.enums.subscription_status import SubscriptionStatus
from application.domain.models.address import Address
from application.domain.models.audit import AuditEntry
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
    SubscriptionInactiveException,
)

ORGANIZER_ID = 7
EXPIRED_MESSAGE = "Seu plano venceu. Renove para criar e editar torneios e lojas."
PENDING_MESSAGE = "Seu plano ainda não foi pago. Pague para criar e editar torneios e lojas."
NO_PLAN_MESSAGE = "Você ainda não tem um plano. Escolha um plano para criar torneios e lojas."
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


def _company(company_id: int = 1, **overrides) -> Company:
    """Build a company owned by the logged in organizer.

    `email` and `phone` are filled in because the audit log compares them: a
    store with a null phone makes the entry of an edit read as a field that was
    never there.

    Args:
        company_id (int): id of the store
        **overrides: fields to replace
    Returns:
        Company: the store the repository is mocked to answer
    """
    data = {
        "id": company_id,
        "organizer_id": ORGANIZER_ID,
        "name": "Loja Ferro",
        "email": "contato@lojaferro.com.br",
        "cnpj": "12345678000199",
        "phone": "5551999999999",
        "is_headquarters": False,
        "active": True,
        "address": ADDRESS,
    }
    data.update(overrides)

    return Company(**data)


@pytest.mark.usefixtures("user")
class _CompaniesServiceTestCase(TestCase):
    """The service with every collaborator mocked, and a way to sign in.

    `default_plan` is what `_login_as()` puts the organizer on when the test
    does not say: the rules about how many stores a plan allows are read on a
    normal plan, and everything else needs room for more than one store.
    """

    default_plan = NORMAL

    def setUp(self):
        self.repo = MagicMock()
        self.organizers_service = MagicMock()
        self.subscriptions_service = MagicMock()
        self.addresses_service = MagicMock()
        self.addresses_service.locate.return_value = (LATITUDE, LONGITUDE)
        # Whoever the subscription belongs to: `_login_as` builds it from the
        # account fixture, and the suites that are handed an organizer by the
        # guard build their own before putting it on a plan.
        self.organizer = None

        self.sut = CompaniesService(
            repo=self.repo,
            organizers_service=self.organizers_service,
            subscriptions_service=self.subscriptions_service,
            addresses_service=self.addresses_service,
        )

    def _login_as(self, plan: Plan = None) -> User:
        """Make require_profile answer with an organizer on a plan.

        Args:
            plan (Plan): plan of the subscription, `default_plan` when omitted
        Returns:
            User: the account to hand to the service
        """
        self.organizer = Organizer(
            id=ORGANIZER_ID,
            user_id=self.user["id"],
            name=self.user["name"],
            email=self.user["email"],
        )
        self.organizers_service.require_profile.return_value = self.organizer
        self._on_plan(plan or self.default_plan)

        return User(**self.user)

    def _on_plan(self, plan: Plan) -> Subscription:
        """Put `self.organizer` on a plan, with an active subscription.

        Args:
            plan (Plan): plan the subscription is on
        Returns:
            Subscription: the subscription the service will read
        """
        subscription = Subscription(
            id=1,
            organizer=self.organizer,
            plan=plan,
            status=SubscriptionStatus.ACTIVE,
            started_at=datetime_utils.now(),
            expires_at=datetime_utils.now() + timedelta(days=30),
            created_at=datetime_utils.now(),
        )
        self.subscriptions_service.get_subscription_by_organizer_id.return_value = (
            subscription
        )

        return subscription


class TestCompaniesService(_CompaniesServiceTestCase):
    """Test CompaniesService class"""

    def test_first_company_becomes_headquarters(self):
        """With no companies yet, the new one is promoted to headquarters"""
        user = self._login_as()
        self.repo.count_active_by_organizer.return_value = 0
        self.repo.cnpj_exists.return_value = False
        self.repo.create.side_effect = lambda company, **_: company

        result = self.sut.create_company(
            user, name="Loja Ferro", cnpj="12345678000199", address=ADDRESS
        )

        self.assertTrue(result.is_headquarters)
        self.repo.clear_other_headquarters.assert_called_once()

    def test_create_company_with_address(self):
        """The address travels to the repository alongside the company"""
        user = self._login_as()
        self.repo.count_active_by_organizer.return_value = 0
        self.repo.cnpj_exists.return_value = False
        self.repo.create.side_effect = lambda company, **_: company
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
        self.repo.create.side_effect = lambda company, **_: company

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
        self.repo.create.side_effect = lambda company, **_: company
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
        self.repo.create.side_effect = lambda company, **_: company
        self.addresses_service.locate.side_effect = ExternalServiceException(
            "The geocoding service is unavailable. Try again later."
        )

        result = self.sut.create_company(
            user, name="Loja Ferro", cnpj="12345678000199", address=ADDRESS
        )

        self.assertEqual(result.name, "Loja Ferro")
        self.assertIsNone(result.address.latitude)
        self.assertIsNone(result.address.longitude)

    def test_create_company_never_falls_back_to_the_zip_code(self):
        """A coarse position is worse than none, so there is no second source.

        An address the geocoder does not know leaves the coordinates empty,
        and empty is where they stay.
        """
        user = self._login_as()
        self.repo.count_active_by_organizer.return_value = 0
        self.repo.cnpj_exists.return_value = False
        self.repo.create.side_effect = lambda company, **_: company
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
        self.repo.get_by_id.return_value = _company()
        self.repo.update.side_effect = lambda company, address, **_: company

        self.sut.update_company(user, 1, address=ADDRESS)

        stored = self.repo.update.call_args.kwargs["address"]

        self.assertEqual(stored.latitude, LATITUDE)
        self.assertEqual(stored.longitude, LONGITUDE)

    def test_update_company_without_an_address_skips_the_lookup(self):
        """Renaming a store does not call the geocoder"""
        user = self._login_as(GOLD)
        self.repo.get_by_id.return_value = _company()
        self.repo.update.side_effect = lambda company, address, **_: company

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
        self.repo.create.side_effect = lambda company, **_: company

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
        self.repo.create.side_effect = lambda company, **_: company

        result = self.sut.create_company(
            user, name="Unidade 43", cnpj="12345678000200", address=ADDRESS
        )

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
        self.repo.get_by_id.return_value = _company(organizer_id=OTHER_ORGANIZER_ID)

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
        self.repo.get_by_id.return_value = _company(name="Loja Ferro")
        self.repo.update.side_effect = lambda company, address, **_: company

        result = self.sut.update_company(user, 1, phone="5551999999999")

        self.assertEqual(result.name, "Loja Ferro")
        self.assertEqual(result.phone, "5551999999999")

    def test_headquarters_cannot_be_demoted_directly(self):
        """Demoting the headquarters would leave the organizer without one"""
        user = self._login_as(GOLD)
        self.repo.get_by_id.return_value = _company(is_headquarters=True)

        with self.assertRaises(ConflictException):
            self.sut.update_company(user, 1, is_headquarters=False)

        self.repo.update.assert_not_called()

    def test_plain_company_accepts_false_headquarters(self):
        """Sending false on a company that is not the headquarters is a no-op"""
        user = self._login_as(GOLD)
        self.repo.get_by_id.return_value = _company(is_headquarters=False)
        self.repo.update.side_effect = lambda company, address, **_: company

        result = self.sut.update_company(user, 1, is_headquarters=False)

        self.assertFalse(result.is_headquarters)

    def test_promoting_another_company_clears_the_previous(self):
        """Promotion keeps a single headquarters per organizer"""
        user = self._login_as(GOLD)
        self.repo.get_by_id.return_value = _company(company_id=2)
        self.repo.update.side_effect = lambda company, address, **_: company

        self.sut.update_company(user, 2, is_headquarters=True)

        self.repo.clear_other_headquarters.assert_called_once_with(
            organizer_id=ORGANIZER_ID, company_id=2
        )

    def test_deactivate_headquarters_with_siblings_is_refused(self):
        """The headquarters cannot leave while other units are active"""
        user = self._login_as(GOLD)
        self.repo.get_by_id.return_value = _company(is_headquarters=True)
        self.repo.count_active_by_organizer.return_value = 3

        with self.assertRaises(ConflictException):
            self.sut.deactivate_company(user=user, company_id=1)

        self.repo.deactivate.assert_not_called()

    def test_deactivate_last_company_succeeds(self):
        """The only company can be deactivated even being the headquarters"""
        user = self._login_as()
        self.repo.get_by_id.return_value = _company(is_headquarters=True)
        self.repo.count_active_by_organizer.return_value = 1

        self.sut.deactivate_company(user=user, company_id=1)

        self.assertEqual(
            self.repo.deactivate.call_args.kwargs["company_id"], 1
        )

    def test_activate_only_company_becomes_headquarters(self):
        """With no other active company, the reactivated one is the headquarters.

        It is also the plain happy path: an inactive store can be activated.
        """
        user = self._login_as(GOLD)
        self.repo.count_active_by_organizer.return_value = 0
        self.repo.get_by_id.return_value = _company(active=False, is_headquarters=False)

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
        self.repo.get_by_id.return_value = _company(active=False, is_headquarters=True)

        self.sut.activate_company(user=user, company_id=1)

        self.repo.activate.assert_called_once_with(company_id=1)
        self.repo.set_headquarters.assert_called_once_with(company_id=1, is_headquarters=False)
        self.repo.clear_other_headquarters.assert_not_called()

    def test_activate_plain_company_with_siblings_keeps_headquarters(self):
        """A plain company joining active siblings does not touch the headquarters"""
        user = self._login_as(GOLD)
        self.repo.count_active_by_organizer.return_value = 1
        self.repo.get_by_id.return_value = _company(active=False, is_headquarters=False)

        self.sut.activate_company(user=user, company_id=1)

        self.repo.activate.assert_called_once_with(company_id=1)
        self.repo.set_headquarters.assert_not_called()

    def test_list_companies_uses_the_logged_organizer(self):
        """Listing never leaks companies of other organizers"""
        user = self._login_as()
        self.repo.list_by_organizer.return_value = [_company()]

        result = self.sut.list_companies(user=user)

        self.assertEqual(len(result), 1)
        self.repo.list_by_organizer.assert_called_once_with(organizer_id=ORGANIZER_ID)

    def test_activate_company_of_another_organizer_is_not_found(self):
        """A foreign company cannot be activated."""

        user = self._login_as(GOLD)

        self.repo.get_by_id.return_value = _company(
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
        self.repo.get_by_id.return_value = _company(active=False)

        with self.assertRaises(PlanLimitException):
            self.sut.activate_company(user=user, company_id=1)

        self.repo.activate.assert_not_called()

    def test_activate_company_with_inactive_subscription_is_refused(self):
        """An expired subscription cannot reactivate companies"""
        user = self._login_as(GOLD)
        subscription = self.subscriptions_service.get_subscription_by_organizer_id.return_value
        subscription.expires_at = datetime_utils.now() - timedelta(days=1)
        self.repo.get_by_id.return_value = _company(active=False)

        with self.assertRaises(ForbiddenException) as raised:
            self.sut.activate_company(user=user, company_id=1)

        self.assertEqual(raised.exception.reason, "subscription_inactive")
        self.assertEqual(
            raised.exception.error_message,
            "Seu plano venceu. Renove para criar e editar torneios e lojas.",
        )
        self.repo.activate.assert_not_called()

    def test_update_company_with_an_unusable_plan_is_refused(self):
        """Editing a store needs a plan that can be used: expired, never paid or cancelled"""
        for status, expires_in, message in (
            (SubscriptionStatus.ACTIVE, timedelta(days=-1), EXPIRED_MESSAGE),
            (SubscriptionStatus.ACTIVE, timedelta(0), EXPIRED_MESSAGE),
            (SubscriptionStatus.PENDING, timedelta(days=20), PENDING_MESSAGE),
            (SubscriptionStatus.CANCELLED, timedelta(days=20), EXPIRED_MESSAGE),
        ):
            with self.subTest(status=status, expires_in=expires_in):
                user = self._login_as(GOLD)
                subscription = (
                    self.subscriptions_service.get_subscription_by_organizer_id.return_value
                )
                subscription.status = status
                subscription.expires_at = datetime_utils.now() + expires_in
                self.repo.get_by_id.return_value = _company()

                with self.assertRaises(ForbiddenException) as raised:
                    self.sut.update_company(user, 1, name="Loja Ferro 2")

                self.assertEqual(raised.exception.reason, "subscription_inactive")
                self.assertEqual(raised.exception.error_message, message)
                self.repo.update.assert_not_called()

    def test_a_store_cannot_be_created_without_a_plan_and_the_answer_says_what_to_do(self):
        """No subscription at all is a 403 in Portuguese, not the 400 of a missing record"""
        user = self._login_as(GOLD)
        self.subscriptions_service.get_subscription_by_organizer_id.side_effect = (
            SubscriptionInactiveException("none")
        )

        with self.assertRaises(ForbiddenException) as raised:
            self.sut.create_company(user, name="Unidade", cnpj="12345678000200", address=ADDRESS)

        self.assertEqual(raised.exception.error_message, NO_PLAN_MESSAGE)
        self.assertEqual(raised.exception.reason, "subscription_inactive")
        self.repo.create.assert_not_called()

    def test_a_store_of_a_plan_never_paid_cannot_be_created_and_the_answer_says_pay(self):
        """The pending plan asks for the payment, not for a renewal"""
        user = self._login_as(GOLD)
        subscription = self.subscriptions_service.get_subscription_by_organizer_id.return_value
        subscription.status = SubscriptionStatus.PENDING

        with self.assertRaises(ForbiddenException) as raised:
            self.sut.create_company(user, name="Unidade", cnpj="12345678000200", address=ADDRESS)

        self.assertEqual(raised.exception.error_message, PENDING_MESSAGE)

    def test_the_picture_of_a_store_is_an_edit_and_needs_a_plan_that_can_be_used(self):
        """require_editable_company is the door of the image route"""
        self._login_as(GOLD)
        self.repo.get_by_id.return_value = _company()

        self.assertEqual(
            self.sut.require_editable_company(self.organizer, 1).id, 1
        )

        subscription = self.subscriptions_service.get_subscription_by_organizer_id.return_value
        subscription.expires_at = datetime_utils.now() - timedelta(seconds=1)

        with self.assertRaises(SubscriptionInactiveException):
            self.sut.require_editable_company(self.organizer, 1)

    def test_the_picture_of_someone_elses_store_is_a_404_before_the_plan_is_asked(self):
        """Not owning it is answered first"""
        self._login_as(GOLD)
        self.repo.get_by_id.return_value = _company(organizer_id=OTHER_ORGANIZER_ID)

        with self.assertRaises(NotFoundException):
            self.sut.require_editable_company(self.organizer, 1)

        self.subscriptions_service.get_subscription_by_organizer_id.assert_not_called()

    def test_deactivate_company_stays_open_with_an_expired_plan(self):
        """Only deactivating a store is let through when the plan is gone"""
        user = self._login_as(GOLD)
        subscription = self.subscriptions_service.get_subscription_by_organizer_id.return_value
        subscription.expires_at = datetime_utils.now() - timedelta(days=1)
        self.repo.get_by_id.return_value = _company(is_headquarters=False)

        self.sut.deactivate_company(user, 1)

        self.repo.deactivate.assert_called_once()

    def test_activate_already_active_company_is_a_no_op(self):
        """An active company is left alone and does not count against the limit"""
        user = self._login_as(NORMAL)
        self.repo.count_active_by_organizer.return_value = 1
        self.repo.get_by_id.return_value = _company(active=True)

        self.sut.activate_company(user=user, company_id=1)

        self.repo.activate.assert_not_called()


class TestCompanyAuditTrail(_CompaniesServiceTestCase):
    """What the registration of a store leaves in the audit log"""

    default_plan = GOLD

    def test_a_registration_is_logged_by_the_insert_that_generates_the_id(self):
        """The entry points at an id this transaction is the one to create"""
        user = self._login_as()
        self.repo.count_active_by_organizer.return_value = 0
        self.repo.cnpj_exists.return_value = False
        self.repo.create.side_effect = lambda company, **_: company

        self.sut.create_company(
            user, name="Loja Ferro", cnpj="12345678000199", address=ADDRESS
        )

        self.assertEqual(
            self.repo.create.call_args.kwargs["audit_user_id"], self.user["id"]
        )

    def test_an_edit_logs_one_entry_per_field_that_really_changed(self):
        """A log where every save leaves a line is a log nobody reads"""
        user = self._login_as()
        self.repo.get_by_id.return_value = _company()
        self.repo.update.side_effect = lambda company, address, **_: company

        self.sut.update_company(user, 1, name="Loja Nova", phone="5551888888888")

        logged = {
            entry.field: (entry.old_value, entry.new_value)
            for entry in self.repo.update.call_args.kwargs["audit"]
        }

        self.assertEqual(
            logged,
            {
                "name": ("Loja Ferro", "Loja Nova"),
                "phone": ("5551999999999", "5551888888888"),
            },
        )

    def test_an_edit_that_resends_what_was_stored_logs_nothing(self):
        """The form was saved without a change, and the log says as much"""
        user = self._login_as()
        self.repo.get_by_id.return_value = _company()
        self.repo.update.side_effect = lambda company, address, **_: company

        self.sut.update_company(
            user,
            1,
            name="Loja Ferro",
            email="contato@lojaferro.com.br",
            phone="5551999999999",
        )

        self.assertEqual(self.repo.update.call_args.kwargs["audit"], [])

    def test_an_edit_logs_the_user_behind_the_token(self):
        """Who did this is the first question asked of this screen"""
        user = self._login_as()
        self.repo.get_by_id.return_value = _company()
        self.repo.update.side_effect = lambda company, address, **_: company

        self.sut.update_company(user, 1, name="Loja Nova")

        entry = self.repo.update.call_args.kwargs["audit"][0]

        self.assertEqual(entry.user_id, self.user["id"])
        self.assertEqual(entry.entity, AuditEntity.COMPANY)
        self.assertEqual(entry.entity_id, 1)
        self.assertEqual(entry.action, AuditAction.UPDATED)

    def test_an_edit_logs_a_phone_that_was_empty_as_a_null(self):
        """A store with no phone is not a store with an empty phone"""
        user = self._login_as()
        self.repo.get_by_id.return_value = _company(phone=None)
        self.repo.update.side_effect = lambda company, address, **_: company

        self.sut.update_company(user, 1, phone="5551888888888")

        entry = self.repo.update.call_args.kwargs["audit"][0]

        self.assertEqual(entry.field, "phone")
        self.assertIsNone(entry.old_value)

    def test_a_promotion_to_headquarters_is_logged_as_a_word(self):
        """Booleans read as true and false, which is what the undo compares"""
        user = self._login_as()
        self.repo.get_by_id.return_value = _company(is_headquarters=False)
        self.repo.update.side_effect = lambda company, address, **_: company

        self.sut.update_company(user, 1, is_headquarters=True)

        entry = self.repo.update.call_args.kwargs["audit"][0]

        self.assertEqual(entry.field, "is_headquarters")
        self.assertEqual((entry.old_value, entry.new_value), ("false", "true"))

    def test_a_new_address_is_not_logged(self):
        """It is geocoded and lives in its own table: see the audited fields"""
        user = self._login_as()
        self.repo.get_by_id.return_value = _company()
        self.repo.update.side_effect = lambda company, address, **_: company

        self.sut.update_company(
            user,
            1,
            address=Address(
                street="Rua Nova, 1", city="Canoas", state="RS", zip_code="92000000"
            ),
        )

        self.assertEqual(self.repo.update.call_args.kwargs["audit"], [])

    def test_a_deactivation_is_logged_in_the_same_transaction(self):
        """Excluir loja is a deactivation, and an undo brings it back"""
        user = self._login_as()
        self.repo.get_by_id.return_value = _company()
        self.repo.count_active_by_organizer.return_value = 1

        self.sut.deactivate_company(user=user, company_id=1)

        entry = self.repo.deactivate.call_args.kwargs["audit"]

        self.assertEqual(entry.action, AuditAction.DEACTIVATED)
        self.assertEqual(entry.entity_id, 1)
        self.assertEqual(entry.user_id, self.user["id"])
        self.assertIsNone(entry.field)


class TestRevertCompanyAuditEntry(_CompaniesServiceTestCase):
    """Putting one logged change of a store back"""

    def setUp(self):
        super().setUp()
        # This suite never signs in through `_login_as`: an undo is asked for
        # with the organizer the guard already resolved, so the organizer is
        # built here and the subscription hung off that one.
        self.organizer = Organizer(
            id=ORGANIZER_ID, user_id=1, name="Matheus", email="matheus@example.com"
        )
        self._on_plan(GOLD)

    @staticmethod
    def _edit(**overrides) -> AuditEntry:
        """Build the logged edit that is about to be undone."""
        data = {
            "id": 900,
            "entity": AuditEntity.COMPANY,
            "entity_id": 1,
            "user_id": 2,
            "action": AuditAction.UPDATED,
            "field": "name",
            "old_value": "Loja Ferro",
            "new_value": "Loja Nova",
        }
        data.update(overrides)
        return AuditEntry(**data)

    @staticmethod
    def _deactivation() -> AuditEntry:
        """Build the logged deactivation that is about to be undone."""
        return AuditEntry(
            id=900,
            entity=AuditEntity.COMPANY,
            entity_id=1,
            user_id=2,
            action=AuditAction.DEACTIVATED,
        )

    def test_an_edit_is_put_back_guarded_by_the_value_it_left(self):
        """The guard is in the statement, so a race cannot overwrite an edit"""
        self.repo.restore_field.return_value = 901

        result = self.sut.revert_audit_entry(
            organizer=self.organizer, company=_company(), entry=self._edit()
        )

        self.assertEqual(result, 901)
        self.assertEqual(
            {
                key: value
                for key, value in self.repo.restore_field.call_args.kwargs.items()
                if key != "audit"
            },
            {
                "company_id": 1,
                "field": "name",
                "value": "Loja Ferro",
                "expected": "Loja Nova",
            },
        )

    def test_the_undo_of_an_edit_is_logged_with_the_values_swapped(self):
        """It put the old value back, so that is its new value"""
        self.repo.restore_field.return_value = 901

        self.sut.revert_audit_entry(
            organizer=self.organizer, company=_company(), entry=self._edit()
        )

        entry = self.repo.restore_field.call_args.kwargs["audit"]

        self.assertEqual(entry.action, AuditAction.REVERTED)
        self.assertEqual(entry.field, "name")
        self.assertEqual(
            (entry.old_value, entry.new_value), ("Loja Nova", "Loja Ferro")
        )
        self.assertEqual(entry.user_id, self.organizer.user_id)

    def test_an_edit_that_moved_between_the_check_and_the_write_answers_409(self):
        """The statement refused it, and the refusal says why"""
        self.repo.restore_field.return_value = None

        with self.assertRaises(ConflictException) as refused:
            self.sut.revert_audit_entry(
                organizer=self.organizer, company=_company(), entry=self._edit()
            )

        self.assertEqual(refused.exception.reason, "state_changed")

    def test_a_deactivation_is_undone_by_bringing_the_store_back(self):
        """Guarded on the store still being inactive, for the same reason"""
        self.repo.count_active_by_organizer.return_value = 1
        self.repo.reactivate.return_value = 901

        result = self.sut.revert_audit_entry(
            organizer=self.organizer,
            company=_company(active=False),
            entry=self._deactivation(),
        )

        self.assertEqual(result, 901)
        self.assertEqual(self.repo.reactivate.call_args.kwargs["company_id"], 1)
        self.assertEqual(
            self.repo.reactivate.call_args.kwargs["audit"].action,
            AuditAction.REVERTED,
        )

    def test_the_undo_of_a_deactivation_names_no_field(self):
        """The active flag has no field name in this vocabulary"""
        self.repo.count_active_by_organizer.return_value = 1
        self.repo.reactivate.return_value = 901

        self.sut.revert_audit_entry(
            organizer=self.organizer,
            company=_company(active=False),
            entry=self._deactivation(),
        )

        entry = self.repo.reactivate.call_args.kwargs["audit"]

        self.assertIsNone(entry.field)
        self.assertIsNone(entry.old_value)
        self.assertIsNone(entry.new_value)

    def test_a_store_that_came_back_in_the_meantime_answers_409(self):
        """Two undos arriving together bring it back once"""
        self.repo.count_active_by_organizer.return_value = 1
        self.repo.reactivate.return_value = None

        with self.assertRaises(ConflictException) as refused:
            self.sut.revert_audit_entry(
                organizer=self.organizer,
                company=_company(active=False),
                entry=self._deactivation(),
            )

        self.assertEqual(refused.exception.reason, "state_changed")

    def test_a_plan_with_no_room_refuses_the_undo_with_409_and_not_403(self):
        """The organizer may undo it; the account cannot take the store back"""
        self._on_plan(NORMAL)
        self.repo.count_active_by_organizer.return_value = 1

        with self.assertRaises(ConflictException) as refused:
            self.sut.revert_audit_entry(
                organizer=self.organizer,
                company=_company(active=False),
                entry=self._deactivation(),
            )

        self.assertEqual(refused.exception.reason, "company_limit_reached")
        self.assertEqual(
            refused.exception.details, {"planName": "Normal", "companyLimit": 1}
        )
        self.assertIn("Normal", refused.exception.error_message)
        self.repo.reactivate.assert_not_called()

    def test_an_unlimited_plan_always_has_room(self):
        """Diamante has no company limit, so nothing is counted against it"""
        self._on_plan(DIAMOND)
        self.repo.count_active_by_organizer.return_value = 99
        self.repo.reactivate.return_value = 901

        result = self.sut.revert_audit_entry(
            organizer=self.organizer,
            company=_company(active=False),
            entry=self._deactivation(),
        )

        self.assertEqual(result, 901)

    def test_an_inactive_subscription_cannot_bring_a_store_back(self):
        """Reactivating takes a plan slot, and the plan has to be paid for"""
        subscription = self._on_plan(GOLD)
        subscription.expires_at = datetime_utils.now() - timedelta(days=1)

        with self.assertRaises(ForbiddenException):
            self.sut.revert_audit_entry(
                organizer=self.organizer,
                company=_company(active=False),
                entry=self._deactivation(),
            )

        self.repo.reactivate.assert_not_called()

    def test_an_expired_plan_cannot_undo_an_edit(self):
        """Undoing an edit writes to the store, like PUT: the same 403 with an expired plan"""
        subscription = self._on_plan(GOLD)
        subscription.expires_at = datetime_utils.now() - timedelta(days=1)

        with self.assertRaises(ForbiddenException) as refused:
            self.sut.revert_audit_entry(
                organizer=self.organizer, company=_company(), entry=self._edit()
            )

        self.assertEqual(refused.exception.reason, "subscription_inactive")
        self.repo.restore_field.assert_not_called()

    def test_the_store_that_comes_back_alone_becomes_the_headquarters(self):
        """An organizer with stores has exactly one active headquarters"""
        self.repo.count_active_by_organizer.return_value = 0
        self.repo.reactivate.return_value = 901

        self.sut.revert_audit_entry(
            organizer=self.organizer,
            company=_company(active=False),
            entry=self._deactivation(),
        )

        self.repo.set_headquarters.assert_called_once_with(
            company_id=1, is_headquarters=True
        )
        self.repo.clear_other_headquarters.assert_called_once_with(
            organizer_id=ORGANIZER_ID, company_id=1
        )

    def test_a_store_that_comes_back_next_to_another_one_is_not_promoted(self):
        """The active headquarters keeps being the headquarters"""
        self.repo.count_active_by_organizer.return_value = 1
        self.repo.reactivate.return_value = 901

        self.sut.revert_audit_entry(
            organizer=self.organizer,
            company=_company(active=False),
            entry=self._deactivation(),
        )

        self.repo.set_headquarters.assert_not_called()
