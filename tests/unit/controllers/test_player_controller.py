"""
@module: test_player_controller
"""

from datetime import date, datetime, timedelta
from typing import Optional
from unittest import TestCase
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient

from api.validation.user_auth import get_current_user
from application.domain.enums.card_game import CardGame
from application.domain.enums.registration_status import RegistrationStatus
from application.domain.enums.store_credit_reason import StoreCreditReason
from application.domain.enums.tournament_category import TournamentCategory
from application.domain.enums.tournament_status import TournamentStatus
from application.domain.models.achievement import Achievement
from application.domain.models.address import Address
from application.domain.models.company import Company
from application.domain.models.player import Player
from application.domain.models.player_profile import (
    PlayerGamePosition,
    PlayerPointsEntry,
    PlayerProfile,
    PlayerSearchResult,
)
from application.domain.models.player_registration import (
    PlayerRegistration,
    TournamentSummary,
)
from application.domain.models.ranking_entry import PlayerStanding, RankingEntry
from application.domain.models.registration import Registration
from application.domain.models.store_credit import StoreCreditBalance, StoreCreditEntry
from application.domain.models.user import User
from main import app
from utils.datetime_utils import now
from utils.exceptions.common_exceptions import ForbiddenException, NotFoundException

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
    def test_get_my_registrations_carries_what_the_tournament_paid(
        self, mock_service_cls
    ):
        """The history screen exists to show this: where the player finished
        and what that was worth. The data was already in the registration row
        and used to stop at the repository, leaving the player unable to read
        back their own result."""
        mock_service = MagicMock()
        mock_service.list_my_registrations.return_value = [
            _player_registration(placement=2, points_awarded=120, coins_awarded=45)
        ]
        mock_service_cls.return_value = mock_service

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
        mock_service = MagicMock()
        mock_service.list_my_registrations.return_value = [_player_registration()]
        mock_service_cls.return_value = mock_service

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
        mock_service = MagicMock()
        mock_service.list_my_registrations.return_value = [
            _player_registration(placement=3, points_awarded=0, coins_awarded=0)
        ]
        mock_service_cls.return_value = mock_service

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
        mock_service = MagicMock()
        mock_service.list_my_registrations.return_value = [
            _player_registration(status=RegistrationStatus.CANCELLED)
        ]
        mock_service_cls.return_value = mock_service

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
        mock_service = MagicMock()
        mock_service.list_my_registrations.return_value = [
            _player_registration(
                tournament={
                    "status": TournamentStatus.OPEN,
                    "registration_closes_at": reference - timedelta(days=2),
                    "starts_at": reference + timedelta(hours=1),
                    "ends_at": reference + timedelta(hours=7),
                }
            )
        ]
        mock_service_cls.return_value = mock_service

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
        mock_service = MagicMock()
        mock_service.list_my_registrations.return_value = [
            _player_registration(
                tournament={
                    "status": TournamentStatus.IN_PROGRESS,
                    "registration_closes_at": reference - timedelta(days=2),
                    "starts_at": reference - timedelta(hours=1),
                    "ends_at": reference + timedelta(hours=5),
                }
            )
        ]
        mock_service_cls.return_value = mock_service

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
        mock_service = MagicMock()
        mock_service.list_my_registrations.return_value = [
            _player_registration(coins_awarded=45)
        ]
        mock_service_cls.return_value = mock_service

        response = self.client.get("/players/me/registrations")

        item = response.json()["items"][0]
        self.assertNotIn("coins", item)
        self.assertNotIn("player", item)
        self.assertNotIn("1234", response.text)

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
                "status": "open",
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


