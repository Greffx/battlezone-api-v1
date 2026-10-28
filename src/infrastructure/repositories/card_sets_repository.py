"""
@module: card sets repositories
"""

import logging
from typing import Optional

from application.domain.enums.card_game import CardGame
from application.domain.models.card_set import CardSet
from infrastructure.db.queries.card_set_queries import (
    CREATE_CARD_SET,
    GET_CARD_SET,
    LIST_CARD_SET_API_IDS,
)
from utils.exceptions.common_exceptions import RepositoryException
from utils.sql_db_utils import DbUtils

logger = logging.getLogger(__name__)


class CardSetsRepository:
    """Card sets repository class: the editions of each game by their code"""

    def __init__(self, connection: Optional[DbUtils] = None):
        self._conn = connection or DbUtils.connect()

    def get(self, game: CardGame, code: str) -> Optional[CardSet]:
        """The edition of a game with this official code

        Args:
            game (CardGame): game of the edition
            code (str): official code, in capitals
        Returns:
            Optional[CardSet]: the edition, None when the code is not stored
        Raises:
            RepositoryException: when the query fails
        """
        try:
            with self._conn.cursor() as cur:
                cur.execute(GET_CARD_SET, {"game": game.value, "code": code})
                row = cur.fetchone()

                return CardSet.model_validate(row) if row else None
        except Exception as exc:
            logger.exception(exc)
            raise RepositoryException(f"Error while reading card set: {exc}") from exc

    def list_api_set_ids(self, game: CardGame) -> set[str]:
        """The ids on the API of the editions already stored for a game

        Args:
            game (CardGame): game of the editions
        Returns:
            set[str]: ids of the stored editions
        Raises:
            RepositoryException: when the query fails
        """
        try:
            with self._conn.cursor() as cur:
                cur.execute(LIST_CARD_SET_API_IDS, {"game": game.value})

                return {row["api_set_id"] for row in cur.fetchall()}
        except Exception as exc:
            logger.exception(exc)
            raise RepositoryException(f"Error while listing card sets: {exc}") from exc

    def save(self, card_sets: list[CardSet]) -> None:
        """Store editions, keeping the one already stored for a code

        Args:
            card_sets (list[CardSet]): editions to store, with `updated_at`
        Raises:
            RepositoryException: when a write fails
        """
        try:
            with self._conn.cursor() as cur:
                for card_set in card_sets:
                    cur.execute(
                        CREATE_CARD_SET,
                        {
                            "game": card_set.game.value,
                            "code": card_set.code,
                            "api_set_id": card_set.api_set_id,
                            "name": card_set.name,
                            "updated_at": card_set.updated_at,
                        },
                    )

                self._conn.commit()
        except Exception as exc:
            self._conn.rollback()
            logger.exception(exc)
            raise RepositoryException(f"Error while saving card sets: {exc}") from exc
