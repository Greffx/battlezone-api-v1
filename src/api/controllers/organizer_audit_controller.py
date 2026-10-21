"""
@module: organizer_audit_controller
"""

from fastapi import APIRouter, Depends

from api.mappers import audit_mapper
from api.schemas.audit_response_schemas import (
    AuditEntryUndoneResponse,
    CompanyAuditEntryResponse,
)
from api.validation.organizer_auth import get_current_organizer
from application.domain.models.organizer import Organizer
from application.services.audits_service import AuditsService

organizer_audit_controller = APIRouter(
    prefix="/organizers/me/audit",
    tags=["organizer audit"],
    dependencies=[Depends(get_current_organizer)],
)


@organizer_audit_controller.get("", response_model=list[CompanyAuditEntryResponse])
def get_audit(
    organizer: Organizer = Depends(get_current_organizer),
) -> list[CompanyAuditEntryResponse]:
    """Read everything that was done to the stores of the logged-in organizer

    Newest first, across every store, the deactivated ones included: the
    deactivation of a store that is no longer on the stores screen is exactly
    the entry an organizer comes looking for.

    Each line names its store and says whether it can be undone, so the screen
    draws the undo arrow without working the rule out for itself.

    Args:
        organizer (Organizer): logged-in organizer, resolved by the guard
    Returns:
        list[CompanyAuditEntryResponse]: entries, newest first
    """
    service = AuditsService()

    return [
        audit_mapper.to_company_entry_response(entry)
        for entry in service.list_organizer_entries(organizer)
    ]


@organizer_audit_controller.post(
    "/{entry_id}/undo", response_model=AuditEntryUndoneResponse
)
def post_audit_undo(
    entry_id: int,
    organizer: Organizer = Depends(get_current_organizer),
) -> AuditEntryUndoneResponse:
    """Undo one logged change of a store of the logged-in organizer

    Only the last entry of a store can be undone, and only while the store
    still looks the way that entry left it: an undo that would overwrite
    somebody else's edit is refused instead of applied.

    Nothing is deleted. The answer is the new `reverted` entry, which is now
    the last entry of that store.

    Args:
        entry_id (int): entry to undo
        organizer (Organizer): logged-in organizer, resolved by the guard
    Returns:
        AuditEntryUndoneResponse: the entry the undo wrote
    Raises:
        NotFoundException: 404 when there is no such entry, or the store
            behind it belongs to another organizer
        ConflictException: 409 when the entry is not the last one of the
            store, when it is not an entry an undo can put back, when the
            store no longer looks the way it left it, or when the plan has no
            room to bring a deactivated store back
        ForbiddenException: 403 when the subscription no longer allows the
            platform
    """
    service = AuditsService()

    return audit_mapper.to_undone_response(service.undo(organizer, entry_id=entry_id))
