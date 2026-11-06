"""
@module: achievement response schemas
"""

from datetime import datetime
from typing import Optional

from api.schemas.common_schemas import ApiModel


class AchievementProgressResponse(ApiModel):
    """One item won by playing, with how far the logged-in player is from it.

    `current` is the count of the metric, and a won item answers it full (`target`):
    `unlocked` is the possession, and an item once won stays won.
    """

    item_id: int
    slug: str
    style_slug: str
    kind: str
    name: str
    rarity: str
    metric: str
    target: int
    current: int
    game: Optional[str] = None
    unlocked: bool
    acquired_at: Optional[datetime] = None
