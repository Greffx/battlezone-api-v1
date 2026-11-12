"""
@module: test_registrations_repository
"""

from datetime import datetime, timedelta
from unittest import TestCase
from unittest.mock import MagicMock

import pytest
from pydantic import ValidationError

from application.domain.enums.card_game import CardGame
from application.domain.enums.registration_status import RegistrationStatus
from application.domain.enums.tournament_category import TournamentCategory
from application.domain.enums.tournament_status import TournamentStatus
from application.domain.models.registered_tournament import TournamentStanding
from application.domain.models.registration import PAYMENT_GRACE
from infrastructure.db.queries.player_queries import (
    GET_PLAYER_POSITION,
    RANKED_PLAYERS,
)
from infrastructure.db.queries.decklist_queries import DELETE_DECKLIST_BY_REGISTRATION
from infrastructure.db.queries.registration_queries import (
    CHECK_IN_REGISTRATIONS,
    COUNT_OCCUPIED_SEATS,
    COUNT_OVERDUE_AMONG,
    COUNT_OVERDUE_CHECKOUTS,
    COUNT_SEATS_TAKEN_BY_OTHERS,
    EXPIRE_ABANDONED_CHECKOUTS,
    EXPIRE_OFFERS,
    LIST_TOURNAMENTS_WITH_WAITLIST,
    GET_REGISTRATION_BY_ID,
    LIST_OVERDUE_CHECKOUTS,
    LIST_PLAYED_REGISTRATIONS_BY_PLAYER,
    LIST_PLAYED_RESULTS_BY_PLAYER,
    LIST_REGISTRATIONS_BY_PLAYER,
    LIST_REGISTRATIONS_BY_IDS,
    LIST_REGISTRATIONS_BY_TOURNAMENT,
    LIST_STANDINGS_BY_TOURNAMENT,
    LOCK_REGISTRATION,
    OFFER_SEATS_TO_WAITLIST,
    REACTIVATE_REGISTRATION,
    RELEASE_WAITLIST_LOCK,
    TRY_WAITLIST_LOCK,
)
from infrastructure.db.queries.shared_fragments import (
    ACTIVE_REGISTRATION_STATUSES,
    occupies_seat,
)
from infrastructure.db.queries.tournament_queries import (
    LOCK_TOURNAMENT,
    TOURNAMENT_WITH_COMPANY,
)
from infrastructure.repositories.registrations_repository import (
    WAITLIST_LOCK_KEY,
    RegistrationsRepository,
)
from utils.exceptions.common_exceptions import RepositoryException

from tests.unit.unit_support import RepositoryTestCase

NOW = datetime(2099, 10, 1, 12)