class TestGetRanking(TestCase):
    """The public ranking, and the filters that slice it"""

    def setUp(self):
        self.client = TestClient(app)

    def tearDown(self):
        app.dependency_overrides.clear()

    @staticmethod
    def _entries() -> list:
        """One row the service is expected to answer with."""
        return [
            RankingEntry(position=1, player_id=2, name="Daniel", score=400, wins=2)
        ]

    @patch("api.controllers.player_controller.PlayersService")
    def test_the_ranking_needs_no_token(self, mock_service_cls):
        """A visitor deciding whether to play here reads it signed out"""
        mock_service = MagicMock()
        mock_service.list_ranking.return_value = self._entries()
        mock_service_cls.return_value = mock_service

        response = self.client.get("/players/ranking")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["items"][0]["playerId"], 2)

    @patch("api.controllers.player_controller.PlayersService")
    def test_the_ranking_never_answers_with_a_coin_balance(self, mock_service_cls):
        """The rule: a balance is personal, and this payload is public"""
        mock_service = MagicMock()
        mock_service.list_ranking.return_value = self._entries()
        mock_service_cls.return_value = mock_service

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
        mock_service = MagicMock()
        mock_service.list_ranking.return_value = []
        mock_service_cls.return_value = mock_service

        self.client.get("/players/ranking")

        mock_service.list_ranking.assert_called_once_with(game=None, state=None)

    @patch("api.controllers.player_controller.PlayersService")
    def test_the_game_is_read_off_the_query_string(self, mock_service_cls):
        """"Who is best at Magic" is one parameter"""
        mock_service = MagicMock()
        mock_service.list_ranking.return_value = []
        mock_service_cls.return_value = mock_service

        self.client.get("/players/ranking?game=magic")

        mock_service.list_ranking.assert_called_once_with(
            game=CardGame.MAGIC, state=None
        )

    @patch("api.controllers.player_controller.PlayersService")
    def test_the_state_is_read_off_the_query_string(self, mock_service_cls):
        """The UF of the store that hosted the tournament"""
        mock_service = MagicMock()
        mock_service.list_ranking.return_value = []
        mock_service_cls.return_value = mock_service

        self.client.get("/players/ranking?state=RS")

        mock_service.list_ranking.assert_called_once_with(game=None, state="RS")

    @patch("api.controllers.player_controller.PlayersService")
    def test_a_lowercase_state_is_normalized(self, mock_service_cls):
        """"rs" means the same state as "RS", and the column holds one of them"""
        mock_service = MagicMock()
        mock_service.list_ranking.return_value = []
        mock_service_cls.return_value = mock_service

        self.client.get("/players/ranking?state=rs")

        mock_service.list_ranking.assert_called_once_with(game=None, state="RS")

    @patch("api.controllers.player_controller.PlayersService")
    def test_both_filters_travel_together(self, mock_service_cls):
        """The best Magic player in RS is one request"""
        mock_service = MagicMock()
        mock_service.list_ranking.return_value = []
        mock_service_cls.return_value = mock_service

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
        mock_service = MagicMock()
        mock_service.list_ranking.return_value = []
        mock_service_cls.return_value = mock_service

        response = self.client.get("/players/ranking?game=lorcana")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"items": []})


class TestGetMyStanding(TestCase):
    """What the logged-in player reads about themselves"""

    def setUp(self):
        self.client = TestClient(app)
        app.dependency_overrides[get_current_user] = lambda: LOGGED_USER

    def tearDown(self):
        app.dependency_overrides.clear()

    @patch("api.controllers.player_controller.PlayersService")
    def test_the_standing_carries_the_coin_balance(self, mock_service_cls):
        """The navbar reads the balance here, the one place it is published"""
        mock_service = MagicMock()
        mock_service.get_standing.return_value = PlayerStanding(
            player_id=40, name="Gilson", score=200, wins=1, coins=65, position=3
        )
        mock_service_cls.return_value = mock_service

        response = self.client.get("/players/me")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["coins"], 65)
        self.assertEqual(response.json()["score"], 200)
        self.assertEqual(response.json()["position"], 3)

    @patch("api.controllers.player_controller.PlayersService")
    def test_a_player_who_never_earned_a_coin_reads_zero(self, mock_service_cls):
        """Zero is a balance; null would be one the screen had to guess at"""
        mock_service = MagicMock()
        mock_service.get_standing.return_value = PlayerStanding(
            player_id=40, name="Gilson"
        )
        mock_service_cls.return_value = mock_service

        response = self.client.get("/players/me")

        self.assertEqual(response.json()["coins"], 0)
        self.assertIsNone(response.json()["position"])

    @patch("api.controllers.player_controller.PlayersService")
    def test_an_account_without_a_player_profile_is_a_404(self, mock_service_cls):
        """An organizer, and anyone who never signed up, has no profile"""
        mock_service = MagicMock()
        mock_service.get_standing.side_effect = NotFoundException(
            "Player profile not found."
        )
        mock_service_cls.return_value = mock_service

        response = self.client.get("/players/me")

        self.assertEqual(response.status_code, 404)

    @patch("api.controllers.player_controller.PlayersService")
    def test_the_standing_requires_a_token(self, mock_service_cls):
        """It is the standing of whoever is logged in"""
        app.dependency_overrides.clear()

        response = self.client.get("/players/me")

        self.assertEqual(response.status_code, 401)
        mock_service_cls.assert_not_called()


