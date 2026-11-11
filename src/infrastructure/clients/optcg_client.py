"""
@module: optcg client
"""

from http import HTTPStatus
from typing import Iterator, Optional
from urllib.parse import quote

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

# OPTCG publishes no limit; 10 calls a second is a polite pace, and an
# import asks one name after the other.
# shortcut: paced per process, multiply by the uvicorn workers if they grow past one.
MIN_INTERVAL_SECONDS = 0.1
_PACE = Pace(MIN_INTERVAL_SECONDS)

# optcgapi.com splits the catalog in three lists, and each one searches by
# name: there is no need to download the whole catalog.
CATALOGS = ("sets", "decks", "promos")
# The whole of each list in one request (checked on 07/11/2026: 3743 + 626 + 1082 printings,
# a superset of the three name searches): sets, starter decks and promos, as above.
FULL_LISTS = ("allSetCards/", "allSTCards/", "allPromos/")
# The most different printings the lists may hold: the ceiling of the catalog service for the
# language (CATALOG_CEILING_FACTOR * CATALOG_MIN_SIZE of One Piece, 4 * 2,500), twice the 5,016 of
# 07/11/2026. A source that goes on is stopped here, before the printings fill the memory.
MAX_PRINTINGS = 10_000


def _translate(card: dict) -> dict:
    """optcgapi card to the fields of a Card.

    `card_image_id` is unique per printing (the parallel one ends in `_p1`),
    while `card_set_id` repeats.
    """
    return {
        "api_id": card["card_image_id"],
        "name": card["card_name"],
        # None on a card with no picture, which only the catalog keeps.
        "image_url": card.get("card_image") or "",
        "type": card["card_type"],
        "set_name": card["set_name"],
    }


class OptcgClient:
    """optcgapi.com client, the card API of One Piece: sets, starter decks and promos"""

    def __init__(self):
        self._base_url = "https://optcgapi.com/api"

    def search(self, query: str) -> list[Card]:
        """Search One Piece cards by name in the three lists

        Args:
            query (str): search term
        Returns:
            list[Card]: cards found, one per printing; complete, the three lists
                answer every match
        Raises:
            requests.RequestException: the API is unreachable or failed
        """
        items = []

        for catalog in CATALOGS:
            items.extend(self._search_catalog(catalog, query))

        # The same printing can sit in more than one list: the last one wins
        # and keeps the place of the first, like the screen did.
        cards = to_cards(CardGame.ONE_PIECE, items, _translate)

        return CardList({card.api_id: card for card in cards}.values(), complete=True)

    def _read_list(self, path: str) -> list:
        """One of the full lists of the API, read whole.

        Args:
            path (str): path of the list after the base address (see `FULL_LISTS`)
        Returns:
            list: the items as the API sent them
        Raises:
            requests.RequestException: the API is unreachable or failed, a 404 included
            ValueError: the answer is longer than `MAX_BODY_BYTES`, or is not a JSON list
        """
        _PACE.wait()
        response = capped(
            requests.get(
                f"{self._base_url}/{path}",
                headers=HEADERS,
                timeout=CATALOG_TIMEOUT_SECONDS,
                stream=True,
            )
        )

        response.raise_for_status()
        items = response.json()

        if not isinstance(items, list):
            raise ValueError(f"optcgapi answered {type(items).__name__}, not a list.")

        return items

    def iter_catalog(self, unused_lang: str = "en") -> Iterator[CardList]:
        """Every One Piece printing, in lots

        Three requests, one for each list of the API: the sets, the starter decks and the
        promos. A printing in more than one list is one card, the last list winning and the
        place of the first kept, as in the search (the 5451 rows of the lists are 5009
        printings on 07/11/2026), except that one with no picture never replaces one with a
        picture. A card with no picture stays in, with an empty address.
        The printings are held until the last list has come (the lists themselves are not: each
        one is let go before the next is asked for), and they are never more than `MAX_PRINTINGS`.

        Args:
            unused_lang (str): the language of the catalog, English, the only one of the API
        Yields:
            CardList: the printings, a lot of a thousand at a time
        Raises:
            requests.RequestException: the API is unreachable or failed, a 404 included:
                a list that is gone must not make a smaller catalog look complete
            ValueError: a list is not a JSON list, or the lists hold more than `MAX_PRINTINGS`
                different printings
        """
        printings = {}

        for path in FULL_LISTS:
            # The list is read by a call of its own, so it is gone (with its answer) before the
            # next one is asked for: three lists of 19 MiB are never in memory together.
            for card in to_cards(
                CardGame.ONE_PIECE, self._read_list(path), _translate, allow_no_image=True
            ):
                kept = printings.get(card.api_id)

                # A promo with no picture never takes the place of the card that has one
                # (the search dropped it); between two with a picture the last one wins.
                if not (kept and kept.image_url and not card.image_url):
                    printings[card.api_id] = card

            if len(printings) > MAX_PRINTINGS:
                raise ValueError(
                    f"optcgapi has {len(printings)} printings after {path!r}: "
                    f"more than {MAX_PRINTINGS}."
                )

        yield from in_lots(printings.values())

    def get_card(self, code: str) -> Optional[Card]:
        """One printing by its card code, in the list that has it

        Args:
            code (str): code of the card (`OP01-001`, `ST01-001`, `P-001`)
        Returns:
            Optional[Card]: the printing whose image id is the code; the first
                one when the code only has other printings (a promo is `P-001_pr12`);
                None when no list has the code
        Raises:
            requests.RequestException: the API is unreachable or failed
        """
        for catalog in CATALOGS:
            items = self._get(f"{catalog}/card/{quote(code, safe="")}/")

            if items:
                exact = [item for item in items if item.get("card_image_id") == code]
                cards = to_cards(CardGame.ONE_PIECE, exact or items, _translate)

                return cards[0] if cards else None

        return None

    def _get(self, path: str) -> list:
        """GET a path of the API, empty when it answers 404

        Args:
            path (str): path after the base address
        Returns:
            list: cards as the API sent them
        Raises:
            requests.RequestException: the API is unreachable or failed
        """
        _PACE.wait()
        response = capped(
            requests.get(
                f"{self._base_url}/{path}",
                headers=HEADERS,
                timeout=REQUEST_TIMEOUT_SECONDS,
                stream=True,
            )
        )

        # No such code in that list answers 404, which is an answer and not an outage.
        if response.status_code == HTTPStatus.NOT_FOUND:
            return []

        response.raise_for_status()

        return response.json()

    def _search_catalog(self, catalog: str, query: str) -> list:
        """Search one of the three lists

        Args:
            catalog (str): sets, decks or promos
            query (str): search term
        Returns:
            list: cards as the API sent them, empty when none matches
        Raises:
            requests.RequestException: the API is unreachable or failed
        """
        _PACE.wait()
        response = capped(
            requests.get(
                f"{self._base_url}/{catalog}/filtered/",
                params={"card_name": query},
                headers=HEADERS,
                timeout=REQUEST_TIMEOUT_SECONDS,
                stream=True,
            )
        )

        # No card in that list answers 404, which is an answer and not an outage.
        if response.status_code == HTTPStatus.NOT_FOUND:
            return []

        response.raise_for_status()

        return response.json()
