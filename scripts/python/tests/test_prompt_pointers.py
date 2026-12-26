#!/usr/bin/env python3
"""No live file points at a part of Chrono's prompt that is not there."""

from __future__ import annotations

from pathlib import Path
import re
import subprocess
import unittest

ROOT = Path(__file__).resolve().parents[3]
HISTORY = ("docs/archive/", "docs/research/", "docs/superpowers/", "CHANGELOG.md")  # says what was true then
SECTION = re.compile(r"chrono/CLAUDE\.md`?(?:\]\([^)]*\))?,?[\s#>]*§[\s#>]*([A-Z][^`.;,()|]*)")
NUMBERED_STEP = re.compile(r"Dispatch[\s#>]+steps?[\s#>]+\d|chrono/CLAUDE\.md`?[\s#>]+(?:Dispatch\b|step \d)")
SOUL = re.compile(r"""chrono/SOUL\.md|\./SOUL\.md|["']SOUL\.md["']""")


def tracked_text() -> dict[str, str]:
    names = subprocess.run(["git", "ls-files", "-z"], cwd=ROOT, capture_output=True, text=True, check=True).stdout
    texts = {}
    for name in names.split("\0"):
        path = ROOT / name
        if not name or name.startswith(HISTORY) or path == Path(__file__).resolve() or not path.is_file():
            continue
        try:
            texts[name] = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
    return texts


def wrong_pointers(texts: dict[str, str], headings: list[str]) -> list[str]:
    wrong = []
    for name, text in texts.items():
        wrong += [f"{name}: § {found.strip()}" for found in SECTION.findall(text)
                  if not any(" ".join(found.split()).startswith(heading) for heading in headings)]
        wrong += [f"{name}: {found.group()!r}" for found in NUMBERED_STEP.finditer(text)]
        if SOUL.search(text):
            wrong.append(f"{name}: names chrono/SOUL.md")
    return wrong


class PromptPointerTests(unittest.TestCase):
    def test_every_named_section_exists(self) -> None:
        if not (ROOT / ".git").exists():
            self.skipTest("needs the list of tracked files")
        prompt = (ROOT / "chrono" / "CLAUDE.md").read_text(encoding="utf-8")
        headings = re.findall(r"(?m)^#{2,3} (.+)$", prompt)
        texts = tracked_text()
        # The search does find pointers: root CLAUDE.md has one, broken over two lines or not.
        self.assertTrue(SECTION.search(texts["CLAUDE.md"]))
        self.assertEqual(wrong_pointers(texts, headings), [])
        self.assertFalse((ROOT / "chrono" / "SOUL.md").exists())

    def test_the_search_sees_each_kind_of_wrong_pointer(self) -> None:
        for bad in ("see `chrono/CLAUDE.md` § Gone", "see `chrono/CLAUDE.md`\n  § Gone", "read chrono/SOUL.md",
                    "`chrono/CLAUDE.md`\n  Dispatch steps 4-5", "chrono/CLAUDE.md step 7", "Dispatch step 2"):
            with self.subTest(bad=bad):
                self.assertEqual(len(wrong_pointers({"a.md": bad}, ["Memory"])), 1)
        self.assertEqual(wrong_pointers({"a.md": "`chrono/CLAUDE.md` § Memory."}, ["Memory"]), [])


if __name__ == "__main__":
    unittest.main()
