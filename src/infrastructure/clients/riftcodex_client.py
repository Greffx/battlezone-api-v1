"""
@module: riftcodex client
"""

from typing import Iterator
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import requests

from application.domain.enums.card_game import CardGame
from application.domain.models.card import Card
from infrastructure.clients.card_results import (
    CATALOG_TIMEOUT_SECONDS,
    HEADERS,
    MAX_CATALOG_PAGES,
    REQUEST_TIMEOUT_SECONDS,
    Pace,
    capped,
    to_cards,
)

# Riftcodex publishes no limit; 10 calls a second is a polite pace, and an
# import asks one name after the other.
# shortcut: paced per process, multiply by the uvicorn workers if they grow past one.
MIN_INTERVAL_SECONDS = 0.1
_PACE = Pace(MIN_INTERVAL_SECONDS)
# The most cards a page of /cards takes (422 above it).
CATALOG_PAGE = 100
CARDS_URL = "https://api.riftcodex.com/cards"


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
    image = card["media"]["image_url"]

    return {
        "api_id": card["id"],
        "name": card["name"],
        # No address on a card with no picture, which only the catalog keeps.
        "image_url": thumbnail(image) if image else "",
        "type": card["classification"]["type"],
        "set_name": card["set"]["label"],
    }


class RiftcodexClient:
    """Riftcodex client, the card API of Riftbound

    The name search is approximate (`fuzzy`) and answers 10 cards at most;
    `/cards?name=` ignores the name and `/cards/search` finds nothing.
    """

    def __init__(self):
        self._base_url = f"{CARDS_URL}/name"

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
        response = capped(
            requests.get(
                self._base_url,
                params={"fuzzy": query},
                headers=HEADERS,
                timeout=REQUEST_TIMEOUT_SECONDS,
                stream=True,
            )
        )

        response.raise_for_status()

        return to_cards(CardGame.RIFTBOUND, response.json()["items"], _translate)

    def iter_catalog(self, unused_lang: str = "en") -> Iterator[list[Card]]:
        """Every Riftbound card, a page of 100 at a time

        `/cards` is paged and answers an empty page past the last one, which is where the
        catalog ends. A card with no picture stays in, with an empty address.

        Args:
            unused_lang (str): "en", the only language of the API
        Yields:
            list[Card]: the cards of a page, in the order of the API
        Raises:
            requests.RequestException: the API is unreachable or failed
            ValueError: the language is not English, or the pages do not end within
                `MAX_CATALOG_PAGES` (a server that ignores `page`)
        """
        for page in range(1, MAX_CATALOG_PAGES + 1):
            _PACE.wait()
            response = capped(
                requests.get(
                    CARDS_URL,
                    params={"size": CATALOG_PAGE, "page": page},
                    headers=HEADERS,
                    timeout=CATALOG_TIMEOUT_SECONDS,
                    stream=True,
                )
            )

            response.raise_for_status()
            items = response.json()["items"]

            if not items:
                return

            yield to_cards(CardGame.RIFTBOUND, items, _translate, allow_no_image=True)

        raise ValueError(f"The Riftbound catalog goes on after {MAX_CATALOG_PAGES} pages.")
