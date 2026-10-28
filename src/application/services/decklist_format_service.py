"""
@module: decklist format service class
"""

import logging
from typing import Optional

from application.domain.enums.card_game import CardGame
from application.domain.models.card_legality import (
    OutOfFormatCard,
    format_key,
    magic_out_of_format,
    pokemon_names_to_reprint,
    pokemon_out_of_format,
    yugioh_out_of_format,
)
from application.domain.models.decklist import DecklistCard
from application.domain.models.tournament import Tournament
from infrastructure.clients.card_results import API_ERRORS
from infrastructure.clients.scryfall_client import ScryfallClient
from infrastructure.clients.tcgdex_client import TcgdexClient
from infrastructure.clients.ygoprodeck_client import YgoprodeckClient
from utils.exceptions.common_exceptions import BadGatewayException, ConflictException

logger = logging.getLogger(__name__)

# Stable identifiers of the two refusals of this check: the cards outside the
# format, and the card API that could not be asked.
DECKLIST_OUT_OF_FORMAT_REASON = "decklist_out_of_format"
CARD_API_UNAVAILABLE_REASON = "card_api_unavailable"


class DecklistFormatService:
    """Decklist format service class

    Checks the cards of a decklist against the card format of the tournament,
    asking the API of the game about the distinct cards of the list. Lorcana,
    One Piece and Riftbound have no API that says what is legal, so their
    lists pass: the format only informs there.
    """

    def __init__(
        self,
        *,
        tcgdex: Optional[TcgdexClient] = None,
        scryfall: Optional[ScryfallClient] = None,
        ygoprodeck: Optional[YgoprodeckClient] = None,
    ):
        self._tcgdex = tcgdex or TcgdexClient()
        self._scryfall = scryfall or ScryfallClient()
        self._ygoprodeck = ygoprodeck or YgoprodeckClient()

    def require_in_format(self, tournament: Tournament, cards: list[DecklistCard]) -> None:
        """Refuse a list with a card the format of the tournament does not take

        Every card outside is reported, not only the first one.
        shortcut: the cards are asked on every send, with no cache; the three
        APIs answer a whole list in one or two calls, so add one in memory only
        if the sends ever come close to their limits.

        Args:
            tournament (Tournament): tournament of the registration
            cards (list[DecklistCard]): the list being sent
        Raises:
            ConflictException: reason `decklist_out_of_format`, details `format`
                and `cards` (`apiId`, `name`, `reason`, and `mark` or `allowed`)
            BadGatewayException: reason `card_api_unavailable` when the API of the
                game failed or answered something unusable
        """
        try:
            refused = self._out_of_format(tournament, cards)
        except API_ERRORS as exc:
            logger.error("The card API of %s failed on a format check: %s", tournament.game, exc)
            raise BadGatewayException(
                "The cards could not be checked now. Try again later.",
                reason=CARD_API_UNAVAILABLE_REASON,
            ) from exc

        if refused:
            raise ConflictException(
                f"The list has {len(refused)} cards outside {tournament.card_format.value}.",
                reason=DECKLIST_OUT_OF_FORMAT_REASON,
                details={
                    "format": tournament.card_format.value,
                    "cards": [card.as_details() for card in refused],
                },
            )

    def _out_of_format(
        self, tournament: Tournament, cards: list[DecklistCard]
    ) -> list[OutOfFormatCard]:
        """The cards the format refuses, by the API of the game.

        Args:
            tournament (Tournament): tournament of the registration
            cards (list[DecklistCard]): the list being sent
        Returns:
            list[OutOfFormatCard]: the cards refused, none for a game with no API for it
        Raises:
            requests.RequestException: the API is unreachable or failed
        """
        ids = list(dict.fromkeys(card.api_id for card in cards))
        card_format = tournament.card_format

        if tournament.game == CardGame.POKEMON:
            printings = self._tcgdex.get_printings(ids)
            names = pokemon_names_to_reprint(cards, printings, card_format)
            legal_names = (
                self._tcgdex.get_legal_names(names, format_key(card_format)) if names else set()
            )

            return pokemon_out_of_format(cards, printings, legal_names, card_format)

        if tournament.game == CardGame.MAGIC:
            return magic_out_of_format(cards, self._scryfall.get_legalities(ids), card_format)

        if tournament.game == CardGame.YUGIOH:
            return yugioh_out_of_format(cards, self._ygoprodeck.get_banlist(ids))

        return []
