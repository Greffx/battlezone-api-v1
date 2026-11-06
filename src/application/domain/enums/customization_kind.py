"""
@module: customization kind enums
"""
from enum import StrEnum


class CustomizationKind(StrEnum):
    """
    Enum for the slot of the profile a customization item goes into

    The banner of the card comes with the border and is not an item.
    """

    BACKGROUND = "background"
    BORDER = "border"
    FRAME = "frame"
    TITLE = "title"
    EMBLEM = "emblem"
