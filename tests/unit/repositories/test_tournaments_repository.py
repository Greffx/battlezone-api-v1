"""
@module: test_tournaments_repository
"""

from datetime import datetime
from unittest import TestCase
from unittest.mock import MagicMock

import pytest

from application.domain.enums.card_game import CardGame
from application.domain.enums.tournament_status import TournamentStatus
from infrastructure.db.queries.tournament_queries import (
    GET_TOURNAMENT_BY_ID,
    LIST_OPEN_TOURNAMENTS,
)
from infrastructure.repositories.tournaments_repository import TournamentsRepository
from utils.exceptions.common_exceptions import RepositoryException


@pytest.mark.usefixtures("tournament_row")
class TestTournamentsRepository(TestCase):
    """Tests for TournamentsRepository"""

    def setUp(self):
        self._conn_mock = MagicMock()
        self._cursor_mock = MagicMock()
        self._conn_mock.cursor.return_value.__enter__.return_value = self._cursor_mock

        self.sut = TournamentsRepository(connection=self._conn_mock)

    def _stored(self):
        """Build the tournament the repository rebuilds from the fixture row."""
        self._cursor_mock.fetchone.return_value = self.tournament_row
        return self.sut.get_by_id(tournament_id=30)

    def test_get_by_id_builds_company_and_address(self):
        """The joined columns become the nested company and address"""
        self._cursor_mock.fetchone.return_value = self.tournament_row

        result = self.sut.get_by_id(tournament_id=30)

        self.assertEqual(result.id, 30)
        self.assertEqual(result.game, CardGame.YUGIOH)
        self.assertEqual(result.status, TournamentStatus.OPEN)
        self.assertTrue(result.requires_decklist)
        self.assertEqual(result.company.id, 10)
        self.assertEqual(result.company.organizer_id, 7)
        self.assertEqual(result.company.address.city, "Porto Alegre")

    def test_get_by_id_not_found(self):
        """A missing row answers None"""
        self._cursor_mock.fetchone.return_value = None

        self.assertIsNone(self.sut.get_by_id(tournament_id=404))

    def test_get_by_id_exception(self):
        """A database error surfaces as RepositoryException"""
        self._cursor_mock.execute.side_effect = Exception("DB error")

        with self.assertRaises(RepositoryException):
            self.sut.get_by_id(tournament_id=30)

    def test_create_tournament_success(self):
        """Create inserts, reloads the joined row and commits"""
        tournament = self._stored()
        self._cursor_mock.reset_mock()
        self._cursor_mock.fetchone.side_effect = [{"id": 30}, self.tournament_row]

        result = self.sut.create(tournament=tournament)

        self.assertEqual(result.id, 30)
        self.assertEqual(self._cursor_mock.execute.call_count, 2)
        params = self._cursor_mock.execute.call_args_list[0].args[1]
        self.assertEqual(params["company_id"], 10)
        self.assertEqual(params["game"], "yugioh")
        self.assertEqual(params["status"], "open")
        self.assertTrue(params["requires_decklist"])
        self._conn_mock.commit.assert_called_once()

    def test_create_tournament_exception(self):
        """A failed insert rolls back and raises RepositoryException"""
        tournament = self._stored()
        self._cursor_mock.execute.side_effect = Exception("DB error")

        with self.assertRaises(RepositoryException):
            self.sut.create(tournament=tournament)

        self._conn_mock.rollback.assert_called_once()

    def test_list_open_sends_filters_and_page(self):
        """Filters travel as plain values and the page becomes limit and offset"""
        now = datetime(2099, 1, 1)
        self._cursor_mock.fetchall.return_value = [self.tournament_row]

        result = self.sut.list_open(
            now=now, game=CardGame.YUGIOH, city="Porto Alegre", limit=20, offset=40
        )

        self.assertEqual(len(result), 1)
        params = self._cursor_mock.execute.call_args.args[1]
        self.assertEqual(
            params,
            {
                "now": now,
                "game": "yugioh",
                "city": "Porto Alegre",
                "latitude": None,
                "longitude": None,
                "radius_km": None,
                "limit": 20,
                "offset": 40,
            },
        )

    def test_list_open_without_filters(self):
        """Missing filters are sent as None, so the query ignores them"""
        self._cursor_mock.fetchall.return_value = []

        self.sut.list_open(now=datetime(2099, 1, 1), limit=20, offset=0)

        params = self._cursor_mock.execute.call_args.args[1]
        self.assertIsNone(params["game"])
        self.assertIsNone(params["city"])
        self.assertIsNone(params["latitude"])
        self.assertIsNone(params["longitude"])
        self.assertIsNone(params["radius_km"])

    def test_list_open_sends_the_position_and_the_radius(self):
        """The coordinates and the radius are what the distance query needs"""
        self._cursor_mock.fetchall.return_value = []

        self.sut.list_open(
            now=datetime(2099, 1, 1),
            latitude=-30.0165494,
            longitude=-51.1106630,
            radius_km=10,
            limit=20,
            offset=0,
        )

        params = self._cursor_mock.execute.call_args.args[1]
        self.assertEqual(params["latitude"], -30.0165494)
        self.assertEqual(params["longitude"], -51.1106630)
        self.assertEqual(params["radius_km"], 10)

    def test_list_open_reads_the_measured_distance(self):
        """The distance column lands on the tournament the row builds"""
        self._cursor_mock.fetchall.return_value = [
            {**self.tournament_row, "distance_km": 1.5657537966966995}
        ]

        result = self.sut.list_open(
            now=datetime(2099, 1, 1),
            latitude=-30.0165494,
            longitude=-51.1106630,
            limit=20,
            offset=0,
        )

        self.assertEqual(result[0].distance_km, 1.5657537966966995)

    def test_list_open_keeps_a_store_with_no_coordinates(self):
        """A store the geocoder never located still answers, with no distance"""
        self._cursor_mock.fetchall.return_value = [
            {**self.tournament_row, "distance_km": None}
        ]

        result = self.sut.list_open(
            now=datetime(2099, 1, 1),
            latitude=-30.0165494,
            longitude=-51.1106630,
            radius_km=10,
            limit=20,
            offset=0,
        )

        self.assertEqual(len(result), 1)
        self.assertIsNone(result[0].distance_km)

    def test_list_by_organizer_sends_filters(self):
        """The organizer filter is always present, the company one is optional"""
        self._cursor_mock.fetchall.return_value = [self.tournament_row]

        result = self.sut.list_by_organizer(organizer_id=7, company_id=10)

        self.assertEqual(len(result), 1)
        params = self._cursor_mock.execute.call_args.args[1]
        self.assertEqual(params, {"organizer_id": 7, "company_id": 10})

    def test_update_tournament_success(self):
        """Update writes the editable fields, reloads and commits"""
        tournament = self._stored().model_copy(update={"name": "Cup do Bairro - Final"})
        self._cursor_mock.reset_mock()
        self._cursor_mock.fetchone.return_value = self.tournament_row

        self.sut.update(tournament=tournament)

        params = self._cursor_mock.execute.call_args_list[0].args[1]
        self.assertEqual(params["id"], 30)
        self.assertEqual(params["name"], "Cup do Bairro - Final")
        self.assertTrue(params["requires_decklist"])
        self.assertNotIn("status", params)
        self._conn_mock.commit.assert_called_once()

    def test_update_tournament_turning_off_the_decklist(self):
        """Clearing the flag travels to the query as False, not as a missing key"""
        tournament = self._stored().model_copy(update={"requires_decklist": False})
        self._cursor_mock.reset_mock()
        self._cursor_mock.fetchone.return_value = self.tournament_row

        self.sut.update(tournament=tournament)

        params = self._cursor_mock.execute.call_args_list[0].args[1]
        self.assertIn("requires_decklist", params)
        self.assertFalse(params["requires_decklist"])

    def test_update_status_success(self):
        """Status changes store the enum value"""
        self._cursor_mock.fetchone.return_value = self.tournament_row

        self.sut.update_status(tournament_id=30, status=TournamentStatus.CANCELLED)

        params = self._cursor_mock.execute.call_args_list[0].args[1]
        self.assertEqual(params, {"id": 30, "status": "cancelled"})
        self._conn_mock.commit.assert_called_once()

    def test_update_status_exception(self):
        """A failed status change rolls back"""
        self._cursor_mock.execute.side_effect = Exception("DB error")

        with self.assertRaises(RepositoryException):
            self.sut.update_status(tournament_id=30, status=TournamentStatus.OPEN)

        self._conn_mock.rollback.assert_called_once()


