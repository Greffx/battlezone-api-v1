"""
@module: ygoprodeck client
"""

import logging
from http import HTTPStatus
from typing import Iterator

import requests

from application.domain.enums.card_game import CardGame
from application.domain.models.card import Card
from application.domain.models.card_legality import YugiohCard
from infrastructure.clients.card_results import (
    API_ERRORS,
    CATALOG_TIMEOUT_SECONDS,
    HEADERS,
    REQUEST_TIMEOUT_SECONDS,
    CardList,
    Pace,
    chunks,
    in_lots,
    iter_json_array,
    to_cards,
)

logger = logging.getLogger(__name__)

# Half of the 20 per second that gets the server blocked for an hour: an import
# of many new names makes three calls per name, one right after the other.
# shortcut: paced per process, multiply by the uvicorn workers if they grow past one.
MIN_INTERVAL_SECONDS = 0.1
_PACE = Pace(MIN_INTERVAL_SECONDS)
# The ids one banlist request carries, to keep the address short.
BANLIST_BATCH = 50
# The cards one search answers; a search that fills it may have more.
PAGE_SIZE = 60
# The pieces the catalog file is read in.
CHUNK_BYTES = 64 * 1024


def _get(url: str, **kwargs) -> requests.Response:
    """`requests.get`, spaced so the whole process keeps under the YGOPRODeck limit."""
    _PACE.wait()

    return requests.get(url, timeout=REQUEST_TIMEOUT_SECONDS, **kwargs)


def _translate(card: dict) -> dict:
    """YGOPRODeck card to the fields of a Card."""
    images = card.get("card_images") or [{}]
    sets = card.get("card_sets") or [{}]

    return {
        "api_id": str(card["id"]),
        "name": card["name"],
        "image_url": images[0].get("image_url_small") or "",
        "type": card["type"],
        "set_name": sets[0].get("set_name") or "",
        # Only in another language: the English name rides beside the translated one.
        "name_en": card.get("name_en"),
    }


class YgoprodeckClient:
    """YGOPRODeck client, the card API of Yu-Gi-Oh!

    It blocks for an hour whoever goes past 20 requests per second; the card
    cache in front of it is what keeps the deck builder far from that.
    """

    def __init__(self):
        self._base_url = "https://db.ygoprodeck.com/api/v7/cardinfo.php"

    def search(self, query: str, lang: str = "en") -> list[Card]:
        """Search Yu-Gi-Oh! cards whose name contains the term

        In Portuguese only the name changes: the id is the same and the picture
        stays the one of the English edition.

        Args:
            query (str): search term
            lang (str): "pt" or "en"
        An English search is followed by one call for the Portuguese names of
        the cards it found: the ones that have one come back in Portuguese, with
        the English name beside it, so "Dark Magician" shows "Mago Negro".

        Returns:
            list[Card]: up to 60 cards, empty when none matches; complete only
                when the API had no more than it answered
        Raises:
            requests.RequestException: the API is unreachable or failed
        """
        params = {"fname": query, "num": PAGE_SIZE, "offset": 0}

        if lang != "en":
            params["language"] = lang

        response = _get(
            self._base_url,
            params=params,
            headers=HEADERS,
        )

        # No card at all answers 400, which is an answer and not an outage.
        if response.status_code == HTTPStatus.BAD_REQUEST:
            return CardList(complete=True)

        response.raise_for_status()

        items = response.json()["data"]
        cards = CardList(
            to_cards(CardGame.YUGIOH, items, _translate, lang=lang),
            complete=len(items) < PAGE_SIZE,
        )

        if lang != "en" or not cards:
            return cards

        names = self._portuguese_names([card.api_id for card in cards])

        return CardList(
            (
                card.model_copy(
                    update={"name": names[card.api_id], "name_en": card.name, "lang": "pt"}
                )
                if names.get(card.api_id)
                else card
                for card in cards
            ),
            complete=cards.complete,
        )

    def iter_catalog(self, lang: str = "en") -> Iterator[list[Card]]:
        """Every Yu-Gi-Oh! card of a language, a lot at a time

        One request: `cardinfo.php` with no filter answers the whole game (~21 MB in English,
        ~18 MB in Portuguese), read as it downloads and never whole in memory. In Portuguese
        each card carries its English name, which is what the search stores beside it.

        Args:
            lang (str): "en" or "pt"
        Yields:
            list[Card]: a lot of cards, in the order of the answer; a card with no picture
                stays in, with an empty address
        Raises:
            requests.RequestException: the API is unreachable or failed
            ValueError: the answer ends before its list of cards does
        """
        _PACE.wait()

        with requests.get(
            self._base_url,
            params={} if lang == "en" else {"language": lang},
            headers=HEADERS,
            stream=True,
            timeout=CATALOG_TIMEOUT_SECONDS,
        ) as response:
            response.raise_for_status()

            # The `en` list is 20.45 MiB (97% of the 20 MiB of `capped`): it is read as a stream,
            # bounded by lot and by item, and `capped` here would refuse the real load.
            for lot in in_lots(
                iter_json_array(response.iter_content(CHUNK_BYTES), "data"), weighed=True
            ):
                yield to_cards(CardGame.YUGIOH, lot, _translate, lang=lang, allow_no_image=True)

    def get_banlist(self, ids: list[str]) -> dict[str, YugiohCard]:
        """The English name and the TCG banlist status of cards, by id.

        An id of an alternate artwork answers the same card, under both ids.

        Args:
            ids (list[str]): card ids (passcodes)
        Returns:
            dict[str, YugiohCard]: card by id; an id YGOPRODeck has no card of is missing
        Raises:
            requests.RequestException: the API is unreachable or failed
            ValueError: the answer came in a shape it should not
        """
        found = {}

        for batch in chunks(ids, BANLIST_BATCH):
            response = _get(self._base_url, params={"id": ",".join(batch)}, headers=HEADERS)

            # None of the ids is a card: an answer, not an outage.
            if response.status_code == HTTPStatus.BAD_REQUEST:
                continue

            response.raise_for_status()

            for card in response.json()["data"]:
                yugioh = YugiohCard(
                    api_id=str(card["id"]),
                    name=card["name"],
                    ban_tcg=(card.get("banlist_info") or {}).get("ban_tcg"),
                )
                found[yugioh.api_id] = yugioh

                for image in card.get("card_images") or []:
                    found.setdefault(str(image["id"]), yugioh)

        return found

    def _portuguese_names(self, ids: list[str]) -> dict[str, str]:
        """The Portuguese names of these cards, in one call.

        A card with no Portuguese name is left out of the answer, and a failed
        call leaves every card in English: the search still answers.

        Args:
            ids (list[str]): card ids, at most 60
        Returns:
            dict[str, str]: Portuguese name by id
        """
        try:
            response = _get(
                self._base_url,
                params={"id": ",".join(ids), "language": "pt"},
                headers=HEADERS,
            )
            response.raise_for_status()

            return {str(card["id"]): card["name"] for card in response.json()["data"]}
        except API_ERRORS as exc:
            logger.info("Portuguese names of %d cards not found: %s", len(ids), exc)
            return {}
