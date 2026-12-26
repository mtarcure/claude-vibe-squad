"""A finished job's record leaves the live folder only after its files do.

The nightly pruner finds the owner of a job folder through the live job record.
A record that is archived first would strand that folder: it is then kept forever.
"""
import datetime as dt
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
SCRIPT = ROOT / "scripts" / "python" / "state_archive.py"
DAY = dt.date.today() - dt.timedelta(days=10)
TASK = f"TASK-{DAY.isoformat()}-0000-abcdef01"
ATTEMPT = "d-" + "a" * 32


class RecordsStayWhileFoldersExist(unittest.TestCase):
    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.state = self.root / "_state"
        self.scratch = self.root / "scratch"
        self.record = self.state / "board-dispatch" / f"{TASK}.{ATTEMPT}.dispatch.json"

    def _job(self) -> None:
        self.record.parent.mkdir(parents=True, exist_ok=True)
        self.record.write_text(json.dumps({"task_id": TASK}), encoding="utf-8")
        (self.state / "active-tasks.json").write_text(
            json.dumps({TASK: {"status": "complete"}}), encoding="utf-8")

    def _run(self, *command, **extra) -> subprocess.CompletedProcess:
        env = {k: v for k, v in os.environ.items() if k != "VAULT_ROOT"}
        env.update(PYTHONDONTWRITEBYTECODE="1", BOARD_SCRATCH_ROOT=str(self.scratch), **extra)
        return subprocess.run([str(part) for part in command], env=env,
                              capture_output=True, text=True, timeout=60)

    def _archive(self) -> None:
        result = self._run(sys.executable, "-B", SCRIPT, "--apply", VAULT_ROOT=str(self.root))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def _rows(self) -> dict:
        return json.loads((self.state / "active-tasks.json").read_text(encoding="utf-8"))

    def test_the_record_stays_until_the_job_folder_is_gone(self) -> None:
        for parent in (self.state / "board-worktrees", self.state / "board-codex-homes", self.scratch):
            with self.subTest(parent.name):
                self._job()
                folder = parent / ATTEMPT
                folder.mkdir(parents=True)
                self._archive()
                self.assertTrue(self.record.exists(), "record left before its folder")
                self.assertIn(TASK, self._rows())
                folder.rmdir()
                self._archive()
                self.assertFalse(self.record.exists(), "record must go once the folder is gone")
                self.assertNotIn(TASK, self._rows())

    def test_a_new_install_without_any_jobs_is_not_a_failure(self) -> None:
        self.state.mkdir()
        self._archive()

    def test_the_command_works_by_hand_without_a_configured_root(self) -> None:
        self._job()
        (self.root / "bin").mkdir()
        shutil.copy2(ROOT / "bin" / "state-archive.sh", self.root / "bin")
        shutil.copytree(ROOT / "scripts" / "python", self.root / "scripts" / "python",
                        ignore=shutil.ignore_patterns("tests", "__pycache__"))
        result = self._run("/bin/bash", self.root / "bin" / "state-archive.sh")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("would move 1 settled entries", result.stdout)


if __name__ == "__main__":
    unittest.main()
