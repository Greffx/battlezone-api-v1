"""
@module: decklist format service class
"""

import logging
from functools import partial
from typing import Callable, Optional

from application.domain.enums.card_game import CardGame
from application.domain.models.card import Card
from application.domain.models.card_legality import (
    OutOfFormatCard,
    digimon_out_of_format,
    format_key,
    magic_out_of_format,
    pokemon_names_to_reprint,
    pokemon_out_of_format,
    yugioh_out_of_format,
)
from application.domain.models.decklist import DecklistCard
from application.domain.models.tournament import Tournament
from infrastructure.clients.card_results import API_ERRORS
from infrastructure.clients.digimon_client import DigimonClient
from infrastructure.clients.scryfall_client import ScryfallClient
from infrastructure.clients.tcgdex_client import TcgdexClient
from infrastructure.clients.ygoprodeck_client import YgoprodeckClient
from infrastructure.repositories.cards_repository import CardsRepository
from utils.exceptions.common_exceptions import BadGatewayException, ConflictException

logger = logging.getLogger(__name__)

# Stable identifiers of the two refusals of this check: the cards outside the
# format, and the card API that could not be asked.
DECKLIST_OUT_OF_FORMAT_REASON = "decklist_out_of_format"
CARD_API_UNAVAILABLE_REASON = "card_api_unavailable"


