"""Check the complete, shipped work-type inventory, including hidden adapter folders."""

from __future__ import annotations

import csv
from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parents[3]
TYPES = ("light", "build", "media", "security")


class WorkTypesTableTests(unittest.TestCase):
    def test_exactly_four_shared_types_with_safety_levels(self) -> None:
        with (ROOT / "shared/specialist-runtime-map.tsv").open(encoding="utf-8", newline="") as stream:
            rows = list(csv.DictReader(stream, delimiter="\t"))
        self.assertCountEqual((row["specialist"] for row in rows), TYPES)
        for row in rows:
            with self.subTest(work_type=row["specialist"]):
                self.assertEqual(row["source_namespace"], "shared")
                self.assertIn(row["safety_level"], {"low", "medium", "high"})
                if row["specialist"] == "security":
                    self.assertEqual(row["safety_level"], "high")

    def test_only_shared_briefs_and_native_adapters_remain(self) -> None:
        self.assertEqual(list(ROOT.glob("departments/*/specialists/*.md")), [])
        self.assertEqual(list(ROOT.glob("shared/lane-role-overlay/**/*.json")), [])
        for folder, suffix in (
            ("shared/specialists", ".md"),
            ("model-lanes/claude/.claude/agents", ".md"),
            ("model-lanes/gpt-codex/.codex/agents", ".toml"),
            ("model-lanes/gemini/.gemini/agents", ".md"),
            ("model-lanes/grok/.grok/agents", ".yaml"),
            ("model-lanes/grok/.grok/prompts", ".md"),
        ):
            with self.subTest(folder=folder):
                actual = {path.name for path in (ROOT / folder).iterdir()
                          if path.is_file() and path.name != "README.md" and not path.name.startswith(".")}
                self.assertEqual(actual, {name + suffix for name in TYPES})

    def test_only_maker_and_coordinator_cards_remain(self) -> None:
        cards = ROOT / "shared/cards"
        self.assertEqual({path.stem for path in cards.glob("*.card")},
                         {"claude", "codex", "gemini", "grok", "chrono"})
        self.assertTrue((cards / "STYLE.md").is_file())


if __name__ == "__main__":
    unittest.main()
