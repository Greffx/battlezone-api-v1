"""
@module: card set domain
"""

from datetime import datetime
from typing import Optional

from pydantic import BaseModel

from application.domain.enums.card_game import CardGame


class CardSet(BaseModel):
    """An edition of a game by its official code, as the exports print it.

    `api_set_id` is the id of the edition on the API of the game: `sv06` on
    TCGdex for TWM, the lower-case code on Scryfall.
    """

    game: CardGame
    code: str
    api_set_id: str
    name: str
    updated_at: Optional[datetime] = None
