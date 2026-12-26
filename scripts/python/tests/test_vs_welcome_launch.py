"""Chrono launches at high effort, and its helper agents default to Sonnet at medium.

The launcher is the one place the level is set: a top-level `effortLevel` in the
settings file is ignored by current models. `CLAUDE_CODE_SUBAGENT_MODEL` and
`CLAUDE_CODE_SUBAGENT_EFFORT` are Claude Code's own variables for helper agents.
They are defaults only: a model named when a helper is started still wins, and
`CLAUDE_CODE_SUBAGENT_MODEL_FORCE` (which would pin every helper) is not set.

The launcher is run for real, but against a stub `claude` in a throwaway HOME,
so nothing starts and nothing outside the temp folder is written.
"""
from __future__ import annotations

import os
import re
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
SCRIPT = ROOT / "bin" / "vs-welcome.sh"


class WelcomeLaunchTests(unittest.TestCase):
    def _launch(self, *, with_exit_log: bool, remote: str | None = None) -> tuple[list[str], dict[str, str]]:
        with tempfile.TemporaryDirectory(prefix="vs-welcome-") as directory:
            home = Path(directory)
            (home / ".local" / "bin").mkdir(parents=True)
            stub = home / ".local" / "bin" / "claude"
            stub.write_text(
                "#!/bin/bash\n"
                'printf "%s\\n" "$@" > "$HOME/argv.txt"\n'
                '/usr/bin/env > "$HOME/env.txt"\n'
            )
            stub.chmod(stub.stat().st_mode | stat.S_IXUSR)
            environment = {
                "HOME": str(home),
                "PATH": "/usr/bin:/bin:/usr/sbin:/sbin",
                "TERM": "dumb",
                "CHRONO_COORDINATOR_PIDFILE": str(home / "coordinator.pid"),
                # An exit dir that cannot be created sends the script down the
                # bare-exec branch, the other of the two launch lines.
                "CHRONO_COORDINATOR_EXIT_DIR": (
                    str(home / "exit") if with_exit_log else "/dev/null/blocked"
                ),
                "CHRONO_REMOTE_CONTROL_FILE": str(home / "remote-control"),
                # A key that must be dropped, and a stray helper override.
                "ANTHROPIC_API_KEY": "must-not-reach-claude",
            }
            if remote is not None:
                (home / "remote-control").write_text(remote)
            subprocess.run(
                ["/bin/bash", str(SCRIPT)], env=environment, cwd=home,
                stdin=subprocess.DEVNULL, capture_output=True, timeout=60, check=True,
            )
            argv = (home / "argv.txt").read_text().splitlines()
            env = dict(
                line.split("=", 1) for line in (home / "env.txt").read_text().splitlines()
                if "=" in line
            )
            return argv, env

    def _check(self, argv: list[str], env: dict[str, str]) -> None:
        self.assertEqual(argv[argv.index("--effort") + 1], "high")
        self.assertEqual(argv[argv.index("--model") + 1], "opus")
        self.assertEqual(argv[argv.index("--permission-mode") + 1], "bypassPermissions")
        self.assertEqual(env.get("CLAUDE_CODE_SUBAGENT_MODEL"), "sonnet")
        self.assertEqual(env.get("CLAUDE_CODE_SUBAGENT_EFFORT"), "medium")
        self.assertNotIn("CLAUDE_CODE_SUBAGENT_MODEL_FORCE", env)
        self.assertNotIn("ANTHROPIC_API_KEY", env)

    def test_launch_with_the_exit_log_uses_high_effort_and_cheap_helpers(self) -> None:
        self._check(*self._launch(with_exit_log=True))

    def test_bare_launch_uses_high_effort_and_cheap_helpers(self) -> None:
        self._check(*self._launch(with_exit_log=False))

    def test_phone_access_is_on_from_the_start_only_for_an_owner_who_asked(self) -> None:
        """The owner typed /remote-control by hand after every restart, 26 times."""
        for with_exit_log in (True, False):
            with self.subTest(with_exit_log=with_exit_log):
                argv, env = self._launch(with_exit_log=with_exit_log, remote="Chrono at home\n")
                self.assertEqual(argv[argv.index("--remote-control") + 1], "Chrono at home")
                self._check(argv, env)
                for nothing in (None, "", "\n"):
                    argv, _ = self._launch(with_exit_log=with_exit_log, remote=nothing)
                    self.assertNotIn("--remote-control", argv)

    def test_no_launch_line_asks_for_the_old_effort(self) -> None:
        text = SCRIPT.read_text()
        self.assertEqual(re.findall(r"--effort\s+(\w+)", text), ["high", "high"])

    def test_launch_keeps_the_large_window(self) -> None:
        # Chrono keeps the 1 million window that the owner's settings give this model.
        for with_exit_log in (True, False):
            with self.subTest(with_exit_log=with_exit_log):
                argv, env = self._launch(with_exit_log=with_exit_log)
                self.assertEqual(argv[argv.index("--model") + 1], "opus")
                self.assertNotIn("AUTO_COMPACT", " ".join([*argv, *env]).upper())
        text = SCRIPT.read_text().upper()
        for word in ("AUTO_COMPACT", "AUTOCOMPACT", "[200K]"):
            self.assertNotIn(word, text)


if __name__ == "__main__":
    unittest.main()
