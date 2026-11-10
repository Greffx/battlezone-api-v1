"""
@module e2e.test_my_registered_tournament_e2e

End-to-end of the read-only view a player has of a tournament they signed up
for: the public detail hides every tournament that is not open, and this route
is how the player looks back at one that is under way, ended or cancelled. The
real app, the real database, no mocks. Skips when there is no Postgres.
"""

import unittest

import requests

from tests.e2e.e2e_support import (
    PLAYER_EMAIL,
    E2ETestCase,
    database_available,
    player_totals,
    purge_tournament,
    put_under_way,
    seed_active_registrations,
)
from utils.sql_db_utils import DbUtils

HAS_DATABASE = database_available()

# A cup pays nothing below five players: the driven player plus four seeded.
CUP_PLAYER_FLOOR = 5
FIRST_PLACE_POINTS_IN_A_CUP = 200


def run_sql(query: str, params: dict) -> list[dict]:
    """Run one statement straight on the database and commit it.

    For the rows the API refuses to write on purpose: a seat cancelled after
    the closing, a player with no name, a seat that was never paid.

    Args:
        query (str): statement, with named parameters
        params (dict): its parameters
    Returns:
        list[dict]: the rows it returned, empty when it returns none
    """
    connection = DbUtils.connect()

    try:
        with connection.cursor() as cur:
            cur.execute(query, params)
            rows = cur.fetchall() if cur.description else []
            connection.commit()

            return rows
    finally:
        connection.close()


