"""
@module: test_player_controller
"""

from datetime import date, datetime, timedelta
from typing import Optional
from unittest.mock import patch

from api.validation.user_auth import get_current_user
from application.domain.enums.card_format import CardFormat
from application.domain.enums.card_game import CardGame
from application.domain.enums.refund_status import RefundStatus
from application.domain.enums.registration_status import RegistrationStatus
from application.domain.enums.store_credit_reason import StoreCreditReason
from application.domain.enums.tournament_category import TournamentCategory
from application.domain.enums.tournament_status import TournamentStatus
from application.domain.enums.tournament_structure import TournamentStructure
from application.domain.models.achievement import Achievement
from application.domain.models.address import Address
from application.domain.models.company import Company
from application.domain.models.decklist import DecklistSummary
from application.domain.models.player import Player
from application.domain.models.player_profile import (
    PlayerGamePosition,
    PlayerMonthEntry,
    PlayerMonthlyRanking,
    PlayerPointsEntry,
    PlayerProfile,
    PlayerSearchResult,
)
from application.domain.models.player_registration import (
    PlayerRegistration,
    TournamentSummary,
)
from application.domain.models.ranking_entry import PlayerStanding, RankingEntry
from application.domain.models.registered_tournament import (
    RegisteredTournament,
    TournamentStanding,
)
from application.domain.models.registration import Registration
from application.domain.models.store_credit import StoreCreditBalance, StoreCreditEntry
from application.domain.models.tournament import Tournament
from application.domain.models.user import User
from main import app
from utils.datetime_utils import now
from utils.exceptions.common_exceptions import ForbiddenException, NotFoundException

from tests.helpers import service_mock
from tests.unit.unit_support import ApiTestCase

LOGGED_USER = User(
    id=1,
    name="Gilson",
    email="gilson@email.com",
    phone="555199999999",
    status=True,
)


def _player_registration(
    tournament: Optional[dict] = None, **overrides
) -> PlayerRegistration:
    """Build the registration the service is expected to answer with."""
    data = {
        "id": 50,
        "player": Player(
            id=40,
            user_id=1,
            name="Gilson",
            email="gilson@email.com",
            # A balance the player built up over many tournaments. It rides
            # along on the domain registration and must not reach the payload.
            coins=1234,
        ),
        "tournament_id": 30,
        "status": RegistrationStatus.CONFIRMED,
        "registered_at": datetime(2099, 9, 1, 10),
    }
    data.update(overrides)

    summary = {
        "id": data["tournament_id"],
        "name": "Cup do Bairro",
        "game": CardGame.YUGIOH,
            "card_format": CardFormat.YUGIOH_ADVANCED,
        "category": TournamentCategory.CUP,
        "entry_fee": 4000,
        "starts_at": datetime(2099, 10, 5, 14),
        "ends_at": datetime(2099, 10, 5, 20),
        "registration_closes_at": datetime(2099, 10, 4, 20),
        "status": TournamentStatus.OPEN,
        "store_name": "Loja Ferro",
        "store_city": "Porto Alegre",
        "store_state": "RS",
    }
    summary.update(tournament or {})

    return PlayerRegistration(
        registration=Registration(**data),
        tournament=TournamentSummary(**summary),
    )


