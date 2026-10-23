"""
@module e2e.test_player_monthly_ranking_e2e

End-to-end of `monthlyRanking` on the public profile: the real app, the real
database, no mocks. Skips when there is no Postgres, which is the case on the
pipeline runner.

The suite closes a tournament of its own and then moves its date straight in
the database, to the edges of a month, because what it has to prove is which
month a tournament lands in. The totals of every seeded player are read before
and put back afterwards, and the tournament is purged.
"""

import unittest
from datetime import datetime, timedelta

from tests.e2e.e2e_support import (
    E2ETestCase,
    database_available,
    put_under_way,
    seed_active_registrations,
    shift_tournament_dates,
    stamp,
)
from utils import datetime_utils

HAS_DATABASE = database_available()

# First place in a cup with the floor of five players. Written out so a change
# to the tables fails here instead of travelling through unnoticed.
FIRST_PLACE_POINTS_IN_A_CUP = 200
CUP_PLAYER_FLOOR = 5
GAME_OF_THE_SUITE = "magic"


def _month(moment: datetime) -> str:
    """The "YYYY-MM" a moment belongs to."""
    return moment.strftime("%Y-%m")


def _first_of_this_month() -> datetime:
    """Midnight of the first day of the current month, application clock."""
    return datetime_utils.now().replace(day=1, hour=0, minute=0, second=0, microsecond=0)


def _next_month(month: str) -> str:
    """The "YYYY-MM" after this one."""
    year, number = (int(part) for part in month.split("-"))

    return f"{year + number // 12}-{number % 12 + 1:02d}"


def _total_at(series: list, month: str) -> int:
    """What the series says the player had at the end of a month, 0 before it."""
    return next((entry["total"] for entry in series if entry["month"] == month), 0)


@unittest.skipUnless(HAS_DATABASE, "needs a live database")
class TestPlayerMonthlyRankingE2E(E2ETestCase):
    """The chart of the profile: the ranking as it stood at the end of each month"""

    snapshots_players = True

    def setUp(self):
        super().setUp()

        me = self.client.get("/players/me", headers=self.player)
        if me.status_code != 200:
            raise unittest.SkipTest("the seeded player has no profile yet")
        self.player_id = me.json()["id"]

        self.tournament_id = self.open_tournament()
        self.registration_id = self.seat_player()

        filler_ids = seed_active_registrations(self.tournament_id, CUP_PLAYER_FLOOR - 1)
        if len(filler_ids) < CUP_PLAYER_FLOOR - 1:
            raise unittest.SkipTest("not enough seeded players to reach the floor")

    def _monthly(self) -> dict:
        """`monthlyRanking` of the driven player, read without a token."""
        response = self.client.get(f"/players/{self.player_id}")
        self.assertEqual(response.status_code, 200, response.text)

        return response.json()["monthlyRanking"]

    def _start(self) -> None:
        """Move the tournament behind us and start it, as the organizer does."""
        self.move_to_the_past()
        started = put_under_way(self.client, self.organizer, self.tournament_id)
        self.assertEqual(started.status_code, 200, started.text)

    def _win_it(self) -> None:
        """Start the tournament and close it with the driven player first."""
        self._start()
        closed = self.client.post(
            f"/organizers/me/tournaments/{self.tournament_id}/finish",
            json={"placements": [{"registrationId": self.registration_id, "placement": 1}]},
            headers=self.organizer,
        )
        self.assertEqual(closed.status_code, 200, closed.text)

    def _played_at(self, moment: datetime) -> None:
        """Put the closed tournament on this date, straight in the table."""
        shift_tournament_dates(
            self.tournament_id,
            stamp(moment),
            stamp(moment + timedelta(hours=1)),
            stamp(moment - timedelta(days=1)),
        )

    def _position_in_the_ranking(self, game=None):
        """The place the ranking of today gives the driven player."""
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

    def test_the_current_month_is_the_place_the_ranking_gives_today(self):
        """The last point of the chart is today, and today the ranking is the
        authority: overall and inside the game of the suite."""
        self._win_it()

        monthly = self._monthly()
        overall = self._position_in_the_ranking()
        in_the_game = self._position_in_the_ranking(GAME_OF_THE_SUITE)
        if overall is None or in_the_game is None:
            raise unittest.SkipTest("the driven player is outside the ranking page")

        self.assertEqual(monthly["all"][-1]["month"], _month(datetime_utils.now()))
        self.assertEqual(monthly["all"][-1]["position"], overall)
        self.assertEqual(monthly["games"][GAME_OF_THE_SUITE][-1]["position"], in_the_game)

    def test_the_months_run_without_a_gap_and_add_up(self):
        """Two months back and nothing since: the month in between is a row,
        with zero points and the same total, and every total is the sum of
        the points before it."""
        self._win_it()
        self._played_at((_first_of_this_month() - timedelta(days=40)).replace(day=15, hour=14))

        for series in [self._monthly()["all"], *self._monthly()["games"].values()]:
            months = [entry["month"] for entry in series]
            self.assertEqual(months[-1], _month(datetime_utils.now()))
            for previous, current in zip(months, months[1:]):
                self.assertEqual(current, _next_month(previous), months)

            running = 0
            for entry in series:
                running += entry["points"]
                self.assertEqual(entry["total"], running, series)

    def test_the_last_evening_of_a_month_belongs_to_that_month(self):
        """23:30 on the last day is still that month: the cut is the first
        instant of the next one, not the start of the last day."""
        before = self._monthly()["all"]
        last_evening = _first_of_this_month() - timedelta(minutes=30)

        self._win_it()
        self._played_at(last_evening)

        self.assertEqual(
            _total_at(self._monthly()["all"], _month(last_evening)),
            _total_at(before, _month(last_evening)) + FIRST_PLACE_POINTS_IN_A_CUP,
        )

    def test_midnight_of_the_first_belongs_to_the_new_month(self):
        """00:00 of the 1st is the new month, and the month before it does not
        see those points."""
        before = self._monthly()["all"]
        midnight = _first_of_this_month()
        month_before = _month(midnight - timedelta(days=1))

        self._win_it()
        self._played_at(midnight)

        after = self._monthly()["all"]
        self.assertEqual(_total_at(after, month_before), _total_at(before, month_before))
        self.assertEqual(
            _total_at(after, _month(midnight)),
            _total_at(before, _month(midnight)) + FIRST_PLACE_POINTS_IN_A_CUP,
        )

    def test_a_tournament_still_under_way_moves_nothing(self):
        """Only a finished tournament counts, as in the ranking."""
        before = self._monthly()

        self._start()

        self.assertEqual(self._monthly(), before)

    def test_the_games_are_the_slices_the_profile_lists(self):
        """One series per game the player has points in, keyed like
        `positions`, and none for a game they never scored at."""
        self._win_it()

        response = self.client.get(f"/players/{self.player_id}")
        profile = response.json()

        self.assertEqual(
            set(profile["monthlyRanking"]["games"]),
            {row["game"] for row in profile["positions"] if row["game"]},
        )
        self.assertIn(GAME_OF_THE_SUITE, profile["monthlyRanking"]["games"])
