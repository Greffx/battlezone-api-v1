"""
@module: test_workflow

The pipeline file: the daily reconciliation is scheduled at 06:00 of Brasília (09:00 UTC), and
the scheduled run must not test, migrate or deploy.
"""

import re
from pathlib import Path
from unittest import TestCase

WORKFLOW = Path(__file__).resolve().parents[3] / ".github/workflows/workflow.yml"


class TestWorkflow(TestCase):
    """workflow.yml"""

    def setUp(self):
        self.text = WORKFLOW.read_text(encoding="utf-8")

    def _job(self, name: str) -> str:
        """The text of one job of the file."""
        found = re.search(rf"^  {name}:\n(.*?)(?=^  [A-Z]+:\n|\Z)", self.text, re.S | re.M)
        self.assertIsNotNone(found, name)

        return found.group(1)

    def test_it_is_scheduled_once_a_day_at_06h_of_brasilia(self):
        """09:00 UTC"""
        self.assertIn("  schedule:\n    - cron: \"0 9 * * *\"", self.text)

    def test_the_scheduled_run_only_reconciles(self):
        """Test, migration and deploy are for a push; the reconciliation is for the schedule"""
        for name in ("TEST", "MIGRATION", "DEPLOY"):
            with self.subTest(job=name):
                self.assertIn("github.event_name == 'push'", self._job(name))

        reconcile = self._job("RECONCILE")
        self.assertIn("if: github.event_name == 'schedule'", reconcile)
        self.assertIn("src/jobs/reconcile_payments.py", reconcile)
