"""
@module: test_player_controller
"""

from datetime import datetime
from unittest import TestCase
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient

from api.validation.user_auth import get_current_user
from application.domain.enums.card_game import CardGame
from application.domain.enums.registration_status import RegistrationStatus
from application.domain.enums.tournament_category import TournamentCategory
from application.domain.models.player import Player
from application.domain.models.player_registration import (
    PlayerRegistration,
    TournamentSummary,
)
from application.domain.models.registration import Registration
from application.domain.models.user import User
from main import app
from utils.exceptions.common_exceptions import ForbiddenException

LOGGED_USER = User(
    id=1,
    name="Gilson",
    email="gilson@email.com",
    phone="555199999999",
    status=True,
)


def _player_registration(**overrides) -> PlayerRegistration:
    """Build the registration the service is expected to answer with."""
    data = {
        "id": 50,
        "player": Player(id=40, user_id=1, name="Gilson", email="gilson@email.com"),
        "tournament_id": 30,
        "status": RegistrationStatus.CONFIRMED,
        "registered_at": datetime(2099, 9, 1, 10),
    }
    data.update(overrides)

    return PlayerRegistration(
        registration=Registration(**data),
        tournament=TournamentSummary(
            id=data["tournament_id"],
            name="Cup do Bairro",
            game=CardGame.YUGIOH,
            category=TournamentCategory.CUP,
            entry_fee=4000,
            starts_at=datetime(2099, 10, 5, 14),
            ends_at=datetime(2099, 10, 5, 20),
            store_name="Loja Ferro",
            store_city="Porto Alegre",
        ),
    )


class TestPlayerController(TestCase):
    """Test class for what the logged-in player reads about themselves"""

    def setUp(self):
        self.client = TestClient(app)
        app.dependency_overrides[get_current_user] = lambda: LOGGED_USER

    def tearDown(self):
        app.dependency_overrides.clear()

    @patch("api.controllers.player_controller.RegistrationsService")
    def test_get_my_registrations_requires_a_token(self, mock_service_cls):
        """Without the Authorization header the route answers 401"""
        app.dependency_overrides.clear()

        response = self.client.get("/players/me/registrations")

        self.assertEqual(response.status_code, 401)
        mock_service_cls.assert_not_called()

    @patch("api.controllers.player_controller.RegistrationsService")
    def test_get_my_registrations_refuses_an_invalid_token(self, mock_service_cls):
        """A forged or expired token answers 401"""
        app.dependency_overrides.clear()

        response = self.client.get(
            "/players/me/registrations", headers={"Authorization": "Bearer forged.token"}
        )

        self.assertEqual(response.status_code, 401)
        mock_service_cls.assert_not_called()

    @patch("api.controllers.player_controller.RegistrationsService")
    def test_get_my_registrations_success(self, mock_service_cls):
        """Every registration comes with the summary of its tournament"""
        mock_service = MagicMock()
        mock_service.list_my_registrations.return_value = [_player_registration()]
        mock_service_cls.return_value = mock_service

        response = self.client.get("/players/me/registrations")

        self.assertEqual(response.status_code, 200)
        items = response.json()["items"]
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["id"], 50)
        self.assertEqual(items[0]["tournamentId"], 30)
        self.assertEqual(items[0]["playerId"], 40)
        self.assertEqual(items[0]["status"], "confirmed")
        self.assertEqual(items[0]["registeredAt"], "2099-09-01T10:00:00")
        self.assertIsNone(items[0]["heldUntil"])
        mock_service.list_my_registrations.assert_called_once_with(LOGGED_USER)

    @patch("api.controllers.player_controller.RegistrationsService")
    def test_get_my_registrations_tournament_summary(self, mock_service_cls):
        """The tournament of a row carries exactly what the screen prints"""
        mock_service = MagicMock()
        mock_service.list_my_registrations.return_value = [_player_registration()]
        mock_service_cls.return_value = mock_service

        response = self.client.get("/players/me/registrations")

        tournament = response.json()["items"][0]["tournament"]
        self.assertEqual(
            tournament,
            {
                "id": 30,
                "name": "Cup do Bairro",
                "game": "yugioh",
                "category": "cup",
                "entryFee": 4000,
                "startsAt": "2099-10-05T14:00:00",
                "endsAt": "2099-10-05T20:00:00",
                "storeName": "Loja Ferro",
                "storeCity": "Porto Alegre",
            },
        )

    @patch("api.controllers.player_controller.RegistrationsService")
    def test_get_my_registrations_of_somebody_who_never_played(self, mock_service_cls):
        """A user with no registration reads an empty list, not a 404"""
        mock_service = MagicMock()
        mock_service.list_my_registrations.return_value = []
        mock_service_cls.return_value = mock_service

        response = self.client.get("/players/me/registrations")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"items": []})

    @patch("api.controllers.player_controller.RegistrationsService")
    def test_get_my_registrations_of_an_organizer(self, mock_service_cls):
        """An organizer account answers 403"""
        mock_service = MagicMock()
        mock_service.list_my_registrations.side_effect = ForbiddenException(
            "An organizer account has no player registrations."
        )
        mock_service_cls.return_value = mock_service

        response = self.client.get("/players/me/registrations")

        self.assertEqual(response.status_code, 403)
        self.assertIn("organizer", response.json()["resultData"]["description"])
