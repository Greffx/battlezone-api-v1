"""
@module: decklist request schemas
"""

from pydantic import Field

from api.schemas.common_schemas import ApiModel
from application.domain.enums.decklist_section import DecklistSection

# shortcut: a flat cap of 200 items so the JSONB is not a dump; no game's deck
# comes near it (Main + Extra + Side of Yu-Gi-Oh! is 90 cards at most). Replace
# it with the per-game limits when the format validation arrives.
MAX_DECKLIST_ITEMS = 200


class DecklistCardRequest(ApiModel):
    """One card of the list as the screen sends it, read off the game's API."""

    api_id: str = Field(min_length=1, max_length=100)
    name: str = Field(min_length=1, max_length=200)
    image_url: str = Field(max_length=500)
    section: DecklistSection
    qty: int = Field(ge=1, le=3)


class DecklistRequest(ApiModel):
    """Body that saves or sends a decklist: the whole list, replacing the stored one."""

    cards: list[DecklistCardRequest] = Field(max_length=MAX_DECKLIST_ITEMS)
