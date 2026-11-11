"""
@module: decklist request schemas
"""

from typing import Annotated, Optional

from pydantic import AfterValidator, Field, model_validator
from pydantic_core import PydanticCustomError

from api.schemas.common_schemas import ApiModel
from application.domain.enums.card_game import CardGame
from application.domain.enums.decklist_section import DecklistSection
from application.domain.models.card import MAX_ORACLE_NAME_LENGTH
from application.domain.models.decklist import FORBIDDEN_CHARACTERS
from application.services.card_images_service import local_url

# The largest integer a browser number holds exactly: Date.now() never comes
# near it, and anything past it is not a clock.
MAX_SAVED_AT = 2**53

# shortcut: a flat cap of 200 items so the JSONB is not a dump; no game's deck
# comes near it (Main + Extra + Side of Yu-Gi-Oh! is 90 cards at most). Replace
# it with the per-game limits when the format validation arrives.
MAX_DECKLIST_ITEMS = 200

def refuse_control(value: str) -> str:
    """Refuse a text holding a C0 control character, the tab included, or a
    lone surrogate (see FORBIDDEN_CHARACTERS).

    Args:
        value (str): text as it came
    Returns:
        str: the same text
    Raises:
        PydanticCustomError: `control_character`, it holds a control character
    """
    if FORBIDDEN_CHARACTERS.search(value):
        raise PydanticCustomError(
            "control_character", "O texto tem caractere de controle ou surrogate solto."
        )

    return value


# A text with no control character.
PlainText = Annotated[str, AfterValidator(refuse_control)]


class DecklistCardRequest(ApiModel):
    """One card of the list as the screen sends it, read off the game's API."""

    api_id: PlainText = Field(min_length=1, max_length=100)
    name: PlainText = Field(min_length=1, max_length=200)
    image_url: PlainText = Field(max_length=500)
    section: DecklistSection
    # shortcut: 99 is only a sanity ceiling at the border, not a game rule; the
    # real copy limit per game and per card belongs to the format validation.
    qty: int = Field(ge=1, le=99)
    # What joins the printings of one card (Magic); the screen sends back what it was given.
    oracle_name: Optional[PlainText] = Field(default=None, max_length=MAX_ORACLE_NAME_LENGTH)

    @model_validator(mode="after")
    def https_or_our_own(self) -> "DecklistCardRequest":
        """Refuse anything but an https address, or our own address of this
        card's picture, which is what the list was answered with: the lists of
        other players are shown on the organizer screen, and `javascript:` is an
        address too. An empty address is a card with no picture (the server
        answers one for a card it has no picture of), and the screen sends the
        list back as it read it, so it is valid."""
        if self.image_url == "":
            return self

        if self.image_url in {local_url(game, self.api_id) for game in CardGame}:
            return self

        value = self.image_url
        if not value.lower().startswith("https://") or len(value) == len("https://"):
            raise ValueError("The image address must start with https://.")

        return self


class DecklistRequest(ApiModel):
    """Body that saves or sends a decklist: the whole list, replacing the stored one."""

    cards: list[DecklistCardRequest] = Field(max_length=MAX_DECKLIST_ITEMS)
    # Milliseconds of the browser clock when the change was made. Only the
    # draft reads it: a save older than the stored one is ignored.
    saved_at: Optional[int] = Field(default=None, ge=0, le=MAX_SAVED_AT)
