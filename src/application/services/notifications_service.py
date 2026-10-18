"""
@module: notification service class
"""

import logging
from typing import Optional

from application.domain.enums.notification_type import NotificationType
from application.domain.models.notification import Notification
from application.domain.models.user import User
from infrastructure.repositories.notifications_repository import NotificationsRepository
from utils.datetime_utils import now

logger = logging.getLogger(__name__)


class NotificationsService:
    """Notification service class

    Everything here is about the logged-in user, who arrives already resolved
    by the get_current_user guard.
    """

    def __init__(self, repo: Optional[NotificationsRepository] = None):
        self._repo = repo or NotificationsRepository()

    def list_my_notifications(
        self,
        user: User,
        *,
        page: int = 1,
        page_size: int = 20,
    ) -> list[Notification]:
        """List the notifications of the logged-in user, latest first

        Args:
            user (User): logged-in user
            page (int): page number, starting at 1
            page_size (int): notifications per page
        Returns:
            list[Notification]: notifications of the user
        """
        return self._repo.list_by_user(
            user_id=user.id,
            limit=page_size,
            offset=(page - 1) * page_size,
        )

    def count_unread(self, user: User) -> int:
        """Count the notifications the logged-in user has not opened yet

        Args:
            user (User): logged-in user
        Returns:
            int: unread notifications
        """
        return self._repo.count_unread(user_id=user.id)

    def mark_all_as_read(self, user: User) -> int:
        """Mark every notification of the logged-in user as read

        Args:
            user (User): logged-in user
        Returns:
            int: notifications that were still unread
        """
        logger.info("Marking the notifications of user %s as read.", user.id)
        return self._repo.mark_all_as_read(user_id=user.id, read_at=now())

    def notify(
        self,
        *,
        user_id: int,
        notification_type: NotificationType,
        title: str,
        body: Optional[str] = None,
        link: Optional[str] = None,
    ) -> Notification:
        """Put one notification in the bell of a user

        Args:
            user_id (int): user the notification belongs to
            notification_type (NotificationType): what happened
            title (str): headline shown in the bell
            body (Optional[str]): longer text of the notification
            link (Optional[str]): path inside the app the bell takes the user to
        Returns:
            Notification: notification as stored
        """
        logger.info("Notifying user %s about %s.", user_id, notification_type.value)
        return self._repo.create(
            notification=Notification(
                user_id=user_id,
                type=notification_type,
                title=title,
                body=body,
                link=link,
            )
        )
