#!/usr/bin/env python3
"""The status poller's pidfile path must be the same in all three scripts.

bin/launch-squad.sh writes the pidfile, bin/squad-stop.sh reaps the poller by
it, and bin/doctor.sh reports on it. If any one of them resolves a different
path, the poller is orphaned (stop looks in the wrong place) or misreported
(doctor reads a file nobody writes). Each script carries one marked block that
resolves the path; this test requires the three blocks to be byte-identical,
runs the block in bash to pin what it resolves to, and checks each script
actually uses the resolved variable rather than building its own path.

It also runs the legacy /tmp handling in bash: the stopper's legacy reaper and
doctor's pidfile reading, each lifted out of its script and driven with `kill`,
`rm`, the identity check and doctor's note_* reporters stubbed.

Nothing here starts, finds, or signals a real process.
"""

from __future__ import annotations

import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[3]
SCRIPTS = {
    "launch": ROOT / "bin" / "launch-squad.sh",
    "stop": ROOT / "bin" / "squad-stop.sh",
    "doctor": ROOT / "bin" / "doctor.sh",
}
BEGIN = "# BEGIN status-poller pidfile path\n"
END = "# END status-poller pidfile path\n"


def extract_block(text: str) -> str:
    """Return the one marked block, markers included. Fails on zero or two."""
    starts = [m.start() for m in re.finditer(re.escape(BEGIN), text)]
    if len(starts) != 1:
        raise AssertionError(f"expected exactly one BEGIN marker, found {len(starts)}")
    start = starts[0]
    end = text.find(END, start)
    if end == -1:
        raise AssertionError("BEGIN marker has no END marker after it")
    return text[start : end + len(END)]


def resolve(block: str, vault_root: str, status_dir: str | None) -> tuple[str, str]:
    """Run the block in a clean bash and return (pidfile, legacy_pidfile)."""
    env = {"PATH": "/usr/bin:/bin", "VAULT_ROOT": vault_root}
    if status_dir is not None:
        env["VIBESQUAD_STATUS_DIR"] = status_dir
    script = (
        "set -u\n"
        + block
        + 'printf "%s\\n%s\\n" "$VS_LANE_STATUS_PIDFILE" "$VS_LANE_STATUS_LEGACY_PIDFILE"\n'
    )
    result = subprocess.run(
        ["bash", "-c", script], capture_output=True, text=True, timeout=10, env=env
    )
    if result.returncode != 0:
        raise AssertionError(f"block failed in bash: {result.stderr}")
    pidfile, legacy = result.stdout.split("\n")[:2]
    return pidfile, legacy


def extract_function(text: str, name: str) -> str:
    """Return the top-level bash function `name() { ... }` verbatim."""
    match = re.search(rf"^{re.escape(name)}\(\) \{{\n.*?\n\}}\n", text, re.DOTALL | re.MULTILINE)
    if match is None:
        raise AssertionError(f"{name}() not found")
    return match.group(0)


def executable_lines(text: str) -> list[str]:
    return [line for line in text.splitlines() if not line.lstrip().startswith("#")]


def private_pidfile_paths(outside_block: str) -> list[str]:
    """Pidfile paths built outside the marked block, in any quoting.

    Comments may explain the old location; code may not spell it out.
    """
    found = [
        line for line in executable_lines(outside_block) if "vs-lane-status.pid" in line
    ]
    found += re.findall(r"vs-lane-status\.pid[\"']", outside_block)
    return found


# Stubs for the stopper's legacy reaper. Every call is logged; nothing is
# signalled or removed. LIVE_PIDS answers `kill -0`, OUR_PIDS answers the
# identity check.
STOP_STUBS = r"""
set -uo pipefail
kill() {
    if [[ "$1" == "-0" ]]; then
        printf 'probe %s\n' "$2" >> "$STUB_LOG"
        [[ " ${LIVE_PIDS:-} " == *" $2 "* ]]
        return
    fi
    printf 'kill %s\n' "$*" >> "$STUB_LOG"
    return 0
}
rm() { printf 'rm %s\n' "$*" >> "$STUB_LOG"; return 0; }
pid_is_vs_lane_status_poller() {
    printf 'identity %s\n' "$1" >> "$STUB_LOG"
    [[ " ${OUR_PIDS:-} " == *" $1 "* ]]
}
"""

