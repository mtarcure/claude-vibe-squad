from __future__ import annotations

import sys
import unittest
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[3]
PLUGIN_ROOT = REPO_ROOT / "plugins" / "chrono-vault"
SCRIPTS_ROOT = REPO_ROOT / "scripts" / "python"
sys.path.insert(0, str(PLUGIN_ROOT))
sys.path.insert(0, str(SCRIPTS_ROOT))

import clearance  # noqa: E402
import verification_contract  # noqa: E402


def _context(mode: str | None) -> dict[str, object]:
    return {
        "schema": clearance.CONTEXT_SCHEMA,
        "task_id": "TASK-2026-08-26-2250-w8b",
        "attempt_id": "d-abec618ffba249f9b5058c3c216179c7",
        "generation": 1,
        "mode": mode,
        "aperture": "default",
        "focus": None,
        "engagement_start": "2026-08-26T22:50:00Z",
    }


class ModeVocabularyTests(unittest.TestCase):
    def test_only_the_transport_sentinel_is_accepted(self) -> None:
        self.assertEqual(clearance.ACCEPTED_ENGAGEMENT_MODES, {"modeless"})
        self.assertEqual(verification_contract.SUPPORTED_MODES, clearance.ACCEPTED_ENGAGEMENT_MODES)
        self.assertEqual(clearance.validate_memory_context(_context("modeless"))["mode"], "modeless")

    def test_retired_and_missing_values_fail_closed(self) -> None:
        for mode in ("project", "bounty", "", None):
            with self.subTest(mode=mode), self.assertRaises(clearance.ClearanceError):
                clearance.validate_memory_context(_context(mode))

    def test_unknown_mode_diagnostic_names_the_offending_value(self) -> None:
        unknown = "chronoz_mode_never_7f3a"
        with self.assertRaises(clearance.ClearanceError) as denied:
            clearance.validate_memory_context(_context(unknown))
        self.assertEqual(
            str(denied.exception),
            "unsupported memory engagement mode "
            "'chronoz_mode_never_7f3a'; expected one of: modeless",
        )


if __name__ == "__main__":
    unittest.main()
