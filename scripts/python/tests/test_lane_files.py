"""The small instruction file of each lane describes how the squad works now.

Gemini and Grok load theirs by themselves for a job in the squad's own project.
Until 2026-12-23 they still sent the worker to a role file, a roster and mode
documents before the job.
"""

from __future__ import annotations

from pathlib import Path
import tomllib
import unittest

ROOT = Path(__file__).resolve().parents[3]
LANES = ROOT / "model-lanes"
OLD_WAYS = ("specialist", "roster", "mode/profile", "capability_gap")


class LaneFileTests(unittest.TestCase):
    def setUp(self) -> None:
        self.gemini = (LANES / "gemini" / "GEMINI.md").read_text(encoding="utf-8")
        self.grok = (LANES / "grok" / "GROK.md").read_text(encoding="utf-8")

    def test_neither_file_describes_the_old_way(self) -> None:
        for name, text in (("GEMINI.md", self.gemini), ("GROK.md", self.grok)):
            for old in OLD_WAYS:
                with self.subTest(file=name, old=old):
                    self.assertNotIn(old, text.lower())

    def test_both_files_are_short(self) -> None:
        self.assertLessEqual(len(self.gemini.split()), 150)
        self.assertLessEqual(len(self.grok.split()), 80)

    def test_gemini_knows_where_it_stands_and_what_it_may_do(self) -> None:
        for needle in ("../../", "absolute path", "Google", "sources", "spend", "publish", "send"):
            with self.subTest(needle=needle):
                self.assertIn(needle, self.gemini)

    def test_grok_keeps_its_hands_off_the_owners_servers(self):
        # Only in the launch text: from the lane file alone it was missed in one of two runs (2026-12-24).
        source = (LANES.parent / "bin" / "board-supervisor.sh").read_text(encoding="utf-8")
        launcher = " ".join(source.split("    def grok_role_launcher(", 1)[1].replace('"', "").split())
        for needle in ("never call a wallet, paid media or account server", "not even to search or read",
                       "a vault server", "they open the owner's signed-in Chrome",
                       "sub-agents are bound by this too"):
            with self.subTest(needle=needle):
                self.assertIn(needle, launcher)

    def test_codex_helpers_start_without_the_parent_conversation(self) -> None:
        # Copying the conversation can fail with `no rollout found`.
        for work_type in ("light", "build", "media", "security"):
            with self.subTest(type=work_type):
                path = LANES / "gpt-codex" / ".codex" / "agents" / f"{work_type}.toml"
                adapter = tomllib.loads(path.read_text(encoding="utf-8"))
                self.assertIn('When you start a sub-agent, pass `fork_turns: "none"`',
                              adapter["developer_instructions"])


if __name__ == "__main__":
    unittest.main()
