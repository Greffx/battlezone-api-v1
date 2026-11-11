"""
@module: resend client
"""

import html
import logging
import re
from datetime import datetime
from pathlib import Path
from typing import Optional

import resend

from utils.config import ApiConfig

logger = logging.getLogger(__name__)

TEMPLATES_DIR = Path(__file__).parent / "email_templates"
MARKER = re.compile(
    r"\{(logo_url|link|link_recusar|nome|torneio|prazo|acao|aviso_pagamento|motivo|devolucao)\}"
)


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
    def send_waitlist_offer_email(
        email: str,
        player_name: str,
        tournament_name: str,
        tournament_id: int,
        *,
        held_until: datetime,
        paid: bool,
    ) -> Optional[str]:
        """Tell the first of the waitlist that the seat is theirs for 30 minutes

        The id the provider answers with is given back because it is stored on
        the registration, so a player saying the email never arrived can be
        looked up at the provider.

        Args:
            email (str): email of the player
            player_name (str): name of the player, used in the greeting
            tournament_name (str): name of the tournament with the free seat
            tournament_id (int): tournament the links point at
            held_until (datetime): deadline of the offer, in the platform timezone
            paid (bool): whether the seat is accepted by paying for it
        Returns:
            Optional[str]: id of the email at the provider, when it answers with one
        """
        link = f"{ApiConfig.app_link()}/campeonatos/{tournament_id}"

        return ResendClient._send_waitlist_email(
            email=email,
            tournament_name=tournament_name,
            subject_prefix="A vaga é sua em",
            template="email-vaga-liberada",
            # A paid seat is accepted by paying; declining stays on the tournament page.
            link=f"{link}/pagamento" if paid else link,
            link_recusar=f"{link}?acao=recusar",
            nome=player_name,
            prazo=f"até {held_until:%H:%M} de {held_until:%d/%m}",
            acao="Pagar inscrição" if paid else "Aceitar vaga",
            aviso_pagamento=(
                "Em torneio pago, a vaga é garantida pelo pagamento feito dentro do prazo, "
                "mesmo que a confirmação do pagamento chegue depois. "
                "O PIX gerado dentro desse prazo vale por pelo menos 30 minutos, e a vaga "
                "fica reservada para você até ele ser pago ou vencer. "
                "Se você cancelar a inscrição antes do torneio começar, o valor volta para você "
                "pelo Mercado Pago na hora. Depois que ele começa, não dá mais para cancelar."
                if paid
                else "Para ficar com a vaga, basta aceitar dentro do prazo."
            ),
        )

    @staticmethod
    def send_waitlist_expired_email(
        email: str, player_name: str, tournament_name: str, tournament_id: int
    ) -> Optional[str]:
        """Tell a player that the 30 minutes ran out and they left the queue

        Args:
            email (str): email of the player
            player_name (str): name of the player, used in the greeting
            tournament_name (str): name of the tournament
            tournament_id (int): tournament the link points at
        Returns:
            Optional[str]: id of the email at the provider, when it answers with one
        """
        return ResendClient._send_waitlist_email(
            email=email,
            tournament_name=tournament_name,
            subject_prefix="Você perdeu a vez em",
            template="email-perdeu-a-vez",
            link=f"{ApiConfig.app_link()}/campeonatos/{tournament_id}",
            nome=player_name,
        )

    @staticmethod
    def send_payment_refunded_email(
        email: str,
        player_name: str,
        tournament_name: str,
        link_path: str,
        *,
        reason_text: str,
        when_text: str,
    ) -> Optional[str]:
        """Tell a player that the payment of their registration was refunded, and why

        Args:
            email (str): email of the player
            player_name (str): name of the player, used in the greeting
            tournament_name (str): name of the tournament
            link_path (str): path of the page the link opens, on the site of the app
            reason_text (str): why it was refunded, one sentence
            when_text (str): when the money is back, one sentence
        Returns:
            Optional[str]: id of the email at the provider, when it answers with one
        """
        return ResendClient._send_waitlist_email(
            email=email,
            tournament_name=tournament_name,
            subject_prefix="Seu pagamento foi devolvido em",
            template="email-pagamento-devolvido",
            link=f"{ApiConfig.app_link()}{link_path}",
            nome=player_name,
            motivo=reason_text,
            devolucao=when_text,
        )

    @staticmethod
    def send_payment_connection_lost_email(
        email: str, organizer_name: str, company_name: str
    ) -> Optional[str]:
        """Tell an organizer that the Mercado Pago connection of a store fell

        The template takes the name of the store in the marker of the tournament.

        Args:
            email (str): email of the organizer
            organizer_name (str): name of the organizer, used in the greeting
            company_name (str): name of the store
        Returns:
            Optional[str]: id of the email at the provider, when it answers with one
        """
        return ResendClient._send_waitlist_email(
            email=email,
            tournament_name=company_name,
            subject_prefix="A conexão com o Mercado Pago caiu na loja",
            template="email-conexao-perdida",
            link=f"{ApiConfig.app_link()}/organizador/lojas",
            nome=organizer_name,
        )

    @staticmethod
    def _send_waitlist_email(
        *, email: str, tournament_name: str, subject_prefix: str, template: str, **values: str
    ) -> Optional[str]:
        """Render and send one of the emails of the waitlist.

        Args:
            email (str): email of the player
            tournament_name (str): name of the tournament, for the subject and the body
            subject_prefix (str): the subject up to the tournament name
            template (str): file name of the template, without extension
            **values (str): the markers of the template other than the tournament
        Returns:
            Optional[str]: id of the email at the provider, when it answers with one
        """
        # A line break in a header would let the name add headers (Bcc).
        subject_name = re.sub(r"[\r\n]+", " ", tournament_name)

        resend.api_key = ApiConfig.resend_api_key()
        sent = resend.Emails.send(
            params={
                "from": ApiConfig.email_sender(),
                "to": email,
                "subject": f"{subject_prefix} {subject_name}",
                **render_email(template, torneio=tournament_name, **values),
            }
        )

        return (sent or {}).get("id")
