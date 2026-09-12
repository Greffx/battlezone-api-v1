"""
@module: test_users_service
"""
from unittest import TestCase
from unittest.mock import MagicMock, patch

import jwt
import pytest

from application.domain.models.user import User
from application.services.users_service import UsersService
from utils.exceptions.common_exceptions import (
    InvalidEmailException,
    UserException,
)


@pytest.mark.usefixtures("user")
class TestUsersService(TestCase):
    """Test UsersService class"""

    def setUp(self):
        self.repo = MagicMock()
        self.security_service = MagicMock()
        self.resend_client = MagicMock()

        self.sut = UsersService(
            repo=self.repo,
            security_service=self.security_service,
            resend_client=self.resend_client,
        )

    def test_create_user_success(self):
        """Test creating user successfully"""
        self.repo.get_by_email.return_value = None
        self.security_service.hash_password.return_value = "hashed_pwd"

        self.sut.create_user(
            username=self.user["name"],
            phone=self.user["phone"],
            password=self.user["password"],
            email=self.user["email"],
        )

        self.repo.create.assert_called_once()
        self.resend_client.send_verification_email.assert_called_once_with(
            email=self.user["email"],
            token=self.security_service.create_json_web_token.return_value,
        )

    def test_create_user_email_in_use(self):
        """Test create_user raises ProcessingError if email exists"""
        self.repo.get_by_email.return_value = User(**self.user)

        with self.assertRaises(InvalidEmailException):
            self.sut.create_user(
                username=self.user["name"],
                phone=self.user["phone"],
                password=self.user["password"],
                email=self.user["email"],
            )

    def test_get_user_by_email_success(self):
        """Test get_user_by_email returns user"""
        self.repo.get_by_email.return_value = User(**self.user)

        result = self.sut.get_user_by_email(self.user["email"])

        self.assertIsNotNone(result)
        self.assertEqual(result.email, self.user["email"])
        self.repo.get_by_email.assert_called_once_with(email=self.user["email"])

    def test_verify_user_email_success(self):
        """Test verify_user_email with valid token"""
        token_payload = {"sub": self.user["email"]}
        token = jwt.encode(token_payload, "secret", algorithm="HS256")

        with patch(
            "application.services.users_service.ApiConfig.jwt_secret_key",
            return_value="secret",
        ):
            self.repo.get_by_email.return_value = User(**self.user)

            result = self.sut.verify_user_email(token)

            self.assertTrue(result)
            self.repo.activate_user.assert_called_once()

    def test_verify_user_email_user_not_found(self):
        """Test verify_user_email raises ProcessingError if user not found"""
        token_payload = {"sub": self.user["email"]}
        token = jwt.encode(token_payload, "secret", algorithm="HS256")

        with patch(
            "application.services.users_service.ApiConfig.jwt_secret_key",
            return_value="secret",
        ):
            self.repo.get_by_email.return_value = None

            with self.assertRaises(UserException):
                self.sut.verify_user_email(token)

    def test_verify_user_email_expired_token(self):
        """Test verify_user_email raises InvalidEmailException if token expired"""
        with patch(
            "application.services.users_service.jwt.decode",
            side_effect=jwt.ExpiredSignatureError,
        ):
            with self.assertRaises(InvalidEmailException):
                self.sut.verify_user_email("fake_token")

    def test_verify_user_email_invalid_token(self):
        """Test verify_user_email raises InvalidEmailException if token invalid"""
        with patch(
            "application.services.users_service.jwt.decode",
            side_effect=jwt.InvalidTokenError,
        ):
            with self.assertRaises(InvalidEmailException):
                self.sut.verify_user_email("fake_token")

    def test_delete_user_success(self):
        """Test delete_user successfully deletes user"""
        self.repo.get_by_email.return_value = User(**self.user)
        self.repo.delete.return_value = True

        result = self.sut.delete_user(self.user["email"])

        self.assertTrue(result)
        self.repo.get_by_email.assert_called_once_with(email=self.user["email"])
        self.repo.delete.assert_called_once_with(email=self.user["email"])

    def test_delete_user_not_found(self):
        """Test delete_user raises UserException if user not found"""
        self.repo.get_by_email.return_value = None

        with self.assertRaises(UserException):
            self.sut.delete_user("notfound@example.com")

        self.repo.get_by_email.assert_called_once_with(email="notfound@example.com")
        self.repo.delete.assert_not_called()
