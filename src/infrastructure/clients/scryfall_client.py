"""
@module: scryfall client
"""

import gzip
import json
import re
from http import HTTPStatus
from typing import Iterator, Optional
from urllib.parse import quote

import requests

from application.domain.enums.card_game import CardGame
from application.domain.models.card import Card
from application.domain.models.card_legality import MagicCard
from infrastructure.clients.safe_url import https_host
from infrastructure.clients.card_results import (
    CATALOG_TIMEOUT_SECONDS,
    HEADERS,
    REQUEST_TIMEOUT_SECONDS,
    CardList,
    Pace,
    capped,
    chunks,
    Weighed,
    in_lots,
    to_cards,
)

API_URL = "https://api.scryfall.com"
# The file with one card per name (an "oracle card"), ~25 MB gzipped, one JSON object a line.
BULK_URL = f"{API_URL}/bulk-data/oracle_cards"
# The file is served from this domain (the entry of bulk-data names the address): an address
# anywhere else is not followed, and neither is a redirect.
BULK_DOMAIN = "scryfall.io"
# A card of the file is a few KB; a line past this is a file that is not one.
MAX_LINE_BYTES = 1024 * 1024
# What Scryfall's own search leaves out unless asked for (`include_extras`): cards that are
# not played in a deck. The bulk file has them all; they stay out of the catalog, so the
# local search does not show Jace's art card or a Goblin token to a player building a deck.
# shortcut: the layouts are the ones measured on 07/11/2026; a new extra layout would enter the
# catalog until it is added here.
EXTRA_LAYOUTS = frozenset(
    {
        "art_series",
        "token",
        "double_faced_token",
        "emblem",
        "planar",
        "scheme",
        "vanguard",
        "front_card",
    }
)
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


def _json_lines(unzipped) -> Iterator[Weighed]:
    """The cards of a JSON Lines file, one at a time, a line never read past `MAX_LINE_BYTES`.

    Args:
        unzipped: the file, opened for reading bytes
    Yields:
        Weighed: each card and the bytes of its line; a blank line is a `None` card, which the
            lot counts as discarded (a file of blank lines reaches the ceiling, not the deadline)
    Raises:
        ValueError: a line is longer than `MAX_LINE_BYTES` (a compressed file of a few KB can
            hold hundreds of MB with no line break, which is the memory of a process)
    """
    while line := unzipped.readline(MAX_LINE_BYTES + 1):
        if len(line) > MAX_LINE_BYTES:
            raise ValueError(f"A line of the oracle file is longer than {MAX_LINE_BYTES} bytes.")

        yield Weighed(json.loads(line) if line.strip() else None, len(line))


def _is_extra(card: dict) -> bool:
    """Whether the card is of a layout that is not a card of the game (a token, an art card...).

    A layout that is not a text is none of them: the card goes on to `to_cards`, which takes
    it or leaves it out."""
    layout = card.get("layout")

    return isinstance(layout, str) and layout in EXTRA_LAYOUTS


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

    def iter_catalog(self, unused_lang: str = "en") -> Iterator[list[Card]]:
        """Every Magic card, one per name, a lot at a time

        Two requests: the bulk-data entry, then the file it points to, read as it
        downloads (never whole in memory). Only English: the file has no Portuguese,
        and a Portuguese search keeps going to the API. The extras (tokens, art cards,
        emblems...) stay out, and a card with no picture stays in, with an empty address.

        Args:
            unused_lang (str): the language of the catalog, English, the only one of the file
        Yields:
            list[Card]: a lot of cards, in the order of the file
        Raises:
            requests.RequestException: the API is unreachable or failed
            ValueError: Scryfall names no JSON Lines file, or one outside its own domain, the
                answer is a redirect, or a line of the file is longer than `MAX_LINE_BYTES`
            EOFError: the download ends before the file does
        """
        _PACE.wait()
        entry = requests.get(
            BULK_URL, headers=_ACCEPT, timeout=REQUEST_TIMEOUT_SECONDS, stream=True
        )

        entry.raise_for_status()
        entry = capped(entry)
        url = entry.json().get("jsonl_download_uri")

        if not url:
            raise ValueError("Scryfall names no JSON Lines file for the oracle cards.")

        host = https_host(url)

        if not host or not (host == BULK_DOMAIN or host.endswith(f".{BULK_DOMAIN}")):
            raise ValueError(f"Scryfall names a file outside {BULK_DOMAIN}: {url[:80]!r}.")

        with requests.get(
            url,
            headers=HEADERS,
            stream=True,
            allow_redirects=False,
            timeout=CATALOG_TIMEOUT_SECONDS,
        ) as response:
            response.raise_for_status()

            if response.status_code != HTTPStatus.OK:
                raise ValueError(f"The oracle file answered {response.status_code}, not 200.")

            with gzip.GzipFile(fileobj=response.raw) as unzipped:
                # The lots are cut before the extras go, and the extras count as discarded: a
                # file of nothing else reaches the ceiling of the service instead of going on.
                for lot in in_lots(_json_lines(unzipped), weighed=True):
                    kept = [card for card in lot if isinstance(card, dict) and not _is_extra(card)]
                    parsed = to_cards(CardGame.MAGIC, kept, _translate, allow_no_image=True)
                    parsed.skipped += len(lot) - len(kept)

                    yield parsed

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
