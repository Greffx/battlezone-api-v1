"""
@module: test_auth_controller
"""

from unittest.mock import MagicMock

from api.controllers import auth_controller
from utils.exceptions.common_exceptions import (
    EmailNotVerifiedException,
    UserException,
)

from tests.unit.unit_support import ApiTestCase


class TestAuthController(ApiTestCase):
    """Tests for the auth controller"""

    def setUp(self):
        super().setUp()
        self.mock_service = MagicMock()

        auth_controller.UsersService = lambda: self.mock_service

    def test_login_by_email_success(self):
        """Test POST /login returns 200 with token"""
        self.mock_service.user_login.return_value = "fake_token"

        payload = {
            "email": "mock@example.com",
            "password": "12345678",
        }

        response = self.client.post("/login", json=payload)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["token"], "fake_token")
        self.assertEqual(response.json()["token_type"], "bearer")
        self.mock_service.user_login.assert_called_once_with(
            email="mock@example.com",
            username=None,
            password="12345678",
        )

    def test_login_by_username_success(self):
        """Test POST /login returns 200 with token"""
        self.mock_service.user_login.return_value = "fake_token"

        payload = {
            "username": "mock_username",
            "password": "12345678",
        }

        response = self.client.post("/login", json=payload)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["token"], "fake_token")
        self.assertEqual(response.json()["token_type"], "bearer")
        self.mock_service.user_login.assert_called_once_with(
            email=None,
            username="mock_username",
            password="12345678",
        )

    def test_login_failure(self):
        """Test POST /login returns 401 when credentials invalid"""
        self.mock_service.user_login.side_effect = UserException("Invalid credentials")

        payload = {"email": "eduardo@example.com", "password": "wrong"}

        response = self.client.post("/login", json=payload)

        self.assertEqual(response.status_code, 401)
        self.assertEqual(
            response.json()["detail"], "Invalid email/username or password"
        )
        self.mock_service.user_login.assert_called_once_with(
            email="eduardo@example.com",
            username=None,
            password="wrong",
        )

    def test_login_email_not_verified(self):
        """Test POST /login returns 403 with its own message when email is not confirmed"""
        message = "Email não confirmado. Verifique sua caixa de entrada ou peça um novo link."
        self.mock_service.user_login.side_effect = EmailNotVerifiedException(message)

        payload = {"email": "eduardo@example.com", "password": "12345678"}

        response = self.client.post("/login", json=payload)

        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.json()["resultData"]["code"], 403)
        self.assertEqual(response.json()["resultData"]["description"], message)