# doctor's reporters, reduced to one line each on stdout.
DOCTOR_STUBS = r"""
set -uo pipefail
note_ok() { printf 'OK %s\n' "$1"; }
note_warn() { printf 'WARN %s\n' "$1"; }
note_absent_input() { printf 'ABSENT %s\n' "$1"; }
LIVE_POLLER_PIDS=()
for p in ${LIVE:-}; do LIVE_POLLER_PIDS+=("$p"); done
"""


class StatusPollerPidfilePathTests(unittest.TestCase):
    def setUp(self) -> None:
        self.texts = {name: path.read_text(encoding="utf-8") for name, path in SCRIPTS.items()}
        self.blocks = {name: extract_block(text) for name, text in self.texts.items()}

    def test_three_scripts_carry_the_identical_block(self) -> None:
        reference = self.blocks["launch"]
        for name in ("stop", "doctor"):
            with self.subTest(script=name):
                self.assertEqual(
                    self.blocks[name],
                    reference,
                    f"{SCRIPTS[name].name} resolves the poller pidfile differently "
                    "from bin/launch-squad.sh, which writes it",
                )

    def test_default_is_persistent_and_scoped_to_the_root(self) -> None:
        vault_root = "/stub/vault with spaces"
        pidfile, legacy = resolve(self.blocks["launch"], vault_root, None)
        self.assertEqual(
            pidfile, f"{vault_root}/_state/runtime/status-poller/vs-lane-status.pid"
        )
        self.assertFalse(pidfile.startswith(("/tmp/", "/private/tmp/", "/var/folders/")))
        # The old shared location is still named, so stop and doctor can find a
        # poller launched before the move.
        self.assertEqual(legacy, "/tmp/vs-lane-status.pid")

    def test_explicit_status_dir_still_isolates(self) -> None:
        # Every isolated launcher/doctor test relies on this override holding the
        # pidfile; it must also disable the legacy /tmp lookup.
        pidfile, legacy = resolve(self.blocks["launch"], "/stub/root", "/stub/status")
        self.assertEqual(pidfile, "/stub/status/vs-lane-status.pid")
        self.assertEqual(legacy, "")

    def test_empty_status_dir_means_default(self) -> None:
        pidfile, legacy = resolve(self.blocks["launch"], "/stub/root", "")
        self.assertEqual(pidfile, "/stub/root/_state/runtime/status-poller/vs-lane-status.pid")
        # Empty is the default, so the old shared file is still looked up.
        self.assertEqual(legacy, "/tmp/vs-lane-status.pid")

    def test_each_script_uses_the_resolved_path(self) -> None:
        uses = {
            "launch": r'mv -f "\$staged" "\$VS_LANE_STATUS_PIDFILE"',
            "stop": r'reap_pidfile_process "\$\{VS_LANE_STATUS_PIDFILE\}"',
            "doctor": r'VS_POLLER_PIDFILE="\$\{VS_LANE_STATUS_PIDFILE\}"',
        }
        for name, pattern in uses.items():
            with self.subTest(script=name):
                self.assertRegex(self.texts[name], pattern)
                # No second, private construction of the pidfile path.
                outside = self.texts[name].replace(self.blocks[name], "")
                self.assertEqual(private_pidfile_paths(outside), [])

    def test_private_path_check_catches_every_quoting(self) -> None:
        """Positive control: the check above can see what it reports absent."""
        for line in (
            "pidfile='/tmp/vs-lane-status.pid'",
            'pidfile="/tmp/vs-lane-status.pid"',
            "pidfile=/tmp/vs-lane-status.pid",
        ):
            with self.subTest(line=line):
                self.assertNotEqual(private_pidfile_paths(f"x=1\n{line}\n"), [])
        self.assertEqual(
            private_pidfile_paths("# the old /tmp/vs-lane-status.pid file\n"), []
        )

    def test_stop_signals_the_legacy_pid_only_after_an_identity_check(self) -> None:
        body = extract_function(self.texts["stop"], "reap_legacy_vs_lane_status_pidfile")
        lines = executable_lines(body)
        identity = [i for i, line in enumerate(lines) if "pid_is_vs_lane_status_poller" in line]
        # Any kill that is not the `kill -0` liveness probe sends a signal,
        # whatever its spelling: `kill "$pid"`, `kill -TERM "$pid"`, `kill -15`.
        signals = [
            i for i, line in enumerate(lines) if re.search(r"\bkill\b(?!\s+-0\b)", line)
        ]
        self.assertTrue(identity, "no identity check in the legacy reaper")
        self.assertTrue(signals, "no signal in the legacy reaper")
        self.assertLess(identity[0], min(signals))
        self.assertIn(
            'reap_legacy_vs_lane_status_pidfile "${REAP_PIDFILE_KILLED_PID}"\n',
            self.texts["stop"],
        )

    @unittest.skipUnless(shutil.which("git"), "git not available")
    def test_default_location_is_git_ignored(self) -> None:
        probe = "_state/runtime/status-poller/vs-lane-status.pid"
        result = subprocess.run(
            ["git", "-C", str(ROOT), "check-ignore", "-q", probe],
            capture_output=True,
            text=True,
            timeout=10,
            env={**os.environ, "GIT_OPTIONAL_LOCKS": "0"},
        )
        if result.returncode == 128:
            self.skipTest(f"not a git checkout: {result.stderr.strip()}")
        self.assertEqual(result.returncode, 0, f"{probe} is not ignored by git")


