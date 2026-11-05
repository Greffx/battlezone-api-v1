"""
@module: test_customization_service
"""

from unittest import TestCase
from unittest.mock import MagicMock

from application.domain.enums.achievement_metric import AchievementMetric
from application.domain.enums.catalog_collection import CatalogCollection
from application.domain.enums.customization_kind import CustomizationKind
from application.domain.enums.item_rarity import ItemRarity
from application.domain.enums.item_source import ItemSource
from application.domain.enums.item_state import ItemState
from application.domain.models.achievement_rule import ItemUnlock
from application.domain.models.customization_catalog import CustomizationChanges
from application.domain.models.customization_item import CustomizationItem
from application.domain.models.organizer import Organizer
from application.domain.models.player import Player
from application.domain.models.player_customization import PlayerCustomization
from application.domain.models.player_item import PlayerItem
from application.domain.models.user import User
from application.services.customization_service import CustomizationService
from utils.exceptions.common_exceptions import (
    ConflictException,
    ForbiddenException,
    NotFoundException,
    UnprocessableException,
)

USER = User(id=1, name="Gilson", email="gilson@email.com", phone="5551999", status=True)
ORGANIZER = Organizer(id=1, user_id=1, name="Gilson", email="gilson@email.com")


def _player(coins=1000) -> Player:
    """The player of the user."""
    return Player(id=40, user_id=1, name="Gilson", coins=coins)


def _item(item_id=3, kind=CustomizationKind.BORDER, **overrides) -> CustomizationItem:
    """An item of the shop."""
    data = {
        "id": item_id,
        "style_id": 1,
        "style_slug": "steel",
        "style_name": "Aço",
        "kind": kind,
        "slug": f"steel-{kind.value}",
        "name": "Borda Aço",
        "rarity": ItemRarity.COMMON,
        "price": 500,
    }
    data.update(overrides)
    return CustomizationItem(**data)


def _possession(possession_id=9, kind=CustomizationKind.BORDER, **overrides) -> PlayerItem:
    """A possession of an item of that kind."""
    data = {
        "id": possession_id,
        "player_id": 40,
        "item_id": 3,
        "source": ItemSource.PURCHASE,
        "item": _item(kind=kind),
    }
    data.update(overrides)
    return PlayerItem(**data)


class CustomizationServiceCase(TestCase):
    """The arrangement every test of the service repeats"""

    def setUp(self):
        self.repo = MagicMock()
        self.players_repo = MagicMock()
        self.decklists_repo = MagicMock()
        self.organizers_service = MagicMock()
        self.organizers_service.get_profile.return_value = None
        self.players_repo.get_or_create_by_user.return_value = _player()
        self.players_repo.get_by_user_id.return_value = _player()
        self.repo.get_customization.return_value = None
        self.repo.list_owned.return_value = []
        self.achievements_service = MagicMock()
        self.achievements_service.unlocks.return_value = {}
        self.sut = CustomizationService(
            repo=self.repo,
            players_repo=self.players_repo,
            decklists_repo=self.decklists_repo,
            organizers_service=self.organizers_service,
            achievements_service=self.achievements_service,
        )


