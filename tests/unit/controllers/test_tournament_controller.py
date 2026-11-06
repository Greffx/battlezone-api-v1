"""
@module: test_tournament_controller
"""

from datetime import datetime
from decimal import Decimal
from unittest.mock import patch

from api.schemas.tournament_request_schemas import DEFAULT_RADIUS_KM, MAX_RADIUS_KM
from application.domain.enums.card_format import CardFormat
from application.domain.enums.card_game import CardGame
from application.domain.enums.prize_kind import PrizeKind
from application.domain.enums.tournament_category import TournamentCategory
from application.domain.enums.tournament_status import TournamentStatus
from application.domain.enums.tournament_structure import TournamentStructure
from application.domain.models.address import Address
from application.domain.models.company import Company
from application.domain.models.tournament import Tournament
from application.domain.models.tournament_prize import TournamentPrize
from utils.exceptions.common_exceptions import NotFoundException

from tests.helpers import service_mock
from tests.unit.unit_support import ApiTestCase


def _tournament(**overrides) -> Tournament:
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
        card_format=CardFormat.YUGIOH_ADVANCED,
        rounds=5,
        top_cut=8,
        max_players=32,
        entry_fee=4000,
        requires_decklist=True,
        starts_at=datetime(2099, 10, 5, 14),
        ends_at=datetime(2099, 10, 5, 20),
        registration_closes_at=datetime(2099, 10, 3, 23, 59),
        status=TournamentStatus.OPEN,
        **overrides,
    )