class TestPlayerController(ApiTestCase):
    """Test class for what the logged-in player reads about themselves"""

    overrides = {get_current_user: lambda: LOGGED_USER}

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
        mock_service = service_mock(
            mock_service_cls,
            list_my_registrations=[_player_registration()],
        )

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
    def test_get_my_registrations_carries_what_the_tournament_paid(
        self, mock_service_cls
    ):
        """The history screen exists to show this: where the player finished
        and what that was worth. The data was already in the registration row
        and used to stop at the repository, leaving the player unable to read
        back their own result."""
        service_mock(
            mock_service_cls,
            list_my_registrations=[
                _player_registration(placement=2, points_awarded=120, coins_awarded=45)
            ],
        )

        response = self.client.get("/players/me/registrations")

        self.assertEqual(response.status_code, 200)
        item = response.json()["items"][0]
        self.assertEqual(item["placement"], 2)
        self.assertEqual(item["pointsAwarded"], 120)
        self.assertEqual(item["coinsAwarded"], 45)

    @patch("api.controllers.player_controller.RegistrationsService")
    def test_get_my_registrations_of_a_tournament_with_no_result_yet(
        self, mock_service_cls
    ):
        """A tournament nobody has closed has no result, and the row still has
        to be in the list: it is what the player signed up for. Dropping it,
        or inventing a placement for it, would both be wrong, so the three
        fields answer null and zero instead of going missing."""
        service_mock(mock_service_cls, list_my_registrations=[_player_registration()])

        response = self.client.get("/players/me/registrations")

        item = response.json()["items"][0]
        self.assertIsNone(item["placement"])
        self.assertEqual(item["pointsAwarded"], 0)
        self.assertEqual(item["coinsAwarded"], 0)

    @patch("api.controllers.player_controller.RegistrationsService")
    def test_get_my_registrations_of_a_turnout_below_the_floor(self, mock_service_cls):
        """Below the minimum turnout of its category a tournament pays neither
        points nor coins, so a player who really placed reads zeroes. It is a
        real state, not missing data, and the screen has to be able to print
        "3rd place, 0 points" instead of treating the row as unfinished."""
        service_mock(
            mock_service_cls,
            list_my_registrations=[
                _player_registration(placement=3, points_awarded=0, coins_awarded=0)
            ],
        )

        response = self.client.get("/players/me/registrations")

        item = response.json()["items"][0]
        self.assertEqual(item["placement"], 3)
        self.assertEqual(item["pointsAwarded"], 0)
        self.assertEqual(item["coinsAwarded"], 0)

    @patch("api.controllers.player_controller.RegistrationsService")
    def test_get_my_registrations_keeps_a_cancelled_one_with_nothing_earned(
        self, mock_service_cls
    ):
        """A cancelled registration stays in the history, because the player
        did sign up and the screen has to be able to say so. It earned
        nothing, and the payload must not dress it up as a result."""
        service_mock(
            mock_service_cls,
            list_my_registrations=[_player_registration(status=RegistrationStatus.CANCELLED)],
        )

        response = self.client.get("/players/me/registrations")

        items = response.json()["items"]
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["status"], "cancelled")
        self.assertIsNone(items[0]["placement"])
        self.assertEqual(items[0]["pointsAwarded"], 0)
        self.assertEqual(items[0]["coinsAwarded"], 0)

    @patch("api.controllers.player_controller.RegistrationsService")
    def test_get_my_registrations_publishes_the_effective_tournament_status(
        self, mock_service_cls
    ):
        """The embedded status is resolved the same way as everywhere else in
        the API, which is the whole reason the summary carries the stored
        column and the sign-up deadline. A tournament past its deadline still
        holds `open`, and publishing the column would make the screen offer
        sign-ups for a tournament that stopped taking them."""
        reference = now()
        service_mock(
            mock_service_cls,
            list_my_registrations=[
                _player_registration(
                    tournament={
                        "status": TournamentStatus.OPEN,
                        "registration_closes_at": reference - timedelta(days=2),
                        "starts_at": reference + timedelta(hours=1),
                        "ends_at": reference + timedelta(hours=7),
                    }
                )
            ],
        )

        response = self.client.get("/players/me/registrations")

        self.assertEqual(response.json()["items"][0]["tournament"]["status"], "closed")

    @patch("api.controllers.player_controller.RegistrationsService")
    def test_get_my_registrations_reads_in_progress_off_the_column(
        self, mock_service_cls
    ):
        """The tournament the player is sitting at says so because somebody
        started it. The clock used to decide, which meant the row read
        `in_progress` from the hour of the day alone — for a tournament the
        organizer may never have started, with half the field absent."""
        reference = now()
        service_mock(
            mock_service_cls,
            list_my_registrations=[
                _player_registration(
                    tournament={
                        "status": TournamentStatus.IN_PROGRESS,
                        "registration_closes_at": reference - timedelta(days=2),
                        "starts_at": reference - timedelta(hours=1),
                        "ends_at": reference + timedelta(hours=5),
                    }
                )
            ],
        )

        response = self.client.get("/players/me/registrations")

        self.assertEqual(
            response.json()["items"][0]["tournament"]["status"], "in_progress"
        )

    @patch("api.controllers.player_controller.RegistrationsService")
    def test_get_my_registrations_does_not_leak_the_coin_balance(self, mock_service_cls):
        """The balance a player accumulated was deliberately taken out of
        shared payloads: only its owner reads it, through /players/me. It
        still rides along on the domain registration, so this list is one
        serialization away from publishing it by accident."""
        service_mock(
            mock_service_cls,
            list_my_registrations=[_player_registration(coins_awarded=45)],
        )

        response = self.client.get("/players/me/registrations")

        item = response.json()["items"][0]
        self.assertNotIn("coins", item)
        self.assertNotIn("player", item)
        self.assertNotIn("1234", response.text)

    @patch("api.controllers.player_controller.RegistrationsService")
    def test_get_my_registrations_tournament_summary(self, mock_service_cls):
        """The tournament of a row carries exactly what the screen prints"""
        service_mock(mock_service_cls, list_my_registrations=[_player_registration()])

        response = self.client.get("/players/me/registrations")

        tournament = response.json()["items"][0]["tournament"]
        self.assertEqual(
            tournament,
            {
                "id": 30,
                "name": "Cup do Bairro",
                "game": "yugioh",
                "cardFormat": "yugioh_advanced",
                "category": "cup",
                "entryFee": 4000,
                # The payment screen reads these two instead of doing the sum.
                "serviceFee": 280,
                "totalDue": 4280,
                "requiresDecklist": False,
                "startsAt": "2099-10-05T14:00:00",
                "endsAt": "2099-10-05T20:00:00",
                "status": "open",
                "storeName": "Loja Ferro",
                "storeCity": "Porto Alegre",
            },
        )

    @patch("api.controllers.player_controller.RegistrationsService")
    def test_get_my_registrations_says_whether_a_decklist_is_asked(self, mock_service_cls):
        """The card needs it to know when the decklist deadline closes the
        sign-ups and the payment of the tournament"""
        service_mock(
            mock_service_cls,
            list_my_registrations=[
                _player_registration(tournament={"requires_decklist": True})
            ],
        )

        response = self.client.get("/players/me/registrations")

        self.assertIs(
            response.json()["items"][0]["tournament"]["requiresDecklist"], True
        )

    @patch("api.controllers.player_controller.RegistrationsService")
    def test_get_my_registrations_of_somebody_who_never_played(self, mock_service_cls):
        """A user with no registration reads an empty list, not a 404"""
        service_mock(mock_service_cls, list_my_registrations=[])

        response = self.client.get("/players/me/registrations")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"items": []})

    @patch("api.controllers.player_controller.RegistrationsService")
    def test_get_my_registrations_of_an_organizer(self, mock_service_cls):
        """An organizer account answers 403"""
        service_mock(
            mock_service_cls,
            list_my_registrations=ForbiddenException(
                "An organizer account has no player registrations."
            ),
        )

        response = self.client.get("/players/me/registrations")

        self.assertEqual(response.status_code, 403)
        self.assertIn("organizer", response.json()["resultData"]["description"])


class TestMyRegistrationsDecklist(ApiTestCase):
    """The decklist summary on each card of the list of my registrations"""

    overrides = {get_current_user: lambda: LOGGED_USER}

    @patch("api.controllers.player_controller.RegistrationsService")
    def test_a_saved_list_reaches_the_card(self, mock_service_cls):
        """cardCount, updatedAt and submittedAt, under `decklist`"""
        row = _player_registration()
        row.decklist = DecklistSummary(card_count=41, updated_at=datetime(2099, 9, 2, 10))
        service_mock(mock_service_cls, list_my_registrations=[row])

        item = self.client.get("/players/me/registrations").json()["items"][0]

        self.assertEqual(
            item["decklist"],
            {"cardCount": 41, "updatedAt": "2099-09-02T10:00:00", "submittedAt": None},
        )

    @patch("api.controllers.player_controller.RegistrationsService")
    def test_no_list_is_null(self, mock_service_cls):
        """A registration with no list says so with a null, not an empty object"""
        service_mock(mock_service_cls, list_my_registrations=[_player_registration()])

        item = self.client.get("/players/me/registrations").json()["items"][0]

        self.assertIsNone(item["decklist"])


