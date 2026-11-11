"""
@module: test_organizer_tournament_batch_controller
"""

from datetime import datetime
from unittest.mock import patch

from api.validation.organizer_auth import get_current_organizer
from application.domain.enums.card_format import CardFormat
from application.domain.enums.card_game import CardGame
from application.domain.enums.tournament_category import TournamentCategory
from application.domain.enums.tournament_status import TournamentStatus
from application.domain.enums.tournament_structure import TournamentStructure
from application.domain.models.address import Address
from application.domain.models.company import Company
from application.domain.models.organizer import Organizer
from application.domain.models.tournament import Tournament
from application.domain.models.tournament_day import TournamentDay
from utils.exceptions.common_exceptions import (
    ConflictException,
    TournamentException,
    UnprocessableException,
)

from main import app
from tests.helpers import service_mock
from tests.unit.unit_support import ApiTestCase

ROUTE = "/organizers/me/tournaments/batch"
LOGGED_ORGANIZER = Organizer(id=7, user_id=1, name="Loja Ferro", email="matheus@example.com")


def _day(day: int) -> dict:
    """Build the body of one day of November 2099."""
    return {
        "startsAt": f"2099-11-{day:02d}T14:00:00",
        "endsAt": f"2099-11-{day:02d}T20:00:00",
        "registrationClosesAt": f"2099-11-{day:02d}T13:30:00",
    }


PAYLOAD = {
    "companyId": 10,
    "name": "Pre-release",
    "game": "yugioh",
    "category": "pre_release",
    "structure": "swiss",
    "cardFormat": "yugioh_advanced",
    "rounds": 4,
    "maxPlayers": 32,
    "entryFee": 4000,
    "prizes": [{"placement": 1, "kind": "money", "amountCents": 50000}],
    "days": [_day(15), _day(16), _day(17)],
}


def _tournament(day: int) -> Tournament:
    """Build the tournament the service answers for one day."""
    return Tournament(
        id=day,
        company=Company(
            id=10,
            organizer_id=7,
            name="Loja Ferro",
            cnpj="12345678000199",
            address=Address(
                street="Av Ipiranga 100", city="Porto Alegre", state="RS", zip_code="90160091"
            ),
        ),
        name=f"Pre-release – {day}/11",
        game=CardGame.YUGIOH,
        category=TournamentCategory.PRE_RELEASE,
        structure=TournamentStructure.SWISS,
        card_format=CardFormat.YUGIOH_ADVANCED,
        max_players=32,
        entry_fee=4000,
        starts_at=datetime(2099, 11, day, 14),
        ends_at=datetime(2099, 11, day, 20),
        registration_closes_at=datetime(2099, 11, day, 13, 30),
        status=TournamentStatus.DRAFT,
    )


