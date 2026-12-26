"""Jobs the owner switched off on 2026-12-23 stay off, and nothing that read
their output now reports a gap.

Scripts are kept until the v3 trial ends (the owner's rule: nothing is deleted
before the trial except what the clean-up list calls dead); what is pinned here
is the wiring that would start them or complain about them.
"""
import json
import os
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]


def read(relative: str) -> str:
    return (ROOT / relative).read_text(encoding="utf-8")


class SwitchedOffJobsTests(unittest.TestCase):
    def test_nightly_no_longer_runs_the_five_switched_off_phases(self) -> None:
        nightly = read("bin/run-nightly.sh")
        for script in ("sweep-active.sh", "browser-keep-alive.sh", "system-cleanup.sh",
                       "brain-cleanup.sh", "run-weekly.sh"):
            self.assertNotRegex(nightly, rf'run_phase\s+"[^"]+"\s+"[^"]*{re.escape(script)}')
        self.assertNotIn("run-weekly.sh", re.sub(r"(?m)^\s*#.*$", "", nightly))

    def test_the_scripts_are_kept_for_the_trial(self) -> None:
        for script in ("sweep-active.sh", "browser-keep-alive.sh", "system-cleanup.sh",
                       "brain-cleanup.sh", "run-weekly.sh", "dream.sh"):
            self.assertTrue((ROOT / "bin" / script).is_file(), script)

    def test_dead_notification_hooks_are_out_of_the_settings_file(self) -> None:
        settings = json.loads(read(".claude/settings.json"))
        self.assertEqual(settings.get("hooks", {}), {})

    def test_the_dream_job_is_not_installed_and_the_brief_has_no_dream_section(self) -> None:
        installer = read("bin/install-routines.sh")
        self.assertNotIn("com.vibesquad.dream", re.search(r"OPTIONAL_AGENTS=\(.*\)", installer).group(0))
        self.assertNotIn("Dream insights", read("bin/morning-brief.sh"))
        self.assertNotIn("no dream pass yet", read("bin/morning-brief.sh"))

    def test_doctor_does_not_report_a_gap_for_the_switched_off_browser_summary(self) -> None:
        doctor = read("bin/doctor.sh")
        self.assertNotIn('note_absent_input "per-platform browser tab detail unavailable', doctor)

    def test_the_local_web_server_is_hidden_until_asked_for(self) -> None:
        status = read("bin/vs-lane-status.sh")
        self.assertIn('VS_DAEMON_POLL="${VS_DAEMON_POLL:-0}"', status)
        launcher = read("bin/launch-squad.sh")
        self.assertIn('SQUAD_DAEMON:-0', launcher)

    def _lane_after_one_look(self, **setting) -> str:
        """The Gemini lane's text after one pass, starting from an old spinner."""
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            (base / "status").mkdir()
            lane = base / "status" / "vs-lane-gemini.status"
            lane.write_text("OLD SPINNER", encoding="utf-8")
            env = {k: v for k, v in os.environ.items() if not k.startswith("VS_")}
            env.update(VAULT_ROOT=str(base), VIBESQUAD_STATUS_DIR=str(base / "status"),
                       PANEL_ACTIVITY_DIR=str(base / "activity"), VS_STATUS_ONCE="1",
                       CHRONO_DOCTOR_LOG_DIR=str(base / "logs"), **setting)
            subprocess.run(["/bin/bash", str(ROOT / "bin/vs-lane-status.sh")], env=env,
                           check=True, capture_output=True, timeout=30)
            return lane.read_text(encoding="utf-8")

    def test_a_lane_goes_back_to_idle_while_the_web_server_is_hidden(self) -> None:
        self.assertIn("idle", self._lane_after_one_look())

    def test_a_web_server_outage_still_keeps_the_last_known_state(self) -> None:
        self.assertEqual("OLD SPINNER", self._lane_after_one_look(
            VS_DAEMON_POLL="1", VS_DAEMON_TASKS_FILE="/nonexistent/tasks.json"))


if __name__ == "__main__":
    unittest.main()
