"""
@module e2e.test_password_reset_e2e

End-to-end of the forgot/reset password routes and of the captcha on the login:
the real app, the real database. Skips when there is no Postgres, which is the
case on the pipeline runner.

The two providers are stubbed: the mail (Resend) and the captcha (Cloudflare).
No test goes to the internet. Every account here has an email starting with
`bp62b-`, and the cleanup deletes by that literal prefix, printing what it
deletes before it does.
"""

import logging
import os
import unittest
from datetime import datetime, timedelta, timezone
from unittest import TestCase
from unittest.mock import MagicMock, patch

import httpx
import jwt
from fastapi.testclient import TestClient

from application.services.security_service import SecurityService
from main import app
from tests.e2e.e2e_support import auth_header, database_available
from utils.sql_db_utils import DbUtils

HAS_DATABASE = database_available()

PREFIX = "bp62b-"
EMAIL = f"{PREFIX}reset@example.com"
STRANGER = f"{PREFIX}nobody@example.com"
OLD_PASSWORD = "senha-antiga-123"
NEW_PASSWORD = "senha-nova-456"
CAPTCHA_SECRET = "2x0000000000000000000000000000000AA"
RESET_MESSAGE = "Este link venceu ou já foi usado. Peça um novo."
ROBOT_MESSAGE = "Confirme que você não é um robô e tente de novo."
OUTAGE_MESSAGE = "Não foi possível conferir o captcha agora. Tente de novo em instantes."


# Ids of the accounts this file created. A deleted account is anonymized, so its email
# no longer carries the prefix: the cleanup has to find it by the id it was born with.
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
            print(f"bp62b: deleting {len(rows)} account(s): {emails}")
            ids = [row["id"] for row in rows]
            for table in ("player", "organizer"):
                cur.execute(
                    f"DELETE FROM {table} WHERE user_id = ANY(%(ids)s)", {"ids": ids}  # nosec
                )
            cur.execute("DELETE FROM users WHERE id = ANY(%(ids)s)", {"ids": ids})
            connection.commit()
            KNOWN_IDS.clear()
    finally:
        connection.close()


def cloudflare_says(body=None, *, error: Exception = None) -> MagicMock:
    """A stand-in for httpx.post answering as Cloudflare would."""
    post = MagicMock()
    if error is not None:
        post.side_effect = error
    else:
        post.return_value.json.return_value = body
    return post


class _Collector(logging.Handler):
    """Keeps every log line written during a test."""

    def __init__(self):
        super().__init__(logging.DEBUG)
        self.lines = []

    def emit(self, record):
        self.lines.append(record.getMessage())