class TestGetRanking(ApiTestCase):
    """The public ranking, and the filters that slice it"""

    @staticmethod
    def _entries() -> list:
        """One row the service is expected to answer with."""
        return [
            RankingEntry(position=1, player_id=2, name="Daniel", score=400, wins=2)
        ]

    @patch("api.controllers.player_controller.PlayersService")
    def test_the_ranking_needs_no_token(self, mock_service_cls):
        """A visitor deciding whether to play here reads it signed out.

        A ranking answered at all is also the proof that the route order
        holds: FastAPI matches in order, and a path parameter declared above
        /ranking or /me would answer both.
        """
        service_mock(mock_service_cls, list_ranking=self._entries())

        response = self.client.get("/players/ranking")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["items"][0]["playerId"], 2)

    @patch("api.controllers.player_controller.PlayersService")
    def test_the_ranking_never_answers_with_a_coin_balance(self, mock_service_cls):
        """The rule: a balance is personal, and this payload is public"""
        service_mock(mock_service_cls, list_ranking=self._entries())

        response = self.client.get("/players/ranking")

        row = response.json()["items"][0]
        self.assertNotIn("coins", row)
        # The row is otherwise whole, so this is a balance withheld and not
        # a ranking that failed to answer.
        self.assertEqual(row["score"], 400)
        self.assertEqual(row["wins"], 2)

    @patch("api.controllers.player_controller.PlayersService")
    def test_no_filter_asks_the_service_for_the_overall_ranking(self, mock_service_cls):
        """Nothing in the query string is the normal case"""
        mock_service = service_mock(mock_service_cls, list_ranking=[])

        self.client.get("/players/ranking")

        mock_service.list_ranking.assert_called_once_with(game=None, state=None)

    @patch("api.controllers.player_controller.PlayersService")
    def test_the_game_is_read_off_the_query_string(self, mock_service_cls):
        """"Who is best at Magic" is one parameter"""
        mock_service = service_mock(mock_service_cls, list_ranking=[])

        self.client.get("/players/ranking?game=magic")

        mock_service.list_ranking.assert_called_once_with(
            game=CardGame.MAGIC, state=None
        )

    @patch("api.controllers.player_controller.PlayersService")
    def test_the_state_is_read_off_the_query_string(self, mock_service_cls):
        """The UF of the store that hosted the tournament"""
        mock_service = service_mock(mock_service_cls, list_ranking=[])

        self.client.get("/players/ranking?state=RS")

        mock_service.list_ranking.assert_called_once_with(game=None, state="RS")

    @patch("api.controllers.player_controller.PlayersService")
    def test_a_lowercase_state_is_normalized(self, mock_service_cls):
        """"rs" means the same state as "RS", and the column holds one of them"""
        mock_service = service_mock(mock_service_cls, list_ranking=[])

        self.client.get("/players/ranking?state=rs")

        mock_service.list_ranking.assert_called_once_with(game=None, state="RS")

    @patch("api.controllers.player_controller.PlayersService")
    def test_both_filters_travel_together(self, mock_service_cls):
        """The best Magic player in RS is one request"""
        mock_service = service_mock(mock_service_cls, list_ranking=[])

        self.client.get("/players/ranking?game=magic&state=RS")

        mock_service.list_ranking.assert_called_once_with(
            game=CardGame.MAGIC, state="RS"
        )

    @patch("api.controllers.player_controller.PlayersService")
    def test_a_game_that_does_not_exist_is_a_422(self, mock_service_cls):
        """A typo must not come back as the overall ranking"""
        response = self.client.get("/players/ranking?game=xadrez")

        self.assertEqual(response.status_code, 422)
        mock_service_cls.assert_not_called()

    @patch("api.controllers.player_controller.PlayersService")
    def test_a_state_that_is_not_two_letters_is_a_422(self, mock_service_cls):
        """No UF is one letter, and none is a whole state name"""
        response = self.client.get("/players/ranking?state=RioGrande")

        self.assertEqual(response.status_code, 422)
        mock_service_cls.assert_not_called()

    @patch("api.controllers.player_controller.PlayersService")
    def test_an_empty_ranking_is_an_empty_envelope(self, mock_service_cls):
        """Nobody has scored in that game yet, which is not a 404"""
        service_mock(mock_service_cls, list_ranking=[])

        response = self.client.get("/players/ranking?game=lorcana")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"items": []})


class TestGetMyStanding(ApiTestCase):
    """What the logged-in player reads about themselves"""

    overrides = {get_current_user: lambda: LOGGED_USER}

    @patch("api.controllers.player_controller.PlayersService")
    def test_the_standing_carries_the_coin_balance(self, mock_service_cls):
        """The navbar reads the balance here, the one place it is published"""
        service_mock(
            mock_service_cls,
            get_standing=PlayerStanding(
                player_id=40, name="Gilson", score=200, wins=1, coins=65, position=3
            ),
        )

        response = self.client.get("/players/me")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["coins"], 65)
        self.assertEqual(response.json()["score"], 200)
        self.assertEqual(response.json()["position"], 3)

    @patch("api.controllers.player_controller.PlayersService")
    def test_a_player_who_never_earned_a_coin_reads_zero(self, mock_service_cls):
        """Zero is a balance; null would be one the screen had to guess at"""
        service_mock(mock_service_cls, get_standing=PlayerStanding(player_id=40, name="Gilson"))

        response = self.client.get("/players/me")

        self.assertEqual(response.json()["coins"], 0)
        self.assertIsNone(response.json()["position"])

    @patch("api.controllers.player_controller.PlayersService")
    def test_an_account_without_a_player_profile_is_a_404(self, mock_service_cls):
        """An organizer, and anyone who never signed up, has no profile"""
        service_mock(mock_service_cls, get_standing=NotFoundException("Player profile not found."))

        response = self.client.get("/players/me")

        self.assertEqual(response.status_code, 404)

    @patch("api.controllers.player_controller.PlayersService")
    def test_the_standing_requires_a_token(self, mock_service_cls):
        """It is the standing of whoever is logged in"""
        app.dependency_overrides.clear()

        response = self.client.get("/players/me")

        self.assertEqual(response.status_code, 401)
        mock_service_cls.assert_not_called()


