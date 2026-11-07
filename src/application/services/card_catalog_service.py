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
from infrastructure.clients.card_results import CATALOG_LOT_SIZE, chunks
from infrastructure.clients.digimon_client import DigimonClient
from infrastructure.clients.lorcast_client import LorcastClient
from infrastructure.clients.optcg_client import OptcgClient
from infrastructure.clients.riftcodex_client import RiftcodexClient
from infrastructure.clients.scryfall_client import ScryfallClient
from infrastructure.clients.tcgdex_client import TcgdexClient
from infrastructure.clients.ygoprodeck_client import YgoprodeckClient
from infrastructure.repositories.cards_repository import CardsRepository
from utils import datetime_utils

logger = logging.getLogger(__name__)

# A synchronization that finished is good for this long; the job runs every day
# and only works once a language of a game is this old (or missing).
CATALOG_MAX_AGE = timedelta(days=15)
# The languages each game has a whole catalog in, in the order they are downloaded. Pokémon
# English comes first: its Portuguese list has no type and no set, which come from it. Magic's
# file has English only and Lorcana, One Piece, Riftbound and Digimon have no other language;
# a language outside this list is searched on the API (see CardsService).
CATALOG_LANGUAGES = {
    CardGame.POKEMON: ("en", "pt"),
    CardGame.MAGIC: ("en",),
    CardGame.YUGIOH: ("en", "pt"),
    CardGame.LORCANA: ("en",),
    CardGame.ONE_PIECE: ("en",),
    CardGame.RIFTBOUND: ("en",),
    CardGame.DIGIMON: ("en",),
}
# The cards in one commit.
LOT_SIZE = CATALOG_LOT_SIZE
# The fewest cards a language of a game may come with, whatever was stored before: the first
# load has nothing to be compared with, and an API answering 50 cards is not a catalog. About
# half of what each API had on 07/11/2026 (in parentheses): the sizes only grow, slowly.
CATALOG_MIN_SIZE = {
    CardGame.POKEMON: {"en": 10_000, "pt": 5_000},  # 21256 and 13907 (29/10)
    CardGame.MAGIC: {"en": 17_000},  # 35062 oracle cards, the extras left out
    CardGame.YUGIOH: {"en": 7_000, "pt": 5_000},  # 14656 and 10887
    CardGame.LORCANA: {"en": 1_700},  # 3519
    CardGame.ONE_PIECE: {"en": 2_500},  # 5009 printings
    CardGame.RIFTBOUND: {"en": 700},  # 1451
    CardGame.DIGIMON: {"en": 2_300},  # 4586
}


class CatalogTooSmallError(Exception):
    """A language came back under its floor, or with less than half of what was stored last
    time: an API that answered 200 and little else is no catalog, and it is not recorded."""


