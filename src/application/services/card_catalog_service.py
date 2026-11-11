"""
@module: card catalog service class
"""

import logging
import signal
import threading
import time
from contextlib import contextmanager
from datetime import datetime, timedelta
from typing import Iterable, Iterator, Optional

from application.domain.enums.card_game import CardGame
from application.domain.enums.catalog_sync_outcome import CatalogSyncOutcome
from application.domain.models.card import Card
from infrastructure.clients.card_clients import default_clients
from infrastructure.repositories.cards_repository import CardsRepository
from utils import datetime_utils
from utils.exceptions.common_exceptions import RepositoryException

logger = logging.getLogger(__name__)

# A synchronization that finished is good for this long; the job runs every day
# and only works once a language of a game is this old (or missing).
CATALOG_MAX_AGE = timedelta(days=15)
# A card that two loads in a row did not bring is gone from the source, and is deleted when
# the second one finishes (unless a decklist has it): its stamp is older than two loads.
CATALOG_STALE_AFTER = 2 * CATALOG_MAX_AGE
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
# A language that is made from another one: the Portuguese cards of Pokémon are completed from
# the English ones (see TcgdexClient.iter_catalog), so Portuguese due brings English with it.
# The other way round, and every other pair of languages, load on their own.
CATALOG_NEEDS = {(CardGame.POKEMON, "pt"): "en"}
# The fewest cards a language of a game may come with, whatever was stored before: the first
# load has nothing to be compared with, and an API answering 50 cards is not a catalog. About
# half of what each API had on 07/11/2026 (in parentheses): the sizes only grow, slowly.
CATALOG_MIN_SIZE = {
    CardGame.POKEMON: {"en": 10_000, "pt": 7_000},  # 21432 and 14189
    CardGame.MAGIC: {"en": 17_000},  # 35062 oracle cards, the extras left out
    CardGame.YUGIOH: {"en": 7_000, "pt": 5_000},  # 14656 and 10887
    CardGame.LORCANA: {"en": 1_400},  # 2720 names, one print for each
    CardGame.ONE_PIECE: {"en": 2_500},  # 5009 printings
    CardGame.RIFTBOUND: {"en": 700},  # 1451
    CardGame.DIGIMON: {"en": 2_300},  # 4586
}
# The most a language may come with: four times its floor, at least 1.6 times the real catalog of
# every game (Pokémon en 23,912 items of 40,000 is 1.67; Magic 39,287 of 68,000 is 1.73). A source
# that goes on without end is stopped here and is no catalog, the same as one that comes short.
# Past 75% of it, counting the items the source brought (the discarded ones too, as the ceiling
# does), a warning says the ceiling and the floor are due to be raised.
# shortcut: absolute, and not relative to the last load, so a source cannot grow its own ceiling
# by growing; raise the floor and the ceiling together when a game passes 75% of it.
CATALOG_CEILING_FACTOR = 4
CATALOG_CEILING_WARN_SHARE = 0.75
# The most one load may delete of a language, as a share of what that load brought: a source that
# answers half of itself (two partial answers in a row) loses a tenth of the catalog, not half;
# what is left waits for the next load.
CATALOG_DELETE_MAX_SHARE = 0.10
# The longest a game may take: the slowest load measured was 375 s.
CATALOG_GAME_DEADLINE_SECONDS = 45 * 60


class CatalogTooSmallError(Exception):
    """A language came back under its floor, or with less than half of what was stored last
    time: an API that answered 200 and little else is no catalog, and it is not recorded."""