class LegacyReaperBehaviourTests(unittest.TestCase):
    """bin/squad-stop.sh's reap_legacy_vs_lane_status_pidfile, run for real."""

    def setUp(self) -> None:
        self.text = SCRIPTS["stop"].read_text(encoding="utf-8")
        self.temp = Path(tempfile.mkdtemp(prefix="vs-legacy-reaper-"))
        self.addCleanup(shutil.rmtree, self.temp, True)
        self.legacy = self.temp / "legacy.pid"
        self.log = self.temp / "stub.log"

    def run_bash(self, script: str, env: dict[str, str]) -> subprocess.CompletedProcess:
        self.log.write_text("", encoding="utf-8")
        return subprocess.run(
            ["/bin/bash", "-c", script],
            capture_output=True,
            text=True,
            timeout=10,
            env={
                "PATH": "/usr/bin:/bin",
                "STUB_LOG": str(self.log),
                "VS_LANE_STATUS_LEGACY_PIDFILE": str(self.legacy),
                **env,
            },
        )

    def reap(self, contents: str | None, *, live: str = "", ours: str = "", just_reaped: str = ""):
        if contents is not None:
            self.legacy.write_text(contents, encoding="utf-8")
        script = (
            STOP_STUBS
            + extract_function(self.text, "reap_legacy_vs_lane_status_pidfile")
            + 'reap_legacy_vs_lane_status_pidfile "${JUST_REAPED:-}"\n'
        )
        result = self.run_bash(
            script, {"LIVE_PIDS": live, "OUR_PIDS": ours, "JUST_REAPED": just_reaped}
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        return self.log.read_text(encoding="utf-8").splitlines()

    def assert_untouched(self, calls: list[str]) -> None:
        self.assertFalse([c for c in calls if c.startswith(("kill ", "rm "))], calls)

    def test_absent_empty_and_garbage_files_are_ignored(self) -> None:
        for label, contents in (("absent", None), ("empty", ""), ("garbage", "poller\n")):
            with self.subTest(case=label):
                self.legacy.unlink(missing_ok=True)
                self.assertEqual(self.reap(contents, live="4242", ours="4242"), [])

    def test_pid_zero_is_never_probed(self) -> None:
        # `kill -0 0` would probe this script's own process group.
        self.assertEqual(self.reap("0\n", live="0", ours="0"), [])

    def test_whitespace_is_not_collapsed_into_another_pid(self) -> None:
        # "12 34" is not PID 1234, even when 1234 is this root's live poller.
        self.assertEqual(self.reap("12 34\n", live="1234", ours="1234"), [])

    def test_stale_pid_leaves_the_file(self) -> None:
        calls = self.reap("4242\n", live="", ours="4242")
        self.assertIn("probe 4242", calls)
        self.assert_untouched(calls)

    def test_foreign_live_poller_is_left_alone(self) -> None:
        # Another checkout's live poller, recorded in the shared /tmp file.
        calls = self.reap("4242\n", live="4242", ours="")
        self.assertIn("identity 4242", calls)
        self.assert_untouched(calls)

    def test_this_checkouts_poller_is_killed_and_the_file_removed(self) -> None:
        """Positive control: the one case the reaper exists for."""
        calls = self.reap("4242\n", live="4242", ours="4242")
        self.assertIn("kill 4242", calls)
        self.assertIn(f"rm -f {self.legacy}", calls)
        self.assertLess(calls.index("identity 4242"), calls.index("kill 4242"))

    def test_file_naming_the_pid_just_reaped_is_removed_without_a_signal(self) -> None:
        # `squad up` adopted the poller into the new pidfile and left this file;
        # the new pidfile's reap has just killed it.
        calls = self.reap("4242\n", live="", ours="", just_reaped="4242")
        self.assertEqual(calls, [f"rm -f {self.legacy}"])

    def test_a_different_reaped_pid_does_not_claim_the_file(self) -> None:
        calls = self.reap("4242\n", live="", ours="", just_reaped="5151")
        self.assert_untouched(calls)

    def test_main_reap_feeds_the_legacy_reaper(self) -> None:
        """The two functions in sequence, as squad stop runs them."""
        pidfile = self.temp / "new.pid"
        pidfile.write_text("4242\n", encoding="utf-8")
        self.legacy.write_text("4242\n", encoding="utf-8")
        script = (
            STOP_STUBS
            + 'REAP_PIDFILE_KILLED_PID=""\n'
            + extract_function(self.text, "reap_pidfile_process")
            + extract_function(self.text, "reap_legacy_vs_lane_status_pidfile")
            + 'reap_pidfile_process "$NEW_PIDFILE" poller pid_is_vs_lane_status_poller\n'
            + 'reap_legacy_vs_lane_status_pidfile "${REAP_PIDFILE_KILLED_PID}"\n'
        )
        result = self.run_bash(
            script, {"LIVE_PIDS": "4242", "OUR_PIDS": "4242", "NEW_PIDFILE": str(pidfile)}
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        calls = self.log.read_text(encoding="utf-8").splitlines()
        # One signal, both records gone.
        self.assertEqual([c for c in calls if c.startswith("kill ")], ["kill 4242"])
        self.assertIn(f"rm -f {pidfile}", calls)
        self.assertIn(f"rm -f {self.legacy}", calls)

    def test_identity_failure_message_names_the_legacy_file_when_it_exists(self) -> None:
        match = re.search(
            r'^if \[\[ "\$\{VS_LANE_STATUS_IDENTITY_READY\}" == "1" \]\]; then\n.*?^fi\n',
            self.text,
            re.DOTALL | re.MULTILINE,
        )
        self.assertIsNotNone(match)
        script = STOP_STUBS + match.group(0)
        env = {
            "VS_LANE_STATUS_IDENTITY_READY": "0",
            "VS_LANE_STATUS_PIDFILE": str(self.temp / "new.pid"),
            "VAULT_ROOT": str(self.temp),
        }
        self.legacy.write_text("4242\n", encoding="utf-8")
        with_legacy = self.run_bash(script, env)
        self.assertIn(f"and so is the old {self.legacy} --", with_legacy.stderr)
        self.assertIn(str(self.temp / "new.pid"), with_legacy.stderr)
        self.legacy.unlink()
        without = self.run_bash(script, env)
        self.assertIn(f"{self.temp / 'new.pid'} is left intact", without.stderr)
        self.assertNotIn(str(self.legacy), without.stderr)
        # Nothing was signalled or removed on either path.
        self.assertEqual(self.log.read_text(encoding="utf-8"), "")


class DoctorLegacyPidfileTests(unittest.TestCase):
    """bin/doctor.sh's poller report, with the legacy /tmp file in play.

    Runs doctor's own read_status_poller_pidfile and its own case statement,
    lifted from the script, against temp pidfiles and a given set of this root's
    live pollers. The real /tmp file is never read.
    """

    def setUp(self) -> None:
        text = SCRIPTS["doctor"].read_text(encoding="utf-8")
        case = re.search(
            r'^( +)case "\$\{#LIVE_POLLER_PIDS\[@\]\}" in\n.*?^\1esac\n',
            text,
            re.DOTALL | re.MULTILINE,
        )
        self.assertIsNotNone(case, "doctor's poller-count case statement not found")
        self.script = (
            DOCTOR_STUBS
            + extract_function(text, "read_status_poller_pidfile")
            + "read_status_poller_pidfile\n"
            + case.group(0)
        )
        self.temp = Path(tempfile.mkdtemp(prefix="vs-doctor-legacy-"))
        self.addCleanup(shutil.rmtree, self.temp, True)
        self.new = self.temp / "runtime" / "vs-lane-status.pid"
        self.legacy = self.temp / "legacy.pid"

    def report(self, *, live: str, new: str | None = None, legacy: str | None = None) -> list[str]:
        if new is not None:
            self.new.parent.mkdir(parents=True, exist_ok=True)
            self.new.write_text(new, encoding="utf-8")
        if legacy is not None:
            self.legacy.write_text(legacy, encoding="utf-8")
        result = subprocess.run(
            ["/bin/bash", "-c", self.script],
            capture_output=True,
            text=True,
            timeout=10,
            env={
                "PATH": "/usr/bin:/bin",
                "LIVE": live,
                "VS_LANE_STATUS_PIDFILE": str(self.new),
                "VS_LANE_STATUS_LEGACY_PIDFILE": str(self.legacy),
            },
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout.splitlines()

    def assert_never_recorded(self, lines: list[str]) -> None:
        self.assertFalse([line for line in lines if "dead" in line], lines)
        self.assertTrue(
            any(line.startswith("ABSENT ") and "none was ever recorded" in line for line in lines),
            lines,
        )

    def test_stale_legacy_file_is_not_a_dead_poller(self) -> None:
        # Left by `squad up` adopting P1 and `squad stop` reaping it through
        # the new pidfile.
        self.assert_never_recorded(self.report(live="", legacy="4242\n"))

    def test_another_checkouts_poller_in_legacy_file_is_not_ours(self) -> None:
        # This root's poller list is empty; the PID is live, but someone else's.
        self.assert_never_recorded(self.report(live="", legacy="9191\n"))

    def test_legacy_file_naming_our_live_poller_is_still_honoured(self) -> None:
        """Positive control: a pre-move poller is tracked, so no warning."""
        lines = self.report(live="4242", legacy="4242\n")
        self.assertTrue(any(line.startswith("OK exactly one") for line in lines), lines)
        self.assertFalse([line for line in lines if line.startswith("WARN ")], lines)

    def test_legacy_pid_is_not_whitespace_collapsed(self) -> None:
        lines = self.report(live="1234", legacy="12 34\n")
        self.assertTrue(any("untracked" in line for line in lines), lines)

    def test_new_pidfile_still_reports_a_dead_poller(self) -> None:
        """Positive control: the dead-poller warning still fires where it is true."""
        lines = self.report(live="", new="4242\n", legacy="4242\n")
        self.assertTrue(
            any(line.startswith("WARN status poller is dead") and "4242" in line for line in lines),
            lines,
        )

    def test_legacy_file_is_ignored_once_the_new_pidfile_exists(self) -> None:
        lines = self.report(live="4242", new="", legacy="4242\n")
        self.assertTrue(any("untracked" in line for line in lines), lines)


if __name__ == "__main__":
    unittest.main()
