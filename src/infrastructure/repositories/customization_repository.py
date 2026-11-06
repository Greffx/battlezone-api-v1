"""
@module: customization repository
"""

import logging
from typing import Optional, Sequence

from psycopg2.extras import Json

from application.domain.models.customization_item import CustomizationItem
from application.domain.models.player_customization import PlayerCustomization
from application.domain.models.player_item import PlayerItem
from infrastructure.db.queries.customization_queries import (
    CREATE_PLAYER_ITEM,
    DEBIT_COINS,
    GET_CUSTOMIZATION,
    GET_CUSTOMIZATION_ITEM,
    LIST_CATALOG_ITEMS,
    LIST_OWNED_ITEMS,
    LIST_OWNED_ITEMS_BY_IDS,
    LOCK_PLAYER,
    PLAYER_HAS_ITEM,
    SAVE_AVATAR_EXT,
    SAVE_CUSTOMIZATION,
)
from utils.exceptions.common_exceptions import RepositoryException
from utils.sql_db_utils import DbUtils

logger = logging.getLogger(__name__)


def _build_owned(row: dict) -> PlayerItem:
    """A possession from a row that joins its item.

    Args:
        row (dict): row of the owned-items queries
    Returns:
        PlayerItem: the possession with its item
    """
    return PlayerItem(
        id=row["player_item_id"],
        player_id=row["player_id"],
        item_id=row["item_id"],
        variant=row["variant"],
        source=row["source"],
        price_paid=row["price_paid"],
        acquired_at=row["acquired_at"],
        item=CustomizationItem.model_validate(row),
    )


