"""
@module: card results

What the six card API clients share: the timeout and the rule that turns the
items of an API into the cards the deck builder shows.
"""

import logging
import threading
import time
from typing import Any, Callable, Iterable

from application.domain.enums.card_game import CardGame
from application.domain.models.card import Card
from infrastructure.clients.card_image_client import USER_AGENT
from infrastructure.clients.safe_url import https_host

logger = logging.getLogger(__name__)

REQUEST_TIMEOUT_SECONDS = 10
# Sent on every call: Scryfall answers 400 `generic_user_agent` to the default
# User-Agent of requests, and an API that names its callers is told who we are.
HEADERS = {"User-Agent": USER_AGENT}


def is_image_url(url: Any) -> bool:
    """Whether the address is one a decklist accepts: a safe https URL, by the
    same rule the download uses.

    Args:
        url (Any): image address as the API sent it
    Returns:
        bool: True for an https address on the default port, with a host and
            none of `\\`, `@`, a space or a control character
    """
    return https_host(url) is not None


def to_cards(
    game: CardGame,
    items: Iterable[Any],
    translate: Callable[[Any], dict],
    *,
    lang: str = "en",
) -> list[Card]:
    """Translate the items of an API one by one.

    An item with a missing field, no image or an image address that is not
    https is skipped, and the others go on: one bad card must not empty the
    whole search.

    Args:
        game (CardGame): game the API serves
        items (Iterable[Any]): cards as the API sent them
        translate (Callable[[Any], dict]): item to the fields of a Card
        lang (str): language of the names the API answered
    Returns:
        list[Card]: the cards that translated, in the order of the API
    """
    cards = []

    for item in items:
        try:
            card = Card(game=game, lang=lang, **translate(item))
        except (LookupError, TypeError, AttributeError, ValueError) as exc:
            logger.info("Skipped a %s card the API sent incomplete: %s", game, exc)
            continue

        if is_image_url(card.image_url):
            cards.append(card)

    return cards


class Pace:
    """Spaces the calls to one API across every thread of the process.

    Args:
        interval (float): fewest seconds between two calls
    """

    def __init__(self, interval: float):
        self._interval = interval
        self._lock = threading.Lock()
        self._last = 0.0

    def wait(self) -> None:
        """Hold the caller until the interval since the last call has passed."""
        with self._lock:
            wait = self._last + self._interval - time.monotonic()

            if wait > 0:
                time.sleep(wait)

            self._last = time.monotonic()
