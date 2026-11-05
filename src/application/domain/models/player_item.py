"""
@module: player item domain
"""

from datetime import datetime
from typing import Optional

from pydantic import BaseModel

from application.domain.enums.item_source import ItemSource
from application.domain.models.customization_item import CustomizationItem


class PlayerItem(BaseModel):
    """The possession of one customization item by one player.

    What a player equips is a possession and not an item, so the year of the
    Champion award (`variant`) goes with it. `variant` is an empty string, never
    None, in every other item: a NULL would let the UNIQUE of the table take a
    duplicate.
    """

    id: Optional[int] = None
    player_id: int
    item_id: int
    variant: str = ""
    source: ItemSource
    price_paid: int = 0
    acquired_at: Optional[datetime] = None
    # Carried only by the reads that join the item.
    item: Optional[CustomizationItem] = None
