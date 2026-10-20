"""
@module: account type enums
"""
from enum import StrEnum


class AccountType(StrEnum):
    """
    Enum for what a person signs up as

    The two are mutually exclusive: an account either plays or it hosts, and
    the choice made on the signup screen is what decides which profile the
    account is born with.
    """

    PLAYER = "player"
    ORGANIZER = "organizer"
