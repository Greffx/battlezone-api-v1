"""
@module: lorcast client
"""

import re
from typing import Iterator
from urllib.parse import quote

import requests

from application.domain.enums.card_game import CardGame
from application.domain.models.card import Card
from infrastructure.clients.card_results import (
    HEADERS,
    REQUEST_TIMEOUT_SECONDS,
    CardList,
    Pace,
    to_cards,
)

API_URL = "https://api.lorcast.com/v0"

# Lorcast asks for 50 to 100 ms between calls, and an import asks one name
# after the other.
# shortcut: paced per process, multiply by the uvicorn workers if they grow past one.
MIN_INTERVAL_SECONDS = 0.1
_PACE = Pace(MIN_INTERVAL_SECONDS)


# Lorcast reads "Elsa - Snow Queen" as a search for the character, a dash and
# the subtitle, and finds nothing; "Elsa Snow Queen" finds the card.
_DASH = re.compile(r"\s+-\s+")


def _translate(card: dict) -> dict:
    """Lorcast card to the fields of a Card.

    `version` is the subtitle of a character: "Elsa" + "Concerned Sister".
    """
    name = card["name"]
    version = card.get("version")

    return {
        "api_id": card["id"],
        "name": f"{name} - {version}" if version else name,
        # The small one is what the deck builder shows and what gets stored; a card with
        # none has an empty address, which only the catalog keeps.
        "image_url": ((card.get("image_uris") or {}).get("digital") or {}).get("small") or "",
        "type": " ".join(card["type"]),
        "set_name": card["set"]["name"],
    }


class LorcastClient:
    """Lorcast client, the card API of Lorcana"""

    def __init__(self):
        self._base_url = f"{API_URL}/cards/search"

    def search(self, query: str) -> list[Card]:
        """Search Lorcana cards by name

        Args:
            query (str): search term; the "Name - Version" of an export works
        Returns:
            list[Card]: cards found; complete, Lorcast answers them all at once
        Raises:
            requests.RequestException: the API is unreachable or failed
        """
        return CardList(
            to_cards(
                CardGame.LORCANA,
                self._get(self._base_url, {"q": _DASH.sub(" ", query)})["results"],
                _translate,
            ),
            complete=True,
        )

    def iter_catalog(self, lang: str = "en") -> Iterator[list[Card]]:
        """Every Lorcana card, a set at a time

        One request for the list of sets and one per set, 28 in all. A card with no
        picture stays in, with an empty address.

        Args:
            lang (str): "en", the only language of Lorcast
        Yields:
            list[Card]: the cards of a set, in the order of the sets
        Raises:
            requests.RequestException: the API is unreachable or failed
            ValueError: the language is not English, or the answer is not a list of sets
                or of cards
        """
        if lang != "en":
            raise ValueError("The Lorcana catalog has English only.")

        sets = self._get(f"{API_URL}/sets")["results"]

        for card_set in sets:
            code = quote(str(card_set["code"]), safe="")
            cards = self._get(f"{API_URL}/sets/{code}/cards")

            if not isinstance(cards, list):
                raise ValueError(f"Lorcast answered {type(cards).__name__}, not a list of cards.")

            yield to_cards(CardGame.LORCANA, cards, _translate, allow_no_image=True)

    @staticmethod
    def _get(url: str, params: dict = None):
        """GET a path of Lorcast, spaced across the threads of the process.

        Args:
            url (str): address
            params (dict): the query string
        Returns:
            Any: the body, parsed
        Raises:
            requests.RequestException: the API is unreachable or failed
        """
        _PACE.wait()
        response = requests.get(
            url, params=params, headers=HEADERS, timeout=REQUEST_TIMEOUT_SECONDS
        )

        response.raise_for_status()

        return response.json()