class TestGetPlayerProfile(ApiTestCase):
    """The public profile a visitor opens from the ranking"""

    @staticmethod
    def _profile(**overrides) -> PlayerProfile:
        """Build the profile the service is expected to answer with."""
        data = {
            "player_id": 2,
            "name": "Daniel Zieppe",
            "score": 800,
            "wins": 4,
            "position": 1,
            "positions": [
                PlayerGamePosition(game=None, position=1),
                PlayerGamePosition(game=CardGame.MAGIC, position=1),
            ],
            "tournaments_played": 4,
            "podiums": 3,
            "points_over_time": [
                PlayerPointsEntry(date=date(2026, 10, 18), points=200, total=200),
                PlayerPointsEntry(date=date(2026, 10, 20), points=120, total=320),
            ],
            "achievements": [
                Achievement(
                    id=4,
                    player_id=2,
                    name="Primeira vitoria",
                    description="Ganhou o primeiro torneio",
                    acquired_at=datetime(2026, 10, 3, 15),
                )
            ],
            "history": [
                _player_registration(
                    tournament_id=307,
                    placement=1,
                    points_awarded=200,
                    coins_awarded=45,
                    tournament={
                        "id": 307,
                        "name": "Copa Battlezone de Outubro",
                        "game": CardGame.MAGIC,
                        "card_format": CardFormat.MAGIC_STANDARD,
                        "starts_at": datetime(2026, 10, 30, 8, 43),
                        "ends_at": datetime(2026, 10, 30, 14, 43),
                        "registration_closes_at": datetime(2026, 10, 29, 20),
                        "status": TournamentStatus.FINISHED,
                        "store_name": "teste",
                        "store_city": "Porto Alegre",
                        "store_state": "RS",
                    },
                )
            ],
        }
        data.update(overrides)

        return PlayerProfile(**data)

    @patch("api.controllers.player_controller.PlayersService")
    def test_the_profile_needs_no_token(self, mock_service_cls):
        """It is the page a visitor lands on from the public ranking, so
        demanding a login would make half the ranking unclickable for exactly
        the people the ranking is there to convince."""
        mock_service = service_mock(mock_service_cls, get_public_profile=self._profile())

        response = self.client.get("/players/2")

        self.assertEqual(response.status_code, 200, response.text)
        mock_service.get_public_profile.assert_called_once_with(2)

    @patch("api.controllers.player_controller.PlayersService")
    def test_the_profile_carries_the_history_with_the_result(self, mock_service_cls):
        """What the page is for: the tournaments somebody played, with where
        they finished and what it was worth. Without it the profile is a name
        and two numbers."""
        service_mock(mock_service_cls, get_public_profile=self._profile())

        response = self.client.get("/players/2")

        body = response.json()
        self.assertEqual(body["playerId"], 2)
        self.assertEqual(body["position"], 1)
        self.assertEqual(body["score"], 800)
        self.assertEqual(body["wins"], 4)
        self.assertEqual(
            body["history"],
            [
                {
                    "tournamentId": 307,
                    "name": "Copa Battlezone de Outubro",
                    "game": "magic",
                    "category": "cup",
                    "startsAt": "2026-10-30T08:43:00",
                    "storeName": "teste",
                    "storeCity": "Porto Alegre",
                    "state": "RS",
                    "placement": 1,
                    "pointsAwarded": 200,
                }
            ],
        )

    @patch("api.controllers.player_controller.PlayersService")
    def test_the_profile_prints_a_position_per_game(self, mock_service_cls):
        """The page says "Geral #1, Magic #1", so the payload carries one row
        per slice of the ranking with the game spelled as the rest of the API
        spells it. A null game is the overall table, not a missing value."""
        service_mock(mock_service_cls, get_public_profile=self._profile())

        response = self.client.get("/players/2")

        self.assertEqual(
            response.json()["positions"],
            [{"game": None, "position": 1}, {"game": "magic", "position": 1}],
        )

    @patch("api.controllers.player_controller.PlayersService")
    def test_the_profile_prints_the_counters_of_the_header(self, mock_service_cls):
        """Tournaments played and podiums are what the top of the page shows
        beside the score. There is no count of defeats next to them: the
        platform records where somebody finished a tournament, not who beat
        whom, so a loss is not a fact it holds."""
        service_mock(mock_service_cls, get_public_profile=self._profile())

        response = self.client.get("/players/2")

        body = response.json()
        self.assertEqual(body["tournamentsPlayed"], 4)
        self.assertEqual(body["podiums"], 3)
        self.assertNotIn("losses", body)
        self.assertNotIn("winRate", body)

    @patch("api.controllers.player_controller.PlayersService")
    def test_the_profile_prints_the_points_curve_with_its_running_total(
        self, mock_service_cls
    ):
        """The chart is drawn from this list, so each point needs the day, what
        that tournament paid and everything earned up to it. A date is a day
        and not an instant: the axis is afternoons at a store."""
        service_mock(mock_service_cls, get_public_profile=self._profile())

        response = self.client.get("/players/2")

        self.assertEqual(
            response.json()["pointsOverTime"],
            [
                {"date": "2026-10-18", "points": 200, "total": 200},
                {"date": "2026-10-20", "points": 120, "total": 320},
            ],
        )

    @patch("api.controllers.player_controller.PlayersService")
    def test_the_profile_prints_the_monthly_ranking_per_slice(self, mock_service_cls):
        """The chart of the profile reads `monthlyRanking.all` and one list per
        game under `monthlyRanking.games`, keyed by the game value that
        `positions` uses, each month as "YYYY-MM" with its points, total and
        place."""
        service_mock(
            mock_service_cls,
            get_public_profile=self._profile(
                monthly_ranking=PlayerMonthlyRanking(
                    all=[
                        PlayerMonthEntry(month="2026-09", points=200, total=200, position=3),
                        PlayerMonthEntry(month="2026-10", points=0, total=200, position=5),
                    ],
                    games={
                        CardGame.ONE_PIECE: [
                            PlayerMonthEntry(month="2026-10", points=70, total=70, position=1)
                        ]
                    },
                )
            ),
        )

        response = self.client.get("/players/2")

        self.assertEqual(
            response.json()["monthlyRanking"],
            {
                "all": [
                    {"month": "2026-09", "points": 200, "total": 200, "position": 3},
                    {"month": "2026-10", "points": 0, "total": 200, "position": 5},
                ],
                "games": {
                    "one_piece": [
                        {"month": "2026-10", "points": 70, "total": 70, "position": 1}
                    ]
                },
            },
        )

    @patch("api.controllers.player_controller.PlayersService")
    def test_the_profile_prints_the_badges_without_repeating_the_player(
        self, mock_service_cls
    ):
        """The insignias of the wireframe. The payload is already the profile
        of that player, so a player id on every badge would be noise, and the
        list is whatever the table holds — today, for everybody, nothing."""
        service_mock(mock_service_cls, get_public_profile=self._profile())

        response = self.client.get("/players/2")

        self.assertEqual(
            response.json()["achievements"],
            [
                {
                    "id": 4,
                    "name": "Primeira vitoria",
                    "description": "Ganhou o primeiro torneio",
                    "acquiredAt": "2026-10-03T15:00:00",
                }
            ],
        )

    @patch("api.controllers.player_controller.PlayersService")
    def test_the_profile_promises_no_city_it_cannot_name(self, mock_service_cls):
        """A player row points at an address and every one of them is null, so
        a city on the header would be an empty field on every profile. Where
        somebody plays is already readable from the stores in the history."""
        service_mock(mock_service_cls, get_public_profile=self._profile())

        response = self.client.get("/players/2")

        body = response.json()
        self.assertNotIn("city", body)
        self.assertNotIn("address", body)
        self.assertEqual(body["history"][0]["storeCity"], "Porto Alegre")

    @patch("api.controllers.player_controller.PlayersService")
    def test_the_profile_never_publishes_coins(self, mock_service_cls):
        """Coins were deliberately taken out of every shared payload: a
        balance is personal and only its owner reads it, through /players/me.
        The domain registration behind each history row still carries
        `coins_awarded`, so this is one careless mapper away from undoing it."""
        service_mock(mock_service_cls, get_public_profile=self._profile())

        response = self.client.get("/players/2")

        body = response.json()
        self.assertNotIn("coins", body)
        self.assertNotIn("coinsAwarded", body["history"][0])
        self.assertNotIn("coins", response.text)

    @patch("api.controllers.player_controller.PlayersService")
    def test_the_profile_never_publishes_contact_data(self, mock_service_cls):
        """The player row holds the e-mail and the phone copied from the
        account, and this payload is served to anyone. RankingEntry exists so
        a public answer never reuses Player, and the profile follows it."""
        service_mock(mock_service_cls, get_public_profile=self._profile())

        response = self.client.get("/players/2")

        body = response.json()
        self.assertNotIn("email", body)
        self.assertNotIn("phone", body)
        self.assertNotIn("gilson@email.com", response.text)

    @patch("api.controllers.player_controller.PlayersService")
    def test_a_player_who_never_played_answers_an_empty_history(
        self, mock_service_cls
    ):
        """An account that exists and never sat down is a real player with a
        real page. Answering 404 would read as "no such person"."""
        service_mock(
            mock_service_cls,
            get_public_profile=self._profile(
                history=[],
                position=None,
                positions=[],
                score=0,
                wins=0,
                tournaments_played=0,
                podiums=0,
                points_over_time=[],
                achievements=[],
            ),
        )

        response = self.client.get("/players/2")

        body = response.json()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(body["history"], [])
        self.assertIsNone(body["position"])
        self.assertEqual(body["positions"], [])
        self.assertEqual(body["tournamentsPlayed"], 0)
        self.assertEqual(body["podiums"], 0)
        self.assertEqual(body["pointsOverTime"], [])
        self.assertEqual(body["monthlyRanking"], {"all": [], "games": {}})
        self.assertEqual(body["achievements"], [])

    @patch("api.controllers.player_controller.PlayersService")
    def test_a_player_who_does_not_exist_is_a_404(self, mock_service_cls):
        """The id comes from the URL, so a visitor can type any number"""
        service_mock(mock_service_cls, get_public_profile=NotFoundException("Player not found."))

        response = self.client.get("/players/999")

        self.assertEqual(response.status_code, 404)


