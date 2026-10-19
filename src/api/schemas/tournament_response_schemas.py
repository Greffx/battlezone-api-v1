"""
@module: tournament response schemas
"""

from datetime import datetime
from typing import Optional

from api.schemas.common_schemas import ApiModel
from api.schemas.company_response_schemas import AddressResponse


class TournamentPrizeResponse(ApiModel):
    """One prize of the tournament, as the API hands it out.

    The kind says which field to read: money fills amountCents, a product
    fills description, and the other one comes back null.
    """

    placement: int
    kind: str
    amount_cents: Optional[int] = None
    description: Optional[str] = None


class RankingPointsResponse(ApiModel):
    """What one placement of the tournament is worth in the ranking."""

    placement: int
    points: int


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
    # First place first. Empty when the tournament hands out nothing.
    prizes: list[TournamentPrizeResponse] = []
    requires_decklist: bool
    allows_waitlist: bool
    starts_at: datetime
    ends_at: datetime
    registration_closes_at: datetime
    # Derived from the clock: see Tournament.effective_status. A published
    # tournament reads `closed`, `in_progress` and `finished` as its dates go
    # by, with nobody writing anything.
    status: str
    # What the column really holds, which is only ever a decision somebody
    # made: `draft`, `open`, `cancelled`, and `finished` once the standings
    # were typed in. The pair is what tells a tournament whose end date has
    # passed from one that was closed and paid, which `status` alone cannot:
    # both read `finished`. The screen needs it to offer closing the
    # tournament exactly where the API would accept it.
    stored_status: str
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
    # Quantos esperam na fila: quem entrar agora fica uma posicao depois.
    waitlisted_count: int = 0
    entry_fee: int
    # First place first, and empty when the tournament hands out nothing.
    # Also empty on the listing, which does not load the prizes to keep its
    # query cheap: the detail of one tournament is where they are read from.
    prizes: list[TournamentPrizeResponse] = []
    requires_decklist: bool
    allows_waitlist: bool
    starts_at: datetime
    ends_at: datetime
    registration_closes_at: datetime
    # What each placement of this tournament is worth in the ranking, first
    # place first. Derived from the category and not stored, so it costs no
    # query and rides along with the listing too: it is what tells a player
    # how much playing this one is worth before they sign up.
    ranking_points: list[RankingPointsResponse] = []
    # Quantos jogadores o torneio precisa para pontuar; zero quando a
    # categoria nao tem piso. Derivado, nunca gravado.
    min_players_to_score: int = 0
    store: TournamentStoreResponse
    # Kilometres from the position the player searched with, already rounded.
    # None when the search carried no position, and when the store has no
    # coordinates on file. The coordinates themselves never leave the server:
    # the client is told how far, not where.
    distance_km: Optional[float] = None
