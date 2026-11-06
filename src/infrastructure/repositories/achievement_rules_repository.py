"""
@module: achievement rules repositories
"""

import logging
from typing import Optional

from application.domain.models.achievement_rule import AchievementProgress, UnlockedItem
from application.domain.models.ranking_entry import RankingEntry
from infrastructure.db.queries.achievement_rule_queries import (
    GRANT_ACHIEVEMENTS,
    GRANT_ANNUAL_AWARD,
    LIST_ACHIEVEMENT_PROGRESS,
)
from infrastructure.db.queries.player_queries import LIST_RANKING_OF_YEAR
from utils.exceptions.common_exceptions import RepositoryException
from utils.sql_db_utils import DbUtils

logger = logging.getLogger(__name__)


class AchievementRulesRepository:
    """Achievement rules repository class: the items given for playing and for the yearly award"""

    def __init__(self, connection: Optional[DbUtils] = None):
        self._conn = connection or DbUtils.connect()

    def grant(self, player_ids: Optional[list[int]] = None) -> list[UnlockedItem]:
        """Give the players every item whose rule they meet and they do not have yet

        One statement counts and writes, so two runs at once cannot give an item
        twice: the UNIQUE of the possession takes the second.

        Args:
            player_ids (Optional[list[int]]): players to count; None for all of them
        Returns:
            list[UnlockedItem]: the possessions written now, none for what was already theirs
        Raises:
            RepositoryException: when the statement fails
        """
        try:
            with self._conn.cursor() as cur:
                cur.execute(GRANT_ACHIEVEMENTS, {"player_ids": player_ids})
                rows = cur.fetchall()
                self._conn.commit()

                return [UnlockedItem.model_validate(row) for row in rows]
        except Exception as exc:
            self._conn.rollback()
            logger.error(exc)
            raise RepositoryException(f"Error while granting achievements: {exc}") from exc

    def list_progress(self, player_id: Optional[int]) -> list[AchievementProgress]:
        """Every active achievement item with the count of one player

        Args:
            player_id (Optional[int]): player; None for somebody with no player row yet,
                who has everything at zero
        Returns:
            list[AchievementProgress]: in the order of the shop
        Raises:
            RepositoryException: when the query fails
        """
        try:
            with self._conn.cursor() as cur:
                cur.execute(
                    LIST_ACHIEVEMENT_PROGRESS,
                    {"player_ids": [] if player_id is None else [player_id]},
                )

                return [AchievementProgress.model_validate(row) for row in cur.fetchall()]
        except Exception as exc:
            logger.error(exc)
            raise RepositoryException(
                f"Error while reading the achievement progress: {exc}"
            ) from exc

    def list_top_of_year(self, year: int, limit: int) -> list[RankingEntry]:
        """The best of the Brazil ranking of one year

        Args:
            year (int): calendar year of the tournaments, in America/Sao_Paulo
            limit (int): how many places
        Returns:
            list[RankingEntry]: players who scored in the year, best first; a tie goes
                by the order the ranking itself gives
        Raises:
            RepositoryException: when the query fails
        """
        try:
            with self._conn.cursor() as cur:
                cur.execute(
                    LIST_RANKING_OF_YEAR,
                    {"year": year, "limit": limit, "game": None, "state": None},
                )

                return [RankingEntry.model_validate(row) for row in cur.fetchall()]
        except Exception as exc:
            logger.error(exc)
            raise RepositoryException(f"Error while reading the ranking of {year}: {exc}") from exc

    def grant_annual_award(
        self, player_ids: list[int], year: int, *, dry_run: bool = False
    ) -> list[UnlockedItem]:
        """Give the winners the four items of the Champion award of a year

        Args:
            player_ids (list[int]): the winners
            year (int): year of the award, kept in the `variant` of each possession
            dry_run (bool): write nothing: the statement runs and is undone, so the
                answer is exactly what a real run would write
        Returns:
            list[UnlockedItem]: the possessions written now, none for what was already theirs
        Raises:
            RepositoryException: when the statement fails
        """
        try:
            with self._conn.cursor() as cur:
                cur.execute(GRANT_ANNUAL_AWARD, {"player_ids": player_ids, "year": str(year)})
                rows = cur.fetchall()

                if dry_run:
                    self._conn.rollback()
                else:
                    self._conn.commit()

                return [UnlockedItem.model_validate(row) for row in rows]
        except Exception as exc:
            self._conn.rollback()
            logger.error(exc)
            raise RepositoryException(f"Error while granting the annual award: {exc}") from exc
