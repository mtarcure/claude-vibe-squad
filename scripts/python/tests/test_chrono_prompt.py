#!/usr/bin/env python3
"""chrono/CLAUDE.md is the one instruction file Chrono loads; it must stay short and true.

Every command and guide it names must exist, and what the design says survives must
be there: the held actions, the stop-by-number rule, the summary rule. The practice
squad sends one job of each type with the send line as it stands in the file.
"""

from __future__ import annotations

import os
from pathlib import Path
import re
import sys
import unittest

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))

from scripts.python.dispatch_context_builder import resolve_model  # noqa: E402
from scripts.python.tests.public_checkout import is_withheld  # noqa: E402

PROMPT = ROOT / "chrono" / "CLAUDE.md"
WORD_LIMIT = 2500

HELD_ACTIONS = (  # the nine of root rule 6, in the prompt's own words
    "Publishing or deploying", "posting or contacting people", "spending or moving money", "paid media",
    "changing credentials", "changing a live system", "deleting or cleaning up anything that cannot be rebuilt",
    "any offensive security step outside your own copy", "running malware",
)
# Made while the squad runs, so a fresh copy does not have them.
RUNTIME_FILES = {"../_state/chrono/resume.md", "_state/active-tasks.json", "departments/coding/outbox/"}


class ChronoPromptTests(unittest.TestCase):
    text = PROMPT.read_text(encoding="utf-8")

    def section(self, title: str) -> str:
        self.assertEqual(self.text.count(f"\n## {title}\n"), 1, title)
        return self.text.split(f"\n## {title}\n", 1)[1].split("\n## ", 1)[0]

    def test_it_stays_short(self) -> None:
        self.assertLessEqual(len(self.text.split()), WORD_LIMIT)

    def test_no_placeholder_and_no_mode_flag_is_left(self) -> None:
        for marker in ("goes here when it is built", "<FILL", "TODO", "--mode"):
            self.assertNotIn(marker, self.text)

    @unittest.skipIf(is_withheld("bench/practice/prompt_names.py"),
                     "the public export omits the practice prompt checker")
    def test_every_command_and_file_it_names_exists(self) -> None:
        from bench.practice.prompt_names import missing_names

        self.assertEqual(set(missing_names(PROMPT, ROOT)) - RUNTIME_FILES, set())

    def test_core_commands_and_guide_are_present(self) -> None:
        for name in ("bin/memory-search", "bin/allowance", "bin/charter.sh", "bin/awaiting-operator.sh",
                     "bin/workboard-append.sh", "scripts/send-task.sh", "guides/models.md"):
            self.assertIn(name, self.text)
            self.assertTrue((ROOT / name).is_file(), name)

    def test_every_command_it_starts_directly_can_be_started(self) -> None:
        named = set(re.findall(r"(?<!bash )\.\./((?:bin|scripts)/[\w.-]+)", self.text))
        self.assertGreater(len(named), 7)
        for relative in sorted(named):
            self.assertTrue(os.access(ROOT / relative, os.X_OK), relative)

    def test_what_it_says_about_the_with_line_and_ultra_holds(self) -> None:
        self.assertIn("`shared/specialists/<type>.md`", self.section("Writing a brief"))
        for kind in re.findall(r"`(\w+)` \(", self.section("Choosing who").split("The model:")[0]):
            self.assertIn("skill folder", (ROOT / f"shared/specialists/{kind}.md").read_text(encoding="utf-8"))
        self.assertIn("a browser (Codex, not in `light`)", self.section("Writing a brief"))  # Claude's is the owner's
        self.assertIn("'blind' in the brief", self.section("Sending it"))  # security.md acts on that word
        self.assertIn("on Codex as `MODEL=ultra`", self.section("Speed"))
        self.assertTrue(resolve_model("codex", "ultra", "normal", ROOT).endswith(".ultra"))

    def test_what_must_survive_is_still_there(self) -> None:
        for action in HELD_ACTIONS:
            self.assertIn(action, self.section("What needs their yes"))
        self.assertIn("Never stop a program by its name", self.text)
        for name in ("RECORD_THREAD", "WRITE_SCOPE", "SPEED", "RISK", "board/<task>", "No modes."):
            self.assertIn(name, self.text)
        # Three is one go, never a ceiling: on December 24 the good hours had more than three running.
        self.assertIn("up to 3 jobs in one go, more while those run, up to 10 models in all", self.text)
        # Compact instructions: test_chrono_compact_hooks.py. Start Of Session: test_resume_entrypoints.py.


if __name__ == "__main__":
    unittest.main()
