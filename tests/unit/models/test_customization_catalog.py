"""
@module: test_customization_catalog
"""

from datetime import datetime
from unittest import TestCase

from application.domain.enums.customization_kind import CustomizationKind
from application.domain.enums.item_rarity import ItemRarity
from application.domain.enums.item_source import ItemSource
from application.domain.enums.item_state import ItemState
from application.domain.models.customization_catalog import MyCustomization, item_state
from application.domain.models.customization_item import CustomizationItem
from application.domain.models.player_customization import PlayerCustomization
from application.domain.models.player_item import PlayerItem


def _item(price=500, **overrides) -> CustomizationItem:
    """An item of the shop."""
    data = {
        "id": 3,
        "style_id": 1,
        "style_slug": "steel",
        "kind": CustomizationKind.BORDER,
        "slug": "steel-border",
        "name": "Borda Aço",
        "rarity": ItemRarity.COMMON,
        "price": price,
    }
    data.update(overrides)
    return CustomizationItem(**data)


def _possession(possession_id=9) -> PlayerItem:
    """A possession of the item above."""
    return PlayerItem(id=possession_id, player_id=1, item_id=3, source=ItemSource.PURCHASE)


class TestItemState(TestCase):
    """What an item is to the player who looks at the shop"""

    def test_a_possession_in_a_slot_is_equipped(self):
        state, missing = item_state(_item(), [_possession(9)], {9}, 0)

        self.assertEqual((state, missing), (ItemState.EQUIPPED, None))

    def test_one_equipped_year_among_several_possessions_is_enough(self):
        state, _ = item_state(_item(), [_possession(9), _possession(10)], {10}, 0)

        self.assertEqual(state, ItemState.EQUIPPED)

    def test_a_possession_not_equipped_is_owned(self):
        state, missing = item_state(_item(), [_possession(9)], {77}, 10_000)

        self.assertEqual((state, missing), (ItemState.OWNED, None))

    def test_an_item_with_a_price_and_enough_coins_is_buy(self):
        """Exactly the price is enough"""
        state, missing = item_state(_item(price=500), [], set(), 500)

        self.assertEqual((state, missing), (ItemState.BUY, None))

    def test_an_item_with_a_price_and_too_few_coins_is_short_with_what_is_missing(self):
        state, missing = item_state(_item(price=500), [], set(), 120)

        self.assertEqual((state, missing), (ItemState.SHORT, 380))

    def test_an_item_with_no_price_that_is_not_owned_is_locked(self):
        state, missing = item_state(_item(price=None), [], set(), 999_999)

        self.assertEqual((state, missing), (ItemState.LOCKED, None))


class TestCustomizationItem(TestCase):
    """What can be bought"""

    def test_only_an_active_visible_item_with_a_price_is_for_sale(self):
        self.assertTrue(_item().is_for_sale())
        self.assertFalse(_item(price=None).is_for_sale())
        self.assertFalse(_item(is_active=False).is_for_sale())
        self.assertFalse(_item(is_hidden=True).is_for_sale())


class TestMyCustomization(TestCase):
    """The cache buster of the photo"""

    def _view(self, updated_at) -> MyCustomization:
        return MyCustomization(
            name="Gilson",
            coins=0,
            customization=PlayerCustomization(player_id=1, updated_at=updated_at),
            equipped={},
            owned=[],
        )

    def test_avatar_version_is_zero_before_the_first_save(self):
        self.assertEqual(self._view(None).avatar_version(), 0)

    def test_avatar_version_changes_with_each_save(self):
        first = self._view(datetime(2099, 1, 1, 10, 0, 0)).avatar_version()
        second = self._view(datetime(2099, 1, 1, 10, 0, 0, 500_000)).avatar_version()

        self.assertGreater(second, first)
