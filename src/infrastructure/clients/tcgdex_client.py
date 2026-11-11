"""
@module: tcgdex client
"""

import json
import logging
from datetime import date
from http import HTTPStatus
from typing import Iterator, Optional
from urllib.parse import quote

import requests
from pydantic import BaseModel

from application.domain.enums.card_game import CardGame
from application.domain.models.card import Card, fold, normalize_regulation_mark
from application.domain.models.card_legality import PokemonPrinting
from infrastructure.clients.card_results import (
    HEADERS,
    MAX_FIELD_LENGTH,
    MAX_IMAGE_URL_LENGTH,
    REQUEST_TIMEOUT_SECONDS,
    CardList,
    Pace,
    capped,
    chunks,
    in_lots,
    lots_with_skipped,
    to_cards,
)

logger = logging.getLogger(__name__)

# The REST search of TCGdex answers only id, name and image; the GraphQL on
# the same host brings the type and the set in the same call.
QUERY = """query ($name: String!) {
  cards(filters: { name: $name }) { id name image category set { name } }
}"""

# Every card of the game, a page at a time: TCGdex answers the filter on an empty name
# with all of them, and takes up to 30000 cards to a page. At 10000 the whole catalog is
# three answers of about 1.4 MB, the Portuguese list is one, and nothing is cut.
# shortcut: leans on the empty name matching every card; use the sets if TCGdex stops it.
CATALOG_PAGE = 10000
CATALOG_QUERY = """query ($page: Int!, $size: Int!) {
  cards(
    filters: { name: "" }
    pagination: { page: $page, itemsPerPage: $size }
    sort: { field: "id", order: "ASC" }
  ) { id name image category regulationMark set { id name } }
}"""
# The editions of Pokémon TCG Pocket, a phone game whose cards never reach a table. A
# Pocket card with a picture says so in the address; one with none is told by its edition.
POCKET_SERIE = "en/series/tcgp"
# Every edition with the day it came out, in one request: a card nested in the GraphQL
# carries no date of its edition, so the dates are matched by the id of the edition.
EDITIONS_QUERY = "{ sets { id releaseDate } }"
# A page of the catalog is megabytes, not the few kilobytes of a search.
CATALOG_TIMEOUT_SECONDS = 60
# The whole catalog is three pages; a server that ignores `page`, or answers
# pages that never end, is stopped here instead of looping with the lock held.
MAX_CATALOG_PAGES = 50

# Kept alive between calls: an import asks for one card at a time, and a new
# TLS connection per call costs four times the call itself.
_SESSION = requests.Session()
# TCGdex publishes no limit; 20 calls a second keeps an import of a whole
# list from hammering it, with English and Portuguese asked at once.
# shortcut: paced per process, multiply by the uvicorn workers if they grow past one.
MIN_INTERVAL_SECONDS = 0.05
_PACE = Pace(MIN_INTERVAL_SECONDS)


def _send(method: str, url: str, **kwargs) -> requests.Response:
    """Every call to TCGdex: spaced, on the session kept alive.

    Args:
        method (str): "get" or "post"
        url (str): address
        **kwargs: arguments of the requests call
    Returns:
        requests.Response: the answer, its body read (at most `MAX_BODY_BYTES`)
    Raises:
        ValueError: the body is longer than that
    """
    _PACE.wait()

    return capped(getattr(_SESSION, method)(url, stream=True, **kwargs))


class TcgdexSet(BaseModel):
    """An edition of TCGdex: its official code, when it has one, and its cards."""

    id: str
    name: str
    code: Optional[str] = None
    # (id, English name) of every card, in the order of the edition.
    cards: list[tuple[str, str]] = []


# shortcut: a search in another language keeps its first 60 cards, so the
# English lookup that completes them stays one request of 60 fields; page it
# if a search ever needs more than the 60 the deck builder shows.
TRANSLATED_LIMIT = 60

