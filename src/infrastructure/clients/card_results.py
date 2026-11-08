"""
@module: card results

What the seven card API clients share: the timeout, the pace, the reader of a big
answer and the rule that turns the items of an API into the cards the deck builder
shows (and the catalog stores).
"""

import codecs
import json
import logging
import re
import threading
import time
from typing import Any, Callable, Iterable, Iterator, Optional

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

# The cards of a catalog that go to the database in one commit: the clients hand them over
# in lots of this size, so a file of tens of megabytes is never in memory whole.
CATALOG_LOT_SIZE = 1000
# A page or a file of a catalog is megabytes, not the few kilobytes of a search.
CATALOG_TIMEOUT_SECONDS = 60
# What a row of `card` cannot hold: a NUL (PostgreSQL refuses it in text) or a lone surrogate (it
# does not encode to UTF-8). Only these: a tab or a line break is a text like any other.
_UNSTORABLE = re.compile("[\x00\ud800-\udfff]")
# The longest id, name, type or set kept. The btree indexes of `card` (game and name, game and id)
# refuse an entry past 2,704 bytes, and 500 characters are at most 2,000 bytes.
MAX_FIELD_LENGTH = 500
# The longest picture address kept: a real one is under 200, and the column is not indexed.
MAX_IMAGE_URL_LENGTH = 2000
# A catalog that goes on past this many pages is a server that ignores `page`.
MAX_CATALOG_PAGES = 50
# The biggest answer read whole: 4.5 times the biggest real one (Digimon, 4.4 MB). A JSON of
# this size takes about 84 MiB to parse; a source that sends hundreds of MB would not fit.
MAX_BODY_BYTES = 20 * 1024 * 1024
_BODY_PIECE_BYTES = 64 * 1024


def chunks(items: list, size: int) -> list[list]:
    """The list cut into pieces of at most `size`, in order.

    Args:
        items (list): what to cut
        size (int): most items of a piece
    Returns:
        list[list]: the pieces, none when there are no items
    """
    return [items[start : start + size] for start in range(0, len(items), size)]


def capped(response: requests.Response, limit: int = MAX_BODY_BYTES) -> requests.Response:
    """The answer of a call made with `stream=True`, its body read up to `limit` bytes.

    A body longer than that is refused by its `Content-Length` before any byte is read, or,
    with no such header, as soon as it passes the limit (the bytes counted are the decoded ones,
    so a compressed bomb is stopped too). What is returned has its body in place, so `.json()`
    and `.text` work as on any answer.

    Args:
        response (requests.Response): the answer, with its body still unread
        limit (int): the most bytes of body
    Returns:
        requests.Response: the same answer, body read
    Raises:
        ValueError: the body is longer than `limit`; the connection is closed
    """
    declared = response.headers.get("Content-Length")
    pieces, size = [], 0
    refused = bool(declared) and int(declared) > limit

    if not refused:
        for piece in response.iter_content(_BODY_PIECE_BYTES):
            size += len(piece)

            if size > limit:
                refused = True
                break

            pieces.append(piece)

    if refused:
        response.close()

        raise ValueError(f"The answer is longer than {limit} bytes.")

    response._content = b"".join(pieces)  # pylint: disable=protected-access

    return response


def in_lots(items: Iterable, size: int = CATALOG_LOT_SIZE) -> Iterator[list]:
    """The items cut into lots of at most `size` as they come, none kept after it is yielded.

    Args:
        items (Iterable): what to cut, possibly a stream
        size (int): most items of a lot
    Yields:
        list: a lot, in order; nothing for no items
    """
    lot = []

    for item in items:
        lot.append(item)

        if len(lot) == size:
            yield lot
            lot = []

    if lot:
        yield lot


