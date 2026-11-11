"""
@module: test_registrations_refund_on_the_spot

BP-70: a paid seat given back, or taken away, is refunded at once, and a second approved payment
the webhook did not catch is refunded by the daily job.
"""

from unittest import TestCase
from unittest.mock import MagicMock, patch

from application.domain.enums.notification_type import NotificationType
from application.domain.enums.refund_reason import RefundReason
from application.domain.enums.refund_status import RefundStatus
from application.domain.enums.registration_status import RegistrationStatus
from application.domain.enums.tournament_status import TournamentStatus
from application.services.registrations_service import RegistrationsService
from tests.unit.services.test_registrations_service import (
    ORGANIZER,
    PLAYER,
    TOURNAMENT_ID,
    USER,
    _registration,
    _tournament,
)
from utils.exceptions.common_exceptions import (
    ConflictException,
    NotFoundException,
    RepositoryException,
)

PAID = RegistrationStatus.CONFIRMED


class TestRegistrationsRefundOnTheSpot(TestCase):
    """What cancelling or removing a paid seat does with the money"""

    def setUp(self):
        self.repo = MagicMock()
        self.tournaments_service = MagicMock()
        self.players_repo = MagicMock()
        self.notifications_service = MagicMock()
        self.resend_client = MagicMock()
        self.payment_accounts_service = MagicMock()
        self.mercado_pago_client = MagicMock()
        self.tasks = MagicMock()

        self.tournaments_service.require_tournament.return_value = _tournament()
        self.tournaments_service.get_my_tournament.return_value = _tournament()
        self.players_repo.get_by_user_id.return_value = PLAYER
        self.repo.count_occupied_seats.return_value = 0
        self.repo.count_waitlisted.return_value = 0
        self.repo.expire_offers.return_value = []
        self.repo.offer_seats.return_value = []
        self.repo.count_overdue_checkouts.return_value = 0
        # The cancellation answers the row it stored: the one read, in its new status.
        self.read = _registration()
        self.repo.update_status.side_effect = (
            lambda registration_id, status, held_until=None: self.read.model_copy(
                update={"id": registration_id, "status": status}
            )
        )
        self.repo.set_refund.return_value = True
        self.payment_accounts_service.refund.return_value = True
        patch(
            "application.services.registrations_service.in_quiet_hours", return_value=False
        ).start()
        self.addCleanup(patch.stopall)

        self.sut = RegistrationsService(
            repo=self.repo,
            tournaments_service=self.tournaments_service,
            players_repo=self.players_repo,
            organizers_service=MagicMock(),
            notifications_service=self.notifications_service,
            resend_client=self.resend_client,
            payment_accounts_service=self.payment_accounts_service,
            mercado_pago_client=self.mercado_pago_client,
        )

    def _player_cancels(self, **overrides):
        """The logged-in player gives their registration back."""
        self.read = _registration(**overrides)
        self.repo.get_by_player_and_tournament.return_value = self.read
        self.sut.cancel_own_registration(USER, tournament_id=TOURNAMENT_ID, tasks=self.tasks)

    def _organizer_removes(self, **overrides):
        """The organizer takes the registration out of the tournament."""
        self.read = _registration(**overrides)
        self.repo.get_by_id.return_value = self.read

        return self.sut.update_registration(
            ORGANIZER,
            tournament_id=TOURNAMENT_ID,
            registration_id=50,
            status=RegistrationStatus.CANCELLED,
            tasks=self.tasks,
        )

    def _both_ways(self):
        """The two routes that give a seat up, with the reason each one refunds for."""
        return (
            ("player", self._player_cancels, RefundReason.PLAYER_CANCELLED),
            ("organizer", self._organizer_removes, RefundReason.REMOVED_BY_ORGANIZER),
        )

    def test_a_paid_seat_given_back_is_refunded_on_the_spot_with_the_key_of_the_payment(self):
        """Whole payment, the store of the tournament, the one key of every path"""
        for name, act, reason in self._both_ways():
            with self.subTest(route=name):
                self.payment_accounts_service.refund.reset_mock()
                self.repo.set_refund.reset_mock()

                act(status=PAID, payment_id="111", payment_reference="ref-1")

                self.payment_accounts_service.refund.assert_called_once_with(
                    company_id=10, payment_id="111", idempotency_key="refund-111"
                )
                self.repo.set_refund.assert_called_once_with(
                    registration_id=50,
                    payment_id="111",
                    refund_status=RefundStatus.REFUNDED,
                    refund_reason=reason.value,
                )

    def test_every_paid_status_is_refunded_with_check_in_before_the_start_too(self):
        """Confirmed, checked in and owing the decklist all hold a payment"""
        for status in (
            RegistrationStatus.CONFIRMED,
            RegistrationStatus.CHECKED_IN,
            RegistrationStatus.REQUIRES_DECKLIST,
        ):
            for name, act, _ in self._both_ways():
                with self.subTest(status=status, route=name):
                    self.payment_accounts_service.refund.reset_mock()

                    act(status=status, payment_id="111")

                    self.payment_accounts_service.refund.assert_called_once()

    def test_the_refund_comes_after_the_cancellation_and_the_offer_of_the_seat(self):
        """The order of the calls: cancel, offer the seat, refund"""
        for name, act, _ in self._both_ways():
            with self.subTest(route=name):
                order = MagicMock()
                order.attach_mock(self.repo.update_status, "cancel")
                order.attach_mock(self.repo.offer_seats, "offer")
                order.attach_mock(self.payment_accounts_service.refund, "refund")
                self.repo.count_occupied_seats.return_value = 31

                act(status=PAID, payment_id="111")

                self.assertEqual(
                    [call[0] for call in order.mock_calls], ["cancel", "offer", "refund"]
                )

    def test_the_refund_uses_the_payment_the_cancellation_stored_not_the_one_read_before(self):
        """A webhook applied 800000000 between the read and the cancellation: the row the
        cancellation stored holds it, and that is the payment that goes back"""
        for name, act, reason in self._both_ways():
            with self.subTest(route=name):
                self.payment_accounts_service.refund.reset_mock()
                stored = _registration(status=RegistrationStatus.CANCELLED, payment_id="800000000")
                self.repo.update_status.side_effect = (
                    lambda registration_id, status, held_until=None, row=stored: row
                )

                act(status=RegistrationStatus.AWAITING_PAYMENT, payment_id=None)

                self.payment_accounts_service.refund.assert_called_once_with(
                    company_id=10, payment_id="800000000", idempotency_key="refund-800000000"
                )
                self.assertEqual(
                    self.repo.set_refund.call_args.kwargs["refund_reason"], reason.value
                )

    def test_a_payment_read_before_and_gone_from_the_stored_row_is_not_refunded(self):
        """The decision is the stored row's, both ways: no payment there, no gateway"""
        for name, act, _ in self._both_ways():
            with self.subTest(route=name):
                stored = _registration(status=RegistrationStatus.CANCELLED, payment_id=None)
                self.repo.update_status.side_effect = (
                    lambda registration_id, status, held_until=None, row=stored: row
                )

                act(status=PAID, payment_id="111")

                self.payment_accounts_service.refund.assert_not_called()

    def test_signing_up_again_after_a_failed_refund_is_refused_and_the_row_kept(self):
        """Reviving the row would wipe the mark of the refund still owed: 409 with its reason,
        nothing written; a refund made, or none at all, signs up as before"""
        organizers = MagicMock()
        organizers.get_profile.return_value = None
        sut = RegistrationsService(
            repo=self.repo,
            tournaments_service=self.tournaments_service,
            players_repo=self.players_repo,
            organizers_service=organizers,
            notifications_service=self.notifications_service,
            resend_client=self.resend_client,
            payment_accounts_service=self.payment_accounts_service,
            mercado_pago_client=self.mercado_pago_client,
        )
        self.players_repo.get_or_create_by_user.return_value = PLAYER
        self.repo.reactivate.side_effect = lambda registration_id, status, **_: _registration(
            id=registration_id, status=status
        )
        self.repo.get_by_player_and_tournament.return_value = _registration(
            status=RegistrationStatus.CANCELLED, payment_id="111", refund_status=RefundStatus.FAILED
        )

        with self.assertRaises(ConflictException) as refused:
            sut.register(USER, tournament_id=TOURNAMENT_ID)

        self.assertEqual(refused.exception.reason, "refund_pending")
        self.assertEqual(
            refused.exception.error_message,
            "Seu estorno ainda não foi concluído. "
            "Fale com o organizador antes de se inscrever de novo.",
        )
        self.repo.reactivate.assert_not_called()
        self.repo.release.assert_called()

        for refund_status in (RefundStatus.REFUNDED, None):
            with self.subTest(refund_status=refund_status):
                self.repo.reactivate.reset_mock()
                self.repo.get_by_player_and_tournament.return_value = _registration(
                    status=RegistrationStatus.CANCELLED,
                    payment_id="111",
                    refund_status=refund_status,
                )

                sut.register(USER, tournament_id=TOURNAMENT_ID)

                self.repo.reactivate.assert_called_once()

    def test_the_player_is_told_in_the_bell_and_by_email_in_the_words_of_each_reason(self):
        """One sentence per reason, and the link goes to the tournament"""
        sentences = {
            "player": "Você cancelou sua inscrição.",
            "organizer": "O organizador tirou sua inscrição do torneio.",
        }

        for name, act, _ in self._both_ways():
            with self.subTest(route=name):
                self.notifications_service.notify.reset_mock()
                self.resend_client.send_payment_refunded_email.reset_mock()

                act(status=PAID, payment_id="111")

                told = self.notifications_service.notify.call_args.kwargs
                self.assertEqual(told["notification_type"], NotificationType.PAYMENT_REFUNDED)
                self.assertIn(sentences[name], told["body"])
                self.assertEqual(told["link"], f"/campeonatos/{TOURNAMENT_ID}")
                mail = self.resend_client.send_payment_refunded_email.call_args.kwargs
                self.assertEqual(
                    mail["reason_text"],
                    f"{sentences[name]} R$ 42,80 serão devolvidos na forma de pagamento usada.",
                )

    def test_a_seat_with_no_payment_applied_never_reaches_the_gateway(self):
        """Free, held, waiting for payment or on the queue: cancelled as before"""
        for status in (
            RegistrationStatus.CONFIRMED,
            RegistrationStatus.HELD,
            RegistrationStatus.AWAITING_PAYMENT,
            RegistrationStatus.WAITLISTED,
        ):
            for name, act, _ in self._both_ways():
                with self.subTest(status=status, route=name):
                    act(status=status, payment_id=None, payment_reference="ref-1")

                    self.payment_accounts_service.refund.assert_not_called()
                    self.payment_accounts_service.require_access_token.assert_not_called()
                    self.repo.set_refund.assert_not_called()
                    self.notifications_service.notify.assert_not_called()

    def test_a_refund_already_made_or_marked_failed_is_not_asked_again(self):
        """Rule 5: refunded is final, and a failed one is resolved by hand"""
        for refund_status in (RefundStatus.REFUNDED, RefundStatus.FAILED):
            for name, act, _ in self._both_ways():
                with self.subTest(refund_status=refund_status, route=name):
                    act(status=PAID, payment_id="111", refund_status=refund_status)

                    self.payment_accounts_service.refund.assert_not_called()
                    self.repo.set_refund.assert_not_called()

    def test_a_gateway_that_refuses_keeps_the_cancellation_marks_it_failed_and_tells_nobody(self):
        """Rule 7: the answer of the route is the one of today"""
        self.payment_accounts_service.refund.return_value = False

        for name, act, reason in self._both_ways():
            with self.subTest(route=name):
                self.repo.set_refund.reset_mock()
                self.repo.update_status.reset_mock()

                act(status=PAID, payment_id="111")

                self.assertEqual(
                    self.repo.update_status.call_args.kwargs["status"],
                    RegistrationStatus.CANCELLED,
                )
                self.assertEqual(
                    self.repo.set_refund.call_args.kwargs,
                    {
                        "registration_id": 50,
                        "payment_id": "111",
                        "refund_status": RefundStatus.FAILED,
                        "refund_reason": reason.value,
                    },
                )
                self.notifications_service.notify.assert_not_called()
                self.resend_client.send_payment_refunded_email.assert_not_called()

    def test_a_refund_that_cannot_be_stored_is_logged_and_the_route_still_answers(self):
        """The money may have gone back: raising would show the player an error for it"""
        self.repo.set_refund.side_effect = RepositoryException("db down")

        for name, act, _ in self._both_ways():
            with self.subTest(route=name):
                with self.assertLogs("application.services.registrations_service", "ERROR"):
                    act(status=PAID, payment_id="111")

    def test_checking_a_paid_player_in_never_moves_money_nor_the_refund_marks(self):
        """Check-in only says the player got to the store: one by one or in a batch, no call to the
        gateway, no refund written, no notice, and the stored refund fields are not touched"""
        paid = _registration(status=PAID, payment_id="111", payment_reference="ref-1")
        self.repo.get_by_id.return_value = paid
        self.repo.list_by_ids.return_value = [paid]
        self.repo.check_in_many.return_value = [paid]

        one = self.sut.update_registration(
            ORGANIZER,
            tournament_id=TOURNAMENT_ID,
            registration_id=50,
            status=RegistrationStatus.CHECKED_IN,
            tasks=self.tasks,
        )
        batch = self.sut.check_in_registrations(
            ORGANIZER, tournament_id=TOURNAMENT_ID, registration_ids=[50]
        )

        self.assertEqual(one.status, RegistrationStatus.CHECKED_IN)
        self.assertEqual(len(batch.checked_in), 1)
        self.payment_accounts_service.refund.assert_not_called()
        self.payment_accounts_service.require_access_token.assert_not_called()
        self.mercado_pago_client.search_payments.assert_not_called()
        self.repo.set_refund.assert_not_called()
        self.notifications_service.notify.assert_not_called()
        self.resend_client.send_payment_refunded_email.assert_not_called()

    def test_having_checked_in_changes_nothing_of_the_right_to_the_refund(self):
        """Before the start, who is checked in is refunded exactly like who is not"""
        for status in (RegistrationStatus.CONFIRMED, RegistrationStatus.CHECKED_IN):
            for name, act, reason in self._both_ways():
                with self.subTest(status=status, route=name):
                    self.repo.set_refund.reset_mock()
                    self.payment_accounts_service.refund.reset_mock()

                    act(status=status, payment_id="111")

                    self.payment_accounts_service.refund.assert_called_once_with(
                        company_id=10, payment_id="111", idempotency_key="refund-111"
                    )
                    self.assertEqual(
                        self.repo.set_refund.call_args.kwargs["refund_reason"], reason.value
                    )

    def test_the_reasons_are_stored_with_these_names_and_fit_the_column(self):
        """`refund_reason` is VARCHAR(32) and what the reports and the front read"""
        self.assertEqual(RefundReason.PLAYER_CANCELLED.value, "player_cancelled")
        self.assertEqual(RefundReason.REMOVED_BY_ORGANIZER.value, "removed_by_organizer")
        self.assertTrue(all(len(reason.value) <= 32 for reason in RefundReason))

    def test_the_organizer_rows_carry_what_goes_back_entry_fee_plus_service_fee(self):
        """R$ 40,00 of entry fee is R$ 42,80 paid and returned: the same account of the checkout.
        The list and the answer of the status change carry it, in a free tournament it is 0"""
        for entry_fee, expected in ((4000, 4280), (1000, 1070), (0, 0)):
            with self.subTest(entry_fee=entry_fee):
                tournament = _tournament(entry_fee=entry_fee)
                self.tournaments_service.get_my_tournament.return_value = tournament
                self.repo.list_by_tournament.return_value = [
                    _registration(status=PAID),
                    _registration(id=51, status=RegistrationStatus.CHECKED_IN),
                ]

                listed = self.sut.list_tournament_registrations(
                    ORGANIZER, tournament_id=TOURNAMENT_ID
                )
                removed = self._organizer_removes(status=PAID, payment_id="111")
                self.repo.get_by_id.return_value = _registration(status=PAID)
                checked_in = self.sut.update_registration(
                    ORGANIZER,
                    tournament_id=TOURNAMENT_ID,
                    registration_id=50,
                    status=RegistrationStatus.CHECKED_IN,
                    tasks=self.tasks,
                )

                self.assertEqual([row.total_due for row in listed], [expected, expected])
                self.assertEqual((removed.total_due, checked_in.total_due), (expected, expected))

    def test_the_route_of_the_organizer_still_answers_the_registration_it_removed(self):
        """The refund changes nothing of the answer"""
        removed = self._organizer_removes(status=PAID, payment_id="111")

        self.assertEqual(removed.status, RegistrationStatus.CANCELLED)

    def test_nobody_is_refunded_by_these_routes_once_the_tournament_started(self):
        """BP-75: 409 before anything is read from the gateway or written to the registration"""
        for status in (
            TournamentStatus.IN_PROGRESS,
            TournamentStatus.FINISHED,
            TournamentStatus.CANCELLED,
        ):
            for name, act, _ in self._both_ways():
                with self.subTest(status=status, route=name):
                    self.repo.update_status.reset_mock()
                    started = _tournament(status=status)
                    self.tournaments_service.require_tournament.return_value = started
                    self.tournaments_service.get_my_tournament.return_value = started

                    with self.assertRaises(ConflictException):
                        act(status=RegistrationStatus.CHECKED_IN, payment_id="111")

                    self.repo.update_status.assert_not_called()
                    self.payment_accounts_service.refund.assert_not_called()
                    self.mercado_pago_client.search_payments.assert_not_called()
                    self.notifications_service.notify.assert_not_called()

    def test_a_registration_cancelled_twice_is_refunded_once_at_most(self):
        """The second cancellation answers 409 and never reaches the gateway"""
        with self.assertRaises(ConflictException):
            self._player_cancels(status=RegistrationStatus.CANCELLED, payment_id="111")

        with self.assertRaises(ConflictException):
            self._organizer_removes(status=RegistrationStatus.CANCELLED, payment_id="111")

        self.payment_accounts_service.refund.assert_not_called()


