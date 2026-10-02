"""
@module: tournament category enums
"""
from enum import StrEnum


class TournamentCategory(StrEnum):
    """
    Enum for the tournament categories shown as "type" on the screens
    """

    CASUAL = "casual"
    CUP = "cup"
    LEAGUE = "league"
    PRE_RELEASE = "pre_release"
    REGIONAL = "regional"
