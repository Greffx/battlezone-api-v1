"""
@module: decklist section enums
"""
from enum import StrEnum


class DecklistSection(StrEnum):
    """
    Enum for the part of the deck a card is in
    """

    MAIN = "main"
    EXTRA = "extra"
    SIDE = "side"
