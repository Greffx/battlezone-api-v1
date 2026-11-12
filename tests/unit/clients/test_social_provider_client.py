"""
@module: test_social_provider_client
"""

import logging
import os
from unittest import TestCase
from unittest.mock import MagicMock, patch
from urllib.parse import parse_qs, urlparse

import httpx

from application.domain.enums.social_provider import SocialProvider
from infrastructure.clients.social_provider_client import SocialProviderClient
from utils.exceptions.common_exceptions import ExternalServiceException

SECRET = "bp63b-secret-that-must-never-be-logged"
ENV = {
    "GOOGLE_CLIENT_ID": "google-id",
    "GOOGLE_CLIENT_SECRET": SECRET,
    "DISCORD_CLIENT_ID": "discord-id",
    "DISCORD_CLIENT_SECRET": SECRET,
    "API_PUBLIC_URL": "https://api.example.com/",
}


def _answer(body, status: int = 200) -> MagicMock:
    """What httpx hands back: a status and a JSON body."""
    response = MagicMock()
    response.json.return_value = body
    if status >= 400:
        response.raise_for_status.side_effect = httpx.HTTPStatusError(
            "boom", request=MagicMock(), response=MagicMock(status_code=status)
        )
    return response


class TestSocialProviderClient(TestCase):
    """Providers on and off, the authorization address and the profile of each provider"""

    def setUp(self):
        env = patch.dict(os.environ, ENV)
        env.start()
        self.post = patch("infrastructure.clients.social_provider_client.httpx.post").start()
        self.get = patch("infrastructure.clients.social_provider_client.httpx.get").start()
        self.addCleanup(patch.stopall)
        self.addCleanup(env.stop)

    def test_a_provider_with_id_and_secret_is_on(self):
        """Both set, both on, google first"""
        self.assertEqual(
            SocialProviderClient.enabled_providers(),
            [SocialProvider.GOOGLE, SocialProvider.DISCORD],
        )

    def test_a_provider_missing_the_secret_or_the_id_is_off(self):
        """One of the two variables is not enough, and nothing set means nothing on"""
        with patch.dict(os.environ, {"GOOGLE_CLIENT_SECRET": ""}):
            self.assertEqual(SocialProviderClient.enabled_providers(), [SocialProvider.DISCORD])

        with patch.dict(os.environ, {"DISCORD_CLIENT_ID": ""}):
            self.assertEqual(SocialProviderClient.enabled_providers(), [SocialProvider.GOOGLE])

        with patch.dict(os.environ, clear=True):
            self.assertEqual(SocialProviderClient.enabled_providers(), [])

    def test_the_return_address_is_the_public_url_of_the_api(self):
        """A trailing slash in API_PUBLIC_URL does not double up; without it the production host"""
        self.assertEqual(
            SocialProviderClient.redirect_uri(SocialProvider.DISCORD),
            "https://api.example.com/auth/discord/callback",
        )

        with patch.dict(os.environ, clear=True):
            self.assertEqual(
                SocialProviderClient.redirect_uri(SocialProvider.GOOGLE),
                "https://api.battlezone.net.br/auth/google/callback",
            )

    def test_the_google_authorization_address_has_state_return_and_scopes(self):
        """state, redirect_uri, response_type=code and openid email profile; no secret"""
        url = SocialProviderClient.authorization_url(SocialProvider.GOOGLE, "the-state")

        parsed = urlparse(url)
        query = {key: value[0] for key, value in parse_qs(parsed.query).items()}
        self.assertEqual(f"{parsed.scheme}://{parsed.netloc}{parsed.path}",
                         "https://accounts.google.com/o/oauth2/v2/auth")
        self.assertEqual(
            query,
            {
                "client_id": "google-id",
                "redirect_uri": "https://api.example.com/auth/google/callback",
                "response_type": "code",
                "scope": "openid email profile",
                "state": "the-state",
            },
        )
        self.assertNotIn(SECRET, url)

    def test_the_discord_authorization_address_asks_for_identify_and_email(self):
        """Discord scopes"""
        url = SocialProviderClient.authorization_url(SocialProvider.DISCORD, "s")

        self.assertTrue(url.startswith("https://discord.com/oauth2/authorize?"))
        self.assertEqual(parse_qs(urlparse(url).query)["scope"], ["identify email"])

    def test_google_profile_is_read_with_the_token_it_issued(self):
        """The code is traded with a 10 s limit, the userinfo is read with the bearer token"""
        self.post.return_value = _answer({"access_token": "tok"})
        self.get.return_value = _answer(
            {
                "sub": "1234",
                "email": "ana@example.com",
                "email_verified": True,
                "name": "Ana Souza",
                "picture": "https://lh3.example/a.png",
            }
        )

        profile = SocialProviderClient.fetch_profile(SocialProvider.GOOGLE, "the-code")

        self.assertEqual(
            (profile.subject, profile.email, profile.email_verified, profile.name, profile.picture),
            ("1234", "ana@example.com", True, "Ana Souza", "https://lh3.example/a.png"),
        )
        sent = self.post.call_args
        self.assertEqual(sent.args[0], "https://oauth2.googleapis.com/token")
        self.assertEqual(sent.kwargs["timeout"], 10)
        self.assertEqual(
            sent.kwargs["data"],
            {
                "grant_type": "authorization_code",
                "code": "the-code",
                "redirect_uri": "https://api.example.com/auth/google/callback",
                "client_id": "google-id",
                "client_secret": SECRET,
            },
        )
        self.assertEqual(self.get.call_args.kwargs["headers"]["Authorization"], "Bearer tok")
        self.assertEqual(self.get.call_args.kwargs["timeout"], 10)

    def test_google_email_not_verified_is_reported_as_such(self):
        """Missing or false email_verified is not verified"""
        self.post.return_value = _answer({"access_token": "tok"})

        for body in ({"sub": "1", "email": "a@example.com"},
                     {"sub": "1", "email": "a@example.com", "email_verified": False}):
            self.get.return_value = _answer(body)

            profile = SocialProviderClient.fetch_profile(SocialProvider.GOOGLE, "c")

            self.assertFalse(profile.email_verified)

    def test_google_verified_accepts_only_true_or_the_exact_string(self):
        """The integer 1 and other truthy values are not a verified provider email."""
        self.post.return_value = _answer({"access_token": "tok"})
        for value, expected in ((True, True), ("true", True), (1, False),
                                (False, False), ("True", False), ("1", False)):
            with self.subTest(value=value):
                self.get.return_value = _answer(
                    {"sub": "1", "email": "a@example.com", "email_verified": value}
                )
                profile = SocialProviderClient.fetch_profile(SocialProvider.GOOGLE, "c")
                self.assertEqual(profile.email_verified, expected)

    def test_invalid_email_or_oversized_profile_is_a_provider_failure(self):
        """Reject malformed email and oversized values before a signup ticket exists."""
        self.post.return_value = _answer({"access_token": "tok"})
        base = {"sub": "1", "email": "a@example.com", "email_verified": True}
        for change in ({"email": "not-an-email"}, {"email": "a" * 256 + "@example.com"},
                       {"sub": "s" * 256}):
            with self.subTest(change=change):
                self.get.return_value = _answer({**base, **change})
                with self.assertRaises(ExternalServiceException):
                    SocialProviderClient.fetch_profile(SocialProvider.GOOGLE, "c")

    def test_email_is_normalized_and_name_is_cut_before_the_ticket(self):
        """Normalize email, accept 255-char subjects, and cap name at 100."""
        self.post.return_value = _answer({"access_token": "tok"})
        for email in ("  Ana@Example.com  ", "Ana Souza <Ana@Example.com>"):
            with self.subTest(email=email):
                self.get.return_value = _answer(
                    {"sub": "s" * 255, "email": email, "email_verified": True,
                     "name": "N" * 1000}
                )
                profile = SocialProviderClient.fetch_profile(SocialProvider.GOOGLE, "c")
                self.assertEqual(profile.email, "Ana@example.com")
                self.assertEqual(profile.name, "N" * 100)
                self.assertEqual(len(profile.subject), 255)

    def test_discord_profile_uses_verified_global_name_and_avatar(self):
        """/users/@me: verified, global_name before username, avatar turned into an address"""
        self.post.return_value = _answer({"access_token": "tok"})
        self.get.return_value = _answer(
            {
                "id": "777",
                "email": "bia@example.com",
                "verified": True,
                "global_name": "Bia",
                "username": "bia_01",
                "avatar": "abc123",
            }
        )

        profile = SocialProviderClient.fetch_profile(SocialProvider.DISCORD, "c")

        self.assertEqual(
            (profile.subject, profile.email, profile.email_verified, profile.name),
            ("777", "bia@example.com", True, "Bia"),
        )
        self.assertEqual(profile.picture, "https://cdn.discordapp.com/avatars/777/abc123.png")
        self.assertEqual(self.get.call_args.args[0], "https://discord.com/api/users/@me")

    def test_discord_without_verified_global_name_or_avatar(self):
        """username fills in for the name, no avatar means no picture, verified false stays false"""
        self.post.return_value = _answer({"access_token": "tok"})
        self.get.return_value = _answer(
            {"id": "9", "email": "c@example.com", "verified": False, "username": "cee"}
        )

        profile = SocialProviderClient.fetch_profile(SocialProvider.DISCORD, "c")

        self.assertEqual(
            (profile.name, profile.picture, profile.email_verified), ("cee", None, False)
        )

    def test_a_profile_without_email_has_none(self):
        """Discord accounts with no email scope answer null"""
        self.post.return_value = _answer({"access_token": "tok"})
        self.get.return_value = _answer({"id": "9", "email": None, "verified": True})

        profile = SocialProviderClient.fetch_profile(SocialProvider.DISCORD, "c")

        self.assertIsNone(profile.email)

    def test_every_failure_is_a_503_and_nothing_secret_is_logged(self):
        """Network, HTTP, JSON or missing data: one exception, no secret in the log."""
        cases = [
            (httpx.ConnectTimeout("slow"), None),
            (_answer({}, status=400), None),
            (_answer(["not", "a", "dict"]), None),
            (_answer({"error": "invalid_grant"}), None),
            (_answer({"access_token": "tok"}), _answer({"email": "a@example.com"})),
            (_answer({"access_token": "tok"}), _answer({"id": "1"}, status=401)),
            (_answer({"access_token": "tok"}), _answer("not a profile")),
        ]

        for token_answer, profile_answer in cases:
            with self.subTest(token=token_answer, profile=profile_answer):
                if isinstance(token_answer, Exception):
                    self.post.side_effect = token_answer
                else:
                    self.post.side_effect = None
                    self.post.return_value = token_answer
                self.get.return_value = profile_answer

                with self.assertLogs(level=logging.DEBUG) as logs, self.assertRaises(
                    ExternalServiceException
                ):
                    logging.getLogger().debug("keeps assertLogs happy")
                    SocialProviderClient.fetch_profile(SocialProvider.GOOGLE, "the-code")

                self.assertNotIn(SECRET, "\n".join(logs.output))
                self.assertNotIn("the-code", "\n".join(logs.output))
