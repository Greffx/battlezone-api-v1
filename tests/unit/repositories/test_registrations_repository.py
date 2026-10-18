"""
@module: test_registrations_repository
"""

from datetime import datetime, timedelta
from unittest import TestCase
from unittest.mock import MagicMock

import pytest

from application.domain.enums.card_game import CardGame
from application.domain.enums.registration_status import RegistrationStatus
from application.domain.enums.tournament_category import TournamentCategory
from infrastructure.db.queries.registration_queries import COUNT_OCCUPIED_SEATS
from infrastructure.db.queries.tournament_queries import LOCK_TOURNAMENT
from infrastructure.repositories.registrations_repository import RegistrationsRepository
from utils.exceptions.common_exceptions import RepositoryException

NOW = datetime(2099, 10, 1, 12)


@pytest.mark.usefixtures("registration_row", "player_registration_row")
class TestRegistrationsRepository(TestCase):
    """Tests for RegistrationsRepository"""

    def setUp(self):
        self._conn_mock = MagicMock()
        self._cursor_mock = MagicMock()
        self._conn_mock.cursor.return_value.__enter__.return_value = self._cursor_mock

        self.sut = RegistrationsRepository(connection=self._conn_mock)

    def test_get_by_id_builds_the_player(self):
        """The joined columns become the nested player"""
        self._cursor_mock.fetchone.return_value = self.registration_row

        result = self.sut.get_by_id(registration_id=50)

        self.assertEqual(result.id, 50)
        self.assertEqual(result.status, RegistrationStatus.CONFIRMED)
        self.assertEqual(result.tournament_id, 30)
        self.assertEqual(result.player.id, 40)
        self.assertEqual(result.player.user_id, 1)
        self.assertEqual(result.player.email, "gilson@email.com")
        self.assertEqual(result.player.score, 12)

    def test_get_by_id_not_found(self):
        """A missing row answers None"""
        self._cursor_mock.fetchone.return_value = None

        self.assertIsNone(self.sut.get_by_id(registration_id=404))

    def test_get_by_id_exception(self):
        """A database error surfaces as RepositoryException"""
        self._cursor_mock.execute.side_effect = Exception("DB error")

        with self.assertRaises(RepositoryException):
            self.sut.get_by_id(registration_id=50)

    def test_get_by_player_and_tournament_sends_both_ids(self):
        """The unique pair travels as named parameters"""
        self._cursor_mock.fetchone.return_value = self.registration_row

        self.sut.get_by_player_and_tournament(player_id=40, tournament_id=30)

        params = self._cursor_mock.execute.call_args.args[1]
        self.assertEqual(params, {"player_id": 40, "tournament_id": 30})

    def test_create_registration_success(self):
        """Create inserts, reloads the joined row and commits"""
        registration = self._stored()
        self._cursor_mock.reset_mock()
        self._cursor_mock.fetchone.side_effect = [{"id": 50}, self.registration_row]

        result = self.sut.create(registration=registration)

        self.assertEqual(result.id, 50)
        self.assertEqual(self._cursor_mock.execute.call_count, 2)
        params = self._cursor_mock.execute.call_args_list[0].args[1]
        self.assertEqual(params["player_id"], 40)
        self.assertEqual(params["tournament_id"], 30)
        self.assertEqual(params["status"], "confirmed")
        self._conn_mock.commit.assert_called_once()

    def test_create_registration_exception(self):
        """A failed insert rolls back and raises RepositoryException"""
        registration = self._stored()
        self._cursor_mock.execute.side_effect = Exception("DB error")

        with self.assertRaises(RepositoryException):
            self.sut.create(registration=registration)

        self._conn_mock.rollback.assert_called_once()

    def test_list_by_tournament_with_a_status(self):
        """The status filter travels as the stored value"""
        self._cursor_mock.fetchall.return_value = [self.registration_row]

        result = self.sut.list_by_tournament(
            tournament_id=30, status=RegistrationStatus.WAITLISTED
        )

        self.assertEqual(len(result), 1)
        params = self._cursor_mock.execute.call_args.args[1]
        self.assertEqual(params, {"tournament_id": 30, "status": "waitlisted"})

    def test_list_by_tournament_without_a_status(self):
        """A missing filter is sent as None, so the query ignores it"""
        self._cursor_mock.fetchall.return_value = []

        self.sut.list_by_tournament(tournament_id=30)

        params = self._cursor_mock.execute.call_args.args[1]
        self.assertIsNone(params["status"])

    def test_list_by_player_builds_the_tournament_summary(self):
        """The joined tournament and store become the summary of the row"""
        self._cursor_mock.fetchall.return_value = [self.player_registration_row]

        result = self.sut.list_by_player(player_id=40)

        self.assertEqual(len(result), 1)
        self.assertEqual(result[0].registration.id, 50)
        self.assertEqual(result[0].registration.player.id, 40)
        self.assertEqual(result[0].tournament.id, 30)
        self.assertEqual(result[0].tournament.name, "Cup do Bairro")
        self.assertEqual(result[0].tournament.game, CardGame.YUGIOH)
        self.assertEqual(result[0].tournament.category, TournamentCategory.CUP)
        self.assertEqual(result[0].tournament.entry_fee, 4000)
        self.assertEqual(result[0].tournament.store_name, "Loja Ferro")
        self.assertEqual(result[0].tournament.store_city, "Porto Alegre")

    def test_list_by_player_is_read_with_the_player_alone(self):
        """The list travels with the player id as a named parameter"""
        self._cursor_mock.fetchall.return_value = []

        self.assertEqual(self.sut.list_by_player(player_id=40), [])

        params = self._cursor_mock.execute.call_args.args[1]
        self.assertEqual(params, {"player_id": 40})

    def test_list_by_player_exception(self):
        """A database error surfaces as RepositoryException"""
        self._cursor_mock.execute.side_effect = Exception("DB error")

        with self.assertRaises(RepositoryException):
            self.sut.list_by_player(player_id=40)

    def test_list_waitlisted(self):
        """The waitlist is read with the tournament alone"""
        self._cursor_mock.fetchall.return_value = [self.registration_row]

        result = self.sut.list_waitlisted(tournament_id=30)

        self.assertEqual(len(result), 1)
        params = self._cursor_mock.execute.call_args.args[1]
        self.assertEqual(params, {"tournament_id": 30})

    def test_count_occupied_seats_ignores_an_expired_hold(self):
        """The count is asked with a reference time, which is what rules out old holds"""
        self._cursor_mock.fetchone.return_value = {"total": 7}

        result = self.sut.count_occupied_seats(tournament_id=30, now=NOW)

        self.assertEqual(result, 7)
        query, params = self._cursor_mock.execute.call_args.args
        self.assertEqual(params, {"tournament_id": 30, "now": NOW})
        # The expired holds are dropped in SQL, since counting cannot load
        # every row to ask Registration.occupies_seat.
        self.assertIn("held_until > %(now)s", query)
        self.assertIn("'confirmed', 'checked_in'", query)

    def test_count_waitlisted(self):
        """The queue is counted by status"""
        self._cursor_mock.fetchone.return_value = {"total": 4}

        self.assertEqual(self.sut.count_waitlisted(tournament_id=30), 4)

    def test_count_waitlisted_exception(self):
        """A database error surfaces as RepositoryException"""
        self._cursor_mock.execute.side_effect = Exception("DB error")

        with self.assertRaises(RepositoryException):
            self.sut.count_waitlisted(tournament_id=30)

    def test_update_status_writes_the_hold_deadline(self):
        """The status change carries the deadline of the hold"""
        held_until = NOW + timedelta(minutes=15)
        self._cursor_mock.fetchone.return_value = self.registration_row

        self.sut.update_status(
            registration_id=50, status=RegistrationStatus.HELD, held_until=held_until
        )

        params = self._cursor_mock.execute.call_args_list[0].args[1]
        self.assertEqual(
            params, {"id": 50, "status": "held", "held_until": held_until}
        )
        self._conn_mock.commit.assert_called_once()

    def test_update_status_clears_the_hold_deadline(self):
        """Leaving the hold behind sends the column as None, not as a missing key"""
        self._cursor_mock.fetchone.return_value = self.registration_row

        self.sut.update_status(registration_id=50, status=RegistrationStatus.CONFIRMED)

        params = self._cursor_mock.execute.call_args_list[0].args[1]
        self.assertIn("held_until", params)
        self.assertIsNone(params["held_until"])

    def test_update_status_exception(self):
        """A failed status change rolls back"""
        self._cursor_mock.execute.side_effect = Exception("DB error")

        with self.assertRaises(RepositoryException):
            self.sut.update_status(registration_id=50, status=RegistrationStatus.CANCELLED)

        self._conn_mock.rollback.assert_called_once()

    def test_reactivate_restarts_the_queue_order(self):
        """Reviving a cancelled row stores the moment of the new registration"""
        self._cursor_mock.fetchone.return_value = self.registration_row

        self.sut.reactivate(
            registration_id=50, status=RegistrationStatus.WAITLISTED, registered_at=NOW
        )

        params = self._cursor_mock.execute.call_args_list[0].args[1]
        self.assertEqual(
            params, {"id": 50, "status": "waitlisted", "registered_at": NOW}
        )
        self._conn_mock.commit.assert_called_once()

    def test_reactivate_exception(self):
        """A failed revival rolls back"""
        self._cursor_mock.execute.side_effect = Exception("DB error")

        with self.assertRaises(RepositoryException):
            self.sut.reactivate(
                registration_id=50, status=RegistrationStatus.CONFIRMED, registered_at=NOW
            )

        self._conn_mock.rollback.assert_called_once()

    def test_claim_seat_locks_the_tournament_before_counting(self):
        """The seat is taken inside one transaction that starts with the lock"""
        held_until = NOW + timedelta(minutes=15)
        self._cursor_mock.fetchone.side_effect = [{"total": 31}, self.registration_row]

        result = self.sut.claim_seat(
            registration_id=50,
            tournament_id=30,
            max_players=32,
            now=NOW,
            held_until=held_until,
        )

        self.assertIsNotNone(result)
        queries = [call.args[0] for call in self._cursor_mock.execute.call_args_list]
        self.assertEqual(queries[0], LOCK_TOURNAMENT)
        self.assertEqual(queries[1], COUNT_OCCUPIED_SEATS)
        held = self._cursor_mock.execute.call_args_list[2].args[1]
        self.assertEqual(held, {"id": 50, "status": "held", "held_until": held_until})
        self._conn_mock.commit.assert_called_once()

    def test_claim_seat_without_a_free_seat_writes_nothing(self):
        """A full tournament answers None and releases the lock"""
        self._cursor_mock.fetchone.side_effect = [{"total": 32}]

        result = self.sut.claim_seat(
            registration_id=50,
            tournament_id=30,
            max_players=32,
            now=NOW,
            held_until=NOW + timedelta(minutes=15),
        )

        self.assertIsNone(result)
        self.assertEqual(self._cursor_mock.execute.call_count, 2)
        self._conn_mock.rollback.assert_called_once()
        self._conn_mock.commit.assert_not_called()

    def test_claim_seat_exception(self):
        """A failed claim rolls back the whole transaction"""
        self._cursor_mock.execute.side_effect = Exception("DB error")

        with self.assertRaises(RepositoryException):
            self.sut.claim_seat(
                registration_id=50,
                tournament_id=30,
                max_players=32,
                now=NOW,
                held_until=NOW + timedelta(minutes=15),
            )

        self._conn_mock.rollback.assert_called_once()

    def test_mark_waitlist_notified(self):
        """The moment of the notice is stored on the registration"""
        self.sut.mark_waitlist_notified(registration_id=50, notified_at=NOW)

        params = self._cursor_mock.execute.call_args.args[1]
        self.assertEqual(params, {"id": 50, "waitlist_notified_at": NOW})
        self._conn_mock.commit.assert_called_once()

    def test_mark_waitlist_notified_exception(self):
        """A failed notice mark rolls back"""
        self._cursor_mock.execute.side_effect = Exception("DB error")

        with self.assertRaises(RepositoryException):
            self.sut.mark_waitlist_notified(registration_id=50, notified_at=NOW)

        self._conn_mock.rollback.assert_called_once()

    def test_set_waitlist_email_id(self):
        """The id of the provider is stored apart from the notice itself"""
        self.sut.set_waitlist_email_id(registration_id=50, email_id="resend-id")

        params = self._cursor_mock.execute.call_args.args[1]
        self.assertEqual(params, {"id": 50, "waitlist_email_id": "resend-id"})
        self._conn_mock.commit.assert_called_once()

    def test_set_waitlist_email_id_exception(self):
        """A failed email id write rolls back"""
        self._cursor_mock.execute.side_effect = Exception("DB error")

        with self.assertRaises(RepositoryException):
            self.sut.set_waitlist_email_id(registration_id=50, email_id="resend-id")

        self._conn_mock.rollback.assert_called_once()

    def _stored(self):
        """Build the registration the repository rebuilds from the fixture row."""
        self._cursor_mock.fetchone.return_value = self.registration_row
        return self.sut.get_by_id(registration_id=50)
