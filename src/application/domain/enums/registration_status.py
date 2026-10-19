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
