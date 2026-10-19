"""
@module: test_organizer_registration_controller
"""

from datetime import datetime
from unittest import TestCase
from unittest.mock import MagicMock, patch

from fastapi import BackgroundTasks
from fastapi.testclient import TestClient

from api.validation.organizer_auth import get_current_organizer
from api.validation.user_auth import get_current_user
from application.domain.enums.registration_status import RegistrationStatus
from application.domain.models.organizer import Organizer
from application.domain.models.player import Player
from application.domain.models.registration import Registration
from application.domain.models.user import User
from main import app
from utils.exceptions.common_exceptions import (
    ConflictException,
    ForbiddenException,
    NotFoundException,
)

LOGGED_USER = User(
    id=1,
    name="Matheus",
    email="matheus@example.com",
    phone="5551999999999",
    status=True,
)

LOGGED_ORGANIZER = Organizer(
    id=7, user_id=1, name="Loja Ferro", email="matheus@example.com"
)


def _registration(**overrides) -> Registration:
    """Build the registration the service is expected to answer with."""
    data = {
        "id": 50,
        "player": Player(
            id=40,
            user_id=2,
            name="Gilson",
            email="gilson@email.com",
            phone="555199999999",
        ),
        "tournament_id": 30,
        "status": RegistrationStatus.CONFIRMED,
        "registered_at": datetime(2099, 9, 1, 10),
    }
    data.update(overrides)
    return Registration(**data)


