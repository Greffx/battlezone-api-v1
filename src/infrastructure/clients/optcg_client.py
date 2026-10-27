"""
@module: optcg client
"""

from http import HTTPStatus

import requests

from application.domain.enums.card_game import CardGame
from application.domain.models.card import Card
from infrastructure.clients.card_results import (
    HEADERS,
    REQUEST_TIMEOUT_SECONDS,
    Pace,
    to_cards,
)

# OPTCG publishes no limit; 10 calls a second is a polite pace, and an
# import asks one name after the other.
# shortcut: paced per process, multiply by the uvicorn workers if they grow past one.
MIN_INTERVAL_SECONDS = 0.1
_PACE = Pace(MIN_INTERVAL_SECONDS)

# optcgapi.com splits the catalog in three lists, and each one searches by
# name: there is no need to download the whole catalog.
CATALOGS = ("sets", "decks", "promos")


def _translate(card: dict) -> dict:
    """optcgapi card to the fields of a Card.

    `card_image_id` is unique per printing (the parallel one ends in `_p1`),
    while `card_set_id` repeats.
    """
    return {
        "api_id": card["card_image_id"],
        "name": card["card_name"],
        "image_url": card["card_image"],
        "type": card["card_type"],
        "set_name": card["set_name"],
    }


class OptcgClient:
    """optcgapi.com client, the card API of One Piece: sets, starter decks and promos"""

    def __init__(self):
        self._base_url = "https://optcgapi.com/api"

    def search(self, query: str) -> list[Card]:
        """Search One Piece cards by name in the three lists

        Args:
            query (str): search term
        Returns:
            list[Card]: cards found, one per printing
        Raises:
            requests.RequestException: the API is unreachable or failed
        """
        items = []

        for catalog in CATALOGS:
            items.extend(self._search_catalog(catalog, query))

        # The same printing can sit in more than one list: the last one wins
        # and keeps the place of the first, like the screen did.
        cards = to_cards(CardGame.ONE_PIECE, items, _translate)

        return list({card.api_id: card for card in cards}.values())

    def _search_catalog(self, catalog: str, query: str) -> list:
        """Search one of the three lists

        Args:
            catalog (str): sets, decks or promos
            query (str): search term
        Returns:
            list: cards as the API sent them, empty when none matches
        Raises:
            requests.RequestException: the API is unreachable or failed
        """
        _PACE.wait()
        response = requests.get(
            f"{self._base_url}/{catalog}/filtered/",
            params={"card_name": query},
            headers=HEADERS,
            timeout=REQUEST_TIMEOUT_SECONDS,
        )

        # No card in that list answers 404, which is an answer and not an outage.
        if response.status_code == HTTPStatus.NOT_FOUND:
            return []

        response.raise_for_status()

        return response.json()
