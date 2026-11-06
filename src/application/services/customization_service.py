"""
@module: customization service class
"""

import logging
from typing import Optional

from application.domain.enums.catalog_collection import CatalogCollection
from application.domain.enums.customization_kind import CustomizationKind
from application.domain.enums.item_rarity import ItemRarity
from application.domain.enums.item_source import ItemSource
from application.domain.enums.profile_motion import ProfileMotion
from application.domain.enums.showcase_key import ShowcaseKey
from application.domain.models.customization_catalog import (
    Catalog,
    CatalogEntry,
    CustomizationChanges,
    EquippedItems,
    MyCustomization,
    PurchaseResult,
    item_state,
)
from application.domain.models.achievement_rule import ItemUnlock
from application.domain.models.customization_item import CustomizationItem, CustomizationStyle
from application.domain.models.player import Player
from application.domain.models.player_customization import (
    MAX_EMBLEMS,
    SLOT_COLUMNS,
    PlayerCustomization,
    Showcase,
)
from application.domain.models.player_item import PlayerItem
from application.domain.models.user import User
from application.services.achievements_service import AchievementsService
from application.services.organizers_service import OrganizersService
from infrastructure.repositories.customization_repository import CustomizationRepository
from infrastructure.repositories.players_repository import PlayersRepository
from infrastructure.repositories.saved_decklists_repository import SavedDecklistsRepository
from utils.exceptions.common_exceptions import (
    ConflictException,
    ForbiddenException,
    NotFoundException,
    UnprocessableException,
)

logger = logging.getLogger(__name__)

NOT_FOR_SALE_REASON = "not_for_sale"
ALREADY_OWNED_REASON = "already_owned"
INSUFFICIENT_COINS_REASON = "insufficient_coins"
WRONG_KIND_REASON = "wrong_kind"
TOO_MANY_EMBLEMS_REASON = "too_many_emblems"
DUPLICATE_EMBLEMS_REASON = "duplicate_emblems"
INVALID_SHOWCASES_REASON = "invalid_showcases"


