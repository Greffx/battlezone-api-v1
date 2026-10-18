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
    # No publisher sanctions it, since it does not scale: 16 players need 15
    # rounds. It exists for the small weeknight group a store actually runs.
    ROUND_ROBIN = "round_robin"
