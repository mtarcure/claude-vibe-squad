"""Chrono's own folder switches off what Chrono does not use. Workers keep all of it.

This checks the files. Which add-ons and skills a session really loads, only a
live start can show.
"""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))

from scripts.python.tests.public_checkout import is_withheld  # noqa: E402

CHRONO_SETTINGS = ROOT / "chrono" / ".claude" / "settings.json"
SECURITY_ADD_ONS = (
    "audit-context-building", "building-secure-contracts", "entry-point-analyzer", "fp-check",
    "mutation-testing", "property-based-testing", "semgrep-rule-creator",
    "spec-to-code-compliance", "static-analysis", "trailmark", "variant-analysis",
)
# They teach roles and modes, which Chrono's prompt no longer has.
OLD_SKILLS = (
    "cross-family-review-routing", "dispatch-packet-authoring", "lane-budget-estimation",
)


class ChronoSettingsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.settings = json.loads(CHRONO_SETTINGS.read_text(encoding="utf-8"))

    def test_the_security_add_ons_are_off_for_chrono(self) -> None:
        # fp-check's stop hook alone interrupted unrelated work 56 times in 30 days.
        self.assertEqual(self.settings["enabledPlugins"],
                         {f"{name}@trailofbits": False for name in SECURITY_ADD_ONS})

    def test_the_old_skills_are_hidden_but_still_there(self) -> None:
        self.assertEqual(self.settings["skillOverrides"], {name: "off" for name in OLD_SKILLS})
        for name in OLD_SKILLS:
            with self.subTest(skill=name):
                path = ROOT / ".claude" / "skills" / name / "SKILL.md"
                if is_withheld(path):
                    self.skipTest("the public export omits this private skill")
                self.assertTrue(path.is_file(), name)

    def test_fast_mode_stays_off(self) -> None:
        # A saved fast mode switch stopped every answer: Opus 5.6 refuses it.
        self.assertIs(self.settings["fastMode"], False)

    def test_both_start_hooks_are_still_there(self) -> None:
        matchers = [group["matcher"] for group in self.settings["hooks"]["SessionStart"]]
        self.assertEqual(matchers, ["compact", "startup|resume|clear|compact"])

    def test_nothing_here_sets_the_window_or_reaches_the_workers(self) -> None:
        self.assertNotIn("autocompact", json.dumps(self.settings).lower().replace("_", ""))
        # The settings at the top of the repository reach every worker lane.
        shared = json.loads((ROOT / ".claude" / "settings.json").read_text(encoding="utf-8"))
        self.assertFalse({"enabledPlugins", "skillOverrides"} & set(shared))


if __name__ == "__main__":
    unittest.main()
