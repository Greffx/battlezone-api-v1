"""
@module: card format enums
"""
from enum import StrEnum


class CardFormat(StrEnum):
    """
    Enum for the format of cards a tournament is played in

    The value carries its game as a prefix, so a format is never taken for
    another game's. Which formats each game has lives in `deck_rules`.
    """

    POKEMON_STANDARD = "pokemon_standard"
    POKEMON_EXPANDED = "pokemon_expanded"
    MAGIC_STANDARD = "magic_standard"
    MAGIC_PIONEER = "magic_pioneer"
    MAGIC_MODERN = "magic_modern"
    MAGIC_LEGACY = "magic_legacy"
    MAGIC_COMMANDER = "magic_commander"
    YUGIOH_ADVANCED = "yugioh_advanced"
    LORCANA_CORE = "lorcana_core"
    ONE_PIECE_STANDARD = "one_piece_standard"
    RIFTBOUND_STANDARD = "riftbound_standard"
    DIGIMON_STANDARD = "digimon_standard"
