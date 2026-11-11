"""
@module: tournament day domain
"""

from datetime import datetime

from pydantic import BaseModel


class TournamentDay(BaseModel):
    """When one tournament of a batch happens: the three dates of its day."""

    starts_at: datetime
    ends_at: datetime
    registration_closes_at: datetime
