"""
@module: decklist request schemas
"""

from pydantic import Field, field_validator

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
    # shortcut: 99 is only a sanity ceiling at the border, not a game rule; the
    # real copy limit per game and per card belongs to the format validation.
    qty: int = Field(ge=1, le=99)

    @field_validator("image_url")
    @classmethod
    def https_only(cls, value: str) -> str:
        """Refuse anything but an https address: the lists of other players are
        shown on the organizer screen, and `javascript:` is an address too."""
        if not value.lower().startswith("https://") or len(value) == len("https://"):
            raise ValueError("The image address must start with https://.")

        return value


class DecklistRequest(ApiModel):
    """Body that saves or sends a decklist: the whole list, replacing the stored one."""

    cards: list[DecklistCardRequest] = Field(max_length=MAX_DECKLIST_ITEMS)
