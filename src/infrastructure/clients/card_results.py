"""
@module: card results

What the six card API clients share: the timeout and the rule that turns the
items of an API into the cards the deck builder shows.
"""

import logging
import threading
import time
from typing import Any, Callable, Iterable, Optional

import requests

from application.domain.enums.card_game import CardGame
from application.domain.models.card import Card
from infrastructure.clients.card_image_client import USER_AGENT
from infrastructure.clients.safe_url import https_host

logger = logging.getLogger(__name__)

REQUEST_TIMEOUT_SECONDS = 10
# A body of the wrong shape is a failed answer as much as a 500 is: what a
# caller of a card API catches to treat the API as down.
API_ERRORS = (requests.RequestException, ValueError, LookupError, TypeError)

# Sent on every call: Scryfall answers 400 `generic_user_agent` to the default
# User-Agent of requests, and an API that names its callers is told who we are.
HEADERS = {"User-Agent": USER_AGENT}


def chunks(items: list, size: int) -> list[list]:
    """The list cut into pieces of at most `size`, in order.

    Args:
        items (list): what to cut
        size (int): most items of a piece
    Returns:
        list[list]: the pieces, none when there are no items
    """
    return [items[start : start + size] for start in range(0, len(items), size)]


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


class CardList(list):
    """The cards an API answered, and whether they are every card of the term.

    A plain list stands for "not known to be complete": a search the API cut
    (a page, a limit) must never be taken for the whole answer.

    Args:
        cards (Iterable[Card]): the cards
        complete (bool): True when the API answered all of them, not a first page
    """

    def __init__(self, cards: Iterable[Card] = (), *, complete: bool = False):
        super().__init__(cards)
        self.complete = complete


def to_cards(
    game: CardGame,
    items: Iterable[Any],
    translate: Callable[[Any], dict],
    *,
    lang: str = "en",
    allow_no_image: bool = False,
) -> list[Card]:
    """Translate the items of an API one by one.

    An item with a missing field, no image or an image address that is not
    https is skipped, and the others go on: one bad card must not empty the
    whole search. The catalog of a game keeps the card with no picture (an empty
    address, which the screen shows as its name in a frame), but never one with
    an address that is not https.

    Args:
        game (CardGame): game the API serves
        items (Iterable[Any]): cards as the API sent them
        translate (Callable[[Any], dict]): item to the fields of a Card
        lang (str): language of the names the API answered
        allow_no_image (bool): keep a card whose image address is empty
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

        if is_image_url(card.image_url) or (allow_no_image and card.image_url == ""):
            cards.append(card)

    return cards


class QueueFull(requests.RequestException):
    """The wait for the pace of an API is longer than the caller may be kept: try again later.

    A `RequestException` on purpose: for the services it is one more way the card API
    is unavailable (502 `card_api_unavailable`), and it is raised without any sleeping.
    """


class Pace:
    """Spaces the calls to one API across every thread of the process.

    The next free slot is reserved under the lock and the sleep happens outside it, so a
    thread waiting for its turn holds nothing that another thread, or a call that does not
    need the API, could be waiting for. With `max_wait`, a caller whose turn is further
    away than that is refused at once and takes no slot: the queue has a ceiling.

    Args:
        interval (float): fewest seconds between two calls
        max_wait (Optional[float]): longest a caller may be kept waiting for its turn;
            None for no ceiling
    """

    def __init__(self, interval: float, *, max_wait: Optional[float] = None):
        self._interval = interval
        self._max_wait = max_wait
        self._lock = threading.Lock()
        self._last = 0.0

    def wait(self) -> float:
        """Hold the caller until its turn, one interval after the previous one.

        Returns:
            float: the moment reserved for this call, on the monotonic clock
        Raises:
            QueueFull: the turn is further away than `max_wait`; nothing was reserved
        """
        with self._lock:
            now = time.monotonic()
            slot = max(now, self._last + self._interval)

            if self._max_wait is not None and slot - now > self._max_wait:
                raise QueueFull(f"The card API is busy: the next turn is {slot - now:.1f}s away.")

            self._last = slot

        if slot > now:
            time.sleep(slot - now)

        return slot