@pytest.mark.usefixtures("registration_row", "player_registration_row")
class TestRegistrationsRepository(RepositoryTestCase):
    """Tests for RegistrationsRepository"""

    repository = RegistrationsRepository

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
        self.assertIsNone(params["held_until"])
        self._conn_mock.commit.assert_called_once()

    def test_list_by_tournament_with_a_status(self):
        """The status filter travels as the stored value"""
        self._cursor_mock.fetchall.return_value = [self.registration_row]

        result = self.sut.list_by_tournament(
            tournament_id=30, status=RegistrationStatus.WAITLISTED
        )

        self.assertEqual(len(result), 1)
        params = self._cursor_mock.execute.call_args.args[1]
        self.assertEqual(
            params,
            {
                "tournament_id": 30,
                "status": "waitlisted",
                "game": None,
                "state": None,
            },
        )

    def test_list_by_tournament_without_a_status(self):
        """A missing filter is sent as None, so the query ignores it"""
        self._cursor_mock.fetchall.return_value = []

        self.sut.list_by_tournament(tournament_id=30)

        params = self._cursor_mock.execute.call_args.args[1]
        self.assertIsNone(params["status"])

    def test_the_status_filter_still_decides_who_is_listed(self):
        """The ranking join was added to this read, and it changed nothing
        about what the read is for: the organizer still opens the screen on
        one status at a time — the waitlist, who is checked in — and the
        filter is still the only thing that narrows the list."""
        self._cursor_mock.fetchall.return_value = [self.registration_row]

        self.sut.list_by_tournament(
            tournament_id=30, status=RegistrationStatus.CHECKED_IN
        )

        query, params = self._cursor_mock.execute.call_args.args
        self.assertEqual(params["status"], "checked_in")
        self.assertIn("(%(status)s IS NULL OR r.status = %(status)s)", query)

    def test_list_by_tournament_carries_the_ranking_position(self):
        """The screen prints "#41 geral" beside every name, so the place each
        player holds in the ranking has to arrive with the registration. It is
        read off the joined column and lands on the player."""
        self._cursor_mock.fetchall.return_value = [
            {**self.registration_row, "player_position": 41}
        ]

        result = self.sut.list_by_tournament(tournament_id=30)

        self.assertEqual(result[0].player.position, 41)
        self.assertEqual(result[0].player.score, 12)

    def test_a_player_who_never_scored_is_listed_without_a_position(self):
        """What the LEFT JOIN is for. Most of a field has never placed in
        anything, and an inner join would drop every one of them from the
        organizer's own list of who signed up. They come back with a null
        position, which the column prints as "sem ranking"."""
        self._cursor_mock.fetchall.return_value = [
            {**self.registration_row, "player_position": None}
        ]

        result = self.sut.list_by_tournament(tournament_id=30)

        self.assertEqual(len(result), 1)
        self.assertEqual(result[0].player.id, 40)
        self.assertIsNone(result[0].player.position)

    def test_the_whole_list_is_read_in_a_single_query(self):
        """The position used to be answerable one player at a time only. Asked
        that way, a tournament of 32 players would be 32 extra round trips to
        draw one table, and the screen would get slower the fuller the
        tournament got."""
        self._cursor_mock.fetchall.return_value = [
            {**self.registration_row, "player_position": position}
            for position in (41, None, 7)
        ]

        result = self.sut.list_by_tournament(tournament_id=30)

        self.assertEqual([row.player.position for row in result], [41, None, 7])
        self._cursor_mock.execute.assert_called_once()
        self._cursor_mock.fetchall.assert_called_once()

    def test_the_other_reads_of_a_registration_do_not_join_the_ranking(self):
        """Only the organizer list needs the position, and the ranking is an
        aggregate over every registration ever paid: putting it in the read
        that the sign-up flow uses would charge every new registration for a
        number nobody is printing. A row without the column is not a crash."""
        self._cursor_mock.fetchone.return_value = self.registration_row

        result = self.sut.get_by_id(registration_id=50)

        self.assertNotIn("player_position", self.registration_row)
        self.assertIsNone(result.player.position)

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
        self.assertTrue(result[0].tournament.requires_decklist)
        self.assertEqual(result[0].tournament.store_name, "Loja Ferro")
        self.assertEqual(result[0].tournament.store_city, "Porto Alegre")

    def test_list_by_player_carries_the_columns_the_clock_needs(self):
        """The summary has to be able to answer its own effective status, and
        the only way is to bring the stored status and the sign-up deadline
        along in the same row. Left out, every row of the screen would read
        whatever the column says and a tournament being played would show as
        still open."""
        self._cursor_mock.fetchall.return_value = [self.player_registration_row]

        result = self.sut.list_by_player(player_id=40)

        self.assertEqual(result[0].tournament.status, TournamentStatus.OPEN)
        self.assertEqual(
            result[0].tournament.registration_closes_at, datetime(2099, 10, 4, 20)
        )
        self.assertEqual(result[0].tournament.effective_status(), TournamentStatus.OPEN)

    def test_list_by_player_carries_what_each_tournament_paid(self):
        """What the player earned is already on the registration row, and the
        history screen is built from it. If the build dropped these three the
        endpoint could never show a result, however complete the database is."""
        self._cursor_mock.fetchall.return_value = [
            {
                **self.player_registration_row,
                "placement": 2,
                "points_awarded": 120,
                "coins_awarded": 45,
            }
        ]

        result = self.sut.list_by_player(player_id=40)

        self.assertEqual(result[0].registration.placement, 2)
        self.assertEqual(result[0].registration.points_awarded, 120)
        self.assertEqual(result[0].registration.coins_awarded, 45)

    def test_list_by_player_is_read_with_the_player_alone(self):
        """The list travels with the player id as a named parameter"""
        self._cursor_mock.fetchall.return_value = []

        self.assertEqual(self.sut.list_by_player(player_id=40), [])

        params = self._cursor_mock.execute.call_args.args[1]
        self.assertEqual(params, {"player_id": 40})

    def test_list_standings_builds_one_line_per_placed_player(self):
        """The row of the query becomes a line of the table, in the order it came"""
        self._cursor_mock.fetchall.return_value = [
            {"placement": 1, "player_id": 7, "name": "Camila Duarte", "points_awarded": 300},
            {"placement": 2, "player_id": 40, "name": "Gilson", "points_awarded": 120},
        ]

        result = self.sut.list_standings(tournament_id=30)

        self.assertEqual(
            [(line.placement, line.player_id, line.name, line.points_awarded) for line in result],
            [(1, 7, "Camila Duarte", 300), (2, 40, "Gilson", 120)],
        )
        self._cursor_mock.execute.assert_called_once_with(
            LIST_STANDINGS_BY_TOURNAMENT, {"tournament_id": 30}
        )

    def test_list_standings_takes_a_player_without_a_name(self):
        """A null name is a line with no name, not a failure of the whole table"""
        self._cursor_mock.fetchall.return_value = [
            {"placement": 1, "player_id": 7, "name": None, "points_awarded": 300},
        ]

        result = self.sut.list_standings(tournament_id=30)

        self.assertEqual(result, [TournamentStanding(placement=1, player_id=7, name=None,
                                                     points_awarded=300)])

    def test_a_standing_line_has_no_made_up_points(self):
        """The points come from the query or the line is not built: no default
        would print points that the closing never paid"""
        with self.assertRaises(ValidationError):
            TournamentStanding(placement=1, player_id=7, name="Camila Duarte")

    def test_list_standings_error_carries_the_cause(self):
        """The message of the failure keeps what the database said, for the log"""
        self._cursor_mock.execute.side_effect = Exception("boom")

        with self.assertRaises(RepositoryException) as ctx:
            self.sut.list_standings(tournament_id=30)

        self.assertIn("boom", str(ctx.exception))

    def test_list_standings_of_a_tournament_nobody_placed_in_is_empty(self):
        """No placed player, no line"""
        self._cursor_mock.fetchall.return_value = []

        self.assertEqual(self.sut.list_standings(tournament_id=30), [])

    def test_the_standings_query_reads_only_the_placed_and_no_personal_data(self):
        """Only registrations with a placement, first place first, and none of the
        columns that would leak an account: the table is shown to the whole field"""
        self.assertIn("r.tournament_id = %(tournament_id)s", LIST_STANDINGS_BY_TOURNAMENT)
        self.assertIn("r.placement IS NOT NULL", LIST_STANDINGS_BY_TOURNAMENT)
        # The rule of the ranking and of the public history: a cancelled seat is no line.
        self.assertIn("r.status IN ('confirmed', 'checked_in')", LIST_STANDINGS_BY_TOURNAMENT)
        self.assertIn("ORDER BY r.placement, r.id", LIST_STANDINGS_BY_TOURNAMENT)

        for private in ("email", "phone", "coins", "user_id"):
            self.assertNotIn(private, LIST_STANDINGS_BY_TOURNAMENT)

    def test_list_played_by_player_reads_the_public_history(self):
        """The public profile is built from the very same row as the player's
        own list, so the two can never tell different stories about the same
        afternoon. The player id and the cap travel as named parameters."""
        self._cursor_mock.fetchall.return_value = [self.player_registration_row]

        result = self.sut.list_played_by_player(player_id=40, limit=50)

        self.assertEqual(len(result), 1)
        self.assertEqual(result[0].tournament.id, 30)
        self.assertEqual(result[0].tournament.store_state, "RS")
        self.assertEqual(
            self._cursor_mock.execute.call_args.args[1],
            {"player_id": 40, "limit": 50},
        )

    def test_list_played_by_player_asks_only_for_tournaments_really_played(self):
        """A cancelled seat was never disputed and an unfinished tournament is
        not a result, so neither belongs in a history. The filter has to be in
        the query: filtering in Python would read rows the cap then throws
        away, and the profile would come back short."""
        self.assertIn("t.status = 'finished'", LIST_PLAYED_REGISTRATIONS_BY_PLAYER)
        self.assertIn(
            "r.status IN ('confirmed', 'checked_in')",
            LIST_PLAYED_REGISTRATIONS_BY_PLAYER,
        )

    def test_list_played_results_reads_the_date_the_placement_and_the_points(self):
        """The counters and the points curve of a profile are three answers to
        this one read, so a row has to carry the day it was played, where the
        player finished and what it paid."""
        self._cursor_mock.fetchall.return_value = [
            {
                "starts_at": datetime(2026, 10, 3, 8, 43),
                "placement": 2,
                "points_awarded": 120,
            }
        ]

        results = self.sut.list_played_results_by_player(player_id=40)

        self.assertEqual(len(results), 1)
        self.assertEqual(results[0].starts_at, datetime(2026, 10, 3, 8, 43))
        self.assertEqual(results[0].placement, 2)
        self.assertEqual(results[0].points_awarded, 120)
        self.assertEqual(
            self._cursor_mock.execute.call_args.args[1], {"player_id": 40}
        )

    def test_list_played_results_counts_the_same_tournaments_as_the_history(self):
        """The header of a profile sits above the list, and the two would
        contradict each other the day one of them started counting a cancelled
        seat or an unfinished tournament. They share the filter for that
        reason, so the rule cannot be changed on one side alone."""
        self.assertIn("t.status = 'finished'", LIST_PLAYED_RESULTS_BY_PLAYER)
        self.assertIn(
            "r.status IN ('confirmed', 'checked_in')", LIST_PLAYED_RESULTS_BY_PLAYER
        )

    def test_list_played_results_is_read_oldest_first_and_uncapped(self):
        """A running total is accumulated in the order it happened, and one
        that began at the cap of the printed history would be wrong rather
        than short. The order is the query's job, not a sort in Python."""
        self.assertIn("ORDER BY t.starts_at ASC, t.id ASC", LIST_PLAYED_RESULTS_BY_PLAYER)
        self.assertNotIn("LIMIT", LIST_PLAYED_RESULTS_BY_PLAYER)

    def test_list_played_results_never_reads_a_coin_balance(self):
        """What a tournament paid in coins is nobody's business but the
        player's, and this read feeds a page served to anyone."""
        self.assertNotIn("coins", LIST_PLAYED_RESULTS_BY_PLAYER)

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

    def test_both_seat_counts_read_the_same_rule(self):
        """The listing and the sign-up count seats with one fragment.

        If they drifted, the screen would show a free seat that the sign-up
        then refuses, or the other way round.
        """
        self.assertIn(occupies_seat("%(now)s"), COUNT_OCCUPIED_SEATS)
        self.assertIn(occupies_seat("LOCALTIMESTAMP"), TOURNAMENT_WITH_COMPANY)

    def test_the_seat_rule_covers_every_deadline(self):
        """A payment due holds like a hold, a decklist until ten minutes before"""
        rule = occupies_seat("NOW")

        self.assertIn("r.status IN ('held', 'awaiting_payment') AND r.held_until > NOW", rule)
        self.assertIn("r.status = 'requires_decklist'", rule)
        self.assertIn("t.starts_at - INTERVAL '10 minutes' > NOW", rule)

    def test_count_waitlisted(self):
        """The queue is counted by status"""
        self._cursor_mock.fetchone.return_value = {"total": 4}

        self.assertEqual(self.sut.count_waitlisted(tournament_id=30), 4)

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

    def test_reactivate_restarts_the_queue_order(self):
        """Reviving a cancelled row stores the moment of the new registration"""
        self._cursor_mock.fetchone.return_value = self.registration_row

        self.sut.reactivate(
            registration_id=50, status=RegistrationStatus.WAITLISTED, registered_at=NOW
        )

        params = self._cursor_mock.execute.call_args_list[0].args[1]
        self.assertEqual(
            params,
            {
                "id": 50,
                "status": "waitlisted",
                "registered_at": NOW,
                "held_until": None,
                "waitlist_rules_accepted_at": None,
            },
        )
        self._conn_mock.commit.assert_called_once()

    def test_reactivate_writes_the_payment_deadline(self):
        """Signing up again into a paid seat stores the new deadline"""
        self._cursor_mock.fetchone.return_value = self.registration_row
        held_until = NOW + timedelta(minutes=15)

        self.sut.reactivate(
            registration_id=50,
            status=RegistrationStatus.AWAITING_PAYMENT,
            registered_at=NOW,
            held_until=held_until,
        )

        params = self._cursor_mock.execute.call_args_list[0].args[1]
        self.assertEqual(params["status"], "awaiting_payment")
        self.assertEqual(params["held_until"], held_until)

    def test_reactivate_deletes_the_decklist_in_the_same_transaction(self):
        """D1: the registration starts its list over, so the list it had goes, cards and
        send, between the revival and the read, with one commit"""
        self._cursor_mock.fetchone.return_value = self.registration_row

        self.sut.reactivate(
            registration_id=50, status=RegistrationStatus.REQUIRES_DECKLIST, registered_at=NOW
        )

        self.assertEqual(
            [call.args[0] for call in self._cursor_mock.execute.call_args_list],
            [REACTIVATE_REGISTRATION, DELETE_DECKLIST_BY_REGISTRATION, GET_REGISTRATION_BY_ID],
        )
        self.assertEqual(
            self._cursor_mock.execute.call_args_list[1].args[1], {"registration_id": 50}
        )
        self._conn_mock.commit.assert_called_once()

    def test_the_deletion_touches_only_the_list_of_that_registration(self):
        """One table, one registration: no other list, no other table"""
        self.assertTrue(DELETE_DECKLIST_BY_REGISTRATION.strip().startswith("DELETE FROM decklist"))
        self.assertIn(
            "WHERE registration_id = %(registration_id)s", DELETE_DECKLIST_BY_REGISTRATION
        )
        self.assertEqual(
            " ".join(DELETE_DECKLIST_BY_REGISTRATION.split()),
            "DELETE FROM decklist WHERE registration_id = %(registration_id)s",
        )
        self.assertNotIn("saved_decklist", DELETE_DECKLIST_BY_REGISTRATION)

    def test_a_failed_deletion_undoes_the_revival(self):
        """E2: only the DELETE fails, the revival before it was already executed: the
        whole thing rolls back, nothing commits, and the DELETE was really attempted"""
        attempted = []

        def fail_on_the_deletion(query, *_):
            attempted.append(query)

            if query is DELETE_DECKLIST_BY_REGISTRATION:
                raise Exception("boom")  # pylint: disable=broad-exception-raised

        self._cursor_mock.execute.side_effect = fail_on_the_deletion

        with self.assertRaises(RepositoryException):
            self.sut.reactivate(
                registration_id=50, status=RegistrationStatus.REQUIRES_DECKLIST, registered_at=NOW
            )

        self.assertEqual(attempted, [REACTIVATE_REGISTRATION, DELETE_DECKLIST_BY_REGISTRATION])
        self._conn_mock.rollback.assert_called_once()
        self._conn_mock.commit.assert_not_called()

    def test_the_deletion_comes_before_the_commit(self):
        """E2: the DELETE is part of the transaction the commit closes, not a statement
        after it"""
        order = MagicMock()
        order.attach_mock(self._cursor_mock.execute, "execute")
        order.attach_mock(self._conn_mock.commit, "commit")
        self._cursor_mock.fetchone.return_value = self.registration_row

        self.sut.reactivate(
            registration_id=50, status=RegistrationStatus.REQUIRES_DECKLIST, registered_at=NOW
        )

        steps = [
            call.args[0] if call[0] == "execute" else "commit" for call in order.mock_calls
        ]
        self.assertIn(DELETE_DECKLIST_BY_REGISTRATION, steps)
        self.assertLess(steps.index(DELETE_DECKLIST_BY_REGISTRATION), steps.index("commit"))
        self.assertEqual(steps[-1], "commit")

    def test_every_status_a_registration_comes_back_into_loses_its_list(self):
        """E3: it owes the list (requires_decklist, awaiting_payment), waits for a seat
        (waitlisted) or holds one (held): the list goes whichever of them it is revived into"""
        for status in (
            RegistrationStatus.REQUIRES_DECKLIST,
            RegistrationStatus.WAITLISTED,
            RegistrationStatus.AWAITING_PAYMENT,
            RegistrationStatus.HELD,
        ):
            with self.subTest(status=status.value):
                self._cursor_mock.reset_mock()
                self._cursor_mock.fetchone.return_value = self.registration_row

                self.sut.reactivate(registration_id=50, status=status, registered_at=NOW)

                queries = [call.args[0] for call in self._cursor_mock.execute.call_args_list]
                self.assertEqual(
                    queries,
                    [
                        REACTIVATE_REGISTRATION,
                        DELETE_DECKLIST_BY_REGISTRATION,
                        GET_REGISTRATION_BY_ID,
                    ],
                )
                self.assertEqual(
                    self._cursor_mock.execute.call_args_list[0].args[1]["status"], status.value
                )

    def test_lock_for_payment_locks_the_tournament_then_the_registration(self):
        """Same order as the start and the claim, and nothing committed: the
        locks have to last until the payment is written"""
        self._cursor_mock.fetchone.return_value = self.registration_row

        result = self.sut.lock_for_payment(registration_id=50, tournament_id=30)

        self.assertEqual(result.id, 50)
        calls = self._cursor_mock.execute.call_args_list
        self.assertEqual(calls[0].args, (LOCK_TOURNAMENT, {"id": 30}))
        self.assertEqual(calls[1].args, (LOCK_REGISTRATION, {"id": 50}))
        self.assertIn("FOR UPDATE OF r", LOCK_REGISTRATION)
        self._conn_mock.commit.assert_not_called()
        self._conn_mock.rollback.assert_not_called()

    def test_lock_for_payment_failure_rolls_back(self):
        """A failure frees the locks instead of leaving them held"""
        self._cursor_mock.execute.side_effect = Exception("boom")

        with self.assertRaises(RepositoryException):
            self.sut.lock_for_payment(registration_id=50, tournament_id=30)

        self._conn_mock.rollback.assert_called_once()

    def test_release_ends_the_transaction(self):
        """A refusal that wrote nothing frees the locks with a rollback"""
        self.sut.release()

        self._conn_mock.rollback.assert_called_once()
        self._conn_mock.commit.assert_not_called()

    def test_lock_tournament_locks_the_row_and_leaves_the_transaction_open(self):
        """The count and the offers that follow run under this lock, so nothing commits here"""
        self.sut.lock_tournament(tournament_id=30)

        self.assertEqual(self._cursor_mock.execute.call_args.args, (LOCK_TOURNAMENT, {"id": 30}))
        self._conn_mock.commit.assert_not_called()

    def test_expire_offers_cancels_the_held_ones_that_ran_out_without_committing(self):
        """Only `held` rows past their deadline, read back with their players, in the open
        transaction"""
        self._cursor_mock.fetchall.side_effect = [[{"id": 50}], [self.registration_row]]

        result = self.sut.expire_offers(tournament_id=30, now=NOW)

        self.assertEqual([registration.id for registration in result], [50])
        written, read = self._cursor_mock.execute.call_args_list
        self.assertEqual(written.args, (
                EXPIRE_OFFERS,
                {"tournament_id": 30, "now": NOW, "keep": [], "grace": PAYMENT_GRACE},
            ),
        )
        self.assertEqual(read.args, (LIST_REGISTRATIONS_BY_IDS, {"tournament_id": 30, "ids": [50]}))
        self._conn_mock.commit.assert_not_called()

    def test_expire_offers_leaves_alone_the_ones_a_payment_is_holding(self):
        """The ids to keep travel as an array the statement excludes"""
        self._cursor_mock.fetchall.return_value = []

        self.sut.expire_offers(tournament_id=30, now=NOW, keep_ids=[7, 8])

        self.assertEqual(self._cursor_mock.execute.call_args.args[1]["keep"], [7, 8])

    def test_list_overdue_checkouts(self):
        """The held and awaiting payment rows past their deadline, with their players"""
        self._cursor_mock.fetchall.return_value = [self.registration_row]

        result = self.sut.list_overdue_checkouts(tournament_id=30, now=NOW)

        self.assertEqual([registration.id for registration in result], [50])
        self.assertEqual(
            self._cursor_mock.execute.call_args.args,
            (LIST_OVERDUE_CHECKOUTS, {"tournament_id": 30, "now": NOW}),
        )

    def test_count_overdue_checkouts(self):
        """The checkouts of one tournament past their deadline, counted as taken seats"""
        self._cursor_mock.fetchone.return_value = {"total": 3}

        self.assertEqual(self.sut.count_overdue_checkouts(tournament_id=30, now=NOW), 3)
        self.assertEqual(
            self._cursor_mock.execute.call_args.args,
            (COUNT_OVERDUE_CHECKOUTS, {"tournament_id": 30, "now": NOW}),
        )

    def test_count_seats_taken_by_others(self):
        """Everybody's seats but the one being paid"""
        self._cursor_mock.fetchone.return_value = {"total": 7}

        self.assertEqual(
            self.sut.count_seats_taken_by_others(tournament_id=30, registration_id=50, now=NOW), 7
        )
        self.assertEqual(
            self._cursor_mock.execute.call_args.args,
            (
                COUNT_SEATS_TAKEN_BY_OTHERS,
                {"tournament_id": 30, "registration_id": 50, "now": NOW},
            ),
        )

    def test_expire_abandoned_checkouts_answers_how_many_were_cancelled(self):
        """A count, with the ids to keep as an array; nothing is committed"""
        self._cursor_mock.rowcount = 2

        self.assertEqual(
            self.sut.expire_abandoned_checkouts(tournament_id=30, now=NOW, keep_ids=[7]), 2
        )
        self.assertEqual(
            self._cursor_mock.execute.call_args.args,
            (
                EXPIRE_ABANDONED_CHECKOUTS,
                {"tournament_id": 30, "now": NOW, "keep": [7], "grace": PAYMENT_GRACE},
            ),
        )
        self._conn_mock.commit.assert_not_called()

    def test_the_statements_of_the_overdue_checkouts_look_at_one_tournament_and_a_checkout(self):
        """What the database tests in the e2e prove, written where a reader sees it"""
        for statement in (COUNT_OVERDUE_CHECKOUTS, COUNT_SEATS_TAKEN_BY_OTHERS):
            with self.subTest(statement=statement[:40]):
                self.assertIn("tournament_id = %(tournament_id)s", statement)
                self.assertIn("payment_reference IS NOT NULL", statement)
        self.assertIn("r.id <> %(registration_id)s", COUNT_SEATS_TAKEN_BY_OTHERS)
        self.assertIn("tournament_id = %(tournament_id)s", EXPIRE_ABANDONED_CHECKOUTS)
        self.assertIn("status = 'awaiting_payment'", EXPIRE_ABANDONED_CHECKOUTS)
        # The job cancels every unpaid registration past its deadline, with or without a
        # checkout. The grace of PAYMENT_GRACE is only for the ones with a reference, in the
        # three statements that decide whether a registration is overdue for the job; the
        # listing of the overdue ones and the two counts have none (a checkout inside its grace
        # still holds the seat).
        grace = "(payment_reference IS NULL OR held_until + %(grace)s < %(now)s)"
        self.assertIn(grace, EXPIRE_ABANDONED_CHECKOUTS)
        self.assertIn(grace, EXPIRE_OFFERS)
        self.assertIn(grace.replace("payment_reference", "r.payment_reference").replace(
            "held_until", "r.held_until"), LIST_TOURNAMENTS_WITH_WAITLIST)
        for statement in (
            LIST_OVERDUE_CHECKOUTS,
            COUNT_OVERDUE_CHECKOUTS,
            COUNT_SEATS_TAKEN_BY_OTHERS,
        ):
            self.assertNotIn("%(grace)s", statement)
        # The cancelled row keeps its deadline, which is what lets a late payment revive it.
        self.assertNotIn("held_until = NULL", EXPIRE_OFFERS)
        self.assertNotIn("held_until = NULL", EXPIRE_ABANDONED_CHECKOUTS)
        # The job visits a tournament that has only an offer, or only an abandoned checkout.
        self.assertIn("'waitlisted', 'held'", LIST_TOURNAMENTS_WITH_WAITLIST)
        self.assertIn("'awaiting_payment'", LIST_TOURNAMENTS_WITH_WAITLIST)
        self.assertIn("payment_reference IS NOT NULL", LIST_OVERDUE_CHECKOUTS)

    def test_reactivating_into_the_queue_writes_the_moment_the_rules_were_accepted(self):
        """The moment goes to the statement, which sets the column"""
        self._cursor_mock.fetchone.return_value = self.registration_row

        self.sut.reactivate(
            registration_id=50,
            status=RegistrationStatus.WAITLISTED,
            registered_at=NOW,
            waitlist_rules_accepted_at=NOW,
        )

        params = self._cursor_mock.execute.call_args_list[0].args[1]
        self.assertEqual(params["waitlist_rules_accepted_at"], NOW)
        self.assertIn(
            "waitlist_rules_accepted_at = %(waitlist_rules_accepted_at)s", REACTIVATE_REGISTRATION
        )

    def test_offer_seats_keeps_the_order_the_database_answers(self):
        """First in line first: the repository does not reorder what the statement sorted"""
        second = {**self.registration_row, "id": 51}
        self._cursor_mock.fetchall.side_effect = [
            [{"id": 50}, {"id": 51}],
            [self.registration_row, second],
        ]

        result = self.sut.offer_seats(30, seats=2, now=NOW, held_until=NOW)

        self.assertEqual([registration.id for registration in result], [50, 51])

    def test_count_overdue_among(self):
        """The seats still waiting past their deadline among the ones a payment holds"""
        self._cursor_mock.fetchone.return_value = {"total": 2}

        self.assertEqual(self.sut.count_overdue_among(ids=[7, 8], now=NOW), 2)
        self.assertEqual(
            self._cursor_mock.execute.call_args.args,
            (COUNT_OVERDUE_AMONG, {"ids": [7, 8], "now": NOW}),
        )

    def test_create_stores_the_moment_the_rules_were_accepted(self):
        """The insert carries waitlist_rules_accepted_at"""
        self._cursor_mock.fetchone.return_value = self.registration_row
        registration = self.sut.get_by_id(registration_id=50)
        registration.waitlist_rules_accepted_at = NOW

        self.sut.create(registration=registration)

        written = self._cursor_mock.execute.call_args_list[1].args[1]
        self.assertEqual(written["waitlist_rules_accepted_at"], NOW)

    def test_expire_offers_with_nothing_to_expire_reads_nothing_back(self):
        """No row changed: no second query"""
        self._cursor_mock.fetchall.return_value = []

        self.assertEqual(self.sut.expire_offers(tournament_id=30, now=NOW), [])
        self._cursor_mock.execute.assert_called_once()

    def test_offer_seats_hands_them_out_and_reads_the_players_back(self):
        """The statement carries the seats, the moment and the deadline; nothing commits"""
        held_until = NOW + timedelta(minutes=20)
        self._cursor_mock.fetchall.side_effect = [[{"id": 50}], [self.registration_row]]

        result = self.sut.offer_seats(30, seats=2, now=NOW, held_until=held_until)

        self.assertEqual([registration.id for registration in result], [50])
        written = self._cursor_mock.execute.call_args_list[0]
        self.assertEqual(
            written.args,
            (
                OFFER_SEATS_TO_WAITLIST,
                {"tournament_id": 30, "seats": 2, "now": NOW, "held_until": held_until},
            ),
        )
        self._conn_mock.commit.assert_not_called()

    def test_commit_ends_the_transaction(self):
        """The offers become visible, and the lock of the tournament goes"""
        self.sut.commit()

        self._conn_mock.commit.assert_called_once()

    def test_list_tournament_ids_with_waitlist(self):
        """The job walks the ids, and the read leaves no transaction open"""
        self._cursor_mock.fetchall.return_value = [{"id": 30}, {"id": 31}]

        self.assertEqual(self.sut.list_tournament_ids_with_waitlist(now=NOW), [30, 31])
        self.assertEqual(
            self._cursor_mock.execute.call_args.args,
            (LIST_TOURNAMENTS_WITH_WAITLIST, {"now": NOW, "grace": PAYMENT_GRACE}),
        )
        self._conn_mock.commit.assert_called_once()

    def test_the_lock_of_the_job_is_taken_and_given_back_by_its_key(self):
        """One advisory lock, with a key of its own, for the whole run"""
        self._cursor_mock.fetchone.return_value = {"locked": True}

        self.assertTrue(self.sut.try_lock_waitlists())
        self.assertEqual(
            self._cursor_mock.execute.call_args.args,
            (TRY_WAITLIST_LOCK, {"key": WAITLIST_LOCK_KEY}),
        )

        self.sut.unlock_waitlists()

        self.assertEqual(
            self._cursor_mock.execute.call_args.args,
            (RELEASE_WAITLIST_LOCK, {"key": WAITLIST_LOCK_KEY}),
        )

    def test_a_busy_lock_answers_false(self):
        """Another run holds it"""
        self._cursor_mock.fetchone.return_value = {"locked": False}

        self.assertFalse(self.sut.try_lock_waitlists())

    def test_set_waitlist_email_id(self):
        """The id of the provider is stored apart from the notice itself"""
        self.sut.set_waitlist_email_id(registration_id=50, email_id="resend-id")

        params = self._cursor_mock.execute.call_args.args[1]
        self.assertEqual(params, {"id": 50, "waitlist_email_id": "resend-id"})
        self._conn_mock.commit.assert_called_once()

    def _stored(self):
        """Build the registration the repository rebuilds from the fixture row."""
        self._cursor_mock.fetchone.return_value = self.registration_row
        return self.sut.get_by_id(registration_id=50)

    def test_a_database_error_is_raised_as_a_repository_exception(self):
        """A database error surfaces as RepositoryException, and a failed write
        rolls the whole transaction back"""
        # Read off the cursor before it is told to blow up: the builder goes
        # through the repository itself.
        registration = self._stored()

        for method, call, rolls_back in (
            ("get_by_id", lambda: self.sut.get_by_id(registration_id=50), False),
            ("create", lambda: self.sut.create(registration=registration), True),
            ("list_by_player", lambda: self.sut.list_by_player(player_id=40), False),
            ("list_standings", lambda: self.sut.list_standings(tournament_id=30), False),
            (
                "list_played_by_player",
                lambda: self.sut.list_played_by_player(player_id=40, limit=50),
                False,
            ),
            (
                "list_played_results_by_player",
                lambda: self.sut.list_played_results_by_player(player_id=40),
                False,
            ),
            ("count_waitlisted", lambda: self.sut.count_waitlisted(tournament_id=30), False),
            (
                "update_status",
                lambda: self.sut.update_status(
                    registration_id=50, status=RegistrationStatus.CANCELLED
                ),
                True,
            ),
            (
                "reactivate",
                lambda: self.sut.reactivate(
                    registration_id=50,
                    status=RegistrationStatus.CONFIRMED,
                    registered_at=NOW,
                ),
                True,
            ),
            ("lock_tournament", lambda: self.sut.lock_tournament(tournament_id=30), True),
            (
                "list_overdue_checkouts",
                lambda: self.sut.list_overdue_checkouts(tournament_id=30, now=NOW),
                False,
            ),
            ("count_overdue_among", lambda: self.sut.count_overdue_among(ids=[1], now=NOW), False),
            ("expire_offers", lambda: self.sut.expire_offers(tournament_id=30, now=NOW), True),
            (
                "offer_seats",
                lambda: self.sut.offer_seats(
                    30, seats=1, now=NOW, held_until=NOW + timedelta(minutes=20)
                ),
                True,
            ),
            (
                "list_tournament_ids_with_waitlist",
                lambda: self.sut.list_tournament_ids_with_waitlist(now=NOW),
                True,
            ),
            ("try_lock_waitlists", self.sut.try_lock_waitlists, True),
            ("unlock_waitlists", self.sut.unlock_waitlists, True),
            (
                "set_waitlist_email_id",
                lambda: self.sut.set_waitlist_email_id(
                    registration_id=50, email_id="resend-id"
                ),
                True,
            ),
            # The batch is all or nothing, so a statement that blows up has to
            # leave the selection exactly as it was. This reaches the `except`
            # of `check_in_many`, which is a different undo from the one the
            # short row count triggers.
            (
                "check_in_many",
                lambda: self.sut.check_in_many(tournament_id=30, registration_ids=[50]),
                True,
            ),
        ):
            with self.subTest(method=method):
                # Each round starts from a clean slate. The calls recorded by
                # the previous one would make `rollback.assert_called_once()`
                # fail from the second write on, and dropping that assertion
                # is exactly the coverage this loop cannot afford to lose.
                self._conn_mock.reset_mock()
                self._cursor_mock.reset_mock()
                self._cursor_mock.execute.side_effect = Exception("DB error")

                with self.assertRaises(RepositoryException):
                    call()

                # It gives up on the first statement.
                self._cursor_mock.execute.assert_called_once()

                if rolls_back:
                    self._conn_mock.rollback.assert_called_once()