@contextmanager
def _deadline(seconds: float) -> Iterator[threading.Event]:
    """Stop the code inside after `seconds`, with a TimeoutError.

    The timeout of `requests` is for each wait on the socket, and a server that gives one byte
    every few seconds never trips it; only an interruption of the process does. The interruption
    lands between two instructions of the code inside: if it is a call to the database, the
    error comes after that call, so the deadline is `seconds` plus the longest call (the delete
    of the stale cards is limited by its own statement timeout). The error can also arrive
    changed into another, when the alarm falls inside the reading of `requests`.

    shortcut: SIGALRM exists on Linux only, where cron runs the job, and only the main thread
    can take it: elsewhere (Windows, a test in a thread) there is no deadline; move the
    download to a thread with a join timeout if the job ever runs somewhere else.

    Args:
        seconds (float): the time allowed
    Yields:
        threading.Event: set when the deadline was what stopped the block, whatever error
            reaches the caller
    Raises:
        TimeoutError: from inside the block, when the time is over
    """
    expired = threading.Event()

    if not (hasattr(signal, "setitimer") and threading.current_thread() is threading.main_thread()):
        yield expired

        return

    def expire(unused_signum, unused_frame):
        expired.set()

        raise TimeoutError(f"The synchronization took more than {seconds:.0f} s.")

    previous = signal.signal(signal.SIGALRM, expire)
    signal.setitimer(signal.ITIMER_REAL, seconds)

    try:
        yield expired
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, previous)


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
        self._clients = clients or default_clients()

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
        """Download the catalog of a game and store it, if it is time

        One run of a game at a time: a run that finds the lock of its game taken leaves at
        once. A language is only recorded as synchronized in `card_catalog` after all its
        cards are stored, so a failure halfway leaves the cards written and the catalog
        incomplete, and the next run does everything again (the writes are upserts). Only
        the languages that are due are downloaded, each with its own 15 days. The game has
        `CATALOG_GAME_DEADLINE_SECONDS` to finish, plus the longest call to the database that was
        running (every call is limited to `CATALOG_STATEMENT_TIMEOUT_MS`, set for the connection
        as soon as the lock is taken).

        Args:
            game (CardGame): game of the catalog
            force (bool): sync every language even if the last synchronization is recent
        Returns:
            CatalogSyncOutcome: `BUSY` when another run of the game holds the lock (logged
                as a warning: a lock that stays taken is a run stuck),
                `UP_TO_DATE` when no language is 15 days old or missing,
                `SYNCED` when the catalog was downloaded
        Raises:
            RepositoryException: when the database failed
            requests.RequestException: when the API was unreachable or failed
            ValueError: when the API answered in a shape it should not, or with more than
                the ceiling
            TimeoutError: when the game took more than `CATALOG_GAME_DEADLINE_SECONDS` plus
                the longest call to the database that was running; as the read error of
                `requests` when the alarm fell inside the download (the log says the deadline
                either way)
            CatalogTooSmallError: when a language came with too few cards
        """
        if not self._repo.try_lock_catalog(game):
            logger.warning(
                "Another %s catalog synchronization holds the lock; if it is the cron of "
                "yesterday, it is stuck.",
                game.value,
            )

            return CatalogSyncOutcome.BUSY

        try:
            self._repo.set_session_timeout()
            moment = datetime_utils.now()
            languages = self._languages_to_load(game, moment, force)

            if not languages:
                logger.info("The %s catalog is up to date; nothing to do.", game.value)

                return CatalogSyncOutcome.UP_TO_DATE

            with _deadline(CATALOG_GAME_DEADLINE_SECONDS) as expired:
                try:
                    self._download(game, languages, moment)
                except Exception:
                    if expired.is_set():
                        logger.error(
                            "%s catalog synchronization stopped by the deadline of %d s.",
                            game.value,
                            CATALOG_GAME_DEADLINE_SECONDS,
                        )

                    raise

            return CatalogSyncOutcome.SYNCED
        finally:
            self._repo.unlock_catalog(game)

    def _languages_to_load(self, game: CardGame, moment: datetime, force: bool) -> list[str]:
        """The languages of the game to download: the missing ones, those synchronized 15
        days ago or more, and the ones they are made from (`CATALOG_NEEDS`); all with `force`.

        Args:
            game (CardGame): game of the catalog
            moment (datetime): now
            force (bool): load every language
        Returns:
            list[str]: the languages, in the order of `CATALOG_LANGUAGES`; none when the
                catalog is up to date
        """
        languages = CATALOG_LANGUAGES[game]

        if force:
            return list(languages)

        synced = self._repo.get_catalog(game)
        due = {
            lang
            for lang in languages
            if lang not in synced or moment - synced[lang] >= CATALOG_MAX_AGE
        }
        due |= {
            need
            for (needing, lang), need in CATALOG_NEEDS.items()
            if needing == game and lang in due
        }

        return [lang for lang in languages if lang in due]

    def _download(self, game: CardGame, languages: list[str], moment: datetime) -> None:
        """Fetch these languages of the game and store them, logging the run.

        Args:
            game (CardGame): game of the catalog
            languages (list[str]): the languages to load, in order
            moment (datetime): start of the run, the moment every row is stamped with
        """
        started = time.monotonic()
        logger.info("%s catalog synchronization started.", game.value)
        totals = {}
        before = self._repo.get_catalog_sizes(game)
        first_id = self._repo.last_card_id()
        client = self._clients[game]

        try:
            for lang in languages:
                totals[lang] = self._store(
                    game,
                    lang,
                    client.iter_catalog(lang),
                    moment,
                    before=before.get(lang, 0),
                    first_id=first_id,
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

    def _discard_created(
        self, game: CardGame, lang: str, moment: datetime, ceiling: int, first_id: int
    ) -> None:
        """Delete what a load refused for the ceiling created in the language: the cards stamped
        with its moment whose id is above `first_id`, the ones in a decklist left. A card the load
        only updated keeps its id, and so does its place. Nothing is raised: the load fails with
        its own error either way.

        Args:
            game (CardGame): game of the catalog
            lang (str): language of the refused load
            moment (datetime): start of the run, the stamp of its cards
            ceiling (int): the most cards the load could have created
            first_id (int): the highest id of `card` before the run
        """
        try:
            deleted = self._repo.delete_stale_cards(
                game,
                lang,
                before=moment + timedelta(microseconds=1),
                limit=ceiling,
                after_id=first_id,
                since=moment,
            )
        except RepositoryException:
            logger.error(
                "%s catalog (%s): the cards of the refused load could not be deleted.",
                game.value,
                lang,
            )

            return

        logger.warning(
            "%s catalog (%s): %d cards the refused load had created were deleted.",
            game.value,
            lang,
            deleted,
        )

    def _store(
        self,
        game: CardGame,
        lang: str,
        pages: Iterable[list[Card]],
        moment: datetime,
        *,
        before: int,
        first_id: int,
    ) -> int:
        """Store the cards of one language lot by lot, then record it as done.

        The cards are counted by `api_id`: a source that repeats itself does not reach the
        floor with copies. After the floor and before the record, the cards the source no
        longer has are deleted (see `CardsRepository.delete_stale_cards`), a tenth of the
        language at most (`CATALOG_DELETE_MAX_SHARE`). A ceiling of four times the floor, on
        the items the client yielded and the ones it discarded, stops a source without end,
        and a load refused by it deletes the cards it created (the ones with an id above
        `first_id`), so a source cannot fill the table with what it never finishes.

        Args:
            game (CardGame): game of the catalog
            lang (str): language of the cards
            pages (Iterable[list[Card]]): the cards as the client yields them, in lots;
                the API is called while this is iterated
            moment (datetime): the moment of the run
            before (int): the cards the last complete synchronization stored, 0 if none
            first_id (int): the highest id of `card` before the run; a card above it was
                created by the run
        Returns:
            int: how many different cards were stored
        Raises:
            CatalogTooSmallError: fewer than the floor of the language
                (`CATALOG_MIN_SIZE`) or than half of `before`; what was stored stays, the
                language is not recorded and the old record stands
            ValueError: more items than the ceiling; the cards the load created are deleted
                (the ones a decklist has stay) and the language is not recorded
        """
        ids = set()
        items = 0
        floor = CATALOG_MIN_SIZE[game][lang]
        ceiling = CATALOG_CEILING_FACTOR * floor

        for lot in pages:
            # The items the client discarded count too: a stream of only bad cards ends here.
            items += len(lot) + getattr(lot, "skipped", 0)

            if items > ceiling:
                self._discard_created(game, lang, moment, ceiling, first_id)

                raise ValueError(
                    f"The {game.value} {lang} catalog came with more than {ceiling} cards: "
                    "more than expected."
                )

            self._repo.save_cards(game, lot, fetched_at=moment)
            ids.update(card.api_id for card in lot)
            logger.info("%s catalog (%s): %d cards stored.", game.value, lang, len(ids))

        total = len(ids)

        if total < max(floor, before / 2):
            raise CatalogTooSmallError(
                f"The {game.value} {lang} catalog came with {total} cards, against {before} "
                f"before and a floor of {floor}."
            )

        if items > CATALOG_CEILING_WARN_SHARE * ceiling:
            logger.warning(
                "The %s %s catalog is close to the ceiling: %d items of %d; raise the floor and "
                "the ceiling.",
                game.value,
                lang,
                items,
                ceiling,
            )

        limit = max(1, int(total * CATALOG_DELETE_MAX_SHARE))
        deleted = self._repo.delete_stale_cards(
            game, lang, before=moment - CATALOG_STALE_AFTER, limit=limit
        )
        logger.info(
            "%s catalog (%s): %d cards no longer in the source deleted.", game.value, lang, deleted
        )

        if deleted >= limit:
            logger.warning(
                "%s catalog (%s): %d cards no longer in the source deleted, the most one load "
                "may; the rest wait for the next.",
                game.value,
                lang,
                deleted,
            )

        self._repo.mark_catalog_synced(game, lang, total, synced_at=moment)

        return total
