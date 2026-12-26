"""What `squad` prints when it starts: a few plain lines, and no notice about things that are off on purpose."""
from __future__ import annotations

from pathlib import Path
import re
import subprocess
import unittest

ROOT = Path(__file__).resolve().parents[3]
LAUNCH = (ROOT / "bin/launch-squad.sh").read_text(encoding="utf-8")


def run(script: str, **env: str) -> subprocess.CompletedProcess:
    return subprocess.run(["/bin/bash", "-c", "set -uo pipefail\n" + script], capture_output=True, text=True,
                          timeout=20, env={"PATH": "/usr/bin:/bin", **env})


class LaunchMessages(unittest.TestCase):
    def test_a_server_that_is_off_on_purpose_is_not_mentioned(self) -> None:
        body = re.search(r"(?ms)^ensure_daemon_loaded\(\) \{\n.*?^\}\n", LAUNCH).group(0)
        done = run(f"DAEMON_ABSENT_RC=3\n{body}ensure_daemon_loaded; echo rc=$?")
        self.assertEqual(done.stdout + done.stderr, "rc=3\n")

    def _closing(self, **env: str) -> str:
        start = LAUNCH.index("# What the owner sees at the end of a start.")
        block = LAUNCH[start:LAUNCH.index("# Only prompt when run interactively.", start)]
        done = run("SESSION=squad\nDAEMON_PRESENT=0\n" + block, **env)
        self.assertEqual((done.returncode, done.stderr), (0, ""))
        return done.stdout

    def test_the_start_ends_with_a_few_plain_lines(self) -> None:
        text = self._closing(VAULT_ROOT="/nonexistent")
        self.assertLessEqual(len([line for line in text.splitlines() if line.strip()]), 3, text)
        for command in ("stop", "restart", "doctor"):
            self.assertIn(f"bin/squad {command}", text)
        for word in ("daemon", "MCP", "tmux", "lane", "outbox", "phone"):
            self.assertNotIn(word, text)

    def test_help_commands_work_from_any_clone_root(self) -> None:
        for command, expected in (
            (["bin/squad", "help"], 'ln -s "$PWD/bin/squad" ~/.local/bin/squad'),
            (["bin/launch-squad.sh", "--help"], "bash bin/launch-squad.sh --safe"),
        ):
            result = subprocess.run(
                ["/bin/bash", *command], cwd=ROOT, timeout=10, capture_output=True,
                text=True, env={"HOME": "/nonexistent", "PATH": "/usr/bin:/bin"},
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn(expected, result.stdout)

    def test_the_name_on_the_phone_is_shown_when_there_is_one(self) -> None:
        import tempfile
        with tempfile.TemporaryDirectory() as directory:
            chrono = Path(directory) / "_state/chrono"
            chrono.mkdir(parents=True)
            (chrono / "remote-control").write_text("Chrono\n", encoding="utf-8")
            self.assertIn("On your phone: Chrono", self._closing(VAULT_ROOT=directory))

    def test_the_status_bar_gets_a_value_tmux_knows(self) -> None:
        """`status 1` printed "unknown value: 1" at every start."""
        values = re.findall(r"set-option -g status (\S+)", LAUNCH)
        self.assertTrue(values)
        self.assertLessEqual(set(values), {"on", "off", "2", "3", "4", "5"})


if __name__ == "__main__":
    unittest.main()