class DecklistFormatService:
    """Decklist format service class

    Checks the cards of a decklist against the card format of the tournament,
    asking the API of the game about the distinct cards of the list, and
    answers the list as the server knows it: the name and the picture of a card
    are the ones of the card cache (the name the player searched by, Portuguese
    where there is one) and, with no cache row, the name of the API. In the
    games with an API, what the client wrote in those two fields is never kept
    nor answered, because the check looks at the id only. Digimon has no legality
    list either, but its API says which cards are Digi-Eggs, which is what the
    sections and the copies of the deck are judged by. Lorcana, One Piece
    and Riftbound have no API that says what is legal, so their lists pass: the
    format only informs there. Their names come from the cache where it has the
    card; where it has not, the name the client sent is kept (nothing knows
    better, and the card is not refused), and the picture is dropped.
    """

    def __init__(
        self,
        *,
        tcgdex: Optional[TcgdexClient] = None,
        scryfall: Optional[ScryfallClient] = None,
        ygoprodeck: Optional[YgoprodeckClient] = None,
        digimon: Optional[DigimonClient] = None,
        cards_repo: Optional[CardsRepository] = None,
    ):
        self._tcgdex = tcgdex or TcgdexClient()
        self._scryfall = scryfall or ScryfallClient()
        self._ygoprodeck = ygoprodeck or YgoprodeckClient()
        self._digimon = digimon or DigimonClient()
        # Opened on the first list: every repository holds a connection.
        self._cards_repo = cards_repo

    def verify(self, tournament: Tournament, cards: list[DecklistCard]) -> list[DecklistCard]:
        """Refuse a list with a card the format does not take, and answer it as the server knows it

        Every card outside is reported, not only the first one, with the name
        the server knows it by.
        shortcut: the cards are asked on every send, with no cache; the three
        APIs answer a whole list in one or two calls, so add one in memory only
        if the sends ever come close to their limits.

        Args:
            tournament (Tournament): tournament of the registration
            cards (list[DecklistCard]): the list being sent
        Returns:
            list[DecklistCard]: the same cards, in the same order, with the name
                and the picture of the cache (the name of the API and no picture
                where the cache has none); the cards the server knows nothing of
                keep their name and lose their picture
        Raises:
            ConflictException: reason `decklist_out_of_format`, details `format`
                and `cards` (`apiId`, `name`, `reason`, and `mark` or `allowed`)
            BadGatewayException: reason `card_api_unavailable` when the API of the
                game failed or answered something unusable
        """
        ids = list(dict.fromkeys(card.api_id for card in cards))

        try:
            names, judge = self._ask(tournament, cards, ids)
        except API_ERRORS as exc:
            logger.error("The card API of %s failed on a format check: %s", tournament.game, exc)
            raise BadGatewayException(
                "The cards could not be checked now. Try again later.",
                reason=CARD_API_UNAVAILABLE_REASON,
            ) from exc

        # Read after the APIs answered, so no transaction waits on them.
        stored = self._repo().get_many(tournament.game, ids)
        known = [
            self._known(card, stored.get(card.api_id), names.get(card.api_id)) for card in cards
        ]
        refused = judge(known)

        if refused:
            raise ConflictException(
                f"The list has {len(refused)} cards outside {tournament.card_format.value}.",
                reason=DECKLIST_OUT_OF_FORMAT_REASON,
                details={
                    "format": tournament.card_format.value,
                    "cards": [card.as_details() for card in refused],
                },
            )

        return known

    @staticmethod
    def _known(
        card: DecklistCard, stored: Optional[Card], api_name: Optional[str]
    ) -> DecklistCard:
        """The card as the server knows it, never as the client wrote it.

        Args:
            card (DecklistCard): the card as it came
            stored (Optional[Card]): its row in the card cache
            api_name (Optional[str]): its name on the API of the game
        Returns:
            DecklistCard: with the cache name and picture, else the name of the
                API and no picture; with no picture and the name it came with when
                the server knows nothing of it (a game with no API to check, and a
                card the cache lacks)
        """
        if stored:
            return card.model_copy(update={"name": stored.name, "image_url": stored.image_url})

        if api_name:
            return card.model_copy(update={"name": api_name, "image_url": ""})

        # The name stays the client's, since nothing knows better, but the
        # address never does: it would be shown to the organizer as it came.
        return card.model_copy(update={"image_url": ""})

    def _ask(
        self, tournament: Tournament, cards: list[DecklistCard], ids: list[str]
    ) -> tuple[dict[str, str], Callable[[list[DecklistCard]], list[OutOfFormatCard]]]:
        """Ask the API of the game about the cards.

        Args:
            tournament (Tournament): tournament of the registration
            cards (list[DecklistCard]): the list being sent
            ids (list[str]): its distinct card ids
        Returns:
            tuple: the API name of each card it knows, and the judgement of a list
                by what the API said (none refused for a game with no API for it)
        Raises:
            requests.RequestException: the API is unreachable or failed
        """
        card_format = tournament.card_format

        if tournament.game == CardGame.POKEMON:
            printings = self._tcgdex.get_printings(ids)
            to_reprint = pokemon_names_to_reprint(cards, printings, card_format)
            legal_names = (
                self._tcgdex.get_legal_names(to_reprint, format_key(card_format))
                if to_reprint
                else set()
            )

            return (
                {api_id: printing.name for api_id, printing in printings.items()},
                partial(
                    pokemon_out_of_format,
                    printings=printings,
                    legal_names=legal_names,
                    card_format=card_format,
                ),
            )

        if tournament.game == CardGame.MAGIC:
            magic = self._scryfall.get_legalities(ids)

            return (
                {api_id: card.name for api_id, card in magic.items()},
                partial(magic_out_of_format, found=magic, card_format=card_format),
            )

        if tournament.game == CardGame.YUGIOH:
            yugioh = self._ygoprodeck.get_banlist(ids)

            return (
                {api_id: card.name for api_id, card in yugioh.items()},
                partial(yugioh_out_of_format, found=yugioh),
            )

        if tournament.game == CardGame.DIGIMON:
            digimon = {card.api_id: card for card in self._digimon.get_cards(ids)}

            return (
                {api_id: card.name for api_id, card in digimon.items()},
                partial(digimon_out_of_format, found=digimon),
            )

        return {}, lambda _: []

    def _repo(self) -> CardsRepository:
        """The cards repository, opened on first use."""
        if self._cards_repo is None:
            self._cards_repo = CardsRepository()

        return self._cards_repo
