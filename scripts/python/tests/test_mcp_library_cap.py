"""The shared `mcp` library must stay below its next major version.

Five homemade MCP servers under plugins/ import FastMCP from it. A new major
release would break all five at once, so every place that declares the
requirement carries an upper limit below 2.
"""
from __future__ import annotations

import re
import tomllib
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]


def _caps_below_two(specifier: str) -> bool:
    return bool(re.search(r"(^|,)<2(\.0){0,2}(,|$)", specifier.replace(" ", "")))


class McpLibraryCapTests(unittest.TestCase):
    def test_pyproject_caps_mcp_below_two(self) -> None:
        data = tomllib.loads((ROOT / "pyproject.toml").read_text())
        found = [d for d in data["project"]["dependencies"] if re.match(r"mcp\b", d)]
        self.assertEqual(len(found), 1, found)
        self.assertTrue(_caps_below_two(found[0][3:]), found[0])

    def test_lock_file_records_the_same_cap(self) -> None:
        lock = (ROOT / "uv.lock").read_text()
        match = re.search(r'\{ name = "mcp", specifier = "([^"]+)" \}', lock)
        self.assertIsNotNone(match)
        self.assertTrue(_caps_below_two(match.group(1)), match.group(1))

    def test_recon_plugin_requirements_cap_mcp_below_two(self) -> None:
        lines = (ROOT / "plugins/chrono-recon/requirements.txt").read_text().splitlines()
        found = [line for line in lines if re.match(r"mcp\b", line)]
        self.assertEqual(len(found), 1, found)
        self.assertTrue(_caps_below_two(found[0][3:]), found[0])

    def test_the_checker_rejects_an_open_ended_range(self) -> None:
        # Negative control: the helper must not say yes to everything.
        self.assertFalse(_caps_below_two(">=1.27"))
        self.assertFalse(_caps_below_two(">=1.27.0"))
        self.assertTrue(_caps_below_two(">=1.27,<2"))
        self.assertTrue(_caps_below_two(">=1.27.0,<2"))


if __name__ == "__main__":
    unittest.main()
