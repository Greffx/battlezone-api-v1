"""
@module: test_advance_waitlists
"""

import os
import subprocess
import sys
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch

from application.services.registrations_service import WaitlistRun
from jobs import advance_waitlists
from utils.exceptions.common_exceptions import RepositoryException

JOB = "jobs.advance_waitlists"


@patch(f"{JOB}.logging.basicConfig")
@patch(f"{JOB}.RegistrationsService")
@patch(f"{JOB}.DbUtils.shared")
class TestAdvanceWaitlistsJob(TestCase):
    """The command line of the waitlist job"""

    def test_it_runs_the_service_on_one_shared_connection_and_gives_it_back(
        self, mock_shared, mock_service, unused_logging
    ):
        """Exit 0, the service is built inside the shared scope, which ends after the run"""
        order = []
        mock_shared.return_value.__enter__.side_effect = lambda: order.append("open")
        mock_shared.return_value.__exit__.side_effect = lambda *_: order.append("close")
        mock_service.side_effect = lambda: order.append("service") or mock_service.return_value
        mock_service.return_value.advance_waitlists.return_value = WaitlistRun(2, 1, 1, 0, 3)

        with self.assertLogs(JOB, "INFO") as logs:
            self.assertEqual(advance_waitlists.main([]), 0)

        self.assertEqual(order, ["open", "service", "close"])
        self.assertIn(
            "2 tournament(s), 1 offer(s) made, 1 offer(s) expired, 3 checkout(s) abandoned, "
            "0 failed",
            logs.output[0],
        )

    def test_a_run_with_nothing_to_do_writes_nothing(
        self, unused_shared, mock_service, unused_log
    ):
        """Every minute of every day: an idle run must not grow the log"""
        mock_service.return_value.advance_waitlists.return_value = WaitlistRun(3, 0, 0, 0)

        with self.assertNoLogs(JOB, "INFO"):
            self.assertEqual(advance_waitlists.main([]), 0)

    def test_an_abandoned_checkout_alone_is_worth_a_line(
        self, unused_shared, mock_service, unused_log
    ):
        """Nothing offered nor expired, but a checkout let go: the log says so"""
        mock_service.return_value.advance_waitlists.return_value = WaitlistRun(3, 0, 0, 0, 1)

        with self.assertLogs(JOB, "INFO"):
            self.assertEqual(advance_waitlists.main([]), 0)

    def test_what_expired_or_failed_is_worth_a_line_and_idle_runs_are_not(
        self, unused_shared, mock_service, unused_log
    ):
        """Each number alone breaks the silence; all of them at zero keep it"""
        for run in (
            WaitlistRun(1, 0, 1, 0), WaitlistRun(1, 1, 0, 0), WaitlistRun(1, 0, 0, 0, 1)
        ):
            with self.subTest(run=run):
                mock_service.return_value.advance_waitlists.return_value = run

                with self.assertLogs(JOB, "INFO"):
                    self.assertEqual(advance_waitlists.main([]), 0)

        mock_service.return_value.advance_waitlists.return_value = WaitlistRun(1, 0, 0, 1)

        with self.assertLogs(JOB, "INFO"):
            self.assertEqual(advance_waitlists.main([]), 1)

    def test_a_busy_lock_is_not_a_failure(self, mock_shared, mock_service, unused_log):
        """Another run holds the lock: exit 0 and the connection is still given back"""
        mock_service.return_value.advance_waitlists.return_value = None

        self.assertEqual(advance_waitlists.main([]), 0)

        mock_shared.return_value.__exit__.assert_called_once()

    def test_a_tournament_that_failed_exits_with_1(
        self, unused_shared, mock_service, unused_log
    ):
        """The others moved, but cron must see that one did not"""
        mock_service.return_value.advance_waitlists.return_value = WaitlistRun(2, 1, 0, 1)

        self.assertEqual(advance_waitlists.main([]), 1)

    def test_a_failure_exits_with_1_and_still_gives_the_connection_back(
        self, mock_shared, mock_service, unused_log
    ):
        """Whatever failed"""
        mock_service.return_value.advance_waitlists.side_effect = RepositoryException("boom")

        with self.assertLogs(JOB, "ERROR") as logs:
            self.assertEqual(advance_waitlists.main([]), 1)

        self.assertIn("boom", logs.output[0])
        mock_shared.return_value.__exit__.assert_called_once()

    def test_the_database_down_exits_with_1(self, unused_shared, mock_service, unused_log):
        """The first connection fails inside the service: exit 1 and nothing else runs"""
        mock_service.side_effect = RepositoryException("down")

        self.assertEqual(advance_waitlists.main([]), 1)

    def test_the_script_runs_from_the_command_line_with_no_pythonpath(self, *unused_mocks):
        """As cron runs it: the file path, from any folder, finding the packages of
        src by itself (--help stops before the database)"""
        root = Path(__file__).resolve().parents[3]
        env = {key: value for key, value in os.environ.items() if key != "PYTHONPATH"}

        done = subprocess.run(
            [sys.executable, str(root / "src/jobs/advance_waitlists.py"), "--help"],
            cwd=root.parent, env=env, capture_output=True, text=True, timeout=60, check=False,
        )

        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("Advance the waitlists", done.stdout)
