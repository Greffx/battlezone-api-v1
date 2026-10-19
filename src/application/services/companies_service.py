"""
@module: company service class
"""

import logging
from typing import Optional

from application.domain.models.address import Address
from application.domain.models.company import Company
from application.domain.models.organizer import Organizer
from application.domain.models.subscription import Subscription
from application.domain.models.user import User
from application.services.addresses_service import AddressesService
from application.services.organizers_service import OrganizersService
from application.services.subscriptions_service import SubscriptionsService
from infrastructure.repositories.companies_repository import CompaniesRepository
from utils.exceptions.common_exceptions import (
    BaseApiException,
    ConflictException,
    NotFoundException,
    PlanLimitException,
    ForbiddenException,
)

logger = logging.getLogger(__name__)


class CompaniesService:
    """Company service class"""

    def __init__(
        self,
        repo: Optional[CompaniesRepository] = None,
        organizers_service: Optional[OrganizersService] = None,
        subscriptions_service: Optional[SubscriptionsService] = None,
        addresses_service: Optional[AddressesService] = None,
    ):
        self._repo = repo or CompaniesRepository()
        self._organizers_service = organizers_service or OrganizersService()
        self._subscriptions_service = subscriptions_service or SubscriptionsService()
        self._addresses_service = addresses_service or AddressesService()

    def create_company(
        self,
        user: User,
        *,
        name: str,
        cnpj: str,
        email: Optional[str] = None,
        phone: Optional[str] = None,
        is_headquarters: bool = False,
        address: Address,
    ) -> Company:
        """Create a company for the logged-in organizer

        The subscriptions.json plan caps how many active companies are allowed.
        The first company of an organizer always becomes the headquarters.

        The coordinates of the address are geocoded here from the address
        itself and never taken from the request body.

        Args:
            user (User): logged-in user object
            name (str): company name
            cnpj (str): company cnpj, unique across the platform
            email (Optional[str]): contact email
            phone (Optional[str]): contact phone
            is_headquarters (bool): whether this company is the headquarters
            address (Address): address of the company, mandatory
        Returns:
            Company: created company
        Raises:
            ForbiddenException: the user is not an organizer
            PlanLimitException: the plan does not allow another company
            ConflictException: the cnpj already belongs to another company
        """
        organizer = self._organizers_service.require_profile(user=user)
        subscription = self._subscriptions_service.get_subscription_by_organizer_id(
            organizer.id
        )

        if not subscription.can_use_platform():
            raise ForbiddenException("The subscriptions is inactive.")

        actives = self._validate_company_limit(organizer=organizer, subscription=subscription)

        if self._repo.cnpj_exists(cnpj=cnpj):
            raise ConflictException("This cnpj is already registered.")

        company = Company(
            organizer_id=organizer.id,
            name=name,
            cnpj=cnpj,
            email=email,
            phone=phone,
            is_headquarters=is_headquarters or actives == 0,
            address=self._locate(address),
        )

        logger.info("Creating company for organizer %s.", organizer.id)
        created = self._repo.create(company=company)

        if created.is_headquarters:
            self._repo.clear_other_headquarters(
                organizer_id=organizer.id, company_id=created.id
            )

        return created

    def list_companies(self, user: User) -> list[Company]:
        """List the companies of the logged-in organizer

        Args:
            user (User): logged-in user
        Returns:
            list[Company]: companies of the organizer
        Raises:
            ForbiddenException: the user is not an organizer
        """
        organizer = self._organizers_service.require_profile(user=user)
        return self._repo.list_by_organizer(organizer_id=organizer.id)

    def get_company(self, user: User, company_id: int) -> Company:
        """Get one company of the logged-in organizer

        Args:
            user (User): logged-in user
            company_id (int): company id
        Returns:
            Company: company with its address
        Raises:
            ForbiddenException: the user is not an organizer
            NotFoundException: the company does not exist or belongs to someone else
        """
        organizer = self._organizers_service.require_profile(user=user)
        return self.require_own_company(organizer=organizer, company_id=company_id)

    def update_company(
        self,
        user: User,
        company_id: int,
        *,
        name: Optional[str] = None,
        email: Optional[str] = None,
        phone: Optional[str] = None,
        is_headquarters: Optional[bool] = None,
        address: Optional[Address] = None,
    ) -> Company:
        """Update a company of the logged-in organizer

        The cnpj is not editable, since it identifies the company. The
        headquarters is never demoted on its own: promoting another company
        demotes it, which keeps exactly one headquarters per organizer.

        A new address is geocoded again, so moving a store moves its position
        as well.

        Args:
            user (User): logged-in user
            company_id (int): company id
            name (Optional[str]): new name
            email (Optional[str]): new contact email
            phone (Optional[str]): new contact phone
            is_headquarters (Optional[bool]): promote this company to headquarters
            address (Optional[Address]): address with the new values
        Returns:
            Company: company as stored
        Raises:
            ForbiddenException: the user is not an organizer
            NotFoundException: the company does not exist or belongs to someone else
            ConflictException: the headquarters cannot be demoted directly
        """
        organizer = self._organizers_service.require_profile(user=user)
        company = self.require_own_company(organizer=organizer, company_id=company_id)

        if is_headquarters is False and company.is_headquarters:
            raise ConflictException(
                "Promote another company to headquarters instead of demoting this one."
            )

        company.name = name or company.name
        company.email = email or company.email
        company.phone = phone if phone is not None else company.phone
        if is_headquarters is not None:
            company.is_headquarters = is_headquarters

        logger.info("Updating company %s.", company_id)
        updated = self._repo.update(
            company=company,
            address=self._locate(address) if address else None,
        )

        if updated.is_headquarters:
            self._repo.clear_other_headquarters(
                organizer_id=organizer.id, company_id=company_id
            )

        return updated

    def deactivate_company(self, user: User, company_id: int) -> None:
        """Deactivate a company of the logged-in organizer

        The record is kept, so tournaments and history stay readable. A freed
        slot counts back towards the plan limit.

        Args:
            user (User): logged-in user
            company_id (int): company id
        Raises:
            ForbiddenException: the user is not an organizer
            NotFoundException: the company does not exist or belongs to someone else
            ConflictException: the headquarters still has other active companies
        """
        organizer = self._organizers_service.require_profile(user=user)
        company = self.require_own_company(organizer=organizer, company_id=company_id)

        if company.is_headquarters and self._repo.count_active_by_organizer(organizer.id) > 1:
            raise ConflictException(
                "Promote another company to headquarters before deactivating this one."
            )

        logger.info("Deactivating company %s.", company_id)
        self._repo.deactivate(company_id=company_id)

    def _locate(self, address: Address) -> Address:
        """Fill the coordinates of an address by geocoding it.

        Whatever the client sent as latitude and longitude is dropped: the
        position is derived here, so a store cannot place itself wherever it
        wants in the distance ranking.

        Geocoding is best effort. An outage, or an address the geocoder does
        not know, leaves the coordinates empty, because registering a store
        must not depend on a third party being up. There is no coarser
        fallback on purpose: a position taken from the zip code would land on
        the centre of the city and mix precisions, and a store at a wrong
        distance is worse than one with no distance at all. The backfill
        script picks those rows up later.

        Args:
            address (Address): address as it came from the client
        Returns:
            Address: same address with the coordinates the geocoder answered,
                or with both empty when it cannot be located
        """
        try:
            latitude, longitude = self._addresses_service.locate(address=address)
        except BaseApiException as exc:
            logger.error(
                "Could not geocode the address of zip code %s, "
                "storing it without coordinates: %s",
                address.zip_code,
                exc,
            )
            return address.model_copy(update={"latitude": None, "longitude": None})

        if latitude is None or longitude is None:
            logger.info(
                "The geocoder does not know the address of zip code %s.", address.zip_code
            )

        return address.model_copy(
            update={
                "latitude": latitude,
                "longitude": longitude,
            }
        )

    def _validate_company_limit(self, organizer: Organizer, subscription: Subscription) -> int:
        """Check the plan limit and return how many active companies exist.

        Args:
            organizer (Organizer): organizer that wants a new company
            subscription (Subscription): subscriptions.json that is being checked
        Returns:
            int: number of active companies before the new one
        Raises:
            PlanLimitException: the plan does not allow another company
        """
        actives = self._repo.count_active_by_organizer(organizer_id=organizer.id)

        plan = subscription.plan

        if plan.company_limit is not None and actives >= plan.company_limit:
            raise PlanLimitException(
                f"The {plan.name} plan allows "
                f"{plan.company_limit} active company(ies). "
                f"Upgrade the plan to add another one."
            )

        return actives

    def has_active_company(self, organizer: Organizer) -> bool:
        """Whether the organizer keeps at least one active company.

        Args:
            organizer (Organizer): logged-in organizer
        Returns:
            bool: True when at least one company is active
        """
        return self._repo.count_active_by_organizer(organizer_id=organizer.id) > 0

    def require_own_company(self, organizer: Organizer, company_id: int) -> Company:
        """Load a company and refuse when it is not owned by the organizer.

        Args:
            organizer (Organizer): logged-in organizer
            company_id (int): company id
        Returns:
            Company: company with its address
        Raises:
            NotFoundException: the company does not exist or belongs to someone else
        """
        company = self._repo.get_by_id(company_id=company_id)

        if not company or company.organizer_id != organizer.id:
            raise NotFoundException("Company not found.")

        return company

    def activate_company(self, user: User, company_id: int) -> None:
        """Activate a company of the logged-in organizer

        Reactivating takes a plan slot again, so it follows the same rules as
        creating a company: active subscription and company limit.

        Args:
            user (User): logged-in user
            company_id (int): company id
        Raises:
            ForbiddenException: the user is not an organizer or the subscription is inactive
            PlanLimitException: the plan does not allow another active company
            NotFoundException: the company does not exist or belongs to someone else
        """
        organizer = self._organizers_service.require_profile(user=user)
        company = self.require_own_company(organizer=organizer, company_id=company_id)
        # Already active: nothing to do, and it must not count against the limit.
        if company.active:
            return

        subscription = self._subscriptions_service.get_subscription_by_organizer_id(
            organizer.id
        )

        if not subscription.can_use_platform():
            raise ForbiddenException("The subscriptions is inactive.")

        self._validate_company_limit(organizer=organizer, subscription=subscription)

        actives = self._repo.count_active_by_organizer(organizer_id=organizer.id)

        logger.info("Activating company %s.", company_id)
        self._repo.activate(company_id=company_id)

        # The organizer must end up with exactly one active headquarters.
        if actives == 0:
            # Only active company: it becomes the headquarters.
            self._repo.set_headquarters(company_id=company_id, is_headquarters=True)
            self._repo.clear_other_headquarters(
                organizer_id=organizer.id, company_id=company_id
            )
        elif company.is_headquarters and not company.active:
            # Another company is already the active headquarters: keep it.
            self._repo.set_headquarters(company_id=company_id, is_headquarters=False)
