"""
@module: player repositories
"""

import logging
from typing import Optional

from infrastructure.db.queries.player_queries import PLAYER_EXISTS_BY_USER
from utils.exceptions.common_exceptions import RepositoryException
from utils.sql_db_utils import DbUtils

logger = logging.getLogger(__name__)


class PlayersRepository:
    """Players repositories class"""

    def __init__(self, connection: Optional[DbUtils] = None):
        self._conn = connection or DbUtils.connect()

    def exists_by_user_id(self, user_id: int) -> bool:
        """Whether a user already has a player profile

        Args:
            user_id (int): user id
        Returns:
            bool: True when the user plays, False otherwise
        Raises:
            RepositoryException: when the query fails
        """
        try:
            with self._conn.cursor() as cur:
                cur.execute(PLAYER_EXISTS_BY_USER, {"user_id": user_id})
                return cur.fetchone() is not None
        except Exception as exc:
            logger.error(exc)
            raise RepositoryException(f"Error while searching player by user: {exc}") from exc
