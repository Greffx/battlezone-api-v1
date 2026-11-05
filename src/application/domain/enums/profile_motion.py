"""
@module: profile motion enums
"""
from enum import StrEnum


class ProfileMotion(StrEnum):
    """
    Enum for how much the cosmetics of a profile move
    """

    LIVE = "live"
    CALM = "calm"
    STILL = "still"
