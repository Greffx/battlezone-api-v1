"""
@module: customization response schemas
"""

from typing import Optional

from api.schemas.common_schemas import ApiModel


class CatalogStyleResponse(ApiModel):
    """A style of the shop."""

    slug: str
    name: str
    game: Optional[str] = None
    is_launch: bool


class CatalogOwnedResponse(ApiModel):
    """One possession of a player for a catalog item."""

    player_item_id: int
    variant: str


class UnlockResponse(ApiModel):
    """How a mythic item is won, and how far the player is."""

    metric: str
    target: int
    current: int
    game: Optional[str] = None


class CatalogItemResponse(ApiModel):
    """An item of the shop for the player who asks."""

    id: int
    slug: str
    style_slug: str
    kind: str
    name: str
    rarity: str
    price: Optional[int] = None
    is_launch: bool
    game: Optional[str] = None
    state: str
    missing: Optional[int] = None
    owned: list[CatalogOwnedResponse]
    # Null for an item with no rule of achievement.
    unlock: Optional[UnlockResponse] = None


class CatalogResponse(ApiModel):
    """The shop: the balance, the styles that appear and the items."""

    coins: int
    styles: list[CatalogStyleResponse]
    items: list[CatalogItemResponse]


class PurchaseResponse(ApiModel):
    """The result of a purchase."""

    coins: int
    player_item_id: int
    equipped: bool


class OwnedItemResponse(ApiModel):
    """A possession, with the item it is of."""

    player_item_id: int
    item_id: int
    slug: str
    style_slug: str
    kind: str
    name: str
    rarity: str
    variant: str
    # The rule of an item won by playing, full for a possession; null for the others.
    unlock: Optional[UnlockResponse] = None


class EquippedResponse(ApiModel):
    """The possessions equipped, one per slot and a list of emblems."""

    background: Optional[OwnedItemResponse] = None
    border: Optional[OwnedItemResponse] = None
    frame: Optional[OwnedItemResponse] = None
    title: Optional[OwnedItemResponse] = None
    emblems: list[OwnedItemResponse]


class ShowcaseResponse(ApiModel):
    """A section of the public profile."""

    key: str
    visible: bool


class MyCustomizationResponse(ApiModel):
    """Everything the screen to edit the profile reads."""

    name: str
    bio: Optional[str] = None
    has_avatar: bool
    avatar_version: int
    coins: int
    equipped: EquippedResponse
    dim_percent: int
    motion: str
    accent: int
    showcases: list[ShowcaseResponse]
    favorite_decklist_id: Optional[int] = None
    owned: list[OwnedItemResponse]
