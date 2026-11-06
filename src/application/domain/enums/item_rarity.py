"""
@module: item rarity enums
"""
from enum import StrEnum


class ItemRarity(StrEnum):
    """
    Enum for the rarity of a customization item

    Mythic items are never sold: they are won by an achievement or an award.
    """

    COMMON = "common"
    RARE = "rare"
    EPIC = "epic"
    LEGENDARY = "legendary"
    MYTHIC = "mythic"
