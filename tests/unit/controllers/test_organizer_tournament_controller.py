"""
@module: test_organizer_tournament_controller
"""

from datetime import datetime, timedelta
from unittest import TestCase
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient

from api.validation.organizer_auth import get_current_organizer
from api.validation.user_auth import get_current_user
from application.domain.enums.card_game import CardGame
from application.domain.enums.prize_kind import PrizeKind
from application.domain.enums.tournament_category import TournamentCategory
from application.domain.enums.tournament_status import TournamentStatus
from application.domain.enums.tournament_structure import TournamentStructure
from application.domain.models.address import Address
from application.domain.models.company import Company
from application.domain.models.organizer import Organizer
from application.domain.models.tournament import Tournament
from application.domain.models.tournament_prize import TournamentPrize
from application.domain.models.user import User
from main import app
from utils import datetime_utils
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

PRIZES_PAYLOAD = [
    {"placement": 1, "kind": "money", "amountCents": 50000},
    {"placement": 2, "kind": "product", "description": "Booster box de Phantom Nightmare"},
]

# The same prizes as the API answers with: the field of the other kind is
# always there, and null.
PRIZES_PAYLOAD_RESPONSE = [
    {"placement": 1, "kind": "money", "amountCents": 50000, "description": None},
    {
        "placement": 2,
        "kind": "product",
        "amountCents": None,
        "description": "Booster box de Phantom Nightmare",
    },
]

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
            self.client.post("/organizers/me/tournaments/30/start", headers=headers),
            self.client.delete("/organizers/me/tournaments/30", headers=headers),
        ]

    @patch("api.controllers.organizer_tournament_controller.TournamentsService")
    def test_every_route_requires_a_token(self, mock_service_cls):
        """Without the Authorization header every route answers 401"""
        app.dependency_overrides.clear()

        responses = self._call_every_route()

        self.assertEqual([r.status_code for r in responses], [401] * 7)
        mock_service_cls.assert_not_called()

    @patch("api.controllers.organizer_tournament_controller.TournamentsService")
    def test_every_route_refuses_an_invalid_token(self, mock_service_cls):
        """A forged or expired token answers 401 on every route"""
        app.dependency_overrides.clear()

        responses = self._call_every_route(headers={"Authorization": "Bearer forged.token"})

        self.assertEqual([r.status_code for r in responses], [401] * 7)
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

        self.assertEqual([r.status_code for r in responses], [403] * 7)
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
    def test_post_tournament_with_prizes(self, mock_service_cls):
        """The prize list reaches the service as domain prizes and comes back out"""
        prizes = [
            TournamentPrize(placement=1, kind=PrizeKind.MONEY, amount_cents=50000),
            TournamentPrize(
                placement=2,
                kind=PrizeKind.PRODUCT,
                description="Booster box de Phantom Nightmare",
            ),
        ]
        mock_service = MagicMock()
        mock_service.create_tournament.return_value = _tournament(prizes=prizes)
        mock_service_cls.return_value = mock_service

        response = self.client.post(
            "/organizers/me/tournaments", json={**PAYLOAD, "prizes": PRIZES_PAYLOAD}
        )

        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.json()["prizes"], PRIZES_PAYLOAD_RESPONSE)

        sent = mock_service.create_tournament.call_args.kwargs["prizes"]
        self.assertEqual(sent, prizes)

    @patch("api.controllers.organizer_tournament_controller.TournamentsService")
    def test_post_tournament_with_a_store_credit_prize(self, mock_service_cls):
        """Credit at the store travels as "credit" and keeps its amount in cents"""
        prizes = [
            TournamentPrize(placement=1, kind=PrizeKind.STORE_CREDIT, amount_cents=30000)
        ]
        mock_service = MagicMock()
        mock_service.create_tournament.return_value = _tournament(prizes=prizes)
        mock_service_cls.return_value = mock_service

        response = self.client.post(
            "/organizers/me/tournaments",
            json={
                **PAYLOAD,
                "prizes": [{"placement": 1, "kind": "credit", "amountCents": 30000}],
            },
        )

        self.assertEqual(response.status_code, 201)
        self.assertEqual(
            response.json()["prizes"],
            [
                {
                    "placement": 1,
                    "kind": "credit",
                    "amountCents": 30000,
                    "description": None,
                }
            ],
        )
        self.assertEqual(mock_service.create_tournament.call_args.kwargs["prizes"], prizes)

    @patch("api.controllers.organizer_tournament_controller.TournamentsService")
    def test_post_tournament_without_prizes(self, mock_service_cls):
        """Leaving the list out sends None, which the service reads as no prizes"""
        mock_service = MagicMock()
        mock_service.create_tournament.return_value = _tournament()
        mock_service_cls.return_value = mock_service

        response = self.client.post("/organizers/me/tournaments", json=PAYLOAD)

        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.json()["prizes"], [])
        self.assertIsNone(mock_service.create_tournament.call_args.kwargs["prizes"])

    @patch("api.controllers.organizer_tournament_controller.TournamentsService")
    def test_post_tournament_with_an_unknown_prize_kind(self, mock_service_cls):
        """A kind outside the PrizeKind enum never reaches the service"""
        mock_service_cls.return_value = MagicMock()

        response = self.client.post(
            "/organizers/me/tournaments",
            json={**PAYLOAD, "prizes": [{"placement": 1, "kind": "pix", "amountCents": 1}]},
        )

        self.assertEqual(response.status_code, 422)

    @patch("api.controllers.organizer_tournament_controller.TournamentsService")
    def test_post_tournament_with_a_prize_the_service_refuses(self, mock_service_cls):
        """A prize breaking a rule answers 400 with the message of the service"""
        mock_service = MagicMock()
        mock_service.create_tournament.side_effect = TournamentException(
            "The product prize of placement 2 needs a description."
        )
        mock_service_cls.return_value = mock_service

        response = self.client.post(
            "/organizers/me/tournaments",
            json={**PAYLOAD, "prizes": [{"placement": 2, "kind": "product"}]},
        )

        self.assertEqual(response.status_code, 400)
        self.assertEqual(
            response.json()["resultData"]["description"],
            "The product prize of placement 2 needs a description.",
        )

    @patch("api.controllers.organizer_tournament_controller.TournamentsService")
    def test_put_tournament_replaces_the_prizes(self, mock_service_cls):
        """The list travels as a whole, and an empty one clears the prizes"""
        mock_service = MagicMock()
        mock_service.update_tournament.return_value = _tournament()
        mock_service_cls.return_value = mock_service

        response = self.client.put("/organizers/me/tournaments/30", json={"prizes": []})

        self.assertEqual(response.status_code, 200)
        self.assertEqual(mock_service.update_tournament.call_args.kwargs["prizes"], [])

    @patch("api.controllers.organizer_tournament_controller.TournamentsService")
    def test_put_tournament_without_the_prizes_keeps_them(self, mock_service_cls):
        """Omitting the field sends None, so the stored prizes stay"""
        mock_service = MagicMock()
        mock_service.update_tournament.return_value = _tournament()
        mock_service_cls.return_value = mock_service

        response = self.client.put("/organizers/me/tournaments/30", json={"name": "Outro"})

        self.assertEqual(response.status_code, 200)
        self.assertIsNone(mock_service.update_tournament.call_args.kwargs["prizes"])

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
    def test_post_tournament_forwards_the_cashback(self, mock_service_cls):
        """The announced store credit reaches the service and comes back in the body"""
        mock_service = MagicMock()
        mock_service.create_tournament.return_value = _tournament(cashback=1000)
        mock_service_cls.return_value = mock_service

        response = self.client.post(
            "/organizers/me/tournaments", json={**PAYLOAD, "cashback": 1000}
        )

        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.json()["cashback"], 1000)
        self.assertEqual(mock_service.create_tournament.call_args.kwargs["cashback"], 1000)

    @patch("api.controllers.organizer_tournament_controller.TournamentsService")
    def test_post_tournament_without_a_cashback_sends_zero(self, mock_service_cls):
        """Leaving the field out is an offer of nothing, not an unknown"""
        mock_service = MagicMock()
        mock_service.create_tournament.return_value = _tournament()
        mock_service_cls.return_value = mock_service

        response = self.client.post("/organizers/me/tournaments", json=PAYLOAD)

        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.json()["cashback"], 0)
        self.assertEqual(mock_service.create_tournament.call_args.kwargs["cashback"], 0)

    def test_post_tournament_rejects_a_negative_cashback(self):
        """A cashback below zero never reaches the service"""
        response = self.client.post(
            "/organizers/me/tournaments", json={**PAYLOAD, "cashback": -1}
        )

        self.assertEqual(response.status_code, 422)

    @patch("api.controllers.organizer_tournament_controller.TournamentsService")
    def test_put_tournament_forwards_the_cashback(self, mock_service_cls):
        """Zero on an update is a withdrawal the service has to tell from an omission"""
        mock_service = MagicMock()
        mock_service.update_tournament.return_value = _tournament(cashback=0)
        mock_service_cls.return_value = mock_service

        response = self.client.put("/organizers/me/tournaments/30", json={"cashback": 0})

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["cashback"], 0)
        self.assertEqual(mock_service.update_tournament.call_args.kwargs["cashback"], 0)

    @patch("api.controllers.organizer_tournament_controller.TournamentsService")
    def test_put_tournament_without_the_cashback_sends_none(self, mock_service_cls):
        """An edit of another field must not read as withdrawing the offer"""
        mock_service = MagicMock()
        mock_service.update_tournament.return_value = _tournament(cashback=1000)
        mock_service_cls.return_value = mock_service

        response = self.client.put(
            "/organizers/me/tournaments/30", json={"name": "Cup do Bairro - Final"}
        )

        self.assertEqual(response.status_code, 200)
        self.assertIsNone(mock_service.update_tournament.call_args.kwargs["cashback"])

    @patch("api.controllers.organizer_tournament_controller.TournamentsService")
    def test_put_finished_tournament(self, mock_service_cls):
        """Editing a tournament that is no longer editable answers 409"""
        mock_service = MagicMock()
        mock_service.update_tournament.side_effect = ConflictException(
            "A cancelled or finished tournament can no longer be edited."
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


class TestFinishTournamentRoute(TestCase):
    """POST /organizers/me/tournaments/{id}/finish"""

    def setUp(self):
        self.client = TestClient(app)
        app.dependency_overrides[get_current_organizer] = lambda: LOGGED_ORGANIZER

    def tearDown(self):
        app.dependency_overrides.clear()

    @staticmethod
    def _finished() -> Tournament:
        """The tournament the service answers with once it is closed."""
        return _tournament(status=TournamentStatus.FINISHED)

    @patch("api.controllers.organizer_tournament_controller.TournamentsService")
    def test_finish_tournament_success(self, mock_service_cls):
        """The standings reach the service as domain placements"""
        mock_service = MagicMock()
        mock_service.finish_tournament.return_value = self._finished()
        mock_service_cls.return_value = mock_service

        response = self.client.post(
            "/organizers/me/tournaments/30/finish",
            json={
                "placements": [
                    {"registrationId": 50, "placement": 1},
                    {"registrationId": 51, "placement": 2},
                ]
            },
        )

        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["status"], "finished")
        self.assertEqual(response.json()["storedStatus"], "finished")

        args = mock_service.finish_tournament.call_args.args
        placements = mock_service.finish_tournament.call_args.kwargs["placements"]
        self.assertEqual(args, (LOGGED_ORGANIZER, 30))
        self.assertEqual(
            [(p.registration_id, p.placement) for p in placements], [(50, 1), (51, 2)]
        )

    @patch("api.controllers.organizer_tournament_controller.TournamentsService")
    def test_finish_tournament_with_an_empty_list(self, mock_service_cls):
        """A tournament that scored nobody is closed all the same"""
        mock_service = MagicMock()
        mock_service.finish_tournament.return_value = self._finished()
        mock_service_cls.return_value = mock_service

        response = self.client.post(
            "/organizers/me/tournaments/30/finish", json={"placements": []}
        )

        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(
            mock_service.finish_tournament.call_args.kwargs["placements"], []
        )

    @patch("api.controllers.organizer_tournament_controller.TournamentsService")
    def test_finish_tournament_without_a_body_field(self, mock_service_cls):
        """No standings at all reads the same as an empty list"""
        mock_service = MagicMock()
        mock_service.finish_tournament.return_value = self._finished()
        mock_service_cls.return_value = mock_service

        response = self.client.post("/organizers/me/tournaments/30/finish", json={})

        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(
            mock_service.finish_tournament.call_args.kwargs["placements"], []
        )

    @patch("api.controllers.organizer_tournament_controller.TournamentsService")
    def test_finish_tournament_of_another_organizer(self, mock_service_cls):
        """Somebody else's tournament answers 404"""
        mock_service = MagicMock()
        mock_service.finish_tournament.side_effect = NotFoundException(
            "Tournament not found."
        )
        mock_service_cls.return_value = mock_service

        response = self.client.post(
            "/organizers/me/tournaments/30/finish",
            json={"placements": [{"registrationId": 50, "placement": 1}]},
        )

        self.assertEqual(response.status_code, 404)

    @patch("api.controllers.organizer_tournament_controller.TournamentsService")
    def test_finish_an_already_finished_tournament(self, mock_service_cls):
        """The second call answers 409, which is what makes it idempotent"""
        mock_service = MagicMock()
        mock_service.finish_tournament.side_effect = ConflictException(
            "This tournament was already finished."
        )
        mock_service_cls.return_value = mock_service

        response = self.client.post(
            "/organizers/me/tournaments/30/finish", json={"placements": []}
        )

        self.assertEqual(response.status_code, 409)

    @patch("api.controllers.organizer_tournament_controller.TournamentsService")
    def test_finish_with_standings_the_service_refuses(self, mock_service_cls):
        """A repeated placement answers 400 with the message of the rule"""
        mock_service = MagicMock()
        mock_service.finish_tournament.side_effect = TournamentException(
            "There is more than one registration for placement 1."
        )
        mock_service_cls.return_value = mock_service

        response = self.client.post(
            "/organizers/me/tournaments/30/finish",
            json={
                "placements": [
                    {"registrationId": 50, "placement": 1},
                    {"registrationId": 51, "placement": 1},
                ]
            },
        )

        self.assertEqual(response.status_code, 400)
        self.assertIn("placement 1", response.json()["resultData"]["description"])

    @patch("api.controllers.organizer_tournament_controller.TournamentsService")
    def test_finish_rejects_a_registration_id_of_zero(self, mock_service_cls):
        """A field constraint answers 422 and never reaches the service"""
        response = self.client.post(
            "/organizers/me/tournaments/30/finish",
            json={"placements": [{"registrationId": 0, "placement": 1}]},
        )

        self.assertEqual(response.status_code, 422)
        mock_service_cls.assert_not_called()

    @patch("api.controllers.organizer_tournament_controller.TournamentsService")
    def test_finish_rejects_a_placement_that_is_not_a_number(self, mock_service_cls):
        """A body the schema cannot read answers 422"""
        response = self.client.post(
            "/organizers/me/tournaments/30/finish",
            json={"placements": [{"registrationId": 50, "placement": "primeiro"}]},
        )

        self.assertEqual(response.status_code, 422)
        mock_service_cls.assert_not_called()

    @patch("api.controllers.organizer_tournament_controller.TournamentsService")
    def test_finish_requires_a_token(self, mock_service_cls):
        """Nobody closes a tournament anonymously"""
        app.dependency_overrides.clear()

        response = self.client.post(
            "/organizers/me/tournaments/30/finish", json={"placements": []}
        )

        self.assertEqual(response.status_code, 401)
        mock_service_cls.assert_not_called()

    @patch("api.validation.organizer_auth.OrganizersService")
    @patch("api.controllers.organizer_tournament_controller.TournamentsService")
    def test_finish_refuses_a_plain_player(self, mock_service_cls, mock_organizers_cls):
        """A logged-in user with no organizer profile answers 403"""
        app.dependency_overrides.clear()
        app.dependency_overrides[get_current_user] = lambda: LOGGED_USER
        mock_organizers_cls.return_value.require_profile.side_effect = ForbiddenException(
            "This account is not an organizer."
        )

        response = self.client.post(
            "/organizers/me/tournaments/30/finish", json={"placements": []}
        )

        self.assertEqual(response.status_code, 403)
        mock_service_cls.assert_not_called()