class TestTournamentRegistrationsQuery(TestCase):
    """What the organizer listing statement promises, which no mocked cursor
    can show: the shape of the SQL itself. The pipeline runner has no
    Postgres, so this is where "one query, and the ranking's own numbers" is
    held in place."""

    def test_the_position_comes_from_the_ranking_fragment_itself(self):
        """The organizer screen and the public table have to print the same
        place for the same player. They do because this listing joins the very
        fragment the ranking counts its positions with — the same text the
        read of one player's position wraps — instead of ordering players by
        score again on its own and arriving at a number of its own."""
        self.assertIn(RANKED_PLAYERS, LIST_REGISTRATIONS_BY_TOURNAMENT)
        self.assertIn(RANKED_PLAYERS, GET_PLAYER_POSITION)
        self.assertIn(
            "ORDER BY totals.score DESC, totals.wins DESC, totals.player_id ASC",
            LIST_REGISTRATIONS_BY_TOURNAMENT,
        )

    def test_the_date_of_the_send_is_not_shown_for_a_cancelled_registration(self):
        """E1: the join to the decklist leaves a cancelled registration out, as the
        lock of the card format does"""
        self.assertIn(
            "ON sent.registration_id = r.id\n            AND r.status <> 'cancelled'",
            LIST_REGISTRATIONS_BY_TOURNAMENT,
        )

    def test_the_ranking_it_joins_still_ignores_a_cancelled_seat(self):
        """A seat given back pays no points anywhere, and that rule travels
        with the fragment: it cannot be dropped here without being dropped
        from the public table at the same time."""
        self.assertIn(
            f"AND r.status IN {ACTIVE_REGISTRATION_STATUSES}",
            LIST_REGISTRATIONS_BY_TOURNAMENT,
        )

    def test_the_ranking_is_joined_and_not_asked_once_per_player(self):
        """One statement for the whole list. A per-row lookup would need the
        id of a player in it, and a tournament of 32 players would cost 32
        queries; the position arrives as a joined derived table instead, keyed
        on the player of each registration."""
        self.assertIn("LEFT JOIN (", LIST_REGISTRATIONS_BY_TOURNAMENT)
        self.assertIn("ON ranked.player_id = p.id", LIST_REGISTRATIONS_BY_TOURNAMENT)
        self.assertNotIn("%(player_id)s", LIST_REGISTRATIONS_BY_TOURNAMENT)
        self.assertNotIn(";", LIST_REGISTRATIONS_BY_TOURNAMENT)
        self.assertEqual(LIST_REGISTRATIONS_BY_TOURNAMENT.count("ranked.position"), 1)

    def test_the_join_is_left_so_nobody_falls_out_of_the_list(self):
        """The list is the field of a tournament, not a ranking: a player who
        has never scored is in it with no position. An inner join would answer
        a shorter list than the number of people who signed up, and the
        organizer would go looking for players who are not there."""
        self.assertEqual(
            LIST_REGISTRATIONS_BY_TOURNAMENT.count("JOIN ("),
            LIST_REGISTRATIONS_BY_TOURNAMENT.count("LEFT JOIN ("),
        )

    def test_the_organizer_still_reads_the_contact_data(self):
        """This is the organizer reading their own tournament, and they need
        to be able to reach the people in it. The e-mail and the phone are the
        two columns no public answer carries, and they stay here."""
        self.assertIn("p.email AS player_email", LIST_REGISTRATIONS_BY_TOURNAMENT)
        self.assertIn("p.phone AS player_phone", LIST_REGISTRATIONS_BY_TOURNAMENT)