class TestTournamentController(ApiTestCase):
    """Test class for the player side of tournaments"""

    @patch("api.controllers.tournament_controller.TournamentsService")
    def test_the_listing_and_the_detail_carry_the_card_format(self, mock_service_cls):
        """cardFormat is on the open listing and on one tournament, for the chip"""
        service_mock(
            mock_service_cls,
            list_open=[_tournament()],
            get_open=_tournament(),
        )

        listed = self.client.get("/tournaments")
        detail = self.client.get("/tournaments/30")

        self.assertEqual(listed.status_code, 200, listed.text)
        self.assertEqual(detail.status_code, 200, detail.text)
        self.assertEqual(detail.json()["cardFormat"], "yugioh_advanced")
        self.assertEqual([item["cardFormat"] for item in listed.json()], ["yugioh_advanced"])

    @patch("api.controllers.tournament_controller.TournamentsService")
    def test_the_players_do_not_read_whether_the_card_format_is_locked(self, mock_service_cls):
        """cardFormatLocked is for the organizer: neither the listing nor the detail has it"""
        service_mock(
            mock_service_cls,
            list_open=[_tournament(decklist_sent=True)],
            get_open=_tournament(decklist_sent=True),
        )

        listed = self.client.get("/tournaments").json()[0]
        detail = self.client.get("/tournaments/30").json()

        self.assertNotIn("cardFormatLocked", listed)
        self.assertNotIn("cardFormatLocked", detail)

    @patch("api.controllers.tournament_controller.TournamentsService")
    def test_get_open_tournaments_is_public(self, mock_service_cls):
        """GET /tournaments answers without a token and with the store nested"""
        service_mock(mock_service_cls, list_open=[_tournament()])

        response = self.client.get("/tournaments")

        self.assertEqual(response.status_code, 200)
        body = response.json()[0]
        self.assertEqual(body["store"]["name"], "Loja Ferro")
        self.assertEqual(body["store"]["address"]["city"], "Porto Alegre")
        self.assertEqual(body["entryFee"], 4000)
        # Players have to know about the decklist before they sign up.
        self.assertTrue(body["requiresDecklist"])

    @patch("api.controllers.tournament_controller.TournamentsService")
    def test_get_open_tournaments_carries_the_store_id(self, mock_service_cls):
        """The nested store carries its id, which addresses its picture

        A tournament with no art of its own falls back to the picture of the
        store hosting it, and that route is addressed by company. Without the
        id the screen has nothing to ask for.
        """
        service_mock(mock_service_cls, list_open=[_tournament()])

        body = self.client.get("/tournaments").json()[0]

        self.assertEqual(body["store"]["id"], 10)

    @patch("api.controllers.tournament_controller.TournamentsService")
    def test_get_open_tournaments_hides_internal_fields(self, mock_service_cls):
        """Players never receive the status, the company id or the cnpj"""
        service_mock(mock_service_cls, list_open=[_tournament()])

        body = self.client.get("/tournaments").json()[0]

        self.assertNotIn("status", body)
        self.assertNotIn("companyId", body)
        self.assertNotIn("cnpj", body["store"])

    @patch("api.controllers.tournament_controller.TournamentsService")
    def test_get_open_tournaments_forwards_filters(self, mock_service_cls):
        """Query filters reach the service already typed"""
        mock_service = service_mock(mock_service_cls, list_open=[])

        self.client.get("/tournaments?game=magic&city=Porto%20Alegre&page=2&pageSize=10")

        mock_service.list_open.assert_called_once_with(
            game=CardGame.MAGIC,
            city="Porto Alegre",
            latitude=None,
            longitude=None,
            radius_km=None,
            page=2,
            page_size=10,
        )

    def test_get_open_tournaments_rejects_unknown_game(self):
        """A game outside the enum never reaches the service"""
        response = self.client.get("/tournaments?game=duelmasters")

        self.assertEqual(response.status_code, 422)

    @patch("api.controllers.tournament_controller.TournamentsService")
    def test_get_open_tournaments_without_a_position_asks_for_no_radius(
        self, mock_service_cls
    ):
        """Nothing to measure from means nothing to cut, so the radius stays out"""
        mock_service = service_mock(mock_service_cls, list_open=[])

        self.client.get("/tournaments")

        kwargs = mock_service.list_open.call_args.kwargs
        self.assertIsNone(kwargs["latitude"])
        self.assertIsNone(kwargs["longitude"])
        self.assertIsNone(kwargs["radius_km"])

    @patch("api.controllers.tournament_controller.TournamentsService")
    def test_get_open_tournaments_forwards_the_position(self, mock_service_cls):
        """The position and the radius reach the service as numbers"""
        mock_service = service_mock(mock_service_cls, list_open=[])

        self.client.get("/tournaments?latitude=-30.0165&longitude=-51.1106&radiusKm=10")

        kwargs = mock_service.list_open.call_args.kwargs
        self.assertEqual(kwargs["latitude"], -30.0165)
        self.assertEqual(kwargs["longitude"], -51.1106)
        self.assertEqual(kwargs["radius_km"], 10)

    @patch("api.controllers.tournament_controller.TournamentsService")
    def test_get_open_tournaments_defaults_the_radius(self, mock_service_cls):
        """A player who only shares a position gets the default radius"""
        mock_service = service_mock(mock_service_cls, list_open=[])

        self.client.get("/tournaments?latitude=-30.0165&longitude=-51.1106")

        self.assertEqual(
            mock_service.list_open.call_args.kwargs["radius_km"], DEFAULT_RADIUS_KM
        )

    def test_get_open_tournaments_rejects_half_a_position(self):
        """One coordinate without the other is a client bug, not a plain listing"""
        for query in ("latitude=-30.0165", "longitude=-51.1106"):
            with self.subTest(query=query):
                response = self.client.get(f"/tournaments?{query}")

                self.assertEqual(response.status_code, 422)

    def test_get_open_tournaments_rejects_coordinates_off_the_globe(self):
        """A latitude or a longitude outside its range never reaches the query"""
        for query in (
            "latitude=91&longitude=-51.1106",
            "latitude=-91&longitude=-51.1106",
            "latitude=-30.0165&longitude=181",
            "latitude=-30.0165&longitude=-181",
        ):
            with self.subTest(query=query):
                response = self.client.get(f"/tournaments?{query}")

                self.assertEqual(response.status_code, 422)

    def test_get_open_tournaments_rejects_a_radius_above_the_ceiling(self):
        """Asking for the whole planet is refused instead of served"""
        response = self.client.get(
            f"/tournaments?latitude=-30.0165&longitude=-51.1106"
            f"&radiusKm={MAX_RADIUS_KM + 1}"
        )

        self.assertEqual(response.status_code, 422)

    @patch("api.controllers.tournament_controller.TournamentsService")
    def test_get_open_tournaments_rounds_the_distance(self, mock_service_cls):
        """The screen shows 1.6 km, not the sixteen digits the query measured"""
        service_mock(mock_service_cls, list_open=[_tournament(distance_km=1.5657537966966995)])

        body = self.client.get(
            "/tournaments?latitude=-30.0165&longitude=-51.1106"
        ).json()[0]

        self.assertEqual(body["distanceKm"], 1.6)

    @patch("api.controllers.tournament_controller.TournamentsService")
    def test_get_open_tournaments_has_no_distance_without_a_position(
        self, mock_service_cls
    ):
        """Without a position the field is there and empty, never a guessed zero"""
        service_mock(mock_service_cls, list_open=[_tournament()])

        body = self.client.get("/tournaments").json()[0]

        self.assertIsNone(body["distanceKm"])

    @patch("api.controllers.tournament_controller.TournamentsService")
    def test_get_open_tournaments_keeps_a_store_with_no_coordinates(
        self, mock_service_cls
    ):
        """A store the geocoder never located is listed with an empty distance"""
        service_mock(mock_service_cls, list_open=[_tournament(distance_km=None)])

        body = self.client.get(
            "/tournaments?latitude=-30.0165&longitude=-51.1106"
        ).json()

        self.assertEqual(len(body), 1)
        self.assertIsNone(body[0]["distanceKm"])

    @patch("api.controllers.tournament_controller.TournamentsService")
    def test_get_open_tournaments_never_exposes_the_store_coordinates(
        self, mock_service_cls
    ):
        """Players are told how far the store is, never where it is"""
        located = _tournament(distance_km=1.57)
        located.company.address.latitude = Decimal("-30.0165494")
        located.company.address.longitude = Decimal("-51.1106630")
        service_mock(mock_service_cls, list_open=[located])

        body = self.client.get(
            "/tournaments?latitude=-30.0165&longitude=-51.1106"
        ).json()[0]

        self.assertNotIn("latitude", body["store"]["address"])
        self.assertNotIn("longitude", body["store"]["address"])

    @patch("api.controllers.tournament_controller.TournamentsService")
    def test_get_open_tournament_success(self, mock_service_cls):
        """GET /tournaments/{id} answers the open tournament"""
        mock_service = service_mock(mock_service_cls, get_open=_tournament())

        response = self.client.get("/tournaments/30")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["id"], 30)
        mock_service.get_open.assert_called_once_with(tournament_id=30)

    @patch("api.controllers.tournament_controller.TournamentsService")
    def test_get_open_tournament_answers_the_cashback(self, mock_service_cls):
        """Players decide on the fee and what comes back, so the detail shows both"""
        service_mock(mock_service_cls, get_open=_tournament(cashback=1000))

        response = self.client.get("/tournaments/30")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["entryFee"], 4000)
        self.assertEqual(response.json()["cashback"], 1000)

    @patch("api.controllers.tournament_controller.TournamentsService")
    def test_get_open_tournament_answers_the_service_fee(self, mock_service_cls):
        """The detail carries the 7% on top and the total the player pays"""
        service_mock(mock_service_cls, get_open=_tournament())

        body = self.client.get("/tournaments/30").json()

        self.assertEqual(body["entryFee"], 4000)
        self.assertEqual(body["serviceFee"], 280)
        self.assertEqual(body["totalDue"], 4280)

    @patch("api.controllers.tournament_controller.TournamentsService")
    def test_get_open_tournaments_answer_the_service_fee(self, mock_service_cls):
        """The listing carries it too, rounded half up like the detail"""
        service_mock(
            mock_service_cls,
            list_open=[_tournament().model_copy(update={"entry_fee": 150})],
        )

        body = self.client.get("/tournaments").json()[0]

        self.assertEqual(body["serviceFee"], 11)
        self.assertEqual(body["totalDue"], 161)

    @patch("api.controllers.tournament_controller.TournamentsService")
    def test_a_free_tournament_answers_no_service_fee(self, mock_service_cls):
        """No entry fee, no fee on top: both read zero, never null"""
        service_mock(
            mock_service_cls,
            get_open=_tournament().model_copy(update={"entry_fee": 0}),
        )

        body = self.client.get("/tournaments/30").json()

        self.assertEqual(body["serviceFee"], 0)
        self.assertEqual(body["totalDue"], 0)

    @patch("api.controllers.tournament_controller.TournamentsService")
    def test_get_open_tournaments_answer_the_cashback(self, mock_service_cls):
        """The listing carries it too: it is part of comparing two nights out"""
        service_mock(mock_service_cls, list_open=[_tournament(cashback=1000)])

        response = self.client.get("/tournaments")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()[0]["cashback"], 1000)

    @patch("api.controllers.tournament_controller.TournamentsService")
    def test_a_tournament_with_no_cashback_answers_zero(self, mock_service_cls):
        """Nothing back is zero and never null, so the screen needs no fallback"""
        service_mock(mock_service_cls, get_open=_tournament())

        response = self.client.get("/tournaments/30")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["cashback"], 0)

    @patch("api.controllers.tournament_controller.TournamentsService")
    def test_get_open_tournament_answers_the_prizes(self, mock_service_cls):
        """The detail is where players read what the top five take home"""
        service_mock(
            mock_service_cls,
            get_open=_tournament(
                prizes=[
                    TournamentPrize(placement=1, kind=PrizeKind.MONEY, amount_cents=50000),
                    TournamentPrize(
                        placement=2,
                        kind=PrizeKind.PRODUCT,
                        description="Booster box de Phantom Nightmare",
                    ),
                ]
            ),
        )

        body = self.client.get("/tournaments/30").json()

        self.assertEqual(
            body["prizes"],
            [
                {"placement": 1, "kind": "money", "amountCents": 50000, "description": None},
                {
                    "placement": 2,
                    "kind": "product",
                    "amountCents": None,
                    "description": "Booster box de Phantom Nightmare",
                },
            ],
        )

    @patch("api.controllers.tournament_controller.TournamentsService")
    def test_get_open_tournaments_leaves_the_prizes_out(self, mock_service_cls):
        """The listing does not load them, so the card never promises one"""
        service_mock(mock_service_cls, list_open=[_tournament()])

        body = self.client.get("/tournaments").json()

        self.assertEqual(body[0]["prizes"], [])

    @patch("api.controllers.tournament_controller.TournamentsService")
    def test_get_open_tournament_not_open(self, mock_service_cls):
        """A draft or cancelled tournament answers 404 to players"""
        service_mock(mock_service_cls, get_open=NotFoundException("Tournament not found."))

        response = self.client.get("/tournaments/30")

        self.assertEqual(response.status_code, 404)


