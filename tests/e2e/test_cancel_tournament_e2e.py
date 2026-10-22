"""
@module e2e.test_cancel_tournament_e2e

End-to-end of the organizer calling a tournament off: the real app, the real
database, no mocks. Skips when there is no Postgres, which is the case on the
pipeline runner.

What it is here to pin down is when cancelling stops being possible, and that
is read from one thing only: the stored status. `in_progress` is written by
the organizer starting the tournament, and that is what closes the door — the
field is in the store and what is left is to record the standings. The clock
has no say in it. An afternoon whose hour came and went with nobody starting
it never happened as far as the platform knows, and refusing to call it off
would leave a store that found out at six that nobody was coming with a
tournament it could neither cancel nor close, and a field unrefunded.

`closed` is the one status still derived, out of `open` and the sign-up
deadline, and it cancels: registrations being shut is not the tournament
having happened.

The two tournaments this suite closes are both under the turnout floor of
their category, so closing them pays neither points nor coins and no player
total moves. Every tournament the suite creates is deleted afterwards, because
the API only cancels and the development database would otherwise fill up with
leftovers.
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
    STRANGER_EMAIL,
    active_company_id,
    auth_header,
    create_stranger_organizer,
    database_available,
    delete_stranger_organizer,
    purge_tournament,
    seed_active_registrations,
    shift_tournament_dates,
    tournament_payload,
)
from utils import datetime_utils

HAS_DATABASE = database_available()

# Naive local time, which is what the tournament date columns hold.
STAMP = "%Y-%m-%dT%H:%M:%S"


@unittest.skipUnless(HAS_DATABASE, "needs a live database")
class TestCancelTournamentE2E(TestCase):
    """Calling a tournament off, and the start being what makes it too late"""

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
        self.created = []

        self.company_id = active_company_id()
        if self.company_id is None:
            raise unittest.SkipTest("the seeded organizer has no active company")

    def tearDown(self):
        for tournament_id in self.created:
            purge_tournament(tournament_id)

    def _draft(self) -> int:
        """Create a tournament, and remember it so tearDown deletes it."""
        created = self.client.post(
            "/organizers/me/tournaments",
            json=tournament_payload(self.company_id),
            headers=self.organizer,
        )
        self.assertEqual(created.status_code, 201, created.text)
        tournament_id = created.json()["id"]
        self.created.append(tournament_id)

        return tournament_id

    def _open(self) -> int:
        """Create a tournament and publish it, which is what stores `open`."""
        tournament_id = self._draft()
        published = self.client.post(
            f"/organizers/me/tournaments/{tournament_id}/publish",
            headers=self.organizer,
        )
        self.assertEqual(published.status_code, 200, published.text)

        return tournament_id

    def _reschedule(
        self,
        tournament_id: int,
        *,
        starts_in: timedelta,
        ends_in: timedelta,
        closes_in: timedelta,
    ) -> None:
        """Move the dates of a tournament, relative to the application clock.

        The API refuses to create a tournament that already started and
        refuses to publish one whose deadline has passed, both rightly. A
        valid tournament moved afterwards is the only way to reach the states
        the clock derives without weakening either rule.
        """
        now = datetime_utils.now()
        shift_tournament_dates(
            tournament_id,
            (now + starts_in).strftime(STAMP),
            (now + ends_in).strftime(STAMP),
            (now + closes_in).strftime(STAMP),
        )

    def _make_it_closed(self, tournament_id: int) -> None:
        """Shut the registrations while the event itself is still ahead."""
        self._reschedule(
            tournament_id,
            starts_in=timedelta(hours=5),
            ends_in=timedelta(hours=11),
            closes_in=-timedelta(hours=1),
        )

    def _make_its_start_time_pass(self, tournament_id: int) -> None:
        """Put the start behind us and the end ahead, without starting it.

        This used to be "make it in progress", because the clock alone said
        so. It does not any more: the tournament reads `closed` here, and only
        the start route writes `in_progress`.
        """
        self._reschedule(
            tournament_id,
            starts_in=-timedelta(hours=1),
            ends_in=timedelta(hours=5),
            closes_in=-timedelta(hours=2),
        )

    def _make_it_a_day_that_never_happened(self, tournament_id: int) -> None:
        """Put the whole thing two days behind, with nobody ever starting it."""
        self._reschedule(
            tournament_id,
            starts_in=-timedelta(days=2),
            ends_in=-timedelta(days=2) + timedelta(hours=6),
            closes_in=-timedelta(days=3),
        )

    def _started(self) -> int:
        """Create a tournament and put it under way through the real routes.

        Seats a field straight through SQL, checks it in with the batch route
        and calls the start: the only path into `in_progress`, and the reason
        this state could not be reached by moving dates any more.
        """
        tournament_id = self._open()
        self._make_its_start_time_pass(tournament_id)

        registration_ids = seed_active_registrations(tournament_id, 2)
        if len(registration_ids) < 2:
            raise unittest.SkipTest("not enough seeded players to form a field")

        checked_in = self.client.post(
            f"/organizers/me/tournaments/{tournament_id}/registrations/check-in",
            json={"registrationIds": registration_ids},
            headers=self.organizer,
        )
        self.assertEqual(checked_in.status_code, 200, checked_in.text)

        started = self.client.post(
            f"/organizers/me/tournaments/{tournament_id}/start",
            headers=self.organizer,
        )
        self.assertEqual(started.status_code, 200, started.text)

        return tournament_id

    def _cancel(self, tournament_id: int, headers: Optional[dict] = None) -> Response:
        """Call the cancelling route, as the owner unless told otherwise."""
        return self.client.delete(
            f"/organizers/me/tournaments/{tournament_id}",
            headers=headers or self.organizer,
        )

    def _finish(self, tournament_id: int) -> Response:
        """Close a tournament with no standings at all.

        An empty list still closes it, and the fields this suite seats are
        under the floor of a cup, so nothing is paid and no player total has
        to be put back.
        """
        return self.client.post(
            f"/organizers/me/tournaments/{tournament_id}/finish",
            json={"placements": []},
            headers=self.organizer,
        )

    def _detail(self, tournament_id: int) -> dict:
        """Read the tournament back, derived status and stored status both."""
        response = self.client.get(
            f"/organizers/me/tournaments/{tournament_id}", headers=self.organizer
        )
        self.assertEqual(response.status_code, 200, response.text)

        return response.json()

    def test_a_draft_can_be_cancelled(self):
        """No player ever saw it, so there is nothing for a refund to undo"""
        tournament_id = self._draft()

        response = self._cancel(tournament_id)

        self.assertEqual(response.status_code, 204, response.text)
        self.assertEqual(self._detail(tournament_id)["storedStatus"], "cancelled")

    def test_an_open_tournament_can_be_cancelled(self):
        """Calling it off while players are still signing up is the normal case"""
        tournament_id = self._open()

        response = self._cancel(tournament_id)

        self.assertEqual(response.status_code, 204, response.text)
        detail = self._detail(tournament_id)
        self.assertEqual(detail["storedStatus"], "cancelled")
        # A decision by a person outranks the clock: the dates are still in
        # the future, and the derived status must not read `open` again.
        self.assertEqual(detail["status"], "cancelled")

    def test_a_tournament_with_registrations_closed_can_still_be_cancelled(self):
        """Registrations being shut is not the afternoon having happened"""
        tournament_id = self._open()
        self._make_it_closed(tournament_id)
        self.assertEqual(self._detail(tournament_id)["status"], "closed")

        response = self._cancel(tournament_id)

        self.assertEqual(response.status_code, 204, response.text)
        self.assertEqual(self._detail(tournament_id)["storedStatus"], "cancelled")

    def test_the_hour_of_the_first_round_does_not_close_the_cancelling(self):
        """The hour of the first round coming round is not the first round.

        The clock used to answer `in_progress` for exactly this tournament,
        which meant the API called it "being played" while the organizer had
        never started it. It reads `closed` now, both fields agreeing that
        nobody has done anything to it since the sign-ups shut.

        And cancelling it is allowed, which is the half that changed: the
        refusal used to come from the hour, and it was aimed at a tournament
        being played. This one is not being played — nobody started it — and
        the store that is standing in an empty shop at six has to be able to
        call it off and refund the field.
        """
        tournament_id = self._open()
        self._make_its_start_time_pass(tournament_id)
        before = self._detail(tournament_id)
        self.assertEqual(before["status"], "closed")
        self.assertEqual(before["storedStatus"], "open")

        response = self._cancel(tournament_id)

        self.assertEqual(response.status_code, 204, response.text)
        self.assertEqual(self._detail(tournament_id)["storedStatus"], "cancelled")

    def test_a_tournament_whose_dates_all_passed_still_cancels(self):
        """Two days late, never started, and still nothing but a plan to undo.

        The end date going by used to refuse this, which is how a tournament
        could end up with both doors shut: too late to call off, and never
        started, so nothing to record either. The column is `open` here and
        that is all either rule reads.
        """
        tournament_id = self._open()
        self._make_it_a_day_that_never_happened(tournament_id)

        response = self._cancel(tournament_id)

        self.assertEqual(response.status_code, 204, response.text)
        self.assertEqual(self._detail(tournament_id)["storedStatus"], "cancelled")

    def test_a_started_tournament_cannot_be_cancelled(self):
        """The real thing, now that it can be reached: the organizer started
        the tournament, so the field is in the store and what is left is to
        record the standings, not to undo the afternoon.

        Both status fields say `in_progress`, which is the proof it went
        through the start route: no date in this tournament can derive it.
        """
        tournament_id = self._started()
        before = self._detail(tournament_id)
        self.assertEqual(before["status"], "in_progress")
        self.assertEqual(before["storedStatus"], "in_progress")

        response = self._cancel(tournament_id)

        self.assertEqual(response.status_code, 409, response.text)
        self.assertEqual(self._detail(tournament_id)["storedStatus"], "in_progress")

    def test_a_refused_cancellation_leaves_the_tournament_fit_to_be_finished(self):
        """A 409 must not half-cancel it: the standings are still to be typed.

        The two rules are one boundary read from both sides, and this is the
        side the refusal lands on. A tournament that was started refuses the
        cancellation and stays exactly as it was, with the one thing left to
        do on it still available.
        """
        tournament_id = self._started()
        self.assertEqual(self._cancel(tournament_id).status_code, 409)

        finished = self._finish(tournament_id)

        self.assertEqual(finished.status_code, 200, finished.text)
        self.assertEqual(finished.json()["storedStatus"], "finished")

    def test_a_finished_tournament_cannot_be_cancelled(self):
        """The points and the coins are paid, and a refund cannot unpay them"""
        tournament_id = self._started()
        self.assertEqual(self._finish(tournament_id).status_code, 200)

        response = self._cancel(tournament_id)

        self.assertEqual(response.status_code, 409, response.text)
        self.assertEqual(self._detail(tournament_id)["storedStatus"], "finished")

    def test_cancelling_twice_is_refused_the_second_time(self):
        """A double click has to read as already off, not as a second refund"""
        tournament_id = self._draft()

        first = self._cancel(tournament_id)
        again = self._cancel(tournament_id)

        self.assertEqual(first.status_code, 204, first.text)
        self.assertEqual(again.status_code, 409, again.text)
        self.assertEqual(self._detail(tournament_id)["storedStatus"], "cancelled")

    def test_an_organizer_cannot_cancel_the_tournament_of_another_organizer(self):
        """Cancelling throws away somebody else's afternoon and refunds their field"""
        tournament_id = self._open()

        response = self._cancel(tournament_id, headers=self.stranger)

        # 404 and not 403: an organizer is told nothing at all about a
        # tournament that is not theirs, not even that it exists.
        self.assertEqual(response.status_code, 404, response.text)
        self.assertEqual(self._detail(tournament_id)["storedStatus"], "open")
