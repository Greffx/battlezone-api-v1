"""
@module: test_payment_reconciliation_duplicates

BP-70: the one thing the daily conference changes is the duplicate payment, which it refunds.
"""

from datetime import datetime, timedelta
from unittest import TestCase
from unittest.mock import MagicMock, patch

import requests

from application.domain.enums.registration_status import RegistrationStatus
from application.domain.models.payment_check import PaymentCheckList
from application.services.payment_reconciliation_service import (
    CHECK_WINDOW,
    CHECKOUT_LIVE_SINCE,
    COULD_NOT_CHECK,
    DUPLICATE_REFUND_FAILED,
    GIVEN_BACK_REFUND_FAILED,
    REFUND_ON_THE_SPOT_SINCE,
    PaymentReconciliationService,
)
from tests.unit.services.test_payment_reconciliation_service import _check
from utils.exceptions.common_exceptions import (
    ConflictException,
    NotFoundException,
    RepositoryException,
)


class TestDuplicatePayments(TestCase):
    """A second approved payment of a seat is refunded by the conference"""

    def setUp(self):
        self.repo = MagicMock()
        self.accounts = MagicMock()
        self.client = MagicMock()
        self.registrations = MagicMock()
        self.accounts.require_access_token.return_value = "STORE-token"
        self.registrations.refund_duplicate_payment.return_value = True
        self.client.search_payments.return_value = []
        self.sut = PaymentReconciliationService(
            repo=self.repo,
            payment_accounts_service=self.accounts,
            mercado_pago_client=self.client,
            registrations_service=self.registrations,
        )

    def _run(self, *checks, left_out: int = 0, seats: tuple = (), given_back: tuple = ()):
        """Reconcile with these registrations in the list of the duplicates, and the given
        ones in the lists of the seats and of the seats given back."""

        def listed(*, which, since, limit):  # pylint: disable=unused-argument
            if which == PaymentCheckList.DUPLICATE:
                return list(checks), set(range(1000, 1000 + left_out))

            return {
                PaymentCheckList.SEAT: list(seats),
                PaymentCheckList.GIVEN_BACK: list(given_back),
            }.get(which, []), set()

        self.repo.list_payment_checks.side_effect = listed

        return self.sut.reconcile()

    def _refunded_ids(self) -> list:
        """The payments the conference asked to refund, in order."""
        return [
            call.kwargs["payment_id"]
            for call in self.registrations.refund_duplicate_payment.call_args_list
        ]

    def test_two_approved_payments_of_one_reference_refund_the_one_not_held(self):
        """The registration keeps 111, and 222 goes back"""
        self.client.search_payments.return_value = [
            {"id": 222, "status": "approved"},
            {"id": 111, "status": "approved"},
        ]

        run = self._run(_check())

        self.client.search_payments.assert_called_once_with(
            external_reference="ref-1", access_token="STORE-token"
        )
        self.registrations.refund_duplicate_payment.assert_called_once_with(
            registration_id=50, payment_id="222"
        )
        self.assertEqual((run.refunded, run.findings, run.truncated), (1, [], False))

    def test_every_registration_of_the_list_is_searched_not_only_the_first(self):
        """Two registrations, a duplicate each: both go back and both are counted"""
        self.client.search_payments.side_effect = lambda external_reference, access_token: [
            {"id": 900 + int(external_reference[-1]), "status": "approved"}
        ]

        run = self._run(
            _check(payment_reference="ref-1"),
            _check(registration_id=51, payment_reference="ref-2", payment_id="112"),
        )

        self.assertEqual(
            [call.kwargs for call in self.registrations.refund_duplicate_payment.call_args_list],
            [
                {"registration_id": 50, "payment_id": "901"},
                {"registration_id": 51, "payment_id": "902"},
            ],
        )
        self.assertEqual(run.refunded, 2)

    def test_every_duplicate_of_the_reference_is_refunded(self):
        """Three payments, one held: the other two"""
        self.client.search_payments.return_value = [
            {"id": 333, "status": "approved"},
            {"id": 222, "status": "approved"},
            {"id": 111, "status": "approved"},
        ]

        run = self._run(_check())

        self.assertEqual(self._refunded_ids(), ["333", "222"])
        self.assertEqual(run.refunded, 2)

    def test_only_an_approved_payment_that_nothing_was_refunded_of_is_a_duplicate(self):
        """Rejected, pending, already refunded, charged back, cancelled, partly refunded by
        hand, with no id, or junk: left alone"""
        self.client.search_payments.return_value = [
            {"id": 1, "status": "rejected"},
            {"id": 2, "status": "pending"},
            {"id": 3, "status": "in_process"},
            {"id": 4, "status": "refunded"},
            {"id": 5, "status": "charged_back"},
            {"id": 6, "status": "cancelled"},
            {"id": 7, "status": "approved", "transaction_amount_refunded": 10.0},
            {"status": "approved"},
            "junk",
            None,
        ]

        run = self._run(_check())

        self.registrations.refund_duplicate_payment.assert_not_called()
        self.assertEqual((run.refunded, run.findings), (0, []))

    def test_the_payment_the_registration_holds_is_never_refunded(self):
        """Even when the gateway spells its id as a number"""
        self.client.search_payments.return_value = [{"id": 111, "status": "approved"}]

        self._run(_check())

        self.registrations.refund_duplicate_payment.assert_not_called()

    def test_a_refund_the_gateway_refuses_is_a_finding_and_the_next_one_still_runs(self):
        """ERROR line, so exit 1; the second duplicate is not abandoned"""
        self.client.search_payments.return_value = [
            {"id": 333, "status": "approved"},
            {"id": 222, "status": "approved"},
        ]
        self.registrations.refund_duplicate_payment.side_effect = [False, True]

        with self.assertLogs(
            "application.services.payment_reconciliation_service", "ERROR"
        ) as logs:
            run = self._run(_check())

        self.assertEqual(
            [(f.kind, f.registration_id, f.tournament_id, f.payment_id) for f in run.findings],
            [(DUPLICATE_REFUND_FAILED, 50, 30, "333")],
        )
        self.assertEqual(run.refunded, 1)
        self.assertIn(
            "type=duplicate_refund_failed registration=50 tournament=30 payment=333",
            logs.output[0],
        )

    def test_a_duplicate_with_nothing_left_to_refund_is_not_a_finding(self):
        """B1 cut it (the row holds this payment or none any more): no refusal, so no ERROR
        line, no exit 1, and the next duplicate still runs"""
        self.client.search_payments.return_value = [
            {"id": 333, "status": "approved"},
            {"id": 222, "status": "approved"},
        ]
        self.registrations.refund_duplicate_payment.side_effect = [None, True]

        with self.assertNoLogs("application.services.payment_reconciliation_service", "ERROR"):
            run = self._run(_check())

        self.assertEqual(run.findings, [])
        self.assertEqual(run.refunded, 1)
        self.assertEqual(self._refunded_ids(), ["333", "222"])

    def test_a_registration_that_cannot_be_read_is_a_finding_too(self):
        """A lost row or a database down on one registration does not stop the run"""
        self.client.search_payments.return_value = [{"id": 222, "status": "approved"}]

        for error in (NotFoundException("gone"), RepositoryException("db down")):
            with self.subTest(error=type(error).__name__):
                self.registrations.refund_duplicate_payment.side_effect = error

                run = self._run(_check())

                self.assertEqual([f.kind for f in run.findings], [DUPLICATE_REFUND_FAILED])
                self.assertEqual(run.refunded, 0)

    def test_a_search_that_could_not_be_made_is_a_finding_and_not_a_clean_one(self):
        """No token for the store, or the gateway down"""
        self.accounts.require_access_token.side_effect = ConflictException("no account")
        no_token = self._run(_check())
        self.accounts.require_access_token.side_effect = None
        self.client.search_payments.side_effect = requests.ConnectionError("down")
        down = self._run(_check(company_id=11))

        self.assertEqual([f.kind for f in no_token.findings], [COULD_NOT_CHECK])
        self.assertEqual([f.kind for f in down.findings], [COULD_NOT_CHECK])
        self.registrations.refund_duplicate_payment.assert_not_called()

    def test_a_registration_of_the_seats_and_the_duplicates_reports_a_failed_check_once(self):
        """The same registration in two lists, the same store without a token: one line"""
        self.accounts.require_access_token.side_effect = ConflictException("no account")

        run = self._run(_check(), seats=(_check(),))

        self.assertEqual([f.kind for f in run.findings], [COULD_NOT_CHECK])

    def test_no_second_payment_means_no_refund_and_no_service_opened(self):
        """The service that refunds is only opened by a duplicate, and once"""
        lazy = PaymentReconciliationService(
            repo=self.repo, payment_accounts_service=self.accounts, mercado_pago_client=self.client
        )
        self.repo.list_payment_checks.side_effect = lambda *, which, since, limit: (
            ([_check()], set()) if which == PaymentCheckList.DUPLICATE else ([], set())
        )

        with patch(
            "application.services.payment_reconciliation_service.RegistrationsService"
        ) as opened:
            self.client.search_payments.return_value = [{"id": 111, "status": "approved"}]
            lazy.reconcile()

            opened.assert_not_called()

            self.client.search_payments.return_value = [
                {"id": 222, "status": "approved"},
                {"id": 333, "status": "approved"},
            ]
            lazy.reconcile()

            opened.assert_called_once_with()

    def test_the_seats_of_the_other_lists_are_never_searched_for_duplicates(self):
        """Only the list of the duplicates refunds: a seat check stays a read"""
        self.client.get_payment.return_value = {"id": 111, "status": "approved"}
        self.client.search_payments.return_value = [{"id": 222, "status": "approved"}]

        self._run(seats=(_check(),))

        self.client.search_payments.assert_not_called()
        self.registrations.refund_duplicate_payment.assert_not_called()

    def test_a_registration_of_the_duplicates_is_never_checked_as_a_seat(self):
        """Only the list of the seats reads the payment: one search for the duplicates, no read
        of the payment, nothing counted as checked"""
        self.client.search_payments.return_value = [{"id": 111, "status": "approved"}]

        run = self._run(_check())

        self.client.search_payments.assert_called_once()
        self.client.get_payment.assert_not_called()
        self.assertEqual((run.checked, run.findings), (0, []))

    def test_what_the_limit_left_out_makes_the_run_partial(self):
        """300 a run, the newest first, and the rest is told"""
        run = self._run(_check(), left_out=4)

        self.assertEqual((run.unchecked, run.truncated), (4, True))

    def test_the_token_of_the_store_is_shared_with_the_other_lists(self):
        """Many registrations of one store, one token"""
        self._run(_check(), _check(registration_id=51), seats=(_check(registration_id=52),))

        self.accounts.require_access_token.assert_called_once_with(company_id=10)

    def test_the_duplicates_are_searched_in_the_window_and_not_before_the_checkout_live(self):
        """60 days back, and never earlier than the deploy of the checkout: before it a seat
        paid at the counter has no reference to search for"""
        for reference, expected in (
            (CHECKOUT_LIVE_SINCE + timedelta(days=3), CHECKOUT_LIVE_SINCE),
            (datetime(2027, 6, 1, 6), datetime(2027, 6, 1, 6) - CHECK_WINDOW),
        ):
            with self.subTest(reference=reference):
                with patch(
                    "application.services.payment_reconciliation_service.now",
                    return_value=reference,
                ):
                    self._run()

                since = [
                    call.kwargs["since"]
                    for call in self.repo.list_payment_checks.call_args_list
                    if call.kwargs["which"] == PaymentCheckList.DUPLICATE
                ]
                self.assertEqual(since[-1], expected)


