"""
@module: test_users_password_controller

POST /users/forgot-password and POST /users/reset-password, with the service mocked.
"""

from unittest import TestCase
from unittest.mock import MagicMock, patch

from api.controllers import user_controller
from api.schemas.user_request_schemas import ForgotPasswordRequest
from utils.exceptions.common_exceptions import (
    CaptchaException,
    ExternalServiceException,
    UserException,
)

from tests.unit.unit_support import ApiTestCase

RESET_MESSAGE = "Este link venceu ou já foi usado. Peça um novo."


class TestForgotPasswordController(ApiTestCase):
    """The request for the link: captcha first, then always 204"""

    def setUp(self):
        super().setUp()
        self.mock_service = MagicMock()
        user_controller.UsersService = lambda: self.mock_service

    def test_answers_204_and_sends_after_the_captcha(self):
        """The captcha is checked, then the sending is queued with the typed email"""
        response = self.client.post(
            "/users/forgot-password",
            json={"email": "ana@example.com", "captchaToken": "widget"},
            headers={"X-Forwarded-For": "203.0.113.7"},
        )

        self.assertEqual(response.status_code, 204)
        self.assertEqual(response.content, b"")
        self.mock_service.verify_captcha.assert_called_once_with(
            captcha_token="widget", remote_ip="203.0.113.7"
        )
        self.mock_service.send_password_reset_email.assert_called_once_with(email="ana@example.com")

    def test_the_answer_does_not_depend_on_the_email(self):
        """The 204 is built before the service looks for the account, so it can not differ"""
        answers = [
            self.client.post("/users/forgot-password", json={"email": email})
            for email in ("com-conta@example.com", "sem-conta@example.com")
        ]

        self.assertEqual(
            [(a.status_code, a.content, dict(a.headers)) for a in answers[:1]],
            [(a.status_code, a.content, dict(a.headers)) for a in answers[1:]],
        )

    def test_captcha_refused_is_400_and_nothing_is_sent(self):
        """The captcha comes first: no captcha, no lookup"""
        self.mock_service.verify_captcha.side_effect = CaptchaException(
            "Confirme que você não é um robô e tente de novo."
        )

        response = self.client.post("/users/forgot-password", json={"email": "ana@example.com"})

        self.assertEqual(response.status_code, 400)
        self.mock_service.send_password_reset_email.assert_not_called()

    def test_cloudflare_down_is_503_and_nothing_is_sent(self):
        """An outage never lets the request through"""
        self.mock_service.verify_captcha.side_effect = ExternalServiceException("down")

        response = self.client.post("/users/forgot-password", json={"email": "ana@example.com"})

        self.assertEqual(response.status_code, 503)
        self.mock_service.send_password_reset_email.assert_not_called()

    def test_malformed_email_is_422(self):
        """EmailStr, as in the resend of the confirmation"""
        response = self.client.post("/users/forgot-password", json={"email": "not-an-email"})

        self.assertEqual(response.status_code, 422)
        self.mock_service.verify_captcha.assert_not_called()


class TestResetPasswordController(ApiTestCase):
    """The new password with the token of the link"""

    def setUp(self):
        super().setUp()
        self.mock_service = MagicMock()
        user_controller.UsersService = lambda: self.mock_service

    def test_success_is_204(self):
        """Token and password go to the service"""
        response = self.client.post(
            "/users/reset-password", json={"token": "tok", "password": "nova-senha-123"}
        )

        self.assertEqual(response.status_code, 204)
        self.mock_service.reset_password.assert_called_once_with(
            token="tok", password="nova-senha-123"
        )

    def test_bad_link_is_400_with_the_single_message(self):
        """The message is the one of the service, for every kind of bad link"""
        self.mock_service.reset_password.side_effect = UserException(RESET_MESSAGE)

        response = self.client.post(
            "/users/reset-password", json={"token": "tok", "password": "nova-senha-123"}
        )

        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["resultData"]["description"], RESET_MESSAGE)

    def test_short_password_is_422_before_the_token_is_read(self):
        """min_length=8, as in the signup"""
        response = self.client.post(
            "/users/reset-password", json={"token": "tok", "password": "1234567"}
        )

        self.assertEqual(response.status_code, 422)
        self.mock_service.reset_password.assert_not_called()

    def test_missing_token_is_422(self):
        """The body must carry the token"""
        response = self.client.post("/users/reset-password", json={"password": "nova-senha-123"})

        self.assertEqual(response.status_code, 422)

    def test_the_two_routes_document_the_204(self):
        """The decorator status is what /docs and the generated clients read"""
        from main import app  # pylint: disable=import-outside-toplevel

        paths = app.openapi()["paths"]

        for route in ("/users/forgot-password", "/users/reset-password"):
            self.assertEqual(sorted(paths[route]["post"]["responses"]), ["204", "422"])


class TestForgotPasswordIsScheduled(TestCase):
    """The sending is handed to BackgroundTasks, not run while the response is built"""

    def test_the_sending_is_scheduled_and_not_executed(self):
        """Called with a recording BackgroundTasks, the handler queues the job and runs nothing"""
        service = MagicMock()
        background = MagicMock()
        request = ForgotPasswordRequest(email="ana@example.com", captcha_token="widget")
        http_request = MagicMock()
        http_request.headers = {}
        http_request.client.host = "203.0.113.7"

        with patch.object(user_controller, "UsersService", return_value=service):
            response = user_controller.forgot_password(request, http_request, background)

        self.assertEqual(response.status_code, 204)
        background.add_task.assert_called_once_with(
            service.send_password_reset_email, email="ana@example.com"
        )
        service.send_password_reset_email.assert_not_called()
        service.verify_captcha.assert_called_once_with(
            captcha_token="widget", remote_ip="203.0.113.7"
        )
