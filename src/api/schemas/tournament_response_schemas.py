"""
@module: tournament response schemas
"""

from datetime import datetime
from typing import Optional

from api.schemas.common_schemas import ApiModel
from api.schemas.company_response_schemas import AddressResponse


class TournamentResponse(ApiModel):
    """Tournament as the organizer manages it, in any status."""

    id: int
    company_id: int
    company_name: str
    name: str
    description: Optional[str] = None
    game: str
    category: str
    structure: str
    rounds: Optional[int] = None
    top_cut: Optional[int] = None
    max_players: int
    occupied_seats: int
    entry_fee: int
    requires_decklist: bool
    allows_waitlist: bool
    starts_at: datetime
    ends_at: datetime
    registration_closes_at: datetime
    status: str
    created_at: Optional[datetime] = None


class TournamentStoreResponse(ApiModel):
    """Store hosting the tournament, as players see it."""

    name: str
    address: AddressResponse


class TournamentPublicResponse(ApiModel):
    """Tournament as players see it before signing up. No internal fields."""

    id: int
    name: str
    description: Optional[str] = None
    game: str
    category: str
    structure: str
    rounds: Optional[int] = None
    top_cut: Optional[int] = None
    max_players: int
    occupied_seats: int
    entry_fee: int
    requires_decklist: bool
    allows_waitlist: bool
    starts_at: datetime
    ends_at: datetime
    registration_closes_at: datetime
    store: TournamentStoreResponse
    # Kilometres from the position the player searched with, already rounded.
    # None when the search carried no position, and when the store has no
    # coordinates on file. The coordinates themselves never leave the server:
    # the client is told how far, not where.
    distance_km: Optional[float] = None
