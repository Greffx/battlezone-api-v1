"""
@module: company service class
"""

import logging
from typing import Optional

from application.domain.enums.audit_action import AuditAction
from application.domain.enums.audit_entity import AuditEntity
from application.domain.models.address import Address
from application.domain.models.audit import (
    COMPANY_AUDITED_FIELDS,
    AuditEntry,
    company_audit_value,
)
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
    SubscriptionInactiveException,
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
            raise SubscriptionInactiveException(subscription.state())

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
        # The audit entry is written by the insert itself, in its transaction:
        # the id it points at is generated there.
        created = self._repo.create(company=company, audit_user_id=user.id)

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

        One audit entry is written per field that really changed, and a
        request that re-sends what was already stored writes none: a log where
        every save of a form leaves a line nobody can tell apart from a real
        change is a log nobody reads. The address is not logged — see
        COMPANY_AUDITED_FIELDS for why.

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
            SubscriptionInactiveException: 403, the plan expired or was never paid
            ConflictException: the headquarters cannot be demoted directly
        """
        organizer = self._organizers_service.require_profile(user=user)
        company = self.require_editable_company(organizer=organizer, company_id=company_id)

        if is_headquarters is False and company.is_headquarters:
            raise ConflictException(
                "Promote another company to headquarters instead of demoting this one."
            )

        # Read before the model is mutated: this is the only moment the old
        # values still exist anywhere.
        before = {
            field: company_audit_value(company, field)
            for field in COMPANY_AUDITED_FIELDS
        }

        company.name = name or company.name
        company.email = email or company.email
        company.phone = phone if phone is not None else company.phone
        if is_headquarters is not None:
            company.is_headquarters = is_headquarters

        logger.info("Updating company %s.", company_id)
        updated = self._repo.update(
            company=company,
            address=self._locate(address) if address else None,
            audit=self._diff(user=user, company=company, before=before),
        )

        if updated.is_headquarters:
            self._repo.clear_other_headquarters(
                organizer_id=organizer.id, company_id=company_id
            )

        return updated

    def deactivate_company(self, user: User, company_id: int) -> None:
        """Deactivate a company of the logged-in organizer

        The record is kept, so tournaments and history stay readable. A freed
        slot counts back towards the plan limit. This is what "excluir loja"
        means in this product, and it is logged as `deactivated` in the same
        transaction, which is what makes it undoable.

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
        self._repo.deactivate(
            company_id=company_id,
            audit=AuditEntry.deactivated(
                entity=AuditEntity.COMPANY,
                entity_id=company_id,
                user_id=user.id,
            ),
        )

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

    def require_editable_company(self, organizer: Organizer, company_id: int) -> Company:
        """Load a company of the organizer to change it, which takes a plan that can be used.

        Args:
            organizer (Organizer): logged-in organizer
            company_id (int): company id
        Returns:
            Company: company with its address
        Raises:
            NotFoundException: the company does not exist or belongs to someone else
            SubscriptionInactiveException: 403, the organizer has no plan, or it was
                never paid or has expired
        """
        company = self.require_own_company(organizer=organizer, company_id=company_id)
        subscription = self._subscriptions_service.get_subscription_by_organizer_id(
            organizer.id
        )

        if not subscription.can_use_platform():
            raise SubscriptionInactiveException(subscription.state())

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
            raise SubscriptionInactiveException(subscription.state())

        self._validate_company_limit(organizer=organizer, subscription=subscription)

        actives = self._repo.count_active_by_organizer(organizer_id=organizer.id)

        logger.info("Activating company %s.", company_id)
        self._repo.activate(company_id=company_id)

        self._settle_headquarters(organizer=organizer, company=company, actives=actives)

    def revert_audit_entry(
        self, *, organizer: Organizer, company: Company, entry: AuditEntry
    ) -> int:
        """Undo one logged change of a store, as the entry recorded it

        The log decides which changes can be undone and whether the store
        still looks the way the entry left it; this is the half that writes,
        and it lives here because everything that writes a company row lives
        here — the plan limit of a reactivation and the single headquarters of
        an organizer are rules of this service and not of a log.

        Nothing is deleted: the reversal is a new entry, written in the same
        transaction as the change it undoes, and it is what this answers.

        Args:
            organizer (Organizer): logged-in organizer, who is undoing it
            company (Company): store as it is stored right now
            entry (AuditEntry): entry to undo, already checked against the
                three rules of the log
        Returns:
            int: id of the `reverted` entry that was written
        Raises:
            ConflictException: the store stopped looking the way the entry
                left it between the check and the write, or the plan has no
                room to bring a deactivated store back
            ForbiddenException: the subscription no longer allows the platform
        """
        if entry.action is AuditAction.DEACTIVATED:
            return self._revert_deactivation(organizer=organizer, company=company)

        return self._revert_field(organizer=organizer, company=company, entry=entry)

    def _revert_field(
        self, *, organizer: Organizer, company: Company, entry: AuditEntry
    ) -> int:
        """Put one edited field of a store back to what it was.

        Args:
            organizer (Organizer): organizer undoing the edit
            company (Company): store as it is stored
            entry (AuditEntry): `updated` entry being undone
        Returns:
            int: id of the `reverted` entry that was written
        Raises:
            ConflictException: the field no longer holds what the entry said
            ForbiddenException: the subscription no longer allows the platform
        """
        # Undoing an edit is editing the store: the same plan gate as PUT.
        subscription = self._subscriptions_service.get_subscription_by_organizer_id(
            organizer.id
        )
        if not subscription.can_use_platform():
            raise SubscriptionInactiveException(subscription.state())

        logger.info(
            "Reverting the %s of company %s.", entry.field, company.id
        )
        entry_id = self._repo.restore_field(
            company_id=company.id,
            field=entry.field,
            value=entry.old_value,
            expected=entry.new_value,
            # The reversal restates the field with the values swapped: it put
            # the old value back, so that is its new value.
            audit=AuditEntry.reverted(
                entity=AuditEntity.COMPANY,
                entity_id=company.id,
                user_id=organizer.user_id,
                field=entry.field,
                old_value=entry.new_value,
                new_value=entry.old_value,
            ),
        )

        if entry_id is None:
            # The guard in the statement refused it: somebody typed something
            # else into the same field between the check and this write.
            raise ConflictException(
                f"The {entry.field} of this store is no longer what it was when "
                f"this change was recorded, so undoing it would overwrite "
                f"somebody else's edit.",
                reason="state_changed",
                details={"field": entry.field, "expectedValue": entry.new_value},
            )

        return entry_id

    def _revert_deactivation(self, *, organizer: Organizer, company: Company) -> int:
        """Bring a deactivated store back, if the plan still has room.

        Reactivating takes a plan slot again, exactly like registering a
        store, so the same two rules apply — and the plan limit is the one
        thing about this undo that can fail for a reason the organizer cannot
        see on the screen they clicked. It answers 409 rather than the 403 the
        stores screen answers for the same limit: the request was not refused
        because the organizer may not undo this, it was refused because the
        state of the account cannot take the store back right now, and the
        message says which plan and how many stores.

        Args:
            organizer (Organizer): organizer undoing the deactivation
            company (Company): store as it is stored, still inactive
        Returns:
            int: id of the `reverted` entry that was written
        Raises:
            ConflictException: the plan has no room, or the store was
                activated again between the check and the write
            ForbiddenException: the subscription no longer allows the platform
        """
        subscription = self._subscriptions_service.get_subscription_by_organizer_id(
            organizer.id
        )

        if not subscription.can_use_platform():
            raise SubscriptionInactiveException(subscription.state())

        try:
            actives = self._validate_company_limit(
                organizer=organizer, subscription=subscription
            )
        except PlanLimitException as exc:
            raise ConflictException(
                f"{exc.error_message} The store stays deactivated.",
                reason="company_limit_reached",
                details={
                    "planName": subscription.plan.name,
                    "companyLimit": subscription.plan.company_limit,
                },
            ) from exc

        logger.info("Reverting the deactivation of company %s.", company.id)
        entry_id = self._repo.reactivate(
            company_id=company.id,
            audit=AuditEntry.reverted(
                entity=AuditEntity.COMPANY,
                entity_id=company.id,
                user_id=organizer.user_id,
            ),
        )

        if entry_id is None:
            raise ConflictException(
                "This store is active again, so there is no deactivation left "
                "to undo.",
                reason="state_changed",
            )

        self._settle_headquarters(organizer=organizer, company=company, actives=actives)

        return entry_id

    def _settle_headquarters(
        self, *, organizer: Organizer, company: Company, actives: int
    ) -> None:
        """Keep exactly one active headquarters after a store comes back.

        Args:
            organizer (Organizer): owner of the stores
            company (Company): store that was just activated, as it was read
                before the activation
            actives (int): how many stores were active before it came back
        """
        if actives == 0:
            # Only active company: it becomes the headquarters.
            self._repo.set_headquarters(company_id=company.id, is_headquarters=True)
            self._repo.clear_other_headquarters(
                organizer_id=organizer.id, company_id=company.id
            )
        elif company.is_headquarters and not company.active:
            # Another company is already the active headquarters: keep it.
            self._repo.set_headquarters(company_id=company.id, is_headquarters=False)

    @staticmethod
    def _diff(*, user: User, company: Company, before: dict) -> list[AuditEntry]:
        """Build one audit entry per audited field that really changed.

        Args:
            user (User): account that edited the store
            company (Company): store carrying the new values, with its id
            before (dict): audited fields as they read before the edit
        Returns:
            list[AuditEntry]: entries to log, empty when nothing changed
        """
        return [
            AuditEntry.updated(
                entity=AuditEntity.COMPANY,
                entity_id=company.id,
                user_id=user.id,
                field=field,
                old_value=before[field],
                new_value=company_audit_value(company, field),
            )
            for field in COMPANY_AUDITED_FIELDS
            if before[field] != company_audit_value(company, field)
        ]