class TestSearchPlayers(ApiTestCase):
    """The magnifier in the navbar, which is how anybody reaches a profile"""

    @staticmethod
    def _hits() -> list:
        """One hit the service is expected to answer with."""
        return [
            PlayerSearchResult(
                player_id=2, name="Daniel Zieppe", score=800, position=1
            )
        ]

    @patch("api.controllers.player_controller.PlayersService")
    def test_the_search_needs_no_token(self, mock_service_cls):
        """It leads to a public profile from a public ranking. Behind a login
        a visitor could read the leaderboard and not look anybody up.

        That `search_by_name` is the method called is also what pins the route
        order: /players/{player_id} sits in the same prefix, and declared the
        other way round /players/search would be an id that does not parse and
        the box would answer 422 forever."""
        mock_service = service_mock(mock_service_cls, search_by_name=self._hits())

        response = self.client.get("/players/search?q=dan")

        self.assertEqual(response.status_code, 200, response.text)
        mock_service.search_by_name.assert_called_once_with("dan")

    @patch("api.controllers.player_controller.PlayersService")
    def test_a_hit_carries_what_the_result_row_needs(self, mock_service_cls):
        """A result row prints a name, a score and a place, and clicking it
        needs the id. Exactly that and nothing more is the contract."""
        service_mock(mock_service_cls, search_by_name=self._hits())

        response = self.client.get("/players/search?q=dan")

        self.assertEqual(
            response.json(),
            {
                "items": [
                    {
                        "playerId": 2,
                        "name": "Daniel Zieppe",
                        "position": 1,
                        "score": 800,
                    }
                ]
            },
        )

    @patch("api.controllers.player_controller.PlayersService")
    def test_a_player_who_never_scored_is_listed_with_no_position(
        self, mock_service_cls
    ):
        """They exist and they have a profile, so the box has to find them.
        A null position is the honest answer, the same one /players/me gives
        somebody on zero, and the row still clicks through."""
        service_mock(
            mock_service_cls,
            search_by_name=[PlayerSearchResult(player_id=9, name="Novato", score=0)],
        )

        response = self.client.get("/players/search?q=nov")

        self.assertEqual(response.status_code, 200)
        self.assertIsNone(response.json()["items"][0]["position"])
        self.assertEqual(response.json()["items"][0]["score"], 0)

    @patch("api.controllers.player_controller.PlayersService")
    def test_a_search_of_one_letter_is_refused(self, mock_service_cls):
        """One keystroke matches most of the platform, and with a capped
        answer that would be ten arbitrary people presented as results. The
        refusal is what tells the screen to wait for the second letter."""
        response = self.client.get("/players/search?q=d")

        self.assertEqual(response.status_code, 422, response.text)
        mock_service_cls.assert_not_called()

    @patch("api.controllers.player_controller.PlayersService")
    def test_a_search_of_nothing_but_spaces_is_refused(self, mock_service_cls):
        """Padding is stripped before the length is measured, or three spaces
        and a letter would pass for a two-character search and the minimum
        would mean nothing."""
        response = self.client.get("/players/search?q=%20%20%20a")

        self.assertEqual(response.status_code, 422, response.text)
        mock_service_cls.assert_not_called()

    @patch("api.controllers.player_controller.PlayersService")
    def test_a_search_without_the_term_is_refused(self, mock_service_cls):
        """There is no "everybody" answer: the box exists to narrow"""
        response = self.client.get("/players/search")

        self.assertEqual(response.status_code, 422, response.text)
        mock_service_cls.assert_not_called()

    @patch("api.controllers.player_controller.PlayersService")
    def test_the_term_reaches_the_service_stripped(self, mock_service_cls):
        """A name pasted from somewhere else arrives padded, and the spaces
        would be searched for literally inside the LIKE pattern."""
        mock_service = service_mock(mock_service_cls, search_by_name=[])

        self.client.get("/players/search?q=%20daniel%20")

        mock_service.search_by_name.assert_called_once_with("daniel")

    @patch("api.controllers.player_controller.PlayersService")
    def test_nobody_found_is_an_empty_list(self, mock_service_cls):
        """A name nobody has is an answer, and the dropdown prints "no
        results" from it instead of from an error."""
        service_mock(mock_service_cls, search_by_name=[])

        response = self.client.get("/players/search?q=zzz")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"items": []})


