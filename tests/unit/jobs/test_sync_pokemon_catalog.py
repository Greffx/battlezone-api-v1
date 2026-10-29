"""
@module: test_sync_pokemon_catalog
"""

import os
import subprocess
import sys
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch

from application.domain.enums.catalog_sync_outcome import CatalogSyncOutcome
from jobs import sync_pokemon_catalog
from utils.exceptions.common_exceptions import RepositoryException

JOB = "jobs.sync_pokemon_catalog"


@patch(f"{JOB}.logging.basicConfig")
@patch(f"{JOB}.CardsRepository")
@patch(f"{JOB}.CardCatalogService")
@patch(f"{JOB}.DbUtils.connect")
class TestSyncPokemonCatalogJob(TestCase):
    """The command line of the catalog job"""

    def test_it_runs_the_service_on_a_connection_of_its_own_and_closes_it(
        self, mock_connect, mock_service, mock_repository, unused_logging
    ):
        """Exit 0, the repository is built on that connection, and the connection is closed"""
        mock_service.return_value.sync.return_value = CatalogSyncOutcome.SYNCED

        self.assertEqual(sync_pokemon_catalog.main([]), 0)

        mock_repository.assert_called_once_with(mock_connect.return_value)
        mock_service.assert_called_once_with(repo=mock_repository.return_value)
        mock_service.return_value.sync.assert_called_once_with(force=False)
        mock_connect.return_value.close.assert_called_once()

    def test_force_is_passed_on(self, mock_connect, mock_service, unused_repository, unused_log):
        """--force reaches the service"""
        mock_service.return_value.sync.return_value = CatalogSyncOutcome.SYNCED

        sync_pokemon_catalog.main(["--force"])

        mock_service.return_value.sync.assert_called_once_with(force=True)
        mock_connect.return_value.close.assert_called_once()

    def test_a_recent_catalog_or_a_busy_lock_is_not_a_failure(
        self, unused_connect, mock_service, unused_repository, unused_log
    ):
        """Cron must not report the days the job has nothing to do"""
        for outcome in (CatalogSyncOutcome.UP_TO_DATE, CatalogSyncOutcome.BUSY):
            with self.subTest(outcome=outcome):
                mock_service.return_value.sync.return_value = outcome

                self.assertEqual(sync_pokemon_catalog.main([]), 0)

    def test_a_failure_exits_with_1_and_still_closes_the_connection(
        self, mock_connect, mock_service, unused_repository, unused_log
    ):
        """Whatever failed"""
        mock_service.return_value.sync.side_effect = RepositoryException("boom")

        with self.assertLogs(JOB, "ERROR") as logs:
            self.assertEqual(sync_pokemon_catalog.main([]), 1)

        self.assertIn("boom", logs.output[0])
        mock_connect.return_value.close.assert_called_once()

    def test_the_script_runs_from_the_command_line_with_no_pythonpath(self, *unused):
        """As cron runs it: the file path, from any folder, finding the packages of
        src by itself (--help stops before the database)"""
        root = Path(__file__).resolve().parents[3]
        env = {key: value for key, value in os.environ.items() if key != "PYTHONPATH"}

        done = subprocess.run(
            [sys.executable, str(root / "src/jobs/sync_pokemon_catalog.py"), "--help"],
            cwd=root.parent, env=env, capture_output=True, text=True, timeout=60, check=False,
        )

        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("--force", done.stdout)
        self.assertIn("Synchronize the Pok", done.stdout)
        self.assertIn("synchronize even if the last one is recent", done.stdout)

    def test_no_connection_is_nothing_to_close(
        self, mock_connect, mock_service, unused_repository, unused_log
    ):
        """The database down: exit 1, and no close of a connection that never was"""
        mock_connect.side_effect = RepositoryException("down")

        self.assertEqual(sync_pokemon_catalog.main([]), 1)

        mock_service.assert_not_called()
        mock_connect.return_value.close.assert_not_called()
