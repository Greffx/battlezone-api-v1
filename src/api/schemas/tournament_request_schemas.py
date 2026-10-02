"""
@module: tournament request schemas
"""

from datetime import datetime
from typing import Optional

from pydantic import Field, field_validator

from api.schemas.common_schemas import ApiModel
from application.domain.enums.card_game import CardGame
from application.domain.enums.tournament_category import TournamentCategory
from application.domain.enums.tournament_structure import TournamentStructure

DATE_FIELDS = ("starts_at", "ends_at", "registration_closes_at")


def _to_local_naive(value: Optional[datetime]) -> Optional[datetime]:
    """Drop the timezone, since the database stores timestamps without one."""
    if value is None or value.tzinfo is None:
        return value

    return value.astimezone().replace(tzinfo=None)


class TournamentRequest(ApiModel):
    """Body used to create a tournament. It starts as a draft."""

    company_id: int = Field(gt=0)
    name: str = Field(min_length=3, max_length=255)
    description: Optional[str] = Field(default=None, max_length=2000)
    game: CardGame
    category: TournamentCategory
    structure: TournamentStructure
    rounds: Optional[int] = Field(default=None, gt=0, le=20)
    top_cut: Optional[int] = Field(default=None, gt=0)
    max_players: int = Field(ge=2, le=1024)
    entry_fee: int = Field(default=0, ge=0)
    starts_at: datetime
    ends_at: datetime
    registration_closes_at: datetime

    @field_validator(*DATE_FIELDS)
    @classmethod
    def local_naive_dates(cls, value: datetime) -> datetime:
        """Keep every date comparable with the stored ones."""
        return _to_local_naive(value)


class TournamentUpdateRequest(ApiModel):
    """Body used to update a tournament. The company is not editable."""

    name: Optional[str] = Field(default=None, min_length=3, max_length=255)
    description: Optional[str] = Field(default=None, max_length=2000)
    game: Optional[CardGame] = None
    category: Optional[TournamentCategory] = None
    structure: Optional[TournamentStructure] = None
    rounds: Optional[int] = Field(default=None, gt=0, le=20)
    top_cut: Optional[int] = Field(default=None, gt=0)
    max_players: Optional[int] = Field(default=None, ge=2, le=1024)
    entry_fee: Optional[int] = Field(default=None, ge=0)
    starts_at: Optional[datetime] = None
    ends_at: Optional[datetime] = None
    registration_closes_at: Optional[datetime] = None

    @field_validator(*DATE_FIELDS)
    @classmethod
    def local_naive_dates(cls, value: Optional[datetime]) -> Optional[datetime]:
        """Keep every date comparable with the stored ones."""
        return _to_local_naive(value)
