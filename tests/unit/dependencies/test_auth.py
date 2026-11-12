"""
@module: test_auth_dependency
"""
from datetime import datetime, timedelta, timezone
from unittest import TestCase
from unittest.mock import MagicMock, patch

import jwt
from fastapi.security import HTTPAuthorizationCredentials

from api.validation.user_auth import get_current_user
from application.domain.models.user import User
from utils.exceptions.common_exceptions import InvalidEmailException, UnauthorizedException

SECRET = "a-secret-long-enough-for-hs256-tests"
EMAIL = "matheus@example.com"


def _token(minutes: int = 30) -> str:
    """Mint a token with the given lifetime."""
    payload = {
        "sub": EMAIL,
        "uid": 1,
        "exp": datetime.now(timezone.utc) + timedelta(minutes=minutes),
    }
    return jwt.encode(payload, SECRET, algorithm="HS256")


def _credentials(token: str) -> HTTPAuthorizationCredentials:
    """Wrap a token the way the bearer scheme delivers it."""
    return HTTPAuthorizationCredentials(scheme="Bearer", credentials=token)


class TestAuthDependency(TestCase):
    """Test the dependency that guards every authenticated endpoint"""

    def setUp(self):
        self.security = MagicMock()
        self.repo = MagicMock()

        self.security.decode_token.return_value = {"sub": EMAIL, "uid": 1}
        self.security_patch = patch(
            "api.validation.user_auth.SecurityService", return_value=self.security
        )
        self.security_patch.start()

        self.user = User(
            id=1,
            name="Matheus",
            email=EMAIL,
            phone="5551999999999",
            status=True
        )

        self.repo.get_by_email.return_value = self.user

        self.repo_patch = patch(
            "api.validation.user_auth.UsersRepository",
            return_value=self.repo
        )

        self.repo_patch.start()

    def tearDown(self):
        self.repo_patch.stop()
        self.security_patch.stop()

    def test_valid_token(self):
        """A fresh token resolves to its owner"""
        result = get_current_user(credentials=_credentials(_token()))

        self.assertEqual(result.email, EMAIL)

    def test_a_token_of_another_account_with_the_same_email_is_refused(self):
        """A deleted account frees its email: the old token (uid 1) must not open the new
        account that signed up with it (id 2)"""
        self.user.id = 2

        with self.assertRaises(UnauthorizedException) as ctx:
            get_current_user(credentials=_credentials(_token()))

        self.assertEqual(ctx.exception.status_code, 401)
        self.assertEqual(ctx.exception.error_message, "Sua sessão venceu. Entre de novo.")

    def test_a_token_without_uid_is_not_a_session(self):
        """A confirmation link names only the email, so it never opens a guarded route"""
        self.security.decode_token.return_value = {"sub": EMAIL}

        with self.assertRaises(UnauthorizedException) as ctx:
            get_current_user(credentials=_credentials(_token()))

        self.assertEqual(ctx.exception.status_code, 401)

    def test_missing_credentials(self):
        """No Authorization header means no access"""
        with self.assertRaises(UnauthorizedException):
            get_current_user(credentials=None)

    def test_expired_or_invalid_token(self):
        """A token that fails to decode answers 401, not the 400 of email confirmation"""
        for message in ("Este link venceu. Peça um novo.", "Link inválido. Confira o endereço."):
            self.security.decode_token.side_effect = InvalidEmailException(message)

            with self.assertRaises(UnauthorizedException) as ctx:
                get_current_user(credentials=_credentials("not-a-valid-token"))

            self.assertEqual(ctx.exception.status_code, 401)
            # The link wording of decode_token must not reach a logged-in screen
            self.assertEqual(ctx.exception.error_message, "Sua sessão venceu. Entre de novo.")

    def test_unknown_user(self):
        """A valid token for a deleted account is refused"""
        self.repo.get_by_email.return_value = None

        with self.assertRaises(UnauthorizedException):
            get_current_user(credentials=_credentials(_token()))

    def test_user_with_unconfirmed_email(self):
        """An account that never confirmed the email cannot use the API"""
        self.repo.get_by_email.return_value = User(
            id=1, name="Matheus", email=EMAIL, phone="5551999999999", status=False
        )

        with self.assertRaises(UnauthorizedException):
            get_current_user(credentials=_credentials(_token()))
