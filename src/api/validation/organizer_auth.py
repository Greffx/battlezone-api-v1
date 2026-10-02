"""
@module: organizer auth dependency
"""

from fastapi import Depends

from api.validation.user_auth import get_current_user
from application.domain.models.organizer import Organizer
from application.domain.models.user import User
from application.services.organizers_service import OrganizersService


def get_current_organizer(user: User = Depends(get_current_user)) -> Organizer:
    """Resolve the organizer profile of the logged-in user.

    Guards the endpoints that only organizers can use: the user must be
    logged in (401 otherwise) and hold an organizer profile (403 otherwise).

    Args:
        user (User): logged-in user, resolved from the bearer token
    Returns:
        Organizer: organizer profile of the user
    Raises:
        UnauthorizedException: token missing, invalid or expired
        ForbiddenException: the user is not an organizer
    """
    return OrganizersService().require_profile(user=user)
