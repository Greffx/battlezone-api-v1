"""
@module: achievement rule domain
"""

from datetime import datetime
from typing import Optional

from pydantic import BaseModel

from application.domain.enums.achievement_metric import AchievementMetric
from application.domain.enums.customization_kind import CustomizationKind
from application.domain.enums.item_rarity import ItemRarity


class ItemUnlock(BaseModel):
    """How far a player is from an item won by playing.

    `current` never passes `target`: an item with `current == target` is one the
    player can have, and counting beyond it says nothing more.
    """

    metric: AchievementMetric
    target: int
    current: int = 0
    game: Optional[str] = None

    def is_met(self) -> bool:
        """Whether the player reached the target.

        Returns:
            bool: True when `current` is the target
        """
        return self.current >= self.target


class AchievementProgress(BaseModel):
    """One achievement item with the progress of one player, as the achievements screen reads it."""

    item_id: int
    slug: str
    style_slug: str
    kind: CustomizationKind
    name: str
    rarity: ItemRarity
    metric: AchievementMetric
    target: int
    current: int = 0
    game: Optional[str] = None
    # The possession exists, which is not the same as the target being met: the item
    # is never lost, and an inactive rule or a recount cannot take it back.
    unlocked: bool = False
    acquired_at: Optional[datetime] = None

    def unlock(self) -> ItemUnlock:
        """The progress as the shop reads it.

        Returns:
            ItemUnlock: metric, target, game and the current count cut at the target
        """
        return ItemUnlock(
            metric=self.metric,
            target=self.target,
            current=self.target if self.unlocked else min(self.current, self.target),
            game=self.game,
        )


class UnlockedItem(BaseModel):
    """An item a run has just handed to a player: what the notification needs."""

    player_id: int
    user_id: Optional[int] = None
    item_id: int
    slug: str
    name: str
