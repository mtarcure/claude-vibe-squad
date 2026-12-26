#!/usr/bin/env python3
"""The root AGENTS.md and GEMINI.md are read by every Codex and Gemini worker at task start.

Until v3 they ordered the worker to read CLAUDE.md, brain-map.md, routing.md and
model-runtime-map.md first: about 5,300 words, before the task. They now say one
thing: follow CLAUDE.md. The files must stay, because the tools load them by name.
"""

from __future__ import annotations

from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[3]
BANNED = ("brain-map", "routing.md", "model-runtime-map", "specialists/")


class RootAdapterTests(unittest.TestCase):
    def test_each_adapter_is_short_and_points_only_at_claude_md(self) -> None:
        for name in ("AGENTS.md", "GEMINI.md"):
            with self.subTest(name=name):
                text = (ROOT / name).read_text(encoding="utf-8")
                self.assertLessEqual(len(text.split()), 40)
                self.assertIn("`CLAUDE.md`", text)
                for banned in BANNED:
                    self.assertNotIn(banned, text)


if __name__ == "__main__":
    unittest.main()