class TestPublicRankingPoints(ApiTestCase):
    """What the detail tells a player about playing for the ranking"""

    @patch("api.controllers.tournament_controller.TournamentsService")
    def test_the_detail_answers_the_points_of_each_placement(self, mock_service_cls):
        """A cup doubles the base, and the screen shows it before signing up.

        One row says both economies, because that is what the screen draws: a
        cup weighs 2.0, so turning up is worth 20 and first place adds the
        flat bonus of 25 on top of it.
        """
        service_mock(mock_service_cls, get_open=_tournament())

        response = self.client.get("/tournaments/30")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json()["rankingPoints"],
            [
                {"placement": 1, "points": 200, "coins": 45},
                {"placement": 2, "points": 140, "coins": 35},
                {"placement": 3, "points": 100, "coins": 30},
                {"placement": 4, "points": 70, "coins": 25},
                {"placement": 5, "points": 50, "coins": 23},
            ],
        )

    @patch("api.controllers.tournament_controller.TournamentsService")
    def test_the_detail_answers_the_participation_coins(self, mock_service_cls):
        """Without it the table would read as nothing to a sixth place.

        The rows stop at the fifth, so this is the only field that tells the
        rest of the field what playing is worth to them.
        """
        service_mock(mock_service_cls, get_open=_tournament())

        response = self.client.get("/tournaments/30")

        self.assertEqual(response.json()["participationCoins"], 20)

    @patch("api.controllers.tournament_controller.TournamentsService")
    def test_the_participation_coins_follow_the_category(self, mock_service_cls):
        """A regional is worth six casual nights for merely turning up"""
        service_mock(
            mock_service_cls,
            get_open=_tournament().model_copy(update={"category": TournamentCategory.REGIONAL}),
        )

        response = self.client.get("/tournaments/30")

        self.assertEqual(response.json()["participationCoins"], 30)

    @patch("api.controllers.tournament_controller.TournamentsService")
    def test_the_awards_come_with_the_floor_that_qualifies_them(self, mock_service_cls):
        """Neither points nor coins are paid below the floor of the category.

        The screen has to show both numbers together, or the table promises a
        payment a four-player cup will never make.
        """
        service_mock(mock_service_cls, get_open=_tournament())

        response = self.client.get("/tournaments/30")

        self.assertEqual(response.json()["minPlayersToScore"], 5)

    @patch("api.controllers.tournament_controller.TournamentsService")
    def test_the_points_follow_the_category(self, mock_service_cls):
        """The same places are worth more in a regional than in a cup"""
        # The builder of this module fixes the category, and here it is the
        # whole point of the test, so the copy is what changes it.
        service_mock(
            mock_service_cls,
            get_open=_tournament().model_copy(
                update={"category": TournamentCategory.REGIONAL}
            ),
        )

        response = self.client.get("/tournaments/30")

        self.assertEqual(
            [entry["points"] for entry in response.json()["rankingPoints"]],
            [300, 210, 150, 105, 75],
        )

    @patch("api.controllers.tournament_controller.TournamentsService")
    def test_the_points_are_derived_and_not_stored(self, mock_service_cls):
        """Nothing about them is read from the database, so the listing has them too"""
        service_mock(
            mock_service_cls,
            list_open=[_tournament().model_copy(update={"category": TournamentCategory.CASUAL})],
        )

        response = self.client.get("/tournaments")

        self.assertEqual(
            [entry["points"] for entry in response.json()[0]["rankingPoints"]],
            [50, 35, 25, 18, 13],
        )
        self.assertEqual(
            [entry["coins"] for entry in response.json()[0]["rankingPoints"]],
            [30, 20, 15, 10, 8],
        )
        self.assertEqual(response.json()[0]["participationCoins"], 5)
