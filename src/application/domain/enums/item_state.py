"""
@module: item state enums
"""
from enum import StrEnum


class ItemState(StrEnum):
    """
    Enum for what a customization item is to the player who looks at the shop
    """

    EQUIPPED = "equipped"
    OWNED = "owned"
    BUY = "buy"
    SHORT = "short"
    LOCKED = "locked"
