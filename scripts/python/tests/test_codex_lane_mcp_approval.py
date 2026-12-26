"""Every enabled MCP server in the Codex lane file must pre-approve its tools.

`codex exec` has nobody to ask, and an approval request there is a refusal.
Measured over 349 Codex jobs: 34 of 35 browser-server calls (playwright 20,
chrome-devtools 14) were refused because those two tables lacked
`default_tools_approval_mode`, while the servers that had it (chrono-vault
2361 of 2361, sequential-thinking 136 of 136) worked.
"""
from __future__ import annotations

import sys
import tomllib
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))

from scripts.python.tests.public_checkout import is_withheld  # noqa: E402

LANE_CONFIG = ROOT / "model-lanes" / "gpt-codex" / ".codex" / "config.toml"
SETTING = "default_tools_approval_mode"
requires_lane_config = unittest.skipIf(is_withheld(LANE_CONFIG), "the Codex lane config is private")


def servers_missing_the_setting(config: dict) -> list[str]:
    """Names of enabled servers that do not carry the approval setting."""
    return sorted(
        name
        for name, table in config.get("mcp_servers", {}).items()
        if table.get("enabled", True) is not False and table.get(SETTING) != "approve"
    )


class CodexLaneMcpApprovalTests(unittest.TestCase):
    @requires_lane_config
    def test_every_enabled_server_in_the_lane_file_pre_approves_its_tools(self) -> None:
        config = tomllib.loads(LANE_CONFIG.read_text(encoding="utf-8"))
        self.assertEqual(servers_missing_the_setting(config), [])

    @requires_lane_config
    def test_the_two_browser_servers_are_present_and_approved(self) -> None:
        # Positive control: the check is about these two, so they must be there.
        servers = tomllib.loads(LANE_CONFIG.read_text(encoding="utf-8"))["mcp_servers"]
        for name in ("playwright", "chrome-devtools"):
            self.assertEqual(servers[name][SETTING], "approve", name)

    def test_the_checker_flags_a_server_without_the_setting(self) -> None:
        # Negative control, and disabled servers are not required to carry it.
        config = {"mcp_servers": {
            "bare": {"command": "x"},
            "prompting": {SETTING: "prompt"},
            "ok": {SETTING: "approve"},
            "off": {"enabled": False},
        }}
        self.assertEqual(servers_missing_the_setting(config), ["bare", "prompting"])


if __name__ == "__main__":
    unittest.main()
