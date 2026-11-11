"""
@module: refund_reason
"""

from enum import StrEnum


class RefundReason(StrEnum):
    """Why the back refunded the payment of a registration.

    Stored on the registration (`refund_reason`) and told to the player, in the bell and
    by email, together with the sentence for it (see RefundNoticesService).
    """

    LATE_PAYMENT = "late_payment"
    TOURNAMENT_FULL = "tournament_full"
    DUPLICATE_PAYMENT = "duplicate_payment"
    TOURNAMENT_CANCELLED = "tournament_cancelled"
    SEAT_TAKEN = "seat_taken"
    WRONG_AMOUNT = "wrong_amount"
    REGISTRATION_CLOSED = "registration_closed"
    PLAYER_CANCELLED = "player_cancelled"
    REMOVED_BY_ORGANIZER = "removed_by_organizer"
    # Refunded by the daily job: a seat given back whose refund never happened, and the row
    # does not say who gave it back.
    REGISTRATION_CANCELLED = "registration_cancelled"
