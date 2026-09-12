"""
@module: test_users_controller
"""
from unittest import TestCase
from unittest.mock import MagicMock

from fastapi.testclient import TestClient

from main import app
from api.controllers import user_controller
from utils.exceptions.common_exceptions import UserException


class TestUsersController(TestCase):
    """Test class for the users controller"""

    def setUp(self):
        self.mock_service = MagicMock()
        self.client = TestClient(app)

        user_controller.UsersService = lambda: self.mock_service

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
        """Test DELETE /users/{email}/deactivate returns 204 when user deleted"""
        self.mock_service.delete_user.return_value = True

        response = self.client.delete("/users/mock%40example.com/deactivate")

        self.assertEqual(response.status_code, 204)
        self.mock_service.delete_user.assert_called_once_with(email="mock@example.com")

    def test_delete_user_not_found(self):
        """Test DELETE /users/{email}/deactivate raises exception when user not found"""
        self.mock_service.delete_user.side_effect = UserException("User not found.")

        response = self.client.delete("/users/notfound%40example.com/deactivate")

        self.assertEqual(response.status_code, 400)
        self.mock_service.delete_user.assert_called_once_with(
            email="notfound@example.com"
        )
