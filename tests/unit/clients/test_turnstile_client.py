"""
@module: test_turnstile_client
"""

import logging
from unittest import TestCase
from unittest.mock import MagicMock, patch

import httpx

from infrastructure.clients.turnstile_client import SITEVERIFY_URL, TurnstileClient
from utils.exceptions.common_exceptions import CaptchaException, ExternalServiceException

SECRET = "bp62b-secret-that-must-never-be-logged"


def _answer(body=None, status: int = 200) -> MagicMock:
    """What httpx.post hands back: a status and a JSON body."""
    response = MagicMock()
    response.json.return_value = {"success": True} if body is None else body
    if status >= 400:
        response.raise_for_status.side_effect = httpx.HTTPStatusError(
            "boom", request=MagicMock(), response=MagicMock(status_code=status)
        )
    return response


class TestTurnstileClient(TestCase):
    """Every branch of the captcha check, with Cloudflare mocked"""

    def setUp(self):
        self.config = patch("infrastructure.clients.turnstile_client.ApiConfig").start()
        self.config.turnstile_secret_key.return_value = SECRET
        self.post = patch("infrastructure.clients.turnstile_client.httpx.post").start()
        self.post.return_value = _answer()
        self.addCleanup(patch.stopall)

    def test_accepted_token_passes_and_is_sent_with_the_secret_and_the_ip(self):
        """success true passes; the form carries secret, response and remoteip, with a 5 s limit"""
        TurnstileClient.verify(token="widget-token", remote_ip="203.0.113.7")

        self.post.assert_called_once_with(
            SITEVERIFY_URL,
            data={"secret": SECRET, "response": "widget-token", "remoteip": "203.0.113.7"},
            timeout=5,
        )

    def test_unknown_ip_is_left_out_of_the_form(self):
        """No IP, no remoteip field"""
        TurnstileClient.verify(token="widget-token")

        self.assertNotIn("remoteip", self.post.call_args.kwargs["data"])

    def test_refused_token_is_a_400(self):
        """success false means the person did not pass"""
        self.post.return_value = _answer(
            {"success": False, "error-codes": ["invalid-input-response"]}
        )

        with self.assertRaises(CaptchaException) as caught:
            TurnstileClient.verify(token="widget-token")

        self.assertEqual(caught.exception.status_code, 400)
        self.assertEqual(
            caught.exception.error_message, "Confirme que você não é um robô e tente de novo."
        )

    def test_answer_without_success_is_a_refusal(self):
        """Anything but a literal true does not pass"""
        for body in ({}, {"success": "true"}, {"success": 1}):
            self.post.return_value = _answer(body)

            with self.assertRaises(CaptchaException):
                TurnstileClient.verify(token="widget-token")

    def test_missing_or_empty_token_is_a_400_without_calling_cloudflare(self):
        """With the captcha on, no token is no pass, and no request is spent on it"""
        for token in (None, ""):
            with self.assertRaises(CaptchaException):
                TurnstileClient.verify(token=token)

        self.post.assert_not_called()

    def test_timeout_is_a_503_and_does_not_let_the_request_through(self):
        """Cloudflare slow or down closes the door"""
        self.post.side_effect = httpx.ConnectTimeout("too slow")

        with self.assertRaises(ExternalServiceException) as caught:
            TurnstileClient.verify(token="widget-token")

        self.assertEqual(caught.exception.status_code, 503)
        self.assertEqual(
            caught.exception.error_message,
            "Não foi possível conferir o captcha agora. Tente de novo em instantes.",
        )

    def test_network_error_server_error_and_garbage_are_all_a_503(self):
        """An unreachable host, a 5xx and a body that is not JSON are the same outage"""
        broken_body = _answer()
        broken_body.json.side_effect = ValueError("not json")

        for outcome in (
            httpx.ConnectError("down"),
            _answer(status=502),
            broken_body,
            _answer(["not", "an", "object"]),
        ):
            if isinstance(outcome, Exception):
                self.post.side_effect = outcome
            else:
                self.post.side_effect = None
                self.post.return_value = outcome

            with self.assertRaises(ExternalServiceException):
                TurnstileClient.verify(token="widget-token")

    def test_without_the_secret_the_captcha_is_off_and_says_so_in_the_log(self):
        """No TURNSTILE_SECRET_KEY: nothing checked, no request, a warning in the log"""
        for missing in (None, ""):
            self.config.turnstile_secret_key.return_value = missing

            with self.assertLogs(
                "infrastructure.clients.turnstile_client", logging.WARNING
            ) as logs:
                TurnstileClient.verify(token=None)

            self.assertIn("captcha desligado: TURNSTILE_SECRET_KEY ausente", logs.output[0])

        self.post.assert_not_called()

    def test_the_secret_never_reaches_the_log_or_the_answer(self):
        """Neither a refusal nor an outage leaves the secret anywhere readable"""
        self.post.side_effect = httpx.ConnectError(f"cannot reach with {SECRET}")

        with self.assertLogs("infrastructure.clients.turnstile_client", logging.ERROR) as logs:
            with self.assertRaises(ExternalServiceException) as caught:
                TurnstileClient.verify(token="widget-token")

        self.assertNotIn(SECRET, "\n".join(logs.output))
        self.assertNotIn(SECRET, caught.exception.error_message)

    def test_the_check_goes_to_the_literal_cloudflare_address(self):
        """The address is the Cloudflare siteverify one, not just whatever the constant holds"""
        TurnstileClient.verify(token="widget-token")

        self.assertEqual(
            self.post.call_args.args[0],
            "https://challenges.cloudflare.com/turnstile/v0/siteverify",
        )
