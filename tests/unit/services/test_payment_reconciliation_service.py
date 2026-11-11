"""
@module: test_payment_reconciliation_service
"""

from datetime import datetime, timedelta
from unittest import TestCase
from unittest.mock import MagicMock, patch

import requests

from application.domain.enums.refund_status import RefundStatus
from application.domain.enums.registration_status import RegistrationStatus
from application.domain.models.payment_check import PaymentCheck, PaymentCheckList
from application.services.payment_reconciliation_service import (
    APPROVED_ON_CANCELLED,
    CANCELLED_CHECK_WINDOW,
    CHECK_LIMITS,
    CHECK_WINDOW,
    CHECKOUT_LIVE_SINCE,
    CONFIRMED_WITHOUT_PAYMENT,
    COULD_NOT_CHECK,
    PAYMENT_NOT_APPROVED,
    REFUND_FAILED,
    PaymentReconciliationService,
)
from utils.exceptions.common_exceptions import ConflictException, ExternalServiceException


def _check(**overrides) -> PaymentCheck:
    data = {
        "registration_id": 50,
        "tournament_id": 30,
        "company_id": 10,
        "status": RegistrationStatus.CONFIRMED,
        "payment_reference": "ref-1",
        "payment_id": "111",
    }
    data.update(overrides)

    return PaymentCheck(**data)


