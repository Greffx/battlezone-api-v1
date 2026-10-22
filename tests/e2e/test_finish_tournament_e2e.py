"""
@module e2e.test_finish_tournament_e2e

End-to-end of the organizer closing a tournament and what it pays: the ranking
points landing on the score of the player and the coins landing on their
balance. The real app, the real database, no mocks. Skips when there is no
Postgres, which is the case on the pipeline runner.

The totals of every seeded player are read before and put back afterwards, so
a run of this suite leaves the development database as it found it.
"""

import unittest
from datetime import timedelta
from typing import Optional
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
    player_totals,
    purge_tournament,
    put_under_way,
    restore_player_totals,
    seed_active_registrations,
    shift_tournament_dates,
    snapshot_player_totals,
    tournament_payload,
)
from utils import datetime_utils
from utils.sql_db_utils import DbUtils

HAS_DATABASE = database_available()

# The tournament of this suite is a cup, which doubles the base of every
# placement: first place is worth 100 x 2. The expected gain is written out
# instead of imported from the domain, so a change to the table of points
# fails this test instead of travelling through it unnoticed.
FIRST_PLACE_POINTS_IN_A_CUP = 200
CUP_RANKING_POINTS = [
    {"placement": 1, "points": 200, "coins": 45},
    {"placement": 2, "points": 140, "coins": 35},
    {"placement": 3, "points": 100, "coins": 30},
    {"placement": 4, "points": 70, "coins": 25},
    {"placement": 5, "points": 50, "coins": 23},
]

# Coins, written out for the same reason. A cup weighs 2.0, so turning up is
# worth 10 x 2, and first place adds the flat bonus of 25 on top.
PARTICIPATION_COINS_IN_A_CUP = 20
FIRST_PLACE_COINS_IN_A_CUP = 45

# A cup pays nothing below five players, and the suite drives one account.
# The rest of the field is seeded straight through SQL, because every filler
# player would otherwise need an account and a password of its own. The shared
# payload opens eight seats, so the whole floor fits.
CUP_PLAYER_FLOOR = 5


def registration_award(registration_id: int) -> Optional[dict]:
    """What one registration was credited, straight from the database.

    Args:
        registration_id (int): registration to read
    Returns:
        Optional[dict]: `placement`, `points_awarded` and `coins_awarded`, or
            None when there is no such registration
    """
    connection = DbUtils.connect()

    try:
        with connection.cursor() as cur:
            cur.execute(
                """
                SELECT placement, points_awarded, coins_awarded
                FROM registration
                WHERE id = %(id)s
                """,
                {"id": registration_id},
            )
            row = cur.fetchone()

            return dict(row) if row else None
    finally:
        connection.close()


