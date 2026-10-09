"""
@module: test_users_controller
"""
from unittest import TestCase
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient

from api.validation.user_auth import get_current_user
from application.domain.models.user import User
from main import app
from api.controllers import user_controller
from utils.exceptions.common_exceptions import UserException

@pytest.mark.usefixtures("activate_user")
class TestUsersController(TestCase):
    """Test class for the users controller"""

    def setUp(self):
        self.mock_service = MagicMock()
        self.client = TestClient(app)

        user_controller.UsersService = lambda: self.mock_service

        self.logged_user = User.model_validate(self.activate_user)
        app.dependency_overrides[get_current_user] = lambda: self.logged_user

    def test_post_user_success(self):
        """Test POST /users returns 201 when user is created"""
        self.mock_service.create_user.return_value = None

        payload = {
            "username": "eduardo",
            "password": "12345678",
            "phone": "5551999999999",
            "email": "eduardo@example.com",
        }

        response = self.client.post("/users", json=payload)

        self.assertEqual(response.status_code, 201)
        self.mock_service.create_user.assert_called_once_with(
            username="eduardo",
            password="12345678",
            phone="5551999999999",
            email="eduardo@example.com",
        )

    def test_post_user_failed(self):
        """Test POST /users returns 422 when request payload is invalid"""
        payload = {
            "username": "eduardo",
            "password": "123456",
            "phone": "5551999999999",
            "email": "eduardo@example.com",
        }

        response = self.client.post("/users", json=payload)

        self.assertEqual(response.status_code, 422)
        self.mock_service.create_user.assert_not_called()

    def test_verify_email_success(self):
        """Test GET /users/verify returns 200 when email verified"""
        self.mock_service.verify_user_email.return_value = True

        response = self.client.get("/users/verify", params={"token": "valid_token"})

        self.assertEqual(response.status_code, 200)
        self.mock_service.verify_user_email.assert_called_once_with("valid_token")

    def test_verify_email_failure(self):
        """Test GET /users/verify returns 500 when verification fails"""
        self.mock_service.verify_user_email.return_value = False

        response = self.client.get("/users/verify", params={"token": "invalid_token"})

        self.assertEqual(response.status_code, 500)
        self.assertEqual(response.json()["detail"], "Internal Server Error")
        self.mock_service.verify_user_email.assert_called_once_with("invalid_token")

    def test_delete_user_success(self):
        """DELETE /users/me returns 204"""
        self.mock_service.delete_user.return_value = None

        response = self.client.delete("/users/me")

        self.assertEqual(response.status_code, 204)
        self.mock_service.delete_user.assert_called_once_with(user=self.logged_user)

    def test_delete_user_error(self):
        """DELETE /users/me returns 400 when the service fails"""
        self.mock_service.delete_user.side_effect = UserException("User not found.")

        response = self.client.delete("/users/me")

        self.assertEqual(response.status_code, 400)
        self.mock_service.delete_user.assert_called_once_with(user=self.logged_user)

    def test_resend_verification_success(self):
        """POST /users/resend-verification answers 204 and triggers the resend"""
        self.mock_service.resend_verification_email.return_value = None

        response = self.client.post(
            "/users/resend-verification", json={"email": "eduardo@example.com"}
        )

        self.assertEqual(response.status_code, 204)
        self.mock_service.resend_verification_email.assert_called_once_with(
            email="eduardo@example.com"
        )

    def test_resend_verification_hides_unknown_account(self):
        """Unknown email also answers 204, so account existence is not revealed"""
        self.mock_service.resend_verification_email.return_value = None

        response = self.client.post(
            "/users/resend-verification", json={"email": "ninguem@example.com"}
        )

        self.assertEqual(response.status_code, 204)

    def test_resend_verification_rejects_invalid_email(self):
        """A malformed email never reaches the service"""
        response = self.client.post(
            "/users/resend-verification", json={"email": "nao-e-email"}
        )

        self.assertEqual(response.status_code, 422)
