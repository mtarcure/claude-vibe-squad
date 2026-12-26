"""Consumer oracle for universal rails in the assembled dispatch brief."""

from __future__ import annotations

import csv
import subprocess
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[3]
TOOLKIT = ROOT / "shared" / "dispatch-toolkit.sh"
RUNTIME_MAP = ROOT / "shared" / "specialist-runtime-map.tsv"

UNIVERSAL_EVIDENCE_RAIL_MARKER = "needs a positive control"
SECURITY_ONLY_DOCTRINE_MARKER = "## Verdict discipline"

# Shortened 2026-12-23 (v3 spec section 2): the toolkit keeps the rules that
# protect, and the launch wrapper keeps where-to-write. The rails below are what
# the toolkit itself must still deliver; test_fixed_text.py pins the rest and the
# word ceiling. These are observable markers in the rendered output, not source
# lines, so a marker left in a dead branch does not satisfy the test.
REQUIRED_BRIEF_MARKERS = (
    "needs_human",
    "authorized_delete_paths",
    "never stop a program by its name",
    "pkill",
    "follow the code",
    "do not create board tasks",
    "spec-1.5-no-delete-rule",
    UNIVERSAL_EVIDENCE_RAIL_MARKER,
)


def render_assembled_brief(specialist: str) -> str:
    """Render the production toolkit contribution for an ordinary dispatch."""

    result = subprocess.run(
        [
            "bash",
            str(TOOLKIT),
            "coding",
            "gpt-codex",
            "modeless",
            specialist,
        ],
        cwd=ROOT,
        text=True,
        capture_output=True,
        timeout=180,
        check=False,
    )
    if result.returncode != 0:
        raise AssertionError(f"dispatch brief render failed: {result.stderr}")
    return result.stdout


def specialist_safety(specialist: str) -> tuple[str, str]:
    """Resolve the fixture's real safety semantics from the production map."""

    with RUNTIME_MAP.open(encoding="utf-8", newline="") as handle:
        rows = csv.DictReader(handle, delimiter="\t")
        row = next(item for item in rows if item["specialist"] == specialist)
    return row["safety_level"], row["heightened_risk"]


def assert_required_brief_markers(brief: str) -> None:
    """Fail closed when any universal worker rail is absent from delivery."""

    lowered = brief.lower()
    missing = [m for m in REQUIRED_BRIEF_MARKERS if m.lower() not in lowered]
    if missing:
        raise AssertionError(
            "assembled dispatch brief missing required rail marker(s): "
            + ", ".join(missing)
        )


class DispatchToolkitRailTests(unittest.TestCase):
    def test_required_rails_reach_medium_specialist_without_security_doctrine(
        self,
    ) -> None:
        self.assertEqual(specialist_safety("build"), ("medium", "false"))
        brief = render_assembled_brief("build")
        assert_required_brief_markers(brief)
        self.assertIn(UNIVERSAL_EVIDENCE_RAIL_MARKER, brief)
        self.assertNotIn(SECURITY_ONLY_DOCTRINE_MARKER, brief)

    def test_universal_rail_still_reaches_high_safety_specialist(self) -> None:
        self.assertEqual(specialist_safety("security"), ("high", "true"))
        brief = render_assembled_brief("security")
        assert_required_brief_markers(brief)
        self.assertIn(UNIVERSAL_EVIDENCE_RAIL_MARKER, brief)
        self.assertIn(SECURITY_ONLY_DOCTRINE_MARKER, brief)


if __name__ == "__main__":
    unittest.main()
