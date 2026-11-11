"""
@module e2e.test_signup_account_type_e2e

End-to-end of the signup deciding what the account is born as: the real app,
the real database. Skips when there is no Postgres, which is the case on the
pipeline runner.

The mail provider is the one thing stubbed out. Confirming an address is not
what this suite is about, and a test run must not send mail to a made-up
address on a paid account.
"""

import unittest
from unittest import TestCase
from unittest.mock import patch

from fastapi.testclient import TestClient

from main import app
from tests.e2e.e2e_support import (
    database_available,
    player_totals,
    purge_account,
)

HAS_DATABASE = database_available()

PLAYER_SIGNUP_EMAIL = "e2e-signup-player@example.com"
ORGANIZER_SIGNUP_EMAIL = "e2e-signup-organizer@example.com"
LEGACY_SIGNUP_EMAIL = "e2e-signup-legacy@example.com"


def signup_payload(email: str, **overrides) -> dict:
    """Body of a signup, valid on every field the schema checks.

    Args:
        email (str): email of the account being created
        **overrides: fields to add or replace, `accountType` among them
    Returns:
        dict: body for POST /users
    """
    body = {
        "username": "e2e signup",
        "email": email,
        "password": "senha-de-teste-123",
        "phone": "5551999999999",
    }
    body.update(overrides)

    return body


@unittest.skipUnless(HAS_DATABASE, "needs a live database")
class TestSignupAccountTypeE2E(TestCase):
    """What the signup writes for each of the two kinds of account"""

    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(app)

    def setUp(self):
        # The email is reserved even by a deleted account, so a leftover from
        # an earlier run would make every signup here answer 400.
        for email in (
            PLAYER_SIGNUP_EMAIL,
            ORGANIZER_SIGNUP_EMAIL,
            LEGACY_SIGNUP_EMAIL,
        ):
            purge_account(email)

        self.mail = patch(
            "application.services.users_service.ResendClient"
        ).start()
        self.addCleanup(patch.stopall)

    def tearDown(self):
        for email in (
            PLAYER_SIGNUP_EMAIL,
            ORGANIZER_SIGNUP_EMAIL,
            LEGACY_SIGNUP_EMAIL,
        ):
            purge_account(email)

    def test_signing_up_as_a_player_creates_the_player_profile(self):
        """The profile is what the screen promised when it said "Jogador"

        Before this, the account was created with no profile and only became
        a player on its first registration — so a player who signed up and
        browsed the tournaments was a player nowhere in the database.
        """
        response = self.client.post(
            "/users", json=signup_payload(PLAYER_SIGNUP_EMAIL, accountType="player")
        )

        self.assertEqual(response.status_code, 201, response.text)
        self.assertIsNotNone(player_totals(PLAYER_SIGNUP_EMAIL))

    def test_a_repeated_email_is_400_with_the_sentence_in_portuguese(self):
        body = signup_payload(PLAYER_SIGNUP_EMAIL, accountType="player")

        first = self.client.post("/users", json=body)
        second = self.client.post("/users", json=body)

        self.assertEqual(first.status_code, 201, first.text)
        self.assertEqual(second.status_code, 400, second.text)
        self.assertEqual(
            second.json()["resultData"]["description"], "Este e-mail já está em uso."
        )
        self.assertEqual(second.json()["resultData"]["reason"], "email_in_use")

    def test_the_profile_is_born_on_zero(self):
        """Nobody signs up already holding points, wins or coins

        The ranking sums what registrations were awarded, and the totals on
        the profile are the cached copy of that sum: a profile created with
        anything but zeros would be a lie the ranking cannot correct.
        """
        self.client.post(
            "/users", json=signup_payload(PLAYER_SIGNUP_EMAIL, accountType="player")
        )

        totals = player_totals(PLAYER_SIGNUP_EMAIL)

        self.assertEqual(totals["score"], 0)
        self.assertEqual(totals["wins"], 0)
        self.assertEqual(totals["coins"], 0)

    def test_signing_up_as_an_organizer_creates_no_player_profile(self):
        """An organizer must stay out of the player table

        The organizer profile is created later, in the onboarding, and that
        onboarding refuses an account that already plays: a player row written
        here would lock the account out of the very thing it signed up for.
        """
        response = self.client.post(
            "/users",
            json=signup_payload(ORGANIZER_SIGNUP_EMAIL, accountType="organizer"),
        )

        self.assertEqual(response.status_code, 201, response.text)
        self.assertIsNone(player_totals(ORGANIZER_SIGNUP_EMAIL))

    def test_a_signup_without_the_account_type_is_accepted_and_writes_no_profile(self):
        """An older client keeps working, exactly as it does today

        The field is optional, so a client that has not been updated signs up
        the way it always did: the account is created, no profile is written,
        and the first registration is what makes the person a player.
        """
        response = self.client.post("/users", json=signup_payload(LEGACY_SIGNUP_EMAIL))

        self.assertEqual(response.status_code, 201, response.text)
        self.assertIsNone(player_totals(LEGACY_SIGNUP_EMAIL))
