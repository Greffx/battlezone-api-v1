"""
@module: roles enums
"""
from enum import StrEnum


class SubscriptionStatus(StrEnum):
    """
    Enum for subscriptions.json status
    """

    TRIAL = "trial"
    ACTIVE = "active"
    EXPIRED = "expired"
    CANCELLED = "cancelled"
    PENDING = "pending"