@pytest.mark.usefixtures("registration_row")
class TestBatchCheckInRepository(RepositoryTestCase):
    """The one transaction that checks a whole selection of players in"""

    repository = RegistrationsRepository

    def setUp(self):
        super().setUp()
        self._cursor_mock.rowcount = 2

    def _rows(self, *registration_ids: int) -> list:
        """Rows the cursor hands back for these registrations."""
        return [
            {**self.registration_row, "id": registration_id, "status": "checked_in"}
            for registration_id in registration_ids
        ]

    def test_the_whole_selection_is_written_by_one_statement(self):
        """Twelve names ticked must not be able to end up as seven checked in
        with no way to tell which: one statement, one commit"""
        self._cursor_mock.fetchall.return_value = self._rows(50, 51)

        result = self.sut.check_in_many(tournament_id=30, registration_ids=[50, 51])

        self._cursor_mock.execute.assert_any_call(
            CHECK_IN_REGISTRATIONS, {"tournament_id": 30, "ids": [50, 51]}
        )
        self._conn_mock.commit.assert_called_once()
        self.assertEqual([entry.id for entry in result], [50, 51])

    def test_a_row_that_stopped_being_confirmed_aborts_the_batch(self):
        """A player cancelling between the read and the write. The statement
        skips the row, the row count falls short, and reporting a check-in
        that did not happen is worse than answering an error to a request
        that raced."""
        self._cursor_mock.rowcount = 1

        with self.assertRaises(RepositoryException):
            self.sut.check_in_many(tournament_id=30, registration_ids=[50, 51])

        self._conn_mock.commit.assert_not_called()
        self._conn_mock.rollback.assert_called()

    def test_an_empty_selection_touches_nothing(self):
        """An empty list has no array type for Postgres to infer, and there is
        nothing to write anyway"""
        result = self.sut.check_in_many(tournament_id=30, registration_ids=[])

        self.assertEqual(result, [])
        self._cursor_mock.execute.assert_not_called()

    def test_the_statement_moves_only_confirmed_rows_of_this_tournament(self):
        """Both halves of the guard matter: the status, so nothing invalid is
        waved in, and the tournament, so guessing ids cannot reach into
        somebody else's"""
        self.assertIn("SET status = 'checked_in'", CHECK_IN_REGISTRATIONS)
        self.assertIn("AND status = 'confirmed'", CHECK_IN_REGISTRATIONS)
        self.assertIn("tournament_id = %(tournament_id)s", CHECK_IN_REGISTRATIONS)

    def test_list_by_ids_is_narrowed_by_the_tournament(self):
        """The read a batch validates against. Ids of another tournament come
        back missing rather than readable, which is what turns them into a
        404 instead of a check-in somewhere else."""
        self._cursor_mock.fetchall.return_value = self._rows(50)

        self.sut.list_by_ids(tournament_id=30, registration_ids=[50, 999])

        self._cursor_mock.execute.assert_called_once_with(
            LIST_REGISTRATIONS_BY_IDS, {"tournament_id": 30, "ids": [50, 999]}
        )
        self.assertIn("r.tournament_id = %(tournament_id)s", LIST_REGISTRATIONS_BY_IDS)

    def test_list_by_ids_reads_in_sign_up_order(self):
        """The order the refusal of a start names players in, and the order
        the organizer screen already lists them in"""
        self.assertIn("ORDER BY r.registered_at, r.id", LIST_REGISTRATIONS_BY_IDS)

    def test_list_by_ids_with_nothing_asked_for(self):
        """Nothing to read, and no query to send"""
        self.assertEqual(self.sut.list_by_ids(tournament_id=30, registration_ids=[]), [])
        self._cursor_mock.execute.assert_not_called()


