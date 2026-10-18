"""
@module: registration response schemas
"""

from datetime import datetime
from typing import Optional

from api.schemas.common_schemas import ApiModel


class RegistrationResponse(ApiModel):
    """Registration as the player sees their own."""

    id: int
    tournament_id: int
    player_id: int
    status: str
    registered_at: Optional[datetime] = None
    held_until: Optional[datetime] = None


class TournamentRegistrationResponse(ApiModel):
    """Registration as the organizer reads it, with the player behind it."""

    id: int
    player_id: int
    player_name: Optional[str] = None
    player_email: Optional[str] = None
    player_phone: Optional[str] = None
    status: str
    registered_at: Optional[datetime] = None
    held_until: Optional[datetime] = None
