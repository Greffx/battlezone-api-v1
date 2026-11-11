"""
@module: notification type enums
"""
from enum import StrEnum


class NotificationType(StrEnum):
    """
    Enum for what the bell is telling the user about
    """

    WAITLIST_SEAT_OPEN = "waitlist_seat_open"
    WAITLIST_OFFER_EXPIRED = "waitlist_offer_expired"
    REGISTRATION_CONFIRMED = "registration_confirmed"
    TOURNAMENT_CANCELLED = "tournament_cancelled"
    PAYMENT_REFUNDED = "payment_refunded"
    COSMETIC_UNLOCKED = "cosmetic_unlocked"
    COSMETIC_AWARDED = "cosmetic_awarded"
    PAYMENT_CONNECTION_LOST = "payment_connection_lost"
