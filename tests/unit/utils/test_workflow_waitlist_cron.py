"""
@module: test_workflow_waitlist_cron

The step of the deploy that puts the waitlist job in the crontab of the server
(BP-64), run for real with a fake `crontab` next to the step of the catalog
(BP-61): the two lines have to live together, each one replaced only by itself.
"""

import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from unittest import TestCase, skipIf

from tests.unit.utils.test_workflow_cron import (
    FAKE_CRONTAB,
    MARK as CATALOG_MARK,
    STEP as CATALOG_STEP,
    WORKFLOW,
    _bash,
)

STEP = "- name: Instalar o cron das filas de espera (via EC2)"
MARK = "# battlezone-advance-waitlists"


def _script(step: str) -> str:
    """The shell a step sends to the server, as written in the workflow."""
    text = WORKFLOW.read_text(encoding="utf-8").replace("\r\n", "\n")
    body = text.split(step)[1].split("<< 'SCRIPT'\n")[1].split("\n          SCRIPT")[0]

    return "\n".join(line[10:] for line in body.split("\n")) + "\n"


@skipIf(_bash() is None, "needs bash")
class TestWaitlistCronStep(TestCase):
    """The shell of the step 'Instalar o cron das filas de espera'"""

    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="bp64-cron-"))
        self.addCleanup(shutil.rmtree, self.dir, True)
        (self.dir / "bin").mkdir()
        fake = self.dir / "bin/crontab"
        fake.write_text(FAKE_CRONTAB, encoding="utf-8", newline="\n")
        fake.chmod(0o755)
        self.store = self.dir / "store"
        self.installs = self.dir / "installs"
        self.app = (self.dir / "app").as_posix()

    def _run(
        self, step: str = STEP, mode: str = "ok", mark: str = MARK
    ) -> subprocess.CompletedProcess:
        """Run one step once, the way `ssh ec2 "bash -s"` does: the script on stdin."""
        env = {
            **os.environ,
            "APP": self.app,
            "FAKE_CRON_DIR": self.dir.as_posix(),
            "FAKE_CRON_MODE": mode,
            "PATH": (self.dir / "bin").as_posix() + os.pathsep + os.environ["PATH"],
        }

        return subprocess.run(
            [_bash(), "-s"],
            input=_script(step).replace(MARK, mark),
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=60,
            check=False,
        )

    def _lines(self) -> list:
        """The crontab as stored."""
        return self.store.read_text(encoding="utf-8").splitlines()

    def test_the_workflow_has_both_steps_and_the_catalog_one_comes_first(self):
        """The new step sits after the catalog one, which is where it was left alone"""
        text = WORKFLOW.read_text(encoding="utf-8")

        self.assertEqual(text.count(CATALOG_STEP), 1)
        self.assertEqual(text.count(STEP), 1)
        self.assertLess(text.index(CATALOG_STEP), text.index(STEP))

    def test_with_no_crontab_it_installs_a_line_that_runs_every_minute(self):
        """The whole of the line: every minute, the venv and the .env of the API, its own log"""
        done = self._run()

        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(
            self._lines(),
            [
                f"{MARK}: a cada minuto, oferece a vaga ao primeiro da fila e vence a oferta de "
                "30 minutos",
                f"* * * * * cd {self.app} && set -a && . ./.env && set +a && "
                f"{self.app}/venv/bin/python src/jobs/advance_waitlists.py "
                f">> {self.app}/logs/waitlists.log 2>&1 {MARK}",
            ],
        )
        self.assertTrue((self.dir / "app/logs").is_dir())

    def test_it_coexists_with_the_catalog_line_in_either_order_and_touches_nothing_of_it(self):
        """Four lines, two marks; the catalog ones are exactly what its own step wrote"""
        self.assertEqual(self._run(CATALOG_STEP).returncode, 0)
        catalog = self._lines()

        self.assertEqual(self._run().returncode, 0)
        both = self._lines()

        self.assertEqual(both[:2], catalog)
        self.assertEqual(len(both), 4)
        self.assertEqual(sum(CATALOG_MARK in line for line in both), 2)
        self.assertEqual(sum(MARK in line for line in both), 2)
        self.assertIn("src/jobs/sync_card_catalogs.py", both[1])
        self.assertIn("17 4 * * *", both[1])

        # The catalog step run again, with ours already there, leaves ours.
        self.assertEqual(self._run(CATALOG_STEP).returncode, 0)
        again = self._lines()
        self.assertEqual(sum(MARK in line for line in again), 2)
        self.assertEqual(sum(CATALOG_MARK in line for line in again), 2)

    def test_running_it_again_does_not_duplicate_the_line(self):
        """Idempotent: the marked lines go out and come back, the rest stays, blank line and all"""
        self.store.write_text(
            "# backup\n0 2 * * * /usr/bin/backup\n\n@reboot /usr/bin/up\n", encoding="utf-8"
        )

        self.assertEqual(self._run().returncode, 0)
        first = self._lines()
        self.assertEqual(self._run().returncode, 0)

        self.assertEqual(self._lines(), first)
        self.assertEqual(
            first[:4], ["# backup", "0 2 * * * /usr/bin/backup", "", "@reboot /usr/bin/up"]
        )
        self.assertEqual(sum(MARK in line for line in first), 2)
        self.assertEqual(len(first), 6)

    def test_a_failure_of_crontab_l_aborts_without_installing(self):
        """A transient failure must not become a crontab with only our lines: the others
        would be erased"""
        self.store.write_text("0 2 * * * /usr/bin/backup\n", encoding="utf-8")

        done = self._run(mode="broken")

        self.assertNotEqual(done.returncode, 0)
        self.assertIn("crontab -l falhou", done.stderr)
        self.assertFalse(self.installs.exists())
        self.assertEqual(self._lines(), ["0 2 * * * /usr/bin/backup"])

    def test_a_crontab_that_refuses_the_install_fails_the_step(self):
        """With `set -e` the step stops at the install that failed; without it the script goes
        on to `crontab -l`, ends in 0 and the deploy goes green with nothing installed. Both
        steps of the workflow"""
        for step in (STEP, CATALOG_STEP):
            with self.subTest(step=step):
                self.store.write_text("0 2 * * * /usr/bin/backup\n", encoding="utf-8")

                done = self._run(step, mode="noinstall")

                self.assertNotEqual(done.returncode, 0)
                self.assertEqual(self._lines(), ["0 2 * * * /usr/bin/backup"])

    def test_only_the_no_crontab_for_message_is_the_start_of_a_new_crontab(self):
        """Any other `no crontab...` is a failure of `crontab -l`: abort, install nothing"""
        self.store.write_text("0 2 * * * /usr/bin/backup\n", encoding="utf-8")

        done = self._run(mode="nocrontabs")

        self.assertNotEqual(done.returncode, 0)
        self.assertIn("crontab -l falhou", done.stderr)
        self.assertFalse(self.installs.exists())

    def test_the_mark_is_a_fixed_string_and_not_a_pattern(self):
        """The lines to replace are found by the text of the mark: a mark with the characters
        of a pattern still removes only its own line"""
        mark = "# bz[x]"
        self.store.write_text(
            f"0 2 * * * /opt/xtra\nold {mark}\nold {MARK}\n", encoding="utf-8"
        )

        done = self._run(mark=mark)

        self.assertEqual(done.returncode, 0, done.stderr)
        lines = self._lines()
        self.assertEqual(sum(mark in line for line in lines), 2)
        self.assertNotIn(f"old {mark}", lines)
        self.assertIn("0 2 * * * /opt/xtra", lines)
        self.assertIn(f"old {MARK}", lines)
