"""
@module: test_auth_dependency
"""
from datetime import datetime, timedelta, timezone
from unittest import TestCase
from unittest.mock import MagicMock, patch

import jwt
from fastapi.security import HTTPAuthorizationCredentials

from api.dependencies.auth import get_current_user
from application.domain.enums.token_types import TokenType
from application.domain.models.user import User
from utils.exceptions.common_exceptions import UnauthorizedException

SECRET = "a-secret-long-enough-for-hs256-tests"
EMAIL = "matheus@example.com"


def _token(token_type: str = TokenType.ACCESS.value, minutes: int = 30) -> str:
    """Mint a token with the given purpose and lifetime."""
    payload = {
        "sub": EMAIL,
        "type": token_type,
        "exp": datetime.now(timezone.utc) + timedelta(minutes=minutes),
    }
    return jwt.encode(payload, SECRET, algorithm="HS256")


def _credentials(token: str) -> HTTPAuthorizationCredentials:
    """Wrap a token the way the bearer scheme delivers it."""
    return HTTPAuthorizationCredentials(scheme="Bearer", credentials=token)


class TestAuthDependency(TestCase):
    """Test the dependency that guards every authenticated endpoint"""

    def setUp(self):
        self.repo = MagicMock()
        self.user = User(id=1, name="Matheus", email=EMAIL, phone="5551999999999", status=True)
        self.repo.get_by_email.return_value = self.user

        self.config_patch = patch(
            "api.dependencies.auth.ApiConfig.jwt_secret_key", return_value=SECRET
        )
        self.repo_patch = patch(
            "api.dependencies.auth.UsersRepository", return_value=self.repo
        )
        self.config_patch.start()
        self.repo_patch.start()

    def tearDown(self):
        self.config_patch.stop()
        self.repo_patch.stop()

    def test_valid_access_token(self):
        """A fresh access token resolves to its owner"""
        result = get_current_user(credentials=_credentials(_token()))

        self.assertEqual(result.email, EMAIL)

    def test_missing_credentials(self):
        """No Authorization header means no access"""
        with self.assertRaises(UnauthorizedException):
            get_current_user(credentials=None)

    def test_token_signed_with_another_secret(self):
        """A token forged elsewhere is refused"""
        forged = jwt.encode({"sub": EMAIL, "type": "access"}, "other-secret", algorithm="HS256")

        with self.assertRaises(UnauthorizedException):
            get_current_user(credentials=_credentials(forged))

    def test_expired_token(self):
        """An expired token is refused"""
        with self.assertRaises(UnauthorizedException):
            get_current_user(credentials=_credentials(_token(minutes=-1)))

    def test_email_verification_token_is_not_a_credential(self):
        """The token inside the confirmation link cannot open the API"""
        link_token = _token(token_type=TokenType.EMAIL_VERIFICATION.value)

        with self.assertRaises(UnauthorizedException):
            get_current_user(credentials=_credentials(link_token))

    def test_token_without_type(self):
        """Tokens minted before the purpose claim existed stop working"""
        legacy = jwt.encode({"sub": EMAIL}, SECRET, algorithm="HS256")

        with self.assertRaises(UnauthorizedException):
            get_current_user(credentials=_credentials(legacy))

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
