"""
@module: customization mapper

Translates the shop and the customization between the request and response DTOs and the
domain models.
"""

from typing import Optional

from api.schemas.customization_request_schemas import CustomizationUpdateRequest
from api.schemas.customization_response_schemas import (
    CatalogItemResponse,
    CatalogOwnedResponse,
    CatalogResponse,
    CatalogStyleResponse,
    EquippedResponse,
    MyCustomizationResponse,
    OwnedItemResponse,
    PurchaseResponse,
    ShowcaseResponse,
    UnlockResponse,
)
from application.domain.models.achievement_rule import ItemUnlock
from application.domain.models.customization_catalog import (
    Catalog,
    CatalogEntry,
    CustomizationChanges,
    MyCustomization,
    PurchaseResult,
)
from application.domain.models.player_item import PlayerItem


def to_changes(request: CustomizationUpdateRequest) -> CustomizationChanges:
    """Map the body of a save to the domain, keeping which fields were sent.

    Args:
        request (CustomizationUpdateRequest): body of the save
    Returns:
        CustomizationChanges: the changes; `model_fields_set` is what was in the body
    """
    return CustomizationChanges(**request.model_dump(exclude_unset=True, mode="json"))


def _to_unlock(unlock: Optional[ItemUnlock]) -> Optional[UnlockResponse]:
    """Map the progress of an item won by playing.

    Args:
        unlock (Optional[ItemUnlock]): the rule and the count, None for an item with no rule
    Returns:
        Optional[UnlockResponse]: the DTO, None when the item has no rule
    """
    if unlock is None:
        return None

    return UnlockResponse(
        metric=unlock.metric.value, target=unlock.target, current=unlock.current, game=unlock.game
    )


def _to_catalog_item(entry: CatalogEntry) -> CatalogItemResponse:
    """Map one entry of the shop to the DTO.

    Args:
        entry (CatalogEntry): the item with its state for the player
    Returns:
        CatalogItemResponse: the DTO
    """
    item = entry.item

    return CatalogItemResponse(
        id=item.id,
        slug=item.slug,
        style_slug=item.style_slug,
        kind=item.kind,
        name=item.name,
        rarity=item.rarity,
        price=item.price,
        is_launch=item.is_launch,
        game=item.game,
        state=entry.state,
        missing=entry.missing,
        owned=[
            CatalogOwnedResponse(player_item_id=possession.id, variant=possession.variant)
            for possession in entry.owned
        ],
        unlock=_to_unlock(entry.unlock),
    )


def to_catalog_response(catalog: Catalog) -> CatalogResponse:
    """Map the shop to the player DTO.

    Args:
        catalog (Catalog): the shop for one player
    Returns:
        CatalogResponse: balance, styles and items
    """
    return CatalogResponse(
        coins=catalog.coins,
        styles=[
            CatalogStyleResponse(
                slug=style.slug, name=style.name, game=style.game, is_launch=style.is_launch
            )
            for style in catalog.styles
        ],
        items=[_to_catalog_item(entry) for entry in catalog.entries],
    )


def to_purchase_response(result: PurchaseResult) -> PurchaseResponse:
    """Map the result of a purchase to the DTO.

    Args:
        result (PurchaseResult): balance left, possession and whether it was equipped
    Returns:
        PurchaseResponse: the DTO
    """
    return PurchaseResponse(
        coins=result.coins, player_item_id=result.player_item_id, equipped=result.equipped
    )


def to_owned_response(
    possession: PlayerItem, unlock: Optional[ItemUnlock] = None
) -> OwnedItemResponse:
    """Map a possession to the DTO.

    Args:
        possession (PlayerItem): a possession with its item
        unlock (Optional[ItemUnlock]): the rule of the item, if it is won by playing
    Returns:
        OwnedItemResponse: the DTO
    """
    item = possession.item

    return OwnedItemResponse(
        player_item_id=possession.id,
        item_id=item.id,
        slug=item.slug,
        style_slug=item.style_slug,
        kind=item.kind,
        name=item.name,
        rarity=item.rarity,
        variant=possession.variant,
        unlock=_to_unlock(unlock),
    )


def _optional_owned(
    possession: Optional[PlayerItem], unlocks: dict[int, ItemUnlock]
) -> Optional[OwnedItemResponse]:
    """Map a slot that may be empty.

    Args:
        possession (Optional[PlayerItem]): the possession equipped, if any
        unlocks (dict[int, ItemUnlock]): the progress of the items won by playing, by item id
    Returns:
        Optional[OwnedItemResponse]: the DTO, None for an empty slot
    """
    if possession is None:
        return None

    return to_owned_response(possession, unlocks.get(possession.item_id))


def to_my_response(view: MyCustomization) -> MyCustomizationResponse:
    """Map what the screen to edit the profile reads to the DTO.

    Args:
        view (MyCustomization): the player, the equipped items, the settings and the possessions
    Returns:
        MyCustomizationResponse: the DTO
    """
    custom = view.customization
    unlocks = view.unlocks

    return MyCustomizationResponse(
        name=view.name,
        bio=custom.bio,
        has_avatar=custom.avatar_ext is not None,
        avatar_version=view.avatar_version(),
        coins=view.coins,
        equipped=EquippedResponse(
            background=_optional_owned(view.equipped.background, unlocks),
            border=_optional_owned(view.equipped.border, unlocks),
            frame=_optional_owned(view.equipped.frame, unlocks),
            title=_optional_owned(view.equipped.title, unlocks),
            emblems=[
                to_owned_response(emblem, unlocks.get(emblem.item_id))
                for emblem in view.equipped.emblems
            ],
        ),
        dim_percent=custom.dim_percent,
        motion=custom.motion,
        accent=custom.accent,
        showcases=[
            ShowcaseResponse(key=entry.key, visible=entry.visible) for entry in custom.showcases
        ],
        favorite_decklist_id=custom.favorite_decklist_id,
        owned=[
            to_owned_response(possession, unlocks.get(possession.item_id))
            for possession in view.owned
        ],
    )
