#!/usr/bin/env python3
"""The start hook prints fixed reminders and the owner's rules once per session."""

from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[3]
PYTHON_DIR = ROOT / "scripts" / "python"
if str(PYTHON_DIR) not in sys.path:
    sys.path.insert(0, str(PYTHON_DIR))

from chrono_state import focus_gate, workboard  # noqa: E402

HOOK = ROOT / "bin" / "chrono-focus-gate.sh"
OUTPUT_STANDARD = ROOT / "docs" / "standards" / "operator-facing-output-standard.md"
HEADING = "OWNER'S RULES (they hold all day):"


def without_vault() -> dict[str, str]:
    """This Mac's environment may name the real vault. A test must never read it."""
    return {key: value for key, value in os.environ.items() if key != "CHRONO_VAULT_ROOT"}


class FixedReminderTests(unittest.TestCase):
    @unittest.skipUnless(OUTPUT_STANDARD.exists(), "private input is not published")
    def test_fixed_reminders_are_the_three_lines_in_order(self) -> None:
        lines = focus_gate.fixed_reminders().splitlines()
        self.assertEqual(len(lines), 3)
        self.assertEqual(lines[0], focus_gate.ANCHOR_CLASSIFY)
        self.assertEqual(lines[1], focus_gate.ANCHOR_MECHANISM)
        self.assertTrue(lines[2].startswith("OPERATOR OUTPUT ("))

    def test_absent_output_standard_sends_only_the_two_rule_lines(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            missing = Path(folder) / "gone.md"
            with mock.patch.object(focus_gate, "_OUTPUT_STANDARD_PATH", missing):
                lines = focus_gate.fixed_reminders().splitlines()
        self.assertEqual(lines, [focus_gate.ANCHOR_CLASSIFY, focus_gate.ANCHOR_MECHANISM])

    def test_reminders_option_prints_them_and_reads_no_input(self) -> None:
        result = subprocess.run(
            [sys.executable, "-B", "-m", "chrono_state.focus_gate", "--reminders"],
            cwd=PYTHON_DIR, capture_output=True, text=True, stdin=subprocess.DEVNULL,
            env={**without_vault(), "PYTHONPATH": str(PYTHON_DIR)}, timeout=20,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.rstrip("\n"), focus_gate.fixed_reminders())

    def test_shell_hook_reminders_option_runs_without_a_pane(self) -> None:
        environment = {
            **without_vault(),
            "CHRONO_FOCUS_GATE_PYTHON": sys.executable,
            "CHRONO_FOCUS_GATE_PANE_HELPER": "/nonexistent-pane-helper.sh",
        }
        environment.pop("TMUX_PANE", None)
        result = subprocess.run(
            ["/bin/bash", str(HOOK), "--reminders"],
            capture_output=True, text=True, stdin=subprocess.DEVNULL,
            env=environment, cwd=tempfile.gettempdir(), timeout=20,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.rstrip("\n"), focus_gate.fixed_reminders())


class OwnerRulesTests(unittest.TestCase):
    """Made-up rules in a made-up vault, through the command the hook runs."""

    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.vault = Path(folder.name)
        self.rules = self.vault / "Chrono" / "taste" / "owner.md"

    def write(self, *lines: str) -> None:
        self.rules.parent.mkdir(parents=True, exist_ok=True)
        self.rules.write_text("\n".join(lines) + "\n", encoding="utf-8")

    def printed(self, vault: str | None = None) -> str:
        environment = {**without_vault(), "CHRONO_FOCUS_GATE_PYTHON": sys.executable,
                       "CHRONO_VAULT_ROOT": str(self.vault) if vault is None else vault}
        result = subprocess.run(
            ["/bin/bash", str(HOOK), "--reminders"], capture_output=True, text=True,
            stdin=subprocess.DEVNULL, env=environment, cwd=self.vault, timeout=20,
        )
        self.assertEqual((result.returncode, result.stderr), (0, ""))
        return result.stdout

    def test_the_rules_follow_the_fixed_reminders(self) -> None:
        self.write("# Made-up rules", "", "2026-01-02 | Tea before noon | made up")
        lines = self.printed().splitlines()
        self.assertEqual(lines, [
            *focus_gate.fixed_reminders().splitlines(), HEADING,
            "# Made-up rules", "", "2026-01-02 | Tea before noon | made up",
        ])

    def test_no_file_or_no_vault_prints_only_the_fixed_reminders(self) -> None:
        for vault in (None, "", "/nonexistent-vault"):
            with self.subTest(vault=vault):
                self.assertEqual(self.printed(vault).rstrip("\n"), focus_gate.fixed_reminders())

    def test_an_unreadable_file_costs_one_warning_and_nothing_else(self) -> None:
        self.write("x")
        self.rules.write_bytes(b"\xff\xfe\x00")
        lines = self.printed().splitlines()
        self.assertEqual(lines[:-1], focus_gate.fixed_reminders().splitlines())
        self.assertIn("FOCUS GATE WARNING", lines[-1])

    def test_the_oldest_rules_go_when_the_text_is_too_long(self) -> None:
        # Not in date order, as in real life. Claude Code keeps 10,000 characters of a hook's text.
        days = [7, 1, 28, 3, 15, 2, 20, 9, 11, 5]
        self.write("# Made-up rules", *(f"2026-01-{day:02d} | rule {day} | " + "é" * 1300 for day in days))
        text = self.printed()
        self.assertLessEqual(len(text), 10_000)
        kept = [day for day in days if f"| rule {day} |" in text]
        gone = sorted(set(days) - set(kept))
        self.assertTrue(gone)
        self.assertLess(max(gone), min(kept))
        self.assertGreater(len(text) + 1300, 9_900, "more was left out than the limit asks")
        note = [line for line in text.splitlines() if "left out" in line]
        self.assertEqual(len(note), 1)
        self.assertIn(str(len(gone)), note[0])

    def test_text_that_is_not_rules_cannot_break_the_limit(self) -> None:
        self.write("no date here " * 2000, "2026-01-02 | Tea before noon | made up")
        text = self.printed()
        self.assertLessEqual(len(text), 10_000)
        self.assertIn("left out", text)


class PromptCarriesOnlyTheItem(unittest.TestCase):
    def test_prompt_anchor_leaves_out_the_fixed_lines(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            ledger = Path(folder) / workboard.WORKBOARD_REL
            ledger.parent.mkdir(parents=True)
            workboard.append_event(
                "start", path=ledger, event_id="EV-REM-1", at="2026-12-23T07:00:00Z",
                item_id="REM-A", summary="check the reminders",
                why="fixed lines are sent once", next_action="run the reminder test",
            )
            decision = focus_gate.decide(focus_gate.USER_PROMPT_SUBMIT, ledger_path=ledger)
        self.assertTrue(decision.allow)
        self.assertFalse(decision.fail_open)
        self.assertIn("ACTIVE ITEM: check the reminders", decision.message)
        self.assertIn("NEXT ACTION: run the reminder test", decision.message)
        for line in focus_gate.fixed_reminders().splitlines():
            self.assertNotIn(line, decision.message)


if __name__ == "__main__":
    unittest.main()
