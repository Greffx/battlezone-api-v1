"""
@module e2e.test_player_profile_e2e

End-to-end of the public profile of a player: the real app, the real database,
no mocks. Skips when there is no Postgres, which is the case on the pipeline
runner.

The suite drives a tournament of its own from publication to closing, because
what the profile has to prove is which registrations reach the history and
which never do. The totals of every seeded player are read before and put
back afterwards, so a run leaves the development database as it found it.
"""

import unittest
from datetime import timedelta
from unittest import TestCase

from fastapi.testclient import TestClient
from httpx import Response

from main import app
from tests.e2e.e2e_support import (
    ORGANIZER_EMAIL,
    PLAYER_EMAIL,
    active_company_id,
    auth_header,
    database_available,
    purge_tournament,
    put_under_way,
    restore_player_totals,
    seed_active_registrations,
    shift_tournament_dates,
    snapshot_player_totals,
    tournament_payload,
)
from utils import datetime_utils

HAS_DATABASE = database_available()

# The suite closes a cup, which doubles the base of every placement, and a cup
# pays nothing below five players. Both numbers are written out so a change to
# the tables fails here instead of travelling through unnoticed.
FIRST_PLACE_POINTS_IN_A_CUP = 200
CUP_PLAYER_FLOOR = 5

# Fourth place in a cup, which is the first place that is not a podium and
# still pays ranking points: a tournament played, a point on the chart, and no
# podium. Written out so a change to the tables fails here.
FOURTH_PLACE_POINTS_IN_A_CUP = 70

# The game the tournament of this suite is played on, and one nobody in the
# development database has ever scored at. The standings of a profile list the
# first and must never mention the second.
GAME_OF_THE_SUITE = "magic"
A_GAME_NOBODY_PLAYED = "pokemon"

# No player row can ever have this id, so it is the one a visitor typing
# nonsense into the URL would reach.
UNKNOWN_PLAYER_ID = 999_999_999


