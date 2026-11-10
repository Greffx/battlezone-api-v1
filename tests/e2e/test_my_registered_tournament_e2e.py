"""
@module e2e.test_my_registered_tournament_e2e

End-to-end of the read-only view a player has of a tournament they signed up
for: the public detail hides every tournament that is not open, and this route
is how the player looks back at one that is under way, ended or cancelled. The
real app, the real database, no mocks. Skips when there is no Postgres.
"""

import unittest

from tests.e2e.e2e_support import (
    PLAYER_EMAIL,
    E2ETestCase,
    database_available,
    player_totals,
    purge_tournament,
    put_under_way,
    seed_active_registrations,
)

HAS_DATABASE = database_available()

# A cup pays nothing below five players: the driven player plus four seeded.
CUP_PLAYER_FLOOR = 5
FIRST_PLACE_POINTS_IN_A_CUP = 200


@unittest.skipUnless(HAS_DATABASE, "needs a live database")
class TestMyRegisteredTournamentE2E(E2ETestCase):
    """The player reads a tournament that the public detail would not show"""

    snapshots_players = True

    def setUp(self):
        super().setUp()
        self.tournament_id = self.open_tournament()
        self.registration_id = self.seat_player()
        self.player_id = player_totals(PLAYER_EMAIL)["id"]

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

    def test_a_cancelled_tournament_is_readable_by_who_signed_up(self):
        """Cancelled does not turn into 404 for the player who was in it"""
        cancelled = self.client.delete(
            f"/organizers/me/tournaments/{self.tournament_id}", headers=self.organizer
        )
        self.assertEqual(cancelled.status_code, 204, cancelled.text)

        response = self._view()

        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["tournament"]["status"], "cancelled")
        self.assertEqual(response.json()["standings"], [])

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
