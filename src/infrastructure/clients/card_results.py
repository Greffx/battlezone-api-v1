"""
@module: card results

What the six card API clients share: the timeout and the rule that turns the
items of an API into the cards the deck builder shows.
"""

import logging
from typing import Any, Callable, Iterable
from urllib.parse import urlsplit

from application.domain.enums.card_game import CardGame
from application.domain.models.card import Card
from infrastructure.clients.card_image_client import USER_AGENT

logger = logging.getLogger(__name__)

REQUEST_TIMEOUT_SECONDS = 10
# Sent on every call: Scryfall answers 400 `generic_user_agent` to the default
# User-Agent of requests, and an API that names its callers is told who we are.
HEADERS = {"User-Agent": USER_AGENT}


def is_image_url(url: Any) -> bool:
    """Whether the address is one a decklist accepts: a valid https URL.

    Args:
        url (Any): image address as the API sent it
    Returns:
        bool: True for an https address with a host
    """
    if not isinstance(url, str):
        return False

    try:
        parts = urlsplit(url)
    except ValueError:
        return False

    return parts.scheme.lower() == "https" and bool(parts.netloc)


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
