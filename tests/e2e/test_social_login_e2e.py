"""
@module e2e.test_social_login_e2e

End-to-end of the Google and Discord sign-in: the real app, the real database.
Skips when there is no Postgres, which is the case on the pipeline runner.

The providers are simulated by replacing `httpx.post` and `httpx.get` of the
provider client, and the mail (Resend) is stubbed: no test goes to the internet.
Every account here has an email starting with `bp63b-`, and the cleanup deletes
by that literal prefix, printing what it deletes before it does.
"""

import hashlib
import logging
import os
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from http.cookies import SimpleCookie
from unittest import TestCase
from unittest.mock import MagicMock, patch
from urllib.parse import parse_qs, urlparse

import httpx
import jwt
from fastapi.testclient import TestClient

from main import app
from tests.e2e.e2e_support import database_available
from utils.config import ApiConfig
from utils.sql_db_utils import DbUtils

HAS_DATABASE = database_available()

PREFIX = "bp63b-"
APP_LINK = "https://app.bp63b.example.com"
CLIENT_SECRET = "bp63b-client-secret-that-must-never-leak"
TOKEN_FROM_PROVIDER = "bp63b-access-token-that-must-never-leak"
ENV = {
    "GOOGLE_CLIENT_ID": "bp63b-google-id",
    "GOOGLE_CLIENT_SECRET": CLIENT_SECRET,
    "DISCORD_CLIENT_ID": "bp63b-discord-id",
    "DISCORD_CLIENT_SECRET": CLIENT_SECRET,
    "API_PUBLIC_URL": "https://api.bp63b.example.com",
    "APP_LINK": APP_LINK,
}
EXCHANGE_EXPIRED = "Este acesso venceu. Entre de novo."
SIGNUP_EXPIRED = "Este cadastro venceu. Entre de novo com o Google ou o Discord."
SIGNUP_CONFLICT = "Essa conta já foi criada. Entre com o Google ou o Discord."
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
GOOGLE_PROFILE_URL = "https://openidconnect.googleapis.com/v1/userinfo"
DISCORD_TOKEN_URL = "https://discord.com/api/oauth2/token"
DISCORD_PROFILE_URL = "https://discord.com/api/users/@me"


# Ids of accounts a test deleted. A deleted account is anonymized, so its email no longer
# carries the prefix: the cleanup has to find it by the id it was born with.
KNOWN_IDS: set[int] = set()


def purge_prefix() -> None:
    """Delete the accounts of this file by literal email prefix or known id, listing them."""
    connection = DbUtils.connect()

    try:
        with connection.cursor() as cur:
            cur.execute(
                "SELECT id, email FROM users"
                " WHERE starts_with(email, %(p)s) OR id = ANY(%(known)s)",
                {"p": PREFIX, "known": list(KNOWN_IDS)},
            )
            rows = cur.fetchall()
            emails = [row["email"] for row in rows]
            print(f"bp63b: deleting {len(rows)} account(s): {emails}")
            ids = [row["id"] for row in rows]
            for table in ("social_login_code", "user_identity", "player", "organizer"):
                cur.execute(
                    f"DELETE FROM {table} WHERE user_id = ANY(%(ids)s)", {"ids": ids}  # nosec
                )
            cur.execute(
                "DELETE FROM user_identity WHERE starts_with(subject, %(p)s)", {"p": PREFIX}
            )
            cur.execute("DELETE FROM users WHERE id = ANY(%(ids)s)", {"ids": ids})
            connection.commit()
            KNOWN_IDS.clear()
    finally:
        connection.close()


def query(sql: str, **params) -> list:
    """Run a SELECT and return its rows."""
    connection = DbUtils.connect()

    try:
        with connection.cursor() as cur:
            cur.execute(sql, params)
            return cur.fetchall()
    finally:
        connection.close()


def execute(sql: str, **params) -> None:
    """Run a write and commit it."""
    connection = DbUtils.connect()

    try:
        with connection.cursor() as cur:
            cur.execute(sql, params)
            connection.commit()
    finally:
        connection.close()


def answer(body, status: int = 200) -> MagicMock:
    """What httpx hands back: a status and a JSON body."""
    response = MagicMock()
    response.json.return_value = body
    if status >= 400:
        response.raise_for_status.side_effect = httpx.HTTPStatusError(
            "boom", request=MagicMock(), response=MagicMock(status_code=status)
        )
    return response


