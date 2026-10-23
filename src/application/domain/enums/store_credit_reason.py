"""
@module: store credit reason enums
"""
from enum import StrEnum


class StoreCreditReason(StrEnum):
    """
    Enum for why a store credit movement exists

    The values are stored as they read, in a VARCHAR(20) column, the same way
    TournamentStatus and PrizeKind are stored. The longest one,
    `tournament_cashback`, is 19 characters: anything longer than the column
    widens it in a migration instead of being abbreviated, which is the
    mistake `PrizeKind.STORE_CREDIT` still carries as the stored "credit".
    """

    # Written by the transaction that closes a tournament: part of the entry
    # fee handed back to everybody who played it.
    TOURNAMENT_CASHBACK = "tournament_cashback"
    # Also written by the close: a placement whose prize is credit at the
    # store rather than money or a product.
    TOURNAMENT_PRIZE = "tournament_prize"
    # Written by the transaction that starts a tournament: the entry fee
    # handed back to a player who paid and never sent the decklist.
    DECKLIST_REFUND = "decklist_refund"
    # Credit the organizer grants at the counter, for a reason only they know,
    # which is why the note that explains it is mandatory.
    MANUAL = "manual"
    # Credit being spent: the player takes a booster home and the balance goes
    # down. The only reason the counter uses on a normal day.
    REDEMPTION = "redemption"
    # A correction of a movement that should not have happened, in either
    # direction. Also noted, for the same reason a manual grant is.
    ADJUSTMENT = "adjustment"


# The reasons a request may carry. The three tournament ones are written by the
# start and the close of a tournament alone: accepting them from the counter
# would let an organizer mint cashback or a refund for a tournament that paid
# it already, and the statement of the player would then say a tournament
# credited them twice.
CLIENT_REASONS = frozenset(
    {
        StoreCreditReason.MANUAL,
        StoreCreditReason.REDEMPTION,
        StoreCreditReason.ADJUSTMENT,
    }
)

# The reasons that cannot be read without a sentence next to them. A
# redemption explains itself — the player walked out with something — but
# credit appearing or disappearing for no stated reason is exactly what nobody
# can audit a month later.
REASONS_REQUIRING_NOTE = frozenset(
    {StoreCreditReason.MANUAL, StoreCreditReason.ADJUSTMENT}
)