class TestStoredStatus(TestCase):
    """The pair of statuses the organizer screen reads the rules from"""

    def setUp(self):
        self.client = TestClient(app)
        app.dependency_overrides[get_current_organizer] = lambda: LOGGED_ORGANIZER

    def tearDown(self):
        app.dependency_overrides.clear()

    @patch("api.controllers.organizer_tournament_controller.TournamentsService")
    def test_a_tournament_whose_dates_passed_reads_closed_and_not_finished(
        self, mock_service_cls
    ):
        """A tournament nobody started and nobody closed is not over.

        Its dates went by, so the clock once called it `finished` — over a
        column still holding `open`, with the points unpaid. The screen read
        that as a tournament that had been closed and offered nothing. It now
        reads `closed`, which is the honest answer, and the two actions a
        tournament in that state has stay available on it: starting it, which
        is how the afternoon is confirmed to have happened, and calling it
        off, for the afternoon that never did.
        """
        ended = datetime_utils.now() - timedelta(days=2)
        mock_service = MagicMock()
        mock_service.get_my_tournament.return_value = _tournament(
            status=TournamentStatus.OPEN,
            starts_at=ended,
            ends_at=ended + timedelta(hours=6),
            registration_closes_at=ended - timedelta(days=1),
        )
        mock_service_cls.return_value = mock_service

        response = self.client.get("/organizers/me/tournaments/30")

        self.assertEqual(response.json()["status"], "closed")
        self.assertEqual(response.json()["storedStatus"], "open")

    @patch("api.controllers.organizer_tournament_controller.TournamentsService")
    def test_a_started_tournament_reads_in_progress_on_both(self, mock_service_cls):
        """`in_progress` is stored now, so the pair agrees on it.

        It used to exist only in the derived half, which is why the screen
        could never tell a tournament somebody started from one whose hour had
        merely come. Both fields saying `in_progress` is what proves the
        status went through the start route.
        """
        started = datetime_utils.now() - timedelta(hours=1)
        mock_service = MagicMock()
        mock_service.get_my_tournament.return_value = _tournament(
            status=TournamentStatus.IN_PROGRESS,
            starts_at=started,
            ends_at=started + timedelta(hours=6),
            registration_closes_at=started - timedelta(days=1),
        )
        mock_service_cls.return_value = mock_service

        response = self.client.get("/organizers/me/tournaments/30")

        self.assertEqual(response.json()["status"], "in_progress")
        self.assertEqual(response.json()["storedStatus"], "in_progress")

    @patch("api.controllers.organizer_tournament_controller.TournamentsService")
    def test_a_draft_reads_draft_on_both(self, mock_service_cls):
        """Outside the published statuses the two always agree"""
        mock_service = MagicMock()
        mock_service.get_my_tournament.return_value = _tournament()
        mock_service_cls.return_value = mock_service

        response = self.client.get("/organizers/me/tournaments/30")

        self.assertEqual(response.json()["status"], "draft")
        self.assertEqual(response.json()["storedStatus"], "draft")

