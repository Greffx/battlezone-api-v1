"""
@module: card catalog service class
"""

import logging
import time
from datetime import datetime, timedelta
from typing import Iterable, Optional

from application.domain.enums.card_game import CardGame
from application.domain.enums.catalog_sync_outcome import CatalogSyncOutcome
from application.domain.models.card import Card
from infrastructure.clients.card_results import chunks
from infrastructure.clients.tcgdex_client import TcgdexClient
from infrastructure.repositories.cards_repository import CardsRepository
from utils import datetime_utils

logger = logging.getLogger(__name__)

# A synchronization that finished is good for this long; the job runs every day
# and only works once a language of the catalog is this old (or missing).
CATALOG_MAX_AGE = timedelta(days=15)
# English first: the Portuguese list has no type and no set, which come from it.
CATALOG_LANGUAGES = ("en", "pt")
# The cards in one commit.
LOT_SIZE = 1000
# The fewest cards a language may come with, whatever was stored before: the first load
# has nothing to be compared with, and a TCGdex answering 50 cards is not a catalog.
# The real one has 21256 in English and 13907 in Portuguese (29/10/2026).
CATALOG_MIN_SIZE = {"en": 10_000, "pt": 5_000}


class CatalogTooSmallError(Exception):
    """A language came back under its floor, or with less than half of what was stored last
    time: a TCGdex that answered 200 and little else is no catalog, and it is not recorded."""


class CardCatalogService:
    """Card catalog service class

    Keeps every Pokémon card in `card`, in English and in Portuguese, so the
    search answers from the database alone. The connection of the repository
    is held for the whole run, and nothing stays open in it while the API is
    called: every repository call ends its transaction.
    """

    def __init__(
        self,
        repo: Optional[CardsRepository] = None,
        client: Optional[TcgdexClient] = None,
    ):
        self._repo = repo or CardsRepository()
        self._client = client or TcgdexClient()

    def sync(self, *, force: bool = False) -> CatalogSyncOutcome:
        """Download the whole catalog and store it, if it is time

        One run at a time: a run that finds the lock taken leaves at once. A
        language is only recorded as synchronized in `card_catalog` after all
        its cards are stored, so a failure halfway leaves the cards written
        and the catalog incomplete, and the next run does everything again
        (the writes are upserts).

        Args:
            force (bool): sync even if the last synchronization is recent
        Returns:
            CatalogSyncOutcome: `BUSY` when another run holds the lock,
                `UP_TO_DATE` when no language is 15 days old or missing,
                `SYNCED` when the catalog was downloaded
        Raises:
            RepositoryException: when the database failed
            requests.RequestException: when TCGdex was unreachable or failed
            ValueError: when TCGdex answered in a shape it should not
        """
        if not self._repo.try_lock_catalog():
            logger.info("Another catalog synchronization is running; leaving it to that one.")

            return CatalogSyncOutcome.BUSY

        try:
            moment = datetime_utils.now()

            if not force and not self._is_due(moment):
                logger.info("The Pokemon catalog is up to date; nothing to do.")

                return CatalogSyncOutcome.UP_TO_DATE

            self._download(moment)

            return CatalogSyncOutcome.SYNCED
        finally:
            self._repo.unlock_catalog()

    def _is_due(self, moment: datetime) -> bool:
        """Whether some language has no synchronization, or one 15 days old or more.

        Args:
            moment (datetime): now
        Returns:
            bool: True when the catalog has to be downloaded again
        """
        synced = self._repo.get_catalog(CardGame.POKEMON)

        return any(
            lang not in synced or moment - synced[lang] >= CATALOG_MAX_AGE
            for lang in CATALOG_LANGUAGES
        )

    def _download(self, moment: datetime) -> None:
        """Fetch both languages and store them, logging the run.

        Args:
            moment (datetime): start of the run, the moment every row is stamped with
        """
        started = time.monotonic()
        logger.info("Pokemon catalog synchronization started.")
        english: dict = {}
        totals = {}
        before = self._repo.get_catalog_sizes(CardGame.POKEMON)

        try:
            totals["en"] = self._store(
                "en", self._client.iter_catalog_en(english), moment, before.get("en", 0)
            )
            totals["pt"] = self._store(
                "pt", [self._client.get_catalog_pt(english)], moment, before.get("pt", 0)
            )
        except Exception:
            logger.exception(
                "Pokemon catalog synchronization failed after %.1f s with %s stored.",
                time.monotonic() - started,
                totals or "nothing",
            )
            raise

        logger.info(
            "Pokemon catalog synchronization finished in %.1f s: %s cards (%s).",
            time.monotonic() - started,
            sum(totals.values()),
            ", ".join(f"{lang} {total}" for lang, total in totals.items()),
        )

    def _store(
        self, lang: str, pages: Iterable[list[Card]], moment: datetime, before: int
    ) -> int:
        """Store the cards of one language lot by lot, then record it as done.

        Args:
            lang (str): language of the cards
            pages (Iterable[list[Card]]): the cards as the client yields them;
                the API is called while this is iterated
            moment (datetime): the moment of the run
            before (int): the cards the last complete synchronization stored, 0 if none
        Returns:
            int: how many cards were stored
        Raises:
            CatalogTooSmallError: fewer than the floor of the language
                (`CATALOG_MIN_SIZE`) or than half of `before`; what was stored stays, the
                language is not recorded and the old record stands
        """
        total = 0

        for page in pages:
            for lot in chunks(page, LOT_SIZE):
                self._repo.save_cards(CardGame.POKEMON, lot, fetched_at=moment)
                total += len(lot)

            logger.info("Pokemon catalog (%s): %d cards stored.", lang, total)

        if total < max(CATALOG_MIN_SIZE[lang], before / 2):
            raise CatalogTooSmallError(
                f"The {lang} catalog came with {total} cards, against {before} before "
                f"and a floor of {CATALOG_MIN_SIZE[lang]}."
            )

        self._repo.mark_catalog_synced(CardGame.POKEMON, lang, total, synced_at=moment)

        return total
