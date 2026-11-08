"""
@module: card request schemas
"""

from typing import Annotated

from pydantic import AfterValidator, Field, StringConstraints

from api.schemas.common_schemas import ApiModel
from api.schemas.decklist_request_schemas import refuse_control
from application.domain.enums.card_game import CardGame


def _plain_term(value: str) -> str:
    """Refuse a term with a control character (a NUL, a tab) or a lone surrogate in it: PostgreSQL
    cannot hold them, so the search was a 500. The ends are trimmed before, so a tab or a line
    break at either end is already gone: what reaches here is a character to be erased wherever
    it stands (the control characters 0x1C to 0x1F are not trimmed, and are refused at an end too).

    Args:
        value (str): the term, trimmed
    Returns:
        str: the same term
    Raises:
        ValueError: it holds a control character, with the message the player reads
    """
    try:
        return refuse_control(value)
    except ValueError as exc:
        raise ValueError(
            "O termo tem tab, quebra de linha ou outro caractere de controle; "
            "apague e digite de novo."
        ) from exc


class CardSearchRequest(ApiModel):
    """Query string of the card search: the game of the tournament and the term.

    The term is trimmed before its length is checked, so three spaces and a
    letter do not count as a search.
    """

    game: CardGame
    q: Annotated[
        str,
        StringConstraints(strip_whitespace=True, min_length=3, max_length=60),
        AfterValidator(_plain_term),
    ]
    # How many cards of the answer to skip: a page is 60, so "show more" asks for 60, 120...
    offset: int = Field(default=0, ge=0, le=600)


class CardImportRequest(ApiModel):
    """Body of the import: the game of the deck and the list as pasted."""

    game: CardGame
    # Its size is checked by the service, so the refusal carries a reason.
    text: str
