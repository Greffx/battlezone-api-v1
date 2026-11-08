"""
@module: card request schemas
"""

from typing import Annotated

from pydantic import Field, StringConstraints, field_validator

from api.schemas.common_schemas import ApiModel
from api.schemas.decklist_request_schemas import refuse_control
from application.domain.enums.card_game import CardGame


class CardSearchRequest(ApiModel):
    """Query string of the card search: the game of the tournament and the term.

    The term is trimmed before its length is checked, so three spaces and a
    letter do not count as a search.
    """

    game: CardGame
    q: Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=60)]
    # How many cards of the answer to skip: a page is 60, so "show more" asks for 60, 120...
    offset: int = Field(default=0, ge=0, le=600)

    @field_validator("q", mode="before")
    @classmethod
    def no_control_character(cls, value):
        """Refuse a term with a control character (a NUL, a tab) or a lone surrogate, before it is
        trimmed: PostgreSQL cannot hold them, so the search was a 500."""
        return refuse_control(value) if isinstance(value, str) else value


class CardImportRequest(ApiModel):
    """Body of the import: the game of the deck and the list as pasted."""

    game: CardGame
    # Its size is checked by the service, so the refusal carries a reason.
    text: str