class TestGetPlayerProfile(TestCase):
    """The public profile a visitor opens from the ranking"""

    def setUp(self):
        self.client = TestClient(app)

    def tearDown(self):
        app.dependency_overrides.clear()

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
        mock_service = MagicMock()
        mock_service.get_public_profile.return_value = self._profile()
        mock_service_cls.return_value = mock_service

        response = self.client.get("/players/2")

        self.assertEqual(response.status_code, 200, response.text)
        mock_service.get_public_profile.assert_called_once_with(2)

    @patch("api.controllers.player_controller.PlayersService")
    def test_the_profile_carries_the_history_with_the_result(self, mock_service_cls):
        """What the page is for: the tournaments somebody played, with where
        they finished and what it was worth. Without it the profile is a name
        and two numbers."""
        mock_service = MagicMock()
        mock_service.get_public_profile.return_value = self._profile()
        mock_service_cls.return_value = mock_service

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
        mock_service = MagicMock()
        mock_service.get_public_profile.return_value = self._profile()
        mock_service_cls.return_value = mock_service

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
        mock_service = MagicMock()
        mock_service.get_public_profile.return_value = self._profile()
        mock_service_cls.return_value = mock_service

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
        mock_service = MagicMock()
        mock_service.get_public_profile.return_value = self._profile()
        mock_service_cls.return_value = mock_service

        response = self.client.get("/players/2")

        self.assertEqual(
            response.json()["pointsOverTime"],
            [
                {"date": "2026-10-18", "points": 200, "total": 200},
                {"date": "2026-10-20", "points": 120, "total": 320},
            ],
        )

    @patch("api.controllers.player_controller.PlayersService")
    def test_the_profile_prints_the_badges_without_repeating_the_player(
        self, mock_service_cls
    ):
        """The insignias of the wireframe. The payload is already the profile
        of that player, so a player id on every badge would be noise, and the
        list is whatever the table holds — today, for everybody, nothing."""
        mock_service = MagicMock()
        mock_service.get_public_profile.return_value = self._profile()
        mock_service_cls.return_value = mock_service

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
        mock_service = MagicMock()
        mock_service.get_public_profile.return_value = self._profile()
        mock_service_cls.return_value = mock_service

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
        mock_service = MagicMock()
        mock_service.get_public_profile.return_value = self._profile()
        mock_service_cls.return_value = mock_service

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
        mock_service = MagicMock()
        mock_service.get_public_profile.return_value = self._profile()
        mock_service_cls.return_value = mock_service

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
        mock_service = MagicMock()
        mock_service.get_public_profile.return_value = self._profile(
            history=[],
            position=None,
            positions=[],
            score=0,
            wins=0,
            tournaments_played=0,
            podiums=0,
            points_over_time=[],
            achievements=[],
        )
        mock_service_cls.return_value = mock_service

        response = self.client.get("/players/2")

        body = response.json()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(body["history"], [])
        self.assertIsNone(body["position"])
        self.assertEqual(body["positions"], [])
        self.assertEqual(body["tournamentsPlayed"], 0)
        self.assertEqual(body["podiums"], 0)
        self.assertEqual(body["pointsOverTime"], [])
        self.assertEqual(body["achievements"], [])

    @patch("api.controllers.player_controller.PlayersService")
    def test_a_player_who_does_not_exist_is_a_404(self, mock_service_cls):
        """The id comes from the URL, so a visitor can type any number"""
        mock_service = MagicMock()
        mock_service.get_public_profile.side_effect = NotFoundException(
            "Player not found."
        )
        mock_service_cls.return_value = mock_service

        response = self.client.get("/players/999")

        self.assertEqual(response.status_code, 404)

    @patch("api.controllers.player_controller.PlayersService")
    def test_the_profile_route_does_not_swallow_the_ranking(self, mock_service_cls):
        """FastAPI matches routes in order, and a path parameter declared
        above /ranking or /me would answer both. Those two are the endpoints
        the whole player area is built on, so the order is load bearing."""
        mock_service = MagicMock()
        mock_service.list_ranking.return_value = []
        mock_service_cls.return_value = mock_service

        response = self.client.get("/players/ranking")

        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json(), {"items": []})
        mock_service.get_public_profile.assert_not_called()