class TestRegistrationQueriesCarryTheFormat(TestCase):
    """The summary of the tournament in Minhas inscricoes and in the public history"""

    def test_both_lists_select_the_card_format_of_the_tournament(self):
        """The column the repository reads as tournament_card_format"""
        for query in (LIST_REGISTRATIONS_BY_PLAYER, LIST_PLAYED_REGISTRATIONS_BY_PLAYER):
            with self.subTest(query=query[:50]):
                self.assertIn("t.card_format AS tournament_card_format,", query)


class TestWaitlistQueries(TestCase):
    """The shape of the SQL that decides who gets a seat, which a mocked cursor cannot show."""

    def test_the_offer_goes_to_the_oldest_sign_up_first(self):
        """FIFO: registered_at, then id, among the waitlisted of the tournament, one per seat"""
        self.assertIn("status = 'waitlisted'", OFFER_SEATS_TO_WAITLIST)
        self.assertIn("ORDER BY r.registered_at, r.id", OFFER_SEATS_TO_WAITLIST)
        self.assertIn("LIMIT %(seats)s", OFFER_SEATS_TO_WAITLIST)
        self.assertIn("status = 'held'", OFFER_SEATS_TO_WAITLIST)
        self.assertIn("waitlist_notified_at = %(now)s", OFFER_SEATS_TO_WAITLIST)

    def test_the_offer_never_goes_to_a_deleted_account(self):
        """A deleted player cannot answer the offer, so the seat would be held for an hour
        for nobody: the next in line is chosen among the live accounts only"""
        self.assertIn("JOIN users live_account", OFFER_SEATS_TO_WAITLIST)
        self.assertIn("live_account.id = p.user_id", OFFER_SEATS_TO_WAITLIST)
        self.assertIn("live_account.deleted_at IS NULL", OFFER_SEATS_TO_WAITLIST)
        self.assertNotIn("LEFT JOIN users live_account", OFFER_SEATS_TO_WAITLIST)

    def test_the_offers_a_payment_holds_are_excluded_from_the_expiry(self):
        """The keep list is part of the statement"""
        self.assertIn("NOT (id = ANY(%(keep)s::bigint[]))", EXPIRE_OFFERS)

    def test_the_overdue_checkouts_are_only_the_ones_with_a_deadline_and_a_checkout(self):
        """held and awaiting_payment, past held_until, with a payment reference"""
        self.assertIn("r.status IN ('held', 'awaiting_payment')", LIST_OVERDUE_CHECKOUTS)
        self.assertIn("r.held_until <= %(now)s", LIST_OVERDUE_CHECKOUTS)
        self.assertIn("r.payment_reference IS NOT NULL", LIST_OVERDUE_CHECKOUTS)

    def test_only_a_held_offer_past_its_deadline_expires(self):
        """A live offer, a payment due or any other status is never touched"""
        self.assertIn("status = 'held'", EXPIRE_OFFERS)
        self.assertIn("held_until <= %(now)s", EXPIRE_OFFERS)
        self.assertIn("status = 'cancelled'", EXPIRE_OFFERS)

    def test_the_position_in_the_queue_follows_the_same_order_as_the_offer(self):
        """The number printed to the player is the place the offer will really follow"""
        self.assertIn(
            "(ahead.registered_at, ahead.id) < (r.registered_at, r.id)", GET_REGISTRATION_BY_ID
        )
        self.assertIn("ahead.status = 'waitlisted'", GET_REGISTRATION_BY_ID)
        self.assertIn("END AS waitlist_position", GET_REGISTRATION_BY_ID)
