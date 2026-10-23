"""
@module: scryfall client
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
    """Scryfall card to the fields of a Card.

    A two-faced card carries the image and the type per face, not on the card.
    """
    face = (card.get("card_faces") or [{}])[0]
    images = card.get("image_uris") or face.get("image_uris") or {}

    return {
        "api_id": card["id"],
        "name": card["name"],
        "image_url": images.get("normal") or "",
        "type": card.get("type_line") or face.get("type_line") or "",
        "set_name": card["set_name"],
    }


def _translate_printed(card: dict) -> dict:
    """A Portuguese printing: the printed name, the English one beside it, and
    the id of that printing."""
    face = (card.get("card_faces") or [{}])[0]

    return {
        **_translate(card),
        "name": card.get("printed_name") or face.get("printed_name") or card["name"],
        "name_en": card["name"],
    }


class ScryfallClient:
    """Scryfall client, the card API of Magic"""

    def __init__(self):
        self._base_url = "https://api.scryfall.com/cards/search"

    def search(self, query: str, lang: str = "en") -> list[Card]:
        """Search Magic cards by name

        In Portuguese, only the printings in Portuguese, by their printed name;
        each printing has an id of its own, which is the one kept.

        Args:
            query (str): search term
            lang (str): "pt" or "en"
        Returns:
            list[Card]: cards found, empty when none matches
        Raises:
            requests.RequestException: the API is unreachable or failed
        """
        params = {"q": query}

        if lang != "en":
            params = {"q": f"lang:{lang} {query}", "include_multilingual": "true"}

        response = requests.get(
            self._base_url,
            params=params,
            headers={"Accept": "application/json", **HEADERS},
            timeout=REQUEST_TIMEOUT_SECONDS,
        )

        # No card at all answers 404, which is an answer and not an outage.
        if response.status_code == HTTPStatus.NOT_FOUND:
            return []

        response.raise_for_status()

        return to_cards(
            CardGame.MAGIC,
            response.json()["data"],
            _translate if lang == "en" else _translate_printed,
            lang=lang,
        )
