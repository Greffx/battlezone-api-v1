"""
@module: customization catalog domain
"""

from typing import Optional

from pydantic import BaseModel, Field

from application.domain.enums.item_state import ItemState
from application.domain.models.achievement_rule import ItemUnlock
from application.domain.models.customization_item import CustomizationItem, CustomizationStyle
from application.domain.models.player_customization import PlayerCustomization
from application.domain.models.player_item import PlayerItem


def item_state(
    item: CustomizationItem, owned: list[PlayerItem], equipped_ids: set[int], coins: int
) -> tuple[ItemState, Optional[int]]:
    """What the item is to a player, and how many coins they lack when it is out of reach.

    Args:
        item (CustomizationItem): the item
        owned (list[PlayerItem]): the possessions of the player for this item
        equipped_ids (set[int]): every `player_item` id the player has equipped
        coins (int): balance of the player
    Returns:
        tuple[ItemState, Optional[int]]: the state and `missing`, which is only set in `short`
    """
    if any(possession.id in equipped_ids for possession in owned):
        return ItemState.EQUIPPED, None

    if owned:
        return ItemState.OWNED, None

    if item.price is None:
        return ItemState.LOCKED, None

    if coins >= item.price:
        return ItemState.BUY, None

    return ItemState.SHORT, item.price - coins


class CatalogEntry(BaseModel):
    """One item of the shop as one player sees it."""

    item: CustomizationItem
    state: ItemState
    missing: Optional[int] = None
    owned: list[PlayerItem] = Field(default_factory=list)
    # How the item is won by playing, with the progress of the player; None for an item
    # with no rule (the achievements of the BP-68).
    unlock: Optional[ItemUnlock] = None


class Catalog(BaseModel):
    """The shop for one player: balance, the styles that appear and the items."""

    coins: int
    styles: list[CustomizationStyle]
    entries: list[CatalogEntry]


class PurchaseResult(BaseModel):
    """What a purchase answers: the balance left, the new possession and if it was equipped."""

    coins: int
    player_item_id: int
    equipped: bool


class EquippedItems(BaseModel):
    """The possessions a player has equipped, resolved with their items."""

    background: Optional[PlayerItem] = None
    border: Optional[PlayerItem] = None
    frame: Optional[PlayerItem] = None
    title: Optional[PlayerItem] = None
    emblems: list[PlayerItem] = Field(default_factory=list)


class MyCustomization(BaseModel):
    """Everything the screen to edit the profile reads."""

    name: str
    coins: int
    customization: PlayerCustomization
    equipped: EquippedItems
    owned: list[PlayerItem]
    # By item id, for the possessions that are won by playing.
    unlocks: dict[int, ItemUnlock] = Field(default_factory=dict)

    def avatar_version(self) -> int:
        """The cache buster of the photo: the last change of the row, in epoch milliseconds.

        Returns:
            int: 0 when the player never saved anything
        """
        updated_at = self.customization.updated_at

        return int(updated_at.timestamp() * 1000) if updated_at else 0


class CustomizationChanges(BaseModel):
    """A partial save of the profile: only `model_fields_set` changes.

    None in a slot unequips it, so which fields were sent is the information.
    """

    name: Optional[str] = None
    bio: Optional[str] = None
    background: Optional[int] = None
    border: Optional[int] = None
    frame: Optional[int] = None
    title: Optional[int] = None
    emblems: Optional[list[int]] = None
    dim_percent: Optional[int] = None
    motion: Optional[str] = None
    accent: Optional[int] = None
    showcases: Optional[list[dict]] = None
    favorite_decklist_id: Optional[int] = None