class TestGetMyCredits(ApiTestCase):
    """The wallet of the logged-in player, and the statement behind it"""

    overrides = {get_current_user: lambda: LOGGED_USER}

    @staticmethod
    def _balance(**overrides) -> StoreCreditBalance:
        """Build the balance the service is expected to answer with."""
        data = {
            "company": Company(
                id=10,
                organizer_id=7,
                name="Loja Ferro",
                cnpj="12345678000199",
                address=Address(
                    street="Av Ipiranga 100",
                    city="Porto Alegre",
                    state="RS",
                    zip_code="90160091",
                ),
            ),
            "balance_cents": 7500,
            "has_image": True,
        }
        data.update(overrides)
        return StoreCreditBalance(**data)

    @staticmethod
    def _entry(**overrides) -> StoreCreditEntry:
        """Build a movement the way the service answers it."""
        data = {
            "id": 500,
            "company_id": 10,
            "player_id": 40,
            "amount_cents": 1000,
            "reason": StoreCreditReason.TOURNAMENT_CASHBACK,
            "tournament_id": 30,
            "tournament_name": "Cup do Bairro",
            "created_at": datetime(2026, 3, 1, 19, 30),
            # Read by the query and deliberately not exposed to the player.
            "created_by": 1,
            "created_by_name": "Matheus",
        }
        data.update(overrides)
        return StoreCreditEntry(**data)

    def test_the_wallet_requires_a_token(self):
        """A balance is read by its owner alone"""
        app.dependency_overrides.clear()

        self.assertEqual(self.client.get("/players/me/credits").status_code, 401)

    @patch("api.controllers.player_controller.StoreCreditsService")
    def test_the_wallet_carries_the_store_the_address_and_the_picture(self, service_cls):
        """One request draws the screen: no second call per store"""
        service_mock(service_cls, list_my_balances=[self._balance()])

        response = self.client.get("/players/me/credits")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json(),
            [
                {
                    "companyId": 10,
                    "companyName": "Loja Ferro",
                    "balanceCents": 7500,
                    "address": {
                        "street": "Av Ipiranga 100",
                        "city": "Porto Alegre",
                        "state": "RS",
                        "zipCode": "90160091",
                    },
                    "hasImage": True,
                }
            ],
        )

    @patch("api.controllers.player_controller.StoreCreditsService")
    def test_a_player_with_credit_nowhere_gets_an_empty_wallet(self, service_cls):
        """An empty list is an answer, and the screen prints it.

        A wallet answered at all also pins the route order: /players/{player_id}
        sits in the same prefix and must not win.
        """
        service_mock(service_cls, list_my_balances=[])

        response = self.client.get("/players/me/credits")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), [])

    @patch("api.controllers.player_controller.StoreCreditsService")
    def test_an_account_with_no_player_profile_answers_404(self, service_cls):
        """An organizer holds no credit: only a player can"""
        service_mock(service_cls, list_my_balances=NotFoundException("Player profile not found."))

        self.assertEqual(self.client.get("/players/me/credits").status_code, 404)

    @patch("api.controllers.player_controller.StoreCreditsService")
    def test_the_statement_names_the_tournament_behind_a_movement(self, service_cls):
        """"Cashback do Cup do Bairro" instead of an amount with no story"""
        service_mock(service_cls, list_my_entries=[self._entry()])

        response = self.client.get("/players/me/credits/10/entries")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json(),
            [
                {
                    "id": 500,
                    "amountCents": 1000,
                    "reason": "tournament_cashback",
                    "note": None,
                    "createdAt": "2026-03-01T19:30:00",
                    "tournamentId": 30,
                    "tournamentName": "Cup do Bairro",
                }
            ],
        )

    @patch("api.controllers.player_controller.StoreCreditsService")
    def test_the_statement_never_names_who_keyed_a_movement_in(self, service_cls):
        """Whoever was behind the counter is somebody else's name"""
        service_mock(
            service_cls,
            list_my_entries=[
                self._entry(
                    reason=StoreCreditReason.REDEMPTION,
                    amount_cents=-2500,
                    note="Booster de Magic",
                    tournament_id=None,
                    tournament_name=None,
                )
            ],
        )

        payload = self.client.get("/players/me/credits/10/entries").json()[0]

        self.assertNotIn("createdByName", payload)
        self.assertNotIn("createdBy", payload)
        self.assertEqual(payload["amountCents"], -2500)

    @patch("api.controllers.player_controller.StoreCreditsService")
    def test_the_statement_is_read_for_the_store_in_the_path(self, service_cls):
        """The credit belongs to one store, so the id is part of the question"""
        service = service_mock(service_cls, list_my_entries=[])

        self.client.get("/players/me/credits/11/entries")

        self.assertEqual(
            service.list_my_entries.call_args.kwargs, {"company_id": 11}
        )


