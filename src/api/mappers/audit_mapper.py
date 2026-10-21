"""
@module: audit mapper

Translates between the API contract (response DTOs) and the domain models.
Controllers stay limited to handling the request.
"""

from api.schemas.audit_response_schemas import (
    AuditEntryResponse,
    AuditEntryUndoneResponse,
    CompanyAuditEntryResponse,
)
from application.domain.models.audit import AuditEntry


def to_entry_response(entry: AuditEntry) -> AuditEntryResponse:
    """Map one entry of the history to the response DTO.

    `entity` and `entity_id` are left out: the screen asked for the history of
    one store and already knows which one, and the kind of record is an
    internal key of the log rather than something a client decides anything
    with.

    Args:
        entry (AuditEntry): entry as stored, with `can_undo` already answered
    Returns:
        AuditEntryResponse: entry as exposed by the API
    """
    return AuditEntryResponse(
        id=entry.id,
        action=entry.action,
        field=entry.field,
        old_value=entry.old_value,
        new_value=entry.new_value,
        user_name=entry.user_name,
        created_at=entry.created_at,
        can_undo=entry.can_undo,
    )


def to_company_entry_response(entry: AuditEntry) -> CompanyAuditEntryResponse:
    """Map one entry to the response DTO of the whole log of an organizer.

    `company_id` is `entity_id`: in this log the record is the store, and the
    client reads it as the id it uses everywhere else.

    Args:
        entry (AuditEntry): entry as stored, with the store named by the read
    Returns:
        CompanyAuditEntryResponse: entry with the store it belongs to
    """
    return CompanyAuditEntryResponse(
        id=entry.id,
        action=entry.action,
        field=entry.field,
        old_value=entry.old_value,
        new_value=entry.new_value,
        user_name=entry.user_name,
        created_at=entry.created_at,
        can_undo=entry.can_undo,
        company_id=entry.entity_id,
        company_name=entry.company_name,
    )


def to_undone_response(entry: AuditEntry) -> AuditEntryUndoneResponse:
    """Map the entry an undo wrote to the response DTO.

    Args:
        entry (AuditEntry): the `reverted` entry as stored
    Returns:
        AuditEntryUndoneResponse: the entry, wrapped as the contract answers it
    """
    return AuditEntryUndoneResponse(entry=to_entry_response(entry))
