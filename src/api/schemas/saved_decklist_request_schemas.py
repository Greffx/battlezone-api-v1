"""
@module: saved decklist request schemas
"""

from typing import Annotated, Optional

from pydantic import AfterValidator, Field, StringConstraints

from api.schemas.common_schemas import ApiModel, refuse_offensive_name
from api.schemas.decklist_request_schemas import (
    MAX_DECKLIST_ITEMS,
    MAX_SAVED_AT,
    DecklistCardRequest,
    refuse_control,
)
from application.domain.enums.card_game import CardGame

# Trimmed first, then measured: "  " is not a name.
DecklistName = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=60),
    AfterValidator(refuse_control),
    AfterValidator(refuse_offensive_name),
]


class SavedDecklistCreateRequest(ApiModel):
    """Body that creates an empty decklist of a game."""

    name: DecklistName
    game: CardGame


class SavedDecklistUpdateRequest(ApiModel):
    """Body that saves a decklist: the whole list, its name, or both.

    There is no game here: it never changes after the list is created.
    """

    cards: Optional[list[DecklistCardRequest]] = Field(default=None, max_length=MAX_DECKLIST_ITEMS)
    name: Optional[DecklistName] = None
    # Milliseconds of the browser clock when the change was made: a save
    # older than the stored one is ignored, as in the decklist of a registration.
    saved_at: Optional[int] = Field(default=None, ge=0, le=MAX_SAVED_AT)
