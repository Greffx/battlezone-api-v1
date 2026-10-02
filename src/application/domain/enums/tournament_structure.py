"""
@module: tournament structure enums
"""
from enum import StrEnum


class TournamentStructure(StrEnum):
    """
    Enum for how a tournament pairs its players
    """

    SWISS = "swiss"
    SWISS_TOP_CUT = "swiss_top_cut"
    SINGLE_ELIMINATION = "single_elimination"
