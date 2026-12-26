#!/usr/bin/env python3
"""Q4: a paid API key must not reach a hand-started Claude CLI through tmux.

Measured 2026-11-08: the tmux GLOBAL environment held ANTHROPIC_API_KEY (name
only; the value is never read). Every scripted launch already strips it
(vs-welcome.sh `env -u`, launch-squad MEDIA_AUTH_PREFIX, board-supervisor's
closed env allowlist), but a `claude` started by hand in a new pane inherits the
global environment and would bill the API instead of the subscription.

SAFETY: the helper tests start their OWN tmux server on a private socket label
(`tmux -L`), with TMUX/TMUX_PANE removed, so the operator's live squad server is
never touched. Fixture values are obviously fake.
"""

from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


sys.path.insert(0, str(Path(__file__).resolve().parent))
from dispatch_checkout import normal_checkout_root  # noqa: E402
import doctor_fixture  # noqa: E402
from test_doctor_auth_probes import DoctorAuthRunner  # noqa: E402

ROOT = normal_checkout_root(Path(__file__).resolve().parents[3])
HELPER = ROOT / "bin" / "scrub-tmux-provider-env.sh"
TMUX = shutil.which("tmux")


@unittest.skipUnless(TMUX, "tmux is not installed")
class ScrubHelperTest(unittest.TestCase):
    def setUp(self) -> None:
        self.label = f"vs-scrub-test-{os.getpid()}"
        self.env = {
            k: v for k, v in os.environ.items() if k not in ("TMUX", "TMUX_PANE")
        }
        self.env.update(
            {
                "ANTHROPIC_API_KEY": "fixture-fake-value-1",
                "GEMINI_API_KEY": "fixture-fake-value-2",
                "OPENAI_API_KEY": "fixture-fake-value-3",
                "MYPROJECT_ANTHROPIC_KEY": "fixture-fake-value-4",
            }
        )
        started = subprocess.run(
            [TMUX, "-L", self.label, "-f", "/dev/null", "new-session", "-d", "-s", "t"],
            env=self.env, capture_output=True, text=True, check=False,
        )
        self.assertEqual(started.returncode, 0, started.stderr)
        self.addCleanup(
            subprocess.run,
            [TMUX, "-L", self.label, "kill-server"],
            env=self.env, capture_output=True, check=False,
        )

    def global_names(self) -> set[str]:
        out = subprocess.run(
            [TMUX, "-L", self.label, "show-environment", "-g"],
            env=self.env, capture_output=True, text=True, check=True,
        ).stdout
        return {line.split("=", 1)[0] for line in out.splitlines() if "=" in line}

    def run_helper(self, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["/bin/bash", str(HELPER), *args],
            env={**self.env, "VS_TMUX_SOCKET": self.label},
            capture_output=True, text=True, check=False, timeout=30,
        )

    def test_positive_control_the_keys_start_in_the_global_environment(self) -> None:
        # Without this, "absent after the scrub" could just mean "never there".
        self.assertTrue(
            {"ANTHROPIC_API_KEY", "GEMINI_API_KEY"} <= self.global_names(),
            self.global_names(),
        )

    def test_check_reports_names_only_and_exits_nonzero(self) -> None:
        result = self.run_helper("--check")
        self.assertEqual(result.returncode, 1)
        self.assertIn("ANTHROPIC_API_KEY", result.stdout.split())
        self.assertNotIn("fixture-fake-value", result.stdout + result.stderr)

    def test_scrub_removes_the_provider_keys_and_keeps_media_and_project_keys(self) -> None:
        result = self.run_helper()
        self.assertEqual(result.returncode, 0, result.stderr)
        names = self.global_names()
        self.assertNotIn("ANTHROPIC_API_KEY", names)
        self.assertNotIn("GEMINI_API_KEY", names)
        self.assertIn("OPENAI_API_KEY", names)
        self.assertIn("MYPROJECT_ANTHROPIC_KEY", names)
        self.assertNotIn("fixture-fake-value", result.stdout + result.stderr)
        self.assertEqual(self.run_helper("--check").returncode, 0)

    def pane_env_names(self) -> set[str]:
        """Names a NEW window's process sees: what a hand-started claude gets."""
        import time

        with tempfile.TemporaryDirectory() as temp:
            dump = Path(temp) / "env.txt"
            subprocess.run(
                [TMUX, "-L", self.label, "new-window", f"env > {dump}.part && mv {dump}.part {dump}"],
                env=self.env, capture_output=True, text=True, check=True,
            )
            for _ in range(50):
                if dump.exists():
                    return {l.split("=", 1)[0] for l in dump.read_text().splitlines() if "=" in l}
                time.sleep(0.1)
        raise AssertionError("the new window never wrote its environment")

    def test_a_new_pane_inherits_the_key_before_and_not_after_the_scrub(self) -> None:
        self.assertIn("ANTHROPIC_API_KEY", self.pane_env_names())  # positive control
        self.run_helper()
        after = self.pane_env_names()
        self.assertNotIn("ANTHROPIC_API_KEY", after)
        self.assertIn("OPENAI_API_KEY", after)

    def test_no_tmux_server_is_a_clean_no_op(self) -> None:
        result = subprocess.run(
            ["/bin/bash", str(HELPER), "--check"],
            env={**self.env, "VS_TMUX_SOCKET": self.label + "-absent"},
            capture_output=True, text=True, check=False, timeout=30,
        )
        self.assertEqual((result.returncode, result.stdout), (0, ""))


class LaunchWiringTest(unittest.TestCase):
    def test_launch_squad_runs_the_scrub_after_creating_the_session(self) -> None:
        text = (ROOT / "bin" / "launch-squad.sh").read_text(encoding="utf-8")
        created = text.index('tmux new-session -d -s "${SESSION}" -n "chrono"')
        scrub = text.index("scrub-tmux-provider-env.sh")
        self.assertGreater(scrub, created)

    def test_every_claude_launch_still_strips_the_key(self) -> None:
        welcome = (ROOT / "bin" / "vs-welcome.sh").read_text(encoding="utf-8")
        self.assertEqual(welcome.count("exec env -u ANTHROPIC_API_KEY"), 2)
        launch = (ROOT / "bin" / "launch-squad.sh").read_text(encoding="utf-8")
        self.assertIn("unset ANTHROPIC_API_KEY", launch)


TMUX_WITH_LEAK = """#!/bin/bash
# stub tmux: a server whose global environment holds a provider key NAME
if [[ "$1" == show-environment && "$2" == -g ]]; then
    printf 'ANTHROPIC_API_KEY=fixture-fake-never-log\\nPATH=/usr/bin\\n'
    exit 0
fi
exit 1
"""


class DoctorTmuxEnvTest(DoctorAuthRunner):
    def test_doctor_warns_by_name_when_the_tmux_environment_holds_the_key(self) -> None:
        def setup(root, home, local_bin, environment):
            doctor_fixture.write_stub(local_bin, "tmux", TMUX_WITH_LEAK)

        _result, summary, report = self.run_doctor(setup=setup)
        self.assertTrue(
            any("tmux global environment" in w for w in summary["warnings"]),
            summary["warnings"],
        )
        self.assertIn("ANTHROPIC_API_KEY", report)
        self.assertNotIn("fixture-fake-never-log", report)

    def test_doctor_is_quiet_when_there_is_no_tmux_server(self) -> None:
        _result, summary, _report = self.run_doctor()
        self.assertFalse(
            any("tmux global environment" in w for w in summary["warnings"]),
            summary["warnings"],
        )


if __name__ == "__main__":
    unittest.main()