@unittest.skipUnless(HAS_DATABASE, "needs a live database")
class TestPasswordResetE2E(TestCase):
    """forgot-password, reset-password and the captcha, against the real routes"""

    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(app)

    def setUp(self):
        purge_prefix()

        # The captcha is off unless a test turns it on, whatever the machine has set.
        env = patch.dict(os.environ)
        env.start()
        os.environ.pop("TURNSTILE_SECRET_KEY", None)
        self.addCleanup(env.stop)

        self.mail = patch("application.services.users_service.ResendClient").start().return_value
        self.addCleanup(patch.stopall)

        self.logs = _Collector()
        logging.getLogger().addHandler(self.logs)
        self.addCleanup(logging.getLogger().removeHandler, self.logs)

        signup = self.client.post(
            "/users",
            json={
                "username": f"{PREFIX}user",
                "email": EMAIL,
                "password": OLD_PASSWORD,
                "phone": "5551999999999",
            },
        )
        self.assertEqual(signup.status_code, 201, signup.text)

        connection = DbUtils.connect()
        try:
            with connection.cursor() as cur:
                cur.execute("SELECT id FROM users WHERE email = %(email)s", {"email": EMAIL})
                KNOWN_IDS.add(cur.fetchone()["id"])
        finally:
            connection.close()

    def tearDown(self):
        purge_prefix()

    # helpers

    def forgot(self, email: str = EMAIL, **body):
        """Ask for the link."""
        return self.client.post("/users/forgot-password", json={"email": email, **body})

    def reset_token(self) -> str:
        """Ask for the link for the test account and return the token that was emailed."""
        self.mail.send_password_reset_email.reset_mock()
        self.assertEqual(self.forgot().status_code, 204)
        return self.mail.send_password_reset_email.call_args.kwargs["token"]

    def reset(self, token: str, password: str = NEW_PASSWORD):
        """Use the link."""
        body = {"token": token, "password": password}
        return self.client.post("/users/reset-password", json=body)

    def login(self, password: str, **body):
        """Log the test account in by email."""
        return self.client.post("/login", json={"email": EMAIL, "password": password, **body})

    def captcha_on(self, post: MagicMock):
        """Turn the captcha on, with Cloudflare answered by `post`."""
        os.environ["TURNSTILE_SECRET_KEY"] = CAPTCHA_SECRET
        patch("infrastructure.clients.turnstile_client.httpx.post", post).start()

    # forgot-password: same answer, with or without account

    def test_forgot_password_answers_the_same_for_an_account_and_for_a_stranger(self):
        """204, empty body and the same headers; only the account gets an email"""
        known = self.forgot(EMAIL)
        unknown = self.forgot(STRANGER)

        self.assertEqual((known.status_code, known.content), (204, b""))
        self.assertEqual((unknown.status_code, unknown.content), (204, b""))
        self.assertEqual(dict(known.headers), dict(unknown.headers))
        self.mail.send_password_reset_email.assert_called_once()
        self.assertEqual(self.mail.send_password_reset_email.call_args.kwargs["email"], EMAIL)

    def test_forgot_password_with_the_provider_down_still_answers_204(self):
        """A Resend failure only reaches the log"""
        self.mail.send_password_reset_email.side_effect = RuntimeError("resend is down")

        self.assertEqual(self.forgot().status_code, 204)

    def test_forgot_password_serves_an_account_that_never_confirmed_its_email(self):
        """The test account is unconfirmed right after the signup"""
        self.assertIsInstance(self.reset_token(), str)

    def test_forgot_password_sends_nothing_for_a_deleted_account(self):
        """A logical delete takes the account out of the reset"""
        token = self.reset_token()
        self.assertEqual(self.reset(token).status_code, 204)
        deleted = self.client.delete("/users/me", headers=auth_header(EMAIL))
        self.assertEqual(deleted.status_code, 204)
        self.mail.send_password_reset_email.reset_mock()

        self.assertEqual(self.forgot().status_code, 204)
        self.mail.send_password_reset_email.assert_not_called()

    def test_forgot_password_with_a_malformed_email_is_422(self):
        """EmailStr"""
        self.assertEqual(self.forgot("not-an-email").status_code, 422)

    # reset-password

    def test_the_link_changes_the_password_confirms_the_email_and_works_once(self):
        """New password logs in, the old one does not, the account is confirmed, link spent"""
        self.assertEqual(self.login(OLD_PASSWORD).status_code, 403)  # not confirmed yet
        token = self.reset_token()

        done = self.reset(token)

        self.assertEqual((done.status_code, done.content), (204, b""))
        self.assertEqual(self.login(NEW_PASSWORD).status_code, 200)
        self.assertEqual(self.login(OLD_PASSWORD).status_code, 401)

        again = self.reset(token, "outra-senha-789")

        self.assertEqual(again.status_code, 400)
        self.assertEqual(again.json()["resultData"]["description"], RESET_MESSAGE)
        self.assertEqual(self.login(NEW_PASSWORD).status_code, 200)

    def test_two_links_asked_in_a_row_both_work_until_one_is_used(self):
        """Uso único is about the password changing, not about the number of links"""
        first = self.reset_token()
        second = self.reset_token()

        self.assertEqual(self.reset(first).status_code, 204)
        self.assertEqual(self.reset(second).status_code, 400)

    def test_a_link_older_than_30_minutes_is_400(self):
        """Same token, signed again with an expiry in the past"""
        payload = jwt.decode(self.reset_token(), os.environ["JWT_SECRET_KEY"], algorithms=["HS256"])
        payload["exp"] = datetime.now(timezone.utc) - timedelta(minutes=1)
        expired = jwt.encode(payload, os.environ["JWT_SECRET_KEY"], algorithm="HS256")

        answer = self.reset(expired)

        self.assertEqual(answer.status_code, 400)
        self.assertEqual(answer.json()["resultData"]["description"], RESET_MESSAGE)
        self.assertEqual(self.login(OLD_PASSWORD).status_code, 403)  # nothing changed

    def test_a_login_token_does_not_reset_a_password(self):
        """A session token has no purpose"""
        answer = self.reset(SecurityService.create_json_web_token(EMAIL, 30))

        self.assertEqual(answer.status_code, 400)
        self.assertEqual(answer.json()["resultData"]["description"], RESET_MESSAGE)

    def test_a_reset_token_is_not_a_login_nor_an_email_confirmation(self):
        """It opens neither a guarded route (401) nor /users/verify (400); a login token does"""
        self.assertEqual(self.reset(self.reset_token()).status_code, 204)  # confirmed now
        token = self.reset_token()
        as_login = {"Authorization": f"Bearer {token}"}

        self.assertEqual(self.client.get("/notifications/me", headers=as_login).status_code, 401)
        self.assertEqual(self.client.delete("/users/me", headers=as_login).status_code, 401)
        self.assertEqual(self.client.get("/users/verify", params={"token": token}).status_code, 400)
        as_session = self.client.get("/notifications/me", headers=auth_header(EMAIL))
        self.assertEqual(as_session.status_code, 200)
        self.assertEqual(self.login(NEW_PASSWORD).status_code, 200)  # no delete happened

    def test_a_link_of_a_deleted_account_is_400(self):
        """The token is good, the account is gone"""
        self.assertEqual(self.reset(self.reset_token()).status_code, 204)
        token = self.reset_token()
        deleted = self.client.delete("/users/me", headers=auth_header(EMAIL))
        self.assertEqual(deleted.status_code, 204)

        answer = self.reset(token)

        self.assertEqual(answer.status_code, 400)
        self.assertEqual(answer.json()["resultData"]["description"], RESET_MESSAGE)

    def test_validation_of_the_reset_body(self):
        """Short password and missing token are 422; garbage in the token is the usual 400"""
        token = self.reset_token()

        self.assertEqual(self.reset(token, "1234567").status_code, 422)
        no_token = self.client.post("/users/reset-password", json={"password": NEW_PASSWORD})
        self.assertEqual(no_token.status_code, 422)
        self.assertEqual(self.reset("garbage").status_code, 400)
        self.assertEqual(self.reset("").status_code, 400)
        self.assertEqual(self.reset(token).status_code, 204)  # the short password burnt nothing

    # captcha

    def test_forgot_password_with_the_captcha_on(self):
        """No token and a refused token are 400, Cloudflare out is 503, an accepted token is 204"""
        post = cloudflare_says({"success": False})
        self.captcha_on(post)

        self.assertEqual(self.forgot().status_code, 400)
        refused = self.forgot(captchaToken="bad")
        self.assertEqual(refused.status_code, 400)
        self.assertEqual(refused.json()["resultData"]["description"], ROBOT_MESSAGE)
        self.mail.send_password_reset_email.assert_not_called()

        post.side_effect = httpx.ConnectTimeout("slow")
        down = self.forgot(captchaToken="any")
        self.assertEqual(down.status_code, 503)
        self.assertEqual(down.json()["resultData"]["description"], OUTAGE_MESSAGE)
        self.mail.send_password_reset_email.assert_not_called()

        post.side_effect = None
        post.return_value.json.return_value = {"success": True}
        self.assertEqual(self.forgot(captchaToken="good").status_code, 204)
        self.mail.send_password_reset_email.assert_called_once()
        self.assertEqual(post.call_args.kwargs["data"]["response"], "good")
        self.assertEqual(post.call_args.kwargs["data"]["remoteip"], "testclient")
        self.assertEqual(post.call_args.kwargs["timeout"], 5)

    def test_login_with_the_captcha_on_is_checked_before_the_password(self):
        """400, 400, 503 without ever reaching the bcrypt; an accepted token logs in"""
        self.assertEqual(self.reset(self.reset_token()).status_code, 204)
        post = cloudflare_says({"success": False})
        self.captcha_on(post)

        with patch.object(SecurityService, "verify_password") as bcrypt:
            self.assertEqual(self.login(NEW_PASSWORD).status_code, 400)
            self.assertEqual(self.login(NEW_PASSWORD, captchaToken="bad").status_code, 400)
            post.side_effect = httpx.ConnectError("down")
            self.assertEqual(self.login(NEW_PASSWORD, captchaToken="any").status_code, 503)
            bcrypt.assert_not_called()

        post.side_effect = None
        post.return_value.json.return_value = {"success": True}
        self.assertEqual(self.login(NEW_PASSWORD, captchaToken="good").status_code, 200)
        self.assertEqual(self.login("senha-errada-1", captchaToken="good").status_code, 401)

    def test_reset_password_asks_for_no_captcha(self):
        """The token proves the email; Cloudflare is not called on this route"""
        token = self.reset_token()
        post = cloudflare_says({"success": False})
        self.captcha_on(post)

        self.assertEqual(self.reset(token).status_code, 204)
        post.assert_not_called()

    def test_without_the_secret_login_and_forgot_work_as_before_and_warn(self):
        """Captcha off: no field needed, no call to Cloudflare, a warning in the log"""
        with patch("infrastructure.clients.turnstile_client.httpx.post") as post:
            self.assertEqual(self.forgot().status_code, 204)
            self.assertEqual(self.login(OLD_PASSWORD).status_code, 403)

        post.assert_not_called()
        warning = "captcha desligado: TURNSTILE_SECRET_KEY ausente"
        self.assertTrue(any(warning in line for line in self.logs.lines))

    def test_the_captcha_secret_never_shows_up_in_a_log_or_an_answer(self):
        """Refused, down and accepted: the secret is in none of the answers or the log lines"""
        post = cloudflare_says({"success": False})
        self.captcha_on(post)
        answers = [self.forgot(captchaToken="bad"), self.login(OLD_PASSWORD, captchaToken="bad")]
        post.side_effect = httpx.ConnectError(f"cannot reach, secret {CAPTCHA_SECRET}")
        answers.append(self.forgot(captchaToken="any"))

        for answer in answers:
            self.assertNotIn(CAPTCHA_SECRET, answer.text)
            self.assertNotIn(CAPTCHA_SECRET, str(dict(answer.headers)))
        self.assertTrue(self.logs.lines)
        self.assertFalse([line for line in self.logs.lines if CAPTCHA_SECRET in line])

    def test_forgot_password_with_the_provider_failing_in_any_way_still_answers_204(self):
        """Not only RuntimeError: a ValueError from the provider is just as quiet"""
        for failure in (ValueError("bad payload"), KeyError("id"), OSError("network")):
            self.mail.send_password_reset_email.side_effect = failure

            answer = self.forgot()

            self.assertEqual((answer.status_code, answer.content), (204, b""))

    def test_a_token_with_any_purpose_is_not_a_login(self):
        """purpose "foo" is refused by a guarded route (401) and by the confirmation (400)"""
        self.assertEqual(self.reset(self.reset_token()).status_code, 204)  # confirmed now
        foo = jwt.encode(
            {
                "sub": EMAIL,
                "exp": datetime.now(timezone.utc) + timedelta(minutes=5),
                "purpose": "foo",
            },
            os.environ["JWT_SECRET_KEY"],
            algorithm="HS256",
        )

        refused = self.client.get("/notifications/me", headers={"Authorization": f"Bearer {foo}"})

        self.assertEqual(refused.status_code, 401)
        self.assertEqual(self.client.get("/users/verify", params={"token": foo}).status_code, 400)

    def test_the_refusals_are_in_portuguese(self):
        """Wrong password, expired token and malformed token carry the new texts"""
        wrong = self.login("senha-errada-1")
        self.assertEqual(wrong.status_code, 401)
        self.assertEqual(wrong.json()["detail"], "E-mail, usuário ou senha incorretos.")

        expired = jwt.encode(
            {"sub": EMAIL, "exp": datetime.now(timezone.utc) - timedelta(minutes=1)},
            os.environ["JWT_SECRET_KEY"],
            algorithm="HS256",
        )
        late = self.client.get("/users/verify", params={"token": expired})
        self.assertEqual(late.status_code, 400)
        self.assertEqual(
            late.json()["resultData"]["description"], "Este link venceu. Peça um novo."
        )

        invalid = "Sua sessão venceu. Entre de novo."
        garbage = self.client.get("/notifications/me", headers={"Authorization": "Bearer lixo"})
        self.assertEqual(garbage.status_code, 401)
        self.assertEqual(garbage.json()["resultData"]["description"], invalid)
        stale = self.client.get("/notifications/me", headers={"Authorization": f"Bearer {expired}"})
        self.assertEqual(stale.status_code, 401)
        self.assertEqual(stale.json()["resultData"]["description"], invalid)
