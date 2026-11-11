"""
@module: test_sync_card_catalogs
"""

import os
import subprocess
import sys
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch

from application.domain.enums.card_game import CardGame
from application.domain.enums.catalog_sync_outcome import CatalogSyncOutcome
from jobs import sync_card_catalogs
from utils.exceptions.common_exceptions import RepositoryException

JOB = "jobs.sync_card_catalogs"
ALL = [game.value for game in CardGame]


def _outcomes(outcome: CatalogSyncOutcome, games=tuple(CardGame)) -> dict:
    """What the service answers: the same outcome for these games."""
    return {game: outcome for game in games}


@patch(f"{JOB}.logging.basicConfig")
@patch(f"{JOB}.CardsRepository")
@patch(f"{JOB}.CardCatalogService")
@patch(f"{JOB}.DbUtils.connect")
class TestSyncCardCatalogsJob(TestCase):
    """The command line of the catalog job"""

    def test_it_runs_the_service_on_a_connection_of_its_own_and_closes_it(
        self, mock_connect, mock_service, mock_repository, unused_logging
    ):
        """Exit 0, the repository is built on that connection, every game is asked for, and
        the connection is closed"""
        mock_service.return_value.sync.return_value = _outcomes(CatalogSyncOutcome.SYNCED)

        self.assertEqual(sync_card_catalogs.main([]), 0)

        mock_repository.assert_called_once_with(mock_connect.return_value)
        mock_service.assert_called_once_with(repo=mock_repository.return_value)
        mock_service.return_value.sync.assert_called_once_with(force=False, games=list(CardGame))
        mock_connect.return_value.close.assert_called_once()

    def test_force_is_passed_on(self, mock_connect, mock_service, unused_repository, unused_log):
        """--force reaches the service"""
        mock_service.return_value.sync.return_value = _outcomes(CatalogSyncOutcome.SYNCED)

        sync_card_catalogs.main(["--force"])

        mock_service.return_value.sync.assert_called_once_with(force=True, games=list(CardGame))
        mock_connect.return_value.close.assert_called_once()

    def test_game_limits_the_run_to_the_games_named(
        self, unused_connect, mock_service, unused_repository, unused_log
    ):
        """--game magic --game yugioh, in the order typed"""
        mock_service.return_value.sync.return_value = _outcomes(
            CatalogSyncOutcome.SYNCED, (CardGame.MAGIC, CardGame.YUGIOH)
        )

        self.assertEqual(sync_card_catalogs.main(["--game", "magic", "--game", "yugioh"]), 0)

        mock_service.return_value.sync.assert_called_once_with(
            force=False, games=[CardGame.MAGIC, CardGame.YUGIOH]
        )

    def test_a_game_that_does_not_exist_is_refused_before_anything_runs(
        self, mock_connect, mock_service, unused_repository, unused_log
    ):
        """argparse stops it with exit code 2"""
        with self.assertRaises(SystemExit) as stopped, patch("sys.stderr"):
            sync_card_catalogs.main(["--game", "chess"])

        self.assertEqual(stopped.exception.code, 2)
        mock_connect.assert_not_called()
        mock_service.assert_not_called()

    def test_a_recent_catalog_is_not_a_failure(
        self, unused_connect, mock_service, unused_repository, unused_log
    ):
        """Cron must not report the days the job has nothing to do"""
        for outcome in (CatalogSyncOutcome.UP_TO_DATE, CatalogSyncOutcome.SYNCED):
            with self.subTest(outcome=outcome):
                mock_service.return_value.sync.return_value = _outcomes(outcome)

                self.assertEqual(sync_card_catalogs.main([]), 0)

    def test_a_busy_lock_is_exit_1_alone_or_with_games_that_synced(
        self, unused_connect, mock_service, unused_repository, unused_log
    ):
        """A game held by another run is a run stuck, if it is the one of yesterday: cron sees
        it, and the game is tried again on the next run"""
        mixed = _outcomes(CatalogSyncOutcome.SYNCED)
        mixed[CardGame.YUGIOH] = CatalogSyncOutcome.BUSY

        for outcomes in (_outcomes(CatalogSyncOutcome.BUSY, (CardGame.MAGIC,)), mixed):
            with self.subTest(games=len(outcomes)):
                mock_service.return_value.sync.return_value = outcomes

                self.assertEqual(sync_card_catalogs.main([]), 1)

    def test_one_game_that_failed_is_exit_1_even_if_the_others_synced(
        self, mock_connect, mock_service, unused_repository, unused_log
    ):
        """That game is tried again on the next run; cron sees the failure"""
        outcomes = _outcomes(CatalogSyncOutcome.SYNCED)
        outcomes[CardGame.LORCANA] = CatalogSyncOutcome.FAILED
        mock_service.return_value.sync.return_value = outcomes

        with self.assertLogs(JOB, "INFO") as logs:
            self.assertEqual(sync_card_catalogs.main([]), 1)

        self.assertIn("lorcana failed", logs.output[0])
        self.assertIn("magic synced", logs.output[0])
        mock_connect.return_value.close.assert_called_once()

    def test_a_failure_exits_with_1_and_still_closes_the_connection(
        self, mock_connect, mock_service, unused_repository, unused_log
    ):
        """Whatever failed outside the games"""
        mock_service.return_value.sync.side_effect = RepositoryException("boom")

        with self.assertLogs(JOB, "ERROR") as logs:
            self.assertEqual(sync_card_catalogs.main([]), 1)

        self.assertIn("boom", logs.output[0])
        mock_connect.return_value.close.assert_called_once()

    def test_the_script_runs_from_the_command_line_with_no_pythonpath(self, *unused_mocks):
        """As cron runs it: the file path, from any folder, finding the packages of
        src by itself (--help stops before the database)"""
        root = Path(__file__).resolve().parents[3]
        env = {key: value for key, value in os.environ.items() if key != "PYTHONPATH"}

        done = subprocess.run(
            [sys.executable, str(root / "src/jobs/sync_card_catalogs.py"), "--help"],
            cwd=root.parent, env=env, capture_output=True, text=True, timeout=60, check=False,
        )

        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("--force", done.stdout)
        self.assertIn("--game", done.stdout)
        self.assertIn("Synchronize the card catalogs", done.stdout)
        self.assertIn("synchronize even if the last one is recent", done.stdout)
        self.assertIn("synchronize only this game", done.stdout)

        for game in ALL:
            self.assertIn(game, done.stdout)

    def test_no_connection_is_nothing_to_close(
        self, mock_connect, mock_service, unused_repository, unused_log
    ):
        """The database down: exit 1, and no close of a connection that never was"""
        mock_connect.side_effect = RepositoryException("down")

        self.assertEqual(sync_card_catalogs.main([]), 1)

        mock_service.assert_not_called()
        mock_connect.return_value.close.assert_not_called()

    def test_a_game_held_by_another_run_is_in_the_log_as_busy(
        self, unused_connect, mock_service, unused_repository, unused_log
    ):
        """The text cron keeps: "Done: magic busy" (and the exit code is 1)"""
        outcomes = _outcomes(CatalogSyncOutcome.SYNCED)
        outcomes[CardGame.MAGIC] = CatalogSyncOutcome.BUSY
        mock_service.return_value.sync.return_value = outcomes

        with self.assertLogs(JOB, "INFO") as logs:
            self.assertEqual(sync_card_catalogs.main([]), 1)

        self.assertIn("Done: ", logs.output[0])
        self.assertIn("magic busy", logs.output[0])
        self.assertIn("pokemon synced", logs.output[0])
