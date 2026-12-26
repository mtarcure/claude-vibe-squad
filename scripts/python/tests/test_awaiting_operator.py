#!/usr/bin/env python3
"""bin/awaiting-operator.sh: add and clear one line in _state/chrono/awaiting-operator.md."""

from __future__ import annotations

import os
from pathlib import Path
import re
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[3]
HELPER = ROOT / "bin" / "awaiting-operator.sh"
SEGMENT = ROOT / "bin" / "vs-needs-you-segment.sh"
LINE = re.compile(r"^- \d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z \| (?P<q>[^|]+) \| (?P<w>[^|]+)$")


class AwaitingOperatorTests(unittest.TestCase):
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory(prefix="awaiting-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.file = self.root / "_state" / "chrono" / "awaiting-operator.md"
        self.env = {**os.environ, "VAULT_ROOT": str(self.root)}

    def run_helper(self, *args: str, expected: int = 0) -> subprocess.CompletedProcess[str]:
        result = subprocess.run(
            ["/bin/bash", str(HELPER), *args], env=self.env, capture_output=True,
            text=True, timeout=30,
        )
        self.assertEqual(result.returncode, expected, result.stderr)
        return result

    def status_bar(self) -> str:
        return subprocess.run(
            ["/bin/bash", str(SEGMENT)], env=self.env, capture_output=True, text=True, timeout=10,
        ).stdout

    def lines(self) -> list[str]:
        return self.file.read_text(encoding="utf-8").splitlines() if self.file.exists() else []

    def test_add_creates_the_file_and_writes_one_well_formed_line(self) -> None:
        self.run_helper("add", "Pick the region?", "chat, 2026-12-23")
        lines = self.lines()
        self.assertEqual(len(lines), 1)
        match = LINE.match(lines[0])
        self.assertIsNotNone(match, lines[0])
        self.assertEqual(match["q"], "Pick the region?")
        self.assertEqual(match["w"], "chat, 2026-12-23")

    def test_add_appends_and_keeps_every_other_line(self) -> None:
        self.file.parent.mkdir(parents=True)
        self.file.write_text("- 2026-12-01T00:00:00Z | Old question? | chat\n", encoding="utf-8")
        self.run_helper("add", "New question?", "pane")
        self.assertEqual(len(self.lines()), 2)
        self.assertEqual(self.lines()[0], "- 2026-12-01T00:00:00Z | Old question? | chat")

    def test_pipes_and_newlines_cannot_break_the_line(self) -> None:
        self.run_helper("add", "A | B\nsecond line?", "chat | pane")
        match = LINE.match(self.lines()[0])
        self.assertIsNotNone(match, self.lines())
        self.assertEqual(match["q"], "A / B second line?")
        self.assertEqual(match["w"], "chat / pane")

    def test_empty_question_or_place_is_refused(self) -> None:
        self.run_helper("add", "", "chat", expected=3)
        self.run_helper("add", "Q?", "  ", expected=3)
        self.assertEqual(self.lines(), [])

    def test_clear_removes_the_one_line_that_contains_the_text(self) -> None:
        self.run_helper("add", "Pick the region?", "chat")
        self.run_helper("add", "Keep Atlas off the worker lanes?", "chat")
        result = self.run_helper("clear", "the region")
        self.assertIn("cleared 1", result.stdout)
        self.assertEqual(len(self.lines()), 1)
        self.assertIn("worker lanes", self.lines()[0])

    def test_clear_by_the_utc_stamp(self) -> None:
        self.file.parent.mkdir(parents=True)
        self.file.write_text(
            "- 2026-12-01T00:00:00Z | Same words? | a\n- 2026-12-02T00:00:00Z | Same words? | b\n",
            encoding="utf-8",
        )
        self.run_helper("clear", "2026-12-02T00:00:00Z")
        self.assertEqual(self.lines(), ["- 2026-12-01T00:00:00Z | Same words? | a"])

    def test_every_stamp_the_status_bar_counts_can_be_cleared(self) -> None:
        """A line written by hand once had no seconds: it was not counted and not clearable."""
        for stamp in ("2026-12-01T00:00Z", "2026-12-01T00:00:00Z", "2026-12-01T00:00:00.5+00:00"):
            for needle in ("the region", stamp):
                with self.subTest(stamp=stamp, needle=needle):
                    self.file.parent.mkdir(parents=True, exist_ok=True)
                    self.file.write_text(
                        f"- {stamp} | Pick the region? | chat\n- 2026-12-02T00:00:00Z | Another? | chat\n",
                        encoding="utf-8",
                    )
                    self.assertIn("needs you: 2", self.status_bar())
                    self.run_helper("clear", needle)
                    self.assertEqual(self.lines(), ["- 2026-12-02T00:00:00Z | Another? | chat"])

    def test_clear_refuses_no_match_or_several_and_changes_nothing(self) -> None:
        self.run_helper("add", "Same words? one", "a")
        self.run_helper("add", "Same words? two", "b")
        before = self.file.read_text(encoding="utf-8")
        none = self.run_helper("clear", "nothing like this", expected=3)
        self.assertIn("no entry", none.stderr)
        several = self.run_helper("clear", "Same words", expected=3)
        self.assertIn("2 entries match", several.stderr)
        self.assertEqual(self.file.read_text(encoding="utf-8"), before)

    def test_clear_on_a_missing_file_is_a_refusal_not_a_crash(self) -> None:
        self.run_helper("clear", "anything", expected=3)

    def test_list_prints_the_lines(self) -> None:
        self.run_helper("add", "Pick the region?", "chat")
        self.assertIn("Pick the region?", self.run_helper("list").stdout)

    def test_the_status_bar_reader_counts_what_the_helper_writes(self) -> None:
        self.run_helper("add", "Pick the region?", "chat")
        self.run_helper("add", "Another?", "chat")
        self.assertIn("needs you: 2", self.status_bar())
        self.run_helper("clear", "Another?")
        self.assertIn("needs you: 1", self.status_bar())

    def test_usage_with_no_arguments(self) -> None:
        result = self.run_helper(expected=2)
        self.assertIn("awaiting-operator.sh add", result.stderr + result.stdout)


if __name__ == "__main__":
    unittest.main()