class TestOrganizerRegistrationController(TestCase):
    """Test class for the organizer side of registrations"""

    def setUp(self):
        self.client = TestClient(app)
        app.dependency_overrides[get_current_organizer] = lambda: LOGGED_ORGANIZER

    def tearDown(self):
        app.dependency_overrides.clear()

    def _call_every_route(self, headers: dict = None) -> list:
        """Hit every organizer route once and collect the responses."""
        return [
            self.client.get(
                "/organizers/me/tournaments/30/registrations", headers=headers
            ),
            self.client.patch(
                "/organizers/me/tournaments/30/registrations/50",
                json={"status": "checked_in"},
                headers=headers,
            ),
        ]

    @patch("api.controllers.organizer_registration_controller.RegistrationsService")
    def test_every_route_requires_a_token(self, mock_service_cls):
        """Without the Authorization header every route answers 401"""
        app.dependency_overrides.clear()

        responses = self._call_every_route()

        self.assertEqual([r.status_code for r in responses], [401] * 2)
        mock_service_cls.assert_not_called()

    @patch("api.validation.organizer_auth.OrganizersService")
    @patch("api.controllers.organizer_registration_controller.RegistrationsService")
    def test_every_route_refuses_a_plain_player(self, mock_service_cls, mock_organizers_cls):
        """A logged-in user without an organizer profile answers 403 on every route"""
        app.dependency_overrides.clear()
        app.dependency_overrides[get_current_user] = lambda: LOGGED_USER
        mock_organizers_cls.return_value.require_profile.side_effect = ForbiddenException(
            "This account is not an organizer."
        )

        responses = self._call_every_route()

        self.assertEqual([r.status_code for r in responses], [403] * 2)
        mock_service_cls.assert_not_called()

    @patch("api.controllers.organizer_registration_controller.RegistrationsService")
    def test_get_tournament_registrations_success(self, mock_service_cls):
        """GET answers the registrations with the contact data of the players"""
        mock_service = MagicMock()
        mock_service.list_tournament_registrations.return_value = [_registration()]
        mock_service_cls.return_value = mock_service

        response = self.client.get("/organizers/me/tournaments/30/registrations")

        self.assertEqual(response.status_code, 200)
        body = response.json()[0]
        self.assertEqual(body["id"], 50)
        self.assertEqual(body["playerId"], 40)
        self.assertEqual(body["playerName"], "Gilson")
        self.assertEqual(body["playerEmail"], "gilson@email.com")
        self.assertEqual(body["playerPhone"], "555199999999")
        mock_service.list_tournament_registrations.assert_called_once_with(
            LOGGED_ORGANIZER, tournament_id=30, status=None
        )

    @patch("api.controllers.organizer_registration_controller.RegistrationsService")
    def test_get_tournament_registrations_filtered_by_status(self, mock_service_cls):
        """The status filter reaches the service already typed"""
        mock_service = MagicMock()
        mock_service.list_tournament_registrations.return_value = []
        mock_service_cls.return_value = mock_service

        response = self.client.get(
            "/organizers/me/tournaments/30/registrations?status=waitlisted"
        )

        self.assertEqual(response.status_code, 200)
        mock_service.list_tournament_registrations.assert_called_once_with(
            LOGGED_ORGANIZER, tournament_id=30, status=RegistrationStatus.WAITLISTED
        )

    def test_get_tournament_registrations_rejects_an_unknown_status(self):
        """A status outside the enum never reaches the service"""
        response = self.client.get(
            "/organizers/me/tournaments/30/registrations?status=whatever"
        )

        self.assertEqual(response.status_code, 422)

    @patch("api.controllers.organizer_registration_controller.RegistrationsService")
    def test_get_tournament_registrations_of_another_organizer(self, mock_service_cls):
        """A tournament of somebody else answers 404"""
        mock_service = MagicMock()
        mock_service.list_tournament_registrations.side_effect = NotFoundException(
            "Tournament not found."
        )
        mock_service_cls.return_value = mock_service

        response = self.client.get("/organizers/me/tournaments/30/registrations")

        self.assertEqual(response.status_code, 404)

    @patch("api.controllers.organizer_registration_controller.RegistrationsService")
    def test_patch_tournament_registration_checks_a_player_in(self, mock_service_cls):
        """PATCH with checked_in answers the registration and queues no email"""
        mock_service = MagicMock()
        mock_service.update_registration.return_value = _registration(
            status=RegistrationStatus.CHECKED_IN
        )
        mock_service_cls.return_value = mock_service

        response = self.client.patch(
            "/organizers/me/tournaments/30/registrations/50",
            json={"status": "checked_in"},
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["status"], "checked_in")
        called = mock_service.update_registration.call_args
        self.assertEqual(called.args, (LOGGED_ORGANIZER,))
        self.assertEqual(called.kwargs["tournament_id"], 30)
        self.assertEqual(called.kwargs["registration_id"], 50)
        self.assertEqual(called.kwargs["status"], RegistrationStatus.CHECKED_IN)
        self.assertIsInstance(called.kwargs["tasks"], BackgroundTasks)

    @patch("api.controllers.organizer_registration_controller.RegistrationsService")
    def test_patch_tournament_registration_removes_a_player(self, mock_service_cls):
        """PATCH with cancelled takes the seat back"""
        mock_service = MagicMock()
        mock_service.update_registration.return_value = _registration(
            status=RegistrationStatus.CANCELLED
        )
        mock_service_cls.return_value = mock_service

        response = self.client.patch(
            "/organizers/me/tournaments/30/registrations/50",
            json={"status": "cancelled"},
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["status"], "cancelled")

    @patch("api.controllers.organizer_registration_controller.RegistrationsService")
    def test_patch_tournament_registration_with_a_player_status(self, mock_service_cls):
        """A status only the player reaches answers 422 before the service"""
        response = self.client.patch(
            "/organizers/me/tournaments/30/registrations/50",
            json={"status": "held"},
        )

        self.assertEqual(response.status_code, 422)
        mock_service_cls.assert_not_called()

    @patch("api.controllers.organizer_registration_controller.RegistrationsService")
    def test_patch_tournament_registration_not_confirmed_yet(self, mock_service_cls):
        """Checking a player in who is not confirmed answers 409"""
        mock_service = MagicMock()
        mock_service.update_registration.side_effect = ConflictException(
            "Only a confirmed player can check in."
        )
        mock_service_cls.return_value = mock_service

        response = self.client.patch(
            "/organizers/me/tournaments/30/registrations/50",
            json={"status": "checked_in"},
        )

        self.assertEqual(response.status_code, 409)

    @patch("api.controllers.organizer_registration_controller.RegistrationsService")
    def test_patch_tournament_registration_of_another_tournament(self, mock_service_cls):
        """A registration that is not part of the tournament answers 404"""
        mock_service = MagicMock()
        mock_service.update_registration.side_effect = NotFoundException(
            "Registration not found."
        )
        mock_service_cls.return_value = mock_service

        response = self.client.patch(
            "/organizers/me/tournaments/30/registrations/50",
            json={"status": "cancelled"},
        )

        self.assertEqual(response.status_code, 404)
