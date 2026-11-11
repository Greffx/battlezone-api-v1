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
from typing import Any, Callable, Iterable, Iterator, NamedTuple, Optional

import requests

from application.domain.enums.card_game import CardGame
from application.domain.models.card import MAX_ORACLE_NAME_LENGTH, Card
from application.domain.models.decklist import FORBIDDEN_CHARACTERS
from infrastructure.clients.card_image_client import USER_AGENT
from infrastructure.clients.safe_url import https_host

logger = logging.getLogger(__name__)

REQUEST_TIMEOUT_SECONDS = 10
# A body of the wrong shape is a failed answer as much as a 500 is: what a
# caller of a card API catches to treat the API as down.
# (a JSON nested deeper than the interpreter allows is `RecursionError`, which `.json()` lets out)
API_ERRORS = (requests.RequestException, ValueError, LookupError, TypeError, RecursionError)

# Sent on every call: Scryfall answers 400 `generic_user_agent` to the default
# User-Agent of requests, and an API that names its callers is told who we are.
HEADERS = {"User-Agent": USER_AGENT}

# The cards of a catalog that go to the database in one commit: the clients hand them over
# in lots of this size, so a file of tens of megabytes is never in memory whole.
CATALOG_LOT_SIZE = 1000
# ... or this many bytes of raw text, whichever comes first: a JSON object takes up to 24 times
# its text in memory, so a lot of 1,000 big items is not the memory of a lot of 1,000 real ones
# (5.3 MB for Magic, the biggest 5.2 MiB; 1.5 MB for Yu-Gi-Oh!). A lot is cut at this size, never
# refused. Yu-Gi-Oh! weighs its items in characters of text and Magic in bytes of line.
CATALOG_LOT_BYTES = 8 * 1024 * 1024
# The longest item of a streamed list, in characters (a Yu-Gi-Oh! card; the Magic line has its own
# limit, in bytes, in the Scryfall client): a real one is under 14,000.
MAX_ITEM_BYTES = 1024 * 1024
# A page or a file of a catalog is megabytes, not the few kilobytes of a search.
CATALOG_TIMEOUT_SECONDS = 60
# What a row of `card` cannot hold: a NUL (PostgreSQL refuses it in text) or a lone surrogate (it
# does not encode to UTF-8). Only these for the type, the edition and the English name: a tab or a
# line break is a text like any other there. The id, the name and the `oracle_name` also go through
# `FORBIDDEN_CHARACTERS`, the rule of the deck request, which they are sent back to.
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

    A body longer than that is refused by its `Content-Length` before any byte is read (a header
    that is not a number is ignored) and, always, as soon as the bytes already decoded pass the
    limit, so a small gzip that swells is stopped too. What is returned has its body in place,
    so `.json()` and `.text` work as on any answer.

    Args:
        response (requests.Response): the answer, with its body still unread
        limit (int): the most bytes of body
    Returns:
        requests.Response: the same answer, body read
    Raises:
        ValueError: the body is longer than `limit`; the connection is closed
    """
    body = bytearray()

    try:
        refused = int(response.headers.get("Content-Length", "")) > limit
    except ValueError:
        refused = False

    if not refused:
        for piece in response.iter_content(_BODY_PIECE_BYTES):
            if len(body) + len(piece) > limit:
                refused = True
                break

            # One buffer, not a list of the pieces: a server that sends 3 bytes at a time
            # would cost 40 bytes of `bytes` object for each of them.
            body += piece

    if refused:
        response.close()

        raise ValueError(f"The answer is longer than {limit} bytes.")

    response._content = bytes(body)  # pylint: disable=protected-access

    return response


class Weighed(NamedTuple):
    """An item of a stream and the size of the raw text it came from: characters for Yu-Gi-Oh!
    (`iter_json_array`), bytes for Magic (the line of the file)."""

    item: Any
    weight: int


def in_lots(
    items: Iterable, size: int = CATALOG_LOT_SIZE, *, weighed: bool = False
) -> Iterator[list]:
    """The items cut into lots as they come, none kept after it is yielded.

    A lot closes at `size` items or, with `weighed`, at `CATALOG_LOT_BYTES` of raw text (the
    item that reaches it is the last of its lot): the lots are cut, never refused.

    Args:
        items (Iterable): what to cut, possibly a stream; `Weighed` ones when `weighed`
        size (int): most items of a lot
        weighed (bool): the items are `Weighed`, and the lots hold their `item`
    Yields:
        list: a lot, in order; nothing for no items
    """
    lot, weight = [], 0

    for entry in items:
        lot.append(entry.item if weighed else entry)
        weight += entry.weight if weighed else 0

        if len(lot) == size or weight >= CATALOG_LOT_BYTES:
            yield lot
            lot, weight = [], 0

    if lot:
        yield lot


def lots_with_skipped(cards: "CardList") -> Iterator["CardList"]:
    """The cards in lots of the size of a commit; the discarded items are counted in the first
    lot, and a page of only discarded ones still yields that one, empty.

    Args:
        cards (CardList): the cards of a page or a set, with how many items were left out
    Yields:
        CardList: a lot; the first one carries `cards.skipped`
    """
    lots = [CardList(lot) for lot in in_lots(cards)]

    if cards.skipped:
        lots = lots or [CardList()]
        lots[0].skipped = cards.skipped

    yield from lots


def iter_json_array(pieces: Iterable[bytes], key: str) -> Iterator[Weighed]:
    """The items of the array under `key` of a JSON object, one at a time.

    Reads the body as it arrives, so a 20 MB answer is never parsed whole. The
    object may have other keys; only the first array under `key` is read.

    Args:
        pieces (Iterable[bytes]): the body in pieces of any size
        key (str): name of the array (`data`)
    Yields:
        Weighed: each item of the array, already parsed, and the characters of body it took
            (with the separators before it; characters, not bytes: the body is decoded first)
    Raises:
        ValueError: the body ends before the array does, which is an answer cut short and
            never a short catalog; or an item, a run of blanks and commas with no item, or the
            stretch from the marker `"key"` to the `[` is longer than `MAX_ITEM_BYTES` characters
    """
    marker = f'"{key}"'
    utf8 = codecs.getincrementaldecoder("utf-8")()
    decoder = json.JSONDecoder()
    buffer = ""
    opened = False
    weight = 0
    too_long = ValueError(f"An item of {key!r} is longer than {MAX_ITEM_BYTES} characters.")

    for piece in pieces:
        buffer += utf8.decode(piece)

        if not opened:
            start = buffer.find(marker)
            bracket = -1 if start < 0 else buffer.find("[", start + len(marker))

            if bracket < 0:
                # Keep the tail: the marker may be cut between two pieces. Once it is found, keep
                # what follows it, up to the longest an item may be, and no more.
                buffer = buffer[-len(marker) :] if start < 0 else buffer[start:]

                if len(buffer) > MAX_ITEM_BYTES:
                    raise too_long

                continue

            buffer, opened = buffer[bracket + 1 :], True

        while True:
            bare = buffer.lstrip(" \t\r\n,")
            weight += len(buffer) - len(bare)
            buffer = bare

            # Blanks and commas with no item are characters read all the same.
            if weight > MAX_ITEM_BYTES:
                raise too_long

            if buffer.startswith("]"):
                return

            try:
                item, end = decoder.raw_decode(buffer)
            except json.JSONDecodeError:
                end = None

            # What is held for the next item is never more than the longest one allowed.
            if weight + (end or len(buffer)) > MAX_ITEM_BYTES:
                raise too_long

            if end is None:
                break

            yield Weighed(item, weight + end)
            buffer, weight = buffer[end:], 0

    raise ValueError(f"The answer ended before the array {key!r} did.")


def is_storable(card: Card) -> bool:
    """Whether the database can hold the card and a deck can take it back: no NUL or lone
    surrogate in a field, the ids, names, type and set not longer than `MAX_FIELD_LENGTH`, the
    picture address not longer than `MAX_IMAGE_URL_LENGTH` and, for Magic, the name the printings
    are joined by (its English name in lower case, which may be longer than the name) not longer
    than `MAX_ORACLE_NAME_LENGTH`; and, for `api_id`, `name` and `oracle_name`, no control
    character C0 (`FORBIDDEN_CHARACTERS`, the rule of the deck request: a card the search gives
    and the deck refuses cannot be saved). A tab or a line break is a text like any other in the
    type, the edition and the English name (`name_en` is the `oracle_name` in Magic).

    Args:
        card (Card): the card an API sent
    Returns:
        bool: False for the card that would make a write fail, and with it the whole game
    """
    texts = (card.api_id, card.name, card.name_en or "", card.type, card.set_name)
    sent_back = (card.api_id, card.name, card.oracle_name or "")

    return (
        not any(_UNSTORABLE.search(text) for text in texts)
        and not any(FORBIDDEN_CHARACTERS.search(text) for text in sent_back)
        and all(len(text) <= MAX_FIELD_LENGTH for text in texts)
        and len(card.image_url) <= MAX_IMAGE_URL_LENGTH
        and len(card.oracle_name or "") <= MAX_ORACLE_NAME_LENGTH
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
