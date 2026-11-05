"""
@module: customization item domain
"""

from typing import Optional

from pydantic import BaseModel

from application.domain.enums.customization_kind import CustomizationKind
from application.domain.enums.item_rarity import ItemRarity


class CustomizationStyle(BaseModel):
    """A theme of the shop. Its `slug` is the id of the theme in the front."""

    id: Optional[int] = None
    slug: str
    name: str
    # A CardGame value, only on the cardgame collections.
    game: Optional[str] = None
    is_launch: bool = False
    sort_order: int = 0


class CustomizationItem(BaseModel):
    """One cosmetic of a style, with the style columns the shop screens read.

    `price` is None for what is not sold: an achievement or an award. In a
    title, `name` is the text the profile prints.
    """

    id: Optional[int] = None
    style_id: int
    style_slug: str
    style_name: str = ""
    game: Optional[str] = None
    is_launch: bool = False
    kind: CustomizationKind
    slug: str
    name: str
    rarity: ItemRarity
    price: Optional[int] = None
    # Inactive shows to nobody; hidden shows only to who owns it.
    is_active: bool = True
    is_hidden: bool = False
    sort_order: int = 0

    def is_for_sale(self) -> bool:
        """Whether a player can buy this item at all.

        Returns:
            bool: True when it is active, not hidden and has a price
        """
        return self.is_active and not self.is_hidden and self.price is not None
