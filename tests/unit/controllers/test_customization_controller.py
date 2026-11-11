"""
@module: test_customization_controller
"""

from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from api.validation.user_auth import get_current_user
from application.domain.enums.achievement_metric import AchievementMetric
from application.domain.enums.customization_kind import CustomizationKind
from application.domain.enums.item_rarity import ItemRarity
from application.domain.enums.item_source import ItemSource
from application.domain.enums.item_state import ItemState
from application.domain.models.achievement_rule import ItemUnlock
from application.domain.models.customization_catalog import (
    Catalog,
    CatalogEntry,
    EquippedItems,
    MyCustomization,
    PurchaseResult,
)
from application.domain.models.customization_item import CustomizationItem, CustomizationStyle
from application.domain.models.player_customization import PlayerCustomization
from application.domain.models.player_item import PlayerItem
from application.domain.models.user import User
from main import app
from tests.helpers import service_mock
from tests.unit.unit_support import ApiTestCase
from utils.exceptions.common_exceptions import (
    ConflictException,
    ForbiddenException,
    NotFoundException,
    PayloadTooLargeException,
    UnprocessableException,
    UnsupportedMediaTypeException,
)

LOGGED_USER = User(id=1, name="Gilson", email="gilson@email.com", phone="5551999", status=True)
SHOP = "api.controllers.customization_controller.CustomizationService"
PROFILE = "api.controllers.player_customization_controller.CustomizationService"
AVATAR = "api.controllers.player_customization_controller.PlayerAvatarService"
PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 64

ITEM = CustomizationItem(
    id=3,
    style_id=1,
    style_slug="steel",
    style_name="Aço",
    kind=CustomizationKind.BORDER,
    slug="steel-border",
    name="Borda Aço",
    rarity=ItemRarity.COMMON,
    price=120,
)
POSSESSION = PlayerItem(
    id=9, player_id=40, item_id=3, source=ItemSource.PURCHASE, variant="2026", item=ITEM
)


