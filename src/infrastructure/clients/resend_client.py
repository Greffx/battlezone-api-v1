"""
@module: resend client
"""

import logging

import resend

from utils.config import ApiConfig

logger = logging.getLogger(__name__)


class ResendClient:
    """Resend client to send emails e stuff"""

    def send_verification_email(self, email: str):
        """Send verification email with resend

        Args:
            email (str): email
        """
        token = self.create_json_web_token(email)
        link = f"{ApiConfig.verification_link()}/users/verify?token={token}"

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
