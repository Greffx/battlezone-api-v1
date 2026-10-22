"""
@module: store credit mapper

Translates between the API contract (request and response DTOs) and the
domain models. Controllers stay limited to handling the request.
"""

from api.mappers.company_mapper import to_address_response
from api.schemas.store_credit_response_schemas import (
    OrganizerStoreCreditEntryResponse,
    PlayerStoreCreditResponse,
    StoreCreditBalanceResponse,
    StoreCreditEntryCreatedResponse,
    StoreCreditEntryResponse,
)
from application.domain.models.store_credit import (
    PlayerStoreCredit,
    StoreCreditBalance,
    StoreCreditEntry,
)


def to_balance_response(balance: StoreCreditBalance) -> StoreCreditBalanceResponse:
    """Map a balance of the player to the response DTO.

    Args:
        balance (StoreCreditBalance): balance with the store behind it
    Returns:
        StoreCreditBalanceResponse: balance as exposed by the API
    """
    return StoreCreditBalanceResponse(
        company_id=balance.company.id,
        company_name=balance.company.name,
        balance_cents=balance.balance_cents,
        address=to_address_response(balance.company.address),
        has_image=balance.has_image,
    )


def to_entry_response(entry: StoreCreditEntry) -> StoreCreditEntryResponse:
    """Map a movement to the response DTO the player reads.

    `created_by` is left out on purpose, id and name alike: who keyed a
    movement in is of no use to the player and is somebody else's name.

    Args:
        entry (StoreCreditEntry): movement as stored
    Returns:
        StoreCreditEntryResponse: movement as exposed to the player
    """
    return StoreCreditEntryResponse(
        id=entry.id,
        amount_cents=entry.amount_cents,
        reason=entry.reason,
        note=entry.note,
        created_at=entry.created_at,
        tournament_id=entry.tournament_id,
        tournament_name=entry.tournament_name,
    )


def to_organizer_entry_response(
    entry: StoreCreditEntry,
) -> OrganizerStoreCreditEntryResponse:
    """Map a movement to the response DTO the organizer reads.

    Args:
        entry (StoreCreditEntry): movement as stored, with `can_undo` already
            answered by the service
    Returns:
        OrganizerStoreCreditEntryResponse: movement with who keyed it in and
            whether it can still be taken back
    """
    return OrganizerStoreCreditEntryResponse(
        id=entry.id,
        amount_cents=entry.amount_cents,
        reason=entry.reason,
        note=entry.note,
        created_at=entry.created_at,
        tournament_id=entry.tournament_id,
        tournament_name=entry.tournament_name,
        created_by_name=entry.created_by_name,
        can_undo=entry.can_undo,
    )


def to_player_credit_response(
    credit: PlayerStoreCredit,
) -> PlayerStoreCreditResponse:
    """Map the balance of one customer of a store to the response DTO.

    Args:
        credit (PlayerStoreCredit): balance of a player at the store
    Returns:
        PlayerStoreCreditResponse: balance as exposed to the organizer
    """
    return PlayerStoreCreditResponse(
        player_id=credit.player_id,
        player_name=credit.player_name,
        balance_cents=credit.balance_cents,
    )


def to_entry_created_response(
    entry: StoreCreditEntry, balance_cents: int
) -> StoreCreditEntryCreatedResponse:
    """Map a movement just keyed in, with the balance it leaves behind.

    Args:
        entry (StoreCreditEntry): movement as stored
        balance_cents (int): balance of the player after it
    Returns:
        StoreCreditEntryCreatedResponse: movement and balance
    """
    return StoreCreditEntryCreatedResponse(
        entry=to_organizer_entry_response(entry),
        balance_cents=balance_cents,
    )
