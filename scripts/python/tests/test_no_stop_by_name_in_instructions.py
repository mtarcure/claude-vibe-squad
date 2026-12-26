#!/usr/bin/env python3
"""No instruction file may show a command that stops processes by name."""

from __future__ import annotations

from pathlib import Path
import re
import subprocess
import unittest

ROOT = Path(__file__).resolve().parents[3]

# Instruction files: what workers and Chrono read as instructions.
INSTRUCTION_GLOBS = (
    "CLAUDE.md",
    "AGENTS.md",
    "GEMINI.md",
    "chrono/**/*.md",
    "shared/**/*.md",
    "departments/**/*.md",
    "model-lanes/**/*.md",
    ".claude/skills/**/*.md",
    ".claude/commands/**/*.md",
)

STOP_BY_NAME = re.compile(
    r"(?<![\w-])(?:pkill|killall)(?![\w-])"
    r"|pgrep\b[^|\n]*\|[^|\n]*xargs[^|\n]*\bkill\b"
    r"|\bkill\b[^\n]*\$\(\s*pgrep\b"
)
# A line that forbids the command is allowed to name it.
FORBIDDEN_WORDING = re.compile(r"\b(?:never|no|not|don't|do not|must not|without)\b", re.IGNORECASE)


def tracked_instruction_files() -> list[Path]:
    listing = subprocess.run(
        ["git", "-C", str(ROOT), "ls-files", "-z"],
        check=True, capture_output=True,
    ).stdout.decode("utf-8").split("\0")
    tracked = {ROOT / name for name in listing if name}
    found: set[Path] = set()
    for pattern in INSTRUCTION_GLOBS:
        found.update(path for path in ROOT.glob(pattern) if path in tracked and path.is_file())
    return sorted(found)


def stop_by_name_lines(text: str) -> list[tuple[int, str]]:
    return [
        (number, line.strip())
        for number, line in enumerate(text.splitlines(), start=1)
        if STOP_BY_NAME.search(line) and not FORBIDDEN_WORDING.search(line)
    ]


class StopByNameDetector(unittest.TestCase):
    def test_detector_flags_the_old_cleanup_loop(self) -> None:
        line = '    pkill -f "user-data-dir=${profile}"'
        self.assertEqual(stop_by_name_lines(line), [(1, line.strip())])

    def test_detector_flags_pgrep_pipe_and_substitution(self) -> None:
        self.assertTrue(stop_by_name_lines("pgrep -f chrome | xargs kill"))
        self.assertTrue(stop_by_name_lines("kill -9 $(pgrep -f chrome)"))
        self.assertTrue(stop_by_name_lines("sudo killall Chrome"))

    def test_detector_allows_a_line_that_forbids_it(self) -> None:
        self.assertEqual(stop_by_name_lines("Never use `pkill` or `killall` by name."), [])

    def test_detector_ignores_words_that_only_contain_the_name(self) -> None:
        self.assertEqual(stop_by_name_lines("see bin/pkill-guard.sh and killall-check"), [])


class InstructionFiles(unittest.TestCase):
    def test_the_scan_sees_the_files_that_matter(self) -> None:
        names = {path.relative_to(ROOT).as_posix() for path in tracked_instruction_files()}
        for kind in ("light", "build", "media", "security"):
            self.assertIn(f"shared/specialists/{kind}.md", names)
        self.assertIn("model-lanes/gpt-codex/AGENTS.md", names)
        self.assertIn("chrono/CLAUDE.md", names)

    def test_no_instruction_file_shows_a_stop_by_name_command(self) -> None:
        offenders = []
        for path in tracked_instruction_files():
            text = path.read_text(encoding="utf-8", errors="replace")
            for number, line in stop_by_name_lines(text):
                offenders.append(f"{path.relative_to(ROOT)}:{number}: {line}")
        self.assertEqual(offenders, [], "stop only a process you started, by its number")


if __name__ == "__main__":
    unittest.main()
