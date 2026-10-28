"""
@module: card printings service class
"""

import logging
from concurrent.futures import ThreadPoolExecutor
from typing import Optional

from application.domain.enums.card_game import CardGame
from application.domain.models.card import Card, fold
from application.domain.models.card_set import CardSet
from application.domain.models.decklist_import import Printing
from infrastructure.clients.card_results import API_ERRORS, is_image_url
from infrastructure.clients.optcg_client import OptcgClient
from infrastructure.clients.scryfall_client import ScryfallClient
from infrastructure.clients.tcgdex_client import TcgdexClient, TcgdexSet
from infrastructure.repositories.card_sets_repository import CardSetsRepository
from infrastructure.repositories.cards_repository import CardsRepository
from utils import datetime_utils

logger = logging.getLogger(__name__)

# The two languages of a printing are asked at once.
LANGUAGE_WORKERS = 2
# Editions opened at once while looking for a code the table does not know.
SET_WORKERS = 4
# TCGdex numbers the cards of an edition with three digits: sv06-095, mee-002.
NUMBER_DIGITS = 3

# The editions of TCGdex already opened in this process, with their cards; None
# for an id TCGdex has no edition of. An edition is opened once per process.
# shortcut: kept in memory, lost on a restart; move it to the database if the
# first import after a deploy is ever too slow.
OPENED_EDITIONS: dict[str, Optional[TcgdexSet]] = {}

# The codes Pokémon TCG Live exports for the promos where TCGdex has another
# one. SWSH, HGSS, DP and Nintendo promos have no code on TCGdex at all: they
# go by the name.
LIVE_CODES = {
    "PR-SV": "SVP",
    "PR-SM": "SMP",
    "PR-XY": "XYP",
    "PR-BLW": "BWP",
}

# The printings read whole that are of no use to a deck: none in either
# language, or no picture in either (the energies of MEE). Not asked again in
# this process. shortcut: kept in memory like the editions, lost on a restart.
UNUSABLE_PRINTINGS: set[str] = set()
# shortcut: emptied whole past this, so made-up numbers cannot grow it without
# end; an LRU if the energies of MEE ever get asked again too often.
MAX_UNUSABLE_PRINTINGS = 1000


def tcgdex_numbers(number: str) -> list[str]:
    """The numbers to try on TCGdex for the number an export prints.

    TCGdex pads the number with zeros to three digits in the recent editions
    and does not in the oldest ones (base1-4): the padded one first.

    Args:
        number (str): number as the export printed it
    Returns:
        list[str]: padded number, then the number as printed when different
    """
    padded = number.zfill(NUMBER_DIGITS) if number.isdigit() else number

    return list(dict.fromkeys([padded, number]))


def joined(english: Optional[Card], portuguese: Optional[Card]) -> Optional[Card]:
    """One printing out of its two languages: the Portuguese name and picture
    where there are, the English name beside it, the English type and set.

    Args:
        english (Optional[Card]): the printing in English
        portuguese (Optional[Card]): the printing in Portuguese
    Returns:
        Optional[Card]: the printing, None when neither language has a picture
    """
    if english and portuguese:
        card = english.model_copy(
            update={
                "name": portuguese.name,
                "name_en": english.name,
                "lang": "pt",
                "image_url": portuguese.image_url
                if is_image_url(portuguese.image_url)
                else english.image_url,
            }
        )
    else:
        card = english or portuguese

    return card if card and is_image_url(card.image_url) else None