class TestPurchase(CustomizationServiceCase):
    """The purchase: every refusal leaves the transaction rolled back and nothing written"""

    def setUp(self):
        super().setUp()
        self.repo.lock_player.return_value = 1000
        self.repo.get_item.return_value = _item(price=500)
        self.repo.has_item.return_value = False
        self.repo.create_player_item.return_value = 9
        self.repo.debit.return_value = 500

    def _assert_nothing_written(self):
        self.repo.create_player_item.assert_not_called()
        self.repo.debit.assert_not_called()
        self.repo.commit.assert_not_called()
        self.repo.release.assert_called_once()

    def test_buys_debits_and_equips_in_the_slot_of_the_kind(self):
        result = self.sut.purchase(USER, 3)

        self.assertEqual((result.coins, result.player_item_id, result.equipped), (500, 9, True))
        possession = self.repo.create_player_item.call_args.args[0]
        self.assertEqual(
            (possession.player_id, possession.item_id, possession.source, possession.price_paid),
            (40, 3, ItemSource.PURCHASE, 500),
        )
        self.repo.debit.assert_called_once_with(40, 500)
        saved = self.repo.save_customization.call_args.args[0]
        self.assertEqual(saved.border_id, 9)
        self.repo.commit.assert_called_once()

    def test_the_row_of_the_player_is_locked_before_the_balance_is_read(self):
        self.sut.purchase(USER, 3)

        names = [call[0] for call in self.repo.method_calls]
        self.assertEqual(names[:2], ["lock_player", "get_item"])

    def test_the_exact_balance_is_enough(self):
        self.repo.lock_player.return_value = 500
        self.repo.debit.return_value = 0

        self.assertEqual(self.sut.purchase(USER, 3).coins, 0)

    def test_an_emblem_goes_to_the_end_of_the_list_when_there_is_room(self):
        self.repo.get_item.return_value = _item(kind=CustomizationKind.EMBLEM)
        self.repo.get_customization.return_value = PlayerCustomization(
            player_id=40, emblem_ids=[5]
        )

        result = self.sut.purchase(USER, 3)

        self.assertTrue(result.equipped)
        self.assertEqual(self.repo.save_customization.call_args.args[0].emblem_ids, [5, 9])

    def test_an_emblem_stays_in_the_possessions_when_three_are_equipped(self):
        self.repo.get_item.return_value = _item(kind=CustomizationKind.EMBLEM)
        self.repo.get_customization.return_value = PlayerCustomization(
            player_id=40, emblem_ids=[5, 6, 7]
        )

        result = self.sut.purchase(USER, 3)

        self.assertFalse(result.equipped)
        self.assertEqual(self.repo.save_customization.call_args.args[0].emblem_ids, [5, 6, 7])

    def test_a_missing_inactive_or_hidden_item_is_a_404(self):
        for item in (None, _item(is_active=False), _item(is_hidden=True)):
            with self.subTest(item=item):
                self.repo.get_item.return_value = item
                self.repo.release.reset_mock()

                with self.assertRaises(NotFoundException):
                    self.sut.purchase(USER, 3)

                self._assert_nothing_written()

    def test_an_item_with_no_price_is_not_for_sale(self):
        self.repo.get_item.return_value = _item(price=None)

        with self.assertRaises(ForbiddenException) as caught:
            self.sut.purchase(USER, 3)

        self.assertEqual(caught.exception.reason, "not_for_sale")
        self._assert_nothing_written()

    def test_an_item_already_owned_is_a_conflict(self):
        self.repo.has_item.return_value = True

        with self.assertRaises(ConflictException) as caught:
            self.sut.purchase(USER, 3)

        self.assertEqual(caught.exception.reason, "already_owned")
        self._assert_nothing_written()

    def test_the_unique_of_the_table_is_the_last_guard(self):
        """A possession the INSERT refuses is `already_owned`, not a 500"""
        self.repo.create_player_item.return_value = None

        with self.assertRaises(ConflictException) as caught:
            self.sut.purchase(USER, 3)

        self.assertEqual(caught.exception.reason, "already_owned")
        self.repo.commit.assert_not_called()
        self.repo.release.assert_called_once()

    def test_a_balance_below_the_price_says_how_many_coins_are_missing(self):
        self.repo.lock_player.return_value = 120

        with self.assertRaises(ConflictException) as caught:
            self.sut.purchase(USER, 3)

        self.assertEqual(caught.exception.reason, "insufficient_coins")
        self.assertEqual(caught.exception.details, {"missing": 380})
        self._assert_nothing_written()

    def test_a_debit_the_guard_of_the_statement_refuses_rolls_everything_back(self):
        self.repo.debit.return_value = None

        with self.assertRaises(ConflictException) as caught:
            self.sut.purchase(USER, 3)

        self.assertEqual(caught.exception.reason, "insufficient_coins")
        self.repo.commit.assert_not_called()
        self.repo.release.assert_called_once()

    def test_who_has_no_player_is_refused_for_lack_of_coins_and_no_player_is_created(self):
        """The balance of who never played is 0: the price is what is missing"""
        self.players_repo.get_by_user_id.return_value = None

        with self.assertRaises(ConflictException) as caught:
            self.sut.purchase(USER, 3)

        self.assertEqual(caught.exception.reason, "insufficient_coins")
        self.assertEqual(caught.exception.details, {"missing": 500})
        self.players_repo.get_or_create_by_user.assert_not_called()
        self.repo.lock_player.assert_not_called()
        self.repo.create_player_item.assert_not_called()
        self.repo.debit.assert_not_called()
        self.repo.commit.assert_not_called()

    def test_who_has_no_player_still_gets_the_404_and_the_403_of_the_item(self):
        self.players_repo.get_by_user_id.return_value = None

        for item, error in (
            (None, NotFoundException),
            (_item(is_hidden=True), NotFoundException),
            (_item(is_active=False), NotFoundException),
            (_item(price=None), ForbiddenException),
        ):
            with self.subTest(item=item):
                self.repo.get_item.return_value = item

                with self.assertRaises(error):
                    self.sut.purchase(USER, 3)

        self.players_repo.get_or_create_by_user.assert_not_called()

    def test_an_organizer_cannot_buy(self):
        self.organizers_service.get_profile.return_value = ORGANIZER

        with self.assertRaises(ForbiddenException):
            self.sut.purchase(USER, 3)

        self.players_repo.get_or_create_by_user.assert_not_called()


