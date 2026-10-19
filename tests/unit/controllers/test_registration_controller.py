"""
@module: test_registration_controller
"""

from datetime import datetime
from unittest import TestCase
from unittest.mock import MagicMock, patch

from fastapi import BackgroundTasks
from fastapi.testclient import TestClient

from api.validation.user_auth import get_current_user
from application.domain.enums.registration_status import RegistrationStatus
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
    name="Gilson",
    email="gilson@email.com",
    phone="555199999999",
    status=True,
)


def _registration(**overrides) -> Registration:
    """Build the registration the service is expected to answer with."""
    data = {
        "id": 50,
        "player": Player(id=40, user_id=1, name="Gilson", email="gilson@email.com"),
        "tournament_id": 30,
        "status": RegistrationStatus.CONFIRMED,
        "registered_at": datetime(2099, 9, 1, 10),
    }
    data.update(overrides)
    return Registration(**data)


class TestRegistrationController(TestCase):
    """Test class for the player side of registrations"""

    def setUp(self):
        self.client = TestClient(app)
        app.dependency_overrides[get_current_user] = lambda: LOGGED_USER

    def tearDown(self):
        app.dependency_overrides.clear()

    def _call_every_route(self, headers: dict = None) -> list:
        """Hit every player route once and collect the responses."""
        return [
            self.client.post("/tournaments/30/registrations", headers=headers),
            self.client.get("/tournaments/30/registrations/me", headers=headers),
            self.client.delete("/tournaments/30/registrations/me", headers=headers),
            self.client.post("/tournaments/30/registrations/me/claim", headers=headers),
            self.client.post("/tournaments/30/registrations/me/confirm", headers=headers),
        ]

    @patch("api.controllers.registration_controller.RegistrationsService")
    def test_every_route_requires_a_token(self, mock_service_cls):
        """Without the Authorization header every route answers 401"""
        app.dependency_overrides.clear()

        responses = self._call_every_route()

        self.assertEqual([r.status_code for r in responses], [401] * 5)
        mock_service_cls.assert_not_called()

    @patch("api.controllers.registration_controller.RegistrationsService")
    def test_every_route_refuses_an_invalid_token(self, mock_service_cls):
        """A forged or expired token answers 401 on every route"""
        app.dependency_overrides.clear()

        responses = self._call_every_route(headers={"Authorization": "Bearer forged.token"})

        self.assertEqual([r.status_code for r in responses], [401] * 5)
        mock_service_cls.assert_not_called()

    @patch("api.controllers.registration_controller.RegistrationsService")
    def test_post_registration_success(self, mock_service_cls):
        """POST answers 201 with the registration of the logged-in user"""
        mock_service = MagicMock()
        mock_service.register.return_value = _registration()
        mock_service_cls.return_value = mock_service

        response = self.client.post("/tournaments/30/registrations")

        self.assertEqual(response.status_code, 201)
        body = response.json()
        self.assertEqual(body["id"], 50)
        self.assertEqual(body["tournamentId"], 30)
        self.assertEqual(body["playerId"], 40)
        self.assertEqual(body["status"], "confirmed")
        mock_service.register.assert_called_once_with(LOGGED_USER, tournament_id=30)

    @patch("api.controllers.registration_controller.RegistrationsService")
    def test_post_registration_on_the_waitlist(self, mock_service_cls):
        """A full tournament with a queue answers the waitlisted registration"""
        mock_service = MagicMock()
        mock_service.register.return_value = _registration(
            status=RegistrationStatus.WAITLISTED
        )
        mock_service_cls.return_value = mock_service

        response = self.client.post("/tournaments/30/registrations")

        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.json()["status"], "waitlisted")

    @patch("api.controllers.registration_controller.RegistrationsService")
    def test_post_registration_when_full(self, mock_service_cls):
        """A full tournament without a queue answers 409"""
        mock_service = MagicMock()
        mock_service.register.side_effect = ConflictException(
            "This tournament is full and does not keep a waitlist."
        )
        mock_service_cls.return_value = mock_service

        response = self.client.post("/tournaments/30/registrations")

        self.assertEqual(response.status_code, 409)
        self.assertIn("waitlist", response.json()["resultData"]["description"])

    @patch("api.controllers.registration_controller.RegistrationsService")
    def test_post_registration_of_an_organizer(self, mock_service_cls):
        """An organizer account answers 403"""
        mock_service = MagicMock()
        mock_service.register.side_effect = ForbiddenException(
            "An organizer account cannot sign up as a player."
        )
        mock_service_cls.return_value = mock_service

        response = self.client.post("/tournaments/30/registrations")

        self.assertEqual(response.status_code, 403)

    @patch("api.controllers.registration_controller.RegistrationsService")
    def test_get_my_registration_success(self, mock_service_cls):
        """GET answers the registration of the logged-in user in that tournament"""
        mock_service = MagicMock()
        mock_service.get_my_registration.return_value = _registration()
        mock_service_cls.return_value = mock_service

        response = self.client.get("/tournaments/30/registrations/me")

        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["id"], 50)
        self.assertEqual(body["tournamentId"], 30)
        self.assertEqual(body["playerId"], 40)
        self.assertEqual(body["status"], "confirmed")
        self.assertEqual(body["registeredAt"], "2099-09-01T10:00:00")
        self.assertIsNone(body["heldUntil"])
        mock_service.get_my_registration.assert_called_once_with(
            LOGGED_USER, tournament_id=30
        )

    @patch("api.controllers.registration_controller.RegistrationsService")
    def test_get_my_registration_holding_a_seat(self, mock_service_cls):
        """A held seat answers with the deadline the player has to confirm it"""
        mock_service = MagicMock()
        mock_service.get_my_registration.return_value = _registration(
            status=RegistrationStatus.HELD, held_until=datetime(2099, 9, 1, 10, 15)
        )
        mock_service_cls.return_value = mock_service

        response = self.client.get("/tournaments/30/registrations/me")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["status"], "held")
        self.assertEqual(response.json()["heldUntil"], "2099-09-01T10:15:00")

    @patch("api.controllers.registration_controller.RegistrationsService")
    def test_get_my_registration_without_one(self, mock_service_cls):
        """A user who never signed up answers 404, which the screen expects"""
        mock_service = MagicMock()
        mock_service.get_my_registration.side_effect = NotFoundException(
            "Registration not found."
        )
        mock_service_cls.return_value = mock_service

        response = self.client.get("/tournaments/30/registrations/me")

        self.assertEqual(response.status_code, 404)
        self.assertEqual(
            response.json()["resultData"]["description"], "Registration not found."
        )

    @patch("api.controllers.registration_controller.RegistrationsService")
    def test_delete_my_registration_success(self, mock_service_cls):
        """DELETE answers 204 and hands the background queue to the service"""
        mock_service = MagicMock()
        mock_service_cls.return_value = mock_service

        response = self.client.delete("/tournaments/30/registrations/me")

        self.assertEqual(response.status_code, 204)
        self.assertEqual(response.content, b"")
        called = mock_service.cancel_own_registration.call_args
        self.assertEqual(called.args, (LOGGED_USER,))
        self.assertEqual(called.kwargs["tournament_id"], 30)
        # The waitlist is mailed after the response, never during it.
        self.assertIsInstance(called.kwargs["tasks"], BackgroundTasks)

    @patch("api.controllers.registration_controller.RegistrationsService")
    def test_delete_my_registration_without_one(self, mock_service_cls):
        """A user who never signed up answers 404"""
        mock_service = MagicMock()
        mock_service.cancel_own_registration.side_effect = NotFoundException(
            "Registration not found."
        )
        mock_service_cls.return_value = mock_service

        response = self.client.delete("/tournaments/30/registrations/me")

        self.assertEqual(response.status_code, 404)

    @patch("api.controllers.registration_controller.RegistrationsService")
    def test_claim_seat_success(self, mock_service_cls):
        """Claiming answers the hold with its deadline"""
        mock_service = MagicMock()
        mock_service.claim_seat.return_value = _registration(
            status=RegistrationStatus.HELD, held_until=datetime(2099, 9, 1, 10, 15)
        )
        mock_service_cls.return_value = mock_service

        response = self.client.post("/tournaments/30/registrations/me/claim")

        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["status"], "held")
        self.assertEqual(body["heldUntil"], "2099-09-01T10:15:00")
        mock_service.claim_seat.assert_called_once_with(LOGGED_USER, tournament_id=30)

    @patch("api.controllers.registration_controller.RegistrationsService")
    def test_claim_seat_lost_the_race(self, mock_service_cls):
        """Somebody else getting there first answers 409"""
        mock_service = MagicMock()
        mock_service.claim_seat.side_effect = ConflictException(
            "Another player claimed the seat first. You are still on the waitlist."
        )
        mock_service_cls.return_value = mock_service

        response = self.client.post("/tournaments/30/registrations/me/claim")

        self.assertEqual(response.status_code, 409)
        self.assertIn("waitlist", response.json()["resultData"]["description"])

    @patch("api.controllers.registration_controller.RegistrationsService")
    def test_confirm_my_registration_success(self, mock_service_cls):
        """Confirming answers the registration without a deadline"""
        mock_service = MagicMock()
        mock_service.confirm_own_registration.return_value = _registration()
        mock_service_cls.return_value = mock_service

        response = self.client.post("/tournaments/30/registrations/me/confirm")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["status"], "confirmed")
        self.assertIsNone(response.json()["heldUntil"])
        mock_service.confirm_own_registration.assert_called_once_with(
            LOGGED_USER, tournament_id=30
        )

    @patch("api.controllers.registration_controller.RegistrationsService")
    def test_confirm_my_registration_after_the_hold_expired(self, mock_service_cls):
        """An expired hold answers 409"""
        mock_service = MagicMock()
        mock_service.confirm_own_registration.side_effect = ConflictException(
            "The hold expired and you are back on the waitlist."
        )
        mock_service_cls.return_value = mock_service

        response = self.client.post("/tournaments/30/registrations/me/confirm")

        self.assertEqual(response.status_code, 409)
