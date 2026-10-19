"""
@module: tournament status enums
"""
from enum import StrEnum


class TournamentStatus(StrEnum):
    """
    Enum for the tournament lifecycle
    """

    DRAFT = "draft"
    OPEN = "open"
    CLOSED = "closed"
    IN_PROGRESS = "in_progress"
    FINISHED = "finished"
    CANCELLED = "cancelled"