class TestCatalog(CustomizationServiceCase):
    """The shop with the state of each item"""

    def test_each_item_gets_its_state_and_what_is_missing(self):
        buy, short, locked, owned, equipped = (
            _item(1, price=100),
            _item(2, price=5000),
            _item(3, price=None),
            _item(4),
            _item(5),
        )
        self.players_repo.get_by_user_id.return_value = _player(coins=300)
        self.repo.list_catalog.return_value = [buy, short, locked, owned, equipped]
        self.repo.list_owned.return_value = [
            _possession(20, item_id=4),
            _possession(21, item_id=5),
        ]
        self.repo.get_customization.return_value = PlayerCustomization(
            player_id=40, border_id=21
        )

        catalog = self.sut.list_catalog(USER)

        states = [(e.item.id, e.state, e.missing) for e in catalog.entries]
        self.assertEqual(
            states,
            [
                (1, ItemState.BUY, None),
                (2, ItemState.SHORT, 4700),
                (3, ItemState.LOCKED, None),
                (4, ItemState.OWNED, None),
                (5, ItemState.EQUIPPED, None),
            ],
        )
        self.assertEqual(catalog.coins, 300)
        self.assertEqual([p.id for p in catalog.entries[3].owned], [20])

    def test_the_styles_are_the_ones_that_appear_in_the_items_in_order(self):
        self.repo.list_catalog.return_value = [
            _item(1, style_slug="steel", style_name="Aço"),
            _item(2, style_slug="steel", style_name="Aço"),
            _item(3, style_slug="kawaii", style_name="Doce Sonho", is_launch=True),
        ]

        catalog = self.sut.list_catalog(USER)

        self.assertEqual([s.slug for s in catalog.styles], ["steel", "kawaii"])
        self.assertEqual(catalog.styles[1].name, "Doce Sonho")

    def test_the_filters_reach_the_repository_as_text(self):
        self.sut.list_catalog(
            USER,
            kind=CustomizationKind.TITLE,
            rarity=ItemRarity.EPIC,
            collection=CatalogCollection.CARDGAME,
        )

        self.repo.list_catalog.assert_called_once_with(
            40, kind="title", rarity="epic", collection="cardgame"
        )

    def test_who_has_no_player_row_sees_a_zero_balance_and_nothing_is_created(self):
        self.players_repo.get_by_user_id.return_value = None
        self.repo.list_catalog.return_value = [_item(1, price=100)]

        catalog = self.sut.list_catalog(USER)

        self.assertEqual(catalog.coins, 0)
        self.assertEqual(catalog.entries[0].state, ItemState.SHORT)
        self.assertEqual(catalog.entries[0].missing, 100)
        self.repo.list_catalog.assert_called_once()
        self.assertIsNone(self.repo.list_catalog.call_args.args[0])
        self.players_repo.get_or_create_by_user.assert_not_called()

    def test_an_organizer_gets_404(self):
        self.organizers_service.get_profile.return_value = ORGANIZER

        with self.assertRaises(NotFoundException):
            self.sut.list_catalog(USER)

    def test_the_items_with_a_rule_carry_the_progress_and_the_others_do_not(self):
        """unlock comes from the achievements, by item id; no rule, no unlock"""
        progress = ItemUnlock(
            metric=AchievementMetric.GAME_WINS, target=5, current=2, game="pokemon"
        )
        self.achievements_service.unlocks.return_value = {2: progress}
        self.repo.list_catalog.return_value = [_item(1), _item(2, price=None)]

        catalog = self.sut.list_catalog(USER)

        self.assertEqual([e.unlock for e in catalog.entries], [None, progress])
        self.achievements_service.unlocks.assert_called_once_with(40)

    def test_who_has_no_player_row_asks_the_progress_with_none(self):
        """Everything at zero, and still no row created"""
        self.players_repo.get_by_user_id.return_value = None

        self.sut.list_catalog(USER)

        self.achievements_service.unlocks.assert_called_once_with(None)


