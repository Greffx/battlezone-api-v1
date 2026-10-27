"""
@module: saved decklist response schemas
"""

from datetime import datetime

from api.schemas.common_schemas import ApiModel
from api.schemas.decklist_response_schemas import DecklistCardResponse


class SavedDecklistResponse(ApiModel):
    """A decklist of the logged-in player, with its cards."""

    id: int
    name: str
    game: str
    cards: list[DecklistCardResponse]
    updated_at: datetime


class SavedDecklistSummaryResponse(ApiModel):
    """One decklist in the list: copies per section and up to three Main pictures."""

    id: int
    name: str
    game: str
    main_count: int
    extra_count: int
    side_count: int
    cover: list[str]
    updated_at: datetime
