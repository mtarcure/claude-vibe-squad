"""The capsule shows the newest product decisions and what was finished lately."""

from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
import re
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from chrono_state import decisions, resume, workboard  # noqa: E402

NOW = datetime(2026, 12, 23, 12, 0, 0, tzinfo=timezone.utc)
DECISION_REF = re.compile(r"\[(DEC-[^\]]+)\]")


def row(number, *, home="product", status="confirmed", statement=None, stamp=None):
    return {
        "decision_id": f"DEC-{number:04d}",
        "status": status,
        "home": home,
        "statement": statement or f"Owner decision number {number}",
        "scope": [],
        "supersedes": [],
        "source_turn_ids": [],
        "timestamp": stamp or f"2026-12-{(number % 28) + 1:02d}T10:00:00Z",
    }


def section(text, heading):
    return text.split(heading + "\n", 1)[1].split("\n## ", 1)[0]


class RecentCapsuleTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.base = Path(scratch.name)
        self.journal = self.base / "decisions.jsonl"
        self.capsule = self.base / "resume.md"
        self.ledger = self.base / workboard.WORKBOARD_REL.name
        for patch in (
            mock.patch.object(decisions, "DECISIONS_FILE", self.journal),
            mock.patch.object(resume, "CAPSULE_PATH", self.capsule),
            mock.patch.object(resume, "registry_view", return_value={
                "live": [], "deferred": [], "unclassified": {},
            }),
            mock.patch.object(resume, "pending_completions", return_value=[]),
            mock.patch.object(resume, "active_thread_charters", return_value=[]),
            mock.patch.object(resume, "_archived_debt_rows", return_value=([], False)),
        ):
            patch.start()
            self.addCleanup(patch.stop)

    def write_decisions(self, rows):
        self.journal.write_text("".join(json.dumps(r) + "\n" for r in rows))

    def render(self, max_tokens=3000):
        return resume.render_capsule("recent-test", max_tokens=max_tokens, now=NOW)

    def test_constants(self):
        self.assertEqual(resume.RECENT_PRODUCT_DECISIONS, 15)
        self.assertEqual(resume.FINISHED_DAYS, 3)

    def test_shows_the_fifteen_newest_product_decisions_newest_first(self):
        rows = [row(n, stamp=f"2026-12-{n:02d}T09:00:00Z") for n in range(1, 21)]
        rows.append(row(21, status="proposed", stamp="2026-12-22T09:00:00Z"))
        rows.append(row(22, home="harness", stamp="2026-12-22T09:00:00Z"))
        self.write_decisions(rows)
        text = self.render()
        block = section(text, resume.RECENT_PRODUCT_HEADING)
        shown = DECISION_REF.findall(block)
        self.assertEqual(shown, [f"DEC-{n:04d}" for n in range(20, 5, -1)])
        self.assertIn("- 2026-12-20 Owner decision number 20 [DEC-0020]", block)
        self.assertNotIn("DEC-0021", block)  # proposed is not the owner's word yet
        self.assertNotIn("DEC-0022", block)  # harness decisions have their own section
        self.assertIn("21 active product decision(s)", text)  # existing count line stays

    def test_a_long_statement_is_clipped(self):
        self.write_decisions([row(1, statement="word " * 200)])
        block = section(self.render(), resume.RECENT_PRODUCT_HEADING)
        line = block.splitlines()[0]
        self.assertLessEqual(len(line), 260)
        self.assertTrue(line.endswith("[DEC-0001]"))

    def test_no_product_decisions_says_so(self):
        self.write_decisions([row(1, home="harness")])
        block = section(self.render(), resume.RECENT_PRODUCT_HEADING)
        self.assertEqual(block.strip(), "- (none)")

    def test_a_full_real_size_journal_stays_inside_the_budget(self):
        self.write_decisions([row(n, statement="x " * 370) for n in range(1, 1300)])
        text = self.render()
        self.assertLessEqual(len(text) // 4, 3000)
        self.assertEqual(len(DECISION_REF.findall(section(text, resume.RECENT_PRODUCT_HEADING))), 15)

    def _work(self, kind, at, **facts):
        # Written straight to the file: only the parser is under test, and the
        # append path would insist on exactly one active item at every step.
        with self.ledger.open("a", encoding="utf-8") as handle:
            handle.write(workboard.format_event(kind, at=at, **facts))

    def test_finished_lately_lists_only_the_last_three_days(self):
        old, new, still = (f"W-{c * 32}" for c in "abc")
        self._work("start", "2026-12-10T08:03:00Z", work_id=old, alias="OLD-ONE",
                   summary="Old thing", why="was asked", next_action="go")
        self._work("complete", "2026-12-17T08:00:00Z", work_id=old)
        self._work("queue", "2026-12-10T08:01:00Z", work_id=new, alias="NEW-ONE",
                   summary="Shipped the guide", why="owner asked", resume_action="later")
        self._work("start", "2026-12-22T08:00:00Z", work_id=new, alias="NEW-ONE",
                   summary="Shipped the guide", why="owner asked", next_action="go")
        self._work("complete", "2026-12-22T09:00:00Z", work_id=new)
        self._work("queue", "2026-12-22T10:00:00Z", work_id=still, alias="OPEN-ONE",
                   summary="Still open", why="owner asked", resume_action="later")
        text = self.render()
        block = section(text, resume.FINISHED_HEADING)
        self.assertEqual(
            block.strip(), "- 2026-12-22 NEW-ONE: Shipped the guide [OPEN-WORK-NEW-ONE]"
        )

    def test_finished_lately_survives_the_weekly_compaction(self):
        # Compaction moves completed items out of the live file into
        # OPEN-WORK-archive-<date>.md beside it; the finished list must still see them.
        done, older = (f"W-{c * 32}" for c in "de")
        archive = self.base / "OPEN-WORK-archive-2026-12-22.md"
        archive.write_text(
            workboard.format_event("start", at="2026-12-20T08:00:00Z", work_id=done,
                                   alias="ARCHIVED-DONE", summary="Finished before the trim",
                                   why="owner asked", next_action="go")
            + workboard.format_event("complete", at="2026-12-21T09:00:00Z", work_id=done),
            encoding="utf-8",
        )
        (self.base / "OPEN-WORK-archive-2026-12-01.md").write_text(
            workboard.format_event("start", at="2026-12-01T08:00:00Z", work_id=older,
                                   alias="ANCIENT", summary="Long ago", why="x", next_action="go")
            + workboard.format_event("complete", at="2026-12-01T09:00:00Z", work_id=older),
            encoding="utf-8",
        )
        self._work("queue", "2026-12-22T10:00:00Z", work_id="W-" + "f" * 32, alias="OPEN-ONE",
                   summary="Still open", why="owner asked", resume_action="later")
        block = section(self.render(), resume.FINISHED_HEADING)
        self.assertEqual(
            block.strip(),
            "- 2026-12-21 ARCHIVED-DONE: Finished before the trim [OPEN-WORK-ARCHIVED-DONE]",
        )

    def test_nothing_finished_says_so(self):
        block = section(self.render(), resume.FINISHED_HEADING)
        self.assertEqual(block.strip(), "- (none in the last 3 days)")

    def test_both_blocks_collapse_first_and_say_so(self):
        self.write_decisions([row(n) for n in range(1, 6)])
        text = self.render(max_tokens=1)
        self.assertNotIn("Owner decision number", text)
        self.assertNotIn(resume.RECENT_PRODUCT_HEADING, text)
        self.assertIn("+5 recent product decision(s), +0 finished item(s) omitted", text)

    def test_collapsed_with_nothing_to_hide_adds_nothing(self):
        text = self.render(max_tokens=1)
        self.assertNotIn("omitted for the token bound — read _state/chrono/decisions.jsonl", text)


if __name__ == "__main__":
    unittest.main()
