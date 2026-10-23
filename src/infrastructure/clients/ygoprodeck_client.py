"""
@module: ygoprodeck client
"""

from http import HTTPStatus

import requests

from application.domain.enums.card_game import CardGame
from application.domain.models.card import Card
from infrastructure.clients.card_results import (
    HEADERS,
    REQUEST_TIMEOUT_SECONDS,
    to_cards,
)


def _translate(card: dict) -> dict:
    """YGOPRODeck card to the fields of a Card."""
    images = card.get("card_images") or [{}]
    sets = card.get("card_sets") or [{}]

    return {
        "api_id": str(card["id"]),
        "name": card["name"],
        "image_url": images[0].get("image_url_small") or "",
        "type": card["type"],
        "set_name": sets[0].get("set_name") or "",
        # Only in another language: the English name rides beside the translated one.
        "name_en": card.get("name_en"),
    }


class YgoprodeckClient:
    """YGOPRODeck client, the card API of Yu-Gi-Oh!

    It blocks for an hour whoever goes past 20 requests per second; the card
    cache in front of it is what keeps the deck builder far from that.
    """

    def __init__(self):
        self._base_url = "https://db.ygoprodeck.com/api/v7/cardinfo.php"

    def search(self, query: str, lang: str = "en") -> list[Card]:
        """Search Yu-Gi-Oh! cards whose name contains the term

        In Portuguese only the name changes: the id is the same and the picture
        stays the one of the English edition.

        Args:
            query (str): search term
            lang (str): "pt" or "en"
        Returns:
            list[Card]: up to 60 cards, empty when none matches
        Raises:
            requests.RequestException: the API is unreachable or failed
        """
        params = {"fname": query, "num": 60, "offset": 0}

        if lang != "en":
            params["language"] = lang

        response = requests.get(
            self._base_url,
            params=params,
            headers=HEADERS,
            timeout=REQUEST_TIMEOUT_SECONDS,
        )

        # No card at all answers 400, which is an answer and not an outage.
        if response.status_code == HTTPStatus.BAD_REQUEST:
            return []

        response.raise_for_status()

        return to_cards(CardGame.YUGIOH, response.json()["data"], _translate, lang=lang)