class TestSearchPlayers(TestCase):
    """The magnifier in the navbar, which is how anybody reaches a profile"""

    def setUp(self):
        self.client = TestClient(app)

    def tearDown(self):
        app.dependency_overrides.clear()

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
        a visitor could read the leaderboard and not look anybody up."""
        mock_service = MagicMock()
        mock_service.search_by_name.return_value = self._hits()
        mock_service_cls.return_value = mock_service

        response = self.client.get("/players/search?q=dan")

        self.assertEqual(response.status_code, 200, response.text)
        mock_service.search_by_name.assert_called_once_with("dan")

    @patch("api.controllers.player_controller.PlayersService")
    def test_a_hit_carries_what_the_result_row_needs(self, mock_service_cls):
        """A result row prints a name, a score and a place, and clicking it
        needs the id. Exactly that and nothing more is the contract."""
        mock_service = MagicMock()
        mock_service.search_by_name.return_value = self._hits()
        mock_service_cls.return_value = mock_service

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
        mock_service = MagicMock()
        mock_service.search_by_name.return_value = [
            PlayerSearchResult(player_id=9, name="Novato", score=0)
        ]
        mock_service_cls.return_value = mock_service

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
        mock_service = MagicMock()
        mock_service.search_by_name.return_value = []
        mock_service_cls.return_value = mock_service

        self.client.get("/players/search?q=%20daniel%20")

        mock_service.search_by_name.assert_called_once_with("daniel")

    @patch("api.controllers.player_controller.PlayersService")
    def test_nobody_found_is_an_empty_list(self, mock_service_cls):
        """A name nobody has is an answer, and the dropdown prints "no
        results" from it instead of from an error."""
        mock_service = MagicMock()
        mock_service.search_by_name.return_value = []
        mock_service_cls.return_value = mock_service

        response = self.client.get("/players/search?q=zzz")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"items": []})

    @patch("api.controllers.player_controller.PlayersService")
    def test_the_search_route_is_not_read_as_a_player_id(self, mock_service_cls):
        """FastAPI matches routes in order, and /players/{player_id} sits in
        the same prefix. Declared the other way round, /players/search would
        be an id that does not parse and the box would answer 422 forever."""
        mock_service = MagicMock()
        mock_service.search_by_name.return_value = self._hits()
        mock_service_cls.return_value = mock_service

        response = self.client.get("/players/search?q=dan")

        self.assertEqual(response.status_code, 200, response.text)
        mock_service.get_public_profile.assert_not_called()


class TestGetMyCredits(TestCase):
    """The wallet of the logged-in player, and the statement behind it"""

    def setUp(self):
        self.client = TestClient(app)
        app.dependency_overrides[get_current_user] = lambda: LOGGED_USER

    def tearDown(self):
        app.dependency_overrides.clear()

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
        service = MagicMock()
        service.list_my_balances.return_value = [self._balance()]
        service_cls.return_value = service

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
        """An empty list is an answer, and the screen prints it"""
        service = MagicMock()
        service.list_my_balances.return_value = []
        service_cls.return_value = service

        response = self.client.get("/players/me/credits")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), [])

    @patch("api.controllers.player_controller.StoreCreditsService")
    def test_an_account_with_no_player_profile_answers_404(self, service_cls):
        """An organizer holds no credit: only a player can"""
        service = MagicMock()
        service.list_my_balances.side_effect = NotFoundException(
            "Player profile not found."
        )
        service_cls.return_value = service

        self.assertEqual(self.client.get("/players/me/credits").status_code, 404)

    @patch("api.controllers.player_controller.StoreCreditsService")
    def test_the_statement_names_the_tournament_behind_a_movement(self, service_cls):
        """"Cashback do Cup do Bairro" instead of an amount with no story"""
        service = MagicMock()
        service.list_my_entries.return_value = [self._entry()]
        service_cls.return_value = service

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
        service = MagicMock()
        service.list_my_entries.return_value = [
            self._entry(
                reason=StoreCreditReason.REDEMPTION,
                amount_cents=-2500,
                note="Booster de Magic",
                tournament_id=None,
                tournament_name=None,
            )
        ]
        service_cls.return_value = service

        payload = self.client.get("/players/me/credits/10/entries").json()[0]

        self.assertNotIn("createdByName", payload)
        self.assertNotIn("createdBy", payload)
        self.assertEqual(payload["amountCents"], -2500)

    @patch("api.controllers.player_controller.StoreCreditsService")
    def test_the_statement_is_read_for_the_store_in_the_path(self, service_cls):
        """The credit belongs to one store, so the id is part of the question"""
        service = MagicMock()
        service.list_my_entries.return_value = []
        service_cls.return_value = service

        self.client.get("/players/me/credits/11/entries")

        self.assertEqual(
            service.list_my_entries.call_args.kwargs, {"company_id": 11}
        )

    @patch("api.controllers.player_controller.PlayersService")
    def test_the_credits_route_is_not_read_as_a_player_id(self, service_cls):
        """/players/{player_id} sits in the same prefix and must not win"""
        service = MagicMock()
        service_cls.return_value = service

        with patch(
            "api.controllers.player_controller.StoreCreditsService"
        ) as credits_cls:
            credits_cls.return_value.list_my_balances.return_value = []
            response = self.client.get("/players/me/credits")

        self.assertEqual(response.status_code, 200)
        service.get_public_profile.assert_not_called()
