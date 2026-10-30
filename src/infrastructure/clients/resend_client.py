"""
@module: resend client
"""

import html
import logging
import re
from pathlib import Path
from typing import Optional

import resend

from utils.config import ApiConfig

logger = logging.getLogger(__name__)

TEMPLATES_DIR = Path(__file__).parent / "email_templates"
MARKER = re.compile(r"\{(logo_url|link|nome|torneio)\}")


def _fill(source: str, values: dict, escape) -> str:
    """Replace every marker of a template in one pass, escaping each value."""
    return MARKER.sub(lambda found: escape(values[found.group(1)]), source)


def render_email(template: str, **values: str) -> dict:
    """Fill an email template, in its HTML and in its text version

    Every value is escaped in the HTML, since names of tournaments and players
    are typed by users. The text version has no markup, so it takes them as
    they are. Markers are replaced in one pass, so a value that looks like a
    marker is never filled in again.

    Args:
        template (str): file name of the template, without extension
        **values (str): value of each marker the template uses (`link`, `nome`...)
    Returns:
        dict: `html` and `text` of the email, ready for the provider
    """
    values["logo_url"] = f"{ApiConfig.app_link()}/battlezone-logo.png"
    rendered = {}

    for kind, extension, escape in (("html", "html", html.escape), ("text", "txt", str)):
        source = (TEMPLATES_DIR / f"{template}.{extension}").read_text(encoding="utf-8")
        rendered[kind] = _fill(source, values, escape)

    return rendered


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
                **render_email("email-confirmacao", link=link),
            }
        )

    @staticmethod
    def send_password_reset_email(email: str, token: str):
        """Send the link that lets the person choose a new password

        Args:
            email (str): email
            token (str): password reset token, valid for 30 minutes
        """
        link = f"{ApiConfig.app_link()}/redefinir-senha?token={token}"

        resend.api_key = ApiConfig.resend_api_key()
        resend.Emails.send(
            params={
                "from": ApiConfig.email_sender(),
                "to": email,
                "subject": "Redefinir sua senha",
                **render_email("email-redefinir-senha", link=link),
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

        # A line break in a header would let the name add headers (Bcc).
        subject_name = re.sub(r"[\r\n]+", " ", tournament_name)

        resend.api_key = ApiConfig.resend_api_key()
        sent = resend.Emails.send(
            params={
                "from": ApiConfig.email_sender(),
                "to": email,
                "subject": f"Vaga liberada em {subject_name}",
                **render_email(
                    "email-vaga-liberada",
                    link=link,
                    nome=player_name,
                    torneio=tournament_name,
                ),
            }
        )

        return (sent or {}).get("id")
