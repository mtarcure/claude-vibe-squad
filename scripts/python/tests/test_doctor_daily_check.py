"""bin/doctor.sh --deep carries the daily check, and the morning brief shows it.

A real doctor runs in a throwaway tree (the same harness as test_doctor_deep_mode);
the morning brief is the real script reading the summary that doctor wrote.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import doctor_fixture  # noqa: E402
import test_doctor_deep_mode as deep_mode  # noqa: E402  (module, so its tests are not collected twice)

ROOT = Path(__file__).resolve().parents[3]


class DoctorDailyCheckTests(unittest.TestCase):
    def doctor(self, *args: str):
        runner = deep_mode.DoctorDeepModeTest("run_doctor")
        return runner.run_doctor(*args)

    def test_deep_mode_runs_the_daily_check_and_records_its_lines(self) -> None:
        result, summary, report, _ = self.doctor("--deep")
        self.assertTrue(summary["daily_check_ran"], result.stdout + result.stderr)
        self.assertIsInstance(summary["daily_check"], list)
        self.assertLessEqual(len(summary["daily_check"]), 8)
        # the fixture tree has no model table and no nightly log: those are the lines
        self.assertTrue(any("Model names" in line for line in summary["daily_check"]), summary["daily_check"])
        self.assertIn("## Daily check", report)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_fast_mode_does_not_run_it_and_says_so(self) -> None:
        _result, summary, report, _ = self.doctor()
        self.assertFalse(summary["daily_check_ran"])
        self.assertEqual(summary["daily_check"], [])
        self.assertIn("not measured in fast mode", report.split("## Daily check", 1)[1].split("\n## ", 1)[0])

    def test_the_daily_check_adds_no_warning_or_issue_of_its_own(self) -> None:
        _r, deep, _rep, _ = self.doctor("--deep")
        _r, fast, _rep, _ = self.doctor()
        self.assertEqual(deep["issue_count"], fast["issue_count"])
        self.assertEqual(deep["warning_count"], fast["warning_count"])


class MorningBriefShowsTheDailyCheckTests(unittest.TestCase):
    def brief(self, summary: dict) -> str:
        with tempfile.TemporaryDirectory(prefix="brief-daily-") as raw:
            base = Path(raw)
            vault = base / "vault"
            (vault / "bin").mkdir(parents=True)
            for name in ("doctor-log-home.sh",):
                (vault / "bin" / name).write_text((ROOT / "bin" / name).read_text())
            (vault / "shared").mkdir()
            (vault / "shared" / "repo-root.sh").write_text((ROOT / "shared" / "repo-root.sh").read_text())
            logs = base / "doctor-logs"
            logs.mkdir()
            (logs / "2026-12-23-summary.json").write_text(json.dumps(summary))
            env = {**os.environ, "VAULT_ROOT": str(vault), "CHRONO_DOCTOR_LOG_DIR": str(logs),
                   "MORNING_BRIEF_DATE": "2026-12-23", "MORNING_BRIEF_DAY_OF_WEEK": "Wednesday",
                   "HOME": str(base)}
            done = subprocess.run(["bash", str(ROOT / "bin" / "morning-brief.sh")], env=env,
                                  capture_output=True, text=True, timeout=60)
            self.assertEqual(done.returncode, 0, done.stderr)
            return (vault / "_state/morning-briefs/2026-12-23.md").read_text()

    BASE = {"healthy_count": 5, "warning_count": 0, "issue_count": 0, "unknown_count": 0, "skipped_count": 0}

    def test_problems_are_listed_in_the_order_doctor_gave(self) -> None:
        text = self.brief({**self.BASE, "daily_check_ran": True,
                           "daily_check": ["Backup is old.", "Tools behind: gh."]})
        section = text.split("## Daily check", 1)[1].split("\n## ", 1)[0]
        self.assertLess(section.index("Backup is old."), section.index("Tools behind: gh."))

    def test_a_clean_check_says_so_in_one_line(self) -> None:
        text = self.brief({**self.BASE, "daily_check_ran": True, "daily_check": []})
        self.assertIn("Nothing to report", text.split("## Daily check", 1)[1].split("\n## ", 1)[0])

    def test_a_check_that_did_not_run_is_not_shown_as_clean(self) -> None:
        text = self.brief({**self.BASE, "daily_check_ran": False, "daily_check": []})
        section = text.split("## Daily check", 1)[1].split("\n## ", 1)[0]
        self.assertIn("did not run", section)
        self.assertNotIn("Nothing to report", section)


if __name__ == "__main__":
    unittest.main()
