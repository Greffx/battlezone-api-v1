"""
@module: tcgdex client
"""

import json

import requests

from application.domain.enums.card_game import CardGame
from application.domain.models.card import Card
from infrastructure.clients.card_results import (
    HEADERS,
    REQUEST_TIMEOUT_SECONDS,
    to_cards,
)

# The REST search of TCGdex answers only id, name and image; the GraphQL on
# the same host brings the type and the set in the same call.
QUERY = """query ($name: String!) {
  cards(filters: { name: $name }) { id name image category set { name } }
}"""

# shortcut: a search in another language keeps its first 60 cards, so the
# English lookup that completes them stays one request of 60 fields; page it
# if a search ever needs more than the 60 the deck builder shows.
TRANSLATED_LIMIT = 60


def _is_pocket(image) -> bool:
    """Pokémon TCG Pocket is a phone game: its cards never reach a table."""
    return "/tcgp/" in (image or "")


def _translate(card: dict) -> dict:
    """TCGdex card to the fields of a Card.

    `image` is the base of the address, with no extension, and null on a card
    TCGdex has no picture of.
    """
    image = card.get("image")

    return {
        "api_id": card["id"],
        "name": card["name"],
        "image_url": f"{image}/low.webp" if image else "",
        "type": card["category"],
        "set_name": card["set"]["name"],
    }


def _translate_brief(card: dict, english: dict) -> dict:
    """A card of the REST list in another language, completed by its English twin.

    The list has only id, name and image: the type and the set come from the
    English card of the same id, and so does the picture when the translated
    card has none.
    """
    image = card.get("image") or english.get("image")

    return {
        "api_id": card["id"],
        "name": card["name"],
        "image_url": f"{image}/low.webp" if image and not _is_pocket(image) else "",
        "type": english.get("category") or "",
        "set_name": (english.get("set") or {}).get("name") or "",
        "name_en": english.get("name"),
    }


class TcgdexClient:
    """TCGdex client, the card API of Pokémon, in English or Portuguese"""

    def __init__(self):
        self._base_url = "https://api.tcgdex.net/v2"

    def search(self, query: str, lang: str = "en") -> list[Card]:
        """Search Pokémon cards by name

        Args:
            query (str): search term
            lang (str): "pt" or "en"
        Returns:
            list[Card]: cards found, empty when none matches
        Raises:
            requests.RequestException: the API is unreachable or failed
        """
        if lang != "en":
            return self._search_translated(query, lang)

        cards = self._graphql({"query": QUERY, "variables": {"name": query}})["cards"]

        return to_cards(
            CardGame.POKEMON,
            [card for card in cards if not _is_pocket(card.get("image"))],
            _translate,
        )

    def _search_translated(self, query: str, lang: str) -> list[Card]:
        """Search the REST list of a language, then complete it in English

        The GraphQL answers English only, and the REST list has no type nor
        set: one call for the names and pictures, one for the rest.

        Args:
            query (str): search term
            lang (str): language of the list, as in /v2/<lang>/
        Returns:
            list[Card]: cards found, with the names of that language
        Raises:
            requests.RequestException: the API is unreachable or failed
        """
        response = requests.get(
            f"{self._base_url}/{lang}/cards",
            params={"name": query},
            headers=HEADERS,
            timeout=REQUEST_TIMEOUT_SECONDS,
        )

        response.raise_for_status()

        briefs = [card for card in response.json() if not _is_pocket(card.get("image"))]
        briefs = briefs[:TRANSLATED_LIMIT]

        if not briefs:
            return []

        english = self._english_by_id([card["id"] for card in briefs])

        return to_cards(
            CardGame.POKEMON,
            briefs,
            lambda card: _translate_brief(card, english.get(card["id"]) or {}),
            lang=lang,
        )

    def _english_by_id(self, ids: list[str]) -> dict:
        """The English cards of these ids, in one GraphQL request.

        Args:
            ids (list[str]): card ids, the same in every language
        Returns:
            dict: card by id; an id TCGdex has no English card of is missing
        Raises:
            requests.RequestException: the API is unreachable or failed
        """
        # json.dumps writes an ASCII string literal GraphQL reads as it is,
        # quotes and backslashes escaped.
        fields = "\n".join(
            f"  c{index}: card(id: {json.dumps(card_id)}) "
            "{ id name image category set { name } }"
            for index, card_id in enumerate(ids)
        )
        data = self._graphql({"query": "{\n" + fields + "\n}"})

        return {card["id"]: card for card in data.values() if card}

    def _graphql(self, body: dict) -> dict:
        """Run a GraphQL request and answer its `data`.

        Raises:
            requests.RequestException: the API is unreachable or failed
        """
        response = requests.post(
            f"{self._base_url}/graphql",
            json=body,
            headers=HEADERS,
            timeout=REQUEST_TIMEOUT_SECONDS,
        )

        response.raise_for_status()

        return response.json()["data"]
