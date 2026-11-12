"""
@module: test_users_service_password

Captcha on the login, forgot password and reset password, with the real token
code and the repository, the mail and the captcha provider mocked.
"""

from datetime import datetime, timedelta, timezone
from unittest import TestCase
from unittest.mock import MagicMock, patch

import jwt

from application.domain.models.user import User
from application.services.security_service import SecurityService
from application.services.users_service import UsersService
from utils.exceptions.common_exceptions import (
    CaptchaException,
    ExternalServiceException,
    UserException,
)

SECRET = "bp62b-secret-long-enough-for-hs256-tests"
OLD_HASH = "$2b$12$old.hash.of.the.current.password.xxxxxxxxxxxxxxxxxxxxxxxxxxxxx"
NEW_HASH = "$2b$12$the.new.hash.of.the.new.password.xxxxxxxxxxxxxxxxxxxxxxxxxxxxx"
RESET_MESSAGE = "Este link venceu ou já foi usado. Peça um novo."


def _account(**changes) -> User:
    """An account with a stored hash."""
    data = {
        "id": 5,
        "name": "bp62b-user",
        "phone": "5551999999999",
        "status": False,
        "email": "bp62b@example.com",
        "password": OLD_HASH,
    }
    data.update(changes)

    return User(**data)


@patch("application.services.security_service.ApiConfig.jwt_secret_key", return_value=SECRET)
class TestUsersServicePassword(TestCase):
    """The captcha before the password, and the forgot/reset flow"""

    def setUp(self):
        self.repo = MagicMock()
        self.resend_client = MagicMock()
        self.turnstile_client = MagicMock()
        self.sut = UsersService(
            repo=self.repo,
            security_service=SecurityService(),
            resend_client=self.resend_client,
            turnstile_client=self.turnstile_client,
            avatar_service=MagicMock(),
        )
        self.repo.get_by_email.return_value = _account()
        self.repo.reset_password.return_value = True

    def _token(self, **claims) -> str:
        """A reset token for the stored hash, with the claims replaced as asked."""
        payload = {
            "sub": "bp62b@example.com",
            "exp": datetime.now(timezone.utc) + timedelta(minutes=30),
            "purpose": "password_reset",
            "pwd": SecurityService.password_fingerprint(OLD_HASH),
        }
        payload.update(claims)

        return jwt.encode(payload, SECRET, algorithm="HS256")

    def _assert_refused(self, token: str):
        """The one message, the 400, and nothing written."""
        with self.assertRaises(UserException) as caught:
            self.sut.reset_password(token=token, password="nova-senha-123")

        self.assertEqual(caught.exception.error_message, RESET_MESSAGE)
        self.assertEqual(caught.exception.status_code, 400)
        self.repo.reset_password.assert_not_called()

    # captcha on the login

    def test_login_checks_the_captcha_before_the_lookup_and_the_bcrypt(self, unused_secret):
        """A refused captcha never reaches the repository or the password hash"""
        self.turnstile_client.verify.side_effect = CaptchaException("no robots")

        with patch.object(SecurityService, "verify_password") as verify_password:
            with self.assertRaises(CaptchaException):
                self.sut.user_login(
                    email="bp62b@example.com",
                    password="whatever-123",
                    captcha_token="widget-token",
                    remote_ip="203.0.113.7",
                )

        self.turnstile_client.verify.assert_called_once_with(
            token="widget-token", remote_ip="203.0.113.7"
        )
        self.repo.get_by_email.assert_not_called()
        verify_password.assert_not_called()

    def test_login_with_cloudflare_down_does_not_get_to_the_password(self, unused_secret):
        """The 503 of the captcha stops the login too"""
        self.turnstile_client.verify.side_effect = ExternalServiceException("down")

        with self.assertRaises(ExternalServiceException):
            self.sut.user_login(email="bp62b@example.com", password="whatever-123")

        self.repo.get_by_email.assert_not_called()

    def test_login_with_a_good_captcha_goes_on_to_the_credentials(self, unused_secret):
        """An accepted captcha leaves the credential answers as they were"""
        self.repo.get_by_email.return_value = _account(
            status=True, password=SecurityService.hash_password("senha-certa-1")
        )

        token = self.sut.user_login(
            email="bp62b@example.com", password="senha-certa-1", captcha_token="ok"
        )

        self.assertEqual(
            jwt.decode(token, SECRET, algorithms=["HS256"])["sub"], "bp62b@example.com"
        )
        self.turnstile_client.verify.assert_called_once_with(token="ok", remote_ip=None)

    # forgot password

    def test_forgot_password_sends_a_token_minted_for_the_current_hash(self, unused_secret):
        """Existing account: the link carries the fingerprint of the stored hash"""
        self.sut.send_password_reset_email(email="bp62b@example.com")

        sent = self.resend_client.send_password_reset_email.call_args.kwargs
        payload = SecurityService.decode_password_reset_token(sent["token"])

        self.assertEqual(sent["email"], "bp62b@example.com")
        self.assertEqual(payload["pwd"], SecurityService.password_fingerprint(OLD_HASH))

    def test_forgot_password_also_serves_an_unconfirmed_account(self, unused_secret):
        """The link proves the email is theirs, so status false does not hold it back"""
        self.repo.get_by_email.return_value = _account(status=False)

        self.sut.send_password_reset_email(email="bp62b@example.com")

        self.resend_client.send_password_reset_email.assert_called_once()

    def test_forgot_password_sends_nothing_to_an_unknown_or_deleted_account(self, unused_secret):
        """The repository does not find deleted accounts, so None covers both"""
        self.repo.get_by_email.return_value = None

        self.sut.send_password_reset_email(email="ninguem@example.com")

        self.resend_client.send_password_reset_email.assert_not_called()

    def test_forgot_password_never_raises_when_the_provider_fails(self, unused_secret):
        """Resend down, in whatever way it fails, is a line in the log"""
        for failure in (RuntimeError("resend is down"), ValueError("bad payload"), KeyError("x")):
            self.resend_client.send_password_reset_email.side_effect = failure

            with self.assertLogs("application.services.users_service", "ERROR"):
                self.sut.send_password_reset_email(email="bp62b@example.com")

    # reset password

    def test_reset_password_writes_the_new_hash_guarded_by_the_old_one(self, unused_secret):
        """A valid link replaces the hash, and the update names the hash it found"""
        self.sut.reset_password(token=self._token(), password="nova-senha-123")

        written = self.repo.reset_password.call_args.kwargs

        self.assertEqual(written["user_id"], 5)
        self.assertEqual(written["old_password"], OLD_HASH)
        self.assertTrue(SecurityService.verify_password("nova-senha-123", written["new_password"]))

    def test_reset_password_with_an_expired_token(self, unused_secret):
        """One second late is dead"""
        self._assert_refused(self._token(exp=datetime.now(timezone.utc) - timedelta(seconds=1)))

    def test_reset_password_already_used(self, unused_secret):
        """After the first use the stored hash changed, so the fingerprint no longer matches"""
        self.repo.get_by_email.return_value = _account(password=NEW_HASH)

        self._assert_refused(self._token())

    def test_reset_password_used_at_the_same_moment(self, unused_secret):
        """Two uses racing: the second finds the compare-and-set already spent"""
        self.repo.reset_password.return_value = False

        with self.assertRaises(UserException) as caught:
            self.sut.reset_password(token=self._token(), password="nova-senha-123")

        self.assertEqual(caught.exception.error_message, RESET_MESSAGE)

    def test_reset_password_with_a_login_token(self, unused_secret):
        """A session token has no purpose and no fingerprint"""
        self._assert_refused(
            SecurityService.create_json_web_token(email="bp62b@example.com", time=60)
        )

    def test_reset_password_with_another_purpose_or_a_bad_fingerprint(self, unused_secret):
        """Only a password_reset token that carries the right fingerprint opens it"""
        for claims in ({"purpose": "email_change"}, {"pwd": None}, {"pwd": "0" * 16}):
            self._assert_refused(self._token(**claims))

    def test_reset_password_for_a_deleted_account(self, unused_secret):
        """The repository does not find a deleted account"""
        self.repo.get_by_email.return_value = None

        self._assert_refused(self._token())

    def test_reset_password_with_garbage(self, unused_secret):
        """Not even a JWT"""
        self._assert_refused("not-a-token")
