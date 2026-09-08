"""
@module: test_users_controller
"""
from unittest import TestCase
from unittest.mock import patch, MagicMock
from fastapi.testclient import TestClient

from main import app


class TestUsersController(TestCase):
    """Test class for the users controller"""

    def setUp(self):
        self.client = TestClient(app)

    @patch("api.controllers.user_controller.UsersService")
    def test_post_user_success(self, mock_service_cls):
        """Test POST /users returns 201 when user is created"""
        mock_service = MagicMock()
        mock_service.create_user.return_value = None
        mock_service_cls.return_value = mock_service

        payload = {
            "username": "eduardo",
            "password": "12345678",
            "phone": "5551999999999",
            "email": "eduardo@example.com",
        }

        response = self.client.post("/users", json=payload)

        self.assertEqual(response.status_code, 201)
        mock_service.create_user.assert_called_once_with(
            username="eduardo",
            password="12345678",
            phone="5551999999999",
            email="eduardo@example.com",
        )

    @patch("api.controllers.user_controller.UsersService")
    def test_post_user_failed(self, mock_service_cls):
        """Test POST /users returns 422 when request payload is invalid"""
        mock_service = MagicMock()
        mock_service_cls.return_value = mock_service

        payload = {
            "username": "eduardo",
            "password": "123456",
            "phone": "5551999999999",
            "email": "eduardo@example.com",
        }

        response = self.client.post("/users", json=payload)

        self.assertEqual(response.status_code, 422)
        mock_service.create_user.assert_not_called()

    @patch("api.controllers.user_controller.UsersService")
    def test_verify_email_success(self, mock_service_cls):
        """Test GET /users/verify returns 200 when email verified"""
        mock_service = MagicMock()
        mock_service.verify_user_email.return_value = True
        mock_service_cls.return_value = mock_service

        response = self.client.get("/users/verify", params={"token": "valid_token"})

        self.assertEqual(response.status_code, 200)
        mock_service.verify_user_email.assert_called_once_with("valid_token")

    @patch("api.controllers.user_controller.UsersService")
    def test_verify_email_failure(self, mock_service_cls):
        """Test GET /users/verify returns 500 when verification fails"""
        mock_service = MagicMock()
        mock_service.verify_user_email.return_value = False
        mock_service_cls.return_value = mock_service

        response = self.client.get("/users/verify", params={"token": "invalid_token"})

        self.assertEqual(response.status_code, 500)
        self.assertEqual(response.json()["detail"], "Internal Server Error")
        mock_service.verify_user_email.assert_called_once_with("invalid_token")