def iter_json_array(pieces: Iterable[bytes], key: str) -> Iterator[Any]:
    """The items of the array under `key` of a JSON object, one at a time.

    Reads the body as it arrives, so a 20 MB answer is never parsed whole. The
    object may have other keys; only the first array under `key` is read.

    Args:
        pieces (Iterable[bytes]): the body in pieces of any size
        key (str): name of the array (`data`)
    Yields:
        Any: each item of the array, already parsed
    Raises:
        ValueError: the body ends before the array does, which is an answer cut short and
            never a short catalog
    """
    marker = f'"{key}"'
    utf8 = codecs.getincrementaldecoder("utf-8")()
    decoder = json.JSONDecoder()
    buffer = ""
    opened = False

    for piece in pieces:
        buffer += utf8.decode(piece)

        if not opened:
            start = buffer.find(marker)
            bracket = -1 if start < 0 else buffer.find("[", start + len(marker))

            if bracket < 0:
                # Keep the tail: the marker may be cut between two pieces.
                buffer = buffer[-len(marker) :] if start < 0 else buffer
                continue

            buffer, opened = buffer[bracket + 1 :], True

        while True:
            buffer = buffer.lstrip(" \t\r\n,")

            if buffer.startswith("]"):
                return

            try:
                item, end = decoder.raw_decode(buffer)
            except json.JSONDecodeError:
                break

            yield item
            buffer = buffer[end:]

    raise ValueError(f"The answer ended before the array {key!r} did.")


def is_storable(card: Card) -> bool:
    """Whether the database can hold the card: no NUL or lone surrogate in a field, the
    ids, names, type and set not longer than `MAX_FIELD_LENGTH` and the picture address not
    longer than `MAX_IMAGE_URL_LENGTH`.

    Args:
        card (Card): the card an API sent
    Returns:
        bool: False for the card that would make a write fail, and with it the whole game
    """
    texts = (card.api_id, card.name, card.name_en or "", card.type, card.set_name)

    return (
        not any(_UNSTORABLE.search(text) for text in texts)
        and all(len(text) <= MAX_FIELD_LENGTH for text in texts)
        and len(card.image_url) <= MAX_IMAGE_URL_LENGTH
    )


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
        skipped (int): how many items of the answer were discarded to make these cards
    """

    def __init__(self, cards: Iterable[Card] = (), *, complete: bool = False, skipped: int = 0):
        super().__init__(cards)
        self.complete = complete
        self.skipped = skipped


def to_cards(
    game: CardGame,
    items: Iterable[Any],
    translate: Callable[[Any], dict],
    *,
    lang: str = "en",
    allow_no_image: bool = False,
) -> CardList:
    """Translate the items of an API one by one.

    An item with a missing field, no image, an image address that is not
    https, or a field the database cannot hold (see `is_storable`) is skipped, and
    the others go on: one bad card must not empty the whole search, nor stop a catalog.
    The catalog of a game keeps the card with no picture (an empty address, which the
    screen shows as its name in a frame), but never one with an address that is not https.
    The skipped are counted in the answer and logged once, however many they are.

    Args:
        game (CardGame): game the API serves
        items (Iterable[Any]): cards as the API sent them
        translate (Callable[[Any], dict]): item to the fields of a Card
        lang (str): language of the names the API answered
        allow_no_image (bool): keep a card whose image address is empty
    Returns:
        CardList: the cards that translated, in the order of the API; `skipped` is how many
            items were left out
    """
    cards = CardList()
    first = None

    for item in items:
        try:
            card = Card(game=game, lang=lang, **translate(item))
        except (LookupError, TypeError, AttributeError, ValueError) as exc:
            cards.skipped += 1
            first = first or f"incomplete: {exc}"[:100]
            continue

        if is_storable(card) and (
            is_image_url(card.image_url) or (allow_no_image and card.image_url == "")
        ):
            cards.append(card)
        else:
            cards.skipped += 1
            first = first or card.api_id[:60]

    if cards.skipped:
        logger.info("Skipped %d %s cards, the first %r", cards.skipped, game, first)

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
