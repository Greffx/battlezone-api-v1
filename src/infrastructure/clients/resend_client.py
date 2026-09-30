"""
@module: resend client
"""

import logging

import resend

from utils.config import ApiConfig

logger = logging.getLogger(__name__)


class ResendClient:
    """Resend client to send emails and stuff"""

    @staticmethod
    def send_verification_email(email: str, token: str):
        """Send verification email with resend

        Args:
            email (str): email
            token (str): secret ass token
        """
        link = f"{ApiConfig.verification_link()}/verifyEmail?token={token}"

        resend.api_key = ApiConfig.resend_api_key()
        resend.Emails.send(
            params={
                "from": ApiConfig.email_sender(),
                "to": email,
                "subject": "Confirme seu cadastro",
                "html": f"<p>Bem-vindo! Clique no link "
                f"para confirmar:</p><a href='{link}'>Confirmar Email</a>",
            }
        )