class CustomizationService:
    """Customization service class

    The shop, the purchase, and what a player has equipped. Coins are `player.coins`
    and the debit of a purchase is written in `player_item.price_paid`.
    """

    def __init__(
        self,
        repo: Optional[CustomizationRepository] = None,
        players_repo: Optional[PlayersRepository] = None,
        decklists_repo: Optional[SavedDecklistsRepository] = None,
        organizers_service: Optional[OrganizersService] = None,
        achievements_service: Optional[AchievementsService] = None,
    ):
        self._repo = repo or CustomizationRepository()
        self._players_repo = players_repo or PlayersRepository()
        self._decklists_repo = decklists_repo or SavedDecklistsRepository()
        self._organizers_service = organizers_service or OrganizersService()
        # Opened on first use: only a screen that shows the progress needs it.
        self._achievements = achievements_service

    def list_catalog(
        self,
        user: User,
        *,
        kind: Optional[CustomizationKind] = None,
        rarity: Optional[ItemRarity] = None,
        collection: Optional[CatalogCollection] = None,
    ) -> Catalog:
        """The shop as the logged-in user sees it, with the state of each item

        Args:
            user (User): logged-in user
            kind (Optional[CustomizationKind]): only this kind
            rarity (Optional[ItemRarity]): only this rarity
            collection (Optional[CatalogCollection]): only cardgame or only regular styles
        Returns:
            Catalog: balance (0 for who has no player row), styles and items
        Raises:
            NotFoundException: the account is an organizer
        """
        player = self._player_for_read(user)
        player_id = player.id if player else None
        coins = player.coins if player else 0
        items = self._repo.list_catalog(
            player_id,
            kind=kind.value if kind else None,
            rarity=rarity.value if rarity else None,
            collection=collection.value if collection else None,
        )
        owned = self._repo.list_owned(player_id) if player_id else []
        equipped = self._customization(player_id).equipped_ids() if player_id else set()
        unlocks = self._unlocks(player_id)
        owned_by_item: dict[int, list[PlayerItem]] = {}
        for possession in owned:
            owned_by_item.setdefault(possession.item_id, []).append(possession)

        entries = []
        styles: dict[str, CustomizationStyle] = {}
        for item in items:
            possessions = owned_by_item.get(item.id, [])
            state, missing = item_state(item, possessions, equipped, coins)
            entries.append(
                CatalogEntry(
                    item=item,
                    state=state,
                    missing=missing,
                    owned=possessions,
                    unlock=unlocks.get(item.id),
                )
            )
            styles.setdefault(
                item.style_slug,
                CustomizationStyle(
                    id=item.style_id,
                    slug=item.style_slug,
                    name=item.style_name,
                    game=item.game,
                    is_launch=item.is_launch,
                ),
            )

        return Catalog(coins=coins, styles=list(styles.values()), entries=entries)

    def purchase(self, user: User, item_id: int) -> PurchaseResult:
        """Buy an item with coins and equip it, all in one transaction

        The row of the player is locked first, so two purchases of the same player, of the
        same item or of different ones, run one after the other: the balance cannot go
        negative and a possession cannot be written twice.

        Args:
            user (User): logged-in user
            item_id (int): item id
        Returns:
            PurchaseResult: balance left, the new possession and whether it was equipped
        Who has no player row has a balance of 0 and nothing to spend, so the purchase is
        refused without creating the player: that row would close the onboarding of an
        account that is still to become an organizer.

        Raises:
            ForbiddenException: the account is an organizer, or the item is not for sale
                (reason `not_for_sale`)
            NotFoundException: no such item, or it is inactive or hidden
            ConflictException: the player has the item already (reason `already_owned`) or
                lacks coins (reason `insufficient_coins`, `details.missing`)
        """
        player = self._player(user, create=False)

        if player is None:
            item = self._for_sale(self._repo.get_item(item_id))
            raise self._insufficient(item.price)

        try:
            coins = self._repo.lock_player(player.id)
            item = self._for_sale(self._repo.get_item(item_id))

            if self._repo.has_item(player.id, item.id):
                raise ConflictException("You already own this item.", reason=ALREADY_OWNED_REASON)

            if coins < item.price:
                raise self._insufficient(item.price - coins)

            logger.info("Player %s buys item %s for %s coins.", player.id, item.id, item.price)

            possession_id = self._repo.create_player_item(
                PlayerItem(
                    player_id=player.id,
                    item_id=item.id,
                    source=ItemSource.PURCHASE,
                    price_paid=item.price,
                )
            )

            if possession_id is None:
                raise ConflictException("You already own this item.", reason=ALREADY_OWNED_REASON)

            balance = self._repo.debit(player.id, item.price)

            if balance is None:
                raise self._insufficient(item.price - coins)

            customization = self._customization(player.id)
            equipped = customization.equip_purchased(item.kind, possession_id)
            self._repo.save_customization(customization)
            self._repo.commit()
        except Exception:
            self._repo.release()
            raise

        return PurchaseResult(coins=balance, player_item_id=possession_id, equipped=equipped)

    def get_my_customization(self, user: User) -> MyCustomization:
        """Everything the screen to edit the profile reads

        A user with no player row gets the defaults and no row is created.

        Args:
            user (User): logged-in user
        Returns:
            MyCustomization: the player, the equipped items, the settings and the possessions
        Raises:
            NotFoundException: the account is an organizer
        """
        player = self._player_for_read(user)

        if player is None:
            return self._view(
                name=user.name,
                coins=0,
                customization=PlayerCustomization(player_id=0),
                owned=[],
            )

        return self._with_unlocks(
            self._view(
                name=player.name or user.name,
                coins=player.coins,
                customization=self._customization(player.id),
                owned=self._repo.list_owned(player.id),
            ),
            player.id,
        )

    def update_my_customization(
        self, user: User, changes: CustomizationChanges
    ) -> MyCustomization:
        """Save the fields sent, and only those, creating the rows that are missing

        Args:
            user (User): logged-in user
            changes (CustomizationChanges): the partial save; `model_fields_set` says what changes
        Returns:
            MyCustomization: the state after the save
        Raises:
            ForbiddenException: the account is an organizer
            NotFoundException: a possession that is not his, or a decklist that is not his
            UnprocessableException: wrong kind, too many or repeated emblems, bad showcases
        """
        player = self._player(user, create=True)
        sent = changes.model_fields_set

        try:
            self._repo.lock_player(player.id)
            customization = self._customization(player.id)
            self._equip(player.id, customization, changes)

            if "dim_percent" in sent:
                customization.dim_percent = changes.dim_percent

            if "motion" in sent:
                customization.motion = ProfileMotion(changes.motion)

            if "accent" in sent:
                customization.accent = changes.accent

            if "bio" in sent:
                customization.bio = changes.bio or None

            if "showcases" in sent:
                customization.showcases = self._showcases(changes.showcases)

            if "favorite_decklist_id" in sent:
                self._set_favorite(player.id, customization, changes.favorite_decklist_id)

            if "name" in sent:
                self._players_repo.update_name(player.id, changes.name)
                player.name = changes.name

            logger.info("Customization of player %s saved: %s.", player.id, sorted(sent))

            self._repo.save_customization(customization)
            self._repo.commit()
        except Exception:
            self._repo.release()
            raise

        return self._with_unlocks(
            self._view(
                name=player.name or user.name,
                coins=player.coins,
                customization=self._customization(player.id),
                owned=self._repo.list_owned(player.id),
            ),
            player.id,
        )

    def _equip(
        self, player_id: int, customization: PlayerCustomization, changes: CustomizationChanges
    ) -> None:
        """Apply the slots and the emblems of a save, after checking each possession

        Args:
            player_id (int): the owner
            customization (PlayerCustomization): the row to change
            changes (CustomizationChanges): the save
        Raises:
            NotFoundException: a possession that is not his
            UnprocessableException: wrong kind, too many or repeated emblems
        """
        sent = changes.model_fields_set
        slots = {
            CustomizationKind.BACKGROUND: changes.background,
            CustomizationKind.BORDER: changes.border,
            CustomizationKind.FRAME: changes.frame,
            CustomizationKind.TITLE: changes.title,
        }
        wanted = [
            (kind, possession_id)
            for kind, possession_id in slots.items()
            if kind.value in sent and possession_id is not None
        ]

        if "emblems" in sent:
            emblems = changes.emblems or []

            if len(emblems) > MAX_EMBLEMS:
                raise UnprocessableException(
                    f"At most {MAX_EMBLEMS} emblems can be equipped.",
                    reason=TOO_MANY_EMBLEMS_REASON,
                )

            if len(set(emblems)) != len(emblems):
                raise UnprocessableException(
                    "An emblem can be equipped once.", reason=DUPLICATE_EMBLEMS_REASON
                )

            wanted += [(CustomizationKind.EMBLEM, emblem) for emblem in emblems]

        found = {
            possession.id: possession
            for possession in self._repo.find_owned(player_id, [pid for _, pid in wanted])
        }

        for kind, possession_id in wanted:
            if possession_id not in found:
                raise NotFoundException("Item not found.")

            if found[possession_id].item.kind != kind:
                raise UnprocessableException(
                    f"This item is not a {kind.value}.", reason=WRONG_KIND_REASON
                )

        for kind, column in SLOT_COLUMNS.items():
            if kind.value in sent:
                setattr(customization, column, slots[kind])

        if "emblems" in sent:
            customization.emblem_ids = changes.emblems or []

    @staticmethod
    def _showcases(entries: list[dict]) -> list[Showcase]:
        """The four sections, each once, in the order sent

        Args:
            entries (list[dict]): `{"key", "visible"}` as the request carried them
        Returns:
            list[Showcase]: the sections
        Raises:
            UnprocessableException: a key is unknown, missing or repeated
        """
        keys = [entry["key"] for entry in entries]

        if sorted(keys) != sorted(key.value for key in ShowcaseKey):
            raise UnprocessableException(
                "The showcases must hold each of the four sections once.",
                reason=INVALID_SHOWCASES_REASON,
            )

        return [Showcase(key=entry["key"], visible=entry["visible"]) for entry in entries]

    def _set_favorite(
        self, player_id: int, customization: PlayerCustomization, decklist_id: Optional[int]
    ) -> None:
        """Set or clear the favorite decklist, which must be the player's own

        Args:
            player_id (int): the owner
            customization (PlayerCustomization): the row to change
            decklist_id (Optional[int]): saved decklist id, None to clear
        Raises:
            NotFoundException: the decklist is not his
        """
        if decklist_id is not None and not self._decklists_repo.get(decklist_id, player_id):
            raise NotFoundException("Decklist not found.")

        customization.favorite_decklist_id = decklist_id

    def _customization(self, player_id: int) -> PlayerCustomization:
        """The row of a player, or the defaults when nothing was saved yet.

        Args:
            player_id (int): player id
        Returns:
            PlayerCustomization: the row
        """
        return self._repo.get_customization(player_id) or PlayerCustomization(
            player_id=player_id
        )

    def _unlocks(self, player_id: Optional[int]) -> dict[int, ItemUnlock]:
        """The progress of a player in the items won by playing.

        Args:
            player_id (Optional[int]): player, None when there is no row yet
        Returns:
            dict[int, ItemUnlock]: by item id; the items with no rule are not in it
        """
        self._achievements = self._achievements or AchievementsService()

        return self._achievements.unlocks(player_id)

    def _with_unlocks(self, view: MyCustomization, player_id: int) -> MyCustomization:
        """Put the progress of the possessions next to them.

        Args:
            view (MyCustomization): the view of the player
            player_id (int): player
        Returns:
            MyCustomization: the same view, with `unlocks`
        """
        view.unlocks = self._unlocks(player_id)

        return view

    @staticmethod
    def _view(
        *, name: str, coins: int, customization: PlayerCustomization, owned: list[PlayerItem]
    ) -> MyCustomization:
        """Resolve the equipped ids against the possessions

        An equipped item that is no longer active is not among the possessions, so it
        simply reads as nothing equipped.

        Args:
            name (str): display name
            coins (int): balance
            customization (PlayerCustomization): the row
            owned (list[PlayerItem]): active possessions
        Returns:
            MyCustomization: the view
        """
        by_id = {possession.id: possession for possession in owned}

        return MyCustomization(
            name=name,
            coins=coins,
            customization=customization,
            owned=owned,
            equipped=EquippedItems(
                background=by_id.get(customization.background_id),
                border=by_id.get(customization.border_id),
                frame=by_id.get(customization.frame_id),
                title=by_id.get(customization.title_id),
                emblems=[by_id[pid] for pid in customization.emblem_ids if pid in by_id],
            ),
        )

    @staticmethod
    def _insufficient(missing: int) -> ConflictException:
        """The refusal of a purchase the balance does not cover.

        Args:
            missing (int): coins the player lacks
        Returns:
            ConflictException: ready to raise
        """
        return ConflictException(
            "Not enough coins.",
            reason=INSUFFICIENT_COINS_REASON,
            details={"missing": missing},
        )

    def _player_for_read(self, user: User) -> Optional[Player]:
        """The player of the user, None when there is none yet.

        Args:
            user (User): logged-in user
        Returns:
            Optional[Player]: the player
        Raises:
            NotFoundException: the account is an organizer
        """
        if self._organizers_service.get_profile(user=user):
            raise NotFoundException("Player profile not found.")

        return self._players_repo.get_by_user_id(user_id=user.id)

    def _player(self, user: User, *, create: bool) -> Optional[Player]:
        """The player of the user, for the routes that write.

        Args:
            user (User): logged-in user
            create (bool): whether to create the player when there is none
        Returns:
            Optional[Player]: the player, None when there is none and `create` is False
        Raises:
            ForbiddenException: the account is an organizer
        """
        # Asked before get_or_create_by_user, which would hand the organizer
        # the very player profile that keeps the two roles apart.
        if self._organizers_service.get_profile(user=user):
            raise ForbiddenException("An organizer account has no player profile.")

        if create:
            return self._players_repo.get_or_create_by_user(user=user)

        return self._players_repo.get_by_user_id(user_id=user.id)

    @staticmethod
    def _for_sale(item: Optional[CustomizationItem]) -> CustomizationItem:
        """The item, when a player can see it and it has a price.

        Args:
            item (Optional[CustomizationItem]): the item as the repository answered
        Returns:
            CustomizationItem: the same item
        Raises:
            NotFoundException: no such item, or it is inactive or hidden
            ForbiddenException: the item has no price (reason `not_for_sale`)
        """
        if item is None or not item.is_active or item.is_hidden:
            raise NotFoundException("Item not found.")

        if item.price is None:
            raise ForbiddenException("This item is not for sale.", reason=NOT_FOR_SALE_REASON)

        return item
