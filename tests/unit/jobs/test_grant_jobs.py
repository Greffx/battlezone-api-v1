"""
@module: test_grant_jobs

The command lines of the achievements job and of the yearly award.
"""

import os
import subprocess
import sys
from pathlib import Path
from unittest import TestCase
from unittest.mock import MagicMock, patch

from application.domain.models.achievement_rule import UnlockedItem
from application.domain.models.ranking_entry import RankingEntry
from application.services.annual_awards_service import AnnualAwardRun
from jobs import grant_achievements, grant_annual_award
from utils.exceptions.common_exceptions import ConflictException, RepositoryException

ACHIEVEMENTS = "jobs.grant_achievements"
AWARD = "jobs.grant_annual_award"


@patch(f"{ACHIEVEMENTS}.logging.basicConfig")
@patch(f"{ACHIEVEMENTS}.AchievementsService")
@patch(f"{ACHIEVEMENTS}.DbUtils.shared")
class TestGrantAchievementsJob(TestCase):
    """python src/jobs/grant_achievements.py"""

    def test_it_counts_everybody_on_one_connection_and_exits_0(
        self, mock_shared, mock_service, unused_logging
    ):
        """grant_everyone inside the shared scope, which is closed after"""
        mock_service.return_value.grant_everyone.return_value = [MagicMock()]

        with self.assertLogs("jobs.grant_achievements", "INFO") as logs:
            self.assertEqual(grant_achievements.main([]), 0)

        mock_service.return_value.grant_everyone.assert_called_once_with()
        mock_shared.return_value.__exit__.assert_called_once()
        self.assertIn("1 item(s) given", logs.output[0])

    def test_a_failure_exits_with_1(self, mock_shared, mock_service, unused_logging):
        """The database failed: exit 1 and the connection is given back"""
        mock_service.return_value.grant_everyone.side_effect = RepositoryException("down")

        with self.assertLogs("jobs.grant_achievements", "ERROR"):
            self.assertEqual(grant_achievements.main([]), 1)

        mock_shared.return_value.__exit__.assert_called_once()

    def test_the_script_runs_from_the_command_line_with_no_pythonpath(self, *unused_mocks):
        """As it is run by hand after the deploy (--help stops before the database)"""
        root = Path(__file__).resolve().parents[3]
        env = {key: value for key, value in os.environ.items() if key != "PYTHONPATH"}

        done = subprocess.run(
            [sys.executable, str(root / "src/jobs/grant_achievements.py"), "--help"],
            cwd=root.parent,
            env=env,
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )

        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("achievements", done.stdout)


def _run(**overrides) -> AnnualAwardRun:
    """What the service answers after a run."""
    data = {
        "year": 2026,
        "dry_run": False,
        "winners": [RankingEntry(position=1, player_id=7, name="Ash", score=900, wins=3)],
        "granted": [
            UnlockedItem(player_id=7, user_id=70, item_id=1, slug="award-frame", name="C")
        ],
        "notified": [7],
    }
    data.update(overrides)
    return AnnualAwardRun(**data)


@patch(f"{AWARD}.logging.basicConfig")
@patch(f"{AWARD}.AnnualAwardsService")
@patch(f"{AWARD}.DbUtils.shared")
class TestGrantAnnualAwardJob(TestCase):
    """python src/jobs/grant_annual_award.py --year 2026 [--dry-run]"""

    def test_it_runs_the_year_and_prints_what_it_did(self, unused_shared, mock_service, unused_log):
        """Exit 0, the year goes to the service and the winner is printed"""
        mock_service.return_value.run.return_value = _run()

        with patch("builtins.print") as printed:
            self.assertEqual(grant_annual_award.main(["--year", "2026"]), 0)

        mock_service.return_value.run.assert_called_once_with(2026, dry_run=False)
        text = " ".join(str(call.args) for call in printed.call_args_list)
        self.assertIn("player 7 Ash", text)
        self.assertIn("award-frame", text)
        self.assertIn("notified players: [7]", text)

    def test_a_dry_run_is_passed_on_and_said(self, unused_shared, mock_service, unused_log):
        """--dry-run reaches the service and the output says nothing was written"""
        mock_service.return_value.run.return_value = _run(dry_run=True, notified=[])

        with patch("builtins.print") as printed:
            self.assertEqual(grant_annual_award.main(["--year", "2026", "--dry-run"]), 0)

        mock_service.return_value.run.assert_called_once_with(2026, dry_run=True)
        self.assertIn("DRY RUN", str(printed.call_args_list[0]))

    def test_outside_the_window_it_exits_with_1(self, unused_shared, mock_service, unused_log):
        """The refusal of the service is exit 1 and a line in the log"""
        mock_service.return_value.run.side_effect = ConflictException(
            "The award of 2026 is handed out from 18/12/2026 to 31/12/2026."
        )

        with self.assertLogs("jobs.grant_annual_award", "ERROR") as logs:
            self.assertEqual(grant_annual_award.main(["--year", "2026"]), 1)

        self.assertIn("Refused", logs.output[0])

    def test_a_failure_exits_with_1(self, mock_shared, mock_service, unused_log):
        """The database failed: exit 1 and the connection is given back"""
        mock_service.return_value.run.side_effect = RepositoryException("down")

        with self.assertLogs("jobs.grant_annual_award", "ERROR"):
            self.assertEqual(grant_annual_award.main(["--year", "2026"]), 1)

        mock_shared.return_value.__exit__.assert_called_once()

    def test_the_year_is_required(self, *unused_mocks):
        """No year, no run: argparse exits 2"""
        with self.assertRaises(SystemExit) as stop, patch("sys.stderr"):
            grant_annual_award.main([])

        self.assertEqual(stop.exception.code, 2)
