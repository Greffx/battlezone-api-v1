"""
@module e2e.test_registrations_e2e

End-to-end of the player signing up for a tournament: the real app, the real
database, no mocks. Skips when there is no Postgres, which is the case on the
pipeline runner.
"""

import unittest
from unittest import TestCase

from fastapi.testclient import TestClient

from main import app
from tests.e2e.e2e_support import (
    NO_ACTIVE_COMPANY,
    ORGANIZER_EMAIL,
    PLAYER_EMAIL,
    active_company_id,
    auth_header,
    connect_test_payment_account,
    database_available,
    disconnect_test_payment_account,
    open_tournament,
    purge_player_registrations,
    purge_tournament,
    require_token_key,
)

HAS_DATABASE = database_available()


@unittest.skipUnless(HAS_DATABASE, "needs a live database")
class TestRegistrationsE2E(TestCase):
    """The whole flow a player goes through to get a seat"""

    tournament_id = None

    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(app)
        cls.organizer = auth_header(ORGANIZER_EMAIL)
        cls.player = auth_header(PLAYER_EMAIL)

        company_id = active_company_id()
        if company_id is None:
            raise unittest.SkipTest(NO_ACTIVE_COMPANY)

        require_token_key()

        # A paid tournament needs a store with a Mercado Pago account. A fake one left
        # behind by a run that never reached tearDownClass is removed first: it may have
        # been encrypted with another key, and the store would keep an account nobody reads.
        cls.payment_company_id = company_id
        disconnect_test_payment_account(company_id)
        cls.connected_account = connect_test_payment_account(company_id)

        cls.tournament_id = open_tournament(cls.client, cls.organizer, company_id)

    @classmethod
    def tearDownClass(cls):
        if cls.tournament_id:
            purge_tournament(cls.tournament_id)

        if cls.connected_account:
            disconnect_test_payment_account(cls.payment_company_id)

    def setUp(self):
        # Cancelling through the API leaves the row as `cancelled`, so the
        # next test would not start clean. Wiping the rows is the only way to
        # make each test independent of the order they run in.
        purge_player_registrations(self.tournament_id)

    def test_a_published_tournament_shows_up_for_players(self):
        """The listing is what the player browses, so it has to carry it"""
        response = self.client.get("/tournaments")

        self.assertEqual(response.status_code, 200)
        ids = [t["id"] for t in response.json()]
        self.assertIn(self.tournament_id, ids)

    def test_a_player_with_no_registration_gets_a_404(self):
        """Not registered is an answer, and the screen reads it as one"""
        response = self.client.get(
            f"/tournaments/{self.tournament_id}/registrations/me",
            headers=self.player,
        )

        self.assertEqual(response.status_code, 404)

    def test_signing_up_takes_a_seat_and_can_be_read_back(self):
        """The round trip the screen depends on: sign up, then reload. The
        tournament charges an entry fee, so the seat waits for the payment"""
        created = self.client.post(
            f"/tournaments/{self.tournament_id}/registrations",
            headers=self.player,
        )

        self.assertEqual(created.status_code, 201, created.text)
        self.assertEqual(created.json()["status"], "awaiting_payment")
        self.assertIsNotNone(created.json()["heldUntil"])

        read_back = self.client.get(
            f"/tournaments/{self.tournament_id}/registrations/me",
            headers=self.player,
        )

        self.assertEqual(read_back.status_code, 200)
        self.assertEqual(read_back.json()["status"], "awaiting_payment")

    def test_the_seat_shows_as_occupied_in_the_listing(self):
        """Occupied seats drive the screen: the counter has to move"""
        before = self.client.get(f"/tournaments/{self.tournament_id}").json()

        self.client.post(
            f"/tournaments/{self.tournament_id}/registrations",
            headers=self.player,
        )

        after = self.client.get(f"/tournaments/{self.tournament_id}").json()

        self.assertEqual(after["occupiedSeats"], before["occupiedSeats"] + 1)

    def test_the_registration_appears_in_my_registrations(self):
        """What the "Minhas inscrições" screen reads"""
        self.client.post(
            f"/tournaments/{self.tournament_id}/registrations",
            headers=self.player,
        )

        response = self.client.get("/players/me/registrations", headers=self.player)

        self.assertEqual(response.status_code, 200)
        mine = [
            item
            for item in response.json()["items"]
            if item["tournamentId"] == self.tournament_id
        ]
        self.assertEqual(len(mine), 1)
        self.assertEqual(mine[0]["tournament"]["id"], self.tournament_id)
        self.assertIn("storeName", mine[0]["tournament"])

    def test_a_cancelled_registration_is_listed_with_nothing_earned(self):
        """Giving the seat back does not erase the history, and it does not
        create a result either. The row stays in the list as `cancelled` with
        a null placement and two zeroes, so the screen can show "you gave this
        one up" instead of either hiding it or printing a placement."""
        self.client.post(
            f"/tournaments/{self.tournament_id}/registrations",
            headers=self.player,
        )
        self.client.delete(
            f"/tournaments/{self.tournament_id}/registrations/me",
            headers=self.player,
        )

        response = self.client.get("/players/me/registrations", headers=self.player)

        mine = [
            item
            for item in response.json()["items"]
            if item["tournamentId"] == self.tournament_id
        ]
        self.assertEqual(len(mine), 1)
        self.assertEqual(mine[0]["status"], "cancelled")
        self.assertIsNone(mine[0]["placement"])
        self.assertEqual(mine[0]["pointsAwarded"], 0)
        self.assertEqual(mine[0]["coinsAwarded"], 0)

    def test_signing_up_twice_is_refused(self):
        """A second seat for the same player would overcount the tournament"""
        self.client.post(
            f"/tournaments/{self.tournament_id}/registrations",
            headers=self.player,
        )
        again = self.client.post(
            f"/tournaments/{self.tournament_id}/registrations",
            headers=self.player,
        )

        self.assertEqual(again.status_code, 409, again.text)
        self.assertEqual(again.json()["resultData"]["reason"], "already_registered")
        self.assertEqual(
            again.json()["resultData"]["description"], "Você já está inscrito neste torneio."
        )

    def test_cancelling_frees_the_seat(self):
        """Cancelling is what lets the waitlist move"""
        self.client.post(
            f"/tournaments/{self.tournament_id}/registrations",
            headers=self.player,
        )
        occupied = self.client.get(f"/tournaments/{self.tournament_id}").json()[
            "occupiedSeats"
        ]

        cancelled = self.client.delete(
            f"/tournaments/{self.tournament_id}/registrations/me",
            headers=self.player,
        )

        self.assertIn(cancelled.status_code, (200, 204), cancelled.text)
        after = self.client.get(f"/tournaments/{self.tournament_id}").json()
        self.assertEqual(after["occupiedSeats"], occupied - 1)

    def test_a_cancelled_registration_is_kept_and_not_hidden(self):
        """Cancelling does not delete the row, and every client has to know.

        The screen asks "am I registered?" and gets 200 with `cancelled`
        instead of a 404, so it has to read the status rather than the HTTP
        code. Found by this suite, and the detail screen already handles it.
        """
        self.client.post(
            f"/tournaments/{self.tournament_id}/registrations",
            headers=self.player,
        )
        self.client.delete(
            f"/tournaments/{self.tournament_id}/registrations/me",
            headers=self.player,
        )

        response = self.client.get(
            f"/tournaments/{self.tournament_id}/registrations/me",
            headers=self.player,
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["status"], "cancelled")

    def test_a_cancelled_player_can_sign_up_again(self):
        """Giving up and changing your mind is ordinary, not an error"""
        self.client.post(
            f"/tournaments/{self.tournament_id}/registrations",
            headers=self.player,
        )
        self.client.delete(
            f"/tournaments/{self.tournament_id}/registrations/me",
            headers=self.player,
        )

        again = self.client.post(
            f"/tournaments/{self.tournament_id}/registrations",
            headers=self.player,
        )

        self.assertIn(again.status_code, (200, 201), again.text)
        self.assertEqual(again.json()["status"], "awaiting_payment")

    def test_an_organizer_cannot_sign_up(self):
        """The two profiles are exclusive, and the API is where that holds.

        It is also the only door into the field a closing tournament pays, and
        it is shut: an organizer has no player row to credit.
        """
        response = self.client.post(
            f"/tournaments/{self.tournament_id}/registrations",
            headers=self.organizer,
        )

        self.assertEqual(response.status_code, 403, response.text)

    def test_signing_up_without_a_token_is_refused(self):
        """Nobody signs up anonymously"""
        response = self.client.post(
            f"/tournaments/{self.tournament_id}/registrations"
        )

        self.assertEqual(response.status_code, 401)
