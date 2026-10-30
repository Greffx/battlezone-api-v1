"""
@module: turnstile client
"""

import logging
from typing import Optional

import httpx

from utils.config import ApiConfig
from utils.exceptions.common_exceptions import CaptchaException, ExternalServiceException

logger = logging.getLogger(__name__)

SITEVERIFY_URL = "https://challenges.cloudflare.com/turnstile/v0/siteverify"
REQUEST_TIMEOUT_SECONDS = 5


class TurnstileClient:
    """Cloudflare Turnstile client, the captcha of the login and password reset"""

    @staticmethod
    def verify(token: Optional[str], remote_ip: Optional[str] = None) -> None:
        """Check the captcha token the widget gave the browser

        Without TURNSTILE_SECRET_KEY the captcha is off and nothing is checked,
        so local runs and the pipeline work with no key. The secret is never
        logged or put in an answer.

        Args:
            token (Optional[str]): token of the widget
            remote_ip (Optional[str]): IP of the request, a hint for Cloudflare
        Raises:
            CaptchaException: token missing or refused (400)
            ExternalServiceException: Cloudflare unreachable or unusable (503)
        """
        secret = ApiConfig.turnstile_secret_key()

        if not secret:
            logger.warning("captcha desligado: TURNSTILE_SECRET_KEY ausente")
            return

        if not token:
            raise CaptchaException("Confirme que você não é um robô e tente de novo.")

        form = {"secret": secret, "response": token}
        if remote_ip:
            form["remoteip"] = remote_ip

        try:
            response = httpx.post(
                SITEVERIFY_URL,
                data=form,
                timeout=REQUEST_TIMEOUT_SECONDS,
            )
            response.raise_for_status()
            success = response.json().get("success") is True
        except (httpx.HTTPError, ValueError, AttributeError) as exc:
            # Only the class is logged: the message of an HTTP error can carry the request.
            logger.error("Turnstile check failed: %s", type(exc).__name__)
            raise ExternalServiceException(
                "Não foi possível conferir o captcha agora. Tente de novo em instantes."
            ) from exc

        if not success:
            raise CaptchaException("Confirme que você não é um robô e tente de novo.")
