"""
@module: test security service
"""
from datetime import datetime, timedelta, timezone
from unittest import TestCase
from unittest.mock import patch

import jwt

from application.services.security_service import SecurityService
from utils.exceptions.common_exceptions import InvalidEmailException


class TestSecurityService(TestCase):
    """Test SecurityService class"""

    def setUp(self):
        self.sut = SecurityService()

    def test_hash_password_generates_different_hashes(self):
        """Test that hashing the same password twice generates different hashes (due to salt)."""

        password = "mysecret"

        hash1 = self.sut.hash_password(password)
        hash2 = self.sut.hash_password(password)

        self.assertNotEqual(hash1, hash2)
        self.assertTrue(hash1.startswith("$2b$"))  # bcrypt prefix
        self.assertTrue(hash2.startswith("$2b$"))

    def test_verify_password_success(self):
        """Test that verify_password returns True for correct password."""

        password = "mysecret"

        hashed = self.sut.hash_password(password)

        result = self.sut.verify_password(password, hashed)
        self.assertTrue(result)

    def test_verify_password_failure(self):
        """Test that verify_password returns False for wrong password."""

        password = "mysecret"

        hashed = self.sut.hash_password(password)

        result = self.sut.verify_password("wrongpassword", hashed)
        self.assertFalse(result)


SECRET = "bp62b-secret-long-enough-for-hs256-tests"
HASH = "$2b$12$bp62b.hash.of.the.current.password.xxxxxxxxxxxxxxxxxxxxxxxxx"


