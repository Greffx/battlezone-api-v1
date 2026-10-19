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
    EmailNotVerifiedException,
    InvalidEmailException,
    UserException,
)


@pytest.mark.usefixtures("user", "activate_user")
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
        self.repo.email_exists.return_value = False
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

    def test_create_user_survives_a_failing_email(self):
        """The account is kept when the confirmation email cannot be sent"""
        self.repo.email_exists.return_value = False
        self.security_service.hash_password.return_value = "hashed_pwd"
        self.resend_client.send_verification_email.side_effect = RuntimeError(
            "API key is invalid"
        )

        self.sut.create_user(
            username=self.user["name"],
            phone=self.user["phone"],
            password=self.user["password"],
            email=self.user["email"],
        )

        self.repo.create.assert_called_once()

    def test_create_user_email_in_use(self):
        """Test create_user raises ProcessingError if email exists"""
        self.repo.email_exists.return_value = True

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

        self.security_service.decode_token.return_value = {"sub": self.user["email"]}

        self.repo.get_by_email.return_value = User(**self.user)

        result = self.sut.verify_user_email("fake_token")

        self.assertTrue(result)

        self.repo.get_by_email.assert_called_once_with(email=self.user["email"])

        self.repo.activate_user.assert_called_once()

    def test_verify_user_email_user_not_found(self):
        """Test verify_user_email raises UserException if user not found"""

        self.security_service.decode_token.return_value = {"sub": self.user["email"]}

        self.repo.get_by_email.return_value = None

        with self.assertRaises(UserException):
            self.sut.verify_user_email("fake_token")

    def test_verify_user_email_expired_token(self):
        """Test verify_user_email raises InvalidEmailException if token expired"""
        self.security_service.decode_token.side_effect = InvalidEmailException(
            "Expired token."
        )

        with self.assertRaises(InvalidEmailException):
            self.sut.verify_user_email("fake_token")

    def test_verify_user_email_invalid_token(self):
        """Test verify_user_email raises InvalidEmailException if token invalid"""
        self.security_service.decode_token.side_effect = InvalidEmailException(
            "Invalid token."
        )
        with self.assertRaises(InvalidEmailException):
            self.sut.verify_user_email("fake_token")

    def test_delete_user_success(self):
        """Test delete_user successfully deletes user"""
        self.repo.delete.return_value = True

        result = self.sut.delete_user(User.model_validate(self.user))

        self.assertTrue(result)
        self.repo.delete.assert_called_once_with(user_id=User.model_validate(self.user).id)

    def test_user_login_success_email(self):
        """Test login with email returns token"""
        user_obj = User(**self.activate_user)
        self.repo.get_by_email.return_value = user_obj
        self.security_service.verify_password.return_value = True
        self.security_service.create_json_web_token.return_value = "fake_token"

        result = self.sut.user_login(
            email=self.user["email"], password=self.user["password"]
        )

        self.assertEqual(result, "fake_token")
        self.repo.get_by_email.assert_called_once_with(email=self.user["email"])
        self.security_service.verify_password.assert_called_once_with(
            plain_password=self.user["password"], hashed_password=user_obj.password
        )
        self.security_service.create_json_web_token.assert_called_once_with(
            email=user_obj.email, time=60
        )

    def test_user_login_success_username(self):
        """Test login with username returns token"""
        user_obj = User(**self.activate_user)

        self.repo.get_by_username.return_value = user_obj
        self.security_service.verify_password.return_value = True
        self.security_service.create_json_web_token.return_value = "fake_token"

        result = self.sut.user_login(
            username=self.user["name"], password=self.user["password"]
        )

        self.assertEqual(result, "fake_token")
        self.repo.get_by_username.assert_called_once_with(username=self.user["name"])
        self.security_service.verify_password.assert_called_once_with(
            plain_password=self.user["password"], hashed_password=user_obj.password
        )
        self.security_service.create_json_web_token.assert_called_once_with(
            email=user_obj.email, time=60
        )

    def test_user_login_invalid_password(self):
        """Test login raises UserException if password invalid"""
        user_obj = User(**self.activate_user)
        self.repo.get_by_email.return_value = user_obj
        self.security_service.verify_password.return_value = False

        with self.assertRaises(UserException):
            self.sut.user_login(email=self.user["email"], password="wrong_password")

        self.repo.get_by_email.assert_called_once_with(email=self.user["email"])
        self.security_service.verify_password.assert_called_once()
        self.security_service.create_json_web_token.assert_not_called()

    def test_user_login_email_not_verified(self):
        """Right credentials on an unconfirmed account raise EmailNotVerifiedException"""
        self.user["status"] = False
        self.repo.get_by_email.return_value = User(**self.user)
        self.security_service.verify_password.return_value = True

        with self.assertRaises(EmailNotVerifiedException):
            self.sut.user_login(
                email=self.user["email"], password=self.user["password"]
            )

        self.security_service.create_json_web_token.assert_not_called()

    def test_user_login_email_not_verified_wrong_password(self):
        """Wrong password on an unconfirmed account does not reveal the account"""
        self.user["status"] = False
        self.repo.get_by_email.return_value = User(**self.user)
        self.security_service.verify_password.return_value = False

        with self.assertRaises(UserException):
            self.sut.user_login(email=self.user["email"], password="wrong_password")

        self.security_service.create_json_web_token.assert_not_called()

    def test_resend_verification_email_success(self):
        """An existing, unconfirmed account gets a fresh link"""
        self.user["status"] = False
        self.repo.get_by_email.return_value = User(**self.user)

        self.sut.resend_verification_email(email=self.user["email"])

        self.resend_client.send_verification_email.assert_called_once()

    def test_resend_verification_email_unknown_account(self):
        """Unknown email triggers nothing and reveals nothing"""
        self.repo.get_by_email.return_value = None

        self.sut.resend_verification_email(email="ninguem@exemplo.com")

        self.resend_client.send_verification_email.assert_not_called()

    def test_resend_verification_email_already_confirmed(self):
        """An already confirmed account gets no new link"""
        confirmado = {**self.user, "status": True}
        self.repo.get_by_email.return_value = User(**confirmado)

        self.sut.resend_verification_email(email=confirmado["email"])

        self.resend_client.send_verification_email.assert_not_called()
