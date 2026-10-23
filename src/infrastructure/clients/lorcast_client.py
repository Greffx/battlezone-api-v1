"""
@module: lorcast client
"""

import requests

from application.domain.enums.card_game import CardGame
from application.domain.models.card import Card
from infrastructure.clients.card_results import (
    HEADERS,
    REQUEST_TIMEOUT_SECONDS,
    to_cards,
)


def _translate(card: dict) -> dict:
    """Lorcast card to the fields of a Card.

    `version` is the subtitle of a character: "Elsa" + "Concerned Sister".
    """
    name = card["name"]
    version = card.get("version")

    return {
        "api_id": card["id"],
        "name": f"{name} - {version}" if version else name,
        # The small one is what the deck builder shows and what gets stored.
        "image_url": card["image_uris"]["digital"]["small"],
        "type": " ".join(card["type"]),
        "set_name": card["set"]["name"],
    }


class LorcastClient:
    """Lorcast client, the card API of Lorcana"""

    def __init__(self):
        self._base_url = "https://api.lorcast.com/v0/cards/search"

    def search(self, query: str) -> list[Card]:
        """Search Lorcana cards by name

        Args:
            query (str): search term
        Returns:
            list[Card]: cards found
        Raises:
            requests.RequestException: the API is unreachable or failed
        """
        response = requests.get(
            self._base_url,
            params={"q": query},
            headers=HEADERS,
            timeout=REQUEST_TIMEOUT_SECONDS,
        )

        response.raise_for_status()

        return to_cards(CardGame.LORCANA, response.json()["results"], _translate)
