"""The nightly check writes _state/daily-check.txt, and the capsule shows it to Chrono."""

from __future__ import annotations

import contextlib
from datetime import datetime, timedelta, timezone
import io
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import daily_check  # noqa: E402
from chrono_state import decisions, resume, workboard  # noqa: E402

NOW = datetime(2026, 12, 23, 12, 0, 0, tzinfo=timezone.utc)
HEADING = "## From the nightly check"


def stamp(hours_ago: float) -> str:
    return (NOW - timedelta(hours=hours_ago)).strftime("%Y-%m-%dT%H:%M:%SZ")


class CapsuleShowsTheDailyCheck(unittest.TestCase):
    def setUp(self) -> None:
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.state = Path(scratch.name) / "_state"
        self.chrono = self.state / "chrono"
        self.chrono.mkdir(parents=True)
        for patch in (
            mock.patch.object(decisions, "DECISIONS_FILE", self.chrono / "decisions.jsonl"),
            mock.patch.object(resume, "CAPSULE_PATH", self.chrono / "resume.md"),
            mock.patch.object(resume, "registry_view", return_value={
                "live": [], "deferred": [], "unclassified": {},
            }),
            mock.patch.object(resume, "pending_completions", return_value=[]),
            mock.patch.object(resume, "active_thread_charters", return_value=[]),
            mock.patch.object(resume, "_archived_debt_rows", return_value=([], False)),
        ):
            patch.start()
            self.addCleanup(patch.stop)

    def report(self, *problems: str, hours_ago: float = 9) -> None:
        (self.state / "daily-check.txt").write_text(
            "\n".join((stamp(hours_ago), *problems)) + "\n", encoding="utf-8"
        )

    def render(self, max_tokens: int = 3000) -> str:
        return resume.render_capsule("daily-check-test", max_tokens=max_tokens, now=NOW)

    def broken(self, text: str) -> list[str]:
        return text.split(HEADING, 1)[1].split("\n\n", 1)[0].splitlines()[1:]

    def test_two_problems_are_shown_in_order(self) -> None:
        self.report("The backup is old.", "Tools behind: gh.")
        self.assertEqual(self.broken(self.render()), ["- The backup is old.", "- Tools behind: gh."])

    def test_the_heading_says_when_it_was_checked(self) -> None:
        """The list can be a day old: a problem fixed this morning is still in it."""
        self.report("The backup is old.")
        self.assertIn(f"{HEADING} ({stamp(9)})\n", self.render())

    def test_seven_problems_show_five_and_name_the_file(self) -> None:
        self.report(*(f"Problem {n}." for n in range(1, 8)))
        self.assertEqual(
            self.broken(self.render()),
            [f"- Problem {n}." for n in range(1, 6)] + ["- (+2 more in _state/daily-check.txt)"],
        )

    def test_no_problems_adds_no_heading(self) -> None:
        self.report()
        text = self.render()
        self.assertNotIn(HEADING, text)
        self.assertNotIn("nightly check", text)

    def test_an_old_file_says_since_when_and_hides_its_old_problems(self) -> None:
        self.report("The backup is old.", hours_ago=37)
        text = self.render()
        self.assertIn(f"The nightly check has not run since {stamp(37)}", text)
        self.assertNotIn("The backup is old.", text)

    def test_a_file_from_last_night_is_not_old(self) -> None:
        self.report("The backup is old.", hours_ago=35)
        self.assertNotIn("has not run", self.render())

    def test_a_missing_file_says_it_has_not_run_yet(self) -> None:
        self.assertIn("The nightly check has not run yet.", self.render())

    def test_a_damaged_file_is_not_shown_as_clean(self) -> None:
        for contents in (b"", b"no time here\nThe backup is old.\n", b"\xff\xfe\n"):
            with self.subTest(contents=contents):
                (self.state / "daily-check.txt").write_bytes(contents)
                self.assertIn("_state/daily-check.txt could not be read", self.render())

    def test_the_problems_push_out_only_the_oldest_decisions(self) -> None:
        # Without this the five lines would cost Chrono all fifteen decisions
        # at the one moment they matter most: right after a summary.
        (self.chrono / "decisions.jsonl").write_text("".join(json.dumps({
            "decision_id": f"DEC-{n:04d}", "status": "confirmed", "home": "product",
            "statement": "Owner said yes. " * 30, "scope": [], "supersedes": [],
            "source_turn_ids": [], "timestamp": f"2026-12-{n:02d}T10:00:00Z",
        }) + "\n" for n in range(1, 21)), encoding="utf-8")
        with (self.chrono / workboard.WORKBOARD_REL.name).open("w", encoding="utf-8") as ledger:
            ledger.write(workboard.format_event(
                "queue", at="2026-12-20T08:00:00Z", work_id="W-" + "a" * 32, alias="DONE-ONE",
                summary="Shipped the guide", why="asked", resume_action="later"))
            ledger.write(workboard.format_event(
                "complete", at="2026-12-22T08:00:00Z", work_id="W-" + "a" * 32))
        full = self.render()
        self.report(*(f"Problem {n}: " + "x" * 400 for n in range(1, 8)))
        text = self.render(max_tokens=len(full) // 4)
        self.assertLessEqual(len(text) // 4, len(full) // 4)
        self.assertEqual(len(self.broken(text)), 6)
        shown = re.findall(r"\[DEC-(\d{4})\]", text)
        self.assertGreaterEqual(len(shown), 5)
        self.assertEqual(shown, [f"{n:04d}" for n in range(20, 20 - len(shown), -1)])
        self.assertIn(f"- (+{15 - len(shown)} older, omitted for the token bound", text)
        self.assertIn("DONE-ONE: Shipped the guide", text)


class DailyCheckWritesTheFile(unittest.TestCase):
    def setUp(self) -> None:
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name).resolve()
        self.saved = self.root / "_state/daily-check.txt"

    def check(self, count: int) -> list[str]:
        """Run main() with ``count`` made-up problems, given least important first."""
        found = [daily_check.Problem(3 if n > 2 else 1, "k", f"Problem {n:02d}.")
                 for n in range(count, 0, -1)]
        out = io.StringIO()
        with mock.patch.object(daily_check, "collect", return_value=found), \
                contextlib.redirect_stdout(out):
            self.assertEqual(daily_check.main(["--root", str(self.root)]), 0)
        return out.getvalue().splitlines()

    def test_the_time_comes_first_then_every_problem_worst_first(self) -> None:
        printed = self.check(11)
        first, *problems = self.saved.read_text(encoding="utf-8").splitlines()
        age = datetime.now(timezone.utc) - datetime.strptime(
            first, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
        self.assertLess(abs(age), timedelta(minutes=2))
        self.assertEqual(problems, [f"Problem {n:02d}." for n in range(1, 12)])
        self.assertEqual(len(printed), 8)  # what doctor and the morning brief get is unchanged

    def test_a_clean_check_leaves_only_the_time(self) -> None:
        self.check(3)
        self.check(0)
        self.assertEqual(len(self.saved.read_text(encoding="utf-8").splitlines()), 1)

    def test_a_failed_write_keeps_the_old_file_whole_and_still_prints(self) -> None:
        self.check(1)
        before = self.saved.read_text(encoding="utf-8")
        with mock.patch.object(os, "replace", side_effect=OSError("disk full")):
            self.assertEqual(self.check(2), ["Problem 01.", "Problem 02."])
        self.assertEqual(self.saved.read_text(encoding="utf-8"), before)
        self.assertEqual([p.name for p in self.saved.parent.iterdir()], ["daily-check.txt"])


if __name__ == "__main__":
    unittest.main()
