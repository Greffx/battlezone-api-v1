"""
@module: tcgdex client
"""

import requests

from application.domain.enums.card_game import CardGame
from application.domain.models.card import Card
from infrastructure.clients.card_results import REQUEST_TIMEOUT_SECONDS, to_cards

# The REST search of TCGdex answers only id, name and image; the GraphQL on
# the same host brings the type and the set in the same call.
QUERY = """query ($name: String!) {
  cards(filters: { name: $name }) { id name image category set { name } }
}"""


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


class TcgdexClient:
    """TCGdex client, the card API of Pokémon (English cards)"""

    def __init__(self):
        self._base_url = "https://api.tcgdex.net/v2/graphql"

    def search(self, query: str) -> list[Card]:
        """Search Pokémon cards by name

        Args:
            query (str): search term
        Returns:
            list[Card]: cards found, empty when none matches
        Raises:
            requests.RequestException: the API is unreachable or failed
        """
        response = requests.post(
            self._base_url,
            json={"query": QUERY, "variables": {"name": query}},
            timeout=REQUEST_TIMEOUT_SECONDS,
        )

        response.raise_for_status()

        cards = response.json()["data"]["cards"]

        return to_cards(
            CardGame.POKEMON,
            # Pokémon TCG Pocket is a phone game: its cards never reach a table.
            [card for card in cards if "/tcgp/" not in (card.get("image") or "")],
            _translate,
        )