class TestCatalogRoutes(ApiTestCase):
    """The shop and the purchase"""

    overrides = {get_current_user: lambda: LOGGED_USER}

    @patch(SHOP)
    def test_catalog_answers_the_item_in_camel_case_with_a_null_unlock(self, mock_service_cls):
        service = service_mock(
            mock_service_cls,
            list_catalog=Catalog(
                coins=100,
                styles=[CustomizationStyle(slug="steel", name="Aço")],
                entries=[
                    CatalogEntry(item=ITEM, state=ItemState.SHORT, missing=20),
                    CatalogEntry(
                        item=ITEM, state=ItemState.OWNED, owned=[POSSESSION]
                    ),
                ],
            ),
        )

        response = self.client.get(
            "/customization/catalog?kind=border&rarity=common&collection=regular"
        )

        body = response.json()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(body["coins"], 100)
        self.assertEqual(body["styles"], [
            {"slug": "steel", "name": "Aço", "game": None, "isLaunch": False}
        ])
        first, second = body["items"]
        self.assertEqual(
            (first["state"], first["missing"], first["styleSlug"], first["unlock"]),
            ("short", 20, "steel", None),
        )
        self.assertEqual(second["owned"], [{"playerItemId": 9, "variant": "2026"}])
        kwargs = service.list_catalog.call_args.kwargs
        self.assertEqual(
            (kwargs["kind"], kwargs["rarity"], kwargs["collection"]),
            ("border", "common", "regular"),
        )

    @patch(SHOP)
    def test_catalog_answers_the_progress_of_an_item_won_by_playing(self, mock_service_cls):
        """unlock is metric, target, current and game, in camel case"""
        unlock = ItemUnlock(
            metric=AchievementMetric.GAME_WINS, target=5, current=2, game="pokemon"
        )
        service_mock(
            mock_service_cls,
            list_catalog=Catalog(
                coins=0,
                styles=[CustomizationStyle(slug="steel", name="Aço")],
                entries=[CatalogEntry(item=ITEM, state=ItemState.LOCKED, unlock=unlock)],
            ),
        )

        body = self.client.get("/customization/catalog").json()

        self.assertEqual(
            body["items"][0]["unlock"],
            {"metric": "game_wins", "target": 5, "current": 2, "game": "pokemon"},
        )

    @patch(PROFILE)
    def test_my_customization_answers_the_progress_of_the_possessions(self, mock_service_cls):
        """A possession of an item with a rule carries unlock, in the list and in the slot"""
        unlock = ItemUnlock(metric=AchievementMetric.PODIUMS, target=10, current=10)
        service_mock(
            mock_service_cls,
            get_my_customization=MyCustomization(
                name="Gilson",
                coins=0,
                customization=PlayerCustomization(player_id=40, border_id=9),
                equipped=EquippedItems(border=POSSESSION),
                owned=[POSSESSION],
                unlocks={3: unlock},
            ),
        )

        body = self.client.get("/players/me/customization").json()

        expected = {"metric": "podiums", "target": 10, "current": 10, "game": None}
        self.assertEqual(body["owned"][0]["unlock"], expected)
        self.assertEqual(body["equipped"]["border"]["unlock"], expected)

    @patch(SHOP)
    def test_catalog_refuses_a_filter_value_that_does_not_exist(self, mock_service_cls):
        for query in ("kind=banner", "rarity=godly", "collection=other"):
            with self.subTest(query):
                self.assertEqual(
                    self.client.get(f"/customization/catalog?{query}").status_code, 422
                )

        mock_service_cls.assert_not_called()

    @patch(SHOP)
    def test_catalog_of_an_organizer_is_404(self, mock_service_cls):
        service_mock(mock_service_cls, list_catalog=NotFoundException("Player profile not found."))

        self.assertEqual(self.client.get("/customization/catalog").status_code, 404)

    @patch(SHOP)
    def test_purchase_answers_the_balance_and_the_possession(self, mock_service_cls):
        service = service_mock(
            mock_service_cls,
            purchase=PurchaseResult(coins=380, player_item_id=9, equipped=True),
        )

        response = self.client.post("/customization/items/3/purchase")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"coins": 380, "playerItemId": 9, "equipped": True})
        service.purchase.assert_called_once_with(LOGGED_USER, 3)

    @patch(SHOP)
    def test_purchase_refusals_carry_their_reason_and_the_missing_coins(self, mock_service_cls):
        cases = [
            (NotFoundException("Item not found."), 404, None, None),
            (ForbiddenException("Not for sale.", reason="not_for_sale"), 403, "not_for_sale", None),
            (ConflictException("Owned.", reason="already_owned"), 409, "already_owned", None),
            (
                ConflictException(
                    "Coins.", reason="insufficient_coins", details={"missing": 380}
                ),
                409,
                "insufficient_coins",
                {"missing": 380},
            ),
        ]
        for refusal, status, reason, details in cases:
            with self.subTest(status=status, reason=reason):
                service_mock(mock_service_cls, purchase=refusal)

                response = self.client.post("/customization/items/3/purchase")

                result = response.json()["resultData"]
                self.assertEqual(response.status_code, status)
                self.assertEqual(result.get("reason"), reason)
                self.assertEqual(result.get("details"), details)

    @patch(SHOP)
    def test_both_routes_require_a_token(self, mock_service_cls):
        app.dependency_overrides.clear()

        self.assertEqual(self.client.get("/customization/catalog").status_code, 401)
        self.assertEqual(self.client.post("/customization/items/3/purchase").status_code, 401)
        mock_service_cls.assert_not_called()


