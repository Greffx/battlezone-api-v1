"""
@module: store credit domain
"""

from datetime import datetime
from typing import Optional

from pydantic import BaseModel

from application.domain.enums.store_credit_reason import StoreCreditReason
from application.domain.models.company import Company


class StoreCreditEntry(BaseModel):
    """One movement of the store credit a player holds at one store.

    This is the whole of the feature: there is no balance anywhere, only these
    rows, and the balance is their sum. `amount_cents` is signed — positive
    grants credit, negative consumes it — so the sum needs no knowledge of
    what each reason means.

    The key is (company_id, player_id) and never the organizer: the credit is
    spent over one counter, so a chain of three shops keeps three balances.

    `created_by` is null for the movements the closing of a tournament writes
    by itself, and `tournament_id` is null for the ones keyed in at the
    counter. Both being null at once is impossible in practice and still not
    forbidden here: the shape of a movement is a database constraint's job,
    and what this model owes the reader is the honest optionality.

    `tournament_name` and `created_by_name` are read along by the statement
    queries and are not part of the movement: nothing writes them back. They
    exist so a statement reads "cashback do Cup do Bairro" instead of an id.
    """

    id: Optional[int] = None
    company_id: int
    player_id: int
    amount_cents: int
    reason: StoreCreditReason
    note: Optional[str] = None
    created_by: Optional[int] = None
    tournament_id: Optional[int] = None
    created_at: Optional[datetime] = None
    # Resolved by the read, never stored. None when the movement has no
    # tournament behind it, and when the join finds nothing.
    tournament_name: Optional[str] = None
    # Resolved by the read as well. None for the movements nobody keyed in.
    created_by_name: Optional[str] = None
    # Whether the counter can take this movement back, answered by the
    # service on every read and never stored. It is a question about the
    # present — is this still the newest movement of the pair — and the answer
    # changes without this row changing at all, which is exactly why it is not
    # a column.
    can_undo: bool = False


class StoreCreditBalance(BaseModel):
    """What a player has to spend at one store, with the store itself.

    The company travels whole rather than as a name, because the screen that
    lists these is a wallet: the player taps a store to see where it is and
    how to get there, and the address is already in the row the balance was
    summed from.
    """

    company: Company
    balance_cents: int
    # Whether the store has a picture on disk. It is answered here instead of
    # being guessed by the client from a 404 on the image route, which would
    # be one failed request per store on every wallet screen.
    has_image: bool = False


class PlayerStoreCredit(BaseModel):
    """What one player has to spend at the store the organizer is looking at.

    The mirror of StoreCreditBalance, from behind the counter: the store is
    the one thing the organizer already knows, and the player is what they
    typed a name to find.
    """

    player_id: int
    player_name: str
    balance_cents: int
