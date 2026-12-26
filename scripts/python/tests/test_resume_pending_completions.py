#!/usr/bin/env python3
"""Tests for the `## Pending completions` capsule section (Task 4, notification spine).

Chrono was once told to read `_state/chrono-queue.md` directly, but
the capsule — the only thing a session actually reads at start — never included it:
3,722 lines, zero handled. This proves the section renders from the queue and is absent
(not crashing) when the queue is missing. (The `## Latest operator instruction` section
this suite once ordered against was deleted — audit Rec 3.)
"""

from __future__ import annotations

from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[3]
PYTHON_DIR = ROOT / "scripts" / "python"
if str(PYTHON_DIR) not in sys.path:
    sys.path.insert(0, str(PYTHON_DIR))

from chrono_state import resume  # noqa: E402

EMPTY_VIEW = {"live": [], "deferred": [], "unclassified": {}}


class TestPendingCompletions(unittest.TestCase):
    def render_with_queue(self, queue_text, max_tokens=3000):
        with tempfile.TemporaryDirectory() as d:
            queue_path = Path(d) / "chrono-queue.md" if queue_text is not None else Path(d) / "missing" / "chrono-queue.md"
            if queue_text is not None:
                queue_path.write_text(queue_text)
            with (
                mock.patch.object(resume, "QUEUE_PATH", queue_path),
                # Without this the archived-charter debt block reads this
                # HOST's thread-charters/complete, so real debt would eat a
                # fixture capsule's token bound.
                mock.patch.object(resume, "ARCHIVED_DEBT_ROOT", Path(d)),
                # Same host-isolation trap as QUEUE/debt above: unmocked,
                # open_work_items() reads this HOST's real OPEN-WORK.md (12 live
                # items), whose rows eat the fixture capsule's token bound and
                # made test_..._collapses_under_the_token_bound host-dependent.
                mock.patch.object(resume, "open_work_items", return_value=[]),
                mock.patch.object(resume, "_daily_check_lines", return_value=[]),
                mock.patch.object(resume, "registry_view", return_value=EMPTY_VIEW),
                mock.patch.object(resume, "active_decisions", return_value=[]),
            ):
                return resume.render_capsule("sess-1", max_tokens=max_tokens)

    def test_jobs_that_still_run_are_not_listed_as_returned(self):
        """6,271 old lines of the queue say "long-running"; Chrono went looking for those results."""
        cap = self.render_with_queue(
            "2026-12-24T00:00:00Z | long-running:unknown | coding/TASK-1 | pane unreachable\n"
            "2026-12-24T00:01:00Z | needs_review | coding/TASK-2 | second\n"
        )
        self.assertNotIn("long-running", cap)
        self.assertIn("needs_review", cap)

    def test_grouped_counts_render_for_two_lines_in_one_namespace_status(self):
        queue = (
            "# Chrono Queue\n"
            "# timestamp | status | namespace/task-id | summary\n"
            "2026-08-16T00:00:00Z | needs_review | coding/TASK-1 | first\n"
            "2026-08-16T00:01:00Z | needs_review | coding/TASK-2 | second\n"
        )
        cap = self.render_with_queue(queue)
        self.assertIn(resume.QUEUE_HEADING, cap)
        self.assertIn("- 2 x coding | needs_review", cap)

    def test_absent_queue_renders_no_heading_and_does_not_raise(self):
        cap = self.render_with_queue(None)
        self.assertNotIn(resume.QUEUE_HEADING, cap)
        self.assertNotIn("Pending completions", cap)

    def test_section_renders_and_the_operator_instruction_section_is_gone(self):
        # The `## Latest operator instruction` section this test used to order
        # against was deleted (audit Rec 3); the pending section must still
        # render, and the dead section must stay gone.
        queue = "2026-08-16T00:00:00Z | needs_review | coding/TASK-1 | first\n"
        cap = self.render_with_queue(queue)
        self.assertIn(resume.QUEUE_HEADING, cap)
        self.assertNotIn("Latest operator instruction", cap)

    def test_pending_completions_direct_grouping_and_sort_order(self):
        with tempfile.TemporaryDirectory() as d:
            queue_path = Path(d) / "chrono-queue.md"
            queue_path.write_text(
                "# comment line, skipped\n"
                "\n"
                "2026-08-16T00:00:00Z | needs_review | coding/TASK-1 | a\n"
                "2026-08-16T00:01:00Z | needs_review | coding/TASK-2 | b\n"
                "2026-08-16T00:02:00Z | needs_review | coding/TASK-3 | c\n"
                "2026-08-16T00:03:00Z | BLOCKED | security/TASK-4 | d\n"
                "malformed line with no pipes at all\n"
            )
            result = resume.pending_completions(path=queue_path)
        self.assertEqual(
            result,
            [(("coding", "needs_review"), 3), (("security", "BLOCKED"), 1)],
        )

    def test_pending_completions_missing_file_returns_empty_list(self):
        with tempfile.TemporaryDirectory() as d:
            missing = Path(d) / "does-not-exist" / "chrono-queue.md"
            self.assertEqual(resume.pending_completions(path=missing), [])

    def test_pending_completions_collapses_under_the_token_bound(self):
        """The section must never break the capsule's hard token bound.

        Fix round 2: a collapsed section still shows its heading plus a
        one-line declared omission (never silently vanishes) — see
        test_resume_canary.py's test_pending_drops_under_the_bound_are_declared
        for the dedicated omission-declaration coverage.
        """
        lines = [
            f"2026-08-16T00:{i:02d}:00Z | needs_review | ns{i}/TASK-{i} | " + ("x" * 80)
            for i in range(60)
        ]
        # Cause-aware grouping has a larger irreducible collapsed form. 180
        # tokens fits that form but not the full 60-group listing.
        cap = self.render_with_queue("\n".join(lines) + "\n", max_tokens=180)
        self.assertLessEqual(len(cap) // 4, 180)
        # the capsule title is never dropped
        self.assertIn("# Chrono resume capsule", cap)

    def test_pending_completions_invalid_utf8_is_unknown_not_a_crash(self):
        """A corrupt queue (e.g. raw ANSI/control bytes) must not break the capsule.

        Fix round 2: `read_text(encoding="utf-8")` raises `UnicodeDecodeError`
        (a `ValueError` subclass) on invalid bytes; the prior `except OSError`
        alone did not catch this. This originally asserted `[]`, which made a
        corrupt queue report the same "nothing owed" an empty one does; `None`
        now means unknown, and only a missing file means empty.
        """
        with tempfile.TemporaryDirectory() as d:
            queue_path = Path(d) / "chrono-queue.md"
            # 0xFF is never valid as a UTF-8 lead byte.
            queue_path.write_bytes(b"2026-08-16T00:00:00Z | needs_review | coding/TASK-1 | \xff\xfe bad bytes\n")
            self.assertIsNone(resume.pending_completions(path=queue_path))

    def test_pending_completions_invalid_utf8_does_not_break_capsule_render(self):
        with tempfile.TemporaryDirectory() as d:
            queue_path = Path(d) / "chrono-queue.md"
            queue_path.write_bytes(b"\xff\xfe not valid utf-8 at all\n")
            with (
                mock.patch.object(resume, "QUEUE_PATH", queue_path),
                # Without this the archived-charter debt block reads this
                # HOST's thread-charters/complete, so real debt would eat a
                # fixture capsule's token bound.
                mock.patch.object(resume, "ARCHIVED_DEBT_ROOT", Path(d)),
                mock.patch.object(resume, "open_work_items", return_value=[]),
                mock.patch.object(resume, "registry_view", return_value=EMPTY_VIEW),
                mock.patch.object(resume, "active_decisions", return_value=[]),
            ):
                cap = resume.render_capsule("sess-1", max_tokens=3000)
        # The capsule still renders, and now declares the blind spot rather
        # than dropping the section (which read as "the queue is empty").
        self.assertIn(resume.QUEUE_HEADING, cap)
        self.assertIn("unavailable", cap)
        self.assertIn("# Chrono resume capsule", cap)


if __name__ == "__main__":
    unittest.main()
