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
@patch(f"{JOB}.RegistrationsRepository")
@patch(f"{JOB}.RegistrationsService")
@patch(f"{JOB}.DbUtils.connect")
class TestAdvanceWaitlistsJob(TestCase):
    """The command line of the waitlist job"""

    def test_it_runs_the_service_on_a_connection_of_its_own_and_closes_it(
        self, mock_connect, mock_service, mock_repository, unused_logging
    ):
        """Exit 0, the repository is built on that connection, and the connection is closed"""
        mock_service.return_value.advance_waitlists.return_value = WaitlistRun(2, 1, 1, 0)

        with self.assertLogs(JOB, "INFO") as logs:
            self.assertEqual(advance_waitlists.main([]), 0)

        mock_repository.assert_called_once_with(mock_connect.return_value)
        mock_service.assert_called_once_with(repo=mock_repository.return_value)
        mock_connect.return_value.close.assert_called_once()
        self.assertIn("2 tournament(s), 1 offer(s) made, 1 offer(s) expired, 0 failed", logs.output[0])

    def test_a_run_with_nothing_to_do_writes_nothing(
        self, unused_connect, mock_service, unused_repository, unused_log
    ):
        """Every minute of every day: an idle run must not grow the log"""
        mock_service.return_value.advance_waitlists.return_value = WaitlistRun(3, 0, 0, 0)

        with self.assertNoLogs(JOB, "INFO"):
            self.assertEqual(advance_waitlists.main([]), 0)

    def test_a_busy_lock_is_not_a_failure(
        self, mock_connect, mock_service, unused_repository, unused_log
    ):
        """Another run holds the lock: exit 0 and the connection is still closed"""
        mock_service.return_value.advance_waitlists.return_value = None

        self.assertEqual(advance_waitlists.main([]), 0)

        mock_connect.return_value.close.assert_called_once()

    def test_a_tournament_that_failed_exits_with_1(
        self, unused_connect, mock_service, unused_repository, unused_log
    ):
        """The others moved, but cron must see that one did not"""
        mock_service.return_value.advance_waitlists.return_value = WaitlistRun(2, 1, 0, 1)

        self.assertEqual(advance_waitlists.main([]), 1)

    def test_a_failure_exits_with_1_and_still_closes_the_connection(
        self, mock_connect, mock_service, unused_repository, unused_log
    ):
        """Whatever failed"""
        mock_service.return_value.advance_waitlists.side_effect = RepositoryException("boom")

        with self.assertLogs(JOB, "ERROR") as logs:
            self.assertEqual(advance_waitlists.main([]), 1)

        self.assertIn("boom", logs.output[0])
        mock_connect.return_value.close.assert_called_once()

    def test_no_connection_is_nothing_to_close(
        self, mock_connect, mock_service, unused_repository, unused_log
    ):
        """The database down: exit 1, and no close of a connection that never was"""
        mock_connect.side_effect = RepositoryException("down")

        self.assertEqual(advance_waitlists.main([]), 1)

        mock_service.assert_not_called()
        mock_connect.return_value.close.assert_not_called()

    def test_the_script_runs_from_the_command_line_with_no_pythonpath(self, *unused):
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
