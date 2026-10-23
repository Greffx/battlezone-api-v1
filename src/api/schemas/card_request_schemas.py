"""
@module: card request schemas
"""

from typing import Annotated

from pydantic import StringConstraints

from api.schemas.common_schemas import ApiModel
from application.domain.enums.card_game import CardGame


class CardSearchRequest(ApiModel):
    """Query string of the card search: the game of the tournament and the term.

    The term is trimmed before its length is checked, so three spaces and a
    letter do not count as a search.
    """

    game: CardGame
    q: Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=60)]
