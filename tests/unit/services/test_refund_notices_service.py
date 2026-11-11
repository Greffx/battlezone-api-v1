"""
@module: test_refund_notices_service
"""

from unittest import TestCase
from unittest.mock import MagicMock

from application.domain.enums.notification_type import NotificationType
from application.domain.enums.refund_reason import RefundReason
from application.domain.models.player import Player
from application.domain.models.registration import Registration
from application.domain.models.tournament import Tournament
from application.services.refund_notices_service import RefundNoticesService, brl
from tests.unit.services.test_registrations_service import _registration, _tournament

# The default tournament charges R$ 40,00 of entry fee and R$ 2,80 of service fee.
AMOUNT = " R$ 42,80 serão devolvidos na forma de pagamento usada."
SEAT_REASONS = (
    RefundReason.PLAYER_CANCELLED,
    RefundReason.REMOVED_BY_ORGANIZER,
    RefundReason.REGISTRATION_CANCELLED,
)
WHEN = "No PIX, o valor volta em instantes. No cartão, aparece conforme a sua fatura."
TEXTS = {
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


class TestRefundNoticesService(TestCase):
    """The bell and the email that tell a player their payment went back"""

    def setUp(self):
        self.notifications = MagicMock()
        self.resend = MagicMock()
        self.sut = RefundNoticesService(
            notifications_service=self.notifications, resend_client=self.resend
        )
        self.registration: Registration = _registration()
        self.tournament: Tournament = _tournament()

    def _tell(self, reason: RefundReason) -> None:
        self.sut.tell(registration=self.registration, tournament=self.tournament, reason=reason)

    def test_every_reason_is_told_in_the_bell_and_by_email_with_its_literal_text(self):
        """The five reasons of the contract, and the two the back also refunds for, with when
        the money comes back"""
        for reason, sentence in TEXTS.items():
            text = sentence + (AMOUNT if reason in SEAT_REASONS else "")
            with self.subTest(reason=reason):
                self.notifications.reset_mock()
                self.resend.reset_mock()

                self._tell(reason)

                bell = self.notifications.notify.call_args.kwargs
                self.assertEqual(bell["user_id"], self.registration.player.user_id)
                self.assertEqual(bell["notification_type"], NotificationType.PAYMENT_REFUNDED)
                self.assertEqual(bell["title"], "Seu pagamento foi devolvido")
                self.assertEqual(
                    bell["body"], f"Seu pagamento em Cup do Bairro foi devolvido. {text} {WHEN}"
                )
                link = (
                    "/minhas-inscricoes"
                    if reason == RefundReason.TOURNAMENT_CANCELLED
                    else f"/campeonatos/{self.tournament.id}"
                )
                self.assertEqual(bell["link"], link)
                mail = self.resend.send_payment_refunded_email.call_args.kwargs
                self.assertEqual(mail["email"], self.registration.player.email)
                self.assertEqual(mail["player_name"], self.registration.player.name)
                self.assertEqual(mail["tournament_name"], "Cup do Bairro")
                self.assertEqual(mail["reason_text"], text)
                self.assertEqual(mail["when_text"], WHEN)
                self.assertEqual(mail["link_path"], link)

    def test_the_type_of_the_notification_is_payment_refunded(self):
        """The name the screen reads"""
        self.assertEqual(NotificationType.PAYMENT_REFUNDED.value, "payment_refunded")

    def test_a_bell_that_fails_does_not_stop_the_email_nor_raise(self):
        """The refund is done: best effort"""
        self.notifications.notify.side_effect = RuntimeError("db down")

        with self.assertLogs("application.services.refund_notices_service", "ERROR"):
            self._tell(RefundReason.LATE_PAYMENT)

        self.resend.send_payment_refunded_email.assert_called_once()

    def test_an_email_that_fails_is_only_logged(self):
        """The bell is already in place"""
        self.resend.send_payment_refunded_email.side_effect = RuntimeError("provider down")

        with self.assertLogs("application.services.refund_notices_service", "ERROR"):
            self._tell(RefundReason.LATE_PAYMENT)

        self.notifications.notify.assert_called_once()

    def test_a_player_without_an_email_gets_the_bell_only(self):
        """Nowhere to write to"""
        self.registration = self.registration.model_copy(
            update={
                "player": Player(id=40, user_id=1, name="Gilson", email=None),
            }
        )

        with self.assertLogs("application.services.refund_notices_service", "WARNING"):
            self._tell(RefundReason.LATE_PAYMENT)

        self.notifications.notify.assert_called_once()
        self.resend.send_payment_refunded_email.assert_not_called()

    def test_there_is_a_text_for_every_reason(self):
        """A new reason without a sentence would fail here, not in production"""
        self.assertEqual(set(TEXTS), set(RefundReason))

    def test_a_seat_given_back_says_the_total_paid_that_goes_back(self):
        """Entry fee plus service fee, counted once, in the bell and in the email"""
        for reason in SEAT_REASONS:
            with self.subTest(reason=reason):
                self._tell(reason)

                expected = f"{TEXTS[reason]} R$ 42,80 serão devolvidos na forma de pagamento usada."
                self.assertIn(expected, self.notifications.notify.call_args.kwargs["body"])
                self.assertEqual(
                    self.resend.send_payment_refunded_email.call_args.kwargs["reason_text"],
                    expected,
                )

    def test_no_amount_when_it_cannot_be_known(self):
        """A free tournament, or a reason whose payment is not the one of the seat (a
        duplicate, a wrong amount, a late one...): the sentence of the amount is left out"""
        self.tournament = _tournament(entry_fee=0)
        for reason in SEAT_REASONS:
            with self.subTest(reason=reason, free=True):
                self._tell(reason)

                self.assertNotIn("R$", self.notifications.notify.call_args.kwargs["body"])

        self.tournament = _tournament()
        for reason in set(RefundReason) - set(SEAT_REASONS):
            with self.subTest(reason=reason):
                self._tell(reason)

                self.assertNotIn("R$", self.notifications.notify.call_args.kwargs["body"])
                self.assertNotIn(
                    "R$", self.resend.send_payment_refunded_email.call_args.kwargs["reason_text"]
                )

    def test_the_amount_is_written_the_brazilian_way(self):
        """Dot for thousands, comma and two digits for the cents"""
        for cents, written in (
            (5, "R$ 0,05"),
            (1070, "R$ 10,70"),
            (4280, "R$ 42,80"),
            (107000, "R$ 1.070,00"),
            (123456789, "R$ 1.234.567,89"),
        ):
            with self.subTest(cents=cents):
                self.assertEqual(brl(cents), written)
