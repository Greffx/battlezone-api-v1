"""
@module: cards service class
"""

import logging
from datetime import timedelta
from typing import Optional

import requests

from application.domain.enums.card_game import CardGame
from application.domain.models.card import Card
from infrastructure.clients.lorcast_client import LorcastClient
from infrastructure.clients.optcg_client import OptcgClient
from infrastructure.clients.riftcodex_client import RiftcodexClient
from infrastructure.clients.scryfall_client import ScryfallClient
from infrastructure.clients.tcgdex_client import TcgdexClient
from infrastructure.clients.ygoprodeck_client import YgoprodeckClient
from infrastructure.repositories.cards_repository import CardsRepository
from utils import datetime_utils
from utils.exceptions.common_exceptions import BadGatewayException

logger = logging.getLogger(__name__)

# How many cards the search answers.
SEARCH_LIMIT = 60
# shortcut: new cards of a set only show up once the term expires; switch to
# refreshing per set if that gets in the way.
SEARCH_FRESH_FOR = timedelta(days=30)

# A body of the wrong shape is a failed answer as much as a 500 is.
_API_ERRORS = (requests.RequestException, ValueError, LookupError, TypeError)


def normalize_term(query: str) -> str:
    """The same search however it was typed: lower case, no spaces at the ends.

    Args:
        query (str): term as the player typed it
    Returns:
        str: term as it is remembered
    """
    return query.strip().lower()


class CardsService:
    """Cards service class

    The deck builder searches through here and not straight on the APIs of
    the games: the cards it finds are kept, and the API of a game is only
    called for a term that was not searched in the last 30 days. The term is
    remembered and not only the cards, because holding "Dark Magician" does
    not mean holding every card named "Dark".
    """

    def __init__(
        self,
        repo: Optional[CardsRepository] = None,
        clients: Optional[dict] = None,
    ):
        self._repo = repo or CardsRepository()
        self._clients = clients or {
            CardGame.MAGIC: ScryfallClient(),
            CardGame.YUGIOH: YgoprodeckClient(),
            CardGame.POKEMON: TcgdexClient(),
            CardGame.LORCANA: LorcastClient(),
            CardGame.ONE_PIECE: OptcgClient(),
            CardGame.RIFTBOUND: RiftcodexClient(),
        }

    def search(self, game: CardGame, query: str) -> list[Card]:
        """Search the cards of a game by name

        Args:
            game (CardGame): game of the tournament
            query (str): term as the player typed it
        Returns:
            list[Card]: up to 60 cards
        Raises:
            BadGatewayException: 502 `card_api_unavailable` when the API of the
                game failed and the term was never searched before
        """
        term = normalize_term(query)
        searched_at = self._repo.get_searched_at(game, term)
        moment = datetime_utils.now()

        if searched_at and moment - searched_at < SEARCH_FRESH_FOR:
            return self._repo.list_by_name(game, term, limit=SEARCH_LIMIT)

        try:
            cards = self._clients[game].search(term)
        except _API_ERRORS as exc:
            logger.error("The card API of %s failed for %r: %s", game, term, exc)

            # An old answer beats no answer: the term was searched before, so
            # what is stored is what the API said then.
            if searched_at:
                return self._repo.list_by_name(game, term, limit=SEARCH_LIMIT)

            raise BadGatewayException(
                "The card search of this game is unavailable. Try again later.",
                reason="card_api_unavailable",
            ) from exc

        logger.info("Storing %d %s cards for the term %r.", len(cards), game, term)
        self._repo.save_search(game, term, cards, searched_at=moment)

        return cards[:SEARCH_LIMIT]