class TestPaymentReconciliationService(TestCase):
    """The daily conference: it reads, compares and reports. The one thing it changes is the
    duplicate payment it refunds (see test_payment_reconciliation_duplicates)"""

    def setUp(self):
        self.repo = MagicMock()
        self.accounts = MagicMock()
        self.client = MagicMock()
        self.accounts.require_access_token.return_value = "STORE-token"
        self.client.get_payment.return_value = {"id": 111, "status": "approved"}
        self.client.search_payments.return_value = []
        self.sut = PaymentReconciliationService(
            repo=self.repo, payment_accounts_service=self.accounts, mercado_pago_client=self.client
        )

    def _run(self, *checks: PaymentCheck, left_out: int = 0, **kwargs):
        """Reconcile with every check in the list of the seats and the others empty; the limit
        of the seats leaves `left_out` other registrations out."""
        cut = set(range(1000, 1000 + left_out))
        self.repo.list_payment_checks.side_effect = lambda *, which, since, limit: (
            (list(checks), cut) if which == PaymentCheckList.SEAT else ([], set())
        )

        return self.sut.reconcile(**kwargs)

    def test_a_clean_run_finds_nothing(self):
        """A confirmed seat whose payment is approved, a cancelled one with no payment at all"""
        run = self._run(
            _check(),
            _check(
                registration_id=51,
                status=RegistrationStatus.CANCELLED,
                payment_id=None,
            ),
        )

        self.assertEqual((run.checked, run.findings, run.truncated), (2, [], False))

    def test_an_approved_payment_on_a_cancelled_registration_is_a_finding(self):
        """(a) The money is in and the seat is gone, with no refund"""
        self.client.search_payments.return_value = [
            {"id": 777, "status": "rejected"},
            {"id": 888, "status": "approved"},
        ]

        run = self._run(_check(status=RegistrationStatus.CANCELLED, payment_id=None))

        self.assertEqual(
            [(f.kind, f.registration_id, f.tournament_id, f.payment_id) for f in run.findings],
            [(APPROVED_ON_CANCELLED, 50, 30, "888")],
        )
        self.client.search_payments.assert_called_once_with(
            external_reference="ref-1", access_token="STORE-token"
        )

    def test_a_refund_that_failed_is_a_finding_without_asking_the_gateway(self):
        """(b) Marked by the platform itself"""
        run = self._run(
            _check(refund_status=RefundStatus.FAILED, status=RegistrationStatus.CANCELLED)
        )

        self.assertEqual([f.kind for f in run.findings], [REFUND_FAILED])
        self.client.get_payment.assert_not_called()
        self.client.search_payments.assert_not_called()

    def test_a_confirmed_seat_without_an_approved_payment_is_a_finding(self):
        """(c) No payment stored at all: nothing to ask either"""
        run = self._run(_check(payment_id=None))

        self.assertEqual([f.kind for f in run.findings], [CONFIRMED_WITHOUT_PAYMENT])
        self.client.get_payment.assert_not_called()

    def test_a_confirmed_seat_whose_payment_was_refunded_charged_back_or_cancelled(self):
        """(c) The gateway says the money is no longer there"""
        for status in ("refunded", "charged_back", "cancelled"):
            with self.subTest(status=status):
                self.client.get_payment.return_value = {"id": 111, "status": status}

                run = self._run(_check())

                self.assertEqual(
                    [(f.kind, f.payment_id) for f in run.findings], [(PAYMENT_NOT_APPROVED, "111")]
                )

    def test_a_payment_the_gateway_does_not_know_is_a_finding(self):
        """404 on a payment id we stored"""
        response = MagicMock()
        response.status_code = 404
        self.client.get_payment.side_effect = requests.HTTPError("404", response=response)

        run = self._run(_check())

        self.assertEqual([f.kind for f in run.findings], [PAYMENT_NOT_APPROVED])

    def test_a_check_that_could_not_be_made_is_a_finding_and_not_a_clean_one(self):
        """The gateway down, or a store with no usable token"""
        self.client.get_payment.side_effect = requests.ConnectionError("down")
        down = self._run(_check())

        self.accounts.require_access_token.side_effect = ConflictException("no account")
        no_token = self._run(_check(company_id=11))

        self.assertEqual([f.kind for f in down.findings], [COULD_NOT_CHECK])
        self.assertEqual([f.kind for f in no_token.findings], [COULD_NOT_CHECK])

    def test_the_token_of_a_store_is_asked_once_per_run(self):
        """Many seats of one store, one token"""
        self._run(_check(), _check(registration_id=51), _check(registration_id=52))

        self.accounts.require_access_token.assert_called_once_with(company_id=10)
        self.assertEqual(self.client.get_payment.call_count, 3)

    def test_each_finding_is_one_error_line_with_no_token_and_no_personal_data(self):
        """Registration, tournament, payment and type, nothing else"""
        self.client.get_payment.return_value = {"id": 111, "status": "refunded"}

        with self.assertLogs(
            "application.services.payment_reconciliation_service", "ERROR"
        ) as logs:
            self._run(_check())

        self.assertEqual(
            logs.output[0].split(":", 2)[2],
            "Reconciliation finding: type=payment_not_approved registration=50 "
            "tournament=30 payment=111",
        )
        self.assertNotIn("STORE-token", logs.output[0])

    def test_each_list_has_its_own_window_and_limit(self):
        """(a) 7 days, (b) 60 days, (c) and (d) 60 days but not before the checkout went live,
        (e) 60 days but not before the refund on the spot went live"""
        reference = datetime(2027, 2, 1, 6)

        with patch(
            "application.services.payment_reconciliation_service.now", return_value=reference
        ):
            self._run()

        calls = {
            c.kwargs["which"]: (c.kwargs["since"], c.kwargs["limit"])
            for c in self.repo.list_payment_checks.call_args_list
        }
        self.assertEqual(
            calls,
            {
                PaymentCheckList.CANCELLED: (
                    reference - timedelta(days=7), CHECK_LIMITS[PaymentCheckList.CANCELLED]
                ),
                PaymentCheckList.FAILED_REFUND: (
                    reference - timedelta(days=60), CHECK_LIMITS[PaymentCheckList.FAILED_REFUND]
                ),
                PaymentCheckList.SEAT: (
                    reference - timedelta(days=60), CHECK_LIMITS[PaymentCheckList.SEAT]
                ),
                PaymentCheckList.DUPLICATE: (
                    reference - timedelta(days=60), CHECK_LIMITS[PaymentCheckList.DUPLICATE]
                ),
                PaymentCheckList.GIVEN_BACK: (reference - timedelta(days=60), 100),
            },
        )
        self.assertEqual(
            (CANCELLED_CHECK_WINDOW, CHECK_WINDOW), (timedelta(days=7), timedelta(days=60))
        )

    def test_the_seats_are_not_checked_from_before_the_checkout_went_live(self):
        """The cut of (c) is the later of the window and the day of the deploy"""
        with patch(
            "application.services.payment_reconciliation_service.now",
            return_value=CHECKOUT_LIVE_SINCE + timedelta(days=3),
        ):
            self._run()

        seats = [
            c.kwargs["since"]
            for c in self.repo.list_payment_checks.call_args_list
            if c.kwargs["which"] == PaymentCheckList.SEAT
        ]
        self.assertEqual(seats, [CHECKOUT_LIVE_SINCE])
        self.assertEqual(CHECKOUT_LIVE_SINCE, datetime(2026, 10, 28, 20, 15))

    def test_a_limit_given_applies_to_every_list(self):
        """The limit of a run can be lowered, and what it left out is counted"""
        run = self._run(_check(), _check(registration_id=51), left_out=3, limit=2)

        self.assertEqual(
            {c.kwargs["limit"] for c in self.repo.list_payment_checks.call_args_list}, {2}
        )
        self.assertEqual((run.checked, run.unchecked, run.truncated), (2, 3, True))

    def test_a_single_registration_left_out_is_already_a_cut_run(self):
        """One is enough to say the run did not cover everything"""
        run = self._run(_check(), left_out=1)

        self.assertEqual((run.unchecked, run.truncated), (1, True))

    def test_a_run_that_left_nothing_out_is_not_truncated(self):
        """Reaching exactly the limit with nothing more behind it is a whole run"""
        run = self._run(_check(), _check(registration_id=51), limit=2)

        self.assertEqual((run.unchecked, run.truncated), (0, False))

    def test_what_every_list_left_out_is_added_up(self):
        """Five lists, five cuts of different registrations"""
        position = {which: index for index, which in enumerate(PaymentCheckList)}
        self.repo.list_payment_checks.side_effect = lambda *, which, since, limit: (
            [],
            {position[which] * 10 + i for i in range(4)},
        )

        run = self.sut.reconcile()

        self.assertEqual(run.unchecked, 20)

    def test_a_registration_cut_from_two_lists_is_counted_once(self):
        """Left out of the seats and of the duplicates: one registration unchecked, not two"""
        self.repo.list_payment_checks.side_effect = lambda *, which, since, limit: (
            [],
            {77} if which in (PaymentCheckList.SEAT, PaymentCheckList.DUPLICATE) else set(),
        )

        run = self.sut.reconcile()

        self.assertEqual((run.unchecked, run.truncated), (1, True))

    def test_a_seat_given_back_and_refunded_is_not_an_unchecked_one(self):
        """Refunded by the run itself, with nothing cut: a whole run, no false alarm"""
        registrations = MagicMock()
        registrations.refund_given_back_seat.return_value = True
        self.sut = PaymentReconciliationService(
            repo=self.repo,
            payment_accounts_service=self.accounts,
            mercado_pago_client=self.client,
            registrations_service=registrations,
        )
        given_back = _check(status=RegistrationStatus.CANCELLED, payment_id="800000000")
        self.repo.list_payment_checks.side_effect = lambda *, which, since, limit: (
            ([given_back], set()) if which == PaymentCheckList.GIVEN_BACK else ([], set())
        )

        run = self.sut.reconcile()

        self.assertEqual(run.refunded, 1)
        self.assertEqual((run.unchecked, run.truncated), (0, False))

    def test_an_old_charged_back_payment_among_205_seats_is_found(self):
        """The oldest of 205 seats was charged back: one list no longer starves the others"""
        seats = [_check(registration_id=100 + i, payment_id=str(i)) for i in range(205)]
        self.client.get_payment.side_effect = lambda payment_id, access_token: {
            "id": payment_id,
            "status": "charged_back" if payment_id == "204" else "approved",
        }

        run = self._run(*seats)

        self.assertEqual(run.checked, 205)
        self.assertEqual(
            [(f.kind, f.registration_id, f.payment_id) for f in run.findings],
            [(PAYMENT_NOT_APPROVED, 304, "204")],
        )
        self.assertFalse(run.truncated)

    def test_the_limits_of_the_lists_are_these(self):
        """200 cancelled checkouts, 100 failed refunds, 300 seats, 300 to search for duplicates,
        100 seats given back to refund"""
        self.assertEqual(
            CHECK_LIMITS,
            {
                PaymentCheckList.CANCELLED: 200,
                PaymentCheckList.FAILED_REFUND: 100,
                PaymentCheckList.SEAT: 300,
                PaymentCheckList.DUPLICATE: 300,
                PaymentCheckList.GIVEN_BACK: 100,
            },
        )

    def test_the_kinds_of_finding_have_these_names(self):
        """The names are what the line of the log and the person reading it say"""
        self.assertEqual(
            (
                APPROVED_ON_CANCELLED,
                REFUND_FAILED,
                CONFIRMED_WITHOUT_PAYMENT,
                PAYMENT_NOT_APPROVED,
                COULD_NOT_CHECK,
            ),
            (
                "approved_payment_on_cancelled",
                "refund_failed",
                "confirmed_without_payment",
                "payment_not_approved",
                "could_not_check",
            ),
        )

    def test_a_payment_that_stands_is_not_a_finding(self):
        """Approved, and the states that still hold the seat, are fine"""
        for status in ("approved", "authorized", "pending", "in_process", "rejected"):
            with self.subTest(status=status):
                self.client.get_payment.return_value = {"id": 111, "status": status}

                self.assertEqual(self._run(_check()).findings, [])

    def test_a_refund_that_failed_names_its_payment(self):
        """The line of the log says which payment"""
        run = self._run(_check(refund_status=RefundStatus.FAILED, payment_id="222"))

        self.assertEqual(
            [(f.kind, f.payment_id) for f in run.findings], [(REFUND_FAILED, "222")]
        )

    def test_a_finding_with_no_payment_logs_a_dash(self):
        """Nothing to name"""
        with self.assertLogs(
            "application.services.payment_reconciliation_service", "ERROR"
        ) as logs:
            self._run(_check(payment_id=None))

        self.assertTrue(
            logs.output[0].endswith(
                "type=confirmed_without_payment registration=50 tournament=30 payment=-"
            )
        )

    def test_a_cancelled_registration_of_a_store_with_no_token_could_not_be_checked(self):
        """A check that could not be made is not a clean one, whichever way it fails"""
        cancelled = _check(status=RegistrationStatus.CANCELLED, payment_id=None)
        for failure in (ConflictException("no account"), ExternalServiceException("down")):
            with self.subTest(failure=type(failure).__name__):
                self.accounts.require_access_token.side_effect = failure

                run = self._run(cancelled)

                self.assertEqual([f.kind for f in run.findings], [COULD_NOT_CHECK])
                self.client.search_payments.assert_not_called()

    def test_a_cancelled_registration_whose_search_fails_could_not_be_checked(self):
        """The gateway down on the search"""
        self.client.search_payments.side_effect = requests.ConnectionError("down")

        run = self._run(_check(status=RegistrationStatus.CANCELLED, payment_id=None))

        self.assertEqual([(f.kind, f.payment_id) for f in run.findings], [(COULD_NOT_CHECK, None)])

    def test_a_search_that_lists_junk_is_skipped(self):
        """Only objects are payments"""
        self.client.search_payments.return_value = [None, "x", {"id": 9, "status": "rejected"}]

        run = self._run(_check(status=RegistrationStatus.CANCELLED, payment_id=None))

        self.assertEqual(run.findings, [])

    def test_the_first_payment_of_the_list_is_not_the_only_one_read(self):
        """An approved one behind a rejected one"""
        self.client.search_payments.return_value = [
            {"id": 1, "status": "rejected"},
            {"id": 2, "status": "cancelled"},
            {"id": 3, "status": "approved"},
        ]

        run = self._run(_check(status=RegistrationStatus.CANCELLED, payment_id=None))

        self.assertEqual([f.payment_id for f in run.findings], ["3"])

    def test_a_404_is_only_a_404_when_the_gateway_said_it(self):
        """A connection error is not an unknown payment, even if it carries a response; and a
        failure with no response at all is a check that could not be made"""
        response = MagicMock()
        response.status_code = 404
        cases = (
            (requests.ConnectionError("down", response=response), COULD_NOT_CHECK),
            (requests.HTTPError("500", response=None), COULD_NOT_CHECK),
            (requests.HTTPError("404", response=response), PAYMENT_NOT_APPROVED),
        )
        for failure, kind in cases:
            with self.subTest(failure=repr(failure), kind=kind):
                self.client.get_payment.side_effect = failure

                self.assertEqual([f.kind for f in self._run(_check()).findings], [kind])

    def test_a_404_from_another_status_is_not_an_unknown_payment(self):
        """500 is the gateway failing"""
        response = MagicMock()
        response.status_code = 500
        self.client.get_payment.side_effect = requests.HTTPError("500", response=response)

        self.assertEqual([f.kind for f in self._run(_check()).findings], [COULD_NOT_CHECK])

    def test_a_confirmed_seat_of_a_store_with_no_token_names_the_payment(self):
        """The payment is the one it could not read"""
        self.accounts.require_access_token.side_effect = ExternalServiceException("down")

        run = self._run(_check())

        self.assertEqual(
            [(f.kind, f.payment_id) for f in run.findings], [(COULD_NOT_CHECK, "111")]
        )

    def test_a_token_that_failed_is_not_asked_for_again(self):
        """Once per run, the failure included"""
        self.accounts.require_access_token.side_effect = ConflictException("no account")

        self._run(_check(), _check(registration_id=51))

        self.accounts.require_access_token.assert_called_once_with(company_id=10)

    def test_it_never_writes_anything(self):
        """The lists (a), (b) and (c) only check: no refund, no change of a registration"""
        self.client.get_payment.return_value = {"id": 111, "status": "refunded"}

        self._run(_check(), _check(registration_id=51, refund_status=RefundStatus.FAILED))

        self.client.refund_payment.assert_not_called()
        self.accounts.refund.assert_not_called()
        self.assertEqual(
            [name for name in self.repo.method_calls if not name[0].startswith("list_")], []
        )