class CardPrintingsService:
    """Card printings service class

    The exact printing a line of an export names by the code of its edition
    and its number, or by its card code on One Piece. The cards found go to
    the card cache. On Pokémon the
    cache is read before any API: a printing already there calls nothing.
    Magic asks Scryfall on every line (the cache is not read by set and
    number). The database is used only from the thread of the caller; the
    pools run HTTP calls alone.
    """

    def __init__(
        self,
        cards_repo: Optional[CardsRepository] = None,
        sets_repo: Optional[CardSetsRepository] = None,
        *,
        tcgdex: Optional[TcgdexClient] = None,
        scryfall: Optional[ScryfallClient] = None,
        optcg: Optional[OptcgClient] = None,
    ):
        self._cards_repo = cards_repo or CardsRepository()
        self._sets_repo = sets_repo or CardSetsRepository()
        self._tcgdex = tcgdex or TcgdexClient()
        self._scryfall = scryfall or ScryfallClient()
        self._optcg = optcg or OptcgClient()
        # Within one service, the list of editions is read once.
        self._tcgdex_set_ids: Optional[list[str]] = None

    def find(self, game: CardGame, printing: Printing) -> Optional[Card]:
        """The card of a printing, named exactly as the line names it

        Args:
            game (CardGame): game of the deck
            printing (Printing): name, code and number of the line
        Returns:
            Optional[Card]: the printing, or the card of that name in that
                edition; None when there is none, or the game has no printings
                here, or the API failed
        """
        try:
            if game == CardGame.POKEMON:
                return self._pokemon(printing)

            if game == CardGame.MAGIC:
                return self._magic(printing)

            if game == CardGame.ONE_PIECE:
                return self._one_piece(printing)
        except API_ERRORS as exc:
            # The name path is still there: a printing never found is a line
            # looked up by its name, not an error.
            logger.warning("Printing %s of %s not read: %s", printing, game, exc)

        return None

    # --- Pokémon ----------------------------------------------------------

    def _pokemon(self, printing: Printing) -> Optional[Card]:
        """A Pokémon printing: the edition of the code, the card of the number,
        else the card of that name in the edition."""
        card_set = self._pokemon_set(LIVE_CODES.get(printing.code, printing.code))

        if not card_set:
            return None

        edition = OPENED_EDITIONS.get(card_set.api_set_id)

        for number in tcgdex_numbers(printing.number):
            card_id = f"{card_set.api_set_id}-{number}"

            # An edition already opened says which numbers it has: no call
            # for a number it has not.
            if edition and card_id not in {listed for listed, _ in edition.cards}:
                continue

            card = self._tcgdex_card(card_id)

            if card:
                if card.is_named(printing.name):
                    return card

                break

        return self._pokemon_named_in_set(card_set, printing.name)

    def _pokemon_set(self, code: str) -> Optional[CardSet]:
        """The edition of a code: the table first, then the editions of TCGdex
        the table does not hold yet, newest first, until one has the code."""
        stored = self._sets_repo.get(CardGame.POKEMON, code)

        if stored:
            return stored

        if self._tcgdex_set_ids is None:
            self._tcgdex_set_ids = self._tcgdex.list_set_ids()

        known = self._sets_repo.list_api_set_ids(CardGame.POKEMON)
        missing = [
            set_id
            for set_id in reversed(self._tcgdex_set_ids)
            if set_id not in known and set_id not in OPENED_EDITIONS
        ]

        for start in range(0, len(missing), SET_WORKERS):
            batch = missing[start : start + SET_WORKERS]

            with ThreadPoolExecutor(max_workers=SET_WORKERS) as pool:
                opened = list(pool.map(self._tcgdex.get_set, batch))

            OPENED_EDITIONS.update(zip(batch, opened))
            moment = datetime_utils.now()
            found = [
                CardSet(
                    game=CardGame.POKEMON,
                    code=edition.code.upper(),
                    api_set_id=edition.id,
                    name=edition.name,
                    updated_at=moment,
                )
                for edition in opened
                if edition and edition.code
            ]
            logger.info("Storing %d Pokémon editions by their code.", len(found))
            self._sets_repo.save(found)

            if any(card_set.code == code for card_set in found):
                return self._sets_repo.get(CardGame.POKEMON, code)

        return None

    def _tcgdex_card(self, card_id: str) -> Optional[Card]:
        """A Pokémon card by its id: the cache, else English and Portuguese at
        once, stored."""
        cached = self._cards_repo.get(CardGame.POKEMON, card_id)

        if cached:
            return cached

        if card_id in UNUSABLE_PRINTINGS:
            return None

        with ThreadPoolExecutor(max_workers=LANGUAGE_WORKERS) as pool:
            english = pool.submit(self._tcgdex.get_card, card_id, "en")
            portuguese = pool.submit(self._tcgdex.get_card, card_id, "pt")

        card = joined(english.result(), portuguese.result())

        if not card:
            if len(UNUSABLE_PRINTINGS) >= MAX_UNUSABLE_PRINTINGS:
                UNUSABLE_PRINTINGS.clear()

            UNUSABLE_PRINTINGS.add(card_id)

        return self._store(CardGame.POKEMON, card)

    def _pokemon_named_in_set(self, card_set: CardSet, name: str) -> Optional[Card]:
        """The card of that name in an edition, the first in its order: an
        export can number a card otherwise than TCGdex (MEE 10 is mee-002)."""
        cached = self._cached_named(CardGame.POKEMON, name, f"{card_set.api_set_id}-")

        if cached:
            return cached

        if card_set.api_set_id not in OPENED_EDITIONS:
            OPENED_EDITIONS[card_set.api_set_id] = self._tcgdex.get_set(card_set.api_set_id)

        edition = OPENED_EDITIONS[card_set.api_set_id]
        wanted = fold(name)

        for card_id, card_name in edition.cards if edition else []:
            if fold(card_name) == wanted:
                card = self._tcgdex_card(card_id)
                return card if card and card.is_named(name) else None

        return None

    # --- Magic ------------------------------------------------------------

    def _magic(self, printing: Printing) -> Optional[Card]:
        """A Magic printing: Scryfall by set and number, English and Portuguese
        at once, else the card of that name in the set."""
        with ThreadPoolExecutor(max_workers=LANGUAGE_WORKERS) as pool:
            english = pool.submit(
                self._scryfall.get_printing, printing.code, printing.number, "en"
            )
            portuguese = pool.submit(
                self._scryfall.get_printing, printing.code, printing.number, "pt"
            )

        # The Portuguese printing has an id of its own on Scryfall: the one
        # kept is the language the deck is shown in, the English name beside it.
        card = portuguese.result() or english.result()

        if not (card and card.is_named(printing.name)):
            in_set = self._scryfall.search_in_set(printing.code, printing.name)
            card = next((found for found in in_set if found.is_named(printing.name)), None)

        if not card:
            return None

        self._sets_repo.save(
            [
                CardSet(
                    game=CardGame.MAGIC,
                    code=printing.code,
                    api_set_id=printing.code.lower(),
                    name=card.set_name,
                    updated_at=datetime_utils.now(),
                )
            ]
        )

        return self._store(CardGame.MAGIC, card)

    # --- One Piece --------------------------------------------------------

    def _one_piece(self, printing: Printing) -> Optional[Card]:
        """A One Piece printing by its card code: the cache, else optcgapi.com,
        stored. The code is the whole id, so the name of the line is not asked."""
        cached = self._cards_repo.get(CardGame.ONE_PIECE, printing.code)

        if cached:
            return cached

        return self._store(CardGame.ONE_PIECE, self._optcg.get_card(printing.code))

    # --- shared -------------------------------------------------------------

    def _cached_named(self, game: CardGame, name: str, id_prefix: str) -> Optional[Card]:
        """A stored card of that exact name whose id starts with the prefix."""
        for lang in ("pt", "en"):
            for card in self._cards_repo.list_by_name(game, name.lower(), lang):
                if card.api_id.startswith(id_prefix) and card.is_named(name):
                    return card

        return None

    def _store(self, game: CardGame, card: Optional[Card]) -> Optional[Card]:
        """Put a card fetched by its printing in the card cache."""
        if card:
            self._cards_repo.save_cards(game, [card], fetched_at=datetime_utils.now())

        return card