# What the format check reads of a printing, and how many are asked in a
# request: one alias per card, as the import does.
LEGALITY_FIELDS = "id name category regulationMark energyType legal { standard expanded }"
LEGALITY_BATCH = 50


def _is_pocket(image) -> bool:
    """Pokémon TCG Pocket is a phone game: its cards never reach a table."""
    return "/tcgp/" in (image or "")


def _to_date(value) -> Optional[date]:
    """The day of an edition as TCGdex writes it (2024-11-08), None when it has none or is odd."""
    try:
        return date.fromisoformat(value)
    except (TypeError, ValueError):
        return None


def _text(value, limit: int):
    """A text cut one character past `limit` (still too long to be stored); None for a non-text."""
    return value[: limit + 1] if isinstance(value, str) else None


def _lean(card: dict, released: dict, pocket_sets: set[str]) -> dict:
    """The little of a card the Portuguese catalog reads, so a page of fat cards is not kept.

    Args:
        card (dict): the card as the GraphQL answered it; an item that is not an object is read
            as `{}`: no id, so it is not kept and `to_cards` leaves it out
        released (dict): the day each edition came out, by id of the edition
        pocket_sets (set[str]): the ids of the editions of Pokémon TCG Pocket
    Returns:
        dict: id, name, image, category, regulation mark, edition (id and name) and the day it
            came out, the texts cut at the longest a card may have plus one and whatever is not a
            text None; with `"pocket": True` for a card of Pokémon TCG Pocket, by its picture or
            by its edition
    """
    card = card if isinstance(card, dict) else {}
    edition = card.get("set")
    edition = edition if isinstance(edition, dict) else {}
    lean = {
        "id": _text(card.get("id"), MAX_FIELD_LENGTH),
        "name": _text(card.get("name"), MAX_FIELD_LENGTH),
        "image": _text(card.get("image"), MAX_IMAGE_URL_LENGTH),
        "category": _text(card.get("category"), MAX_FIELD_LENGTH),
        "regulationMark": _text(card.get("regulationMark"), MAX_FIELD_LENGTH),
        "set": {
            "id": _text(edition.get("id"), MAX_FIELD_LENGTH),
            "name": _text(edition.get("name"), MAX_FIELD_LENGTH),
        },
    }
    lean["released_on"] = released.get(lean["set"]["id"])

    if _is_pocket(lean["image"]) or lean["set"]["id"] in pocket_sets:
        lean["pocket"] = True

    return lean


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


def _printing(card: dict) -> PokemonPrinting:
    """TCGdex card to the facts of the format check."""
    return PokemonPrinting(
        api_id=card["id"],
        name=card["name"],
        category=card["category"],
        mark=card.get("regulationMark"),
        energy_type=card.get("energyType"),
        legal={key: bool(value) for key, value in (card.get("legal") or {}).items()},
    )