class TestCustomizationRoutes(ApiTestCase):
    """The screen to edit the profile"""

    overrides = {get_current_user: lambda: LOGGED_USER}
    URL = "/players/me/customization"

    @staticmethod
    def _view() -> MyCustomization:
        return MyCustomization(
            name="Gilson",
            coins=50,
            customization=PlayerCustomization(player_id=40, bio="oi", avatar_ext="png"),
            equipped=EquippedItems(border=POSSESSION, emblems=[POSSESSION]),
            owned=[POSSESSION],
        )

    @patch(PROFILE)
    def test_get_answers_everything_the_screen_uses(self, mock_service_cls):
        service_mock(mock_service_cls, get_my_customization=self._view())

        response = self.client.get(self.URL)

        body = response.json()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            {key: body[key] for key in ("name", "bio", "hasAvatar", "coins", "dimPercent")},
            {"name": "Gilson", "bio": "oi", "hasAvatar": True, "coins": 50, "dimPercent": 35},
        )
        self.assertEqual(body["motion"], "live")
        self.assertEqual(
            [s["key"] for s in body["showcases"]], ["emblems", "stats", "decklist", "results"]
        )
        self.assertEqual(body["equipped"]["border"]["playerItemId"], 9)
        self.assertEqual(body["equipped"]["border"]["variant"], "2026")
        self.assertIsNone(body["equipped"]["frame"])
        self.assertEqual(len(body["equipped"]["emblems"]), 1)
        self.assertEqual(body["owned"][0]["styleSlug"], "steel")
        self.assertIsNone(body["favoriteDecklistId"])

    @patch(PROFILE)
    def test_patch_hands_the_service_only_the_fields_that_were_sent(self, mock_service_cls):
        service = service_mock(mock_service_cls, update_my_customization=self._view())

        response = self.client.patch(self.URL, json={"title": None, "dimPercent": 20})

        changes = service.update_my_customization.call_args.args[1]
        self.assertEqual(response.status_code, 200)
        self.assertEqual(changes.model_fields_set, {"title", "dim_percent"})
        self.assertIsNone(changes.title)
        self.assertEqual(changes.dim_percent, 20)

    @patch(PROFILE)
    def test_patch_trims_the_name_and_turns_a_blank_bio_into_null(self, mock_service_cls):
        service = service_mock(mock_service_cls, update_my_customization=self._view())

        self.client.patch(self.URL, json={"name": "  Novo Nome  ", "bio": "   "})

        changes = service.update_my_customization.call_args.args[1]
        self.assertEqual(changes.name, "Novo Nome")
        self.assertIsNone(changes.bio)
        self.assertIn("bio", changes.model_fields_set)

    @patch(PROFILE)
    def test_patch_refuses_values_out_of_range_with_422(self, mock_service_cls):
        bad = [
            {"name": " a "},
            {"name": "x" * 31},
            {"bio": "x" * 161},
            {"dimPercent": 81},
            {"dimPercent": -1},
            {"accent": 3},
            {"motion": "frantic"},
        ]
        for body in bad:
            with self.subTest(body=body):
                self.assertEqual(self.client.patch(self.URL, json=body).status_code, 422)

        mock_service_cls.assert_not_called()

    @patch(PROFILE)
    def test_patch_refuses_null_where_there_is_nothing_to_clear(self, mock_service_cls):
        """Before: a 500 in four of them and a NULL name in the fifth"""
        for field in ("name", "dimPercent", "accent", "motion", "showcases"):
            with self.subTest(field):
                self.assertEqual(self.client.patch(self.URL, json={field: None}).status_code, 422)

        mock_service_cls.assert_not_called()

    @patch(PROFILE)
    def test_patch_still_accepts_null_in_the_slots_emblems_bio_and_favorite(
        self, mock_service_cls
    ):
        service = service_mock(mock_service_cls, update_my_customization=self._view())
        body = {
            "background": None,
            "border": None,
            "frame": None,
            "title": None,
            "emblems": None,
            "bio": None,
            "favoriteDecklistId": None,
        }

        response = self.client.patch(self.URL, json=body)

        self.assertEqual(response.status_code, 200)
        changes = service.update_my_customization.call_args.args[1]
        self.assertEqual(len(changes.model_fields_set), 7)

    @patch(PROFILE)
    def test_patch_refuses_a_name_or_a_bio_with_invisible_characters(self, mock_service_cls):
        zero_width = chr(0x200B)
        for body in (
            {"name": zero_width * 2},
            {"name": "ab" + chr(0x202E)},
            {"name": chr(0x85) + "ab"},
            {"name": "a" + zero_width + "b"},
            {"bio": "oi" + chr(0x202E)},
        ):
            with self.subTest(body=body):
                self.assertEqual(self.client.patch(self.URL, json=body).status_code, 422)

        mock_service_cls.assert_not_called()

    @patch(PROFILE)
    def test_patch_accepts_an_accented_name_and_a_compound_emoji(self, mock_service_cls):
        service_mock(mock_service_cls, update_my_customization=self._view())
        family = chr(0x1F469) + chr(0x200D) + chr(0x1F469) + chr(0x200D) + chr(0x1F467)

        for name in ("João", "Ana Lú", "Ana " + family):
            with self.subTest(name=name):
                self.assertEqual(self.client.patch(self.URL, json={"name": name}).status_code, 200)

    @patch(PROFILE)
    def test_patch_accepts_the_limits(self, mock_service_cls):
        service_mock(mock_service_cls, update_my_customization=self._view())
        good = [
            {"name": "ab"},
            {"name": "x" * 30},
            {"bio": "x" * 160},
            {"dimPercent": 0},
            {"dimPercent": 80},
            {"accent": 0},
            {"accent": 2},
            {"motion": "still"},
        ]
        for body in good:
            with self.subTest(body=body):
                self.assertEqual(self.client.patch(self.URL, json=body).status_code, 200)

    @patch(PROFILE)
    def test_patch_refusals_of_the_service_reach_the_client(self, mock_service_cls):
        for refusal, status, reason in (
            (NotFoundException("Item not found."), 404, None),
            (UnprocessableException("x", reason="wrong_kind"), 422, "wrong_kind"),
            (UnprocessableException("x", reason="too_many_emblems"), 422, "too_many_emblems"),
            (UnprocessableException("x", reason="invalid_showcases"), 422, "invalid_showcases"),
            (ForbiddenException("An organizer account has no player profile."), 403, None),
        ):
            with self.subTest(status=status, reason=reason):
                service_mock(mock_service_cls, update_my_customization=refusal)

                response = self.client.patch(self.URL, json={"border": 1})

                self.assertEqual(response.status_code, status)
                self.assertEqual(response.json()["resultData"].get("reason"), reason)

    @patch(PROFILE)
    def test_patch_leaves_the_showcase_keys_to_the_service(self, mock_service_cls):
        """A key that does not exist must reach the service, which answers with the reason"""
        service = service_mock(mock_service_cls, update_my_customization=self._view())

        response = self.client.patch(
            self.URL, json={"showcases": [{"key": "trophies", "visible": True}]}
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            service.update_my_customization.call_args.args[1].showcases,
            [{"key": "trophies", "visible": True}],
        )

    @patch(PROFILE)
    def test_routes_require_a_token(self, mock_service_cls):
        app.dependency_overrides.clear()

        self.assertEqual(self.client.get(self.URL).status_code, 401)
        self.assertEqual(self.client.patch(self.URL, json={}).status_code, 401)
        mock_service_cls.assert_not_called()


