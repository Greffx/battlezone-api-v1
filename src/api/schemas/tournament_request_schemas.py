"""
@module: tournament request schemas
"""

from datetime import datetime
from typing import Annotated, Optional

from pydantic import Field, field_validator, model_validator

from api.schemas.common_schemas import PUBLIC_NAME, PUBLIC_TEXT, ApiModel
from application.domain.enums.card_format import CardFormat
from application.domain.enums.card_game import CardGame
from application.domain.enums.prize_kind import PrizeKind
from application.domain.enums.tournament_category import TournamentCategory
from application.domain.enums.tournament_structure import TournamentStructure
from application.domain.models.ranking_points import MAX_PLACEMENT
from utils.datetime_utils import APP_TIMEZONE

# The description of a tournament: a paragraph or two. The column is TEXT, the limit is only here.
MAX_DESCRIPTION_LENGTH = 1000
Description = Annotated[str, Field(max_length=MAX_DESCRIPTION_LENGTH), PUBLIC_TEXT]
DATE_FIELDS = ("starts_at", "ends_at", "registration_closes_at")

MIN_BATCH_DAYS = 2
MAX_BATCH_DAYS = 15
# The column holds 255 and the service appends " – DD/MM", eight characters.
MAX_BATCH_NAME_LENGTH = 247

# A city is a short drive across, so this covers a player willing to travel
# without having to say so.
DEFAULT_RADIUS_KM = 50.0
# Far enough to cover a state, and short of asking for the whole country: past
# this the answer stops being "near me" and turns into the full listing with a
# sort nobody reads to the end.
MAX_RADIUS_KM = 500.0


def _to_local_naive(value: Optional[datetime]) -> Optional[datetime]:
    """Move the date to the platform timezone and drop the zone.

    The columns are TIMESTAMP without a zone, so a client that sends an offset
    has to be converted before the zone is dropped. Converting to the timezone
    of the machine instead would put a container on UTC three hours ahead of
    the store that typed the time.

    Args:
        value (Optional[datetime]): date as the client sent it
    Returns:
        Optional[datetime]: same instant in the platform timezone, naive
    """
    if value is None or value.tzinfo is None:
        return value

    return value.astimezone(APP_TIMEZONE).replace(tzinfo=None)


class TournamentSearchRequest(ApiModel):
    """Query string of the public listing: what to look for and from where.

    Every filter travels in one model because that is the only shape FastAPI
    reads a Pydantic model out of a query string in: the model has to be the
    single query parameter of the handler. It also gives the pair of
    coordinates somewhere to be checked together.

    Sending no position is the normal case, and then the listing answers
    soonest first, exactly as it always has.
    """

    game: Optional[CardGame] = None
    city: Optional[str] = Field(default=None, min_length=2, max_length=120)
    latitude: Optional[float] = Field(default=None, ge=-90, le=90)
    longitude: Optional[float] = Field(default=None, ge=-180, le=180)
    radius_km: float = Field(default=DEFAULT_RADIUS_KM, gt=0, le=MAX_RADIUS_KM)
    page: int = Field(default=1, ge=1)
    page_size: int = Field(default=20, ge=1, le=100)

    @model_validator(mode="after")
    def coordinates_travel_together(self) -> "TournamentSearchRequest":
        """Refuse half a position.

        A lone coordinate is a client bug, and serving it by quietly dropping
        the one that arrived would hand back the plain listing as if it had
        been sorted by distance.

        Returns:
            TournamentSearchRequest: the search itself, unchanged
        Raises:
            ValueError: only one of the two coordinates was sent
        """
        if (self.latitude is None) != (self.longitude is None):
            raise ValueError("latitude and longitude must be sent together.")

        return self

    def has_position(self) -> bool:
        """Whether the search carries a position to measure distances from.

        Returns:
            bool: True when both coordinates were sent
        """
        return self.latitude is not None and self.longitude is not None


class TournamentPrizeRequest(ApiModel):
    """One prize of the tournament: what a placement takes home.

    Only the shape is checked here. Which field goes with which kind, the
    range of the placement and the repeated placements are rules of the
    tournament, so the service checks them and answers 400 with the message
    that names the offending placement, instead of the 422 a field constraint
    would produce.
    """

    placement: int
    kind: PrizeKind
    # Money in cents, the same unit as the entry fee.
    amount_cents: Optional[int] = None
    description: Optional[Annotated[str, Field(max_length=255), PUBLIC_TEXT]] = None


class RegistrationPlacementRequest(ApiModel):
    """One line of the final standings: a registration and where it finished.

    The player is named by their registration and not by their id, because the
    organizer is reading the list of who signed up for this tournament, and a
    player with no registration in it has no placement to be given.

    Only the shape is checked here. Belonging to the tournament, being an
    active registration, the range of the placement and the repeats are rules
    of the tournament, so the service answers them with the message that names
    what is wrong instead of the 422 of a field constraint.
    """

    registration_id: int = Field(gt=0)
    placement: int


