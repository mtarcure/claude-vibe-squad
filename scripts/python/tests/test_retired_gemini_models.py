"""Keep retired Gemini models and profiles out of live dispatch data."""
from __future__ import annotations

import csv
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
RETIRED = re.compile(r"gemini-3\.8-flash|gemini-4\-argon|gemini\.flash\.|gemini\.argon\.")

# Files that can launch a Gemini job or tell a worker which model it gets.
LIVE_FILES = (
    "shared/registries/profiles.tsv",
    "shared/specialist-runtime-map.tsv",
    "shared/dispatch-toolkit.sh",
    "plugins/chrono-vault/autocapture.py",
    "scripts/python/dispatch_context_builder.py",
)


class RetiredGeminiModelTests(unittest.TestCase):
    def test_no_live_file_names_a_retired_model_or_profile(self) -> None:
        for relative in LIVE_FILES:
            with self.subTest(file=relative):
                text = (ROOT / relative).read_text(encoding="utf-8")
                self.assertEqual(RETIRED.findall(text), [], relative)

    def test_distiller_uses_existing_medium_profile(self) -> None:
        source = (ROOT / "plugins/chrono-vault/autocapture.py").read_text()
        self.assertIn('DISTILL_PROFILE = "gemini.helium.medium"', source)
        self.assertNotIn("gemini.helium.distill", (ROOT / LIVE_FILES[0]).read_text())

    def test_the_retired_pattern_would_have_caught_the_old_rows(self) -> None:
        # Negative control: the pattern must match what it is meant to ban.
        for old in ("gemini-3.8-" "flash-low", "gemini-4-" "argon-high",
                    "gemini.flash.default", "gemini.argon.medium"):
            self.assertTrue(RETIRED.search(old), old)
        self.assertFalse(RETIRED.search("gemini-4-neon-high gemini-helium-low"))

    def test_every_gemini_profile_the_runtime_map_names_exists(self) -> None:
        with (ROOT / "shared/registries/profiles.tsv").open(encoding="utf-8", newline="") as handle:
            profiles = {row["profile_id"] for row in csv.DictReader(handle, delimiter="\t")}
        with (ROOT / "shared/specialist-runtime-map.tsv").open(encoding="utf-8", newline="") as handle:
            rows = list(csv.DictReader(handle, delimiter="\t"))
        self.assertCountEqual([row["specialist"] for row in rows], ["build", "light", "media", "security"])
        for row in rows:
            for column in ("primary", "backup", "escalate", "review", "throughput"):
                profile = row[f"{column}_profile"]
                if profile != "none":
                    self.assertIn(profile, profiles, (row["specialist"], column))

    def test_work_types_have_no_gemini_throughput_route(self) -> None:
        with (ROOT / "shared/specialist-runtime-map.tsv").open(encoding="utf-8", newline="") as handle:
            rows = list(csv.DictReader(handle, delimiter="\t"))
        gemini = {row["specialist"]: row["throughput_profile"]
                  for row in rows if row["throughput_lane"] == "gemini"}
        self.assertEqual(gemini, {})
        for row in rows:
            if row["throughput_policy"] == "throughput.never.v1":
                self.assertEqual((row["throughput_lane"], row["throughput_profile"]),
                                 ("none", "none"), row["specialist"])


if __name__ == "__main__":
    unittest.main()
