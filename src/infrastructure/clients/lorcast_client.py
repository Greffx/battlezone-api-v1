"""
@module: lorcast client
"""

import re
from typing import Any, Iterator
from urllib.parse import quote

import requests

from application.domain.enums.card_game import CardGame
from application.domain.models.card import Card
from infrastructure.clients.card_results import (
    HEADERS,
    REQUEST_TIMEOUT_SECONDS,
    CardList,
    Pace,
    capped,
    in_lots,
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


def _set_order(card_set: dict) -> tuple:
    """Where a set stands in the catalog: the numbered sets (1, 2, 3...) before the others
    (promos, D23, Coconut...), each group by release; the sort is stable, so sets released the
    same day stay in the order Lorcast listed them."""
    # The date only orders: `str` keeps a date of the wrong type from stopping the game.
    return (
        not str(card_set["code"]).isdecimal(),
        str(card_set.get("released_at") or "9999-12-31"),
    )


def _collector_order(item: Any) -> tuple:
    """Where a card stands in its set: by collector number, the ones that are not a plain number
    ("4a", "25ja") last, so the base card (88) comes before its Enchanted one (210). A number
    of more than 18 digits is not one: Python refuses to turn thousands of digits into an int."""
    number = str(item.get("collector_number") or "") if isinstance(item, dict) else ""
    plain = number.isdecimal() and len(number) <= 18

    return (not plain, int(number) if plain else 0, number)


def _name_key(name: str) -> str:
    """What makes two names the same card: no case and no double quotes. The prints of a name are
    spelled alike or not ("Down in New Orleans", "Down In New Orleans"), and the Format Coconut
    prints are the plain cards with the name in quotes."""
    return name.casefold().replace('"', "")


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

    def iter_catalog(self, unused_lang: str = "en") -> Iterator[list[Card]]:
        """Every Lorcana name, once: one print for each, as the search shows it

        One request for the list of sets and one per set, 28 in all. A name printed in many sets
        is kept as its first print: the numbered sets before the promos and the like, the older
        set first, and in a set the lower collector number (the base card, not its Enchanted).
        Two names are one when they differ only in case or in double quotes (`_name_key`); the
        card is stored with the name its winning print spells.
        That is the print the deck builder and an import take. A print with no picture does not
        take the place of one with it: it waits, and is yielded at the end only if no print of
        the name has a picture. A card with no picture stays in, with an empty address.

        Args:
            unused_lang (str): the language of the catalog, English, the only one of Lorcast
        Yields:
            list[Card]: up to a thousand cards of a set, in the order above; no name comes twice
        Raises:
            requests.RequestException: the API is unreachable or failed
            ValueError: the answer is not a list of cards, or is longer than `MAX_BODY_BYTES`
        """
        sets = self._get(f"{API_URL}/sets")["results"]
        seen = set()
        waiting = {}

        for card_set in sorted(sets, key=_set_order):
            code = quote(str(card_set["code"]), safe="")
            cards = self._get(f"{API_URL}/sets/{code}/cards")

            if not isinstance(cards, list):
                raise ValueError(f"Lorcast answered {type(cards).__name__}, not a list of cards.")

            parsed = to_cards(
                CardGame.LORCANA, sorted(cards, key=_collector_order), _translate,
                allow_no_image=True,
            )
            fresh = CardList()
            held = 0

            for card in parsed:
                key = _name_key(card.name)

                if key in seen:
                    continue

                if card.image_url:
                    seen.add(key)
                    fresh.append(card)
                elif key not in waiting:
                    waiting[key] = card
                    held += 1

            # Held back counts toward the ceiling: a source of only nameless pictures never
            # fills a lot, and `waiting` would grow without end.
            fresh.skipped = parsed.skipped + held

            yield from self._lots(fresh)

        yield from self._lots(
            CardList(card for key, card in waiting.items() if key not in seen)
        )

    @staticmethod
    def _lots(cards: CardList) -> Iterator[CardList]:
        """The cards in lots of the size of a commit; the discarded items are counted in the
        first lot, and a set of only discarded ones still yields that one."""
        lots = [CardList(lot) for lot in in_lots(cards)]

        if cards.skipped:
            lots = lots or [CardList()]
            lots[0].skipped = cards.skipped

        yield from lots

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
            ValueError: the body is longer than `MAX_BODY_BYTES`
        """
        _PACE.wait()
        response = capped(
            requests.get(
                url, params=params, headers=HEADERS, timeout=REQUEST_TIMEOUT_SECONDS, stream=True
            )
        )

        response.raise_for_status()

        return response.json()
