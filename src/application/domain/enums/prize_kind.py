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
    # Credit to spend at the store that runs the tournament. It is paid in the
    # same cents as MONEY, so it carries amount_cents and never a description.
    #
    # The stored value is "credit" and not "store_credit" because
    # tournament_prize.kind is VARCHAR(10): Postgres refuses a longer value on
    # insert, and widening the column would take a migration of its own.
    STORE_CREDIT = "credit"