class TestGivenBackSeats(TestCase):
    """A seat given back whose refund never happened is refunded by the conference"""

    def setUp(self):
        self.repo = MagicMock()
        self.client = MagicMock()
        self.registrations = MagicMock()
        self.registrations.refund_given_back_seat.return_value = True
        self.client.search_payments.return_value = []
        self.sut = PaymentReconciliationService(
            repo=self.repo,
            payment_accounts_service=MagicMock(),
            mercado_pago_client=self.client,
            registrations_service=self.registrations,
        )

    def _run(self, *given_back):
        """Reconcile with these registrations in the list of the seats given back."""
        self.repo.list_payment_checks.side_effect = lambda *, which, since, limit: (
            (list(given_back), set()) if which == PaymentCheckList.GIVEN_BACK else ([], set())
        )

        return self.sut.reconcile()

    @staticmethod
    def _given_back(**overrides):
        return _check(status=RegistrationStatus.CANCELLED, payment_id="800000000", **overrides)

    def test_each_seat_given_back_is_refunded_and_counted(self):
        """Through the service, which reads the row again; never checked as a seat"""
        run = self._run(self._given_back(), self._given_back(registration_id=51))

        self.assertEqual(
            [c.kwargs for c in self.registrations.refund_given_back_seat.call_args_list],
            [{"registration_id": 50}, {"registration_id": 51}],
        )
        self.assertEqual((run.refunded, run.findings, run.checked), (2, [], 0))
        self.client.get_payment.assert_not_called()
        self.client.search_payments.assert_not_called()

    def test_a_row_with_nothing_left_to_refund_is_neither_counted_nor_a_finding(self):
        """Signed up again or refunded since the list was read"""
        self.registrations.refund_given_back_seat.return_value = None

        run = self._run(self._given_back())

        self.assertEqual((run.refunded, run.findings), (0, []))

    def test_a_refund_that_fails_is_a_finding(self):
        """Refused by the gateway, or a row that cannot be read: ERROR line, exit 1"""
        for outcome in (False, NotFoundException("gone"), RepositoryException("db down")):
            with self.subTest(outcome=outcome):
                self.registrations.refund_given_back_seat.side_effect = (
                    outcome if isinstance(outcome, Exception) else None
                )
                self.registrations.refund_given_back_seat.return_value = outcome

                with self.assertLogs(
                    "application.services.payment_reconciliation_service", "ERROR"
                ) as logs:
                    run = self._run(self._given_back())

                self.assertEqual(
                    [(f.kind, f.registration_id, f.payment_id) for f in run.findings],
                    [(GIVEN_BACK_REFUND_FAILED, 50, "800000000")],
                )
                self.assertEqual(run.refunded, 0)
                self.assertIn("type=given_back_refund_failed registration=50", logs.output[-1])

    def test_the_seats_given_back_are_read_since_the_refund_on_the_spot_went_live(self):
        """60 days back, and never earlier than the deploy: before it a seat given back was not
        refunded, by the rules of then"""
        for reference, expected in (
            (REFUND_ON_THE_SPOT_SINCE + timedelta(days=3), REFUND_ON_THE_SPOT_SINCE),
            (datetime(2027, 6, 1, 6), datetime(2027, 6, 1, 6) - CHECK_WINDOW),
        ):
            with self.subTest(reference=reference):
                with patch(
                    "application.services.payment_reconciliation_service.now",
                    return_value=reference,
                ):
                    self._run()

                since = [
                    call.kwargs["since"]
                    for call in self.repo.list_payment_checks.call_args_list
                    if call.kwargs["which"] == PaymentCheckList.GIVEN_BACK
                ]
                self.assertEqual(since[-1], expected)
