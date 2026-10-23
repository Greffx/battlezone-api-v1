"""
@module: card domain
"""

from datetime import datetime
from typing import Optional

from pydantic import BaseModel

from application.domain.enums.card_game import CardGame


class Card(BaseModel):
    """A card as the deck builder search shows it, the same for every game.

    `api_id` is the id on the API of the game, which is what a decklist keeps;
    only the address of the image is stored, never the image itself.
    """

    id: Optional[int] = None
    game: CardGame
    api_id: str
    name: str
    image_url: str
    type: str
    set_name: str
    # Language of the name: "pt" where the game is printed in Portuguese and the
    # API has it, "en" otherwise.
    lang: str = "en"
    # The English name of a card stored in another language, where the API
    # gives it: the APIs match a Portuguese search by the English name too.
    name_en: Optional[str] = None
    fetched_at: Optional[datetime] = None