@patch("application.services.security_service.ApiConfig.jwt_secret_key", return_value=SECRET)
class TestPasswordResetToken(TestCase):
    """The password reset token and its separation from the login token"""

    def setUp(self):
        self.sut = SecurityService()

    def _forged(self, **claims) -> str:
        """A token signed with the real key, with the claims given."""
        payload = {"sub": "a@example.com", "exp": datetime.now(timezone.utc) + timedelta(minutes=5)}
        payload.update(claims)
        return jwt.encode(payload, SECRET, algorithm="HS256")

    def test_token_carries_purpose_30_minutes_and_a_fingerprint_not_the_hash(self, unused_secret):
        """purpose, exp 30 min ahead and pwd as a 16 character HMAC of the hash"""
        token = self.sut.create_password_reset_token(email="a@example.com", password_hash=HASH)

        payload = jwt.decode(token, SECRET, algorithms=["HS256"])
        left = payload["exp"] - datetime.now(timezone.utc).timestamp()

        self.assertEqual(payload["sub"], "a@example.com")
        self.assertEqual(payload["purpose"], "password_reset")
        self.assertEqual(len(payload["pwd"]), 16)
        self.assertNotIn(HASH, token)
        self.assertNotIn(HASH[:16], payload["pwd"])
        self.assertTrue(29 * 60 < left <= 30 * 60)

    def test_fingerprint_follows_the_hash(self, unused_secret):
        """A new hash (new password) no longer matches the fingerprint of the old one"""
        token = self.sut.create_password_reset_token(email="a@example.com", password_hash=HASH)
        pwd = jwt.decode(token, SECRET, algorithms=["HS256"])["pwd"]

        self.assertTrue(self.sut.fingerprint_matches(pwd, HASH))
        self.assertFalse(self.sut.fingerprint_matches(pwd, HASH + "x"))
        self.assertFalse(self.sut.fingerprint_matches(None, HASH))
        self.assertFalse(self.sut.fingerprint_matches(123, HASH))

    def test_reset_token_decodes_as_a_reset_token(self, unused_secret):
        """The reset decoder accepts what the reset creator makes"""
        token = self.sut.create_password_reset_token(email="a@example.com", password_hash=HASH)

        self.assertEqual(self.sut.decode_password_reset_token(token)["sub"], "a@example.com")

    def test_reset_token_is_refused_as_login_and_as_email_confirmation(self, unused_secret):
        """decode_token is what get_current_user and /users/verify use"""
        token = self.sut.create_password_reset_token(email="a@example.com", password_hash=HASH)

        with self.assertRaises(InvalidEmailException):
            self.sut.decode_token(token)

    def test_a_session_token_names_the_account_and_a_link_token_does_not(self, unused_secret):
        """`uid` is what ties a session to one account, whoever owns the email later"""
        session = self.sut.create_json_web_token(email="a@example.com", time=60, user_id=7)
        link = self.sut.create_json_web_token(email="a@example.com", time=30)

        self.assertEqual(self.sut.decode_token(session)["uid"], 7)
        self.assertNotIn("uid", self.sut.decode_token(link))

    def test_login_token_is_refused_as_reset_token(self, unused_secret):
        """A token with no purpose never resets a password"""
        token = self.sut.create_json_web_token(email="a@example.com", time=60)

        self.assertEqual(self.sut.decode_token(token)["sub"], "a@example.com")
        with self.assertRaises(InvalidEmailException):
            self.sut.decode_password_reset_token(token)

    def test_another_purpose_is_refused_as_reset_token(self, unused_secret):
        """Only password_reset opens the reset"""
        with self.assertRaises(InvalidEmailException):
            self.sut.decode_password_reset_token(self._forged(purpose="something_else"))

    def test_expired_and_foreign_signature_are_refused(self, unused_secret):
        """Expiry and signature are checked on the reset decoder too"""
        expired = self._forged(
            purpose="password_reset", exp=datetime.now(timezone.utc) - timedelta(seconds=1)
        )
        foreign = jwt.encode(
            {"sub": "a@example.com", "purpose": "password_reset"},
            "other-key-other-key-other-key-12", "HS256"
        )

        for token in (expired, foreign, "not-a-token"):
            with self.assertRaises(InvalidEmailException) as caught:
                self.sut.decode_password_reset_token(token)

            # a link that is invalid or expired has no `reason`: only the signup of a taken
            # e-mail carries `email_in_use`
            self.assertIsNone(caught.exception.reason)
            self.assertEqual(caught.exception.status_code, 400)

    def test_any_purpose_is_refused_as_a_login_token(self, unused_secret):
        """Not only password_reset: a token with purpose "foo" is not a session either"""
        for purpose in ("foo", "password_reset", "", None):
            with self.assertRaises(InvalidEmailException):
                self.sut.decode_token(self._forged(purpose=purpose))

    def test_the_refusals_speak_portuguese(self, unused_secret):
        """Expired, invalid and wrong-purpose tokens carry the texts the screens show"""
        expired = self._forged(exp=datetime.now(timezone.utc) - timedelta(seconds=1))
        cases = (
            (expired, "Este link venceu. Peça um novo."),
            ("not-a-token", "Link inválido. Confira se copiou o endereço inteiro ou peça um novo."),
            (
                self._forged(purpose="foo"),
                "Link inválido. Confira se copiou o endereço inteiro ou peça um novo.",
            ),
        )

        for token, message in cases:
            with self.assertRaises(InvalidEmailException) as caught:
                self.sut.decode_token(token)

            self.assertEqual(caught.exception.error_message, message)
            self.assertEqual(caught.exception.status_code, 400)


