"""
@module: test_list_flagged_content

The command line of the read only listing of stored names and pictures the filters refuse.
"""

# pylint: disable=protected-access
# the line writer of the job is tested on its own

import os
import subprocess
import sys
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch

from application.domain.models.flagged_item import FlaggedItem
from jobs import list_flagged_content
from utils.exceptions.common_exceptions import ExternalServiceException, RepositoryException

JOB = "jobs.list_flagged_content"

NAME = FlaggedItem(kind="company", ref=4, value="Loja do Hitler", reason="nazism")
IMAGE = FlaggedItem(
    kind="player_image", ref=9, value="players/9.png", reason="BUTTOCKS_EXPOSED 0.81"
)


@patch(f"{JOB}.logging.basicConfig")
@patch(f"{JOB}.FlaggedContentService")
@patch(f"{JOB}.DbUtils.shared")
class TestListFlaggedContentJob(TestCase):
    """python src/jobs/list_flagged_content.py [--names]"""

    def test_it_prints_one_line_per_item_and_exits_0(self, mock_shared, mock_service, unused_log):
        """kind, id, the name or path, and the reason, separated by tabs"""
        mock_service.return_value.list_flagged_names.return_value = iter([NAME])
        mock_service.return_value.list_flagged_images.return_value = iter([IMAGE])

        with patch("builtins.print") as printed:
            self.assertEqual(list_flagged_content.main([]), 0)

        self.assertEqual(
            [call.args[0] for call in printed.call_args_list],
            [
                'company\t4\t"Loja do Hitler"\tnazism',
                'player_image\t9\t"players/9.png"\tBUTTOCKS_EXPOSED 0.81',
            ],
        )
        mock_shared.return_value.__exit__.assert_called_once()

    def test_a_name_with_a_tab_or_a_break_stays_on_its_line(
        self, unused_shared, mock_service, unused_log
    ):
        tricky = FlaggedItem(kind="user", ref=1, value="a\tb\nc", reason="racism")
        mock_service.return_value.list_flagged_names.return_value = iter([tricky])
        mock_service.return_value.list_flagged_images.return_value = iter([])

        with patch("builtins.print") as printed:
            list_flagged_content.main([])

        (line,) = [call.args[0] for call in printed.call_args_list]
        self.assertEqual(line, 'user\t1\t"a\\tb\\nc"\tracism')

    def test_a_text_direction_override_is_written_out_and_does_not_turn_the_line(
        self, unused_shared, mock_service, unused_log
    ):
        tricky = FlaggedItem(kind="user", ref=1, value="Hi\u202etler\u2028x", reason="nazism")
        mock_service.return_value.list_flagged_names.return_value = iter([tricky])
        mock_service.return_value.list_flagged_images.return_value = iter([])

        with patch("builtins.print") as printed:
            list_flagged_content.main([])

        (line,) = [call.args[0] for call in printed.call_args_list]
        self.assertEqual(line, 'user\t1\t"Hi\\u202etler\\u2028x"\tnazism')
        self.assertNotIn("\u202e", line)
        self.assertNotIn("\u2028", line)

    def test_every_character_that_bends_a_line_is_written_out_with_four_digits(self, *_unused):
        bent = {
            "paragraph separator": ("a\u2029b", "a\\u2029b"),
            "line separator": ("a\u2028b", "a\\u2028b"),
            "next line": ("a\x85b", "a\\u0085b"),
            "delete": ("a\x7fb", "a\\u007fb"),
            "bidi override": ("a\u202eb", "a\\u202eb"),
            "zero width space": ("a\u200bb", "a\\u200bb"),
            "backspace": ("a\x08b", "a\\bb"),
        }

        for label, (raw, written) in bent.items():
            with self.subTest(label):
                line = list_flagged_content._line(
                    FlaggedItem(kind="user", ref=1, value=raw, reason="nazism")
                )

                self.assertEqual(line.split("\t")[2], '"' + written + '"')

    def test_a_character_below_the_first_page_keeps_its_four_digits(self, *_unused):
        """The format is four digits, not two: U+0085 is \\u0085 and never \\u85"""
        line = list_flagged_content._line(
            FlaggedItem(kind="user", ref=1, value="\x85", reason="nazism")
        )

        self.assertIn("\\u0085", line)

    def test_names_only_does_not_read_a_picture(self, unused_shared, mock_service, unused_log):
        mock_service.return_value.list_flagged_names.return_value = iter([NAME])

        with patch("builtins.print"):
            self.assertEqual(list_flagged_content.main(["--names"]), 0)

        mock_service.return_value.list_flagged_images.assert_not_called()

    def test_it_writes_nothing(self, unused_shared, mock_service, unused_log):
        """Only the two listing calls exist on the service: nothing to change, delete or warn"""
        mock_service.return_value.list_flagged_names.return_value = iter([NAME])
        mock_service.return_value.list_flagged_images.return_value = iter([IMAGE])

        with patch("builtins.print"):
            list_flagged_content.main([])

        self.assertEqual(
            sorted(call[0] for call in mock_service.return_value.method_calls),
            ["list_flagged_images", "list_flagged_names"],
        )

    def test_a_failure_of_the_database_exits_with_1(self, mock_shared, mock_service, unused_log):
        mock_service.return_value.list_flagged_names.side_effect = RepositoryException("down")

        with self.assertLogs(JOB, "ERROR"):
            self.assertEqual(list_flagged_content.main([]), 1)

        mock_shared.return_value.__exit__.assert_called_once()

    def test_a_model_that_does_not_load_exits_with_1(self, unused_shared, mock_service, unused_log):
        mock_service.return_value.list_flagged_names.return_value = iter([])
        mock_service.return_value.list_flagged_images.side_effect = ExternalServiceException(
            "down", reason="moderation_unavailable"
        )

        with self.assertLogs(JOB, "ERROR"):
            self.assertEqual(list_flagged_content.main([]), 1)

    def test_the_script_runs_from_the_command_line_with_no_pythonpath(self, *_unused):
        """As it is run by hand (--help stops before the database)"""
        root = Path(__file__).resolve().parents[3]
        env = {key: value for key, value in os.environ.items() if key != "PYTHONPATH"}

        done = subprocess.run(
            [sys.executable, str(root / "src/jobs/list_flagged_content.py"), "--help"],
            cwd=root.parent,
            env=env,
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )

        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("--names", done.stdout)
