"""
@module: organizer repositories
"""

import logging
from typing import Optional

from application.domain.models.organizer import Organizer
from infrastructure.db.queries.organizer_queries import (
    CREATE_ORGANIZER,
    GET_ORGANIZER_BY_ID,
    GET_ORGANIZER_BY_USER,
    UPDATE_ORGANIZER,
    UPDATE_ORGANIZER_PLAN,
)
from utils.exceptions.common_exceptions import RepositoryException
from utils.sql_db_utils import DbUtils

logger = logging.getLogger(__name__)


class OrganizersRepository:
    """Organizers repositories class"""

    def __init__(self, connection: Optional[DbUtils] = None):
        self._conn = connection or DbUtils.connect()

    def create(self, organizer: Organizer) -> Organizer:
        """Create a new organizer profile

        Args:
            organizer (Organizer): organizer to persist, with its plan chosen
        Returns:
            Organizer: organizer with the generated id and the plan loaded
        Raises:
            RepositoryException: when the insert fails
        """
        try:
            with self._conn.cursor() as cur:
                cur.execute(
                    CREATE_ORGANIZER,
                    {
                        "user_id": organizer.user_id,
                        "name": organizer.name,
                        "email": organizer.email,
                        "phone": organizer.phone,
                        "plan_id": organizer.plan.id,
                    },
                )
                organizer_id = cur.fetchone()["id"]
                cur.execute(GET_ORGANIZER_BY_ID, {"id": organizer_id})
                row = cur.fetchone()
                self._conn.commit()
                return Organizer.from_dict(row)
        except Exception as exc:
            self._conn.rollback()
            logger.error(exc)
            raise RepositoryException(f"Error while creating organizer: {exc}") from exc

    def get_by_id(self, organizer_id: int) -> Optional[Organizer]:
        """Get organizer by its id

        Args:
            organizer_id (int): organizer id
        Returns:
            Optional[Organizer]: organizer, or None when not found
        Raises:
            RepositoryException: when the query fails
        """
        try:
            with self._conn.cursor() as cur:
                cur.execute(GET_ORGANIZER_BY_ID, {"id": organizer_id})
                row = cur.fetchone()
                return Organizer.from_dict(row) if row else None
        except Exception as exc:
            logger.error(exc)
            raise RepositoryException(f"Error while searching organizer by id: {exc}") from exc

    def get_by_user_id(self, user_id: int) -> Optional[Organizer]:
        """Get the organizer profile of a user

        Args:
            user_id (int): user id
        Returns:
            Optional[Organizer]: organizer, or None when the user has no profile
        Raises:
            RepositoryException: when the query fails
        """
        try:
            with self._conn.cursor() as cur:
                cur.execute(GET_ORGANIZER_BY_USER, {"user_id": user_id})
                row = cur.fetchone()
                return Organizer.from_dict(row) if row else None
        except Exception as exc:
            logger.error(exc)
            raise RepositoryException(f"Error while searching organizer by user: {exc}") from exc

    def update(self, organizer: Organizer) -> Organizer:
        """Update the editable fields of an organizer

        Args:
            organizer (Organizer): organizer with the new values
        Returns:
            Organizer: organizer as stored
        Raises:
            RepositoryException: when the update fails
        """
        try:
            with self._conn.cursor() as cur:
                cur.execute(
                    UPDATE_ORGANIZER,
                    {
                        "id": organizer.id,
                        "name": organizer.name,
                        "email": organizer.email,
                        "phone": organizer.phone,
                    },
                )
                cur.execute(GET_ORGANIZER_BY_ID, {"id": organizer.id})
                row = cur.fetchone()
                self._conn.commit()
                return Organizer.from_dict(row)
        except Exception as exc:
            self._conn.rollback()
            logger.error(exc)
            raise RepositoryException(f"Error while updating organizer: {exc}") from exc

    def update_plan(self, organizer_id: int, plan_id: int) -> Organizer:
        """Change the subscription plan of an organizer

        Args:
            organizer_id (int): organizer id
            plan_id (int): id of the new plan
        Returns:
            Organizer: organizer as stored, with the new plan loaded
        Raises:
            RepositoryException: when the update fails
        """
        try:
            with self._conn.cursor() as cur:
                cur.execute(UPDATE_ORGANIZER_PLAN, {"id": organizer_id, "plan_id": plan_id})
                cur.execute(GET_ORGANIZER_BY_ID, {"id": organizer_id})
                row = cur.fetchone()
                self._conn.commit()
                return Organizer.from_dict(row)
        except Exception as exc:
            self._conn.rollback()
            logger.error(exc)
            raise RepositoryException(f"Error while updating organizer plan: {exc}") from exc