class CustomizationRepository:
    """Customization repository class

    The writes of a purchase and of a save run in the transaction that `lock_player`
    opens, and nothing here ends it: the service closes it with `commit` or `release`.
    """

    def __init__(self, connection: Optional[DbUtils] = None):
        self._conn = connection or DbUtils.connect()

    def list_catalog(
        self,
        player_id: Optional[int],
        *,
        kind: Optional[str] = None,
        rarity: Optional[str] = None,
        collection: Optional[str] = None,
    ) -> list[CustomizationItem]:
        """List the items the shop shows to a player, styles first

        Args:
            player_id (Optional[int]): the player, None when there is no player row yet
            kind (Optional[str]): only this kind
            rarity (Optional[str]): only this rarity
            collection (Optional[str]): `cardgame` or `regular`
        Returns:
            list[CustomizationItem]: active items, with the hidden ones of the player only
        Raises:
            RepositoryException: when the query fails
        """
        try:
            with self._conn.cursor() as cur:
                cur.execute(
                    LIST_CATALOG_ITEMS,
                    {
                        "player_id": player_id,
                        "kind": kind,
                        "rarity": rarity,
                        "collection": collection,
                    },
                )

                return [CustomizationItem.model_validate(row) for row in cur.fetchall()]
        except Exception as exc:
            logger.exception(exc)
            raise RepositoryException(f"Error while listing the catalog: {exc}") from exc

    def get_item(self, item_id: int) -> Optional[CustomizationItem]:
        """Get an item, active or not

        Args:
            item_id (int): item id
        Returns:
            Optional[CustomizationItem]: the item, None when there is none
        Raises:
            RepositoryException: when the query fails
        """
        try:
            with self._conn.cursor() as cur:
                cur.execute(GET_CUSTOMIZATION_ITEM, {"id": item_id})
                row = cur.fetchone()

                return CustomizationItem.model_validate(row) if row else None
        except Exception as exc:
            self._conn.rollback()
            logger.exception(exc)
            raise RepositoryException(f"Error while searching the item: {exc}") from exc

    def list_owned(self, player_id: int) -> list[PlayerItem]:
        """List the possessions of a player whose item is still active

        Args:
            player_id (int): player id
        Returns:
            list[PlayerItem]: possessions with their items
        Raises:
            RepositoryException: when the query fails
        """
        try:
            with self._conn.cursor() as cur:
                cur.execute(LIST_OWNED_ITEMS, {"player_id": player_id})

                return [_build_owned(row) for row in cur.fetchall()]
        except Exception as exc:
            logger.exception(exc)
            raise RepositoryException(f"Error while listing the owned items: {exc}") from exc

    def find_owned(self, player_id: int, ids: Sequence[int]) -> list[PlayerItem]:
        """Find, among the possessions of a player, the ones with these ids

        Args:
            player_id (int): the owner the possessions must belong to
            ids (Sequence[int]): `player_item` ids
        Returns:
            list[PlayerItem]: the ones that are his and active; the others are not here
        Raises:
            RepositoryException: when the query fails
        """
        try:
            with self._conn.cursor() as cur:
                cur.execute(LIST_OWNED_ITEMS_BY_IDS, {"player_id": player_id, "ids": list(ids)})

                return [_build_owned(row) for row in cur.fetchall()]
        except Exception as exc:
            self._conn.rollback()
            logger.exception(exc)
            raise RepositoryException(f"Error while searching the owned items: {exc}") from exc

    def lock_player(self, player_id: int) -> Optional[int]:
        """Lock the row of a player and read the balance under the lock

        The transaction stays open: the caller ends it with `commit` or `release`.

        Args:
            player_id (int): player id
        Returns:
            Optional[int]: the balance, None when there is no such player
        Raises:
            RepositoryException: when the query fails
        """
        try:
            with self._conn.cursor() as cur:
                cur.execute(LOCK_PLAYER, {"id": player_id})
                row = cur.fetchone()

                return row["coins"] if row else None
        except Exception as exc:
            self._conn.rollback()
            logger.exception(exc)
            raise RepositoryException(f"Error while locking the player: {exc}") from exc

    def has_item(self, player_id: int, item_id: int) -> bool:
        """Whether a player owns an item, in any variant

        Args:
            player_id (int): player id
            item_id (int): item id
        Returns:
            bool: True when there is a possession
        Raises:
            RepositoryException: when the query fails
        """
        try:
            with self._conn.cursor() as cur:
                cur.execute(PLAYER_HAS_ITEM, {"player_id": player_id, "item_id": item_id})

                return cur.fetchone() is not None
        except Exception as exc:
            self._conn.rollback()
            logger.exception(exc)
            raise RepositoryException(f"Error while checking the possession: {exc}") from exc

    def create_player_item(self, possession: PlayerItem) -> Optional[int]:
        """Write a possession, inside the open transaction

        Args:
            possession (PlayerItem): the possession to write
        Returns:
            Optional[int]: its id, None when the player already had that item and variant
        Raises:
            RepositoryException: when the query fails
        """
        try:
            with self._conn.cursor() as cur:
                cur.execute(
                    CREATE_PLAYER_ITEM,
                    {
                        "player_id": possession.player_id,
                        "item_id": possession.item_id,
                        "variant": possession.variant,
                        "source": possession.source.value,
                        "price_paid": possession.price_paid,
                    },
                )
                row = cur.fetchone()

                return row["id"] if row else None
        except Exception as exc:
            self._conn.rollback()
            logger.exception(exc)
            raise RepositoryException(f"Error while writing the possession: {exc}") from exc

    def debit(self, player_id: int, price: int) -> Optional[int]:
        """Take coins from the balance, never below zero

        Args:
            player_id (int): player id
            price (int): coins to take
        Returns:
            Optional[int]: the balance left, None when it did not cover the price
        Raises:
            RepositoryException: when the query fails
        """
        try:
            with self._conn.cursor() as cur:
                cur.execute(DEBIT_COINS, {"id": player_id, "price": price})
                row = cur.fetchone()

                return row["coins"] if row else None
        except Exception as exc:
            self._conn.rollback()
            logger.exception(exc)
            raise RepositoryException(f"Error while debiting the coins: {exc}") from exc

    def get_customization(self, player_id: int) -> Optional[PlayerCustomization]:
        """Get what a player has equipped and the settings of the profile

        Args:
            player_id (int): player id
        Returns:
            Optional[PlayerCustomization]: None until the first save
        Raises:
            RepositoryException: when the query fails
        """
        try:
            with self._conn.cursor() as cur:
                cur.execute(GET_CUSTOMIZATION, {"player_id": player_id})
                row = cur.fetchone()

                return PlayerCustomization.model_validate(row) if row else None
        except Exception as exc:
            self._conn.rollback()
            logger.exception(exc)
            raise RepositoryException(f"Error while searching the customization: {exc}") from exc

    def save_customization(self, customization: PlayerCustomization) -> None:
        """Write the row of a player, creating it on the first save (the caller commits)

        The photo is not written here: `save_avatar_ext` owns that column.

        Args:
            customization (PlayerCustomization): the whole row
        Raises:
            RepositoryException: when the query fails
        """
        try:
            with self._conn.cursor() as cur:
                cur.execute(
                    SAVE_CUSTOMIZATION,
                    {
                        **customization.model_dump(exclude={"emblem_ids", "showcases"}),
                        "motion": customization.motion.value,
                        "emblem_ids": Json(customization.emblem_ids),
                        "showcases": Json(
                            [entry.model_dump(mode="json") for entry in customization.showcases]
                        ),
                    },
                )
        except Exception as exc:
            self._conn.rollback()
            logger.exception(exc)
            raise RepositoryException(f"Error while saving the customization: {exc}") from exc

    def save_avatar_ext(self, player_id: int, avatar_ext: Optional[str]) -> None:
        """Record the extension of the photo, None for no photo (the caller commits)

        Args:
            player_id (int): player id
            avatar_ext (Optional[str]): extension on disk
        Raises:
            RepositoryException: when the query fails
        """
        try:
            with self._conn.cursor() as cur:
                cur.execute(SAVE_AVATAR_EXT, {"player_id": player_id, "avatar_ext": avatar_ext})
        except Exception as exc:
            self._conn.rollback()
            logger.exception(exc)
            raise RepositoryException(f"Error while saving the photo: {exc}") from exc

    def commit(self) -> None:
        """End the open transaction writing what it did, which frees its locks

        Raises:
            RepositoryException: when the commit fails
        """
        try:
            self._conn.commit()
        except Exception as exc:
            self._conn.rollback()
            logger.exception(exc)
            raise RepositoryException(f"Error while committing: {exc}") from exc

    def release(self) -> None:
        """End the open transaction without writing, freeing any lock it holds"""
        self._conn.rollback()
