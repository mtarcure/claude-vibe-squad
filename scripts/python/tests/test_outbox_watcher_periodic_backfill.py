"""The queue pruner runs on the watcher's periodic loop, not by hand.

bin/chrono-queue-backfill.sh moves settled rows out of _state/chrono-queue.md,
which feeds the resume capsule's "awaiting a decision" section. It was a manual
one-shot: last run 2026-10-22, and by 2026-10-28 the queue held 300 rows of
which 297 were already settled, so the capsule claimed 116 pending returns
when 1 was real. The watcher already runs a 15-minute maintenance loop; the
pruner belongs in it.
"""

from __future__ import annotations

from pathlib import Path
import re
import unittest

REPO = Path(__file__).resolve().parents[3]
WATCHER = REPO / "bin" / "outbox-watcher.sh"


class PeriodicBackfillTests(unittest.TestCase):
    def test_periodic_loop_runs_the_queue_backfill_after_reconciliation(self) -> None:
        source = WATCHER.read_text(encoding="utf-8")
        loop = re.search(r"sleep 900\n(?P<body>.*?)\n\s*done\n", source, re.DOTALL)
        self.assertIsNotNone(loop, "periodic 900s loop not found")
        body = loop.group("body")
        reconcile = body.find("registry-reconciler.sh")
        backfill = body.find("chrono-queue-backfill.sh")
        self.assertGreater(reconcile, -1, body)
        self.assertGreater(backfill, reconcile, "backfill must run after the reconciler")


if __name__ == "__main__":
    unittest.main()