def _registered_tournament(
    status: TournamentStatus = TournamentStatus.FINISHED,
    standings: Optional[list] = None,
    registration_status: RegistrationStatus = RegistrationStatus.CHECKED_IN,
    **registration,
) -> RegisteredTournament:
    """Build what the service answers for a tournament the player signed up for."""
    return RegisteredTournament(
        tournament=Tournament(
            id=30,
            company=Company(
                id=10,
                organizer_id=7,
                name="Loja Ferro",
                cnpj="12345678000199",
                address=Address(
                    street="Av Ipiranga 100",
                    city="Porto Alegre",
                    state="RS",
                    zip_code="90160091",
                ),
            ),
            name="Cup do Bairro",
            game=CardGame.YUGIOH,
            category=TournamentCategory.CUP,
            structure=TournamentStructure.SWISS_TOP_CUT,
            card_format=CardFormat.YUGIOH_ADVANCED,
            max_players=32,
            entry_fee=4000,
            allows_waitlist=False,
            starts_at=datetime(2099, 10, 5, 14),
            ends_at=datetime(2099, 10, 5, 20),
            registration_closes_at=datetime(2099, 10, 3, 23, 59),
            status=status,
        ),
        registration=Registration(
            **{
                "id": 50,
                "player": Player(
                    id=40, user_id=1, name="Gilson", email="gilson@email.com", coins=1234
                ),
                "tournament_id": 30,
                "status": registration_status,
                "registered_at": datetime(2099, 9, 1, 10),
                **registration,
            }
        ),
        standings=standings or [],
    )


