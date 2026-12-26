#!/usr/bin/env python3
"""bin/workboard-compact.sh trims OPEN-WORK.md once a week, and the nightly runs it on Sundays."""

from __future__ import annotations

import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[3]
PYTHON_DIR = ROOT / "scripts" / "python"
if str(PYTHON_DIR) not in sys.path:
    sys.path.insert(0, str(PYTHON_DIR))

from chrono_state import workboard  # noqa: E402

SCRIPT = ROOT / "bin" / "workboard-compact.sh"
NIGHTLY = ROOT / "bin" / "run-nightly.sh"


class WeeklyCompactionTests(unittest.TestCase):
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory(prefix="workboard-weekly-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.ledger = self.root / workboard.WORKBOARD_REL
        self.ledger.parent.mkdir(parents=True)
        self.tick = 0

    def append(self, kind: str, **facts: str) -> None:
        self.tick += 1
        workboard.append_event(
            kind, path=self.ledger, event_id=f"EV-W{self.tick:04d}",
            at=f"2026-12-01T{self.tick % 24:02d}:00:00Z", **facts,
        )

    def bloated_board(self) -> None:
        self.append("start", alias="ACTIVE-ONE", summary="the active one", why="w", next_action="go")
        self.append("queue", alias="QUEUED-ONE", summary="a queued one", why="w", resume_action="later")
        for number in range(30):
            self.append("restate", item_id="QUEUED-ONE", summary=f"a queued one, version {number}",
                        why="w", next_action="later")

    def run_script(self) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["/bin/bash", str(SCRIPT)], capture_output=True, text=True, timeout=60,
            env={**os.environ, "VAULT_ROOT": str(self.root), "HOME": str(self.root)},
        )

    def archives(self) -> list[Path]:
        return sorted(self.ledger.parent.glob("OPEN-WORK-archive-*.md"))

    def test_it_trims_the_ledger_and_keeps_every_open_item(self) -> None:
        self.bloated_board()
        before_size = self.ledger.stat().st_size
        before = workboard._projection_shape(workboard.load_workboard(self.ledger))
        result = self.run_script()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertLess(self.ledger.stat().st_size, before_size // 2)
        self.assertEqual(workboard._projection_shape(workboard.load_workboard(self.ledger)), before)
        self.assertEqual(len(self.archives()), 1)
        self.assertRegex(self.archives()[0].name, r"^OPEN-WORK-archive-\d{4}-\d{2}-\d{2}\.md$")

    def test_a_second_run_the_same_day_is_a_quiet_no_op(self) -> None:
        self.bloated_board()
        self.assertEqual(self.run_script().returncode, 0)
        size = self.ledger.stat().st_size
        again = self.run_script()
        self.assertEqual(again.returncode, 0, again.stderr)
        self.assertIn("already compacted today", again.stdout)
        self.assertEqual(self.ledger.stat().st_size, size)
        self.assertEqual(len(self.archives()), 1)

    def test_a_missing_ledger_is_not_a_failure(self) -> None:
        result = self.run_script()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("no work list", result.stdout)

    def test_the_nightly_runs_it_on_sundays_only(self) -> None:
        text = NIGHTLY.read_text(encoding="utf-8")
        match = re.search(
            r'(?m)^if \[\[ "\$\(date \+%u\)" == "7" \]\]; then\n'
            r'(?:(?!^fi$).*\n)*?\s*run_phase "workboard-compact"\s+"\$\{VAULT_ROOT\}/bin/workboard-compact\.sh"',
            text,
        )
        self.assertIsNotNone(match, "workboard-compact is not wired into a Sunday-only block")


if __name__ == "__main__":
    unittest.main()
