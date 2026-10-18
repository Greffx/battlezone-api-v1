"""
@module e2e.test_public_listing_e2e

End-to-end of what the public listing shows and hides. These rules decide
what a player ever gets to see, so they are checked against the real app and
the real database rather than against mocks.
"""

import unittest
from datetime import timedelta
from unittest import TestCase

from fastapi.testclient import TestClient

from main import app
from tests.e2e.e2e_support import (
    ORGANIZER_EMAIL,
    active_company_id,
    auth_header,
    database_available,
    purge_tournament,
    shift_tournament_dates,
    tournament_payload,
)
from utils import datetime_utils

HAS_DATABASE = database_available()


@unittest.skipUnless(HAS_DATABASE, "needs a live database")
class TestPublicListingE2E(TestCase):
    """Only what a player can sign up for right now belongs in the listing"""

    created_ids: list = []

    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(app)
        cls.organizer = auth_header(ORGANIZER_EMAIL)
        cls.created_ids = []

        cls.company_id = active_company_id()
        if cls.company_id is None:
            raise unittest.SkipTest("the seeded organizer has no active company")

    @classmethod
    def tearDownClass(cls):
        for tournament_id in cls.created_ids:
            purge_tournament(tournament_id)

    def _create(self, publish=True, **overrides):
        """Create a tournament and remember it so the class can clean it up."""
        created = self.client.post(
            "/organizers/me/tournaments",
            json=tournament_payload(self.company_id, **overrides),
            headers=self.organizer,
        )
        self.assertEqual(created.status_code, 201, created.text)

        tournament_id = created.json()["id"]
        type(self).created_ids.append(tournament_id)

        if publish:
            published = self.client.post(
                f"/organizers/me/tournaments/{tournament_id}/publish",
                headers=self.organizer,
            )
            self.assertEqual(published.status_code, 200, published.text)

        return tournament_id

    @staticmethod
    def _stamp(moment):
        """Format a moment the way the columns store it: local, no zone."""
        return moment.strftime("%Y-%m-%dT%H:%M:%S")

    def _listed_ids(self, **params):
        response = self.client.get("/tournaments", params=params)
        self.assertEqual(response.status_code, 200, response.text)

        return [t["id"] for t in response.json()]

    def test_a_draft_never_reaches_the_listing(self):
        """A tournament nobody published is nobody's business yet"""
        draft_id = self._create(publish=False)

        self.assertNotIn(draft_id, self._listed_ids())

    def test_a_published_tournament_is_listed(self):
        """The other side of the same rule"""
        open_id = self._create()

        self.assertIn(open_id, self._listed_ids())

    def test_a_cancelled_tournament_leaves_the_listing(self):
        """Cancelling has to take it off the shelf, not just mark it"""
        tournament_id = self._create()
        self.assertIn(tournament_id, self._listed_ids())

        cancelled = self.client.delete(
            f"/organizers/me/tournaments/{tournament_id}",
            headers=self.organizer,
        )
        self.assertIn(cancelled.status_code, (200, 204), cancelled.text)

        self.assertNotIn(tournament_id, self._listed_ids())

    def test_a_tournament_past_its_deadline_is_not_listed(self):
        """Registrations closed means there is nothing left to offer.

        Created and published while still valid, then moved back in time:
        the API rightly refuses to publish one whose deadline already passed,
        so this is the only way to reach the state the listing has to hide.
        """
        tournament_id = self._create()
        self.assertIn(tournament_id, self._listed_ids())

        now = datetime_utils.now()
        shift_tournament_dates(
            tournament_id,
            starts_at=self._stamp(now + timedelta(hours=2)),
            ends_at=self._stamp(now + timedelta(hours=8)),
            registration_closes_at=self._stamp(now - timedelta(hours=1)),
        )

        self.assertNotIn(tournament_id, self._listed_ids())

    def test_a_tournament_already_running_is_not_listed(self):
        """Nobody signs up for something that started an hour ago"""
        tournament_id = self._create()
        self.assertIn(tournament_id, self._listed_ids())

        now = datetime_utils.now()
        shift_tournament_dates(
            tournament_id,
            starts_at=self._stamp(now - timedelta(hours=1)),
            ends_at=self._stamp(now + timedelta(hours=5)),
            registration_closes_at=self._stamp(now - timedelta(days=2)),
        )

        self.assertNotIn(tournament_id, self._listed_ids())

    def test_a_tournament_already_over_is_not_listed(self):
        """Finished by the clock, with no action from anyone"""
        tournament_id = self._create()

        now = datetime_utils.now()
        shift_tournament_dates(
            tournament_id,
            starts_at=self._stamp(now - timedelta(days=2)),
            ends_at=self._stamp(now - timedelta(days=1)),
            registration_closes_at=self._stamp(now - timedelta(days=3)),
        )

        self.assertNotIn(tournament_id, self._listed_ids())

    def test_the_game_filter_narrows_the_listing(self):
        """The chips on the screen are this parameter"""
        magic_id = self._create(game="magic")

        self.assertIn(magic_id, self._listed_ids(game="magic"))
        self.assertNotIn(magic_id, self._listed_ids(game="pokemon"))

    def test_a_position_adds_the_distance_and_sorts_by_it(self):
        """What "torneios perto de você" rests on"""
        self._create()

        response = self.client.get(
            "/tournaments",
            params={"latitude": -30.0165494, "longitude": -51.1106630},
        )

        self.assertEqual(response.status_code, 200, response.text)
        listed = response.json()
        self.assertTrue(listed, "the listing came back empty")

        measured = [t["distanceKm"] for t in listed if t["distanceKm"] is not None]
        self.assertTrue(measured, "no tournament reported a distance")
        self.assertEqual(measured, sorted(measured), "not ordered by distance")

    def test_half_a_position_is_refused(self):
        """A lone coordinate measures nothing, and silently ignoring it would
        hand back the plain listing dressed as a nearby one"""
        response = self.client.get("/tournaments", params={"latitude": -30.0165494})

        self.assertEqual(response.status_code, 422)

    def test_a_radius_beyond_the_ceiling_is_refused(self):
        """Past the ceiling "near me" stops meaning anything"""
        response = self.client.get(
            "/tournaments",
            params={
                "latitude": -30.0165494,
                "longitude": -51.1106630,
                "radiusKm": 501,
            },
        )

        self.assertEqual(response.status_code, 422)
