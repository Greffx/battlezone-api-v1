"""
@module: test_achievement_controller
"""

from datetime import datetime
from unittest.mock import patch

from api.validation.user_auth import get_current_user
from application.domain.enums.achievement_metric import AchievementMetric
from application.domain.enums.customization_kind import CustomizationKind
from application.domain.enums.item_rarity import ItemRarity
from application.domain.models.achievement_rule import AchievementProgress
from application.domain.models.user import User
from main import app

from tests.helpers import service_mock
from tests.unit.unit_support import ApiTestCase

LOGGED_USER = User(id=1, name="Ash", email="ash@example.com", phone="5551999999999", status=True)


def _progress(**overrides) -> AchievementProgress:
    """One achievement of the logged-in player."""
    data = {
        "item_id": 7,
        "slug": "trilha-emblem",
        "style_slug": "trilha",
        "kind": CustomizationKind.EMBLEM,
        "name": "Selo da Trilha",
        "rarity": ItemRarity.MYTHIC,
        "metric": AchievementMetric.GAME_WINS,
        "target": 5,
        "current": 2,
        "game": "pokemon",
    }
    data.update(overrides)
    return AchievementProgress(**data)


class TestAchievementCurrent(ApiTestCase):
    """The bar never reads 12/10, and a count that reached the target is not a possession"""

    overrides = {get_current_user: lambda: LOGGED_USER}

    @patch("api.controllers.achievement_controller.AchievementsService")
    def test_a_locked_item_with_a_count_past_the_target_reads_the_target(self, mock_service_cls):
        """Locked 12 of 10 answers 10, still locked (the possession is what unlocks);
        locked 3 of 10 answers 3; unlocked 0 of 10 answers 10"""
        service_mock(
            mock_service_cls,
            list_my_achievements=[
                _progress(item_id=1, target=10, current=12),
                _progress(item_id=2, target=10, current=3),
                _progress(item_id=3, target=10, current=0, unlocked=True),
                _progress(item_id=4, target=10, current=10),
            ],
        )

        body = self.client.get("/players/me/achievements").json()

        self.assertEqual([(i["current"], i["unlocked"]) for i in body],
                         [(10, False), (3, False), (10, True), (10, False)])


class TestAchievementController(ApiTestCase):
    """GET /players/me/achievements"""

    overrides = {get_current_user: lambda: LOGGED_USER}

    @patch("api.controllers.achievement_controller.AchievementsService")
    def test_it_requires_a_token(self, mock_service_cls):
        """No Authorization header, 401"""
        app.dependency_overrides.clear()

        response = self.client.get("/players/me/achievements")

        self.assertEqual(response.status_code, 401)
        mock_service_cls.assert_not_called()

    @patch("api.controllers.achievement_controller.AchievementsService")
    def test_it_lists_the_progress_in_camel_case(self, mock_service_cls):
        """A bare list: the item, the rule, the count and the possession"""
        mock_service = service_mock(
            mock_service_cls,
            list_my_achievements=[
                _progress(),
                _progress(
                    item_id=8,
                    slug="title-campeao",
                    metric=AchievementMetric.TOURNAMENTS_WON,
                    target=1,
                    current=3,
                    game=None,
                    unlocked=True,
                    acquired_at=datetime(2026, 11, 1, 10),
                ),
            ],
        )

        response = self.client.get("/players/me/achievements")

        self.assertEqual(response.status_code, 200)
        first, second = response.json()
        self.assertEqual(
            first,
            {
                "itemId": 7,
                "slug": "trilha-emblem",
                "styleSlug": "trilha",
                "kind": "emblem",
                "name": "Selo da Trilha",
                "rarity": "mythic",
                "metric": "game_wins",
                "target": 5,
                "current": 2,
                "game": "pokemon",
                "unlocked": False,
                "acquiredAt": None,
            },
        )
        self.assertEqual((second["current"], second["unlocked"]), (1, True))
        self.assertTrue(second["acquiredAt"].startswith("2026-11-01"))
        mock_service.list_my_achievements.assert_called_once_with(LOGGED_USER)
