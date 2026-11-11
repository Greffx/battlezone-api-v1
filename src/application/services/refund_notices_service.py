"""
@module: refund notices service class
"""

import logging
from typing import Optional

from application.domain.enums.notification_type import NotificationType
from application.domain.enums.refund_reason import RefundReason
from application.domain.models.registration import Registration
from application.domain.models.service_fee import total_due
from application.domain.models.tournament import Tournament
from application.services.notifications_service import NotificationsService
from infrastructure.clients.resend_client import ResendClient

logger = logging.getLogger(__name__)

# Why the money went back, one sentence per reason, as the bell and the email say it.
REFUND_REASON_TEXT = {
    RefundReason.LATE_PAYMENT: "O pagamento foi feito depois do prazo da inscrição.",
    RefundReason.TOURNAMENT_FULL: "O torneio lotou antes de o pagamento ser confirmado.",
    RefundReason.DUPLICATE_PAYMENT: "Este pagamento era repetido: a sua inscrição já estava paga.",
    RefundReason.TOURNAMENT_CANCELLED: "O organizador cancelou o torneio.",
    RefundReason.SEAT_TAKEN: (
        "A vaga já tinha passado para o próximo da fila quando o pagamento chegou."
    ),
    RefundReason.WRONG_AMOUNT: "O valor pago não era o valor da inscrição.",
    RefundReason.REGISTRATION_CLOSED: "A inscrição já não estava aberta para pagamento.",
    RefundReason.PLAYER_CANCELLED: "Você cancelou sua inscrição.",
    RefundReason.REMOVED_BY_ORGANIZER: "O organizador tirou sua inscrição do torneio.",
    RefundReason.REGISTRATION_CANCELLED: "Sua inscrição foi cancelada.",
}

# The reasons whose refund is the payment of the seat itself. That payment was checked against
# the total due when it was applied, and the entry fee is locked once registrations open, so the
# amount refunded is the total due of the tournament. Any other reason refunds a payment of
# unknown amount (a duplicate, a wrong amount, a late one), and says no amount.
SEAT_PAYMENT_REASONS = (
    RefundReason.PLAYER_CANCELLED,
    RefundReason.REMOVED_BY_ORGANIZER,
    RefundReason.REGISTRATION_CANCELLED,
)

# When the money is back, said in every notice.
REFUND_WHEN_TEXT = (
    "No PIX, o valor volta em instantes. No cartão, aparece conforme a sua fatura."
)


class RefundNoticesService:
    """Tells a player that their payment was refunded, in the bell and by email

    Only for a refund the gateway accepted: one that failed is not announced as returned.
    Best effort: the refund is done, so a failure here is logged and never raised.
    """

    def __init__(
        self,
        notifications_service: Optional[NotificationsService] = None,
        resend_client: Optional[ResendClient] = None,
    ):
        self._notifications_service = notifications_service or NotificationsService()
        self._resend_client = resend_client or ResendClient()

    def tell(
        self, *, registration: Registration, tournament: Tournament, reason: RefundReason
    ) -> None:
        """Put the notice in the bell and mail it

        Args:
            registration (Registration): registration whose payment was refunded, with its player
            tournament (Tournament): its tournament
            reason (RefundReason): why it was refunded
        """
        why = REFUND_REASON_TEXT[reason]

        if reason in SEAT_PAYMENT_REASONS and tournament.entry_fee > 0:
            amount = brl(total_due(tournament.entry_fee))
            why = f"{why} {amount} serão devolvidos na forma de pagamento usada."
        player = registration.player
        # A cancelled tournament is not open to a visitor: the player lands on their registrations.
        link_path = (
            "/minhas-inscricoes"
            if reason == RefundReason.TOURNAMENT_CANCELLED
            else f"/campeonatos/{tournament.id}"
        )

        try:
            self._notifications_service.notify(
                user_id=player.user_id,
                notification_type=NotificationType.PAYMENT_REFUNDED,
                title="Seu pagamento foi devolvido",
                body=f"Seu pagamento em {tournament.name} foi devolvido. {why} {REFUND_WHEN_TEXT}",
                link=link_path,
            )
        except Exception as exc:  # pylint: disable=broad-exception-caught
            logger.error("Could not notify user %s of the refund: %s", player.user_id, exc)

        if not player.email:
            logger.warning("Player %s has no email on file.", player.id)
            return

        try:
            self._resend_client.send_payment_refunded_email(
                email=player.email,
                player_name=player.name,
                tournament_name=tournament.name,
                link_path=link_path,
                reason_text=why,
                when_text=REFUND_WHEN_TEXT,
            )
        except Exception as exc:  # pylint: disable=broad-exception-caught
            logger.error("Could not email player %s about the refund: %s", player.id, exc)


def brl(cents: int) -> str:
    """Write an amount in cents the Brazilian way: R$ 1.070,00.

    Args:
        cents (int): amount in cents, never negative
    Returns:
        str: the amount with its symbol, dot for thousands and comma for cents
    """
    return f"R$ {cents // 100:,}".replace(",", ".") + f",{cents % 100:02d}"
