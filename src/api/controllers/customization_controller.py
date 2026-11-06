"""
@module: customization_controller
"""

from typing import Optional

from fastapi import APIRouter, Depends

from api.mappers import customization_mapper
from api.schemas.customization_response_schemas import CatalogResponse, PurchaseResponse
from api.validation.user_auth import get_current_user
from application.domain.enums.catalog_collection import CatalogCollection
from application.domain.enums.customization_kind import CustomizationKind
from application.domain.enums.item_rarity import ItemRarity
from application.domain.models.user import User
from application.services.customization_service import CustomizationService

customization_controller = APIRouter(prefix="/customization", tags=["customization"])


@customization_controller.get("/catalog", response_model=CatalogResponse)
def get_catalog(
    kind: Optional[CustomizationKind] = None,
    rarity: Optional[ItemRarity] = None,
    collection: Optional[CatalogCollection] = None,
    user: User = Depends(get_current_user),
) -> CatalogResponse:
    """List the shop with the state of each item for the logged-in user

    The state is computed here: `equipped`, `owned`, `buy`, `short` (with `missing`) or
    `locked`. A hidden item is listed only to who owns it, and an inactive one to nobody.

    Args:
        kind (Optional[CustomizationKind]): only this kind
        rarity (Optional[ItemRarity]): only this rarity
        collection (Optional[CatalogCollection]): `cardgame` or `regular` styles
        user (User): logged-in user, resolved from the bearer token
    Returns:
        CatalogResponse: balance, styles and items
    Raises:
        NotFoundException: 404 when the account is an organizer
    """
    service = CustomizationService()

    return customization_mapper.to_catalog_response(
        service.list_catalog(user, kind=kind, rarity=rarity, collection=collection)
    )


@customization_controller.post("/items/{item_id}/purchase", response_model=PurchaseResponse)
def purchase_item(item_id: int, user: User = Depends(get_current_user)) -> PurchaseResponse:
    """Buy an item with coins and equip it

    Args:
        item_id (int): item id
        user (User): logged-in user, resolved from the bearer token
    Returns:
        PurchaseResponse: the balance left, the new possession and whether it was equipped
    Raises:
        NotFoundException: 404 when the item does not exist, is inactive or is hidden
        ForbiddenException: 403 `not_for_sale` when the item has no price
        ConflictException: 409 `already_owned`, or `insufficient_coins` with `details.missing`
    """
    service = CustomizationService()

    return customization_mapper.to_purchase_response(service.purchase(user, item_id))
