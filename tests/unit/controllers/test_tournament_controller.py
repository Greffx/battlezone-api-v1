"""
@module: test_tournament_controller
"""

from datetime import datetime
from unittest import TestCase
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient

from application.domain.enums.card_game import CardGame
from application.domain.enums.tournament_category import TournamentCategory
from application.domain.enums.tournament_status import TournamentStatus
from application.domain.enums.tournament_structure import TournamentStructure
from application.domain.models.address import Address
from application.domain.models.company import Company
from application.domain.models.tournament import Tournament
from main import app
from utils.exceptions.common_exceptions import NotFoundException


def _tournament() -> Tournament:
    """Build the open tournament the service is expected to answer with."""
    return Tournament(
        id=30,
        company=Company(
            id=10,
            organizer_id=7,
            name="Loja Ferro",
            cnpj="12345678000199",
            address=Address(
                street="Av Ipiranga 100", city="Porto Alegre", state="RS", zip_code="90160091"
            ),
        ),
        name="Cup do Bairro",
        game=CardGame.YUGIOH,
        category=TournamentCategory.CUP,
        structure=TournamentStructure.SWISS_TOP_CUT,
        rounds=5,
        top_cut=8,
        max_players=32,
        entry_fee=4000,
        starts_at=datetime(2099, 10, 5, 14),
        ends_at=datetime(2099, 10, 5, 20),
        registration_closes_at=datetime(2099, 10, 3, 23, 59),
        status=TournamentStatus.OPEN,
    )


class TestTournamentController(TestCase):
    """Test class for the player side of tournaments"""

    def setUp(self):
        self.client = TestClient(app)

    @patch("api.controllers.tournament_controller.TournamentsService")
    def test_get_open_tournaments_is_public(self, mock_service_cls):
        """GET /tournaments answers without a token and with the store nested"""
        mock_service = MagicMock()
        mock_service.list_open.return_value = [_tournament()]
        mock_service_cls.return_value = mock_service

        response = self.client.get("/tournaments")

        self.assertEqual(response.status_code, 200)
        body = response.json()[0]
        self.assertEqual(body["store"]["name"], "Loja Ferro")
        self.assertEqual(body["store"]["address"]["city"], "Porto Alegre")
        self.assertEqual(body["entryFee"], 4000)

    @patch("api.controllers.tournament_controller.TournamentsService")
    def test_get_open_tournaments_hides_internal_fields(self, mock_service_cls):
        """Players never receive the status, the company id or the cnpj"""
        mock_service = MagicMock()
        mock_service.list_open.return_value = [_tournament()]
        mock_service_cls.return_value = mock_service

        body = self.client.get("/tournaments").json()[0]

        self.assertNotIn("status", body)
        self.assertNotIn("companyId", body)
        self.assertNotIn("cnpj", body["store"])

    @patch("api.controllers.tournament_controller.TournamentsService")
    def test_get_open_tournaments_forwards_filters(self, mock_service_cls):
        """Query filters reach the service already typed"""
        mock_service = MagicMock()
        mock_service.list_open.return_value = []
        mock_service_cls.return_value = mock_service

        self.client.get("/tournaments?game=magic&city=Porto%20Alegre&page=2&pageSize=10")

        mock_service.list_open.assert_called_once_with(
            game=CardGame.MAGIC, city="Porto Alegre", page=2, page_size=10
        )

    def test_get_open_tournaments_rejects_unknown_game(self):
        """A game outside the enum never reaches the service"""
        response = self.client.get("/tournaments?game=digimon")

        self.assertEqual(response.status_code, 422)

    @patch("api.controllers.tournament_controller.TournamentsService")
    def test_get_open_tournament_success(self, mock_service_cls):
        """GET /tournaments/{id} answers the open tournament"""
        mock_service = MagicMock()
        mock_service.get_open.return_value = _tournament()
        mock_service_cls.return_value = mock_service

        response = self.client.get("/tournaments/30")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["id"], 30)
        mock_service.get_open.assert_called_once_with(tournament_id=30)

    @patch("api.controllers.tournament_controller.TournamentsService")
    def test_get_open_tournament_not_open(self, mock_service_cls):
        """A draft or cancelled tournament answers 404 to players"""
        mock_service = MagicMock()
        mock_service.get_open.side_effect = NotFoundException("Tournament not found.")
        mock_service_cls.return_value = mock_service

        response = self.client.get("/tournaments/30")

        self.assertEqual(response.status_code, 404)
