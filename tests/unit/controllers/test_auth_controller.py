"""
@module: test_auth_controller
"""

from unittest.mock import MagicMock

from api.controllers import auth_controller
from utils.exceptions.common_exceptions import (
    CaptchaException,
    ExternalServiceException,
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
            captcha_token=None,
            remote_ip="testclient",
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
            captcha_token=None,
            remote_ip="testclient",
        )

    def test_login_failure(self):
        """Test POST /login returns 401 when credentials invalid"""
        self.mock_service.user_login.side_effect = UserException("Invalid credentials")

        payload = {"email": "eduardo@example.com", "password": "wrong"}

        response = self.client.post("/login", json=payload)

        self.assertEqual(response.status_code, 401)
        self.assertEqual(
            response.json()["detail"], "E-mail, usuário ou senha incorretos."
        )
        self.mock_service.user_login.assert_called_once_with(
            email="eduardo@example.com",
            username=None,
            password="wrong",
            captcha_token=None,
            remote_ip="testclient",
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

    def test_login_hands_the_captcha_token_and_the_forwarded_ip_to_the_service(self):
        """captchaToken travels to the service, with the first address of X-Forwarded-For"""
        self.mock_service.user_login.return_value = "fake_token"

        response = self.client.post(
            "/login",
            json={"email": "mock@example.com", "password": "12345678", "captchaToken": "widget"},
            headers={"X-Forwarded-For": "203.0.113.7, 10.0.0.1"},
        )

        self.assertEqual(response.status_code, 200)
        self.mock_service.user_login.assert_called_once_with(
            email="mock@example.com",
            username=None,
            password="12345678",
            captcha_token="widget",
            remote_ip="203.0.113.7",
        )

    def test_login_captcha_refused_is_400_and_cloudflare_down_is_503(self):
        """The captcha answers are not the 401 of a wrong password"""
        for exc, status in (
            (CaptchaException("Confirme que você não é um robô e tente de novo."), 400),
            (ExternalServiceException("Não foi possível conferir o captcha agora."), 503),
        ):
            self.mock_service.user_login.side_effect = exc

            response = self.client.post("/login", json={"email": "a@example.com", "password": "x"})

            self.assertEqual(response.status_code, status)
            self.assertEqual(response.json()["resultData"]["description"], exc.error_message)
