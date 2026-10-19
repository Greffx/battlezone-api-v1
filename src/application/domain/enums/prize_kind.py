"""
@module: prize kind enums
"""
from enum import StrEnum


class PrizeKind(StrEnum):
    """
    Enum for what a tournament prize is made of
    """

    MONEY = "money"
    PRODUCT = "product"
