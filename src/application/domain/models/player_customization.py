"""
@module: player customization domain
"""

from datetime import datetime
from typing import Optional

from pydantic import BaseModel, Field

from application.domain.enums.customization_kind import CustomizationKind
from application.domain.enums.profile_motion import ProfileMotion
from application.domain.enums.showcase_key import ShowcaseKey

# How many emblems a profile shows.
MAX_EMBLEMS = 3
DEFAULT_DIM_PERCENT = 35
MAX_DIM_PERCENT = 80
MAX_ACCENT = 2
MAX_BIO_LENGTH = 160
MIN_NAME_LENGTH = 2
MAX_NAME_LENGTH = 30

# The slot columns of player_customization, by the kind that goes in each.
SLOT_COLUMNS = {
    CustomizationKind.BACKGROUND: "background_id",
    CustomizationKind.BORDER: "border_id",
    CustomizationKind.FRAME: "frame_id",
    CustomizationKind.TITLE: "title_id",
}


class Showcase(BaseModel):
    """One section of the public profile: where it sits in the list and if it shows."""

    key: ShowcaseKey
    visible: bool = True


def default_showcases() -> list[Showcase]:
    """The four sections visible, in the default order.

    Returns:
        list[Showcase]: a new list on every call
    """
    return [Showcase(key=key) for key in ShowcaseKey]


class PlayerCustomization(BaseModel):
    """What a player has equipped and the settings of the profile.

    Every slot holds the id of a `player_item`, not of an item. The row exists
    after the first save; before it, the defaults of this model are what a
    player has.
    """

    player_id: int
    background_id: Optional[int] = None
    border_id: Optional[int] = None
    frame_id: Optional[int] = None
    title_id: Optional[int] = None
    emblem_ids: list[int] = Field(default_factory=list)
    dim_percent: int = DEFAULT_DIM_PERCENT
    motion: ProfileMotion = ProfileMotion.LIVE
    accent: int = 0
    showcases: list[Showcase] = Field(default_factory=default_showcases)
    favorite_decklist_id: Optional[int] = None
    bio: Optional[str] = None
    avatar_ext: Optional[str] = None
    updated_at: Optional[datetime] = None

    def equipped_ids(self) -> set[int]:
        """Every `player_item` id equipped, in a slot or among the emblems.

        Returns:
            set[int]: the ids
        """
        slots = {
            getattr(self, column)
            for column in SLOT_COLUMNS.values()
            if getattr(self, column) is not None
        }
        return slots | set(self.emblem_ids)

    def equip_purchased(self, kind: CustomizationKind, player_item_id: int) -> bool:
        """Equips a just-bought item: the slot of its kind, or the end of the emblems.

        An emblem enters only if there is room; a full list keeps the item in the
        possessions of the player and nothing else.

        Args:
            kind (CustomizationKind): kind of the item
            player_item_id (int): id of the possession
        Returns:
            bool: True when the item ended up equipped
        """
        if kind == CustomizationKind.EMBLEM:
            if len(self.emblem_ids) >= MAX_EMBLEMS:
                return False
            self.emblem_ids = [*self.emblem_ids, player_item_id]
            return True
        setattr(self, SLOT_COLUMNS[kind], player_item_id)
        return True
