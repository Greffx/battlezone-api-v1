"""
@module: test_payment_reconciliation_service
"""

from unittest import TestCase
from unittest.mock import MagicMock

import requests

from application.domain.enums.refund_status import RefundStatus
from application.domain.enums.registration_status import RegistrationStatus
from application.domain.models.payment_check import PaymentCheck
from application.services.payment_reconciliation_service import (
    APPROVED_ON_CANCELLED,
    CONFIRMED_WITHOUT_PAYMENT,
    COULD_NOT_CHECK,
    PAYMENT_NOT_APPROVED,
    REFUND_FAILED,
    PaymentReconciliationService,
)
from utils.exceptions.common_exceptions import ConflictException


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
    """The daily conference: it reads, compares and reports, and changes nothing"""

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

    def _run(self, *checks: PaymentCheck, **kwargs):
        self.repo.list_payment_checks.return_value = list(checks)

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
        run = self._run(_check(refund_status=RefundStatus.FAILED, status=RegistrationStatus.CANCELLED))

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

        with self.assertLogs("application.services.payment_reconciliation_service", "ERROR") as logs:
            self._run(_check())

        self.assertEqual(
            logs.output[0].split(":", 2)[2],
            "Reconciliation finding: type=payment_not_approved registration=50 "
            "tournament=30 payment=111",
        )
        self.assertNotIn("STORE-token", logs.output[0])

    def test_the_window_and_the_limit_bound_the_query_and_a_full_page_says_so(self):
        """60 days, at most `limit` registrations; reaching the limit is reported"""
        run = self._run(_check(), _check(registration_id=51), limit=2)

        kwargs = self.repo.list_payment_checks.call_args.kwargs
        self.assertEqual(kwargs["limit"], 2)
        self.assertTrue(run.truncated)
        self.assertEqual((kwargs["since"].year > 2000), True)

    def test_it_never_writes_anything(self):
        """It only checks: no refund, no change of a registration"""
        self.client.get_payment.return_value = {"id": 111, "status": "refunded"}

        self._run(_check(), _check(registration_id=51, refund_status=RefundStatus.FAILED))

        self.client.refund_payment.assert_not_called()
        self.accounts.refund.assert_not_called()
        self.assertEqual(
            [name for name in self.repo.method_calls if not name[0].startswith("list_")], []
        )
