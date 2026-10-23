"""
@module: registration status enums
"""
from enum import StrEnum


class RegistrationStatus(StrEnum):
    """
    Enum for the lifecycle of a registration in a tournament
    """

    CONFIRMED = "confirmed"
    WAITLISTED = "waitlisted"
    HELD = "held"
    CHECKED_IN = "checked_in"
    CANCELLED = "cancelled"
    # A seat taken by signing up for a paid tournament, kept while the player
    # pays: `held_until` is the deadline, as it is for a hold.
    AWAITING_PAYMENT = "awaiting_payment"
    # Paid, or free, in a tournament that demands a decklist the player has
    # not sent yet. The seat is kept until DECKLIST_LEAD before the start.
    REQUIRES_DECKLIST = "requires_decklist"
