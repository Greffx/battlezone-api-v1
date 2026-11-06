"""
@module: item source enums
"""
from enum import StrEnum


class ItemSource(StrEnum):
    """
    Enum for how a player came to own a customization item
    """

    PURCHASE = "purchase"
    ACHIEVEMENT = "achievement"
    AWARD = "award"