class TestRefundDuplicatePayment(TestCase):
    """The second approved payment of a seat, refunded by the daily job"""

    def setUp(self):
        self.repo = MagicMock()
        self.tournaments_service = MagicMock()
        self.notifications_service = MagicMock()
        self.resend_client = MagicMock()
        self.payment_accounts_service = MagicMock()
        self.tournaments_service.require_tournament.return_value = _tournament()
        self.repo.get_by_id.return_value = _registration(status=PAID, payment_id="111")
        self.repo.set_refund.return_value = False
        self.payment_accounts_service.refund.return_value = True
        self.sut = RegistrationsService(
            repo=self.repo,
            tournaments_service=self.tournaments_service,
            players_repo=MagicMock(),
            organizers_service=MagicMock(),
            notifications_service=self.notifications_service,
            resend_client=self.resend_client,
            payment_accounts_service=self.payment_accounts_service,
            mercado_pago_client=MagicMock(),
        )

    def test_the_duplicate_is_refunded_with_its_own_key_and_the_player_is_told(self):
        """The registration keeps the payment it holds, so the row does not change but the
        player is told, as the webhook does"""
        self.assertTrue(self.sut.refund_duplicate_payment(registration_id=50, payment_id="222"))

        self.payment_accounts_service.refund.assert_called_once_with(
            company_id=10, payment_id="222", idempotency_key="refund-222"
        )
        self.assertEqual(
            self.repo.set_refund.call_args.kwargs["refund_reason"], "duplicate_payment"
        )
        self.assertIn(
            "Este pagamento era repetido",
            self.notifications_service.notify.call_args.kwargs["body"],
        )

    def test_a_refund_the_gateway_refuses_says_so_and_tells_nobody(self):
        """False is what the job reports as a finding"""
        self.payment_accounts_service.refund.return_value = False

        self.assertFalse(self.sut.refund_duplicate_payment(registration_id=50, payment_id="222"))

        self.notifications_service.notify.assert_not_called()

    def test_a_registration_that_does_not_exist_is_not_found(self):
        """Nothing is refunded for a row that cannot be read"""
        self.repo.get_by_id.return_value = None

        with self.assertRaises(NotFoundException):
            self.sut.refund_duplicate_payment(registration_id=50, payment_id="222")

        self.payment_accounts_service.refund.assert_not_called()

    def test_the_payment_that_pays_the_seat_is_never_refunded_as_a_duplicate(self):
        """Read again: the row holds this very payment, or holds none any more (signed up
        again since the job listed it). None, nothing to refund, and the gateway is not called"""
        for payment_id in ("222", None):
            with self.subTest(held=payment_id):
                self.repo.get_by_id.return_value = _registration(
                    status=PAID, payment_id=payment_id
                )

                self.assertIsNone(
                    self.sut.refund_duplicate_payment(registration_id=50, payment_id="222")
                )

                self.payment_accounts_service.refund.assert_not_called()
                self.repo.set_refund.assert_not_called()
                self.notifications_service.notify.assert_not_called()


