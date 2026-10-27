"""
@module: cards service class
"""

import logging
from datetime import timedelta
from typing import Optional

import requests

from application.domain.enums.card_game import CardGame
from application.domain.models.card import Card, fold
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

# The games printed in Portuguese whose API has the Portuguese names, searched
# in both languages and joined, Portuguese first: a card with no Portuguese
# printing ("Lightning Phoenix") still shows up for "lightning". The others are
# searched in English.
LANGUAGES = {
    CardGame.POKEMON: ("pt", "en"),
    CardGame.MAGIC: ("pt", "en"),
    CardGame.YUGIOH: ("pt", "en"),
}
ENGLISH_ONLY = ("en",)

# A body of the wrong shape is a failed answer as much as a 500 is.
_API_ERRORS = (requests.RequestException, ValueError, LookupError, TypeError)


def same_card(game: CardGame, card: Card) -> str:
    """What makes two cards of different languages the same card.

    TCGdex and YGOPRODeck keep the id across languages. Scryfall gives each
    printing an id of its own, so Magic goes by the English name, which is what
    its oracle_id stands for: one oracle card per name. The cache stores the
    English name (`name_en`) and not the oracle_id, so this works for the
    cards read back from the database as well.

    Args:
        game (CardGame): game of the card
        card (Card): card of either language
    Returns:
        str: key equal for the same card in both languages
    """
    if game == CardGame.MAGIC:
        return (card.name_en or card.name).casefold()

    return card.api_id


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

        In Portuguese and in English where the game has Portuguese, joined
        with the Portuguese card kept where the same card is in both; each
        language is remembered on its own, and one failing leaves the other.
        Whatever the source, the API or the database, the answer follows one
        rule: only cards whose name or English name contains the term, the
        ones that start with it first, then by English name; cut at 60 last.

        Args:
            game (CardGame): game of the tournament
            query (str): term as the player typed it
        Returns:
            list[Card]: up to 60 cards
        Raises:
            BadGatewayException: 502 `card_api_unavailable` when the API of the
                game failed in a language, for a term never searched in it, and
                the other languages found nothing
        """
        term = normalize_term(query)
        answers = []
        failure = None

        for lang in LANGUAGES.get(game, ENGLISH_ONLY):
            try:
                answers.append(self._search_in(game, term, lang))
            except BadGatewayException as exc:
                failure = exc

        joined = {}

        # Portuguese comes first, so it is the one kept for a card in both.
        for card in (card for answer in answers for card in answer):
            joined.setdefault(same_card(game, card), card)

        # An API can match more than the name (Scryfall reads the card text):
        # the cache could never give those back, so neither does the API.
        folded = fold(term)
        found = sorted(
            (card for card in joined.values() if card.matches(folded)),
            key=lambda card: card.rank(folded),
        )

        # Nothing found while a language was down is not "no card": the card
        # may be in the language that failed.
        if failure and not found:
            raise failure

        return found[:SEARCH_LIMIT]

    def _search_in(self, game: CardGame, term: str, lang: str) -> list[Card]:
        """Search one language: from the database for a fresh term, otherwise
        on the API, storing what it answers

        Args:
            game (CardGame): game of the tournament
            term (str): normalized term
            lang (str): language of the search
        Returns:
            list[Card]: every card of that language, cut only after the join
        Raises:
            BadGatewayException: 502 `card_api_unavailable` when the API failed
                and the term was never searched in this language
        """
        searched_at = self._repo.get_searched_at(game, term, lang)
        moment = datetime_utils.now()

        if searched_at and moment - searched_at < SEARCH_FRESH_FOR:
            return self._repo.list_by_name(game, term, lang)

        client = self._clients[game]

        try:
            cards = client.search(term) if lang == "en" else client.search(term, lang=lang)
        except _API_ERRORS as exc:
            logger.error("The card API of %s failed for %r (%s): %s", game, term, lang, exc)

            # An old answer beats no answer: the term was searched before, so
            # what is stored is what the API said then.
            if searched_at:
                return self._repo.list_by_name(game, term, lang)

            raise BadGatewayException(
                "The card search of this game is unavailable. Try again later.",
                reason="card_api_unavailable",
            ) from exc

        logger.info("Storing %d %s cards for the term %r (%s).", len(cards), game, term, lang)
        self._repo.save_search(game, term, lang, cards, searched_at=moment)

        return cards