class TestListOpenTournamentsQuery(TestCase):
    """What the SQL itself promises, which no mocked cursor can show"""

    def test_the_distance_is_computed_once(self):
        """A lateral, so the SELECT, the WHERE and the ORDER BY share one formula"""
        self.assertEqual(LIST_OPEN_TOURNAMENTS.count("acos("), 1)
        self.assertIn("geo.distance_km", LIST_OPEN_TOURNAMENTS)

    def test_the_cosine_is_clamped_before_acos(self):
        """A store exactly where the player is must answer 0, not a domain error"""
        self.assertIn("least(1, greatest(-1,", LIST_OPEN_TOURNAMENTS)

    def test_the_numeric_coordinates_are_cast_for_radians(self):
        """latitude and longitude are NUMERIC and radians() takes a double"""
        self.assertIn("radians(a.latitude::double precision)", LIST_OPEN_TOURNAMENTS)
        self.assertIn("radians(a.longitude::double precision)", LIST_OPEN_TOURNAMENTS)

    def test_a_store_with_no_coordinates_survives_the_radius(self):
        """Our missing geocoding must not delete the organizer's tournament"""
        self.assertIn("geo.distance_km IS NULL", LIST_OPEN_TOURNAMENTS)

    def test_the_order_puts_the_nearest_first_and_the_unknown_last(self):
        """One order serves both cases: with no position every distance is NULL"""
        self.assertIn(
            "ORDER BY geo.distance_km ASC NULLS LAST, t.starts_at, t.id",
            LIST_OPEN_TOURNAMENTS,
        )

    def test_the_other_reads_measure_no_distance(self):
        """Only the public listing takes a position, so the rest report none"""
        self.assertIn("NULL::double precision AS distance_km", GET_TOURNAMENT_BY_ID)
        self.assertNotIn("acos(", GET_TOURNAMENT_BY_ID)
