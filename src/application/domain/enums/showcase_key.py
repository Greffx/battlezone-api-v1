"""
@module: showcase key enums
"""
from enum import StrEnum


class ShowcaseKey(StrEnum):
    """
    Enum for the sections of the public profile the player orders and hides
    """

    EMBLEMS = "emblems"
    STATS = "stats"
    DECKLIST = "decklist"
    RESULTS = "results"