class TcgdexClient:
    """TCGdex client, the card API of Pokémon, in English or Portuguese"""

    def __init__(self):
        self._base_url = "https://api.tcgdex.net/v2"
        # The English cards of the catalog run in course, which the Portuguese list is
        # completed from: `iter_catalog("en")` fills it and `iter_catalog("pt")` reads it.
        self._catalog_english: dict = {}

    def iter_catalog(self, lang: str = "en") -> Iterator[list[Card]]:
        """Every card of the game in a language, as the catalog job asks every client

        English first: the Portuguese catalog is completed from the English cards the
        English run kept.

        Args:
            lang (str): "en" or "pt"
        Yields:
            list[Card]: the cards in lots of a thousand; only the lots of `en` are `CardList`s,
                where `skipped` is how many items of the answer were left out (the first lot of
                a page carries it); the Portuguese lots are plain lists
        Raises:
            requests.RequestException: the API is unreachable or failed
            ValueError: the language is neither, the Portuguese comes before the English,
                or TCGdex answered what it should not
        """
        if lang == "en":
            self._catalog_english = {}

            for page in self.iter_catalog_en(self._catalog_english):
                yield from lots_with_skipped(page)
        elif lang == "pt" and self._catalog_english:
            yield from in_lots(self.get_catalog_pt(self._catalog_english))
        else:
            raise ValueError(f"No Pokémon catalog in {lang!r}, or the English one was not read.")

    def search(self, query: str, lang: str = "en") -> list[Card]:
        """Search Pokémon cards by name

        Args:
            query (str): search term
            lang (str): "pt" or "en"
        Returns:
            list[Card]: cards found, empty when none matches; complete in English,
                where TCGdex answers every match, and in Portuguese only up to 60
        Raises:
            requests.RequestException: the API is unreachable or failed
        """
        if lang != "en":
            return self._search_translated(query, lang)

        cards = self._graphql({"query": QUERY, "variables": {"name": query}})["cards"]

        return CardList(
            to_cards(
                CardGame.POKEMON,
                [card for card in cards if not _is_pocket(card.get("image"))],
                _translate,
            ),
            complete=True,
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
        response = _send(
            "get",
            f"{self._base_url}/{lang}/cards",
            params={"name": query},
            headers=HEADERS,
            timeout=REQUEST_TIMEOUT_SECONDS,
        )

        response.raise_for_status()

        found = [card for card in response.json() if not _is_pocket(card.get("image"))]
        briefs = found[:TRANSLATED_LIMIT]

        if not briefs:
            return CardList(complete=True)

        english = self._english_by_id([card["id"] for card in briefs])

        return CardList(
            to_cards(
                CardGame.POKEMON,
                briefs,
                lambda card: _translate_brief(card, english.get(card["id"]) or {}),
                lang=lang,
            ),
            complete=len(found) <= TRANSLATED_LIMIT,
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

    def _pocket_sets(self) -> set[str]:
        """The ids of the editions of Pokémon TCG Pocket

        Returns:
            set[str]: edition ids; empty, with a warning, when TCGdex has no such serie
        Raises:
            requests.RequestException: the API is unreachable or failed
        """
        response = self._get(POCKET_SERIE)

        if response is None:
            logger.warning(
                "TCGdex has no %s: the Pocket cards with no picture will enter the catalog.",
                POCKET_SERIE,
            )

            return set()

        return {item["id"] for item in response.json()["sets"]}

    def _release_dates(self) -> dict[str, Optional[date]]:
        """The day each edition came out

        Returns:
            dict[str, Optional[date]]: by id of the edition; None for one with no date
        Raises:
            requests.RequestException: the API is unreachable or failed
            ValueError: the answer carries no data, or no edition at all
        """
        editions = self._graphql({"query": EDITIONS_QUERY}, timeout=CATALOG_TIMEOUT_SECONDS)["sets"]

        if not editions:
            raise ValueError("TCGdex answered no editions.")

        return {item["id"]: _to_date(item.get("releaseDate")) for item in editions}

    def iter_catalog_en(self, english: dict) -> Iterator[CardList]:
        """Every English card of the game, one GraphQL page at a time

        The pocket cards stay out, as in the search; the cards with no picture
        stay in, with an empty address. A page is requested only when the caller
        asks for the next one, and the last one is the empty page: a short page
        is no sign of the end, since TCGdex may cut the size of a page.

        Args:
            english (dict): filled with every card TCGdex answered, by id, with only what the
                Portuguese catalog reads of it (see `_lean`: the texts cut, nothing else kept);
                the ones of Pocket carry `"pocket": True`, and each carries the day its edition
                came out as `"released_on"` (a date, or None)
        Yields:
            CardList: the cards of a page, in the order of the id; `skipped` is how many cards
                of the page are not among them (Pocket and invalid ones)
        Raises:
            requests.RequestException: the API is unreachable or failed
            ValueError: the answer carries no data (a GraphQL error), a page has more cards than
                the `CATALOG_PAGE` asked, or the pages do not end within MAX_CATALOG_PAGES
        """
        pocket_sets = self._pocket_sets()
        released = self._release_dates()

        for page in range(1, MAX_CATALOG_PAGES + 1):
            cards = self._graphql(
                {"query": CATALOG_QUERY, "variables": {"page": page, "size": CATALOG_PAGE}},
                timeout=CATALOG_TIMEOUT_SECONDS,
            )["cards"]

            if not cards:
                return

            # Pages are asked at `CATALOG_PAGE`: a page with more cards is a source that ignored
            # the size, and its items are not kept (or read) one by one.
            if len(cards) > CATALOG_PAGE:
                raise ValueError(
                    f"TCGdex answered {len(cards)} cards to a page of {CATALOG_PAGE} (page {page})."
                )

            kept = []
            total = len(cards)

            for card in cards:
                lean = _lean(card, released, pocket_sets)

                if lean["id"] is not None:
                    english[lean["id"]] = lean

                if not lean.get("pocket"):
                    kept.append(lean)

            # The page is megabytes and the next one is requested while this one is yielded.
            del cards

            parsed = to_cards(
                CardGame.POKEMON,
                kept,
                lambda card: {
                    **_translate(card),
                    "released_on": card["released_on"],
                    "regulation_mark": normalize_regulation_mark(card.get("regulationMark")),
                },
                allow_no_image=True,
            )
            # Every card of the page that did not become a row counts toward the ceiling of
            # the service: the Pocket ones and the invalid ones too, or a source of only
            # those would pile up in `english` with no limit.
            parsed.skipped = total - len(parsed)

            yield parsed

        raise ValueError(f"TCGdex catalog goes on after {MAX_CATALOG_PAGES} pages.")

    def get_catalog_pt(self, english: dict) -> list[Card]:
        """Every Portuguese card of the game, in one request

        The list has only the id, the name and the picture: the rest comes from
        the English card of the same id, as in the search, and so does the
        picture of a card that has none in Portuguese. A card with none in either
        stays, with an empty address; one whose English card is of Pocket is out.

        Args:
            english (dict): the English cards by id, as `iter_catalog_en` filled it
        Returns:
            list[Card]: the cards, with the Portuguese name and the English one beside
        Raises:
            requests.RequestException: the API is unreachable or failed
            ValueError: TCGdex has no Portuguese list
        """
        response = self._get("pt/cards", timeout=CATALOG_TIMEOUT_SECONDS)

        if response is None:
            raise ValueError("TCGdex has no Portuguese catalog.")

        return to_cards(
            CardGame.POKEMON,
            [
                card
                for card in response.json()
                if not _is_pocket(card.get("image"))
                and not (english.get(card["id"]) or {}).get("pocket")
            ],
            lambda card: {
                **_translate_brief(card, english.get(card["id"]) or {}),
                "released_on": (english.get(card["id"]) or {}).get("released_on"),
                "regulation_mark": normalize_regulation_mark(
                    (english.get(card["id"]) or {}).get("regulationMark")
                ),
            },
            lang="pt",
            allow_no_image=True,
        )

    def _graphql(self, body: dict, *, timeout: int = REQUEST_TIMEOUT_SECONDS) -> dict:
        """Run a GraphQL request and answer its `data`.

        Raises:
            requests.RequestException: the API is unreachable or failed
            ValueError: the answer carries no data (a GraphQL error)
        """
        response = _send(
            "post",
            f"{self._base_url}/graphql",
            json=body,
            headers=HEADERS,
            timeout=timeout,
        )

        response.raise_for_status()
        data = response.json()["data"]

        # A GraphQL error answers `"data": null`; a caller reading it as a
        # dict would raise AttributeError, which no one maps to a 502.
        if not isinstance(data, dict):
            raise ValueError("TCGdex answered no data.")

        return data

    def get_card(self, card_id: str, lang: str = "en") -> Optional[Card]:
        """One card by its id, in a language

        Args:
            card_id (str): id on TCGdex, the edition and the number (`sv06-128`)
            lang (str): "en" or "pt"
        Returns:
            Optional[Card]: the card, None when TCGdex has none of that id in
                the language; its image is empty when TCGdex has no picture
        Raises:
            requests.RequestException: the API is unreachable or failed
            ValueError: the card came incomplete
        """
        response = self._get(f"{lang}/cards/{quote(card_id, safe="")}")

        if response is None:
            return None

        card = response.json()
        image = card.get("image")

        if _is_pocket(image):
            return None

        return Card(
            game=CardGame.POKEMON,
            lang=lang,
            api_id=card["id"],
            name=card["name"],
            image_url=f"{image}/low.webp" if image else "",
            type=card.get("category") or "",
            set_name=(card.get("set") or {}).get("name") or "",
        )

    def get_printings(self, ids: list[str]) -> dict[str, PokemonPrinting]:
        """What TCGdex says of each printing for the format check, in English.

        Args:
            ids (list[str]): card ids (`sv06-128`)
        Returns:
            dict[str, PokemonPrinting]: printing by id; an id TCGdex has no card of is missing
        Raises:
            requests.RequestException: the API is unreachable or failed
            ValueError: the answer came in a shape it should not
        """
        found = {}

        for batch in chunks(ids, LEGALITY_BATCH):
            fields = "\n".join(
                f"  c{index}: card(id: {json.dumps(card_id)}) {{ {LEGALITY_FIELDS} }}"
                for index, card_id in enumerate(batch)
            )
            data = self._graphql({"query": "{\n" + fields + "\n}"})

            for card in data.values():
                if card:
                    found[card["id"]] = _printing(card)

        return found

    def get_legal_names(self, names: list[str], key: str) -> set[str]:
        """The English names that have a printing legal in a format.

        The name search of TCGdex matches names that contain the term, so the
        names are compared whole here.

        Args:
            names (list[str]): English names of the cards
            key (str): format on TCGdex (`standard`, `expanded`)
        Returns:
            set[str]: folded names with at least one legal printing
        Raises:
            requests.RequestException: the API is unreachable or failed
            ValueError: the answer came in a shape it should not
        """
        wanted = {fold(name) for name in names}
        legal = set()

        for batch in chunks(names, LEGALITY_BATCH):
            fields = "\n".join(
                f"  n{index}: cards(filters: {{ name: {json.dumps(name)} }}) "
                "{ name legal { standard expanded } }"
                for index, name in enumerate(batch)
            )
            data = self._graphql({"query": "{\n" + fields + "\n}"})

            for cards in data.values():
                legal.update(
                    fold(card["name"])
                    for card in cards or []
                    if fold(card["name"]) in wanted and (card.get("legal") or {}).get(key)
                )

        return legal

    def list_set_ids(self) -> list[str]:
        """The ids of every edition, oldest first, as TCGdex lists them

        Returns:
            list[str]: edition ids
        Raises:
            requests.RequestException: the API is unreachable or failed
        """
        response = self._get("en/sets")

        return [] if response is None else [item["id"] for item in response.json()]

    def get_set(self, set_id: str) -> Optional[TcgdexSet]:
        """One edition with its official code and its cards, in English

        Args:
            set_id (str): id of the edition on TCGdex
        Returns:
            Optional[TcgdexSet]: the edition, None when there is no such one
        Raises:
            requests.RequestException: the API is unreachable or failed
        """
        response = self._get(f"en/sets/{quote(set_id, safe="")}")

        if response is None:
            return None

        item = response.json()

        return TcgdexSet(
            id=item["id"],
            name=item["name"],
            code=(item.get("abbreviation") or {}).get("official"),
            cards=[(card["id"], card["name"]) for card in item.get("cards") or []],
        )

    def _get(
        self, path: str, *, timeout: int = REQUEST_TIMEOUT_SECONDS
    ) -> Optional[requests.Response]:
        """GET a path of the REST API, None when it answers 404.

        Raises:
            requests.RequestException: the API is unreachable or failed
        """
        response = _send("get", f"{self._base_url}/{path}", headers=HEADERS, timeout=timeout)

        if response.status_code == HTTPStatus.NOT_FOUND:
            return None

        response.raise_for_status()

        return response