@unittest.skipUnless(HAS_DATABASE, "needs a live database")
class TestFinishTournamentE2E(TestCase):
    """The organizer closes the tournament and the standings become totals"""

    def setUp(self):
        self.client = TestClient(app)
        self.organizer = auth_header(ORGANIZER_EMAIL)
        self.player = auth_header(PLAYER_EMAIL)
        self.tournament_id = None
        self.totals_before = snapshot_player_totals()

        company_id = active_company_id()
        if company_id is None:
            raise unittest.SkipTest("the seeded organizer has no active company")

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

        # The cup floor, minus the player this suite drives.
        self.filler_ids = seed_active_registrations(
            self.tournament_id, CUP_PLAYER_FLOOR - 1
        )
        if len(self.filler_ids) < CUP_PLAYER_FLOOR - 1:
            raise unittest.SkipTest("not enough seeded players to reach the floor")

        self.before = player_totals(PLAYER_EMAIL)

    def tearDown(self):
        restore_player_totals(self.totals_before)

        if self.tournament_id:
            purge_tournament(self.tournament_id)

    def _move_to_the_past(self) -> None:
        """Put the tournament two days behind, so its dates are all over.

        The API refuses to create a tournament that started, which is right,
        and the standings of a tournament are typed after it was played. The
        dates alone never make it closable: that takes the start, and what
        they clear is the two date requirements of the start route.
        """
        now = datetime_utils.now()
        shift_tournament_dates(
            self.tournament_id,
            (now - timedelta(days=2)).strftime("%Y-%m-%dT%H:%M:%S"),
            (now - timedelta(days=2) + timedelta(hours=6)).strftime("%Y-%m-%dT%H:%M:%S"),
            (now - timedelta(days=3)).strftime("%Y-%m-%dT%H:%M:%S"),
        )

    def _play_it(self) -> None:
        """Walk the afternoon the organizer walks, up to the standings.

        The dates go behind us, the field is ticked in and the start is
        pressed: a tournament reading `in_progress`, which is the one state
        whose standings can be typed. Every test here whose subject is what
        closing pays starts from this, because the clock stopped being able
        to say an afternoon happened.
        """
        self._move_to_the_past()

        started = self._start_it()

        self.assertEqual(started.status_code, 200, started.text)

    def _finish(self, placements: list) -> Response:
        """Call the closing route with these standings."""
        return self.client.post(
            f"/organizers/me/tournaments/{self.tournament_id}/finish",
            json={"placements": placements},
            headers=self.organizer,
        )

    def _win_it(self) -> Response:
        """Close the tournament with the driven player in first place."""
        return self._finish([{"registrationId": self.registration_id, "placement": 1}])

    def _move_to_right_now(self) -> None:
        """Put the tournament around the clock, so it may be started.

        The dates alone no longer make it "in progress": they only clear the
        two date requirements of the start. Moving them is still the only way
        to get there, because the API rightly refuses to create a tournament
        that already began.
        """
        now = datetime_utils.now()
        shift_tournament_dates(
            self.tournament_id,
            (now - timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%S"),
            (now + timedelta(hours=5)).strftime("%Y-%m-%dT%H:%M:%S"),
            (now - timedelta(days=2)).strftime("%Y-%m-%dT%H:%M:%S"),
        )

    def _start_it(self) -> Response:
        """Check the whole field in and put the tournament under way.

        The two routes in the order the organizer uses them on the day: tick
        every name on the screen, then press start. The start refuses while
        one player is missing a check-in, so the batch is not a convenience
        here, it is what makes the start reachable at all. The field is read
        from the database rather than remembered, so a player who gave the
        seat back is left out of the check-in instead of failing the batch.
        """
        return put_under_way(self.client, self.organizer, self.tournament_id)

    def _my_row(self) -> dict:
        """The row of this tournament in the player's own registration list."""
        response = self.client.get("/players/me/registrations", headers=self.player)
        self.assertEqual(response.status_code, 200, response.text)
        mine = [
            item
            for item in response.json()["items"]
            if item["tournamentId"] == self.tournament_id
        ]
        self.assertEqual(len(mine), 1, response.text)

        return mine[0]

    def test_finishing_pays_the_ranking_points_of_the_standings(self):
        """The whole point: first place in a cup is worth 200 on the score"""
        self._play_it()

        response = self._win_it()

        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["status"], "finished")
        self.assertEqual(response.json()["storedStatus"], "finished")
        self.assertEqual(
            player_totals(PLAYER_EMAIL)["score"],
            self.before["score"] + FIRST_PLACE_POINTS_IN_A_CUP,
        )

    def test_finishing_pays_the_coins_of_the_placement(self):
        """Winning a cup is 20 coins for playing plus the 25 of first place"""
        self._play_it()

        response = self._win_it()

        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(
            player_totals(PLAYER_EMAIL)["coins"],
            self.before["coins"] + FIRST_PLACE_COINS_IN_A_CUP,
        )

    def test_the_registration_records_what_it_earned(self):
        """The ranking is summed from these two columns, so they are written"""
        self._play_it()

        self._win_it()

        self.assertEqual(
            registration_award(self.registration_id),
            {
                "placement": 1,
                "points_awarded": FIRST_PLACE_POINTS_IN_A_CUP,
                "coins_awarded": FIRST_PLACE_COINS_IN_A_CUP,
            },
        )

    def test_a_player_who_played_without_placing_banks_the_coins_anyway(self):
        """Coins are paid for turning up, and only the top five score points"""
        self._play_it()

        self._win_it()

        self.assertEqual(
            registration_award(self.filler_ids[0]),
            {
                "placement": None,
                "points_awarded": 0,
                "coins_awarded": PARTICIPATION_COINS_IN_A_CUP,
            },
        )

    def test_finishing_writes_the_placement_on_the_registration(self):
        """The organizer screen reads the standings back from the registrations"""
        self._play_it()

        self._win_it()

        registrations = self.client.get(
            f"/organizers/me/tournaments/{self.tournament_id}/registrations",
            headers=self.organizer,
        )

        self.assertEqual(registrations.status_code, 200, registrations.text)
        placed = [
            item for item in registrations.json() if item["id"] == self.registration_id
        ]
        self.assertEqual(placed[0]["placement"], 1)

    def test_finishing_twice_pays_nothing_the_second_time(self):
        """A double click cannot hand the same player 400 points"""
        self._play_it()

        first = self._win_it()
        again = self._win_it()

        self.assertEqual(first.status_code, 200, first.text)
        self.assertEqual(again.status_code, 409, again.text)
        after = player_totals(PLAYER_EMAIL)
        self.assertEqual(
            after["score"], self.before["score"] + FIRST_PLACE_POINTS_IN_A_CUP
        )
        self.assertEqual(
            after["coins"], self.before["coins"] + FIRST_PLACE_COINS_IN_A_CUP
        )

    def test_an_open_tournament_cannot_be_finished(self):
        """The dates were left alone: nobody has played this one yet"""
        response = self._win_it()

        self.assertEqual(response.status_code, 409, response.text)
        self.assertEqual(player_totals(PLAYER_EMAIL), self.before)

    def test_a_tournament_nobody_started_cannot_be_finished(self):
        """Dates two days behind it, and still nothing to type.

        This used to be the happy path of this suite, and it is a refusal
        now: the afternoon was a plan, and nobody confirmed it happened. The
        tournament does not become unreachable for it — the start is still
        open on it, which is the step this test leaves out on purpose — so
        the organizer of a day that really was played is two clicks away from
        the standings, and nothing pays points over an afternoon that never
        took place.
        """
        self._move_to_the_past()

        response = self._win_it()

        self.assertEqual(response.status_code, 409, response.text)
        self.assertEqual(player_totals(PLAYER_EMAIL), self.before)

    def test_a_player_who_gave_the_seat_back_cannot_be_placed(self):
        """Somebody who cancelled did not play, so there is nothing to pay.

        The seat goes back before the start, which is the order of a real
        afternoon, and it also keeps this test about the placement: on a
        tournament nobody started the refusal would come from the state and
        prove nothing about who may be given a place.
        """
        cancelled = self.client.delete(
            f"/tournaments/{self.tournament_id}/registrations/me",
            headers=self.player,
        )
        self.assertIn(cancelled.status_code, (200, 204), cancelled.text)
        self._play_it()

        response = self._win_it()

        self.assertEqual(response.status_code, 409, response.text)
        self.assertEqual(player_totals(PLAYER_EMAIL), self.before)

    def test_an_empty_list_closes_the_tournament_and_pays_no_points(self):
        """A tournament nobody scored in is still a tournament that ended"""
        self._play_it()

        response = self._finish([])

        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["storedStatus"], "finished")
        after = player_totals(PLAYER_EMAIL)
        self.assertEqual(after["score"], self.before["score"])
        self.assertEqual(after["wins"], self.before["wins"])

    def test_an_empty_list_still_pays_the_coins_of_the_whole_field(self):
        """Nobody placed, and they all still turned up"""
        self._play_it()

        self._finish([])

        self.assertEqual(
            player_totals(PLAYER_EMAIL)["coins"],
            self.before["coins"] + PARTICIPATION_COINS_IN_A_CUP,
        )

    def test_the_public_detail_tells_the_player_what_the_places_are_worth(self):
        """What the registration screen shows before the player signs up"""
        response = self.client.get(f"/tournaments/{self.tournament_id}")

        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["rankingPoints"], CUP_RANKING_POINTS)

    def test_the_public_detail_tells_the_rest_of_the_field_what_it_earns(self):
        """The rows stop at the fifth place, and the field does not.

        The same number this suite watches land on the balance when the
        tournament is closed, promised up front on the registration screen.
        """
        response = self.client.get(f"/tournaments/{self.tournament_id}")

        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(
            response.json()["participationCoins"], PARTICIPATION_COINS_IN_A_CUP
        )
        # And the floor that qualifies it, so the screen never promises a
        # payment a four-player cup will not make.
        self.assertEqual(response.json()["minPlayersToScore"], CUP_PLAYER_FLOOR)

    def test_my_registrations_shows_what_the_tournament_paid(self):
        """The result the organizer typed has to reach the player who earned
        it. Everything is written on the registration row the moment the
        tournament closes, and until this endpoint published it the player had
        no way to read their own placement back."""
        self._play_it()

        self._win_it()

        row = self._my_row()
        self.assertEqual(row["placement"], 1)
        self.assertEqual(row["pointsAwarded"], FIRST_PLACE_POINTS_IN_A_CUP)
        self.assertEqual(row["coinsAwarded"], FIRST_PLACE_COINS_IN_A_CUP)
        self.assertEqual(row["tournament"]["status"], "finished")

    def test_my_registrations_has_no_result_before_the_tournament_closes(self):
        """A tournament nobody closed yet owes the player nothing, and the row
        says so with a null placement and two zeroes instead of disappearing:
        the player signed up and the screen has to keep showing it."""
        row = self._my_row()

        self.assertIsNone(row["placement"])
        self.assertEqual(row["pointsAwarded"], 0)
        self.assertEqual(row["coinsAwarded"], 0)

    def test_my_registrations_reads_the_effective_status_of_the_tournament(self):
        """The screen decides between a result and "aguardando" from this
        field, so it has to carry what the tournament really is.

        Two facts in one test, because they are the change. Moving the dates
        over the start is no longer enough: the row reads `closed` while the
        clock alone has moved, which is what stops the list from announcing a
        tournament as under way when the organizer never started it. The same
        row reads `in_progress` the moment the start route is called.
        """
        self._move_to_right_now()

        self.assertEqual(self._my_row()["tournament"]["status"], "closed")

        started = self._start_it()

        self.assertEqual(started.status_code, 200, started.text)
        self.assertEqual(self._my_row()["tournament"]["status"], "in_progress")

    def test_my_registrations_does_not_publish_the_coin_balance(self):
        """The balance a player accumulated was taken out of shared payloads
        on purpose, and the read behind this list still joins `p.coins` to
        build the player. What belongs here is the gain of this one
        tournament, never the wallet."""
        self._play_it()

        self._win_it()

        row = self._my_row()
        self.assertEqual(
            sorted(row),
            [
                "coinsAwarded",
                "heldUntil",
                "id",
                "placement",
                "playerId",
                "pointsAwarded",
                "registeredAt",
                "status",
                "tournament",
                "tournamentId",
            ],
        )
        self.assertNotIn("coins", row["tournament"])


