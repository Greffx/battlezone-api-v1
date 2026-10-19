"""
@module: resend client
"""

import logging
from typing import Optional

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

    @staticmethod
    def send_waitlist_seat_email(
        email: str, player_name: str, tournament_name: str, tournament_id: int
    ) -> Optional[str]:
        """Tell a waitlisted player that a seat opened

        The id the provider answers with is given back because it is stored on
        the registration, so a player saying the email never arrived can be
        looked up at the provider.

        Args:
            email (str): email of the player
            player_name (str): name of the player, used in the greeting
            tournament_name (str): name of the tournament with the free seat
            tournament_id (int): tournament the link points at
        Returns:
            Optional[str]: id of the email at the provider, when it answers with one
        """
        link = f"{ApiConfig.app_link()}/tournaments/{tournament_id}"

        resend.api_key = ApiConfig.resend_api_key()
        sent = resend.Emails.send(
            params={
                "from": ApiConfig.email_sender(),
                "to": email,
                "subject": f"Vaga liberada em {tournament_name}",
                "html": f"<p>Olá, {player_name}! Abriu uma vaga em "
                f"{tournament_name}.</p><p>Quem garantir primeiro fica com ela:"
                f"</p><a href='{link}'>Garantir minha vaga</a>",
            }
        )

        return (sent or {}).get("id")
