"""
@module e2e.test_start_tournament_e2e

End-to-end of the organizer putting a tournament under way, against the real
app and the real database, with no mocks. Skips when there is no Postgres,
which is the case on the pipeline runner.

`in_progress` used to be derived from the clock, so there was no transition to
test: the hour of the day moved a tournament on by itself, whether or not a
single player had turned up. It is a stored status now, written by one route
that checks four things first — the sign-ups are closed, the start time has
come, somebody signed up, and every one of them checked in.

The suite also walks the whole afternoon the way the organizer does: sign up,
check the field in with the batch route, start, close. Closing pays ranking
points and coins for real, so the totals of every seeded player are read
before and put back afterwards, and every tournament created here is deleted.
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
    STRANGER_EMAIL,
    active_company_id,
    auth_header,
    create_stranger_organizer,
    database_available,
    delete_stranger_organizer,
    player_totals,
    purge_tournament,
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

# A cup pays nothing below five players and the suite drives one account, so
# the rest of the field is seeded straight through SQL. The shared payload
# opens eight seats, which is room enough.
CUP_PLAYER_FLOOR = 5

# First place in a cup, written out rather than imported, so a change to the
# table of points fails the test instead of travelling through it.
FIRST_PLACE_POINTS_IN_A_CUP = 200


def stored_status(tournament_id: int) -> str:
    """The status column of a tournament, read straight from the database.

    The point of the whole change is that `in_progress` is written and not
    derived, and only the column can prove it.

    Args:
        tournament_id (int): tournament to read
    Returns:
        str: contents of the status column
    """
    connection = DbUtils.connect()

    try:
        with connection.cursor() as cur:
            cur.execute(
                "SELECT status FROM tournament WHERE id = %(id)s", {"id": tournament_id}
            )

            return cur.fetchone()["status"]
    finally:
        connection.close()


@unittest.skipUnless(HAS_DATABASE, "needs a live database")
class TestStartTournamentE2E(TestCase):
    """The organizer starts the tournament, and only then is it under way"""

    @classmethod
    def setUpClass(cls):
        create_stranger_organizer()

    @classmethod
    def tearDownClass(cls):
        delete_stranger_organizer()

    def setUp(self):
        self.client = TestClient(app)
        self.organizer = auth_header(ORGANIZER_EMAIL)
        self.stranger = auth_header(STRANGER_EMAIL)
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

        self.filler_ids = seed_active_registrations(
            self.tournament_id, CUP_PLAYER_FLOOR - 1
        )
        if len(self.filler_ids) < CUP_PLAYER_FLOOR - 1:
            raise unittest.SkipTest("not enough seeded players to reach the floor")

        self.field = [self.registration_id] + self.filler_ids

    def tearDown(self):
        restore_player_totals(self.totals_before)

        if self.tournament_id:
            purge_tournament(self.tournament_id)

    def _reschedule(
        self, *, starts_in: timedelta, ends_in: timedelta, closes_in: timedelta
    ) -> None:
        """Move the dates of the tournament, relative to the application clock.

        The API refuses to create a tournament that already started and to
        publish one whose deadline has passed, both rightly, so a valid
        tournament moved afterwards is the only way to reach the day of the
        event without weakening either rule.
        """
        now = datetime_utils.now()
        shift_tournament_dates(
            self.tournament_id,
            (now + starts_in).strftime(STAMP),
            (now + ends_in).strftime(STAMP),
            (now + closes_in).strftime(STAMP),
        )

    def _make_it_the_day(self) -> None:
        """Put the start an hour behind and the end ahead: the event is now."""
        self._reschedule(
            starts_in=-timedelta(hours=1),
            ends_in=timedelta(hours=5),
            closes_in=-timedelta(hours=2),
        )

    def _check_in(self, registration_ids: list) -> Response:
        """Check this selection of registrations in, in one request."""
        return self.client.post(
            f"/organizers/me/tournaments/{self.tournament_id}/registrations/check-in",
            json={"registrationIds": registration_ids},
            headers=self.organizer,
        )

    def _start(self, headers: dict = None) -> Response:
        """Call the start route, as the owner unless told otherwise."""
        return self.client.post(
            f"/organizers/me/tournaments/{self.tournament_id}/start",
            headers=headers or self.organizer,
        )

    def _detail(self) -> dict:
        """Read the tournament back, derived status and stored status both."""
        response = self.client.get(
            f"/organizers/me/tournaments/{self.tournament_id}", headers=self.organizer
        )
        self.assertEqual(response.status_code, 200, response.text)

        return response.json()

    def _refusal(self, response: Response) -> dict:
        """The resultData of a refused start."""
        self.assertEqual(response.status_code, 409, response.text)

        return response.json()["resultData"]

    def test_the_whole_afternoon_from_signing_up_to_the_points(self):
        """The flow the organizer really walks, in the order they walk it.

        Sign up, tick every name on the screen, start, close. Each step is a
        gate for the next: the start is refused while one player is missing a
        check-in, and the close is what pays the points. Nothing here is
        derived — the column says `in_progress` between the start and the
        close, and `finished` after it, with the player's score to prove the
        last step really ran.
        """
        self._make_it_the_day()

        checked_in = self._check_in(self.field)
        self.assertEqual(checked_in.status_code, 200, checked_in.text)
        self.assertEqual(
            sorted(entry["id"] for entry in checked_in.json()["checkedIn"]),
            sorted(self.field),
        )

        started = self._start()
        self.assertEqual(started.status_code, 200, started.text)
        self.assertEqual(started.json()["status"], "in_progress")
        self.assertEqual(started.json()["storedStatus"], "in_progress")
        self.assertEqual(stored_status(self.tournament_id), "in_progress")

        before = player_totals(PLAYER_EMAIL)
        finished = self.client.post(
            f"/organizers/me/tournaments/{self.tournament_id}/finish",
            json={"placements": [{"registrationId": self.registration_id, "placement": 1}]},
            headers=self.organizer,
        )

        self.assertEqual(finished.status_code, 200, finished.text)
        self.assertEqual(finished.json()["storedStatus"], "finished")
        self.assertEqual(
            player_totals(PLAYER_EMAIL)["score"],
            before["score"] + FIRST_PLACE_POINTS_IN_A_CUP,
        )

    def test_the_clock_passing_the_start_does_not_start_it(self):
        """The rule the whole change rests on, end to end.

        The start time is an hour behind, the sign-ups are shut, and the
        tournament is `closed` on both fields with `open` in the column. It
        used to read `in_progress` here, said by nothing but the hour.
        """
        self._make_it_the_day()

        detail = self._detail()

        self.assertEqual(detail["status"], "closed")
        self.assertEqual(detail["storedStatus"], "open")
        self.assertEqual(stored_status(self.tournament_id), "open")

    def test_a_tournament_whose_hour_passed_keeps_the_start_available(self):
        """Nobody started it and nobody closed it, and it must not vanish.

        Its end date is two days behind, which the clock used to call
        `finished` — over unpaid points and an `open` column. It sits at
        `closed` instead, and the start still works on it, which is the one
        thing that lets the organizer put the afternoon right.
        """
        self._reschedule(
            starts_in=-timedelta(days=2),
            ends_in=-timedelta(days=2) + timedelta(hours=6),
            closes_in=-timedelta(days=3),
        )
        self.assertEqual(self._detail()["status"], "closed")
        self.assertEqual(self._check_in(self.field).status_code, 200)

        started = self._start()

        self.assertEqual(started.status_code, 200, started.text)
        self.assertEqual(stored_status(self.tournament_id), "in_progress")

    def test_one_player_without_a_check_in_refuses_the_start(self):
        """The requirement that fails in practice, and what it answers with.

        One player not turning up is enough, and the organizer has to be told
        which one: the identifier is stable so the Portuguese screen can
        switch on it, the count is the real total, and the names carry the
        registration id the check-in button needs.
        """
        self._make_it_the_day()
        self.assertEqual(self._check_in(self.filler_ids).status_code, 200)

        result = self._refusal(self._start())

        self.assertEqual(result["reason"], "registrations_not_checked_in")
        self.assertEqual(result["details"]["pendingCheckIns"], 1)
        self.assertEqual(result["details"]["activeRegistrations"], CUP_PLAYER_FLOOR)
        self.assertEqual(
            [player["registrationId"] for player in result["details"]["pendingPlayers"]],
            [self.registration_id],
        )
        self.assertFalse(result["details"]["pendingPlayersTruncated"])
        self.assertEqual(stored_status(self.tournament_id), "open")

    def test_starting_before_the_start_time_is_refused(self):
        """Its sign-ups are shut and its hour has not come"""
        self._reschedule(
            starts_in=timedelta(hours=5),
            ends_in=timedelta(hours=11),
            closes_in=-timedelta(hours=1),
        )
        self.assertEqual(self._check_in(self.field).status_code, 200)

        result = self._refusal(self._start())

        self.assertEqual(result["reason"], "before_start_time")
        self.assertEqual(result["details"]["reasons"], ["before_start_time"])
        self.assertEqual(stored_status(self.tournament_id), "open")

    def test_starting_while_the_registrations_are_open_is_refused(self):
        """The field has to be final before the first round, and the refusal
        names both requirements at once: the deadline keeps the start ahead of
        it, so these two can only ever fail together, and telling the
        organizer about one would send them back for the other."""
        self.assertEqual(self._check_in(self.field).status_code, 200)

        result = self._refusal(self._start())

        self.assertEqual(result["reason"], "registrations_still_open")
        self.assertEqual(
            result["details"]["reasons"],
            ["registrations_still_open", "before_start_time"],
        )
        self.assertEqual(stored_status(self.tournament_id), "open")

    def test_a_cancelled_registration_does_not_hold_the_start_back(self):
        """A player who gave the seat back is not part of the field, and
        waiting for their check-in would mean a tournament can never start
        once one person drops out."""
        self._make_it_the_day()
        self.assertEqual(self._check_in(self.filler_ids).status_code, 200)
        cancelled = self.client.delete(
            f"/tournaments/{self.tournament_id}/registrations/me",
            headers=self.player,
        )
        self.assertIn(cancelled.status_code, (200, 204), cancelled.text)

        started = self._start()

        self.assertEqual(started.status_code, 200, started.text)
        self.assertEqual(stored_status(self.tournament_id), "in_progress")

    def test_starting_twice_starts_it_once(self):
        """A double click cannot put the tournament under way twice. The
        second call is refused by the conditional update, with the identifier
        that says which rule stopped it."""
        self._make_it_the_day()
        self.assertEqual(self._check_in(self.field).status_code, 200)

        first = self._start()
        again = self._start()

        self.assertEqual(first.status_code, 200, first.text)
        self.assertEqual(
            self._refusal(again)["reason"], "tournament_already_started"
        )
        self.assertEqual(stored_status(self.tournament_id), "in_progress")

    def test_a_started_tournament_cannot_be_cancelled(self):
        """The players are in the store: what is left is the standings"""
        self._make_it_the_day()
        self.assertEqual(self._check_in(self.field).status_code, 200)
        self.assertEqual(self._start().status_code, 200)

        cancelled = self.client.delete(
            f"/organizers/me/tournaments/{self.tournament_id}",
            headers=self.organizer,
        )

        self.assertEqual(cancelled.status_code, 409, cancelled.text)
        self.assertEqual(stored_status(self.tournament_id), "in_progress")

    def test_a_draft_cannot_be_started(self):
        """Nobody could have signed up for it, let alone checked in"""
        draft = self.client.post(
            "/organizers/me/tournaments",
            json=tournament_payload(active_company_id()),
            headers=self.organizer,
        )
        self.assertEqual(draft.status_code, 201, draft.text)
        draft_id = draft.json()["id"]

        try:
            response = self.client.post(
                f"/organizers/me/tournaments/{draft_id}/start", headers=self.organizer
            )

            self.assertEqual(response.status_code, 409, response.text)
            self.assertEqual(
                response.json()["resultData"]["reason"], "tournament_not_published"
            )
        finally:
            purge_tournament(draft_id)

    def test_a_tournament_of_another_organizer_is_not_found(self):
        """The start is as private as the tournament it belongs to"""
        self._make_it_the_day()
        self.assertEqual(self._check_in(self.field).status_code, 200)

        response = self._start(headers=self.stranger)

        self.assertEqual(response.status_code, 404, response.text)
        self.assertEqual(stored_status(self.tournament_id), "open")

    def test_the_route_requires_a_token(self):
        """It writes to a tournament, so it is as guarded as the rest"""
        response = self.client.post(
            f"/organizers/me/tournaments/{self.tournament_id}/start"
        )

        self.assertEqual(response.status_code, 401, response.text)

    def test_checking_the_same_field_in_twice_changes_nothing_the_second_time(self):
        """The button is pressed again, because a name was added or a row
        looked wrong. Nobody is refused and nothing is dressed up as a
        change: the whole field comes back under `alreadyCheckedIn`."""
        self._make_it_the_day()
        self.assertEqual(self._check_in(self.field).status_code, 200)

        again = self._check_in(self.field)

        self.assertEqual(again.status_code, 200, again.text)
        self.assertEqual(again.json()["checkedIn"], [])
        self.assertEqual(sorted(again.json()["alreadyCheckedIn"]), sorted(self.field))

    def test_the_batch_refuses_a_whole_selection_over_one_cancelled_row(self):
        """All or nothing. Ticking a player who gave the seat back is a
        mistake about who is in the tournament, and skipping the row quietly
        is the one outcome this endpoint must not have: a check-in asked for,
        not performed, with nothing in the answer saying so."""
        self._make_it_the_day()
        cancelled = self.client.delete(
            f"/tournaments/{self.tournament_id}/registrations/me",
            headers=self.player,
        )
        self.assertIn(cancelled.status_code, (200, 204), cancelled.text)

        response = self._check_in(self.field)

        result = self._refusal(response)
        self.assertEqual(result["reason"], "registrations_not_confirmed")
        self.assertEqual(
            [row["registrationId"] for row in result["details"]["refused"]],
            [self.registration_id],
        )
        # And nothing was written: the start still finds the whole field
        # waiting for its check-in.
        self.assertEqual(
            self._refusal(self._start())["details"]["pendingCheckIns"],
            len(self.filler_ids),
        )


@unittest.skipUnless(HAS_DATABASE, "needs a live database")
class TestStartTournamentWithoutAFieldE2E(TestCase):
    """A tournament nobody signed up for has nothing to start

    It has a suite of its own because every test of the one above seats a
    field in setUp, and the whole point here is that there is none.
    """

    def setUp(self):
        self.client = TestClient(app)
        self.organizer = auth_header(ORGANIZER_EMAIL)
        self.tournament_id = None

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

        now = datetime_utils.now()
        shift_tournament_dates(
            self.tournament_id,
            (now - timedelta(hours=1)).strftime(STAMP),
            (now + timedelta(hours=5)).strftime(STAMP),
            (now - timedelta(hours=2)).strftime(STAMP),
        )

    def tearDown(self):
        if self.tournament_id:
            purge_tournament(self.tournament_id)

    def test_an_empty_tournament_cannot_be_started(self):
        """Nobody to play it. It is also the case the check-in requirement
        would pass in silence: an empty field has nobody missing a check-in,
        so "everybody checked in" is true of it."""
        response = self.client.post(
            f"/organizers/me/tournaments/{self.tournament_id}/start",
            headers=self.organizer,
        )

        self.assertEqual(response.status_code, 409, response.text)
        result = response.json()["resultData"]
        self.assertEqual(result["reason"], "no_registrations")
        self.assertEqual(result["details"]["activeRegistrations"], 0)
        self.assertEqual(stored_status(self.tournament_id), "open")