@unittest.skipUnless(HAS_DATABASE, "needs a live database")
class TestFinishBelowTheFloorE2E(TestCase):
    """A turnout under the floor of its category mints nothing at all"""

    def setUp(self):
        self.client = TestClient(app)
        self.organizer = auth_header(ORGANIZER_EMAIL)
        self.player = auth_header(PLAYER_EMAIL)
        self.tournament_id = None
        self.totals_before = snapshot_player_totals()

        company_id = active_company_id()
        if company_id is None:
            raise unittest.SkipTest("the seeded organizer has no active company")

        created = self.client.post(
            "/organizers/me/tournaments",
            json=tournament_payload(company_id),
            headers=self.organizer,
        )
        self.assertEqual(created.status_code, 201, created.text)
        self.tournament_id = created.json()["id"]

        self.client.post(
            f"/organizers/me/tournaments/{self.tournament_id}/publish",
            headers=self.organizer,
        )
        registered = self.client.post(
            f"/tournaments/{self.tournament_id}/registrations",
            headers=self.player,
        )
        self.registration_id = registered.json()["id"]

        now = datetime_utils.now()
        shift_tournament_dates(
            self.tournament_id,
            (now - timedelta(days=2)).strftime("%Y-%m-%dT%H:%M:%S"),
            (now - timedelta(days=2) + timedelta(hours=6)).strftime("%Y-%m-%dT%H:%M:%S"),
            (now - timedelta(days=3)).strftime("%Y-%m-%dT%H:%M:%S"),
        )

        # A tournament of one player is still a tournament that was played,
        # and every test here closes it: the one seat checks in and the start
        # is pressed, because the standings of a tournament nobody started
        # cannot be typed whatever its dates say.
        started = put_under_way(self.client, self.organizer, self.tournament_id)
        self.assertEqual(started.status_code, 200, started.text)

        self.before = player_totals(PLAYER_EMAIL)

    def tearDown(self):
        restore_player_totals(self.totals_before)

        if self.tournament_id:
            purge_tournament(self.tournament_id)

    def test_a_cup_of_one_player_pays_neither_points_nor_coins(self):
        """Nobody can mint a shop balance by closing a tournament of friends"""
        response = self.client.post(
            f"/organizers/me/tournaments/{self.tournament_id}/finish",
            json={"placements": [
                {"registrationId": self.registration_id, "placement": 1}
            ]},
            headers=self.organizer,
        )

        self.assertEqual(response.status_code, 200, response.text)
        after = player_totals(PLAYER_EMAIL)
        self.assertEqual(after["score"], self.before["score"])
        self.assertEqual(after["coins"], self.before["coins"])
        self.assertEqual(
            registration_award(self.registration_id),
            {"placement": 1, "points_awarded": 0, "coins_awarded": 0},
        )

    def test_the_champion_of_a_small_cup_still_takes_the_win(self):
        """They did win it: the turnout only decides what it was worth"""
        self.client.post(
            f"/organizers/me/tournaments/{self.tournament_id}/finish",
            json={"placements": [
                {"registrationId": self.registration_id, "placement": 1}
            ]},
            headers=self.organizer,
        )

        self.assertEqual(
            player_totals(PLAYER_EMAIL)["wins"], self.before["wins"] + 1
        )

    def test_my_registrations_shows_a_placement_that_paid_nothing(self):
        """Below the floor of its category the tournament pays neither points
        nor coins, and the player still placed. Two zeroes next to a real
        placement is the honest answer, and the screen must be able to print
        "1st place, 0 points" rather than read the row as unfinished."""
        self.client.post(
            f"/organizers/me/tournaments/{self.tournament_id}/finish",
            json={"placements": [
                {"registrationId": self.registration_id, "placement": 1}
            ]},
            headers=self.organizer,
        )

        response = self.client.get("/players/me/registrations", headers=self.player)
        mine = [
            item
            for item in response.json()["items"]
            if item["tournamentId"] == self.tournament_id
        ]
        self.assertEqual(len(mine), 1, response.text)
        self.assertEqual(mine[0]["placement"], 1)
        self.assertEqual(mine[0]["pointsAwarded"], 0)
        self.assertEqual(mine[0]["coinsAwarded"], 0)
        self.assertEqual(mine[0]["tournament"]["status"], "finished")
