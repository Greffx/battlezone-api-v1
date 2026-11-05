"""
@module: achievement_controller
"""

from fastapi import APIRouter, Depends

from api.mappers import achievement_mapper
from api.schemas.achievement_response_schemas import AchievementProgressResponse
from api.validation.user_auth import get_current_user
from application.domain.models.user import User
from application.services.achievements_service import AchievementsService

achievement_controller = APIRouter(prefix="/players/me/achievements", tags=["achievements"])


@achievement_controller.get("", response_model=list[AchievementProgressResponse])
def get_my_achievements(
    user: User = Depends(get_current_user),
) -> list[AchievementProgressResponse]:
    """List the items won by playing, with the progress of the logged-in player

    Every active item that has a rule, in the order of the shop. A user with no player
    profile yet gets all of them at zero; nothing is created.

    Args:
        user (User): logged-in user, resolved from the bearer token
    Returns:
        list[AchievementProgressResponse]: one line per item
    """
    service = AchievementsService()

    return [achievement_mapper.to_response(item) for item in service.list_my_achievements(user)]
