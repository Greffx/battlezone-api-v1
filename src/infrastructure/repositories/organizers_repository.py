"""
@module: organizer repositories
"""

import logging
from typing import Optional

from application.domain.models.organizer import Organizer
from infrastructure.db.queries.organizer_queries import (
    CREATE_ORGANIZER,
    UPDATE_ORGANIZER,
    GET_ORGANIZER_BY_ID,
    GET_ORGANIZER_BY_USER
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
            organizer (Organizer): organizer to persist
        Returns:
            Organizer: organizer with the generated id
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
                    },
                )
                organizer_id = cur.fetchone()["id"]
                cur.execute(GET_ORGANIZER_BY_ID, {"id": organizer_id})
                row = cur.fetchone()
                self._conn.commit()
                return Organizer.model_validate(row)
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
                return Organizer.model_validate(row) if row else None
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
                return Organizer.model_validate(row) if row else None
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
                return Organizer.model_validate(row)
        except Exception as exc:
            self._conn.rollback()
            logger.error(exc)
            raise RepositoryException(f"Error while updating organizer: {exc}") from exc
