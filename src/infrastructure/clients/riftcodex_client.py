"""
@module: riftcodex client
"""

from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import requests

from application.domain.enums.card_game import CardGame
from application.domain.models.card import Card
from infrastructure.clients.card_results import (
    HEADERS,
    REQUEST_TIMEOUT_SECONDS,
    Pace,
    to_cards,
)

# Riftcodex publishes no limit; 10 calls a second is a polite pace, and an
# import asks one name after the other.
# shortcut: paced per process, multiply by the uvicorn workers if they grow past one.
MIN_INTERVAL_SECONDS = 0.1
_PACE = Pace(MIN_INTERVAL_SECONDS)


def thumbnail(url: str) -> str:
    """The original image is a 1 MB PNG; its CDN (Sanity) answers the thumbnail.

    Args:
        url (str): image address as the API sent it
    Returns:
        str: same address asking for 300 px wide, in webp
    """
    parts = urlsplit(url)
    query = dict(parse_qsl(parts.query, keep_blank_values=True))
    query.update({"w": "300", "fm": "webp"})

    return urlunsplit(parts._replace(query=urlencode(query)))


def _translate(card: dict) -> dict:
    """Riftcodex card to the fields of a Card."""
    return {
        "api_id": card["id"],
        "name": card["name"],
        "image_url": thumbnail(card["media"]["image_url"]),
        "type": card["classification"]["type"],
        "set_name": card["set"]["label"],
    }


class RiftcodexClient:
    """Riftcodex client, the card API of Riftbound

    The name search is approximate (`fuzzy`) and answers 10 cards at most;
    `/cards?name=` ignores the name and `/cards/search` finds nothing.
    """

    def __init__(self):
        self._base_url = "https://api.riftcodex.com/cards/name"

    def search(self, query: str) -> list[Card]:
        """Search Riftbound cards by name

        Args:
            query (str): search term
        Returns:
            list[Card]: cards found
        Raises:
            requests.RequestException: the API is unreachable or failed
        """
        _PACE.wait()
        response = requests.get(
            self._base_url,
            params={"fuzzy": query},
            headers=HEADERS,
            timeout=REQUEST_TIMEOUT_SECONDS,
        )

        response.raise_for_status()

        return to_cards(CardGame.RIFTBOUND, response.json()["items"], _translate)
