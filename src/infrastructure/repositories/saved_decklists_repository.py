"""
@module: saved decklists repositories
"""

import logging
from typing import Optional

from psycopg2 import errors
from psycopg2.extras import Json

from application.domain.enums.card_game import CardGame
from application.domain.models.saved_decklist import SavedDecklist
from infrastructure.db.queries.saved_decklist_queries import (
    COUNT_SAVED_DECKLISTS_BY_PLAYER,
    CREATE_SAVED_DECKLIST,
    DELETE_SAVED_DECKLIST,
    GET_SAVED_DECKLIST,
    LIST_SAVED_DECKLISTS_BY_PLAYER,
    LOCK_SAVED_DECKLIST,
    UPDATE_SAVED_DECKLIST,
)
from utils.exceptions.common_exceptions import DuplicateRecordException, RepositoryException
from utils.sql_db_utils import DbUtils

logger = logging.getLogger(__name__)


def _cards(decklist: SavedDecklist) -> Json:
    """The cards as the JSONB keeps them: the camelCase keys the screen sends."""
    return Json([card.model_dump(by_alias=True, mode="json") for card in decklist.cards])


class SavedDecklistsRepository:
    """Saved decklists repositories class"""

    def __init__(self, connection: Optional[DbUtils] = None):
        self._conn = connection or DbUtils.connect()

    def list_by_player(
        self, player_id: int, *, game: Optional[CardGame] = None
    ) -> list[SavedDecklist]:
        """List the decklists of a player, latest change first

        Args:
            player_id (int): player id
            game (Optional[CardGame]): only the lists of this game; None for all
        Returns:
            list[SavedDecklist]: decklists, empty when the player has none
        Raises:
            RepositoryException: when the query fails
        """
        try:
            with self._conn.cursor() as cur:
                cur.execute(
                    LIST_SAVED_DECKLISTS_BY_PLAYER,
                    {"player_id": player_id, "game": game.value if game else None},
                )

                return [SavedDecklist.model_validate(row) for row in cur.fetchall()]
        except Exception as exc:
            logger.exception(exc)
            raise RepositoryException(f"Error while listing saved decklists: {exc}") from exc

    def get(
        self, decklist_id: int, player_id: int, *, lock: bool = False
    ) -> Optional[SavedDecklist]:
        """Get a decklist of a player

        With `lock`, the row stays locked and the transaction open until the
        caller ends it with update or release.

        Args:
            decklist_id (int): decklist id
            player_id (int): player the decklist must belong to
            lock (bool): whether to lock the row for a save
        Returns:
            Optional[SavedDecklist]: decklist, None when there is none of this player
        Raises:
            RepositoryException: when the query fails
        """
        try:
            with self._conn.cursor() as cur:
                cur.execute(
                    LOCK_SAVED_DECKLIST if lock else GET_SAVED_DECKLIST,
                    {"id": decklist_id, "player_id": player_id},
                )
                row = cur.fetchone()

                return SavedDecklist.model_validate(row) if row else None
        except Exception as exc:
            self._conn.rollback()
            logger.exception(exc)
            raise RepositoryException(f"Error while searching saved decklist: {exc}") from exc

    def release(self) -> None:
        """End the open transaction without writing, freeing any lock it holds

        A no-op once the transaction was committed.
        """
        self._conn.rollback()

    def count_by_player(self, player_id: int) -> int:
        """How many decklists a player keeps

        Args:
            player_id (int): player id
        Returns:
            int: number of decklists, of every game
        Raises:
            RepositoryException: when the query fails
        """
        try:
            with self._conn.cursor() as cur:
                cur.execute(COUNT_SAVED_DECKLISTS_BY_PLAYER, {"player_id": player_id})

                return cur.fetchone()["total"]
        except Exception as exc:
            logger.exception(exc)
            raise RepositoryException(f"Error while counting saved decklists: {exc}") from exc

    def create(self, decklist: SavedDecklist) -> SavedDecklist:
        """Insert a decklist

        Args:
            decklist (SavedDecklist): decklist to store
        Returns:
            SavedDecklist: decklist as stored
        Raises:
            DuplicateRecordException: the player has a list of this game with this name
            RepositoryException: when the write fails
        """
        try:
            with self._conn.cursor() as cur:
                cur.execute(
                    CREATE_SAVED_DECKLIST,
                    {
                        "player_id": decklist.player_id,
                        "game": decklist.game.value,
                        "name": decklist.name,
                        "cards": _cards(decklist),
                        "client_saved_at": decklist.client_saved_at,
                        "created_at": decklist.created_at,
                        "updated_at": decklist.updated_at,
                    },
                )
                decklist_id = cur.fetchone()["id"]
                cur.execute(
                    GET_SAVED_DECKLIST, {"id": decklist_id, "player_id": decklist.player_id}
                )
                row = cur.fetchone()
                self._conn.commit()

                return SavedDecklist.model_validate(row)
        except errors.UniqueViolation as exc:
            self._conn.rollback()
            raise DuplicateRecordException(f"Saved decklist name taken: {exc}") from exc
        except Exception as exc:
            self._conn.rollback()
            logger.exception(exc)
            raise RepositoryException(f"Error while creating saved decklist: {exc}") from exc

    def update(self, decklist: SavedDecklist) -> SavedDecklist:
        """Write the name, the cards and the stamp of a decklist

        Commits, which also ends the transaction a locked get left open.

        Args:
            decklist (SavedDecklist): decklist to store; a null
                `client_saved_at` keeps the one already stored
        Returns:
            SavedDecklist: decklist as stored
        Raises:
            DuplicateRecordException: the player has another list of this
                game with this name
            RepositoryException: when the write fails
        """
        params = {"id": decklist.id, "player_id": decklist.player_id}

        try:
            with self._conn.cursor() as cur:
                cur.execute(
                    UPDATE_SAVED_DECKLIST,
                    {
                        **params,
                        "name": decklist.name,
                        "cards": _cards(decklist),
                        "client_saved_at": decklist.client_saved_at,
                        "updated_at": decklist.updated_at,
                    },
                )
                cur.execute(GET_SAVED_DECKLIST, params)
                row = cur.fetchone()
                self._conn.commit()

                return SavedDecklist.model_validate(row)
        except errors.UniqueViolation as exc:
            self._conn.rollback()
            raise DuplicateRecordException(f"Saved decklist name taken: {exc}") from exc
        except Exception as exc:
            self._conn.rollback()
            logger.exception(exc)
            raise RepositoryException(f"Error while updating saved decklist: {exc}") from exc

    def delete(self, decklist_id: int, player_id: int) -> bool:
        """Delete a decklist of a player

        Args:
            decklist_id (int): decklist id
            player_id (int): player the decklist must belong to
        Returns:
            bool: True when a decklist was deleted, False when there was none
                of this player
        Raises:
            RepositoryException: when the write fails
        """
        try:
            with self._conn.cursor() as cur:
                cur.execute(DELETE_SAVED_DECKLIST, {"id": decklist_id, "player_id": player_id})
                deleted = cur.rowcount > 0
                self._conn.commit()

                return deleted
        except Exception as exc:
            self._conn.rollback()
            logger.exception(exc)
            raise RepositoryException(f"Error while deleting saved decklist: {exc}") from exc
