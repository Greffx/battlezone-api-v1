"""
@module: tournament response schemas
"""

from datetime import datetime
from typing import Optional

from api.schemas.common_schemas import ApiModel
from api.schemas.company_response_schemas import AddressResponse


class TournamentPrizeResponse(ApiModel):
    """One prize of the tournament, as the API hands it out.

    The kind says which field to read: the kinds paid in cents, `money` and
    the store `credit`, fill amountCents, `product` fills description, and the
    other one comes back null.
    """

    placement: int
    kind: str
    amount_cents: Optional[int] = None
    description: Optional[str] = None


class RankingPointsResponse(ApiModel):
    """What one placement of the tournament is worth, in both economies.

    `coins` is the whole award of the place, the participation included and
    not only the podium bonus, because that is the number the player banks.

    Neither number is a promise: below `minPlayersToScore` the tournament pays
    nothing at all, points and coins alike.
    """

    placement: int
    points: int
    coins: int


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
    card_format: str
    # True once the tournament left the draft and a decklist was sent: the card
    # format is then locked. The game, the fee and the decklist requirement
    # lock on publishing, whatever this says.
    card_format_locked: bool
    rounds: Optional[int] = None
    top_cut: Optional[int] = None
    max_players: int
    occupied_seats: int
    entry_fee: int
    # Store credit the organizer advertises back to the player, in cents.
    cashback: int
    # First place first. Empty when the tournament hands out nothing.
    prizes: list[TournamentPrizeResponse] = []
    requires_decklist: bool
    allows_waitlist: bool
    starts_at: datetime
    ends_at: datetime
    registration_closes_at: datetime
    # Where the clock still has a say: see Tournament.effective_status. A
    # published tournament reads `closed` once its sign-up deadline goes by,
    # with nobody writing anything. `in_progress` and `finished` are not
    # derived — they are the organizer having started and closed it.
    status: str
    # What the column really holds: `draft`, `open`, `in_progress` once
    # somebody started it, `cancelled`, and `finished` once the standings were
    # typed in. The pair is what tells a tournament whose sign-ups merely
    # stopped from one that was started, which the screen needs to offer the
    # start and the close exactly where the API would accept them.
    stored_status: str
    created_at: Optional[datetime] = None


class TournamentStoreResponse(ApiModel):
    """Store hosting the tournament, as players see it."""

    # The id is here for the store picture: a tournament with no art of its own
    # falls back to the picture of the store that hosts it, and the image route
    # is addressed by company. Nothing private rides along, and that route is
    # public anyway, so exposing the id costs nothing.
    id: int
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
    card_format: str
    rounds: Optional[int] = None
    top_cut: Optional[int] = None
    max_players: int
    occupied_seats: int
    # Quantos esperam na fila: quem entrar agora fica uma posicao depois.
    waitlisted_count: int = 0
    entry_fee: int
    # Platform share on top of the entry fee, in cents, and the sum the player
    # pays. Computed on every read, never stored: see service_fee.
    service_fee: int
    total_due: int
    # Store credit the organizer advertises back to the player, in cents.
    cashback: int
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
    # Coins everybody who played earns, whatever they placed. The table above
    # only has rows for the five places the ranking rewards, so without this
    # number the screen would tell a sixth place they get nothing, which is
    # the opposite of what the currency is for. Derived from the category,
    # never stored, and withheld below min_players_to_score like the points.
    participation_coins: int = 0
    store: TournamentStoreResponse
    # Kilometres from the position the player searched with, already rounded.
    # None when the search carried no position, and when the store has no
    # coordinates on file. The coordinates themselves never leave the server:
    # the client is told how far, not where.
    distance_km: Optional[float] = None