class TestOrganizerTournamentBatchController(ApiTestCase):
    """POST /organizers/me/tournaments/batch"""

    overrides = {get_current_organizer: lambda: LOGGED_ORGANIZER}

    @patch("api.controllers.organizer_tournament_controller.TournamentsService")
    def test_the_batch_answers_201_with_the_list_in_the_order_of_the_service(
        self, mock_service_cls
    ):
        """One response per tournament, as the service ordered them"""
        service_mock(
            mock_service_cls,
            create_tournaments_batch=[_tournament(15), _tournament(16), _tournament(17)],
        )

        response = self.client.post(ROUTE, json=PAYLOAD)

        self.assertEqual(response.status_code, 201)
        body = response.json()
        self.assertEqual([t["id"] for t in body], [15, 16, 17])
        self.assertEqual(body[0]["name"], "Pre-release – 15/11")
        self.assertEqual(body[0]["status"], "draft")

    @patch("api.controllers.organizer_tournament_controller.TournamentsService")
    def test_the_terms_and_the_days_reach_the_service(self, mock_service_cls):
        """The days travel as domain days, in the order of the body, dates without zone"""
        mock_service = service_mock(mock_service_cls, create_tournaments_batch=[])

        self.client.post(ROUTE, json=PAYLOAD)

        args = mock_service.create_tournaments_batch.call_args
        self.assertEqual(args.args, (LOGGED_ORGANIZER,))
        kwargs = args.kwargs
        self.assertEqual(kwargs["company_id"], 10)
        self.assertEqual(kwargs["name"], "Pre-release")
        self.assertEqual(kwargs["game"], CardGame.YUGIOH)
        self.assertEqual(kwargs["category"], TournamentCategory.PRE_RELEASE)
        self.assertEqual(kwargs["entry_fee"], 4000)
        self.assertEqual(kwargs["max_players"], 32)
        self.assertEqual(kwargs["structure"], TournamentStructure.SWISS)
        self.assertEqual(kwargs["card_format"], CardFormat.YUGIOH_ADVANCED)
        self.assertEqual(kwargs["rounds"], 4)
        self.assertIsNone(kwargs["top_cut"])
        self.assertEqual(kwargs["prizes"][0].amount_cents, 50000)
        self.assertEqual(
            kwargs["days"],
            [
                TournamentDay(
                    starts_at=datetime(2099, 11, day, 14),
                    ends_at=datetime(2099, 11, day, 20),
                    registration_closes_at=datetime(2099, 11, day, 13, 30),
                )
                for day in (15, 16, 17)
            ],
        )

    @patch("api.controllers.organizer_tournament_controller.TournamentsService")
    def test_the_top_cut_reaches_the_service(self, mock_service_cls):
        """A swiss with top cut hands its cut to the service as it came"""
        mock_service = service_mock(mock_service_cls, create_tournaments_batch=[])

        self.client.post(ROUTE, json={**PAYLOAD, "structure": "swiss_top_cut", "topCut": 8})

        kwargs = mock_service.create_tournaments_batch.call_args.kwargs
        self.assertEqual(kwargs["structure"], TournamentStructure.SWISS_TOP_CUT)
        self.assertEqual(kwargs["top_cut"], 8)

    @patch("api.controllers.organizer_tournament_controller.TournamentsService")
    def test_the_batch_requires_the_organizer_guard(self, mock_service_cls):
        """Without a token the route answers 401 and the service is never built"""

        app.dependency_overrides.clear()

        response = self.client.post(ROUTE, json=PAYLOAD)

        self.assertEqual(response.status_code, 401)
        mock_service_cls.assert_not_called()

    @patch("api.controllers.organizer_tournament_controller.TournamentsService")
    def test_the_day_that_broke_a_rule_comes_in_the_details(self, mock_service_cls):
        """The 400 keeps its sentence, and the screen reads dayIndex out of resultData"""
        refusal = TournamentException("The tournament must start in the future.")
        refusal.details = {"dayIndex": 1}
        service_mock(mock_service_cls, create_tournaments_batch=refusal)

        response = self.client.post(ROUTE, json=PAYLOAD)

        self.assertEqual(response.status_code, 400)
        result = response.json()["resultData"]
        self.assertEqual(result["description"], "The tournament must start in the future.")
        self.assertEqual(result["details"], {"dayIndex": 1})
        self.assertNotIn("reason", result)

    @patch("api.controllers.organizer_tournament_controller.TournamentsService")
    def test_a_repeated_day_is_a_422_with_reason_and_index(self, mock_service_cls):
        """reason and details.dayIndex ride inside resultData"""
        service_mock(
            mock_service_cls,
            create_tournaments_batch=UnprocessableException(
                "Two of the days fall on the same date.",
                reason="batch_duplicate_day",
                details={"dayIndex": 2},
            ),
        )

        response = self.client.post(ROUTE, json=PAYLOAD)

        self.assertEqual(response.status_code, 422)
        result = response.json()["resultData"]
        self.assertEqual(result["reason"], "batch_duplicate_day")
        self.assertEqual(result["details"], {"dayIndex": 2})

    @patch("api.controllers.organizer_tournament_controller.TournamentsService")
    def test_the_quota_refusal_is_a_409_with_the_plan(self, mock_service_cls):
        """No dayIndex: the refusal is about the whole batch"""
        service_mock(
            mock_service_cls,
            create_tournaments_batch=ConflictException(
                "limit",
                reason="free_tournament_limit_reached",
                details={"planName": "Normal", "freeTournamentLimit": 2},
            ),
        )

        response = self.client.post(ROUTE, json=PAYLOAD)

        self.assertEqual(response.status_code, 409)
        result = response.json()["resultData"]
        self.assertEqual(result["reason"], "free_tournament_limit_reached")
        self.assertEqual(result["details"], {"planName": "Normal", "freeTournamentLimit": 2})

    @patch("api.controllers.organizer_tournament_controller.TournamentsService")
    def test_one_day_and_sixteen_days_are_a_422_of_the_schema(self, mock_service_cls):
        """The service is not reached"""
        for days in ([_day(15)], [_day(n) for n in range(1, 17)], []):
            with self.subTest(days=len(days)):
                response = self.client.post(ROUTE, json={**PAYLOAD, "days": days})

                self.assertEqual(response.status_code, 422)

        mock_service_cls.assert_not_called()

    @patch("api.controllers.organizer_tournament_controller.TournamentsService")
    def test_a_body_with_the_dates_of_a_single_creation_and_no_days_is_refused(
        self, mock_service_cls
    ):
        """The old body does not fit the new route"""
        old = {k: v for k, v in PAYLOAD.items() if k != "days"}

        response = self.client.post(ROUTE, json={**old, **_day(15)})

        self.assertEqual(response.status_code, 422)
        mock_service_cls.assert_not_called()

    @patch("api.controllers.organizer_tournament_controller.TournamentsService")
    def test_a_name_of_248_characters_is_a_422(self, mock_service_cls):
        """The date takes the last eight"""
        response = self.client.post(ROUTE, json={**PAYLOAD, "name": "N" * 248})

        self.assertEqual(response.status_code, 422)
        mock_service_cls.assert_not_called()

    @patch("api.controllers.organizer_tournament_controller.TournamentsService")
    def test_the_route_of_a_single_tournament_is_not_shadowed(self, mock_service_cls):
        """/batch is a route of its own and does not read as a tournament id"""
        mock_service = service_mock(mock_service_cls, get_my_tournament=_tournament(15))

        response = self.client.get("/organizers/me/tournaments/15")

        self.assertEqual(response.status_code, 200)
        mock_service.get_my_tournament.assert_called_once()
