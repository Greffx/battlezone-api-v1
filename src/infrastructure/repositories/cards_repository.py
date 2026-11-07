"""
@module: cards repositories
"""

import logging
from datetime import datetime
from typing import Optional

from application.domain.enums.card_game import CardGame
from application.domain.models.card import Card
from infrastructure.db.queries.card_queries import (
    GET_CARD,
    EXISTS_COMPLETE_SEARCH_CONTAINED,
    GET_CARD_CATALOG,
    GET_CARD_CATALOG_SIZES,
    GET_CARD_SEARCH,
    GET_CARDS_BY_API_IDS,
    LIST_CARDS_BY_NAME,
    RELEASE_CATALOG_LOCK,
    TRY_CATALOG_LOCK,
    UPSERT_CARD,
    UPSERT_CARD_CATALOG,
    UPSERT_CARD_SEARCH,
)
from utils.exceptions.common_exceptions import RepositoryException
from utils.sql_db_utils import DbUtils

logger = logging.getLogger(__name__)

# The advisory lock of the catalog job of each game: 61 for the task, then the place of the game
# in `CardGame` from 1 (Pokémon is 610001, as it was when it was the only game). One lock a game
# lets two games load together and keeps a game from loading twice.
CATALOG_LOCK_BASE = 610001


def catalog_lock_key(game: CardGame) -> int:
    """The advisory lock key of the catalog job of a game.

    Args:
        game (CardGame): game of the catalog
    Returns:
        int: key, different for every game
    """
    return CATALOG_LOCK_BASE + list(CardGame).index(game)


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
        self, game: CardGame, term: str, lang: str, *, limit: Optional[int] = None
    ) -> list[Card]:
        """Stored cards of a game and language whose name contains the term,
        with no regard to case or accents

        Args:
            game (CardGame): game of the search
            term (str): normalized term
            lang (str): language of the names
            limit (Optional[int]): most cards to answer, every one when None
        Returns:
            list[Card]: cards found, by name
        Raises:
            RepositoryException: when the query fails
        """
        try:
            with self._conn.cursor() as cur:
                cur.execute(
                    LIST_CARDS_BY_NAME,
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
                cur.execute(TRY_CATALOG_LOCK, {"key": catalog_lock_key(game)})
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
                cur.execute(RELEASE_CATALOG_LOCK, {"key": catalog_lock_key(game)})

            self._conn.commit()
        except Exception as exc:
            self._conn.rollback()
            logger.exception(exc)
            raise RepositoryException(f"Error while unlocking card catalog: {exc}") from exc

    @staticmethod
    def _upsert_cards(cur, game: CardGame, cards: list[Card], *, fetched_at: datetime) -> None:
        """Upsert cards on an open cursor, with no commit."""
        for card in cards:
            cur.execute(
                UPSERT_CARD,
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
                },
            )
