"""
@module e2e.test_tournament_coins_e2e

End-to-end of the coin economy: the real app, the real database, no mocks.
Skips when there is no Postgres, which is the case on the pipeline runner.

Coins are the currency of the profile shop, and they are deliberately not a
second leaderboard. Ranking points go to the top five of a field that reached
the floor of its category; coins go to everybody who actually played, and the
placement only adds a flat bonus on top. These tests exist so that the two
economies cannot quietly be merged back into one: a player who finished
eighth still leaves with something, and a casual night — the one category with
no turnout floor — still pays.

The other half of the design is who a coin can belong to. Only a player has a
balance: the organizer running the tournament has no `player` row at all, and
nothing in the closing transaction can create one. That is held up by the
shape of the data rather than by an explicit check, which is exactly why it
is worth pinning down here before somebody "fixes" the design by handing the
organizer a zeroed balance.

The totals of every seeded player are read before and put back afterwards,
and every tournament the suite creates is deleted, so a run leaves the
development database as it found it.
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

# Naive local time, which is what the tournament date columns hold.
STAMP = "%Y-%m-%dT%H:%M:%S"

# Written out instead of imported from the domain, so a change to the base,
# to the weights or to the podium bonus fails this test instead of travelling
# through it unnoticed. A cup weighs 2.0: turning up is worth 10 x 2, and
# first place adds the flat bonus of 25.
CUP_PARTICIPATION_COINS = 20
CUP_FIRST_PLACE_COINS = 45

# A casual night weighs 0.5, and half a coin rounds up the same way half a
# ranking point does: 10 x 0.5 is 5 for turning up, 30 for winning it.
CASUAL_PARTICIPATION_COINS = 5
CASUAL_FIRST_PLACE_COINS = 30

# And what the same casual win is worth in the ranking: 100 x 0.5.
CASUAL_FIRST_PLACE_POINTS = 50

# A cup pays nothing below five players. The suite drives one account and
# seats the rest straight through SQL, because every filler player would
# otherwise need an account and a password of its own. Five fillers put the
# field one over the floor, which is what leaves the driven player outside
# the top five once the fillers take every rewarded place.
CUP_PODIUM_PLAYERS = 5


def players_with_no_registration(tournament_id: int) -> list[dict]:
    """Totals of every player who is not in this tournament at all.

    Closing a tournament writes to the `player` table, and the statement that
    does it is driven by a list of awards. A bug that paid the whole table
    instead of the field would still make every assertion about the players
    who played pass, so the ones who stayed home are read as well.

    Args:
        tournament_id (int): tournament being closed
    Returns:
        list[dict]: `id`, `score`, `wins` and `coins` per uninvolved player
    """
    connection = DbUtils.connect()

    try:
        with connection.cursor() as cur:
            cur.execute(
                """
                SELECT p.id, p.score, p.wins, p.coins
                FROM player p
                WHERE NOT EXISTS (
                    SELECT 1
                    FROM registration r
                    WHERE r.tournament_id = %(tournament_id)s
                      AND r.player_id = p.id
                )
                ORDER BY p.id
                """,
                {"tournament_id": tournament_id},
            )

            return [dict(row) for row in cur.fetchall()]
    finally:
        connection.close()


@unittest.skipUnless(HAS_DATABASE, "needs a live database")
class TestTournamentCoinsE2E(TestCase):
    """What a closed cup pays into the coin balance, and to whom"""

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

        # Enough fillers to fill every rewarded place, which leaves the
        # driven player in the field and out of the money.
        self.filler_ids = seed_active_registrations(
            self.tournament_id, CUP_PODIUM_PLAYERS
        )
        if len(self.filler_ids) < CUP_PODIUM_PLAYERS:
            raise unittest.SkipTest("not enough seeded players to fill the podium")

        self.uninvolved_before = players_with_no_registration(self.tournament_id)
        if not self.uninvolved_before:
            raise unittest.SkipTest("every seeded player is in the tournament")

        self.before = player_totals(PLAYER_EMAIL)

    def tearDown(self):
        restore_player_totals(self.totals_before)

        if self.tournament_id:
            purge_tournament(self.tournament_id)

    def _play_it(self) -> None:
        """Run the afternoon, so there is something to pay for.

        The API refuses to create a tournament that started, which is right,
        so the dates are moved behind us first. They are not what makes it
        payable, though: a tournament only pays when the organizer closes it,
        and only a tournament they started can be closed. The field is ticked
        in and the start is pressed, which is the day as the store lives it.
        """
        now = datetime_utils.now()
        shift_tournament_dates(
            self.tournament_id,
            (now - timedelta(days=2)).strftime(STAMP),
            (now - timedelta(days=2) + timedelta(hours=6)).strftime(STAMP),
            (now - timedelta(days=3)).strftime(STAMP),
        )

        started = put_under_way(self.client, self.organizer, self.tournament_id)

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

    def _fillers_take_the_podium(self) -> Response:
        """Close the tournament with every rewarded place taken by a filler."""
        return self._finish(
            [
                {"registrationId": registration_id, "placement": placement}
                for placement, registration_id in enumerate(self.filler_ids, start=1)
            ]
        )

    def _my_standing(self, headers: dict) -> Response:
        """Read the standing the navbar shows for an account."""
        return self.client.get("/players/me", headers=headers)

    def test_finishing_credits_the_coins_on_the_balance_the_shop_reads(self):
        """The whole point: a closed tournament is what mints shop currency"""
        self._play_it()

        response = self._win_it()

        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(
            player_totals(PLAYER_EMAIL)["coins"],
            self.before["coins"] + CUP_FIRST_PLACE_COINS,
        )

    def test_the_player_reads_the_new_balance_back_from_the_api(self):
        """A balance only in the database is a balance the shop cannot spend"""
        self._play_it()
        self._win_it()

        standing = self._my_standing(self.player)

        self.assertEqual(standing.status_code, 200, standing.text)
        self.assertEqual(
            standing.json()["coins"], self.before["coins"] + CUP_FIRST_PLACE_COINS
        )

    def test_a_player_outside_the_top_five_is_still_paid_for_turning_up(self):
        """Coins are a reward for playing on a Tuesday, not a second ranking"""
        self._play_it()

        response = self._fillers_take_the_podium()

        self.assertEqual(response.status_code, 200, response.text)
        after = player_totals(PLAYER_EMAIL)
        self.assertEqual(after["coins"], self.before["coins"] + CUP_PARTICIPATION_COINS)
        # The same player scored nothing, which is the difference being drawn.
        self.assertEqual(after["score"], self.before["score"])

    def test_a_player_who_never_signed_up_is_paid_nothing(self):
        """Coins come from having played, so the field is the whole payroll"""
        self._play_it()

        self._win_it()

        self.assertEqual(
            players_with_no_registration(self.tournament_id), self.uninvolved_before
        )

    def test_finishing_twice_does_not_credit_the_coins_twice(self):
        """A double click cannot mint a second balance out of one afternoon"""
        self._play_it()

        first = self._win_it()
        again = self._win_it()

        self.assertEqual(first.status_code, 200, first.text)
        # The conditional update wrote nothing the second time, and the
        # service reads that as a tournament already closed.
        self.assertEqual(again.status_code, 409, again.text)
        self.assertEqual(
            player_totals(PLAYER_EMAIL)["coins"],
            self.before["coins"] + CUP_FIRST_PLACE_COINS,
        )

    def test_the_organizer_who_ran_it_is_paid_no_coins(self):
        """A store owner must not be able to pay themselves by closing events"""
        self.assertIsNone(player_totals(ORGANIZER_EMAIL))
        self._play_it()

        self._win_it()

        # None, not a zeroed balance: the account has no `player` row, and
        # closing a tournament must not be able to bring one into existence.
        self.assertIsNone(player_totals(ORGANIZER_EMAIL))

    def test_an_organizer_has_no_coin_balance_to_read(self):
        """Not having a balance is a different answer from having zero"""
        response = self._my_standing(self.organizer)

        self.assertEqual(response.status_code, 404, response.text)

    def test_an_organizer_cannot_join_the_field_that_gets_paid(self):
        """The only door into the payroll is a registration, and it is shut"""
        response = self.client.post(
            f"/tournaments/{self.tournament_id}/registrations",
            headers=self.organizer,
        )

        self.assertEqual(response.status_code, 403, response.text)


@unittest.skipUnless(HAS_DATABASE, "needs a live database")
class TestCasualTournamentCoinsE2E(TestCase):
    """The one category with no turnout floor, and the smallest field there is"""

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
            json=tournament_payload(company_id, category="casual", entryFee=0),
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

        now = datetime_utils.now()
        shift_tournament_dates(
            self.tournament_id,
            (now - timedelta(days=2)).strftime(STAMP),
            (now - timedelta(days=2) + timedelta(hours=6)).strftime(STAMP),
            (now - timedelta(days=3)).strftime(STAMP),
        )

        # The night was played, and only the organizer can say so: every test
        # here closes the tournament, and closing one that was never started
        # is refused. The single player checks in and the start is pressed,
        # which is the whole afternoon of a casual night.
        started = put_under_way(self.client, self.organizer, self.tournament_id)
        self.assertEqual(started.status_code, 200, started.text)

        self.before = player_totals(PLAYER_EMAIL)

    def tearDown(self):
        restore_player_totals(self.totals_before)

        if self.tournament_id:
            purge_tournament(self.tournament_id)

    def _finish(self, placements: list) -> Response:
        """Call the closing route with these standings."""
        return self.client.post(
            f"/organizers/me/tournaments/{self.tournament_id}/finish",
            json={"placements": placements},
            headers=self.organizer,
        )

    def test_a_single_player_casual_night_pays_no_points_and_pays_coins(self):
        """The distinction itself: nobody scored, and the evening still paid"""
        response = self._finish([])

        self.assertEqual(response.status_code, 200, response.text)
        after = player_totals(PLAYER_EMAIL)
        self.assertEqual(after["score"], self.before["score"])
        self.assertEqual(
            after["coins"], self.before["coins"] + CASUAL_PARTICIPATION_COINS
        )

    def test_a_casual_night_has_no_turnout_floor_so_its_winner_also_scores(self):
        """A weeknight with whoever shows up counts: only floored categories refuse"""
        response = self._finish(
            [{"registrationId": self.registration_id, "placement": 1}]
        )

        self.assertEqual(response.status_code, 200, response.text)
        after = player_totals(PLAYER_EMAIL)
        self.assertEqual(
            after["score"], self.before["score"] + CASUAL_FIRST_PLACE_POINTS
        )
        self.assertEqual(
            after["coins"], self.before["coins"] + CASUAL_FIRST_PLACE_COINS
        )

    def test_the_organizer_of_a_casual_night_is_paid_nothing_either(self):
        """No category, however small, opens a balance for the account running it"""
        self._finish([{"registrationId": self.registration_id, "placement": 1}])

        self.assertIsNone(player_totals(ORGANIZER_EMAIL))
