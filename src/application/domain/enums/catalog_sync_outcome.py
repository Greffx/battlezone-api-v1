"""
@module: catalog sync outcome enums
"""
from enum import StrEnum


class CatalogSyncOutcome(StrEnum):
    """What a run of the catalog job came to for a game."""

    SYNCED = "synced"
    UP_TO_DATE = "up_to_date"
    BUSY = "busy"
    FAILED = "failed"
