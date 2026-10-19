"""
@module: notification response schemas
"""

from datetime import datetime
from typing import Optional

from api.schemas.common_schemas import ApiModel


class NotificationResponse(ApiModel):
    """One line of the bell."""

    id: int
    type: str
    title: str
    body: Optional[str] = None
    link: Optional[str] = None
    read_at: Optional[datetime] = None
    created_at: Optional[datetime] = None


class NotificationListResponse(ApiModel):
    """What the bell needs in one request: the latest ones and the badge."""

    items: list[NotificationResponse]
    unread_count: int


class NotificationReadResponse(ApiModel):
    """Answer of marking the bell as read."""

    marked_count: int