class CardCatalogService:
    """Card catalog service class

    Keeps every card of the seven games in `card`, in the languages each has (see
    `CATALOG_LANGUAGES`), so the search answers from the database alone. Each game is
    independent: its own lock, its own record, and a failure in one does not stop the
    others. The connection of the repository is held for the whole run, and nothing stays
    open in it while the API is called: every repository call ends its transaction.
    """

    def __init__(
        self,
        repo: Optional[CardsRepository] = None,
        clients: Optional[dict] = None,
    ):
        self._repo = repo or CardsRepository()
        self._clients = clients or {
            CardGame.POKEMON: TcgdexClient(),
            CardGame.MAGIC: ScryfallClient(),
            CardGame.YUGIOH: YgoprodeckClient(),
            CardGame.LORCANA: LorcastClient(),
            CardGame.ONE_PIECE: OptcgClient(),
            CardGame.RIFTBOUND: RiftcodexClient(),
            CardGame.DIGIMON: DigimonClient(),
        }

    def sync(
        self, *, force: bool = False, games: Optional[Iterable[CardGame]] = None
    ) -> dict[CardGame, CatalogSyncOutcome]:
        """Synchronize the catalog of each game, one after the other

        A game that fails is logged and marked `FAILED`; the others go on, and the next
        run tries the failed one again.

        Args:
            force (bool): sync even the games whose last synchronization is recent
            games (Optional[Iterable[CardGame]]): the games to sync, all of them when None
        Returns:
            dict[CardGame, CatalogSyncOutcome]: what became of each game asked for, in the
                order of `CATALOG_LANGUAGES`
        """
        wanted = set(CATALOG_LANGUAGES if games is None else games)
        outcomes = {}

        for game in (game for game in CATALOG_LANGUAGES if game in wanted):
            try:
                outcomes[game] = self.sync_game(game, force=force)
            except Exception:  # pylint: disable=broad-exception-caught
                # `_download` logged the trace; the exit code of the job is what cron sees.
                outcomes[game] = CatalogSyncOutcome.FAILED

        return outcomes

    def sync_game(self, game: CardGame, *, force: bool = False) -> CatalogSyncOutcome:
        """Download the whole catalog of a game and store it, if it is time

        One run of a game at a time: a run that finds the lock of its game taken leaves at
        once. A language is only recorded as synchronized in `card_catalog` after all its
        cards are stored, so a failure halfway leaves the cards written and the catalog
        incomplete, and the next run does everything again (the writes are upserts).

        Args:
            game (CardGame): game of the catalog
            force (bool): sync even if the last synchronization is recent
        Returns:
            CatalogSyncOutcome: `BUSY` when another run of the game holds the lock,
                `UP_TO_DATE` when no language is 15 days old or missing,
                `SYNCED` when the catalog was downloaded
        Raises:
            RepositoryException: when the database failed
            requests.RequestException: when the API was unreachable or failed
            ValueError: when the API answered in a shape it should not
            CatalogTooSmallError: when a language came with too few cards
        """
        if not self._repo.try_lock_catalog(game):
            logger.info("Another %s catalog synchronization is running; leaving it.", game.value)

            return CatalogSyncOutcome.BUSY

        try:
            moment = datetime_utils.now()

            if not force and not self._is_due(game, moment):
                logger.info("The %s catalog is up to date; nothing to do.", game.value)

                return CatalogSyncOutcome.UP_TO_DATE

            self._download(game, moment)

            return CatalogSyncOutcome.SYNCED
        finally:
            self._repo.unlock_catalog(game)

    def _is_due(self, game: CardGame, moment: datetime) -> bool:
        """Whether some language of the game has no synchronization, or one 15 days old or more.

        Args:
            game (CardGame): game of the catalog
            moment (datetime): now
        Returns:
            bool: True when the catalog has to be downloaded again
        """
        synced = self._repo.get_catalog(game)

        return any(
            lang not in synced or moment - synced[lang] >= CATALOG_MAX_AGE
            for lang in CATALOG_LANGUAGES[game]
        )

    def _download(self, game: CardGame, moment: datetime) -> None:
        """Fetch every language of the game and store them, logging the run.

        Args:
            game (CardGame): game of the catalog
            moment (datetime): start of the run, the moment every row is stamped with
        """
        started = time.monotonic()
        logger.info("%s catalog synchronization started.", game.value)
        totals = {}
        before = self._repo.get_catalog_sizes(game)
        client = self._clients[game]

        try:
            for lang in CATALOG_LANGUAGES[game]:
                totals[lang] = self._store(
                    game, lang, client.iter_catalog(lang), moment, before.get(lang, 0)
                )
        except Exception:
            logger.exception(
                "%s catalog synchronization failed after %.1f s with %s stored.",
                game.value,
                time.monotonic() - started,
                totals or "nothing",
            )
            raise

        logger.info(
            "%s catalog synchronization finished in %.1f s: %s cards (%s).",
            game.value,
            time.monotonic() - started,
            sum(totals.values()),
            ", ".join(f"{lang} {total}" for lang, total in totals.items()),
        )

    def _store(
        self,
        game: CardGame,
        lang: str,
        pages: Iterable[list[Card]],
        moment: datetime,
        before: int,
    ) -> int:
        """Store the cards of one language lot by lot, then record it as done.

        Args:
            game (CardGame): game of the catalog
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
        floor = CATALOG_MIN_SIZE[game][lang]

        for page in pages:
            for lot in chunks(page, LOT_SIZE):
                self._repo.save_cards(game, lot, fetched_at=moment)
                total += len(lot)

            logger.info("%s catalog (%s): %d cards stored.", game.value, lang, total)

        if total < max(floor, before / 2):
            raise CatalogTooSmallError(
                f"The {game.value} {lang} catalog came with {total} cards, against {before} "
                f"before and a floor of {floor}."
            )

        self._repo.mark_catalog_synced(game, lang, total, synced_at=moment)

        return total
