"""
@module: test_organizer_tournament_controller
"""

from datetime import datetime
from unittest import TestCase
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient

from api.validation.organizer_auth import get_current_organizer
from api.validation.user_auth import get_current_user
from application.domain.enums.card_game import CardGame
from application.domain.enums.tournament_category import TournamentCategory
from application.domain.enums.tournament_status import TournamentStatus
from application.domain.enums.tournament_structure import TournamentStructure
from application.domain.models.address import Address
from application.domain.models.company import Company
from application.domain.models.organizer import Organizer
from application.domain.models.tournament import Tournament
from application.domain.models.user import User
from main import app
from utils.exceptions.common_exceptions import (
    ConflictException,
    ForbiddenException,
    NotFoundException,
    TournamentException,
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

PAYLOAD = {
    "companyId": 10,
    "name": "Cup do Bairro",
    "game": "yugioh",
    "category": "cup",
    "structure": "swiss_top_cut",
    "rounds": 5,
    "topCut": 8,
    "maxPlayers": 32,
    "entryFee": 4000,
    "requiresDecklist": True,
    "startsAt": "2099-10-05T14:00:00",
    "endsAt": "2099-10-05T20:00:00",
    "registrationClosesAt": "2099-10-03T23:59:00",
}


def _tournament(**overrides) -> Tournament:
    """Build the tournament the service is expected to answer with."""
    data = {
        "id": 30,
        "company": Company(
            id=10,
            organizer_id=7,
            name="Loja Ferro",
            cnpj="12345678000199",
            address=Address(
                street="Av Ipiranga 100", city="Porto Alegre", state="RS", zip_code="90160091"
            ),
        ),
        "name": "Cup do Bairro",
        "game": CardGame.YUGIOH,
        "category": TournamentCategory.CUP,
        "structure": TournamentStructure.SWISS_TOP_CUT,
        "rounds": 5,
        "top_cut": 8,
        "max_players": 32,
        "entry_fee": 4000,
        "requires_decklist": True,
        "starts_at": datetime(2099, 10, 5, 14),
        "ends_at": datetime(2099, 10, 5, 20),
        "registration_closes_at": datetime(2099, 10, 3, 23, 59),
        "status": TournamentStatus.DRAFT,
    }
    data.update(overrides)
    return Tournament(**data)


class TestOrganizerTournamentController(TestCase):
    """Test class for the organizer side of tournaments"""

    def setUp(self):
        self.client = TestClient(app)
        app.dependency_overrides[get_current_organizer] = lambda: LOGGED_ORGANIZER

    def tearDown(self):
        app.dependency_overrides.clear()

    def _call_every_route(self, headers: dict = None) -> list:
        """Hit every organizer route once and collect the status codes."""
        return [
            self.client.post("/organizers/me/tournaments", json=PAYLOAD, headers=headers),
            self.client.get("/organizers/me/tournaments", headers=headers),
            self.client.get("/organizers/me/tournaments/30", headers=headers),
            self.client.put(
                "/organizers/me/tournaments/30", json={"name": "Outro"}, headers=headers
            ),
            self.client.post("/organizers/me/tournaments/30/publish", headers=headers),
            self.client.delete("/organizers/me/tournaments/30", headers=headers),
        ]

    @patch("api.controllers.organizer_tournament_controller.TournamentsService")
    def test_every_route_requires_a_token(self, mock_service_cls):
        """Without the Authorization header every route answers 401"""
        app.dependency_overrides.clear()

        responses = self._call_every_route()

        self.assertEqual([r.status_code for r in responses], [401] * 6)
        mock_service_cls.assert_not_called()

    @patch("api.controllers.organizer_tournament_controller.TournamentsService")
    def test_every_route_refuses_an_invalid_token(self, mock_service_cls):
        """A forged or expired token answers 401 on every route"""
        app.dependency_overrides.clear()

        responses = self._call_every_route(headers={"Authorization": "Bearer forged.token"})

        self.assertEqual([r.status_code for r in responses], [401] * 6)
        mock_service_cls.assert_not_called()

    @patch("api.validation.organizer_auth.OrganizersService")
    @patch("api.controllers.organizer_tournament_controller.TournamentsService")
    def test_every_route_refuses_a_plain_player(self, mock_service_cls, mock_organizers_cls):
        """A logged-in user without an organizer profile answers 403 on every route"""
        app.dependency_overrides.clear()
        app.dependency_overrides[get_current_user] = lambda: LOGGED_USER
        mock_organizers_cls.return_value.require_profile.side_effect = ForbiddenException(
            "This account is not an organizer."
        )

        responses = self._call_every_route()

        self.assertEqual([r.status_code for r in responses], [403] * 6)
        mock_service_cls.assert_not_called()

    @patch("api.controllers.organizer_tournament_controller.TournamentsService")
    def test_post_tournament_success(self, mock_service_cls):
        """POST answers 201 with the draft and the typed fields reach the service"""
        mock_service = MagicMock()
        mock_service.create_tournament.return_value = _tournament()
        mock_service_cls.return_value = mock_service

        response = self.client.post("/organizers/me/tournaments", json=PAYLOAD)

        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.json()["status"], "draft")
        self.assertEqual(response.json()["companyName"], "Loja Ferro")
        self.assertTrue(response.json()["requiresDecklist"])

        kwargs = mock_service.create_tournament.call_args.kwargs
        self.assertEqual(kwargs["company_id"], 10)
        self.assertEqual(kwargs["game"], CardGame.YUGIOH)
        self.assertEqual(kwargs["starts_at"], datetime(2099, 10, 5, 14))
        self.assertTrue(kwargs["requires_decklist"])

    @patch("api.controllers.organizer_tournament_controller.TournamentsService")
    def test_post_tournament_without_the_decklist_flag(self, mock_service_cls):
        """Leaving the flag out reaches the service as False, never as None"""
        mock_service = MagicMock()
        mock_service.create_tournament.return_value = _tournament(requires_decklist=False)
        mock_service_cls.return_value = mock_service
        payload = {key: value for key, value in PAYLOAD.items() if key != "requiresDecklist"}

        response = self.client.post("/organizers/me/tournaments", json=payload)

        self.assertEqual(response.status_code, 201)
        self.assertFalse(response.json()["requiresDecklist"])
        self.assertFalse(mock_service.create_tournament.call_args.kwargs["requires_decklist"])

    @patch("api.controllers.organizer_tournament_controller.TournamentsService")
    def test_post_casual_tournament_requiring_a_decklist(self, mock_service_cls):
        """A category that cannot demand a decklist surfaces as 400"""
        mock_service = MagicMock()
        mock_service.create_tournament.side_effect = TournamentException(
            "Only cup, regional tournaments can require a decklist."
        )
        mock_service_cls.return_value = mock_service

        response = self.client.post(
            "/organizers/me/tournaments", json={**PAYLOAD, "category": "casual"}
        )

        self.assertEqual(response.status_code, 400)
        self.assertIn("decklist", response.json()["resultData"]["description"])

    @patch("api.controllers.organizer_tournament_controller.TournamentsService")
    def test_post_tournament_drops_the_timezone(self, mock_service_cls):
        """Dates with an offset arrive at the service without one"""
        mock_service = MagicMock()
        mock_service.create_tournament.return_value = _tournament()
        mock_service_cls.return_value = mock_service

        self.client.post(
            "/organizers/me/tournaments",
            json={**PAYLOAD, "startsAt": "2099-10-05T14:00:00-03:00"},
        )

        self.assertIsNone(mock_service.create_tournament.call_args.kwargs["starts_at"].tzinfo)

    def test_post_tournament_rejects_unknown_game(self):
        """A game outside the enum never reaches the service"""
        response = self.client.post(
            "/organizers/me/tournaments", json={**PAYLOAD, "game": "digimon"}
        )

        self.assertEqual(response.status_code, 422)

    def test_post_tournament_rejects_single_player(self):
        """A tournament needs at least two players"""
        response = self.client.post(
            "/organizers/me/tournaments", json={**PAYLOAD, "maxPlayers": 1}
        )

        self.assertEqual(response.status_code, 422)

    @patch("api.controllers.organizer_tournament_controller.TournamentsService")
    def test_post_tournament_with_inconsistent_dates(self, mock_service_cls):
        """A broken schedule surfaces as 400 with the reason in the body"""
        mock_service = MagicMock()
        mock_service.create_tournament.side_effect = TournamentException(
            "The tournament must end after it starts."
        )
        mock_service_cls.return_value = mock_service

        response = self.client.post("/organizers/me/tournaments", json=PAYLOAD)

        self.assertEqual(response.status_code, 400)
        self.assertIn("end after", response.json()["resultData"]["description"])

    @patch("api.controllers.organizer_tournament_controller.TournamentsService")
    def test_get_my_tournaments_forwards_filters(self, mock_service_cls):
        """The company and status filters reach the service already typed"""
        mock_service = MagicMock()
        mock_service.list_my_tournaments.return_value = [_tournament()]
        mock_service_cls.return_value = mock_service

        response = self.client.get("/organizers/me/tournaments?companyId=10&status=draft")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.json()), 1)
        mock_service.list_my_tournaments.assert_called_once_with(
            LOGGED_ORGANIZER, company_id=10, status=TournamentStatus.DRAFT
        )

    @patch("api.controllers.organizer_tournament_controller.TournamentsService")
    def test_get_my_tournament_of_another_organizer(self, mock_service_cls):
        """A tournament of someone else answers 404"""
        mock_service = MagicMock()
        mock_service.get_my_tournament.side_effect = NotFoundException("Tournament not found.")
        mock_service_cls.return_value = mock_service

        response = self.client.get("/organizers/me/tournaments/999")

        self.assertEqual(response.status_code, 404)

    @patch("api.controllers.organizer_tournament_controller.TournamentsService")
    def test_put_tournament_forwards_only_sent_fields(self, mock_service_cls):
        """PUT sends None for every field that was left out"""
        mock_service = MagicMock()
        mock_service.update_tournament.return_value = _tournament(name="Cup do Bairro - Final")
        mock_service_cls.return_value = mock_service

        response = self.client.put(
            "/organizers/me/tournaments/30", json={"name": "Cup do Bairro - Final"}
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["name"], "Cup do Bairro - Final")

        kwargs = mock_service.update_tournament.call_args.kwargs
        self.assertEqual(kwargs["name"], "Cup do Bairro - Final")
        self.assertIsNone(kwargs["starts_at"])
        self.assertIsNone(kwargs["requires_decklist"])

    @patch("api.controllers.organizer_tournament_controller.TournamentsService")
    def test_put_tournament_forwards_the_decklist_flag(self, mock_service_cls):
        """Turning the flag off sends False, which the service tells from an omission"""
        mock_service = MagicMock()
        mock_service.update_tournament.return_value = _tournament(requires_decklist=False)
        mock_service_cls.return_value = mock_service

        response = self.client.put(
            "/organizers/me/tournaments/30", json={"requiresDecklist": False}
        )

        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.json()["requiresDecklist"])
        self.assertIs(mock_service.update_tournament.call_args.kwargs["requires_decklist"], False)

    @patch("api.controllers.organizer_tournament_controller.TournamentsService")
    def test_put_finished_tournament(self, mock_service_cls):
        """Editing a tournament that is no longer editable answers 409"""
        mock_service = MagicMock()
        mock_service.update_tournament.side_effect = ConflictException(
            "Only draft or open tournaments can be edited."
        )
        mock_service_cls.return_value = mock_service

        response = self.client.put("/organizers/me/tournaments/30", json={"name": "Outro"})

        self.assertEqual(response.status_code, 409)

    @patch("api.controllers.organizer_tournament_controller.TournamentsService")
    def test_publish_tournament_success(self, mock_service_cls):
        """POST /{id}/publish answers the tournament now open"""
        mock_service = MagicMock()
        mock_service.publish_tournament.return_value = _tournament(status=TournamentStatus.OPEN)
        mock_service_cls.return_value = mock_service

        response = self.client.post("/organizers/me/tournaments/30/publish")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["status"], "open")
        mock_service.publish_tournament.assert_called_once_with(
            organizer=LOGGED_ORGANIZER, tournament_id=30
        )

    @patch("api.controllers.organizer_tournament_controller.TournamentsService")
    def test_delete_tournament_cancels_it(self, mock_service_cls):
        """DELETE answers 204 and cancels instead of removing"""
        mock_service = MagicMock()
        mock_service.cancel_tournament.return_value = None
        mock_service_cls.return_value = mock_service

        response = self.client.delete("/organizers/me/tournaments/30")

        self.assertEqual(response.status_code, 204)
        mock_service.cancel_tournament.assert_called_once_with(
            organizer=LOGGED_ORGANIZER, tournament_id=30
        )
