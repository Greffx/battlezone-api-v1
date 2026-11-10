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
        self.service.reconcile.return_value = Reconciliation(checked=12, findings=[])

        with self.assertLogs("jobs.reconcile_payments", "INFO") as logs:
            code = reconcile_payments.main([])

        self.assertEqual(code, 0)
        self.assertIn("12 registration(s) checked, nothing found", logs.output[0])

    def test_it_exits_1_when_there_is_any_finding(self):
        """So the run of the scheduler fails and the owner is warned"""
        self.service.reconcile.return_value = Reconciliation(
            checked=12, findings=[Finding("refund_failed", 50, 30, "111")]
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

    def test_a_run_cut_short_by_the_limit_fails_and_says_how_many_were_left_out(self):
        """The older ones were not checked: a green run would say they were"""
        self.service.reconcile.return_value = Reconciliation(
            checked=200, findings=[], unchecked=5
        )

        with self.assertLogs("jobs.reconcile_payments", "ERROR") as logs:
            code = reconcile_payments.main([])

        self.assertEqual(code, 1)
        self.assertEqual(len(logs.output), 1)
        self.assertIn("cobertura parcial, 5 inscrições não conferidas", logs.output[0])

    def test_a_cut_run_with_findings_says_both_and_exits_1(self):
        """Neither message hides the other"""
        self.service.reconcile.return_value = Reconciliation(
            checked=200, findings=[Finding("refund_failed", 50, 30, "111")], unchecked=2
        )

        with self.assertLogs("jobs.reconcile_payments", "ERROR") as logs:
            code = reconcile_payments.main([])

        self.assertEqual(code, 1)
        self.assertEqual(len(logs.output), 2)
        self.assertIn("cobertura parcial, 2 inscrições não conferidas", logs.output[0])
        self.assertIn("200 registration(s) checked, 1 finding(s)", logs.output[1])

    def test_a_clean_run_writes_an_info_summary_and_no_error(self):
        """The summary of nothing found is not an error line"""
        self.service.reconcile.return_value = Reconciliation(checked=3, findings=[])

        with self.assertLogs("jobs.reconcile_payments", "INFO") as logs:
            reconcile_payments.main([])

        self.assertEqual([record.levelname for record in logs.records], ["INFO"])

    def test_a_clean_run_says_how_many_duplicate_payments_it_refunded(self):
        """A refunded duplicate is no finding: the run is green and the summary counts it"""
        self.service.reconcile.return_value = Reconciliation(checked=3, findings=[], refunded=2)

        with self.assertLogs("jobs.reconcile_payments", "INFO") as logs:
            code = reconcile_payments.main([])

        self.assertEqual(code, 0)
        self.assertIn("3 registration(s) checked, nothing found (2 duplicate(s) refunded)", logs.output[0])

    def test_the_command_takes_no_argument(self):
        """The arguments are parsed: a stray one is refused"""
        with self.assertRaises(SystemExit):
            reconcile_payments.main(["--limit", "5"])

    def test_the_run_is_made_inside_the_shared_connection(self):
        """The connection is opened for the run and closed after it"""
        self.service.reconcile.return_value = Reconciliation(checked=0, findings=[])
        shared = reconcile_payments.DbUtils.shared

        reconcile_payments.main([])

        shared.assert_called_once_with()
        shared.return_value.__enter__.assert_called_once()
        shared.return_value.__exit__.assert_called_once()