@unittest.skipUnless(HAS_DATABASE, "needs a live database")
class TestMyRegisteredTournamentE2E(E2ETestCase):
    """The player reads a tournament that the public detail would not show"""

    snapshots_players = True

    def setUp(self):
        super().setUp()
        self.tournament_id = self.open_tournament()
        self.registration_id = self.seat_player()
        self.player_id = player_totals(PLAYER_EMAIL)["id"]
        self.podium: list[int] = []

    def _view(self, tournament_id=None, headers=None):
        """Call the route as the seeded player unless told otherwise."""
        return self.client.get(
            f"/players/me/registrations/{tournament_id or self.tournament_id}",
            headers=self.player if headers is None else headers,
        )

    def _finish_with_the_player_first(self) -> None:
        """Fill the cup, play the afternoon and close it with the player in first."""
        fillers = seed_active_registrations(self.tournament_id, CUP_PLAYER_FLOOR - 1)

        if len(fillers) < CUP_PLAYER_FLOOR - 1:
            raise unittest.SkipTest("not enough seeded players to reach the floor")

        self.move_to_the_past()
        started = put_under_way(self.client, self.organizer, self.tournament_id)
        self.assertEqual(started.status_code, 200, started.text)

        finished = self.client.post(
            f"/organizers/me/tournaments/{self.tournament_id}/finish",
            json={"placements": [{"registrationId": self.registration_id, "placement": 1}]},
            headers=self.organizer,
        )
        self.assertEqual(finished.status_code, 200, finished.text)

    def _finish_with_three_placed(self) -> list[int]:
        """Close the cup with three placed, in the reverse of the order they
        signed up: the player, first to sign up, ends third. So the id of the
        registration and the placement disagree, and only the placement can
        put the table in order. `self.podium` keeps their registration ids.

        Returns:
            list[int]: player ids, first place first
        """
        fillers = seed_active_registrations(self.tournament_id, CUP_PLAYER_FLOOR - 1)

        if len(fillers) < CUP_PLAYER_FLOOR - 1:
            raise unittest.SkipTest("not enough seeded players to reach the floor")

        self.podium = [fillers[1], fillers[0], self.registration_id]
        self.move_to_the_past()
        started = put_under_way(self.client, self.organizer, self.tournament_id)
        self.assertEqual(started.status_code, 200, started.text)

        finished = self.client.post(
            f"/organizers/me/tournaments/{self.tournament_id}/finish",
            json={
                "placements": [
                    {"registrationId": registration_id, "placement": place}
                    for place, registration_id in enumerate(self.podium, start=1)
                ]
            },
            headers=self.organizer,
        )
        self.assertEqual(finished.status_code, 200, finished.text)

        players = {
            row["id"]: row["player_id"]
            for row in run_sql(
                "SELECT id, player_id FROM registration WHERE id = ANY(%(ids)s)",
                {"ids": self.podium},
            )
        }

        return [players[registration_id] for registration_id in self.podium]

    def _name(self, player_id: int):
        """The public name of a player, as the public profile prints it."""
        return self.client.get(f"/players/{player_id}").json()["name"]

    def _give_it_back(self):
        """The player tries to cancel the own registration."""
        return self.client.delete(
            f"/tournaments/{self.tournament_id}/registrations/me", headers=self.player
        )

    def test_the_standings_follow_the_placement_and_only_the_active_seats(self):
        """First place first, whatever order they signed up in; and a seat
        cancelled after the closing leaves the table, as it leaves the ranking,
        without the places being renumbered"""
        podium = self._finish_with_three_placed()

        standings = self._view().json()["standings"]

        self.assertEqual([line["placement"] for line in standings], [1, 2, 3])
        self.assertEqual([line["playerId"] for line in standings], podium)
        self.assertEqual(
            [line["name"] for line in standings], [self._name(player) for player in podium]
        )

        # The first sits confirmed, the third (the player) checked in: both count.
        run_sql(
            "UPDATE registration SET status = 'confirmed' WHERE id = %(id)s",
            {"id": self.podium[0]},
        )
        run_sql(
            "UPDATE registration SET status = 'cancelled' WHERE id = %(id)s",
            {"id": self.podium[1]},
        )

        body = self._view().json()

        self.assertEqual([line["placement"] for line in body["standings"]], [1, 3])
        self.assertEqual(
            [line["playerId"] for line in body["standings"]], [podium[0], podium[2]]
        )
        self.assertEqual(body["registration"]["status"], "checked_in")

    def test_a_placed_player_without_a_name_comes_with_a_null_name(self):
        """A player with no name does not take the table down for everybody:
        that line has a null name, like the ranking, the others stay as they are"""
        podium = self._finish_with_three_placed()
        names = [self._name(player) for player in podium]
        run_sql("UPDATE player SET name = NULL WHERE id = %(id)s", {"id": podium[0]})

        try:
            response = self._view()

            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(
                [line["name"] for line in response.json()["standings"]],
                [None, names[1], names[2]],
            )
        finally:
            run_sql(
                "UPDATE player SET name = %(name)s WHERE id = %(id)s",
                {"name": names[0], "id": podium[0]},
            )

    def test_a_finished_tournament_cannot_be_given_back(self):
        """409: the seat was played and paid, so it stays in the table and the
        totals of the player do not move"""
        self._finish_with_three_placed()
        totals = player_totals(PLAYER_EMAIL)

        refused = self._give_it_back()

        self.assertEqual(refused.status_code, 409, refused.text)
        body = self._view().json()
        self.assertEqual(body["registration"]["status"], "checked_in")
        self.assertIn(self.player_id, [line["playerId"] for line in body["standings"]])
        self.assertEqual(player_totals(PLAYER_EMAIL), totals)

    def test_a_tournament_under_way_cannot_be_given_back(self):
        """409 once it started: the seat is being played"""
        self.move_to_the_past()
        started = put_under_way(self.client, self.organizer, self.tournament_id)
        self.assertEqual(started.status_code, 200, started.text)

        refused = self._give_it_back()

        self.assertEqual(refused.status_code, 409, refused.text)
        self.assertEqual(self._view().json()["registration"]["status"], "checked_in")

    def _remove(self):
        """The organizer tries to take the seat of the player back."""
        return self.client.patch(
            f"/organizers/me/tournaments/{self.tournament_id}"
            f"/registrations/{self.registration_id}",
            json={"status": "cancelled"},
            headers=self.organizer,
        )

    def test_the_organizer_cannot_remove_a_player_of_a_finished_tournament(self):
        """409: the seat was played and paid, so it stays in the table, the
        registration does not change and the totals of the player do not move"""
        self._finish_with_the_player_first()
        totals = player_totals(PLAYER_EMAIL)

        refused = self._remove()

        self.assertEqual(refused.status_code, 409, refused.text)
        self.assertIn("a player can no longer be removed", refused.text)
        body = self._view().json()
        self.assertEqual(body["registration"]["status"], "checked_in")
        self.assertEqual(body["registration"]["placement"], 1)
        self.assertEqual([line["playerId"] for line in body["standings"]], [self.player_id])
        self.assertEqual(player_totals(PLAYER_EMAIL), totals)

    def test_the_organizer_cannot_remove_a_player_of_a_tournament_under_way(self):
        """409 once it started: the seat is being played"""
        self.move_to_the_past()
        started = put_under_way(self.client, self.organizer, self.tournament_id)
        self.assertEqual(started.status_code, 200, started.text)

        refused = self._remove()

        self.assertEqual(refused.status_code, 409, refused.text)
        self.assertEqual(self._view().json()["registration"]["status"], "checked_in")

    def test_a_seat_awaiting_payment_brings_its_deadline_and_nothing_else_of_the_payment(self):
        """Paid tournament, seat not paid yet: heldUntil filled, no payment under
        way, and no payment id, reason or reference"""
        other = self.open_tournament()
        self.addCleanup(purge_tournament, other)
        signed_up = self.client.post(f"/tournaments/{other}/registrations", headers=self.player)
        self.assertEqual(signed_up.status_code, 201, signed_up.text)

        response = self._view(other)

        self.assertEqual(response.status_code, 200, response.text)
        registration = response.json()["registration"]
        self.assertEqual(registration["status"], "awaiting_payment")
        self.assertIsNotNone(registration["heldUntil"])
        self.assertIs(registration["paymentInProgress"], False)
        for private in ("paymentId", "refundReason", "paymentReference"):
            self.assertNotIn(private, response.text)

    def test_a_finished_tournament_brings_the_final_standings(self):
        """The ended tournament is readable, with the own result and the table"""
        self._finish_with_the_player_first()

        response = self._view()

        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual(set(body), {"tournament", "registration", "standings"})
        self.assertEqual(body["tournament"]["id"], self.tournament_id)
        self.assertEqual(body["tournament"]["status"], "finished")
        self.assertEqual(body["registration"]["placement"], 1)
        self.assertEqual(body["registration"]["pointsAwarded"], FIRST_PLACE_POINTS_IN_A_CUP)
        self.assertEqual(len(body["standings"]), 1)
        first = body["standings"][0]
        self.assertEqual(set(first), {"placement", "playerId", "name", "pointsAwarded"})
        self.assertEqual(first["placement"], 1)
        self.assertEqual(first["playerId"], self.player_id)
        self.assertEqual(first["pointsAwarded"], FIRST_PLACE_POINTS_IN_A_CUP)
        # The public name is the one the public profile (and the ranking) prints.
        profile = self.client.get(f"/players/{self.player_id}").json()
        self.assertEqual(first["name"], profile["name"])
        # The public detail still does not serve it: this route is the way in.
        self.assertEqual(self.client.get(f"/tournaments/{self.tournament_id}").status_code, 404)

    def test_the_standings_carry_nothing_of_the_account(self):
        """Name, place and points: no e-mail or phone anywhere, and no balance
        (the `coins` of the award table and of the registration are not one)"""
        self._finish_with_the_player_first()

        raw = self._view().text

        for private in (PLAYER_EMAIL, "phone", "email", "balance"):
            self.assertNotIn(private, raw)

    def test_a_tournament_under_way_has_empty_standings(self):
        """In progress: readable, the status says so, and there is no table yet"""
        self.move_to_the_past()
        started = put_under_way(self.client, self.organizer, self.tournament_id)
        self.assertEqual(started.status_code, 200, started.text)

        response = self._view()

        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual(body["tournament"]["status"], "in_progress")
        self.assertEqual(body["standings"], [])
        self.assertIsNone(body["registration"]["placement"])
        # Paid and never refunded.
        self.assertIsNone(body["registration"]["refundStatus"])

    def _cancel_the_tournament(self) -> None:
        """The organizer cancels it, which refunds every paid seat still held."""
        cancelled = self.client.delete(
            f"/organizers/me/tournaments/{self.tournament_id}", headers=self.organizer
        )
        self.assertEqual(cancelled.status_code, 204, cancelled.text)

    def test_a_cancelled_tournament_is_readable_by_who_signed_up(self):
        """Cancelled does not turn into 404 for the player who was in it, and
        the paid seat says its payment went back"""
        self._cancel_the_tournament()

        response = self._view()

        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual(body["tournament"]["status"], "cancelled")
        self.assertEqual(body["standings"], [])
        self.assertEqual(len(self.gateway.refunds), 1)
        self.assertEqual(body["registration"]["refundStatus"], "refunded")
        for private in ("paymentId", "refundReason", "paymentReference"):
            self.assertNotIn(private, response.text)

    def test_a_refund_the_gateway_refused_says_failed(self):
        """The gateway refuses the refund: the seat is marked to be resolved by
        hand, and the view says so"""
        self.gateway.refund_error = requests.ConnectionError("down")

        self._cancel_the_tournament()

        self.assertEqual(self._view().json()["registration"]["refundStatus"], "failed")

    def test_a_seat_without_a_payment_has_no_refund_status(self):
        """Nothing was paid (as in a free tournament), nothing goes back: null"""
        run_sql(
            "UPDATE registration SET payment_id = NULL WHERE id = %(id)s",
            {"id": self.registration_id},
        )

        self._cancel_the_tournament()

        self.assertEqual(self.gateway.refunds, [])
        self.assertIsNone(self._view().json()["registration"]["refundStatus"])

    def test_a_tournament_the_player_never_joined_is_not_found(self):
        """No registration, no tournament: the other tournament is not revealed"""
        other = self.open_tournament()
        self.addCleanup(purge_tournament, other)

        self.assertEqual(self._view(other).status_code, 404)

    def test_a_missing_tournament_is_not_found(self):
        """An id that does not exist answers the same 404"""
        self.assertEqual(self._view(2_000_000_000).status_code, 404)

    def test_without_a_token_it_is_refused(self):
        """401 without the Authorization header"""
        self.assertEqual(self._view(headers={}).status_code, 401)

    def test_an_organizer_is_refused(self):
        """The organizer account has no player registrations: 403"""
        self.assertEqual(self._view(headers=self.organizer).status_code, 403)