@unittest.skipUnless(HAS_DATABASE, "needs a live database")
class TestPlayerProfileE2E(TestCase):
    """What a visitor reads about a player, and what they must never read"""

    def setUp(self):
        self.client = TestClient(app)
        self.organizer = auth_header(ORGANIZER_EMAIL)
        self.player = auth_header(PLAYER_EMAIL)
        self.tournament_id = None
        self.totals_before = snapshot_player_totals()

        company_id = active_company_id()
        if company_id is None:
            raise unittest.SkipTest("the seeded organizer has no active company")

        me = self.client.get("/players/me", headers=self.player)
        if me.status_code != 200:
            raise unittest.SkipTest("the seeded player has no profile yet")
        self.player_id = me.json()["id"]

        created = self.client.post(
            "/organizers/me/tournaments",
            json=tournament_payload(company_id),
            headers=self.organizer,
        )
        self.assertEqual(created.status_code, 201, created.text)
        self.tournament_id = created.json()["id"]

        published = self.client.post(
            f"/organizers/me/tournaments/{self.tournament_id}/publish",
            headers=self.organizer,
        )
        self.assertEqual(published.status_code, 200, published.text)

        registered = self.client.post(
            f"/tournaments/{self.tournament_id}/registrations",
            headers=self.player,
        )
        self.assertIn(registered.status_code, (200, 201), registered.text)
        self.registration_id = registered.json()["id"]

        # The cup floor, minus the player this suite drives, so a placement is
        # worth something and the history has a number in it.
        filler_ids = seed_active_registrations(self.tournament_id, CUP_PLAYER_FLOOR - 1)
        if len(filler_ids) < CUP_PLAYER_FLOOR - 1:
            raise unittest.SkipTest("not enough seeded players to reach the floor")

    def tearDown(self):
        restore_player_totals(self.totals_before)

        if self.tournament_id:
            purge_tournament(self.tournament_id)

    def _play_it(self) -> None:
        """Run the afternoon: move the dates behind us, then start it.

        What the history of a profile is built from is a tournament somebody
        closed, and closing one takes a tournament somebody started: the
        dates alone used to be enough and are not any more, because an hour
        on the calendar cannot say an afternoon was played. So the field is
        ticked in and the start is pressed, exactly as the organizer does it.
        """
        now = datetime_utils.now()
        shift_tournament_dates(
            self.tournament_id,
            (now - timedelta(days=2)).strftime("%Y-%m-%dT%H:%M:%S"),
            (now - timedelta(days=2) + timedelta(hours=6)).strftime("%Y-%m-%dT%H:%M:%S"),
            (now - timedelta(days=3)).strftime("%Y-%m-%dT%H:%M:%S"),
        )

        started = put_under_way(self.client, self.organizer, self.tournament_id)

        self.assertEqual(started.status_code, 200, started.text)

    def _finish(self, placements: list) -> Response:
        """Close the tournament with these standings."""
        return self.client.post(
            f"/organizers/me/tournaments/{self.tournament_id}/finish",
            json={"placements": placements},
            headers=self.organizer,
        )

    def _profile(self) -> dict:
        """The public profile of the driven player, read without a token."""
        response = self.client.get(f"/players/{self.player_id}")
        self.assertEqual(response.status_code, 200, response.text)

        return response.json()

    def _history_of_this_tournament(self) -> list:
        """The rows of the profile history that are about this tournament."""
        return [
            row
            for row in self._profile()["history"]
            if row["tournamentId"] == self.tournament_id
        ]

    @staticmethod
    def _position_of(profile: dict, game) -> int:
        """The place the profile claims in one slice of the ranking."""
        return next(
            (
                row["position"]
                for row in profile["positions"]
                if row["game"] == game
            ),
            None,
        )

    def _position_in_the_ranking(self, game=None) -> int:
        """The place the ranking itself reports, filtered the same way."""
        query = f"?game={game}" if game else ""
        ranking = self.client.get(f"/players/ranking{query}")
        self.assertEqual(ranking.status_code, 200, ranking.text)

        return next(
            (
                row["position"]
                for row in ranking.json()["items"]
                if row["playerId"] == self.player_id
            ),
            None,
        )

    def test_the_profile_opens_without_a_token(self):
        """It is the page a visitor lands on from the public ranking. Behind a
        login every name in that ranking would be a dead end for exactly the
        people the ranking exists to convince."""
        response = self.client.get(f"/players/{self.player_id}")

        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["playerId"], self.player_id)
        self.assertIsNotNone(response.json()["name"])

    def test_a_player_who_does_not_exist_is_a_404(self):
        """The id travels in the URL, so a visitor can type any number. An
        unknown one is an answer, not an empty profile."""
        response = self.client.get(f"/players/{UNKNOWN_PLAYER_ID}")

        self.assertEqual(response.status_code, 404, response.text)

    def test_a_finished_tournament_lands_in_the_history_with_its_result(self):
        """The whole point of the page: a visitor can see where somebody
        finished and what it was worth. Everything is written on the
        registration row when the organizer closes the tournament."""
        self._play_it()
        closed = self._finish(
            [{"registrationId": self.registration_id, "placement": 1}]
        )
        self.assertEqual(closed.status_code, 200, closed.text)

        rows = self._history_of_this_tournament()

        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["placement"], 1)
        self.assertEqual(rows[0]["pointsAwarded"], FIRST_PLACE_POINTS_IN_A_CUP)
        self.assertEqual(rows[0]["game"], "magic")
        self.assertTrue(rows[0]["state"])

    def test_a_tournament_still_to_be_played_is_not_a_result(self):
        """A seat taken for next month says nothing about how somebody plays,
        and the ranking does not count it either. The profile is a record of
        what was done, so an open tournament stays out of it."""
        self.assertEqual(self._history_of_this_tournament(), [])

    def test_a_cancelled_registration_never_reaches_the_history(self):
        """Giving the seat back means the player never disputed it. The row
        stays in the database, and it stays in the player's own list, but a
        public history that showed it would claim a tournament they skipped."""
        cancelled = self.client.delete(
            f"/tournaments/{self.tournament_id}/registrations/me",
            headers=self.player,
        )
        self.assertIn(cancelled.status_code, (200, 204), cancelled.text)

        self._play_it()
        closed = self._finish([])
        self.assertEqual(closed.status_code, 200, closed.text)

        self.assertEqual(self._history_of_this_tournament(), [])

    def test_the_profile_never_publishes_coins_or_contact_data(self):
        """Coins were taken out of every shared payload on purpose, and the
        player row holds the e-mail and the phone copied from the account.
        This answer is served to anyone, and the history is built from a read
        that joins the whole player, so the leak would be a quiet one."""
        self._play_it()
        self._finish([{"registrationId": self.registration_id, "placement": 1}])

        response = self.client.get(f"/players/{self.player_id}")
        body = response.json()

        self.assertEqual(
            sorted(body),
            [
                "achievements",
                "history",
                "name",
                "playerId",
                "podiums",
                "pointsOverTime",
                "position",
                "positions",
                "score",
                "tournamentsPlayed",
                "wins",
            ],
        )
        self.assertNotIn("coins", response.text)
        self.assertNotIn("email", response.text)
        self.assertNotIn("phone", response.text)
        self.assertEqual(
            sorted(body["history"][0]),
            [
                "category",
                "game",
                "name",
                "placement",
                "pointsAwarded",
                "startsAt",
                "state",
                "storeCity",
                "storeName",
                "tournamentId",
            ],
        )

    def test_the_position_is_the_one_the_ranking_reports(self):
        """A visitor arrives from the ranking, so the two numbers have to be
        the same one. They are read through the same query for that reason,
        and a second way of counting would be a second answer."""
        self._play_it()
        self._finish([{"registrationId": self.registration_id, "placement": 1}])

        ranking = self.client.get("/players/ranking")
        self.assertEqual(ranking.status_code, 200, ranking.text)
        listed = [
            row for row in ranking.json()["items"] if row["playerId"] == self.player_id
        ]
        if not listed:
            raise unittest.SkipTest("the driven player is outside the ranking page")

        self.assertEqual(self._profile()["position"], listed[0]["position"])

    def test_the_position_in_a_game_is_the_one_the_filtered_ranking_reports(self):
        """The profile prints a place per game, and the ranking has a filter
        per game. A visitor who reads "Magic #2" here and then filters the
        table has to find the same row, which is why both numbers come out of
        the same statement instead of being counted twice."""
        self._play_it()
        closed = self._finish(
            [{"registrationId": self.registration_id, "placement": 1}]
        )
        self.assertEqual(closed.status_code, 200, closed.text)

        in_the_ranking = self._position_in_the_ranking(game=GAME_OF_THE_SUITE)
        if in_the_ranking is None:
            raise unittest.SkipTest("the driven player is outside the ranking page")

        profile = self._profile()
        self.assertEqual(
            self._position_of(profile, GAME_OF_THE_SUITE), in_the_ranking
        )
        self.assertEqual(
            self._position_of(profile, None), self._position_in_the_ranking()
        )

    def test_a_game_the_player_never_scored_in_is_not_in_their_standings(self):
        """The ranking filtered by Pokémon does not mention somebody who only
        ever played Magic, and the profile must not either: a "#1 in Pokémon"
        read off an empty table would be the page inventing a title. Every
        slice listed is a game the history can account for."""
        self._play_it()
        self._finish([{"registrationId": self.registration_id, "placement": 1}])

        profile = self._profile()
        games_listed = {row["game"] for row in profile["positions"] if row["game"]}
        games_played = {row["game"] for row in profile["history"]}

        self.assertIn(GAME_OF_THE_SUITE, games_listed)
        self.assertNotIn(A_GAME_NOBODY_PLAYED, games_listed)
        self.assertTrue(games_listed <= games_played, profile["positions"])

    def test_the_header_counts_the_tournaments_played_and_the_podiums(self):
        """The two numbers at the top of the page. They are counted over the
        registrations the history is made of, so the header cannot claim an
        afternoon the list below it does not show."""
        before = self._profile()

        self._play_it()
        closed = self._finish(
            [{"registrationId": self.registration_id, "placement": 1}]
        )
        self.assertEqual(closed.status_code, 200, closed.text)

        after = self._profile()
        self.assertEqual(
            after["tournamentsPlayed"], before["tournamentsPlayed"] + 1
        )
        self.assertEqual(after["podiums"], before["podiums"] + 1)

    def test_a_fourth_place_was_played_and_is_not_a_podium(self):
        """Fourth place still pays ranking points, so it is a tournament the
        player disputed and a point on the chart. It is not a podium, and a
        counter that took every placement for one would be a second, worse
        "tournaments played"."""
        before = self._profile()

        self._play_it()
        closed = self._finish(
            [{"registrationId": self.registration_id, "placement": 4}]
        )
        self.assertEqual(closed.status_code, 200, closed.text)

        after = self._profile()
        self.assertEqual(
            after["tournamentsPlayed"], before["tournamentsPlayed"] + 1
        )
        self.assertEqual(after["podiums"], before["podiums"])
        self.assertEqual(
            self._history_of_this_tournament()[0]["pointsAwarded"],
            FOURTH_PLACE_POINTS_IN_A_CUP,
        )

    def test_the_curve_accumulates_the_points_in_chronological_order(self):
        """The chart of the wireframe. Every point carries what the player had
        earned by the end of that afternoon, so the series has to be ordered
        by the day it was played and summed in that order — and its last total
        is the score the header shows."""
        before = self._profile()

        self._play_it()
        closed = self._finish(
            [{"registrationId": self.registration_id, "placement": 1}]
        )
        self.assertEqual(closed.status_code, 200, closed.text)

        curve = self._profile()["pointsOverTime"]

        self.assertEqual(len(curve), len(before["pointsOverTime"]) + 1)
        self.assertEqual([row["date"] for row in curve], sorted(row["date"] for row in curve))

        running = 0
        for entry in curve:
            running += entry["points"]
            self.assertEqual(entry["total"], running)

        self.assertEqual(curve[-1]["total"], self._profile()["score"])
        self.assertEqual(curve[-1]["points"], FIRST_PLACE_POINTS_IN_A_CUP)

    def test_a_cancelled_registration_is_outside_the_counters_and_the_curve(self):
        """The seat was given back, so the player never disputed that
        afternoon: it is not in the history, and the header and the chart are
        counted over the very same registrations. The ranking agrees, and a
        profile that counted it would be the one screen out of step."""
        before = self._profile()

        cancelled = self.client.delete(
            f"/tournaments/{self.tournament_id}/registrations/me",
            headers=self.player,
        )
        self.assertIn(cancelled.status_code, (200, 204), cancelled.text)

        self._play_it()
        closed = self._finish([])
        self.assertEqual(closed.status_code, 200, closed.text)

        after = self._profile()
        self.assertEqual(after["tournamentsPlayed"], before["tournamentsPlayed"])
        self.assertEqual(after["podiums"], before["podiums"])
        self.assertEqual(after["pointsOverTime"], before["pointsOverTime"])

    def test_the_badges_come_back_empty_without_breaking_the_page(self):
        """Nothing in the platform awards an achievement yet and the table has
        no rows, so the honest answer is an empty list. It is read from the
        table all the same, and the page it feeds has to open regardless."""
        profile = self._profile()

        self.assertEqual(profile["achievements"], [])
