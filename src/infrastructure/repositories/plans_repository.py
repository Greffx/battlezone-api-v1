"""
@module: plan repositories
"""

import logging
from typing import Optional

from application.domain.models.plan import Plan
from infrastructure.db.queries.plan_queries import (
    GET_DEFAULT_PLAN,
    GET_PLAN_BY_ID,
    LIST_ACTIVE_PLANS,
)
from utils.exceptions.common_exceptions import RepositoryException
from utils.sql_db_utils import DbUtils

logger = logging.getLogger(__name__)


class PlansRepository:
    """Plans repositories class"""

    def __init__(self, connection: Optional[DbUtils] = None):
        self._conn = connection or DbUtils.connect()

    def list_active(self) -> list[Plan]:
        """List the plans that can currently be chosen, cheapest first

        Returns:
            list[Plan]: active plans
        Raises:
            RepositoryException: when the query fails
        """
        try:
            with self._conn.cursor() as cur:
                cur.execute(LIST_ACTIVE_PLANS)
                return [Plan.model_validate(row) for row in cur.fetchall()]
        except Exception as exc:
            logger.error(exc)
            raise RepositoryException(f"Error while listing plans: {exc}") from exc

    def get_by_id(self, plan_id: int) -> Optional[Plan]:
        """Get a plan by its id, active or not

        Args:
            plan_id (int): plan id
        Returns:
            Optional[Plan]: plan, or None when not found
        Raises:
            RepositoryException: when the query fails
        """
        try:
            with self._conn.cursor() as cur:
                cur.execute(GET_PLAN_BY_ID, {"id": plan_id})
                row = cur.fetchone()
                return Plan.model_validate(row) if row else None
        except Exception as exc:
            logger.error(exc)
            raise RepositoryException(f"Error while searching plan by id: {exc}") from exc

    def get_default(self) -> Optional[Plan]:
        """Get the cheapest active plan, used when none is chosen

        Returns:
            Optional[Plan]: default plan, or None when no plan is active
        Raises:
            RepositoryException: when the query fails
        """
        try:
            with self._conn.cursor() as cur:
                cur.execute(GET_DEFAULT_PLAN)
                row = cur.fetchone()
                return Plan.model_validate(row) if row else None
        except Exception as exc:
            logger.error(exc)
            raise RepositoryException(f"Error while searching default plan: {exc}") from exc
