#!/usr/bin/env python3
"""Chrono's summary protections: Compact instructions, and the SessionStart hooks."""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[3]
SETTINGS = ROOT / "chrono" / ".claude" / "settings.json"
PROMPT = ROOT / "chrono" / "CLAUDE.md"


def session_start_groups() -> list[dict]:
    return json.loads(SETTINGS.read_text(encoding="utf-8"))["hooks"]["SessionStart"]


def command_for(matcher: str, needle: str) -> dict:
    for group in session_start_groups():
        if group.get("matcher") == matcher:
            for hook in group["hooks"]:
                if needle in hook["command"]:
                    return hook
    raise AssertionError(f"no SessionStart hook with matcher {matcher!r} running {needle}")


class CompactInstructionsTests(unittest.TestCase):
    def section(self) -> str:
        text = PROMPT.read_text(encoding="utf-8")
        parts = re.split(r"(?mi)^## Compact instructions$\n", text)
        self.assertEqual(len(parts), 2, "expected exactly one Compact instructions section")
        return parts[1].split("\n## ", 1)[0]

    def test_section_names_what_a_summary_must_keep(self) -> None:
        body = self.section().lower()
        for needle in (
            "word for word",
            "decisions with their dates",
            "finished or closed",
            "do not",
            "next step",
        ):
            self.assertIn(needle, body)

    def test_section_does_not_promise_reminders_that_arrive_by_themselves(self) -> None:
        # Hook settings load at a restart; this file is read again at the next summary.
        self.assertNotIn("by themselves", self.section().lower())

    def test_section_stays_short(self) -> None:
        self.assertLess(len(self.section().split()), 200)


class SessionStartHookTests(unittest.TestCase):
    def test_capsule_hook_uses_the_compact_matcher_and_stdout_mode(self) -> None:
        hook = command_for("compact", "chrono-resume-capsule.sh")
        self.assertEqual(hook["type"], "command")
        self.assertIn("--stdout", hook["command"])
        self.assertIsInstance(hook["timeout"], int)
        self.assertLessEqual(hook["timeout"], 30)

    def test_reminder_hook_runs_at_start_and_after_a_summary(self) -> None:
        for group in session_start_groups():
            if any(
                "chrono-focus-gate.sh" in h["command"] and h["command"].endswith("--reminders")
                for h in group["hooks"]
            ):
                sources = set(group["matcher"].split("|"))
                self.assertEqual(sources, {"startup", "resume", "clear", "compact"})
                return
        self.fail("no SessionStart hook runs chrono-focus-gate.sh with --reminders")

    def test_the_capsule_command_runs_from_chrono_dir_and_fits_the_hook_cap(self) -> None:
        hook = command_for("compact", "chrono-resume-capsule.sh")
        with tempfile.TemporaryDirectory() as folder:
            fixture = Path(folder)
            chrono_state = fixture / "_state" / "chrono"
            chrono_state.mkdir(parents=True)
            (fixture / "scripts").symlink_to(ROOT / "scripts")
            rows = [
                {
                    "decision_id": f"DEC-{n:04d}", "status": "confirmed", "home": "product",
                    "statement": "Owner said yes to the plan. " * 30, "scope": [],
                    "supersedes": [], "source_turn_ids": [],
                    "timestamp": f"2026-12-{(n % 28) + 1:02d}T10:00:00Z",
                }
                for n in range(1, 400)
            ]
            (chrono_state / "decisions.jsonl").write_text(
                "".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8"
            )
            result = subprocess.run(
                ["/bin/sh", "-c", hook["command"]],
                cwd=ROOT / "chrono", capture_output=True, text=True, timeout=60,
                env={
                    **os.environ,
                    "CLAUDE_PROJECT_DIR": str(ROOT / "chrono"),
                    "VAULT_ROOT": str(fixture),
                    "HOME": folder,
                },
            )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(result.stdout.startswith("# Chrono resume capsule"))
        self.assertLessEqual(len(result.stdout), 10_000)
        self.assertEqual(len(re.findall(r"(?m)^- 2026-12-\d\d .*\[DEC-\d{4}\]$", result.stdout)), 15)

    def test_the_reminder_command_runs_from_chrono_dir(self) -> None:
        hook = command_for("startup|resume|clear|compact", "chrono-focus-gate.sh")
        self.assertTrue(hook["command"].endswith("--reminders"))
        result = subprocess.run(
            ["/bin/sh", "-c", hook["command"]],
            cwd=ROOT / "chrono", capture_output=True, text=True, timeout=30,
            # Never this Mac's own vault: the hook also prints the owner's rules.
            env={**os.environ, "CLAUDE_PROJECT_DIR": str(ROOT / "chrono"), "CHRONO_VAULT_ROOT": ""},
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("classify the incoming message as FOLD / QUEUE / DROP", result.stdout)
        self.assertNotIn("FOCUS GATE WARNING", result.stdout)
        self.assertIn("Before any packet or plan edit", result.stdout)
        standard = ROOT / "docs/standards/operator-facing-output-standard.md"
        self.assertEqual(len(result.stdout.strip().splitlines()), 3 if standard.is_file() else 2)
        self.assertEqual("OPERATOR OUTPUT (" in result.stdout, standard.is_file())


if __name__ == "__main__":
    unittest.main()
