"""
@module: digimon client
"""

from http import HTTPStatus
from typing import Iterator, Optional

import requests

from application.domain.enums.card_game import CardGame
from application.domain.models.card import Card
from infrastructure.clients.card_results import (
    CATALOG_TIMEOUT_SECONDS,
    HEADERS,
    REQUEST_TIMEOUT_SECONDS,
    CardList,
    Pace,
    capped,
    in_lots,
    to_cards,
)

# digimoncard.io allows 15 calls in 10 seconds and blocks the caller for an hour
# past that: one call every 0.7 s keeps under it with room to spare.
# shortcut: paced per process, multiply by the uvicorn workers if they grow past one.
MIN_INTERVAL_SECONDS = 0.7
# A search whose turn is further away than this fails at once (502 card_api_unavailable)
# instead of holding its thread: seven calls fit, which is plenty for a deck builder.
MAX_QUEUE_SECONDS = 5.0
_PACE = Pace(MIN_INTERVAL_SECONDS, max_wait=MAX_QUEUE_SECONDS)

SERIES = "Digimon Card Game"
IMAGE_URL = "https://images.digimoncard.io/images/cards/{card_id}.jpg"
# The ids one call asks for: the list goes in the address.
CODES_PER_CALL = 40
# A search with no card answers 400 and this body, which is an answer and not an outage.
NO_CARDS_ERROR = "No cards found for this search."


def _translate(card: dict) -> dict:
    """digimoncard.io card to the fields of a Card.

    The API has no picture field: the image sits on its CDN under the card number.
    `set_name` lists every product the card was printed in; the first is kept.
    """
    sets = card.get("set_name") or [""]

    return {
        "api_id": card["id"],
        "name": card["name"],
        "image_url": IMAGE_URL.format(card_id=card["id"]),
        "type": card["type"],
        "set_name": sets[0],
    }


class DigimonClient:
    """digimoncard.io client, the card API of the Digimon Card Game"""

    def __init__(self):
        self._base_url = "https://digimoncard.io/api-public/search"

    def search(self, query: str) -> list[Card]:
        """Search Digimon cards by name

        Args:
            query (str): search term; the API matches a name that contains it,
                with no regard to case or accents
        Returns:
            list[Card]: cards found; complete, the API answers all of them at once
        Raises:
            requests.RequestException: the API is unreachable or failed
        """
        return CardList(
            to_cards(CardGame.DIGIMON, self._get({"n": query}), _translate), complete=True
        )

    def iter_catalog(self, unused_lang: str = "en") -> Iterator[list[Card]]:
        """Every Digimon card, in one request

        `getAllCards` lists only the name and the number of each card (measured on 07/11/2026:
        4586 cards, two fields), so the catalog is the search with no name: it answers the
        same 4586 cards with every field, 4.6 MB, and it takes the same series filter.

        Args:
            unused_lang (str): the language of the catalog, English, the only one of the API
        Yields:
            list[Card]: all the cards in lots, in the order of the API; a card has a picture
                address whatever the answer, since it is built from the number
        Raises:
            requests.RequestException: the API is unreachable or failed
            ValueError: the answer is not a list
        """
        cards = to_cards(
            CardGame.DIGIMON, self._get({}, timeout=CATALOG_TIMEOUT_SECONDS), _translate
        )

        yield from in_lots(cards)

    def get_cards(self, codes: list[str]) -> list[Card]:
        """Cards by their number (`BT1-010`, `ST1-02`, `P-009`)

        Args:
            codes (list[str]): card numbers, as many as the deck has
        Returns:
            list[Card]: the cards the API knows, in no particular order; a number
                it does not know is not in the answer
        Raises:
            requests.RequestException: the API is unreachable or failed
        """
        cards = []

        for start in range(0, len(codes), CODES_PER_CALL):
            items = self._get({"card": ",".join(codes[start : start + CODES_PER_CALL])})
            cards.extend(to_cards(CardGame.DIGIMON, items, _translate))

        return cards

    def get_card(self, code: str) -> Optional[Card]:
        """One card by its number

        Args:
            code (str): card number
        Returns:
            Optional[Card]: the card, None when the API has no such number
        Raises:
            requests.RequestException: the API is unreachable or failed
        """
        return next(iter(self.get_cards([code])), None)

    def _get(self, params: dict, *, timeout: int = REQUEST_TIMEOUT_SECONDS) -> list:
        """GET the search of the API, empty when it finds no card

        Args:
            params (dict): the search (`n` for a name, `card` for numbers)
            timeout (int): seconds to wait for the answer
        Returns:
            list: cards as the API sent them
        Raises:
            requests.RequestException: the API is unreachable or failed, or the queue for
                its pace is full
            ValueError: the API answered 200 with something that is not a list, or with a
                body longer than `MAX_BODY_BYTES`
        """
        _PACE.wait()
        response = capped(
            requests.get(
                self._base_url,
                params={**params, "series": SERIES},
                headers=HEADERS,
                timeout=timeout,
                stream=True,
            )
        )

        if response.status_code == HTTPStatus.BAD_REQUEST and NO_CARDS_ERROR in response.text:
            return []

        response.raise_for_status()
        body = response.json()

        # A 200 that is not a list (an error object, a string) is a failed answer, never
        # "no cards": the caller would store it as a complete, empty search.
        if not isinstance(body, list):
            raise ValueError(f"digimoncard.io answered {type(body).__name__}, not a list")

        return body
