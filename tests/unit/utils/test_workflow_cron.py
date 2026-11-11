"""
@module: test_workflow_cron

The step of the deploy that puts the catalog job in the crontab of the server
(BP-61, the seven games since BP-74), run for real with a fake `crontab`: the text tested
is the text of the workflow, taken out of it.
"""

import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from unittest import TestCase, skipIf

WORKFLOW = Path(__file__).resolve().parents[3] / ".github/workflows/workflow.yml"
STEP = "- name: Instalar o cron dos catálogos de cartas (via EC2)"
GIT_BASH = Path("C:/Program Files/Git/bin/bash.exe")
MARK = "# battlezone-pokemon-catalog"

# A crontab that keeps its text in a file, and fails on demand.
FAKE_CRONTAB = """#!/bin/bash
STORE="$FAKE_CRON_DIR/store"
if [ "$1" = "-l" ]; then
  if [ "$FAKE_CRON_MODE" = "broken" ]; then
    echo "crontab: temporary failure in name resolution" >&2
    exit 1
  fi
  if [ "$FAKE_CRON_MODE" = "tricky" ]; then
    echo "crontab: cannot read the spool (no crontab for ubuntu was found yet)" >&2
    exit 1
  fi
  if [ "$FAKE_CRON_MODE" = "nocrontabs" ]; then
    echo "no crontabs allowed for this user" >&2
    exit 1
  fi
  if [ -f "$STORE" ]; then cat "$STORE"; else echo "no crontab for ubuntu" >&2; exit 1; fi
else
  if [ "$FAKE_CRON_MODE" = "noinstall" ]; then
    echo "crontab: cannot write the spool" >&2
    exit 1
  fi
  cp "$1" "$STORE"
  echo installed >> "$FAKE_CRON_DIR/installs"
fi
"""


def _bash():
    """The bash to run the step with: Git's on Windows (the other one there is WSL)."""
    if os.name == "nt":
        return str(GIT_BASH) if GIT_BASH.exists() else None

    return shutil.which("bash")


def _script() -> str:
    """The shell the step sends to the server, as written in the workflow."""
    text = WORKFLOW.read_text(encoding="utf-8").replace("\r\n", "\n")
    body = text.split(STEP)[1].split("<< 'SCRIPT'\n")[1].split("\n          SCRIPT")[0]

    return "\n".join(line[10:] for line in body.split("\n")) + "\n"


