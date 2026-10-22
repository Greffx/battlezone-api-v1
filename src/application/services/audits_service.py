"""
@module: audit service class
"""

import logging
from typing import Optional

from application.domain.enums.audit_action import UNDOABLE_ACTIONS, AuditAction
from application.domain.enums.audit_entity import AuditEntity
from application.domain.models.audit import (
    UNDOABLE_COMPANY_FIELDS,
    AuditEntry,
    company_audit_value,
)
from application.domain.models.company import Company
from application.domain.models.organizer import Organizer
from application.services.companies_service import CompaniesService
from infrastructure.repositories.audit_repository import AuditRepository
from infrastructure.repositories.companies_repository import CompaniesRepository
from utils.exceptions.common_exceptions import (
    ConflictException,
    NotFoundException,
    ProcessingError,
)

logger = logging.getLogger(__name__)


class AuditsService:
    """Audit service class

    The log of what was done to a record, and the undo of the last of it.

    Reading it is the easy half. The hard half is `can_undo`, and it is
    answered here, on every read, for every line: the screen draws the undo
    arrow where this says it may and nowhere else, so the question the flag
    asks has to be exactly the question the undo asks. There is one function
    that answers both — `_refusal` — for that reason alone. A flag computed by
    one rule next to an endpoint that enforces another is how a product ends
    up with an arrow that always fails.

    Three rules decide it, in this order:

    * only the last entry of a record can be undone, because the entries of a
      record are a stack and undoing the middle of a stack means guessing what
      the entries above it meant;
    * only an edit or a deactivation can be undone — a creation has no inverse
      in a product that never deletes, and undoing an undo is a redo nobody
      asked for;
    * the record has to still look the way the entry left it. If somebody else
      renamed the store in the meantime, the undo refuses with 409 instead of
      quietly overwriting an edit it knows nothing about.

    Writing is somebody else's job: this service dispatches to the service
    that owns the record, because the rules of putting a store back — the plan
    limit, the single headquarters — belong to stores and not to a log.
    """

    def __init__(
        self,
        repo: Optional[AuditRepository] = None,
        companies_repo: Optional[CompaniesRepository] = None,
        companies_service: Optional[CompaniesService] = None,
    ):
        self._repo = repo or AuditRepository()
        self._companies_repo = companies_repo or CompaniesRepository()
        self._companies_service = companies_service or CompaniesService()

    def list_company_entries(
        self, organizer: Organizer, *, company_id: int
    ) -> list[AuditEntry]:
        """Read the history of one store of the logged-in organizer

        Args:
            organizer (Organizer): logged-in organizer
            company_id (int): store of the organizer
        Returns:
            list[AuditEntry]: entries, newest first, each saying whether it
                can be undone
        Raises:
            NotFoundException: the store does not exist or belongs to someone
                else
        """
        company = self._companies_service.require_own_company(
            organizer=organizer, company_id=company_id
        )
        entries = self._repo.list_by_entity(
            entity=AuditEntity.COMPANY, entity_id=company_id
        )

        return self._answer_undo(entries=entries, companies={company_id: company})

    def list_organizer_entries(self, organizer: Organizer) -> list[AuditEntry]:
        """Read the history of every store of the logged-in organizer

        Deactivated stores included, and on purpose: the entry an organizer
        most often comes looking for is the deactivation of the store that is
        no longer on the stores screen.

        The stores are read once, as a whole, rather than one per entry: the
        current state of each is what decides `can_undo`, and a log of fifty
        lines over three stores would otherwise be fifty reads.

        Args:
            organizer (Organizer): logged-in organizer
        Returns:
            list[AuditEntry]: entries of every store, newest first, each
                saying which store it belongs to and whether it can be undone
        """
        companies = {
            company.id: company
            for company in self._companies_repo.list_by_organizer(
                organizer_id=organizer.id
            )
        }
        entries = self._repo.list_companies_by_organizer(organizer_id=organizer.id)

        return self._answer_undo(entries=entries, companies=companies)

    def undo(self, organizer: Organizer, *, entry_id: int) -> AuditEntry:
        """Undo one logged change of a store of the logged-in organizer

        The three rules are checked again here, against the database, and not
        trusted from the `can_undo` the screen was drawn with: that flag was
        true at the moment of a read that already happened, and the whole
        point of the state check is the time between that read and this click.

        Nothing is deleted. The answer is the new `reverted` entry, which is
        now the last entry of the store.

        Args:
            organizer (Organizer): logged-in organizer
            entry_id (int): entry to undo
        Returns:
            AuditEntry: the `reverted` entry that was written
        Raises:
            NotFoundException: there is no such entry, it is about a kind of
                record this version cannot undo, or the store behind it
                belongs to someone else
            ConflictException: the entry is not the last one of the store, it
                is not an entry an undo can put back, the store no longer
                looks the way it left it, or the plan has no room to bring a
                deactivated store back
            ForbiddenException: the subscription no longer allows the platform
        """
        entry = self._repo.get_by_id(entry_id=entry_id)

        # An entry about something this version does not know how to undo
        # reads as missing rather than as refused: ownership of it cannot be
        # checked either, and an entity id is not the organizer's to probe.
        if entry is None or entry.entity != AuditEntity.COMPANY:
            raise NotFoundException("Audit entry not found.")

        company = self._companies_service.require_own_company(
            organizer=organizer, company_id=entry.entity_id
        )
        refusal = self._refusal(
            entry=entry,
            company=company,
            is_last=self._repo.get_last_entry_id(
                entity=AuditEntity.COMPANY, entity_id=entry.entity_id
            )
            == entry.id,
        )

        if refusal:
            raise refusal

        logger.info(
            "Undoing the audit entry %s of company %s.", entry.id, company.id
        )
        reverted_id = self._companies_service.revert_audit_entry(
            organizer=organizer, company=company, entry=entry
        )
        reverted = self._repo.get_by_id(entry_id=reverted_id)

        if reverted is None:
            raise ProcessingError(
                f"The audit entry {reverted_id} was written and could not be "
                f"read back."
            )

        return reverted

    def _answer_undo(
        self, *, entries: list[AuditEntry], companies: dict[int, Company]
    ) -> list[AuditEntry]:
        """Answer `can_undo` for every entry of a read.

        Args:
            entries (list[AuditEntry]): entries as the log answered them
            companies (dict[int, Company]): current state of the stores the
                entries are about, by id
        Returns:
            list[AuditEntry]: the same entries, with the flag filled in
        """
        # Which entry is the last one of each record, by id and not by the
        # order of the list: the order is a presentation choice, and this is a
        # rule.
        newest: dict[int, int] = {}

        for entry in entries:
            if entry.id > newest.get(entry.entity_id, 0):
                newest[entry.entity_id] = entry.id

        for entry in entries:
            entry.can_undo = (
                self._refusal(
                    entry=entry,
                    company=companies.get(entry.entity_id),
                    is_last=newest.get(entry.entity_id) == entry.id,
                )
                is None
            )

        return entries

    @staticmethod
    def _refusal(
        *, entry: AuditEntry, company: Optional[Company], is_last: bool
    ) -> Optional[ConflictException]:
        """Decide whether an entry can be undone, and why it cannot.

        The single answer behind both `can_undo` and the undo endpoint. It
        returns the refusal instead of raising it so that a read can ask the
        question without handling an exception per line.

        The plan limit of a reactivation is deliberately not asked here. It is
        a question about the subscription and not about this entry, it costs a
        read per store to answer, and the contract of `can_undo` is the two
        questions the log can answer on its own: is this the last entry, and
        does the record still look the way it left it. An undo that the plan
        has no room for is refused when it is clicked, with a message that
        names the plan.

        Args:
            entry (AuditEntry): entry being considered
            company (Optional[Company]): store as it is stored now, None when
                it could not be read
            is_last (bool): whether this is the last entry of the record
        Returns:
            Optional[ConflictException]: the refusal to raise, or None when
                the entry can be undone
        """
        if not is_last:
            return ConflictException(
                "Only the last change of a store can be undone, and this one "
                "is not it any more. Reload the history to see what was done "
                "after it.",
                reason="not_the_last_entry",
            )

        if company is None:
            return ConflictException(
                "The store this change belongs to could not be read, so there "
                "is nothing to put back.",
                reason="state_changed",
            )

        if entry.action not in UNDOABLE_ACTIONS:
            return ConflictException(
                f"A {entry.action.value} entry cannot be undone: this product "
                f"keeps every record, and an undo of an undo would only put "
                f"the change back.",
                reason="action_not_undoable",
            )

        if entry.action is AuditAction.DEACTIVATED:
            if company.active:
                return ConflictException(
                    "This store is active again, so there is no deactivation "
                    "left to undo.",
                    reason="state_changed",
                )

            return None

        if entry.field not in UNDOABLE_COMPANY_FIELDS:
            return ConflictException(
                f"The {entry.field} of a store is not put back by an undo. "
                f"Exactly one store of an organizer is the headquarters, and "
                f"restoring this one would leave none: promote the other store "
                f"again instead.",
                reason="field_not_undoable",
            )

        current = company_audit_value(company, entry.field)

        if current != entry.new_value:
            return ConflictException(
                f"The {entry.field} of this store no longer reads what this "
                f"change left, so undoing it would overwrite somebody else's "
                f"edit.",
                reason="state_changed",
                details={
                    "field": entry.field,
                    "currentValue": current,
                    "expectedValue": entry.new_value,
                },
            )

        return None