class TournamentFinishRequest(ApiModel):
    """Body used to close a tournament: the final standings, top five.

    The list may be shorter than five, for a tournament with fewer players
    than that, and it may be left out altogether, which closes the tournament
    without scoring anybody.
    """

    placements: list[RegistrationPlacementRequest] = []


class TournamentDayRequest(ApiModel):
    """When one tournament happens: the three dates of a day."""

    starts_at: datetime
    ends_at: datetime
    registration_closes_at: datetime

    @field_validator(*DATE_FIELDS)
    @classmethod
    def local_naive_dates(cls, value: datetime) -> datetime:
        """Keep every date comparable with the stored ones."""
        return _to_local_naive(value)


class TournamentTermsRequest(ApiModel):
    """Everything a tournament is made of except its dates.

    What a single creation and a batch of days have in common: every day of a
    batch is a tournament with these same terms.
    """

    company_id: int = Field(gt=0)
    name: Annotated[str, PUBLIC_NAME] = Field(min_length=3, max_length=255)
    description: Optional[Description] = None
    game: CardGame
    category: TournamentCategory
    structure: TournamentStructure
    # Whether it belongs to the game is a rule of the stored game: see the service.
    card_format: CardFormat
    rounds: Optional[int] = Field(default=None, gt=0, le=20)
    top_cut: Optional[int] = Field(default=None, gt=0)
    max_players: int = Field(ge=2, le=1024)
    entry_fee: int = Field(default=0, ge=0)
    # Store credit advertised back to the player, in cents. Zero means the
    # tournament gives nothing back, which is why it is not optional here.
    cashback: int = Field(default=0, ge=0)
    # What the top placements take home, in any order. A placement with no
    # prize is simply not in the list, and no list at all means no prizes.
    # Only the placements 1 to 5 exist; a longer list is refused before any of its texts is read.
    prizes: Optional[list[TournamentPrizeRequest]] = Field(default=None, max_length=MAX_PLACEMENT)
    requires_decklist: bool = False
    allows_waitlist: bool = False


# Pydantic takes the fields of the last base first: this order keeps the dates
# after the terms, as the body and its 422 always listed them.
class TournamentRequest(TournamentDayRequest, TournamentTermsRequest):
    """Body used to create a tournament. It starts as a draft."""


class TournamentBatchRequest(TournamentTermsRequest):
    """Body used to create the same tournament on several days, all or none.

    One day alone has a route of its own, which is why the list starts at two.
    The name leaves eight characters free for the date the service appends.
    """

    name: str = Field(min_length=3, max_length=MAX_BATCH_NAME_LENGTH)
    days: list[TournamentDayRequest] = Field(min_length=MIN_BATCH_DAYS, max_length=MAX_BATCH_DAYS)


class TournamentUpdateRequest(ApiModel):
    """Body used to update a tournament. The company is not editable.

    The prize list is the one field that is replaced instead of merged: see
    TournamentsService.update_tournament.
    """

    name: Optional[Annotated[str, Field(min_length=3, max_length=255), PUBLIC_NAME]] = None
    description: Optional[Description] = None
    game: Optional[CardGame] = None
    category: Optional[TournamentCategory] = None
    structure: Optional[TournamentStructure] = None
    # Omitted keeps the stored one, or the default of the game when the game changes.
    card_format: Optional[CardFormat] = None
    # An explicit null clears the rounds; omitting the field keeps them.
    rounds: Optional[int] = Field(default=None, gt=0, le=20)
    top_cut: Optional[int] = Field(default=None, gt=0)
    max_players: Optional[int] = Field(default=None, ge=2, le=1024)
    entry_fee: Optional[int] = Field(default=None, ge=0)
    cashback: Optional[int] = Field(default=None, ge=0)
    # The list that arrives replaces the stored one as a whole, so an empty
    # list clears the prizes. Omitting the field keeps what is stored.
    prizes: Optional[list[TournamentPrizeRequest]] = Field(default=None, max_length=MAX_PLACEMENT)
    requires_decklist: Optional[bool] = None
    allows_waitlist: Optional[bool] = None
    starts_at: Optional[datetime] = None
    ends_at: Optional[datetime] = None
    registration_closes_at: Optional[datetime] = None

    @field_validator(*DATE_FIELDS)
    @classmethod
    def local_naive_dates(cls, value: Optional[datetime]) -> Optional[datetime]:
        """Keep every date comparable with the stored ones."""
        return _to_local_naive(value)
