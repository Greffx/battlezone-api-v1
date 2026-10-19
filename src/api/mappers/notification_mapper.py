"""
@module: notification mapper

Translates the notification domain model into the response DTOs of the bell.
"""

from api.schemas.notification_response_schemas import (
    NotificationListResponse,
    NotificationReadResponse,
    NotificationResponse,
)
from application.domain.models.notification import Notification


def to_response(notification: Notification) -> NotificationResponse:
    """Map one domain notification to its DTO.

    Args:
        notification (Notification): domain notification
    Returns:
        NotificationResponse: one line of the bell
    """
    return NotificationResponse(
        id=notification.id,
        type=notification.type.value,
        title=notification.title,
        body=notification.body,
        link=notification.link,
        read_at=notification.read_at,
        created_at=notification.created_at,
    )


def to_list_response(
    notifications: list[Notification], unread_count: int
) -> NotificationListResponse:
    """Map the page of the bell, badge included.

    Args:
        notifications (list[Notification]): notifications of the user, latest first
        unread_count (int): notifications the user has not opened yet
    Returns:
        NotificationListResponse: what the bell shows in one request
    """
    return NotificationListResponse(
        items=[to_response(notification) for notification in notifications],
        unread_count=unread_count,
    )


def to_read_response(marked_count: int) -> NotificationReadResponse:
    """Map the answer of marking the bell as read.

    Args:
        marked_count (int): notifications that were still unread
    Returns:
        NotificationReadResponse: how many notifications were marked
    """
    return NotificationReadResponse(marked_count=marked_count)
