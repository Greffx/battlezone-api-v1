"""
@module: catalog collection enums
"""
from enum import StrEnum


class CatalogCollection(StrEnum):
    """
    Enum for the filter of the shop by kind of style
    """

    CARDGAME = "cardgame"
    REGULAR = "regular"