class TestMyCustomization(CustomizationServiceCase):
    """What the screen to edit the profile reads"""

    def test_a_user_with_no_player_gets_the_defaults_and_the_name_of_the_account(self):
        self.players_repo.get_by_user_id.return_value = None

        view = self.sut.get_my_customization(USER)

        self.assertEqual(view.name, "Gilson")
        self.assertEqual(view.coins, 0)
        self.assertEqual(view.customization.dim_percent, 35)
        self.assertIsNone(view.equipped.border)
        self.players_repo.get_or_create_by_user.assert_not_called()
        self.repo.save_customization.assert_not_called()

    def test_equipped_ids_are_resolved_against_the_possessions_in_order(self):
        owned = [
            _possession(10, kind=CustomizationKind.BORDER),
            _possession(11, kind=CustomizationKind.EMBLEM),
            _possession(12, kind=CustomizationKind.EMBLEM),
        ]
        self.repo.list_owned.return_value = owned
        # 99 is equipped but inactive now, so it is not among the possessions.
        self.repo.get_customization.return_value = PlayerCustomization(
            player_id=40, border_id=10, frame_id=99, emblem_ids=[12, 99, 11]
        )

        view = self.sut.get_my_customization(USER)

        self.assertEqual(view.equipped.border.id, 10)
        self.assertIsNone(view.equipped.frame)
        self.assertEqual([e.id for e in view.equipped.emblems], [12, 11])

    def test_an_organizer_gets_404(self):
        self.organizers_service.get_profile.return_value = ORGANIZER

        with self.assertRaises(NotFoundException):
            self.sut.get_my_customization(USER)

    def test_the_view_carries_the_progress_of_the_possessions(self):
        """unlocks by item id, for the mapper to put next to each possession"""
        progress = ItemUnlock(metric=AchievementMetric.PODIUMS, target=10, current=10)
        self.achievements_service.unlocks.return_value = {3: progress}
        self.repo.list_owned.return_value = [_possession(10)]

        view = self.sut.get_my_customization(USER)

        self.assertEqual(view.unlocks, {3: progress})


