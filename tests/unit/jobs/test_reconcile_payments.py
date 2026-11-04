"""
@module: test_reconcile_payments
"""

from unittest import TestCase
from unittest.mock import MagicMock, patch

from application.services.payment_reconciliation_service import Finding, Reconciliation
from jobs import reconcile_payments


class TestReconcilePaymentsJob(TestCase):
    """The command of the daily reconciliation and its exit code"""

    def setUp(self):
        shared = patch.object(reconcile_payments.DbUtils, "shared").start()
        shared.return_value.__enter__.return_value = None
        patch.object(reconcile_payments.logging, "basicConfig").start()
        self.service = MagicMock()
        patch.object(
            reconcile_payments, "PaymentReconciliationService", return_value=self.service
        ).start()
        self.addCleanup(patch.stopall)

    def test_it_exits_0_and_writes_a_summary_when_everything_matches(self):
        """No findings"""
        self.service.reconcile.return_value = Reconciliation(checked=12, findings=[], truncated=False)

        with self.assertLogs("jobs.reconcile_payments", "INFO") as logs:
            code = reconcile_payments.main([])

        self.assertEqual(code, 0)
        self.assertIn("12 registration(s) checked, nothing found", logs.output[0])

    def test_it_exits_1_when_there_is_any_finding(self):
        """So the run of the scheduler fails and the owner is warned"""
        self.service.reconcile.return_value = Reconciliation(
            checked=12, findings=[Finding("refund_failed", 50, 30, "111")], truncated=False
        )

        with self.assertLogs("jobs.reconcile_payments", "ERROR") as logs:
            code = reconcile_payments.main([])

        self.assertEqual(code, 1)
        self.assertIn("12 registration(s) checked, 1 finding(s)", logs.output[0])

    def test_it_exits_1_when_the_run_itself_fails(self):
        """The database down is not a clean day"""
        self.service.reconcile.side_effect = RuntimeError("db down")

        with self.assertLogs("jobs.reconcile_payments", "ERROR"):
            self.assertEqual(reconcile_payments.main([]), 1)

    def test_a_run_cut_short_by_the_limit_says_so(self):
        """The older ones were not checked"""
        self.service.reconcile.return_value = Reconciliation(checked=200, findings=[], truncated=True)

        with self.assertLogs("jobs.reconcile_payments", "WARNING") as logs:
            reconcile_payments.main([])

        self.assertIn("limit of the run was reached", logs.output[0])