@skipIf(_bash() is None, "needs bash")
class TestCatalogCronStep(TestCase):
    """The shell of the step 'Instalar o cron dos catálogos de cartas'"""

    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="bp61-cron-"))
        self.addCleanup(shutil.rmtree, self.dir, True)
        (self.dir / "bin").mkdir()
        fake = self.dir / "bin/crontab"
        fake.write_text(FAKE_CRONTAB, encoding="utf-8", newline="\n")
        fake.chmod(0o755)
        self.store = self.dir / "store"
        self.installs = self.dir / "installs"

    def _run(self, mode: str = "ok") -> subprocess.CompletedProcess:
        """Run the step once, the way `ssh ec2 "bash -s"` does: the script on stdin."""
        env = {
            **os.environ,
            "APP": (self.dir / "app").as_posix(),
            "FAKE_CRON_DIR": self.dir.as_posix(),
            "FAKE_CRON_MODE": mode,
            "PATH": (self.dir / "bin").as_posix() + os.pathsep + os.environ["PATH"],
        }

        return subprocess.run(
            [_bash(), "-s"], input=_script(), env=env, capture_output=True, text=True,
            encoding="utf-8", timeout=60, check=False,
        )

    def _lines(self) -> list:
        """The crontab as stored."""
        return self.store.read_text(encoding="utf-8").splitlines()

    def test_with_no_crontab_it_installs_the_job(self):
        """'no crontab for' is where every server begins"""
        done = self._run()

        self.assertEqual(done.returncode, 0, done.stderr)
        lines = self._lines()
        app = (self.dir / "app").as_posix()
        # The whole of both lines: nothing may be added to the command (a `--force` would
        # download the catalog every night), and the same venv and .env as the API are used.
        self.assertEqual(
            lines,
            [
                f"{MARK}: o job sai na hora se a última carga tem menos de 15 dias",
                f"17 4 * * * cd {app} && set -a && . ./.env && set +a && "
                f"{app}/venv/bin/python src/jobs/sync_card_catalogs.py "
                f">> {app}/logs/catalog.log 2>&1 {MARK}",
            ],
        )
        self.assertTrue((self.dir / "app/logs").is_dir())

    def test_the_line_of_the_pokemon_only_job_is_replaced_by_the_new_one_once(self):
        """The crontab of a server deployed before BP-74: the old line (same mark, the old job)
        goes, the new one is there exactly once, two runs in a row give the same, and the
        other lines stay as they were"""
        old = [
            f"{MARK}: o job sai na hora se a última carga tem menos de 15 dias",
            "17 4 * * * cd /home/ubuntu/projeto/battlezone-api && set -a && . ./.env && set +a && "
            "/home/ubuntu/projeto/battlezone-api/venv/bin/python src/jobs/sync_pokemon_catalog.py "
            f">> /home/ubuntu/projeto/battlezone-api/logs/catalog.log 2>&1 {MARK}",
        ]
        lines = ["# backup", "0 2 * * * /usr/bin/backup", *old]
        self.store.write_text("\n".join(lines) + "\n", encoding="utf-8")

        self.assertEqual(self._run().returncode, 0)
        first = self._lines()
        self.assertEqual(self._run().returncode, 0)

        self.assertEqual(self._lines(), first)
        self.assertEqual(first[:2], ["# backup", "0 2 * * * /usr/bin/backup"])
        self.assertEqual(len(first), 4)
        self.assertEqual(sum(MARK in line for line in first), 2)
        self.assertFalse(any("sync_pokemon_catalog" in line for line in first))
        self.assertEqual(sum("sync_card_catalogs.py" in line for line in first), 1)

    def test_a_second_run_with_only_our_lines_in_the_crontab_installs_the_same(self):
        """Every line is ours: grep -v prints nothing and exits 1, which must not stop
        the step"""
        self.assertEqual(self._run().returncode, 0)
        first = self._lines()

        done = self._run()

        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(self._lines(), first)

    def test_it_keeps_the_other_lines_and_is_idempotent(self):
        """The marked lines go out and come back; the rest stays, blank line and all"""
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

    def test_an_empty_crontab_is_not_a_failure_and_gets_no_blank_line(self):
        """crontab -l that answers nothing, successfully"""
        self.store.write_text("", encoding="utf-8")

        self.assertEqual(self._run().returncode, 0)

        self.assertEqual(len(self._lines()), 2)

    def test_a_failure_that_only_mentions_no_crontab_still_aborts(self):
        """Only a message that begins with 'no crontab for' means there is none yet"""
        self.store.write_text("0 2 * * * /usr/bin/backup\n", encoding="utf-8")

        done = self._run("tricky")

        self.assertNotEqual(done.returncode, 0)
        self.assertFalse(self.installs.exists())
        self.assertEqual(self._lines(), ["0 2 * * * /usr/bin/backup"])

    def test_a_step_that_fails_before_the_crontab_stops_there(self):
        """set -e: with the folder of the logs impossible to make, nothing is installed"""
        (self.dir / "app").write_text("not a folder", encoding="utf-8")

        done = self._run()

        self.assertNotEqual(done.returncode, 0)
        self.assertFalse(self.installs.exists())

    def test_any_other_failure_of_crontab_l_aborts_without_installing(self):
        """A transient failure must not become a crontab with only our lines: the
        others would be erased"""
        self.store.write_text("0 2 * * * /usr/bin/backup\n", encoding="utf-8")

        done = self._run("broken")

        self.assertNotEqual(done.returncode, 0)
        self.assertIn("crontab -l falhou", done.stderr)
        self.assertFalse(self.installs.exists())
        self.assertEqual(self._lines(), ["0 2 * * * /usr/bin/backup"])