class TestUpdate(CustomizationServiceCase):
    """The partial save: only the fields sent change"""

    def _save(self, **fields):
        """Save the fields given and answer the row that was written."""
        self.sut.update_my_customization(USER, CustomizationChanges(**fields))
        return self.repo.save_customization.call_args.args[0]

    def test_only_the_fields_sent_change(self):
        self.repo.get_customization.return_value = PlayerCustomization(
            player_id=40, border_id=10, dim_percent=50, bio="old"
        )

        saved = self._save(motion="calm")

        self.assertEqual(saved.motion, "calm")
        self.assertEqual((saved.border_id, saved.dim_percent, saved.bio), (10, 50, "old"))
        self.repo.commit.assert_called_once()
        self.players_repo.update_name.assert_not_called()

    def test_creates_the_player_and_the_row_when_they_are_missing(self):
        self.repo.get_customization.return_value = None

        saved = self._save(accent=2)

        self.players_repo.get_or_create_by_user.assert_called_once_with(user=USER)
        self.assertEqual((saved.player_id, saved.accent), (40, 2))

    def test_equips_a_possession_of_the_right_kind(self):
        self.repo.find_owned.return_value = [_possession(10, kind=CustomizationKind.BORDER)]

        saved = self._save(border=10)

        self.assertEqual(saved.border_id, 10)

    def test_null_unequips_the_slot(self):
        self.repo.get_customization.return_value = PlayerCustomization(player_id=40, title_id=4)
        self.repo.find_owned.return_value = []

        saved = self._save(title=None)

        self.assertIsNone(saved.title_id)

    def test_a_possession_that_is_not_his_is_a_404(self):
        """Nobody else's id, and no id at all, are told apart from each other"""
        self.repo.find_owned.return_value = []

        with self.assertRaises(NotFoundException):
            self._save(border=10)

        self.repo.commit.assert_not_called()
        self.repo.release.assert_called_once()

    def test_the_possession_is_looked_up_among_his_own(self):
        self.repo.find_owned.return_value = [_possession(10)]

        self._save(border=10)

        self.repo.find_owned.assert_called_once_with(40, [10])

    def test_a_possession_of_another_kind_is_wrong_kind(self):
        self.repo.find_owned.return_value = [_possession(10, kind=CustomizationKind.FRAME)]

        with self.assertRaises(UnprocessableException) as caught:
            self._save(border=10)

        self.assertEqual(caught.exception.reason, "wrong_kind")

    def test_up_to_three_emblems_in_the_order_sent(self):
        self.repo.find_owned.return_value = [
            _possession(pid, kind=CustomizationKind.EMBLEM) for pid in (11, 12, 13)
        ]

        saved = self._save(emblems=[13, 11, 12])

        self.assertEqual(saved.emblem_ids, [13, 11, 12])

    def test_four_emblems_are_too_many(self):
        with self.assertRaises(UnprocessableException) as caught:
            self._save(emblems=[1, 2, 3, 4])

        self.assertEqual(caught.exception.reason, "too_many_emblems")
        self.repo.find_owned.assert_not_called()

    def test_the_same_emblem_twice_is_refused(self):
        with self.assertRaises(UnprocessableException) as caught:
            self._save(emblems=[1, 1])

        self.assertEqual(caught.exception.reason, "duplicate_emblems")

    def test_an_emblem_that_is_not_his_is_a_404(self):
        self.repo.find_owned.return_value = [_possession(11, kind=CustomizationKind.EMBLEM)]

        with self.assertRaises(NotFoundException):
            self._save(emblems=[11, 12])

    def test_an_emblem_slot_cannot_hold_another_kind(self):
        self.repo.find_owned.return_value = [_possession(11, kind=CustomizationKind.TITLE)]

        with self.assertRaises(UnprocessableException) as caught:
            self._save(emblems=[11])

        self.assertEqual(caught.exception.reason, "wrong_kind")

    def test_showcases_with_the_four_keys_once_keep_the_order_sent(self):
        order = ["results", "stats", "emblems", "decklist"]

        saved = self._save(
            showcases=[{"key": key, "visible": key != "stats"} for key in order]
        )

        self.assertEqual([s.key for s in saved.showcases], order)
        self.assertEqual([s.visible for s in saved.showcases], [True, False, True, True])

    def test_showcases_that_miss_repeat_or_invent_a_key_are_refused(self):
        bad = {
            "missing": ["emblems", "stats", "decklist"],
            "repeated": ["emblems", "emblems", "decklist", "results"],
            "unknown": ["emblems", "stats", "decklist", "trophies"],
            "extra": ["emblems", "stats", "decklist", "results", "stats"],
            "empty": [],
        }
        for label, keys in bad.items():
            with self.subTest(label):
                with self.assertRaises(UnprocessableException) as caught:
                    self._save(showcases=[{"key": key, "visible": True} for key in keys])

                self.assertEqual(caught.exception.reason, "invalid_showcases")

    def test_the_favorite_decklist_must_be_his_own(self):
        self.decklists_repo.get.return_value = None

        with self.assertRaises(NotFoundException):
            self._save(favorite_decklist_id=7)

        self.decklists_repo.get.assert_called_once_with(7, 40)

    def test_the_favorite_decklist_is_set_and_cleared(self):
        self.decklists_repo.get.return_value = MagicMock()
        self.assertEqual(self._save(favorite_decklist_id=7).favorite_decklist_id, 7)

        self.repo.get_customization.return_value = PlayerCustomization(
            player_id=40, favorite_decklist_id=7
        )
        self.assertIsNone(self._save(favorite_decklist_id=None).favorite_decklist_id)

    def test_the_name_is_written_to_the_player_and_a_blank_bio_to_null(self):
        saved = self._save(name="Novo Nome", bio=None)

        self.players_repo.update_name.assert_called_once_with(40, "Novo Nome")
        self.assertIsNone(saved.bio)

    def test_a_save_of_the_bio_alone_keeps_the_emblems_and_the_slots(self):
        self.repo.get_customization.return_value = PlayerCustomization(
            player_id=40, emblem_ids=[5, 6], border_id=10, title_id=4, motion="calm"
        )

        saved = self._save(bio="new")

        self.assertEqual(saved.emblem_ids, [5, 6])
        self.assertEqual((saved.border_id, saved.title_id, saved.motion), (10, 4, "calm"))
        self.assertEqual(saved.bio, "new")

    def test_zero_is_written_to_the_dim_percent_and_to_the_accent(self):
        """A falsy value is a value: 0 is a valid dim and the first accent"""
        self.repo.get_customization.return_value = PlayerCustomization(
            player_id=40, dim_percent=60, accent=2
        )

        saved = self._save(dim_percent=0, accent=0)

        self.assertEqual((saved.dim_percent, saved.accent), (0, 0))

    def test_the_row_of_the_player_is_locked_before_anything_is_read_or_written(self):
        self.repo.find_owned.return_value = []

        self._save(accent=1)

        names = [call[0] for call in self.repo.method_calls]
        self.assertEqual(names[0], "lock_player")
        self.assertLess(names.index("lock_player"), names.index("save_customization"))

    def test_an_organizer_cannot_save(self):
        self.organizers_service.get_profile.return_value = ORGANIZER

        with self.assertRaises(ForbiddenException):
            self._save(accent=1)
