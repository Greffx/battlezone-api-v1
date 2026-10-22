"""
@module: store credit response schemas
"""

from datetime import datetime
from typing import Optional

from api.schemas.common_schemas import ApiModel
from api.schemas.company_response_schemas import AddressResponse
from application.domain.enums.store_credit_reason import StoreCreditReason


class StoreCreditBalanceResponse(ApiModel):
    """What the logged-in player has to spend at one store.

    The address rides along because this is a wallet: the player taps a store
    to find out where to go and spend it, and the balance was summed from a
    row that already carried the address.
    """

    company_id: int
    company_name: str
    balance_cents: int
    address: AddressResponse
    # Whether `GET /companies/{companyId}/image` will answer a picture. Said
    # here so the wallet is not drawn out of one failed request per store.
    has_image: bool


class StoreCreditEntryResponse(ApiModel):
    """One movement of the credit of a player at one store.

    `amountCents` is signed: positive granted credit, negative consumed it.
    `tournamentId` and `tournamentName` are filled for the movements written
    by the closing of a tournament and null for the ones keyed in at the
    counter; `createdByName` is the other way round, and is only answered to
    the organizer — the player has no business knowing which employee keyed
    their credit in.
    """

    id: int
    amount_cents: int
    reason: StoreCreditReason
    note: Optional[str] = None
    created_at: datetime
    tournament_id: Optional[int] = None
    tournament_name: Optional[str] = None


class OrganizerStoreCreditEntryResponse(StoreCreditEntryResponse):
    """The same movement as read from behind the counter.

    It adds the two things the organizer asks that the player does not: who
    keyed this in — null for the movements nobody keyed in, which are the ones
    a closing tournament wrote by itself — and whether it can still be taken
    back.
    """

    created_by_name: Optional[str] = None
    # Whether `POST .../entries/{entryId}/undo` will accept this movement:
    # true only for the newest movement of this player at this store, and only
    # when the counter is the one who wrote it. Answered by the server so the
    # screen draws the undo arrow where the rule allows it instead of working
    # the rule out again from the order of the list.
    can_undo: bool = False


class PlayerStoreCreditResponse(ApiModel):
    """What one player has to spend at the store the organizer is looking at."""

    player_id: int
    player_name: str
    balance_cents: int


class StoreCreditEntryCreatedResponse(ApiModel):
    """The movement that was just keyed in, and what it left behind.

    The balance travels with it so the counter does not have to read it again
    to redraw the screen, and so the two numbers it shows cannot come from two
    different instants.
    """

    entry: OrganizerStoreCreditEntryResponse
    balance_cents: int