@patch("application.services.security_service.ApiConfig.jwt_secret_key", return_value=SECRET)
class TestOauthStateToken(TestCase):
    """The signed browser state is valid only for its own provider and ten minutes."""

    def test_state_has_a_nonce_provider_and_ten_minute_expiry(self, unused_secret):
        """Fresh calls have distinct nonces; the state is never a login token."""
        first = SecurityService.create_oauth_state_token("google")
        second = SecurityService.create_oauth_state_token("google")
        claims = SecurityService.decode_oauth_state_token(first, "google")

        self.assertEqual((claims["purpose"], claims["provider"]), ("oauth_state", "google"))
        self.assertNotEqual(first, second)
        self.assertGreaterEqual(len(claims["nonce"]), 40)
        left = claims["exp"] - datetime.now(timezone.utc).timestamp()
        self.assertTrue(9 * 60 < left <= 10 * 60)
        with self.assertRaises(InvalidEmailException):
            SecurityService.decode_token(first)

    def test_state_cannot_be_used_for_a_different_provider(self, unused_secret):
        """A Google browser state does not authorize a Discord callback."""
        state = SecurityService.create_oauth_state_token("google")

        with self.assertRaises(InvalidEmailException):
            SecurityService.decode_oauth_state_token(state, "discord")

    def test_expired_foreign_and_unsigned_states_are_rejected(self, unused_secret):
        """A matching cookie is insufficient without the correct signature and live expiry."""
        claims = {"purpose": "oauth_state", "provider": "google", "nonce": "n",
                  "exp": datetime.now(timezone.utc) + timedelta(minutes=10)}
        states = (
            jwt.encode({**claims, "exp": datetime.now(timezone.utc) - timedelta(seconds=1)},
                       SECRET, algorithm="HS256"),
            jwt.encode(claims, "other-secret-with-at-least-32-bytes", algorithm="HS256"),
            jwt.encode(claims, "", algorithm="none"),
            "AAAA",
        )
        for state in states:
            with self.subTest(state=state[:20]), self.assertRaises(InvalidEmailException):
                SecurityService.decode_oauth_state_token(state, "google")

    def test_missing_claims_or_other_token_purposes_are_rejected(self, unused_secret):
        """A state always needs purpose, provider, a nonce and an expiry."""
        claims = {"purpose": "oauth_state", "provider": "google", "nonce": "n",
                  "exp": datetime.now(timezone.utc) + timedelta(minutes=10)}
        for missing in claims:
            state = jwt.encode({k: v for k, v in claims.items() if k != missing},
                               SECRET, algorithm="HS256")
            with self.subTest(missing=missing), self.assertRaises(InvalidEmailException):
                SecurityService.decode_oauth_state_token(state, "google")
        for change in ({"purpose": "social_signup"}, {"nonce": ""}, {"nonce": 1}):
            state = jwt.encode({**claims, **change}, SECRET, algorithm="HS256")
            with self.subTest(change=change), self.assertRaises(InvalidEmailException):
                SecurityService.decode_oauth_state_token(state, "google")


@patch("application.services.security_service.ApiConfig.jwt_secret_key", return_value=SECRET)
class TestSocialSignupToken(TestCase):
    """The ticket of the social signup and its separation from the other tokens"""

    CLAIMS = {
        "provider": "discord",
        "subject": "777",
        "email": "bia@example.com",
        "name": "Bia",
        "picture": None,
    }

    def test_ticket_carries_the_claims_the_purpose_and_30_minutes(self, unused_secret):
        """Round trip through the social decoder"""
        token = SecurityService.create_social_signup_token(self.CLAIMS)

        payload = SecurityService.decode_social_signup_token(token)

        self.assertEqual({key: payload[key] for key in self.CLAIMS}, self.CLAIMS)
        self.assertEqual(payload["purpose"], "social_signup")
        left = payload["exp"] - datetime.now(timezone.utc).timestamp()
        self.assertTrue(29 * 60 < left <= 30 * 60)

    def test_ticket_is_never_a_session(self, unused_secret):
        """decode_token, the door of every protected route, refuses it"""
        token = SecurityService.create_social_signup_token(self.CLAIMS)

        with self.assertRaises(InvalidEmailException):
            SecurityService.decode_token(token)

    def test_other_tokens_are_not_tickets(self, unused_secret):
        """A session, a reset token and garbage do not open the signup"""
        tokens = (
            SecurityService.create_json_web_token("bia@example.com", 60),
            SecurityService.create_password_reset_token("bia@example.com", HASH),
            "not-a-token",
        )

        for token in tokens:
            with self.assertRaises(InvalidEmailException):
                SecurityService.decode_social_signup_token(token)

    def test_ticket_does_not_open_the_password_reset(self, unused_secret):
        """The two purposes are not interchangeable"""
        token = SecurityService.create_social_signup_token(self.CLAIMS)

        with self.assertRaises(InvalidEmailException):
            SecurityService.decode_password_reset_token(token)
