#!/usr/bin/env python3
"""guides/ holds the ten public craft guides, short and dated; the two private ones live in the vault."""

from __future__ import annotations

from datetime import date
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts" / "python"))

import guides_check  # noqa: E402


def write(folder: Path, name: str, words: int = 100, updated: str = "2026-12-23") -> None:
    (folder / name).write_text(f"# {name}\n\nUpdated: {updated}\n\n" + "word " * words, encoding="utf-8")


class GuidesCheckTests(unittest.TestCase):
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory(prefix="guides-")
        self.addCleanup(temporary.cleanup)
        self.folder = Path(temporary.name)
        self.today = date(2026, 12, 30)

    def test_a_good_guide_passes(self) -> None:
        write(self.folder, "video.md")
        self.assertEqual(guides_check.problems(self.folder, self.today), [])

    def test_each_rule_is_reported_by_name(self) -> None:
        write(self.folder, "video.md", words=697)
        write(self.folder, "code.md", updated="2026-09-01")
        (self.folder / "security.md").write_text("# no date here\n\nbody\n", encoding="utf-8")
        write(self.folder, "shipping.md")
        write(self.folder, "poetry.md")
        found = "\n".join(guides_check.problems(self.folder, self.today))
        self.assertIn("video.md: 701 words (limit 700)", found)
        self.assertIn("code.md: updated 2026-09-01, 120 days ago (limit 60)", found)
        self.assertIn("security.md: no 'Updated: YYYY-MM-DD' line in the first 6 lines", found)
        self.assertIn("shipping.md: private guide; it lives in the vault, not here", found)
        self.assertIn("poetry.md: not on the list of guides", found)

    def test_a_missing_folder_is_a_problem_not_a_pass(self) -> None:
        self.assertEqual(guides_check.problems(self.folder / "nope", self.today), ["guides folder is missing"])

    def test_private_guides_are_checked_in_the_vault_with_the_same_rules(self) -> None:
        write(self.folder, "shipping.md")
        write(self.folder, "money.md", words=900)
        write(self.folder, "video.md")
        found = guides_check.problems(self.folder, self.today, allowed=guides_check.PRIVATE_GUIDES)
        self.assertEqual(
            found,
            ["money.md: 904 words (limit 700)", "video.md: not on the list of guides"],
        )

    def test_taste_and_tool_files_are_short_dated_lines(self) -> None:
        (self.folder / "video.md").write_text(
            "# Video\n\n2026-12-22 | warm colours, never neon | owner corrected it | feedback_example_note\n",
            encoding="utf-8",
        )
        (self.folder / "codex.md").write_text("# Codex\n\nno date on this line\n", encoding="utf-8")
        (self.folder / "grok.md").write_text("# Grok\n\n" + "2026-12-22 | a | b | c\n" * 200, encoding="utf-8")
        self.assertEqual(
            guides_check.taste_problems(self.folder),
            [
                "codex.md: line 3 does not start 'YYYY-MM-DD | '",
                "grok.md: 1402 words (limit 900)",
            ],
        )

    def test_the_list_is_ten_public_and_two_private_and_stays_under_fifteen(self) -> None:
        self.assertEqual(len(guides_check.PUBLIC_GUIDES), 10)
        self.assertEqual(guides_check.PRIVATE_GUIDES, ("shipping", "money"))
        self.assertTrue({"websites-apps", "bug-hunting"} <= set(guides_check.PUBLIC_GUIDES))
        self.assertLessEqual(len(guides_check.PUBLIC_GUIDES + guides_check.PRIVATE_GUIDES), 15)

    def test_everything_is_checked_in_one_call_and_each_line_says_where(self) -> None:
        root, vault = self.folder / "squad", self.folder / "vault"
        for sub in ("guides", "taste", "tools"):
            (vault / "Chrono" / sub).mkdir(parents=True)
        (root / "guides").mkdir(parents=True)
        write(root / "guides", "video.md", words=900)
        write(vault / "Chrono/guides", "money.md", updated="2026-09-01")
        (vault / "Chrono/taste/owner.md").write_text("no date\n", encoding="utf-8")
        self.assertEqual(guides_check.all_problems(root, vault, self.today), [
            "video.md: 904 words (limit 700)",
            "vault guides/money.md: updated 2026-09-01, 120 days ago (limit 60)",
            "vault taste/owner.md: line 1 does not start 'YYYY-MM-DD | '",
        ])

    def test_a_squad_without_the_private_vault_checks_only_its_own_guides(self) -> None:
        root = self.folder / "squad"
        (root / "guides").mkdir(parents=True)
        write(root / "guides", "video.md")
        self.assertEqual(guides_check.all_problems(root, self.folder / "no-vault", self.today), [])

    def test_the_real_folder_passes_when_it_exists(self) -> None:
        real = ROOT / "guides"
        if real.is_dir():
            self.assertEqual(guides_check.problems(real, date.today(), stale_days=10_000), [])


if __name__ == "__main__":
    unittest.main()
