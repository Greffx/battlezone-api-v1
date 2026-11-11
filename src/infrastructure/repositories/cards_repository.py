"""
@module: cards repositories
"""

import logging
from datetime import datetime
from typing import Optional

from psycopg2.extras import execute_batch

from application.domain.enums.card_game import CardGame
from application.domain.models.card import Card
from infrastructure.db.queries.card_queries import (
    DELETE_STALE_CARDS,
    GET_CARD,
    EXISTS_COMPLETE_SEARCH_CONTAINED,
    GET_LAST_CARD_ID,
    GET_CARD_CATALOG,
    GET_CARD_CATALOG_SIZES,
    GET_CARD_SEARCH,
    GET_CARDS_BY_API_IDS,
    LIST_CARDS_BY_NAME,
    LIST_CARDS_BY_NAME_ONE_PER_NAME,
    LIST_CARDS_NAMED,
    RELEASE_CATALOG_LOCK,
    SET_SESSION_STATEMENT_TIMEOUT,
    SET_STATEMENT_TIMEOUT,
    TRY_CATALOG_LOCK,
    UPSERT_CARD,
    UPSERT_CARD_CATALOG,
    UPSERT_CARD_SEARCH,
)
from utils.exceptions.common_exceptions import RepositoryException
from utils.sql_db_utils import DbUtils

logger = logging.getLogger(__name__)

# The advisory lock of the catalog job of each game: 61 for the task, then one number a game
# (Pokémon is 610001, as it was when it was the only game). One lock a game lets two games load
# together and keeps a game from loading twice. Written out, and not taken from the order of the
# enum, so a game added or moved in `CardGame` never changes the lock of another; 640001 is the
# waitlist job's.
CATALOG_LOCK_KEYS = {
    CardGame.POKEMON: 610001,
    CardGame.MAGIC: 610002,
    CardGame.YUGIOH: 610003,
    CardGame.LORCANA: 610004,
    CardGame.ONE_PIECE: 610005,
    CardGame.RIFTBOUND: 610006,
    CardGame.DIGIMON: 610007,
}
# The cards written to a round trip when a catalog is stored.
UPSERT_PAGE_SIZE = 1000
# The longest any call of the catalog job to the database may run: the delete of the cards a
# source dropped took 0.6 s with 2,000 saved decklists of 200 cards, and a lock someone holds on
# `card` must not hold the job, and the lock of its game, past this.
CATALOG_STATEMENT_TIMEOUT_MS = 120_000


def _escape_like(term: str) -> str:
    """Escape the LIKE wildcards, so the term is matched as typed."""
    return term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