class TestMyRegisteredTournament(ApiTestCase):
    """The read-only view of a tournament the logged-in player signed up for"""

    overrides = {get_current_user: lambda: LOGGED_USER}
    path = "/players/me/registrations/30"

    @patch("api.controllers.player_controller.RegistrationsService")
    def test_it_requires_a_token(self, service_cls):
        """Without the Authorization header the route answers 401"""
        app.dependency_overrides.clear()

        response = self.client.get(self.path)

        self.assertEqual(response.status_code, 401)
        service_cls.assert_not_called()

    @patch("api.controllers.player_controller.RegistrationsService")
    def test_a_finished_tournament_brings_the_final_standings(self, service_cls):
        """The public tournament with its status, the own registration and the table"""
        service = service_mock(
            service_cls,
            get_my_tournament=_registered_tournament(
                standings=[
                    TournamentStanding(
                        placement=1, player_id=7, name="Camila Duarte", points_awarded=300
                    ),
                    TournamentStanding(
                        placement=2, player_id=40, name="Gilson", points_awarded=120
                    ),
                ],
                placement=2,
                points_awarded=120,
                coins_awarded=30,
            ),
        )

        response = self.client.get(self.path)

        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(set(body), {"tournament", "registration", "standings"})
        self.assertEqual(body["tournament"]["id"], 30)
        self.assertEqual(body["tournament"]["status"], "finished")
        self.assertEqual(body["tournament"]["store"]["name"], "Loja Ferro")
        self.assertEqual(
            body["registration"],
            {
                "status": "checked_in",
                "placement": 2,
                "pointsAwarded": 120,
                "coinsAwarded": 30,
                "refundStatus": None,
                "heldUntil": None,
                "paymentInProgress": False,
            },
        )
        self.assertEqual(
            body["standings"],
            [
                {"placement": 1, "playerId": 7, "name": "Camila Duarte", "pointsAwarded": 300},
                {"placement": 2, "playerId": 40, "name": "Gilson", "pointsAwarded": 120},
            ],
        )
        service.get_my_tournament.assert_called_once_with(LOGGED_USER, tournament_id=30)

    @patch("api.controllers.player_controller.RegistrationsService")
    def test_a_tournament_under_way_has_an_empty_table(self, service_cls):
        """No standings before the tournament finished"""
        service_mock(
            service_cls,
            get_my_tournament=_registered_tournament(status=TournamentStatus.IN_PROGRESS),
        )

        body = self.client.get(self.path).json()

        self.assertEqual(body["tournament"]["status"], "in_progress")
        self.assertEqual(body["standings"], [])
        self.assertIsNone(body["registration"]["placement"])

    @patch("api.controllers.player_controller.RegistrationsService")
    def test_the_status_is_the_effective_one(self, service_cls):
        """An open tournament whose sign-ups ended reads closed, as everywhere else"""
        registered = _registered_tournament(status=TournamentStatus.OPEN)
        registered.tournament.registration_closes_at = datetime(2000, 1, 1)
        service_mock(service_cls, get_my_tournament=registered)

        body = self.client.get(self.path).json()

        self.assertEqual(body["tournament"]["status"], "closed")

    @patch("api.controllers.player_controller.RegistrationsService")
    def test_it_carries_no_personal_data_and_no_balance(self, service_cls):
        """The coin balance and the contact data of the account stay out"""
        service_mock(
            service_cls,
            get_my_tournament=_registered_tournament(
                standings=[
                    TournamentStanding(
                        placement=1, player_id=40, name="Gilson", points_awarded=300
                    )
                ]
            ),
        )

        raw = self.client.get(self.path).text

        for private in ("1234", "gilson@email.com", "555199999999", "email", "phone"):
            self.assertNotIn(private, raw)

    @patch("api.controllers.player_controller.RegistrationsService")
    def test_the_registration_says_whether_the_payment_went_back(self, service_cls):
        """refunded, failed or null, read off the registration, and nothing else
        of the payment: no payment id, no reason, no reference"""
        for stored, shown in (
            (RefundStatus.REFUNDED, "refunded"),
            (RefundStatus.FAILED, "failed"),
            (None, None),
        ):
            with self.subTest(stored=stored):
                service_mock(
                    service_cls,
                    get_my_tournament=_registered_tournament(
                        status=TournamentStatus.CANCELLED,
                        payment_id="800000123",
                        payment_reference="ref-secret-42",
                        refund_status=stored,
                        refund_reason="tournament_cancelled",
                    ),
                )

                response = self.client.get(self.path)

                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.json()["registration"]["refundStatus"], shown)
                for private in ("800000123", "ref-secret-42", "paymentId", "refundReason",
                                "tournament_cancelled"):
                    self.assertNotIn(private, response.text)

    @patch("api.controllers.player_controller.RegistrationsService")
    def test_the_registration_carries_its_deadline_only_while_it_is_one(self, service_cls):
        """Awaiting payment shows heldUntil; the deadline a cancelled seat kept is null"""
        for registration_status, shown in (
            (RegistrationStatus.AWAITING_PAYMENT, "2099-10-01T12:00:00"),
            (RegistrationStatus.CANCELLED, None),
        ):
            with self.subTest(registration_status=registration_status):
                service_mock(
                    service_cls,
                    get_my_tournament=_registered_tournament(
                        status=TournamentStatus.OPEN,
                        registration_status=registration_status,
                        held_until=datetime(2099, 10, 1, 12),
                    ),
                )

                body = self.client.get(self.path).json()

                self.assertEqual(body["registration"]["heldUntil"], shown)

    @patch("api.controllers.player_controller.RegistrationsService")
    def test_the_registration_says_when_a_payment_is_in_progress(self, service_cls):
        """A Pix waiting reads true, a refused one false, in the key the screen reads"""
        for state, expected in (("pending", True), ("rejected", False)):
            with self.subTest(state=state):
                service_mock(
                    service_cls,
                    get_my_tournament=_registered_tournament(
                        status=TournamentStatus.OPEN,
                        registration_status=RegistrationStatus.AWAITING_PAYMENT,
                        held_until=datetime(2099, 10, 1, 12),
                        last_payment_status=state,
                    ),
                )

                body = self.client.get(self.path).json()

                self.assertIs(body["registration"]["paymentInProgress"], expected)

    @patch("api.controllers.player_controller.RegistrationsService")
    def test_a_line_without_a_name_comes_with_a_null_name(self, service_cls):
        """A player with no name does not take the table down: null, like the ranking"""
        service_mock(
            service_cls,
            get_my_tournament=_registered_tournament(
                standings=[
                    TournamentStanding(placement=1, player_id=7, name=None, points_awarded=300),
                    TournamentStanding(
                        placement=2, player_id=40, name="Gilson", points_awarded=120
                    ),
                ]
            ),
        )

        response = self.client.get(self.path)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            [line["name"] for line in response.json()["standings"]], [None, "Gilson"]
        )

    def test_the_route_documents_its_response(self):
        """The OpenAPI ties the route to MyTournamentResponse: the generated
        clients and /docs are built from it, and the JSON alone cannot tell"""
        documented = app.openapi()["paths"]["/players/me/registrations/{tournament_id}"]["get"]
        schema = documented["responses"]["200"]["content"]["application/json"]["schema"]

        self.assertEqual(schema["$ref"], "#/components/schemas/MyTournamentResponse")

    @patch("api.controllers.player_controller.RegistrationsService")
    def test_without_a_registration_it_is_not_found(self, service_cls):
        """Not signed up, no such tournament or a draft: 404"""
        service_mock(
            service_cls, get_my_tournament=NotFoundException("Registration not found.")
        )

        response = self.client.get(self.path)

        self.assertEqual(response.status_code, 404)

    @patch("api.controllers.player_controller.RegistrationsService")
    def test_an_organizer_is_refused(self, service_cls):
        """The same 403 the list of registrations gives"""
        service_mock(
            service_cls,
            get_my_tournament=ForbiddenException(
                "An organizer account has no player registrations."
            ),
        )

        response = self.client.get(self.path)

        self.assertEqual(response.status_code, 403)

    @patch("api.controllers.player_controller.RegistrationsService")
    def test_the_tournament_id_must_be_a_number(self, service_cls):
        """A path that is not an id answers 422 and reads nothing"""
        response = self.client.get("/players/me/registrations/abc")

        self.assertEqual(response.status_code, 422)
        service_cls.assert_not_called()
