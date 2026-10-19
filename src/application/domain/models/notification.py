"""
@module: notification domain
"""

from datetime import datetime
from typing import Optional

from pydantic import BaseModel

from application.domain.enums.notification_type import NotificationType


class Notification(BaseModel):
    """What the bell of a user shows.

    The user is kept as an id: a notification is always read for the logged-in
    user, who is already loaded by the guard.
    """

    id: Optional[int] = None
    user_id: int
    type: NotificationType
    title: str
    body: Optional[str] = None
    link: Optional[str] = None
    read_at: Optional[datetime] = None
    created_at: Optional[datetime] = None

    def is_read(self) -> bool:
        """Whether the user already opened the bell on this one.

        Returns:
            bool: True when the notification was read
        """
        return self.read_at is not None
