"""
@module: resend client
"""

from datetime import datetime, timedelta
import logging

import jwt
import resend

from utils.config import ApiConfig

logger = logging.getLogger(__name__)


class ResendClient:
    """Resend client to send emails e stuff"""

    def send_verification_email(self, email: str):
        token = self.__create_json_web_token(email)
        link = f"{ApiConfig.verification_link()}/users/verify?token={token}"

        resend.api_key = ApiConfig.resend_api_key()
        resend.Emails.send(
            params={
                "from": "no-reply@battlezone.net.br",
                "to": email,
                "subject": "Confirme seu cadastro",
                "html": f"<p>Bem-vindo! Clique no link para confirmar:</p><a href='{link}'>Confirmar Email</a>",
            }
        )

    @staticmethod
    def __create_json_web_token(email: str) -> str:
        expire = datetime.now() + timedelta(minutes=30)
        payload = {"sub": email, "exp": expire}

        return jwt.encode(payload, ApiConfig.jwt_secret_key(), algorithm="HS256")