class CardsRepository:
    """Cards repository class: the cards the deck builder already fetched"""

    def __init__(self, connection: Optional[DbUtils] = None):
        self._conn = connection or DbUtils.connect()

    def get(self, game: CardGame, api_id: str) -> Optional[Card]:
        """A stored card of a game by its id on the API, the Portuguese one
        first where both languages are stored

        Args:
            game (CardGame): game of the card
            api_id (str): id of the card on the API of the game
        Returns:
            Optional[Card]: the card, None when it was never fetched
        Raises:
            RepositoryException: when the query fails
        """
        try:
            with self._conn.cursor() as cur:
                cur.execute(GET_CARD, {"game": game.value, "api_id": api_id})
                row = cur.fetchone()

                return Card.model_validate(row) if row else None
        except Exception as exc:
            # A failed read must not abort the connection for the cards that follow.
            self._conn.rollback()
            logger.exception(exc)
            raise RepositoryException(f"Error while reading card: {exc}") from exc

    def release(self) -> None:
        """End the open transaction, so a read does not hold its locks while the caller waits"""
        self._conn.rollback()

    def get_many(self, game: CardGame, api_ids: list[str]) -> dict[str, Card]:
        """The stored cards of a game by their ids on the API, the Portuguese
        row of an id first where both languages are stored

        Args:
            game (CardGame): game of the cards
            api_ids (list[str]): ids of the cards on the API of the game
        Returns:
            dict[str, Card]: card by id; an id never fetched is missing
        Raises:
            RepositoryException: when the query fails
        """
        try:
            with self._conn.cursor() as cur:
                cur.execute(GET_CARDS_BY_API_IDS, {"game": game.value, "api_ids": api_ids})
                found: dict[str, Card] = {}

                for row in cur.fetchall():
                    found.setdefault(row["api_id"], Card.model_validate(row))

                return found
        except Exception as exc:
            logger.exception(exc)
            raise RepositoryException(f"Error while reading cards: {exc}") from exc

    def get_searched_at(self, game: CardGame, term: str, lang: str) -> Optional[datetime]:
        """When a term was last searched on the API of the game, in a language

        Args:
            game (CardGame): game of the search
            term (str): normalized term
            lang (str): language of the search
        Returns:
            Optional[datetime]: moment of the last search, None if never
        Raises:
            RepositoryException: when the query fails
        """
        try:
            with self._conn.cursor() as cur:
                cur.execute(
                    GET_CARD_SEARCH, {"game": game.value, "term": term, "lang": lang}
                )
                row = cur.fetchone()

                return row["searched_at"] if row else None
        except Exception as exc:
            logger.exception(exc)
            raise RepositoryException(f"Error while reading card search: {exc}") from exc

    def has_complete_search_contained(
        self, game: CardGame, term: str, lang: str, *, since: datetime
    ) -> bool:
        """Whether a shorter term that this one holds was searched completely

        Args:
            game (CardGame): game of the search
            term (str): the key of the term, as `get_searched_at` takes it
            lang (str): language of the search
            since (datetime): the oldest moment a search still counts from
        Returns:
            bool: True when some other term inside this one has a complete
                search made after `since`
        Raises:
            RepositoryException: when the query fails
        """
        try:
            with self._conn.cursor() as cur:
                cur.execute(
                    EXISTS_COMPLETE_SEARCH_CONTAINED,
                    {"game": game.value, "term": term, "lang": lang, "since": since},
                )

                return cur.fetchone() is not None
        except Exception as exc:
            logger.exception(exc)
            raise RepositoryException(f"Error while reading card search: {exc}") from exc

    def list_by_name(
        self,
        game: CardGame,
        term: str,
        lang: str,
        *,
        limit: Optional[int] = None,
        one_per_name: bool = False,
    ) -> list[Card]:
        """Stored cards of a game and language whose name contains the term,
        with no regard to case or accents

        Args:
            game (CardGame): game of the search
            term (str): normalized term
            lang (str): language of the names
            limit (Optional[int]): most cards to answer, every one when None
            one_per_name (bool): one card for each name before the cut, the one with a
                picture and then the lowest id; what the search of a game that shows one
                line a name needs for a page of 60 to be 60 names
        Returns:
            list[Card]: cards found, by name
        Raises:
            RepositoryException: when the query fails
        """
        try:
            with self._conn.cursor() as cur:
                cur.execute(
                    LIST_CARDS_BY_NAME_ONE_PER_NAME if one_per_name else LIST_CARDS_BY_NAME,
                    {
                        "game": game.value,
                        "term": _escape_like(term),
                        "lang": lang,
                        "limit": limit,
                    },
                )

                return [Card.model_validate(row) for row in cur.fetchall()]
        except Exception as exc:
            logger.exception(exc)
            raise RepositoryException(f"Error while listing cards by name: {exc}") from exc

    def list_named(self, game: CardGame, name: str, lang: str) -> list[Card]:
        """Every stored print of a card of this exact name, with no regard to case or
        accents, by either of its names

        Args:
            game (CardGame): game of the card
            name (str): the name, as the line of an import wrote it
            lang (str): language of the names
        Returns:
            list[Card]: the cards, in the order of the search
        Raises:
            RepositoryException: when the query fails
        """
        try:
            with self._conn.cursor() as cur:
                cur.execute(
                    LIST_CARDS_NAMED,
                    {
                        "game": game.value,
                        "term": _escape_like(name),
                        "exact": name,
                        "lang": lang,
                    },
                )

                return [Card.model_validate(row) for row in cur.fetchall()]
        except Exception as exc:
            logger.exception(exc)
            raise RepositoryException(f"Error while listing cards named: {exc}") from exc

    def delete_stale_cards(
        self,
        game: CardGame,
        lang: str,
        *,
        before: datetime,
        limit: int,
        after_id: int = 0,
        since: datetime = datetime.min,
    ) -> int:
        """Delete the cards of a game and language that no load has stamped since `before`
        and that no decklist uses, the oldest first and at most `limit`

        The writes of a load stamp every card the source still has, so what is older is gone
        from the source. A card in a decklist or in a saved decklist stays, whatever its age:
        the format check and the picture read it by `api_id`. The delete runs for
        `CATALOG_STATEMENT_TIMEOUT_MS` at most, and its plan has no nested loop.

        Args:
            game (CardGame): game of the catalog
            lang (str): language that was just loaded to the end
            before (datetime): the oldest stamp that is kept
            limit (int): the most cards to delete
            after_id (int): only the cards with an id higher than this one, those a load created
                after `last_card_id` read it; 0 for all
            since (datetime): the oldest stamp deleted; the default is all of them. A refused load
                gives its own moment: a search that stamped a card before it is not the load's
        Returns:
            int: how many cards were deleted
        Raises:
            RepositoryException: when the delete fails or takes more than the timeout; the
                transaction is rolled back and nothing is deleted
        """
        try:
            with self._conn.cursor() as cur:
                cur.execute(SET_STATEMENT_TIMEOUT, {"ms": str(CATALOG_STATEMENT_TIMEOUT_MS)})
                cur.execute(
                    DELETE_STALE_CARDS,
                    {
                        "game": game.value,
                        "lang": lang,
                        "before": before,
                        "limit": limit,
                        "after_id": after_id,
                        "since": since,
                    },
                )
                deleted = cur.rowcount
            self._conn.commit()

            return deleted
        except Exception as exc:
            self._conn.rollback()
            logger.exception(exc)
            raise RepositoryException(f"Error while deleting stale cards: {exc}") from exc

    def last_card_id(self) -> int:
        """The highest id in `card`, 0 when it is empty

        A card created after this call has a higher id, and one only updated keeps its own: it
        tells the rows a load created from those it found. Ends the transaction.

        Returns:
            int: the id
        Raises:
            RepositoryException: when the query fails
        """
        try:
            with self._conn.cursor() as cur:
                cur.execute(GET_LAST_CARD_ID)
                last = cur.fetchone()["id"]

            self._conn.commit()

            return last
        except Exception as exc:
            self._conn.rollback()
            logger.exception(exc)
            raise RepositoryException(f"Error while reading the last card id: {exc}") from exc

    def set_session_timeout(self) -> None:
        """Limit every statement of this connection to `CATALOG_STATEMENT_TIMEOUT_MS`

        The timeout of PostgreSQL counts the wait for a lock too, so a table someone holds ends
        a call in an error. It lasts for the connection, the commits included.

        Raises:
            RepositoryException: when the query fails
        """
        try:
            with self._conn.cursor() as cur:
                cur.execute(
                    SET_SESSION_STATEMENT_TIMEOUT, {"ms": str(CATALOG_STATEMENT_TIMEOUT_MS)}
                )

            self._conn.commit()
        except Exception as exc:
            self._conn.rollback()
            logger.exception(exc)
            raise RepositoryException(f"Error while limiting the statements: {exc}") from exc

    def save_search(
        self,
        game: CardGame,
        term: str,
        lang: str,
        cards: list[Card],
        *,
        searched_at: datetime,
        complete: bool = False,
    ) -> None:
        """Store what the API answered for a term, and remember the term

        One transaction: a term is never remembered without its cards.

        Args:
            game (CardGame): game of the search
            term (str): the key of the term
            lang (str): language of the search
            cards (list[Card]): cards the API answered, upserted by
                (game, api_id, lang)
            searched_at (datetime): moment of the search, also the fetch moment
            complete (bool): whether the API answered every card of the term
        Raises:
            RepositoryException: when a write fails
        """
        try:
            with self._conn.cursor() as cur:
                self._upsert_cards(cur, game, cards, fetched_at=searched_at)
                cur.execute(
                    UPSERT_CARD_SEARCH,
                    {
                        "game": game.value,
                        "term": term,
                        "lang": lang,
                        "searched_at": searched_at,
                        "complete": complete,
                    },
                )
                self._conn.commit()
        except Exception as exc:
            self._conn.rollback()
            logger.exception(exc)
            raise RepositoryException(f"Error while saving card search: {exc}") from exc

    def save_cards(self, game: CardGame, cards: list[Card], *, fetched_at: datetime) -> None:
        """Store cards fetched one by one, with no search term behind them

        Args:
            game (CardGame): game of the cards
            cards (list[Card]): cards to upsert by (game, api_id, lang)
            fetched_at (datetime): moment they were fetched
        Raises:
            RepositoryException: when a write fails
        """
        try:
            with self._conn.cursor() as cur:
                self._upsert_cards(cur, game, cards, fetched_at=fetched_at)
                self._conn.commit()
        except Exception as exc:
            self._conn.rollback()
            logger.exception(exc)
            raise RepositoryException(f"Error while saving cards: {exc}") from exc

    def get_catalog(self, game: CardGame) -> dict[str, datetime]:
        """When each language of a game's catalog was last synchronized to the end

        The transaction ends here: the catalog job holds its connection through
        long HTTP calls, and an open one would hold a snapshot all that time.

        Args:
            game (CardGame): game of the catalog
        Returns:
            dict[str, datetime]: moment by language; a language never
                synchronized is missing
        Raises:
            RepositoryException: when the query fails
        """
        try:
            with self._conn.cursor() as cur:
                cur.execute(GET_CARD_CATALOG, {"game": game.value})
                synced = {row["lang"]: row["synced_at"] for row in cur.fetchall()}

            self._conn.commit()

            return synced
        except Exception as exc:
            self._conn.rollback()
            logger.exception(exc)
            raise RepositoryException(f"Error while reading card catalog: {exc}") from exc

    def get_catalog_sizes(self, game: CardGame) -> dict[str, int]:
        """How many cards each language of a game's catalog held when last synchronized

        Ends the transaction, like `get_catalog`.

        Args:
            game (CardGame): game of the catalog
        Returns:
            dict[str, int]: cards by language; a language never synchronized is missing
        Raises:
            RepositoryException: when the query fails
        """
        try:
            with self._conn.cursor() as cur:
                cur.execute(GET_CARD_CATALOG_SIZES, {"game": game.value})
                sizes = {row["lang"]: row["cards"] for row in cur.fetchall()}

            self._conn.commit()

            return sizes
        except Exception as exc:
            self._conn.rollback()
            logger.exception(exc)
            raise RepositoryException(f"Error while reading card catalog: {exc}") from exc

    def mark_catalog_synced(
        self, game: CardGame, lang: str, cards: int, *, synced_at: datetime
    ) -> None:
        """Record that a language of a game's catalog was synchronized to the end

        Args:
            game (CardGame): game of the catalog
            lang (str): language that finished
            cards (int): how many cards it stored
            synced_at (datetime): moment the synchronization started
        Raises:
            RepositoryException: when the write fails
        """
        try:
            with self._conn.cursor() as cur:
                cur.execute(
                    UPSERT_CARD_CATALOG,
                    {"game": game.value, "lang": lang, "synced_at": synced_at, "cards": cards},
                )
            self._conn.commit()
        except Exception as exc:
            self._conn.rollback()
            logger.exception(exc)
            raise RepositoryException(f"Error while saving card catalog: {exc}") from exc

    def try_lock_catalog(self, game: CardGame) -> bool:
        """Take the lock of the catalog job of a game, if nobody holds it

        The lock belongs to this connection until `unlock_catalog` or until the
        connection closes, and survives the commits in between.

        Args:
            game (CardGame): game of the catalog
        Returns:
            bool: True when taken, False when another run holds it
        Raises:
            RepositoryException: when the query fails
        """
        try:
            with self._conn.cursor() as cur:
                cur.execute(TRY_CATALOG_LOCK, {"key": CATALOG_LOCK_KEYS[game]})
                locked = cur.fetchone()["locked"]

            self._conn.commit()

            return locked
        except Exception as exc:
            self._conn.rollback()
            logger.exception(exc)
            raise RepositoryException(f"Error while locking card catalog: {exc}") from exc

    def unlock_catalog(self, game: CardGame) -> None:
        """Let go of the lock of the catalog job of a game

        Args:
            game (CardGame): game of the catalog
        Raises:
            RepositoryException: when the query fails
        """
        try:
            with self._conn.cursor() as cur:
                cur.execute(RELEASE_CATALOG_LOCK, {"key": CATALOG_LOCK_KEYS[game]})

            self._conn.commit()
        except Exception as exc:
            self._conn.rollback()
            logger.exception(exc)
            raise RepositoryException(f"Error while unlocking card catalog: {exc}") from exc

    @staticmethod
    def _upsert_cards(cur, game: CardGame, cards: list[Card], *, fetched_at: datetime) -> None:
        """Upsert cards on an open cursor, with no commit, a page of them to each round trip.

        `execute_batch` and not `execute_values`: a page with one `api_id` twice would make
        `ON CONFLICT` refuse to touch the row a second time.
        """
        execute_batch(
            cur,
            UPSERT_CARD,
            [
                {
                    "game": game.value,
                    "api_id": card.api_id,
                    "name": card.name,
                    "image_url": card.image_url,
                    "type": card.type,
                    "set_name": card.set_name,
                    "lang": card.lang,
                    "name_en": card.name_en,
                    "fetched_at": fetched_at,
                    "released_on": card.released_on,
                    "regulation_mark": card.regulation_mark,
                }
                for card in cards
            ],
            page_size=UPSERT_PAGE_SIZE,
        )