class TestRefundGivenBackSeat(TestCase):
    """A seat given back whose refund never happened, refunded by the daily job"""

    def setUp(self):
        self.repo = MagicMock()
        self.tournaments_service = MagicMock()
        self.notifications_service = MagicMock()
        self.payment_accounts_service = MagicMock()
        self.tournaments_service.require_tournament.return_value = _tournament()
        self.repo.get_by_id.return_value = _registration(
            status=RegistrationStatus.CANCELLED, payment_id="800000000"
        )
        self.repo.set_refund.return_value = True
        self.repo.has_decklist_credit.return_value = False
        self.payment_accounts_service.refund.return_value = True
        self.sut = RegistrationsService(
            repo=self.repo,
            tournaments_service=self.tournaments_service,
            players_repo=MagicMock(),
            organizers_service=MagicMock(),
            notifications_service=self.notifications_service,
            resend_client=MagicMock(),
            payment_accounts_service=self.payment_accounts_service,
            mercado_pago_client=MagicMock(),
        )

    def test_a_seat_refunded_as_decklist_credit_is_never_refunded_in_money(self):
        """Read again, the row looks like a seat given back without its refund, but the start
        already paid the entry fee back as store credit: None, nothing to refund, and nothing
        reaches the gateway, the row or the player"""
        self.repo.has_decklist_credit.return_value = True

        self.assertIsNone(self.sut.refund_given_back_seat(registration_id=50))

        self.repo.has_decklist_credit.assert_called_once_with(
            tournament_id=TOURNAMENT_ID, player_id=PLAYER.id
        )
        self.payment_accounts_service.refund.assert_not_called()
        self.repo.set_refund.assert_not_called()
        self.notifications_service.notify.assert_not_called()

    def test_the_seat_is_refunded_with_the_key_of_the_payment_and_a_neutral_reason(self):
        """The row does not say who gave the seat back"""
        self.assertTrue(self.sut.refund_given_back_seat(registration_id=50))

        self.payment_accounts_service.refund.assert_called_once_with(
            company_id=10, payment_id="800000000", idempotency_key="refund-800000000"
        )
        self.assertEqual(
            self.repo.set_refund.call_args.kwargs,
            {
                "registration_id": 50,
                "payment_id": "800000000",
                "refund_status": RefundStatus.REFUNDED,
                "refund_reason": "registration_cancelled",
            },
        )
        self.assertIn(
            "Sua inscrição foi cancelada.",
            self.notifications_service.notify.call_args.kwargs["body"],
        )

    def test_a_row_that_changed_since_the_list_is_left_alone(self):
        """Signed up again, refunded or with no payment: None, and nothing reaches the gateway"""
        for row in (
            _registration(status=PAID, payment_id="800000000"),
            _registration(
                status=RegistrationStatus.CANCELLED,
                payment_id="800000000",
                refund_status=RefundStatus.REFUNDED,
            ),
            _registration(status=RegistrationStatus.CANCELLED, payment_id=None),
        ):
            with self.subTest(row=row):
                self.repo.get_by_id.return_value = row

                self.assertIsNone(self.sut.refund_given_back_seat(registration_id=50))

                self.payment_accounts_service.refund.assert_not_called()

    def test_a_refund_refused_or_not_stored_is_false(self):
        """Either way the job reports it"""
        self.payment_accounts_service.refund.return_value = False
        self.assertIs(self.sut.refund_given_back_seat(registration_id=50), False)
        self.notifications_service.notify.assert_not_called()

        self.payment_accounts_service.refund.return_value = True
        self.repo.set_refund.side_effect = RepositoryException("db down")
        with self.assertLogs("application.services.registrations_service", "ERROR"):
            self.assertIs(self.sut.refund_given_back_seat(registration_id=50), False)

    def test_a_registration_that_does_not_exist_is_not_found(self):
        """Nothing is refunded for a row that cannot be read"""
        self.repo.get_by_id.return_value = None

        with self.assertRaises(NotFoundException):
            self.sut.refund_given_back_seat(registration_id=50)

        self.payment_accounts_service.refund.assert_not_called()