class _Collector(logging.Handler):
    """Keeps every log line written during a test."""

    def __init__(self):
        super().__init__(logging.DEBUG)
        self.lines = []

    def emit(self, record):
        self.lines.append(record.getMessage())


@unittest.skipUnless(HAS_DATABASE, "needs a live database")
class TestSocialLoginE2E(TestCase):
    """The routes of /auth against the real database, with Google and Discord simulated"""

    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(app)

    def setUp(self):
        purge_prefix()

        env = patch.dict(os.environ, ENV)
        env.start()
        os.environ.pop("TURNSTILE_SECRET_KEY", None)
        self.addCleanup(env.stop)

        # What each simulated provider says about the person, replaced by the tests.
        self.profiles = {
            "google": {
                "sub": f"{PREFIX}g-1",
                "email": f"{PREFIX}ana@example.com",
                "email_verified": True,
                "name": "Ana Souza",
                "picture": "https://lh3.example.com/ana.png",
            },
            "discord": {
                "id": f"{PREFIX}d-1",
                "email": f"{PREFIX}bia@example.com",
                "verified": True,
                "global_name": "Bia",
                "username": "bia_01",
                "avatar": "abc123",
            },
        }
        self.provider_down = False
        self.http_calls = []
        patch("infrastructure.clients.social_provider_client.httpx.post", self._post).start()
        patch("infrastructure.clients.social_provider_client.httpx.get", self._get).start()

        self.mail = patch("application.services.users_service.ResendClient").start().return_value
        self.addCleanup(patch.stopall)

        self.logs = _Collector()
        logging.getLogger().addHandler(self.logs)
        self.addCleanup(logging.getLogger().removeHandler, self.logs)

    def tearDown(self):
        purge_prefix()

    # the simulated providers

    def _post(self, url, **kwargs):
        """The token endpoint of Google and Discord."""
        self.http_calls.append(("POST", url, kwargs))
        if self.provider_down:
            raise httpx.ConnectTimeout("provider is down")
        return answer({"access_token": TOKEN_FROM_PROVIDER})

    def _get(self, url, **kwargs):
        """The userinfo endpoint of Google and Discord."""
        self.http_calls.append(("GET", url, kwargs))
        if kwargs["headers"]["Authorization"] != f"Bearer {TOKEN_FROM_PROVIDER}":
            return answer({}, status=401)
        return answer(self.profiles["google" if url == GOOGLE_PROFILE_URL else "discord"])

    # helpers

    def start(self, provider: str):
        """Start the sign-in; returns the response, the state and the cookie header."""
        response = self.client.get(f"/auth/{provider}/start", follow_redirects=False)
        state = parse_qs(urlparse(response.headers["location"]).query)["state"][0]
        cookie = SimpleCookie(response.headers["set-cookie"])["bz_oauth_state"].value

        return response, state, {"Cookie": f"bz_oauth_state={cookie}"}

    def callback(self, provider: str = "google", **overrides):
        """Run start and callback the way a browser would; returns the callback response."""
        _, state, cookie = self.start(provider)
        params = {"code": "provider-code", "state": state, **overrides}
        params = {key: value for key, value in params.items() if value is not None}

        return self.client.get(
            f"/auth/{provider}/callback", params=params, headers=cookie, follow_redirects=False
        )

    @staticmethod
    def where(response):
        """Path and parameters of the Location of a redirect to the web app."""
        location = response.headers["location"]
        assert location.startswith(APP_LINK), location
        parsed = urlparse(location)

        if parsed.path in ("/entrar/social", "/completar-cadastro"):
            assert parsed.fragment, "Credentials must be sent in a fragment"
            assert not parsed.query, "Credentials must not be sent in a query"
            parameters = parsed.fragment
        else:
            parameters = parsed.query
        return parsed.path, {
            k: v[0] for k, v in parse_qs(parameters).items()
        }

    def ticket_of(self, provider: str = "google") -> str:
        """Sign in as a stranger and return the signup ticket."""
        path, params = self.where(self.callback(provider))
        self.assertEqual(path, "/completar-cadastro")

        return params["ticket"]

    def code_of(self, provider: str = "google") -> str:
        """Sign in as a known account and return the login code."""
        path, params = self.where(self.callback(provider))
        self.assertEqual(path, "/entrar/social", path)

        return params["code"]

    def signup(self, ticket: str, account_type: str = "player", **body):
        """Complete the signup."""
        payload = {
            "ticket": ticket,
            "username": f"{PREFIX}ana",
            "phone": "51999999999",
            "accountType": account_type,
        }

        response = self.client.post("/auth/social/signup", json={**payload, **body})
        # A test may delete this account, which anonymizes the email and hides it from the
        # prefix: the cleanup finds it by the id it was born with.
        KNOWN_IDS.update(row["id"] for row in self.users())

        return response

    def session_works(self, token: str) -> bool:
        """Whether a bearer token is accepted by a logged-in route."""
        response = self.client.get(
            "/notifications/me", headers={"Authorization": f"Bearer {token}"}
        )

        return response.status_code != 401

    @staticmethod
    def bearer(token: str) -> dict:
        """The Authorization header of a session token."""
        return {"Authorization": f"Bearer {token}"}

    def exchange(self, code: str):
        """Trade a login code for a session."""
        return self.client.post("/auth/social/exchange", json={"code": code})

    def users(self) -> list:
        """The accounts of this test."""
        return query(
            "SELECT * FROM users WHERE starts_with(email, %(p)s) ORDER BY id", p=PREFIX
        )

    def identities(self) -> list:
        """The identities of this test."""
        return query(
            "SELECT * FROM user_identity WHERE starts_with(subject, %(p)s) ORDER BY id", p=PREFIX
        )

    def register_with_password(self, email: str, password: str = "senha-da-ana-123") -> None:
        """Sign up the usual way; the account stays unconfirmed."""
        response = self.client.post(
            "/users",
            json={"username": f"{PREFIX}pw", "email": email, "password": password,
                  "phone": "51999999999"},
        )
        self.assertEqual(response.status_code, 201, response.text)

    # providers and start

    def test_providers_follow_the_environment(self):
        """Only the providers with id and secret appear; none means an empty list"""
        self.assertEqual(
            self.client.get("/auth/providers").json(), {"providers": ["google", "discord"]}
        )

        with patch.dict(os.environ, {"DISCORD_CLIENT_SECRET": ""}):
            self.assertEqual(self.client.get("/auth/providers").json(), {"providers": ["google"]})
            self.assertEqual(
                self.client.get("/auth/discord/start", follow_redirects=False).status_code, 404
            )

        with patch.dict(os.environ, clear=True):
            self.assertEqual(self.client.get("/auth/providers").json(), {"providers": []})
            for provider in ("google", "discord"):
                self.assertEqual(
                    self.client.get(f"/auth/{provider}/start", follow_redirects=False).status_code,
                    404,
                )

    def test_start_redirects_to_the_provider_with_a_locked_cookie(self):
        """302, state in the address and in an HttpOnly Secure Lax cookie on /auth for 10 minutes"""
        google, state, _ = self.start("google")
        discord, _, _ = self.start("discord")

        params = parse_qs(urlparse(google.headers["location"]).query)
        self.assertEqual(google.status_code, 302)
        self.assertTrue(google.headers["location"].startswith("https://accounts.google.com/"))
        self.assertEqual(params["scope"], ["openid email profile"])
        self.assertEqual(params["response_type"], ["code"])
        self.assertEqual(
            params["redirect_uri"], ["https://api.bp63b.example.com/auth/google/callback"]
        )
        self.assertEqual(params["client_id"], ["bp63b-google-id"])
        self.assertEqual(params["state"], [state])
        self.assertEqual(
            parse_qs(urlparse(discord.headers["location"]).query)["scope"], ["identify email"]
        )
        cookie = google.headers["set-cookie"].lower()
        for attribute in ("httponly", "secure", "samesite=lax", "max-age=600", "path=/auth"):
            self.assertIn(attribute, cookie)
        self.assertNotIn(CLIENT_SECRET, google.headers["location"])

    def test_an_unknown_provider_is_404_everywhere(self):
        """github is not one of the two"""
        self.assertEqual(self.client.get("/auth/github/start").status_code, 404)
        self.assertEqual(self.client.get("/auth/github/callback?code=c&state=s").status_code, 404)

    # the callback: the failures

    def test_a_state_that_is_wrong_or_has_no_cookie_creates_nothing(self):
        """sessao for a forged state, a missing state and a missing cookie; the cookie is cleared"""
        _, state, cookie = self.start("google")
        attempts = [
            {"state": "forged", "headers": cookie},
            {"state": None, "headers": cookie},
            {"state": state, "headers": {}},
            {"state": state, "headers": {"Cookie": "bz_oauth_state=another-browser"}},
        ]

        for attempt in attempts:
            with self.subTest(state=attempt["state"], cookie=attempt["headers"]):
                response = self.client.get(
                    "/auth/google/callback",
                    params={k: v for k, v in {"code": "c", "state": attempt["state"]}.items() if v},
                    headers=attempt["headers"],
                    follow_redirects=False,
                )

                self.assertEqual(response.status_code, 302)
                self.assertEqual(self.where(response), ("/login", {"erroSocial": "sessao"}))
                self.assertIn("max-age=0", response.headers["set-cookie"].lower())

        self.assertEqual((self.users(), self.identities(), self.http_calls), ([], [], []))

    def test_a_person_who_cancels_goes_back_to_the_login(self):
        """error=access_denied is cancelado; the provider is not called"""
        response = self.callback(error="access_denied", code=None)

        self.assertEqual(self.where(response), ("/login", {"erroSocial": "cancelado"}))
        self.assertEqual(self.http_calls, [])

    def test_forged_expired_or_foreign_state_never_calls_the_provider(self):
        """The URL and cookie must carry the same live JWT state minted for this provider."""
        _, state, _ = self.start("google")
        _, discord_state, _ = self.start("discord")
        claims = jwt.decode(state, ApiConfig.jwt_secret_key(), algorithms=["HS256"])
        expired = jwt.encode(
            {**claims, "exp": datetime.now(timezone.utc) - timedelta(seconds=1)},
            ApiConfig.jwt_secret_key(), algorithm="HS256",
        )
        foreign = jwt.encode(claims, "other-secret-with-at-least-32-bytes", algorithm="HS256")

        for bad in ("AAAA", expired, foreign, discord_state):
            with self.subTest(state=bad[:20]):
                response = self.client.get(
                    "/auth/google/callback", params={"code": "c", "state": bad},
                    headers={"Cookie": f"bz_oauth_state={bad}"}, follow_redirects=False,
                )
                self.assertEqual(response.status_code, 302)
                self.assertEqual(self.where(response), ("/login", {"erroSocial": "sessao"}))
        self.assertEqual((self.users(), self.identities(), self.http_calls), ([], [], []))

    def test_non_ascii_state_redirects_instead_of_raising_500(self):
        """A non-ASCII query compared with an ASCII cookie remains a session error."""
        response = self.client.get(
            "/auth/google/callback", params={"code": "c", "state": "é"},
            headers={"Cookie": "bz_oauth_state=abc"}, follow_redirects=False,
        )

        self.assertEqual(response.status_code, 302)
        self.assertEqual(self.where(response), ("/login", {"erroSocial": "sessao"}))
        self.assertEqual(self.http_calls, [])

    def test_a_provider_that_fails_is_a_provider_error(self):
        """Network failure: provedor, nothing created"""
        self.provider_down = True

        response = self.callback()

        self.assertEqual(self.where(response), ("/login", {"erroSocial": "provedor"}))
        self.assertEqual((self.users(), self.identities()), ([], []))

    def test_a_rejected_code_is_a_provider_error(self):
        """The provider answers 400 to the exchange of the code"""
        with patch(
            "infrastructure.clients.social_provider_client.httpx.post",
            lambda *a, **k: answer({"error": "invalid_grant"}, status=400),
        ):
            response = self.callback()

        self.assertEqual(self.where(response), ("/login", {"erroSocial": "provedor"}))

    def test_no_email_or_an_unverified_one_is_refused(self):
        """Google without email, Discord unverified: email_nao_verificado, nothing created"""
        self.profiles["google"]["email"] = None
        self.profiles["discord"]["verified"] = False

        for provider in ("google", "discord"):
            with self.subTest(provider=provider):
                response = self.callback(provider)

                self.assertEqual(
                    self.where(response), ("/login", {"erroSocial": "email_nao_verificado"})
                )

        self.assertEqual((self.users(), self.identities()), ([], []))

    def test_google_verified_integer_one_cannot_link_an_account(self):
        """JSON true is accepted; the integer 1 is not verified and creates no link."""
        self.register_with_password(f"{PREFIX}ana@example.com")
        self.profiles["google"]["email_verified"] = 1

        response = self.callback()

        self.assertEqual(self.where(response), ("/login", {"erroSocial": "email_nao_verificado"}))
        self.assertEqual(self.identities(), [])
        self.assertFalse(self.users()[0]["status"])

    def test_invalid_provider_profile_is_refused_before_a_ticket(self):
        """Invalid email or an oversized database value redirects with provedor, never a ticket."""
        original = self.profiles["google"].copy()
        for change in ({"email": "not-an-email"}, {"email": "a" * 256 + "@example.com"},
                       {"sub": "s" * 256}):
            with self.subTest(change=change):
                self.profiles["google"] = {**original, **change}
                response = self.callback()
                self.assertEqual(response.status_code, 302)
                self.assertEqual(self.where(response), ("/login", {"erroSocial": "provedor"}))
        self.assertEqual((self.users(), self.identities()), ([], []))

    def test_provider_name_is_capped_and_email_is_normalized_before_signup(self):
        """Only an email address is stored, and the name inside the ticket is at most 100."""
        self.profiles["google"].update(
            email=f"Ana <{PREFIX}ana@Example.com>", name="N" * 1000
        )

        ticket = self.ticket_of()
        info = self.client.post("/auth/social/signup/info", json={"ticket": ticket})
        created = self.signup(ticket)

        self.assertEqual(info.status_code, 200)
        self.assertEqual(info.json()["email"], f"{PREFIX}ana@example.com")
        self.assertEqual(info.json()["name"], "N" * 100)
        self.assertEqual(created.status_code, 201, created.text)
        self.assertEqual(self.users()[0]["email"], f"{PREFIX}ana@example.com")

    # the first access

    def test_first_access_signup_as_player_then_the_same_ticket_is_409(self):
        """Ticket, screen data, a confirmed account with link and player profile, a session"""
        ticket = self.ticket_of("google")

        info = self.client.post("/auth/social/signup/info", json={"ticket": ticket})
        created = self.signup(ticket)

        self.assertEqual(
            info.json(),
            {"provider": "google", "email": f"{PREFIX}ana@example.com", "name": "Ana Souza",
             "picture": "https://lh3.example.com/ana.png", "suggestedUsername": "AnaSouza"},
        )
        self.assertEqual(created.status_code, 201, created.text)
        self.assertEqual(created.json()["token_type"], "bearer")
        self.assertTrue(self.session_works(created.json()["token"]))
        (user,) = self.users()
        self.assertEqual(
            (user["name"], user["email"], user["phone"], user["status"]),
            (f"{PREFIX}ana", f"{PREFIX}ana@example.com", "51999999999", True),
        )
        self.assertTrue(user["password"].startswith("$2b$"))
        (identity,) = self.identities()
        self.assertEqual(
            (identity["user_id"], identity["provider"], identity["subject"], identity["email"]),
            (user["id"], "google", f"{PREFIX}g-1", f"{PREFIX}ana@example.com"),
        )
        self.assertEqual(len(query("SELECT 1 FROM player WHERE user_id = %(u)s", u=user["id"])), 1)
        self.assertEqual(
            len(query("SELECT 1 FROM organizer WHERE user_id = %(u)s", u=user["id"])), 0
        )
        self.mail.send_verification_email.assert_not_called()

        again = self.signup(ticket)

        self.assertEqual(again.status_code, 409)
        self.assertEqual(again.json()["resultData"]["description"], SIGNUP_CONFLICT)
        self.assertEqual(len(self.users()), 1)

    def test_first_access_signup_as_organizer_has_no_player_profile(self):
        """Discord this time: the account alone"""
        created = self.signup(self.ticket_of("discord"), account_type="organizer")

        self.assertEqual(created.status_code, 201, created.text)
        (user,) = self.users()
        self.assertTrue(user["status"])
        self.assertEqual(len(query("SELECT 1 FROM player WHERE user_id = %(u)s", u=user["id"])), 0)
        self.assertEqual(self.identities()[0]["provider"], "discord")

    def test_the_signup_validates_like_the_normal_one(self):
        """422 for a short username or phone and a missing or unknown type; 400 for a bad ticket"""
        ticket = self.ticket_of()

        for change in ({"username": "abcd"}, {"phone": "1234567"}, {"accountType": "admin"},
                       {"accountType": None}):
            with self.subTest(change=change):
                self.assertEqual(self.signup(ticket, **change).status_code, 422)

        for bad in ("garbage", ""):
            with self.subTest(ticket=bad):
                response = self.signup(bad)
                self.assertEqual(response.status_code, 400)
                self.assertEqual(response.json()["resultData"]["description"], SIGNUP_EXPIRED)

        info = self.client.post("/auth/social/signup/info", json={"ticket": "garbage"})
        self.assertEqual(info.status_code, 400)
        self.assertEqual(self.users(), [])

    def test_a_session_token_is_not_a_ticket(self):
        """The token a signup gives does not open another signup"""
        session = self.signup(self.ticket_of()).json()["token"]

        response = self.signup(session)

        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["resultData"]["description"], SIGNUP_EXPIRED)

    def test_the_email_that_became_taken_in_the_meantime_is_409(self):
        """Someone signs up with the e-mail after the ticket was minted, other case included"""
        ticket = self.ticket_of()
        self.register_with_password(f"{PREFIX}ANA@example.com")

        response = self.signup(ticket)

        self.assertEqual(response.status_code, 409)
        self.assertEqual(len(self.users()), 1)
        self.assertEqual(self.identities(), [])

    # the second access and the exchange

    def test_second_access_goes_straight_in_and_the_code_works_once(self):
        """Identity known: code, exchange gives a session, the second exchange is 400"""
        self.assertEqual(self.signup(self.ticket_of()).status_code, 201)

        code = self.code_of()
        first = self.client.post("/auth/social/exchange", json={"code": code})
        second = self.client.post("/auth/social/exchange", json={"code": code})

        self.assertEqual(first.status_code, 200, first.text)
        self.assertEqual(first.json()["token_type"], "bearer")
        self.assertTrue(self.session_works(first.json()["token"]))
        self.assertEqual(second.status_code, 400)
        self.assertEqual(second.json()["resultData"]["description"], EXCHANGE_EXPIRED)
        self.assertEqual(len(self.users()), 1)
        self.assertEqual(len(self.identities()), 1)

    def test_only_the_hash_of_the_code_is_in_the_database(self):
        """The row has the sha256 and a used_at once spent; the code itself is nowhere"""
        self.assertEqual(self.signup(self.ticket_of()).status_code, 201)
        code = self.code_of()
        (user,) = self.users()

        (row,) = query("SELECT * FROM social_login_code WHERE user_id = %(u)s", u=user["id"])

        self.assertEqual(len(row["code_hash"]), 64)
        self.assertNotEqual(row["code_hash"], code)
        self.assertIsNone(row["used_at"])
        self.client.post("/auth/social/exchange", json={"code": code})
        (spent,) = query("SELECT * FROM social_login_code WHERE user_id = %(u)s", u=user["id"])
        self.assertIsNotNone(spent["used_at"])

    def test_an_unknown_or_expired_code_is_400_and_the_expired_rows_are_swept(self):
        """Dead codes get the same answer, and the exchange deletes the rows that expired"""
        self.assertEqual(self.signup(self.ticket_of()).status_code, 201)
        (user,) = self.users()
        stale = hashlib.sha256(b"bp63b-stale-code").hexdigest()
        execute(
            "INSERT INTO social_login_code (code_hash, user_id, expires_at) "
            "VALUES (%(h)s, %(u)s, NOW() - INTERVAL '1 minute')",
            h=stale, u=user["id"],
        )

        expired = self.client.post("/auth/social/exchange", json={"code": "bp63b-stale-code"})
        unknown = self.client.post("/auth/social/exchange", json={"code": "never-issued"})

        for response in (expired, unknown):
            self.assertEqual(response.status_code, 400)
            self.assertEqual(response.json()["resultData"]["description"], EXCHANGE_EXPIRED)
        self.assertEqual(
            query("SELECT 1 FROM social_login_code WHERE code_hash = %(h)s", h=stale), []
        )

    def test_a_code_past_its_expiry_is_refused_even_if_unused(self):
        """The row exists, was never used, and is still 400"""
        self.assertEqual(self.signup(self.ticket_of()).status_code, 201)
        code = self.code_of()
        execute(
            "UPDATE social_login_code SET expires_at = NOW() - INTERVAL '1 second' "
            "WHERE used_at IS NULL AND user_id IN "
            "(SELECT id FROM users WHERE starts_with(email, %(p)s))",
            p=PREFIX,
        )

        response = self.client.post("/auth/social/exchange", json={"code": code})

        self.assertEqual(response.status_code, 400)

    def test_simultaneous_exchanges_of_the_same_code_give_one_session(self):
        """The spend is atomic: of eight at once, exactly one gets 200"""
        self.assertEqual(self.signup(self.ticket_of()).status_code, 201)
        code = self.code_of()

        with ThreadPoolExecutor(max_workers=8) as pool:
            statuses = list(
                pool.map(
                    lambda _: self.exchange(code).status_code,
                    range(8),
                )
            )

        self.assertEqual(sorted(statuses), [200] + [400] * 7)

    def test_a_code_of_an_account_deleted_meanwhile_gives_no_token(self):
        """The account is gone between the callback and the exchange"""
        created = self.signup(self.ticket_of())
        code = self.code_of()
        deleted = self.client.delete(
            "/users/me", headers=self.bearer(created.json()["token"])
        )

        response = self.client.post("/auth/social/exchange", json={"code": code})

        self.assertEqual(deleted.status_code, 204)
        self.assertEqual(response.status_code, 400)

    # linking by e-mail

    def test_a_verified_email_of_an_unconfirmed_account_links_and_confirms_it(self):
        """status false goes to true, the match ignores case, and the person gets in"""
        email = f"{PREFIX}link@example.com"
        self.register_with_password(email)
        self.profiles["google"]["email"] = f"{PREFIX}LINK@Example.com"
        self.assertFalse(self.users()[0]["status"])

        code = self.code_of()

        (user,) = self.users()
        self.assertTrue(user["status"])
        (identity,) = self.identities()
        self.assertEqual((identity["user_id"], identity["provider"]), (user["id"], "google"))
        self.assertEqual(identity["email"], f"{PREFIX}LINK@example.com")
        exchanged = self.client.post("/auth/social/exchange", json={"code": code})
        self.assertEqual(exchanged.status_code, 200)
        self.assertTrue(self.session_works(exchanged.json()["token"]))
        # The password was chosen before email ownership was proved: it is discarded.
        login = self.client.post(
            "/login", json={"email": email, "password": "senha-da-ana-123"}
        )
        self.assertEqual(login.status_code, 401)
        self.assertEqual(
            self.client.post("/users/forgot-password", json={"email": email}).status_code, 204
        )
        token = self.mail.send_password_reset_email.call_args.kwargs["token"]
        reset = self.client.post(
            "/users/reset-password", json={"token": token, "password": "nova-senha-da-vitima"}
        )
        self.assertEqual(reset.status_code, 204)
        new_login = self.client.post(
            "/login", json={"email": email, "password": "nova-senha-da-vitima"}
        )
        self.assertEqual(new_login.status_code, 200, new_login.text)
        self.assertTrue(self.session_works(new_login.json()["token"]))

    def test_a_verified_email_of_a_confirmed_account_preserves_its_password(self):
        """The known password of an already-confirmed owner remains valid after linking."""
        email = f"{PREFIX}confirmed@example.com"
        self.register_with_password(email)
        execute("UPDATE users SET status = TRUE WHERE email = %(email)s", email=email)
        old_hash = self.users()[0]["password"]
        self.profiles["google"]["email"] = email

        code = self.code_of()

        self.assertEqual(self.users()[0]["password"], old_hash)
        self.assertEqual(self.exchange(code).status_code, 200)
        login = self.client.post(
            "/login", json={"email": email, "password": "senha-da-ana-123"}
        )
        self.assertEqual(login.status_code, 200, login.text)

    def test_an_unverified_email_never_links(self):
        """The provider did not vouch for the address: error, no identity, no confirmation"""
        self.register_with_password(f"{PREFIX}link@example.com")
        self.profiles["discord"]["email"] = f"{PREFIX}link@example.com"
        self.profiles["discord"]["verified"] = False

        response = self.callback("discord")

        self.assertEqual(
            self.where(response), ("/login", {"erroSocial": "email_nao_verificado"})
        )
        self.assertEqual(self.identities(), [])
        self.assertFalse(self.users()[0]["status"])

    def test_a_deleted_account_is_anonymized_and_frees_its_email_and_identity(self):
        """The wipe is complete, and the same Google account signs up again as a new person"""
        created = self.signup(self.ticket_of())
        old_id = self.users()[0]["id"]

        deleted = self.client.delete("/users/me", headers=self.bearer(created.json()["token"]))

        self.assertEqual(deleted.status_code, 204)
        row = query("SELECT * FROM users WHERE id = %(id)s", id=old_id)[0]
        self.assertIsNotNone(row["deleted_at"])
        self.assertEqual(row["email"], f"deleted-{old_id}@anonymized.invalid")
        self.assertEqual(row["name"], f"deleted-user-{old_id}")
        self.assertIsNone(row["phone"])
        player = query("SELECT * FROM player WHERE user_id = %(id)s", id=old_id)[0]
        self.assertEqual(player["name"], "Deleted player")
        self.assertIsNone(player["email"])
        self.assertIsNone(player["phone"])
        self.assertEqual(self.identities(), [])

        again = self.signup(self.ticket_of())

        self.assertEqual(again.status_code, 201, again.text)
        new_users = self.users()
        self.assertEqual(len(new_users), 1)
        self.assertNotEqual(new_users[0]["id"], old_id)

    # acceptance 6: social-only accounts and the forgotten password

    def test_a_social_account_has_no_password_until_it_asks_for_one(self):
        """Password login fails; forgot-password sets a real one and then it works"""
        email = f"{PREFIX}ana@example.com"
        self.assertEqual(self.signup(self.ticket_of()).status_code, 201)

        def login(password):
            return self.client.post("/login", json={"email": email, "password": password})

        for guess in ("", "senha1234", email, f"{PREFIX}ana", "51999999999"):
            self.assertEqual(login(guess).status_code, 401, guess)

        self.assertEqual(
            self.client.post("/users/forgot-password", json={"email": email}).status_code, 204
        )
        token = self.mail.send_password_reset_email.call_args.kwargs["token"]
        reset = self.client.post(
            "/users/reset-password", json={"token": token, "password": "minha-senha-nova-1"}
        )

        self.assertEqual(reset.status_code, 204)
        done = login("minha-senha-nova-1")
        self.assertEqual(done.status_code, 200, done.text)
        self.assertTrue(self.session_works(done.json()["token"]))
        # The social entrance keeps working next to the password.
        exchanged = self.client.post("/auth/social/exchange", json={"code": self.code_of()})
        self.assertEqual(exchanged.status_code, 200)

    # nothing here is a session, and no secret leaks

    def test_neither_the_ticket_nor_the_code_is_a_session(self):
        """Used as bearer tokens on a logged-in route they are 401"""
        ticket = self.ticket_of()
        self.assertEqual(self.signup(ticket).status_code, 201)
        code = self.code_of()

        for credential in (ticket, code):
            response = self.client.get(
                "/notifications/me", headers={"Authorization": f"Bearer {credential}"}
            )
            self.assertEqual(response.status_code, 401)

    def test_no_secret_and_no_session_token_reaches_a_url_a_response_or_the_log(self):
        """Walk both flows and look at every address, body and log line"""
        seen = []
        credentials = ["provider-code"]
        for provider in ("google", "discord"):
            start, state, cookie = self.start(provider)
            credentials.append(state)
            callback = self.client.get(
                f"/auth/{provider}/callback",
                params={"code": "provider-code", "state": state},
                headers=cookie,
                follow_redirects=False,
            )
            seen += [start.headers["location"], callback.headers["location"], callback.text]
            credentials.append(self.where(callback)[1]["ticket"])
        ticket = self.ticket_of("google")
        credentials.append(ticket)
        created = self.signup(ticket)
        token = created.json()["token"]
        ticket = self.ticket_of("discord")
        credentials.append(ticket)
        seen.append(self.client.post(
            "/auth/social/signup/info", json={"ticket": ticket}).text)
        second_access = self.callback("google")
        seen.append(second_access.headers["location"])
        credentials.append(self.where(second_access)[1]["code"])

        log = "\n".join(self.logs.lines)
        everything = "\n".join(seen) + log
        self.assertEqual(self.where(second_access)[0], "/entrar/social")
        self.assertNotIn(CLIENT_SECRET, everything)
        self.assertNotIn(TOKEN_FROM_PROVIDER, everything)
        self.assertNotIn(token, everything)
        for credential in credentials:
            self.assertNotIn(credential, log)