class TestStartTournamentRoute(TestCase):
    """POST /organizers/me/tournaments/{id}/start

    The route that writes `in_progress`. Everything here is about what the
    organizer is told when it refuses: the screen is in Portuguese and the API
    answers in English, so the refusal has to carry a stable identifier and
    the numbers, not only a sentence.
    """

    def setUp(self):
        self.client = TestClient(app)
        app.dependency_overrides[get_current_organizer] = lambda: LOGGED_ORGANIZER

    def tearDown(self):
        app.dependency_overrides.clear()

    def _post(self):
        """Call the start route."""
        return self.client.post("/organizers/me/tournaments/30/start")

    def _refused(self, exc: ConflictException) -> dict:
        """The resultData of the refusal the service raised."""
        with patch(
            "api.controllers.organizer_tournament_controller.TournamentsService"
        ) as mock_service_cls:
            mock_service = MagicMock()
            mock_service.start_tournament.side_effect = exc
            mock_service_cls.return_value = mock_service

            response = self._post()

        self.assertEqual(response.status_code, 409, response.text)

        return response.json()["resultData"]

    @patch("api.controllers.organizer_tournament_controller.TournamentsService")
    def test_start_tournament_success(self, mock_service_cls):
        """The tournament comes back under way on both fields, which is what
        tells the screen the status was written and not merely derived"""
        mock_service = MagicMock()
        mock_service.start_tournament.return_value = _tournament(
            status=TournamentStatus.IN_PROGRESS
        )
        mock_service_cls.return_value = mock_service

        response = self._post()

        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["status"], "in_progress")
        self.assertEqual(response.json()["storedStatus"], "in_progress")
        mock_service.start_tournament.assert_called_once_with(
            organizer=LOGGED_ORGANIZER, tournament_id=30
        )

    @patch("api.controllers.organizer_tournament_controller.TournamentsService")
    def test_a_tournament_of_another_organizer_answers_404(self, mock_service_cls):
        """The start is as private as the tournament"""
        mock_service = MagicMock()
        mock_service.start_tournament.side_effect = NotFoundException(
            "Tournament not found."
        )
        mock_service_cls.return_value = mock_service

        self.assertEqual(self._post().status_code, 404)

    def test_the_missing_check_in_refusal_carries_its_identifier(self):
        """`registrations_not_checked_in` is what the screen keys on. Without
        it the front would be matching the English sentence to decide what to
        write in Portuguese, and the next rewording would break it."""
        result = self._refused(
            ConflictException(
                "This tournament cannot be started yet: 3 of the 5 players "
                "have not checked in yet.",
                reason="registrations_not_checked_in",
                details={
                    "activeRegistrations": 5,
                    "pendingCheckIns": 3,
                    "pendingPlayers": [
                        {
                            "registrationId": 51,
                            "playerId": 41,
                            "playerName": "Gilson",
                        }
                    ],
                    "pendingPlayersTruncated": False,
                    "reasons": ["registrations_not_checked_in"],
                },
            )
        )

        self.assertEqual(result["reason"], "registrations_not_checked_in")
        self.assertEqual(result["details"]["pendingCheckIns"], 3)
        self.assertEqual(
            result["details"]["pendingPlayers"][0]["playerName"], "Gilson"
        )

    def test_a_refusal_lists_every_requirement_that_failed(self):
        """The organizer fixes everything in one go instead of discovering the
        next rule on the next click"""
        result = self._refused(
            ConflictException(
                "This tournament cannot be started yet.",
                reason="registrations_still_open",
                details={"reasons": ["registrations_still_open", "before_start_time"]},
            )
        )

        self.assertEqual(
            result["details"]["reasons"],
            ["registrations_still_open", "before_start_time"],
        )

    def test_the_second_click_answers_already_started(self):
        """Two clicks start the tournament once, and the loser of the race is
        told which rule stopped it rather than a bare 409"""
        result = self._refused(
            ConflictException(
                "This tournament was already started.",
                reason="tournament_already_started",
            )
        )

        self.assertEqual(result["reason"], "tournament_already_started")
        self.assertNotIn("details", result)
