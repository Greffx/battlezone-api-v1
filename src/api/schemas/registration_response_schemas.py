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
    # Where this player finished, 1 to 5, once the tournament was closed.
    # Null for everybody who did not score, and for every registration of a
    # tournament that has not been closed yet.
    placement: Optional[int] = None
    registered_at: Optional[datetime] = None
    held_until: Optional[datetime] = None


class RegistrationTournamentResponse(ApiModel):
    """The tournament of a registration, as a row of "my registrations" shows it."""

    id: int
    name: str
    game: str
    category: str
    entry_fee: int
    starts_at: datetime
    ends_at: datetime
    store_name: str
    store_city: str


class PlayerRegistrationResponse(RegistrationResponse):
    """One registration of the logged-in player, with the tournament behind it."""

    tournament: RegistrationTournamentResponse


class PlayerRegistrationListResponse(ApiModel):
    """Every registration of the logged-in player, latest first."""

    items: list[PlayerRegistrationResponse]