class TestAvatarRoutes(ApiTestCase):
    """The photo"""

    overrides = {get_current_user: lambda: LOGGED_USER}

    @patch(AVATAR)
    def test_put_hands_the_file_and_its_type_to_the_service(self, mock_service_cls):
        service = service_mock(mock_service_cls, save=None)

        response = self.client.put(
            "/players/me/avatar", files={"file": ("me.png", PNG, "image/png")}
        )

        self.assertEqual(response.status_code, 204)
        service.save.assert_called_once_with(
            LOGGED_USER, content=PNG, content_type="image/png"
        )

    @patch(AVATAR)
    def test_put_reads_one_byte_past_the_limit_and_no_more(self, mock_service_cls):
        service = service_mock(mock_service_cls, save=None)

        self.client.put(
            "/players/me/avatar",
            files={"file": ("me.png", PNG + b"0" * (2 * 1024 * 1024 + 1000), "image/png")},
        )

        self.assertEqual(len(service.save.call_args.kwargs["content"]), 2 * 1024 * 1024 + 1)

    @patch(AVATAR)
    def test_put_refusals_are_413_and_415_with_their_reasons(self, mock_service_cls):
        for refusal, status, reason in (
            (PayloadTooLargeException("big", reason="too_large"), 413, "too_large"),
            (UnsupportedMediaTypeException("kind", reason="invalid_format"), 415, "invalid_format"),
        ):
            with self.subTest(status=status):
                service_mock(mock_service_cls, save=refusal)

                response = self.client.put(
                    "/players/me/avatar", files={"file": ("me.png", PNG, "image/png")}
                )

                self.assertEqual(response.status_code, status)
                self.assertEqual(response.json()["resultData"]["reason"], reason)

    def test_put_without_a_file_is_422(self):
        self.assertEqual(self.client.put("/players/me/avatar").status_code, 422)

    @patch(AVATAR)
    def test_delete_answers_204(self, mock_service_cls):
        service = service_mock(mock_service_cls, delete=None)

        response = self.client.delete("/players/me/avatar")

        self.assertEqual(response.status_code, 204)
        service.delete.assert_called_once_with(LOGGED_USER)

    @patch(AVATAR)
    def test_get_is_public_and_serves_the_file_with_its_type(self, mock_service_cls):
        app.dependency_overrides.clear()
        folder = TemporaryDirectory()  # pylint: disable=consider-using-with
        self.addCleanup(folder.cleanup)
        path = Path(folder.name) / "40.png"
        path.write_bytes(PNG)
        service_mock(mock_service_cls, read=(open(path, "rb"), "image/png"))  # pylint: disable=consider-using-with

        response = self.client.get("/players/40/avatar")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["content-type"], "image/png")
        self.assertEqual(response.content, PNG)

    @patch(AVATAR)
    def test_get_of_a_player_without_a_photo_is_404(self, mock_service_cls):
        app.dependency_overrides.clear()
        service_mock(mock_service_cls, read=NotFoundException("Photo not found."))

        self.assertEqual(self.client.get("/players/40/avatar").status_code, 404)
