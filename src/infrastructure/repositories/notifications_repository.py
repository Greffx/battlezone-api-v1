"""
@module: notification repositories
"""

import logging
from datetime import datetime
from typing import Optional

from application.domain.models.notification import Notification
from infrastructure.db.queries.notification_queries import (
    COUNT_UNREAD_NOTIFICATIONS,
    CREATE_NOTIFICATION,
    GET_NOTIFICATION_BY_ID,
    LIST_NOTIFICATIONS_BY_USER,
    MARK_NOTIFICATIONS_AS_READ,
)
from utils.exceptions.common_exceptions import RepositoryException
from utils.sql_db_utils import DbUtils

logger = logging.getLogger(__name__)


class NotificationsRepository:
    """Notifications repository class"""

    def __init__(self, connection: Optional[DbUtils] = None):
        self._conn = connection or DbUtils.connect()

    def create(self, notification: Notification) -> Notification:
        """Create a notification for a user

        Args:
            notification (Notification): notification to persist
        Returns:
            Notification: notification as stored, with the generated id
        Raises:
            RepositoryException: when the insert fails
        """
        try:
            with self._conn.cursor() as cur:
                cur.execute(
                    CREATE_NOTIFICATION,
                    {
                        "user_id": notification.user_id,
                        "type": notification.type.value,
                        "title": notification.title,
                        "body": notification.body,
                        "link": notification.link,
                    },
                )
                notification_id = cur.fetchone()["id"]

                cur.execute(GET_NOTIFICATION_BY_ID, {"id": notification_id})
                row = cur.fetchone()
                self._conn.commit()

                return Notification.model_validate(row)
        except Exception as exc:
            self._conn.rollback()
            logger.exception(exc)
            raise RepositoryException(f"Error while creating notification: {exc}") from exc

    def list_by_user(self, user_id: int, *, limit: int, offset: int) -> list[Notification]:
        """List the notifications of a user, latest first

        Args:
            user_id (int): user id
            limit (int): page size
            offset (int): rows to skip
        Returns:
            list[Notification]: notifications of the user
        Raises:
            RepositoryException: when the query fails
        """
        try:
            with self._conn.cursor() as cur:
                cur.execute(
                    LIST_NOTIFICATIONS_BY_USER,
                    {"user_id": user_id, "limit": limit, "offset": offset},
                )
                return [Notification.model_validate(row) for row in cur.fetchall()]
        except Exception as exc:
            logger.exception(exc)
            raise RepositoryException(
                f"Error while listing notifications by user: {exc}"
            ) from exc

    def count_unread(self, user_id: int) -> int:
        """Count the notifications the user has not opened yet

        Args:
            user_id (int): user id
        Returns:
            int: unread notifications
        Raises:
            RepositoryException: when the query fails
        """
        try:
            with self._conn.cursor() as cur:
                cur.execute(COUNT_UNREAD_NOTIFICATIONS, {"user_id": user_id})

                return cur.fetchone()["total"]
        except Exception as exc:
            logger.exception(exc)
            raise RepositoryException(
                f"Error while counting unread notifications: {exc}"
            ) from exc

    def mark_all_as_read(self, user_id: int, read_at: datetime) -> int:
        """Mark every unread notification of a user as read

        Args:
            user_id (int): user id
            read_at (datetime): moment the user opened the bell
        Returns:
            int: notifications that were still unread
        Raises:
            RepositoryException: when the update fails
        """
        try:
            with self._conn.cursor() as cur:
                cur.execute(
                    MARK_NOTIFICATIONS_AS_READ, {"user_id": user_id, "read_at": read_at}
                )
                marked = cur.rowcount
                self._conn.commit()

                return marked
        except Exception as exc:
            self._conn.rollback()
            logger.exception(exc)
            raise RepositoryException(
                f"Error while marking notifications as read: {exc}"
            ) from exc
