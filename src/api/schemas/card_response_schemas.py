"""
@module: card response schemas
"""

from typing import Optional

from pydantic import Field

from api.schemas.common_schemas import ApiModel
from api.schemas.decklist_response_schemas import DecklistCardResponse


class CardResponse(ApiModel):
    """A card of the search, the same shape for every game."""

    api_id: str
    name: str
    image_url: str
    type: str
    set_name: str = Field(alias="set")
    oracle_name: Optional[str] = None


class CardImportNotFoundResponse(ApiModel):
    """A line of the import with no card of that name."""

    line: int
    name: str


class CardImportResponse(ApiModel):
    """What the import found: the cards of the deck and the lines not found."""

    cards: list[DecklistCardResponse]
    not_found: list[CardImportNotFoundResponse]
