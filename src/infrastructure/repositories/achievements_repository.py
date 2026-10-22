"""
@module: achievement repositories
"""

import logging
from typing import Optional

from application.domain.models.achievement import Achievement
from infrastructure.db.queries.achievement_queries import LIST_ACHIEVEMENTS_BY_PLAYER
from utils.exceptions.common_exceptions import RepositoryException
from utils.sql_db_utils import DbUtils

logger = logging.getLogger(__name__)


class AchievementsRepository:
    """Achievements repository class"""

    def __init__(self, connection: Optional[DbUtils] = None):
        self._conn = connection or DbUtils.connect()

    def list_by_player(self, player_id: int) -> list[Achievement]:
        """List the badges of a player, newest first

        The table is empty for every player today, and this reads it anyway
        instead of answering a constant: the profile that draws the badges is
        being written now, and a hard-coded empty list would be a screen that
        keeps showing nothing on the day the first achievement is awarded.

        Args:
            player_id (int): player id
        Returns:
            list[Achievement]: achievements of the player, empty when they
                have none, which is the case for everybody so far
        Raises:
            RepositoryException: when the query fails
        """
        try:
            with self._conn.cursor() as cur:
                cur.execute(LIST_ACHIEVEMENTS_BY_PLAYER, {"player_id": player_id})

                return [Achievement.model_validate(row) for row in cur.fetchall()]
        except Exception as exc:
            logger.error(exc)
            raise RepositoryException(
                f"Error while listing the achievements of a player: {exc}"
            ) from exc
