"""
@module: card game enums
"""
from enum import StrEnum


class CardGame(StrEnum):
    """
    Enum for the card games a tournament can be played on
    """

    POKEMON = "pokemon"
    YUGIOH = "yugioh"
    MAGIC = "magic"
    ONE_PIECE = "one_piece"
    RIFTBOUND = "riftbound"
    LORCANA = "lorcana"
    DIGIMON = "digimon"
