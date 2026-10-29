"""
@module: scryfall client
"""

import re
from http import HTTPStatus
from typing import Optional
from urllib.parse import quote

import requests

from application.domain.enums.card_game import CardGame
from application.domain.models.card import Card
from application.domain.models.card_legality import MagicCard
from infrastructure.clients.card_results import (
    HEADERS,
    REQUEST_TIMEOUT_SECONDS,
    CardList,
    Pace,
    chunks,
    to_cards,
)

API_URL = "https://api.scryfall.com"
_ACCEPT = {"Accept": "application/json", **HEADERS}
# Scryfall asks for at most 10 requests a second; an import asks for a
# printing per line, in quick sequence.
# shortcut: paced per process, multiply by the uvicorn workers if they grow past one.
_PACE = Pace(0.1)
# A collector number of Scryfall: letters, digits, and the ★, † and - some
# carry. A dot or a slash would turn into another path once normalized.
_NUMBER = re.compile("[A-Za-z0-9\u2605\u2020-]+")


def _get(url: str, **kwargs) -> requests.Response:
    """`requests.get` on Scryfall, spaced across the threads of the process."""
    _PACE.wait()

    return requests.get(url, headers=_ACCEPT, timeout=REQUEST_TIMEOUT_SECONDS, **kwargs)


# The identifiers one /cards/collection request takes at most.
COLLECTION_LIMIT = 75
# Scryfall refuses the whole request on an id that is not a UUID of a version
# and a variant it knows, instead of calling it not found.
_CARD_ID = re.compile(
    "[0-9a-f]{8}-[0-9a-f]{4}-[1-8][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}"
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
        self._base_url = f"{API_URL}/cards/search"

    def search(self, query: str, lang: str = "en") -> list[Card]:
        """Search Magic cards by name

        In Portuguese, only the printings in Portuguese, by their printed name;
        each printing has an id of its own, which is the one kept.

        Args:
            query (str): search term
            lang (str): "pt" or "en"
        Returns:
            list[Card]: cards found, empty when none matches; complete unless
                Scryfall has another page of them (175 to a page)
        Raises:
            requests.RequestException: the API is unreachable or failed
        """
        params = {"q": query}

        if lang != "en":
            params = {"q": f"lang:{lang} {query}", "include_multilingual": "true"}

        response = _get(self._base_url, params=params)

        # No card at all answers 404, which is an answer and not an outage.
        if response.status_code == HTTPStatus.NOT_FOUND:
            return CardList(complete=True)

        response.raise_for_status()
        body = response.json()

        return CardList(
            to_cards(
                CardGame.MAGIC,
                body["data"],
                _translate if lang == "en" else _translate_printed,
                lang=lang,
            ),
            complete=not body.get("has_more"),
        )

    def get_printing(self, code: str, number: str, lang: str = "en") -> Optional[Card]:
        """One printing of a card, by the code of its set and its number

        Args:
            code (str): code of the set, any case (Scryfall reads lower case)
            number (str): collector number in the set
            lang (str): "en", or "pt" for the Portuguese printing of it
        Returns:
            Optional[Card]: the printing, None when there is none in that
                language or the number is not one Scryfall prints
        Raises:
            requests.RequestException: the API is unreachable or failed
        """
        if not _NUMBER.fullmatch(number):
            return None

        path = f"{API_URL}/cards/{quote(code.lower(), safe="")}/{quote(number, safe="")}"
        response = _get(path if lang == "en" else f"{path}/{lang}")

        if response.status_code == HTTPStatus.NOT_FOUND:
            return None

        response.raise_for_status()
        cards = to_cards(
            CardGame.MAGIC,
            [response.json()],
            _translate if lang == "en" else _translate_printed,
            lang=lang,
        )

        return cards[0] if cards else None

    def get_legalities(self, ids: list[str]) -> dict[str, MagicCard]:
        """The English name and the legality in each format of printings, by id.

        Args:
            ids (list[str]): Scryfall card ids; one that is not an id is left out
        Returns:
            dict[str, MagicCard]: card by id; an id Scryfall has no card of is missing
        Raises:
            requests.RequestException: the API is unreachable or failed
            ValueError: the answer came in a shape it should not
        """
        found = {}
        valid = [card_id for card_id in ids if _CARD_ID.fullmatch(card_id)]

        for batch in chunks(valid, COLLECTION_LIMIT):
            _PACE.wait()
            response = requests.post(
                f"{API_URL}/cards/collection",
                json={"identifiers": [{"id": card_id} for card_id in batch]},
                headers=_ACCEPT,
                timeout=REQUEST_TIMEOUT_SECONDS,
            )

            response.raise_for_status()

            for card in response.json()["data"]:
                found[card["id"]] = MagicCard(
                    api_id=card["id"], name=card["name"], legalities=card["legalities"]
                )

        return found

    def search_in_set(self, code: str, name: str) -> list[Card]:
        """The printings of a set whose English name is exactly this one

        Args:
            code (str): code of the set
            name (str): English name of the card
        Returns:
            list[Card]: the printings, empty when the set has no card of that name
        Raises:
            requests.RequestException: the API is unreachable or failed
        """
        exact = name.replace('"', "")
        response = _get(
            self._base_url, params={"q": f'!"{exact}" e:{code.lower()}', "unique": "prints"}
        )

        if response.status_code == HTTPStatus.NOT_FOUND:
            return []

        response.raise_for_status()

        return to_cards(CardGame.MAGIC, response.json()["data"], _translate)
