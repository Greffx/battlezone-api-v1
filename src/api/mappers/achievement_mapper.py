"""
@module: achievement mapper

Translates the progress of the achievements into the DTO of the achievements screen.
"""

from api.schemas.achievement_response_schemas import AchievementProgressResponse
from application.domain.models.achievement_rule import AchievementProgress


def to_response(progress: AchievementProgress) -> AchievementProgressResponse:
    """Map one achievement of the player to its DTO.

    Args:
        progress (AchievementProgress): the item, its rule and the count of the player
    Returns:
        AchievementProgressResponse: the line of the achievements screen
    """
    return AchievementProgressResponse(
        item_id=progress.item_id,
        slug=progress.slug,
        style_slug=progress.style_slug,
        kind=progress.kind.value,
        name=progress.name,
        rarity=progress.rarity.value,
        metric=progress.metric.value,
        target=progress.target,
        # Cut at the target when it is won: the possession does not depend on the
        # count staying up, and the bar of a won item is full.
        current=progress.target if progress.unlocked else progress.current,
        game=progress.game,
        unlocked=progress.unlocked,
        acquired_at=progress.acquired_at,
    )
