"""A hand close means "closed" unless Chrono says the work was replaced."""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

RECONCILER = Path(__file__).resolve().parents[1] / "registry_reconciler.py"
TASK = "TASK-2026-12-23-1001-close-default"


class CloseDefaultTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="close-default-")
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.state = self.root / "_state"
        self.state.mkdir(parents=True)
        self.registry_path = self.state / "active-tasks.json"
        self.registry_path.write_text(json.dumps({
            TASK: {"compatibility_namespace": "coding", "source_namespace": "coding",
                   "status": "needs_human"},
        }), encoding="utf-8")
        (self.root / "departments" / "coding" / "inbox").mkdir(parents=True)
        self.env = {**os.environ, "VAULT_ROOT": str(self.root), "STATE_DIR": str(self.state),
                    "PYTHONDONTWRITEBYTECODE": "1", "SQUAD_TEST_ISOLATION": "1"}

    def run_close(self, *extra: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, str(RECONCILER), "--close-task", TASK,
             "--close-reason", "the work is on main", *extra],
            env=self.env, capture_output=True, text=True, timeout=60,
        )

    def entry(self) -> dict:
        return json.loads(self.registry_path.read_text(encoding="utf-8"))[TASK]

    def test_default_close_status_is_closed(self) -> None:
        result = self.run_close()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.entry()["status"], "closed")
        self.assertEqual(self.entry()["lifecycle_closed_by"], "chrono-explicit")

    def test_superseded_is_still_available_by_name(self) -> None:
        result = self.run_close("--close-status", "superseded")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.entry()["status"], "superseded")

    def test_close_status_alone_is_still_refused(self) -> None:
        result = subprocess.run(
            [sys.executable, str(RECONCILER), "--close-status", "closed"],
            env=self.env, capture_output=True, text=True, timeout=60,
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("--close-status requires --close-task", result.stderr)

    def test_the_python_default_is_closed_too(self) -> None:
        sys.path.insert(0, str(RECONCILER.parent))
        import inspect
        import registry_reconciler
        self.assertEqual(
            inspect.signature(registry_reconciler.close_task).parameters["target_status"].default,
            "closed",
        )


if __name__ == "__main__":
    unittest.main()
