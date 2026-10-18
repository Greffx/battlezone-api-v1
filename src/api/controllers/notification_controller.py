"""
@module: notification_controller
"""

from fastapi import APIRouter, Depends, Query

from api.mappers import notification_mapper
from api.schemas.notification_response_schemas import (
    NotificationListResponse,
    NotificationReadResponse,
)
from api.validation.user_auth import get_current_user
from application.domain.models.user import User
from application.services.notifications_service import NotificationsService

notification_controller = APIRouter(prefix="/notifications", tags=["notifications"])


@notification_controller.get("/me", response_model=NotificationListResponse)
def get_my_notifications(
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100, alias="pageSize"),
    user: User = Depends(get_current_user),
) -> NotificationListResponse:
    """List the notifications of the logged-in user, latest first

    The badge comes along, so the bell needs a single request to be drawn.

    Args:
        page (int): page number, starting at 1
        page_size (int): notifications per page
        user (User): logged-in user, resolved from the bearer token
    Returns:
        NotificationListResponse: notifications of the user and the unread count
    """
    service = NotificationsService()

    notifications = service.list_my_notifications(user, page=page, page_size=page_size)

    return notification_mapper.to_list_response(notifications, service.count_unread(user))


@notification_controller.post("/me/read", response_model=NotificationReadResponse)
def post_notifications_read(
    user: User = Depends(get_current_user),
) -> NotificationReadResponse:
    """Mark every notification of the logged-in user as read

    Args:
        user (User): logged-in user, resolved from the bearer token
    Returns:
        NotificationReadResponse: how many notifications were still unread
    """
    service = NotificationsService()

    return notification_mapper.to_read_response(service.mark_all_as_read(user))
