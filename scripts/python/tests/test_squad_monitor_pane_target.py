"""Monitor recipient controls: fixture resolution and a private tmux server.

Only send_alert and the few functions around it are extracted; the monitor itself
and host state are never run. Real tmux routing uses fixture ps observations, never
the host process table, and its windows run the fake Claude Code message box of
test_outbox_notify_delivery.py.
"""
from contextlib import ExitStack
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import tempfile
import time
import unittest

from test_outbox_notify_delivery import TUI


ROOT = Path(__file__).resolve().parents[3]
MONITOR = ROOT / "bin" / "squad-monitor.sh"
HELPER = ROOT / "shared" / "chrono-pane.sh"
NOW = 1800000000
# How tmux describes an idle Claude Code window: an empty box with the cursor in it.
IDLE_TMUX = """#!/bin/bash
case "$1" in
    send-keys) { printf '<%s>' "$@"; printf '\\n'; } >> "$SEND_LOG" ;;
    display-message) echo "0 2 1" ;;
    capture-pane) printf '────────\\n❯ \\n────────\\n' ;;
esac
"""


def monitor_env(root):
    return {**os.environ, "VAULT_ROOT": str(root), "now": str(NOW),
            "sent_alerts": "0", "SQUAD_TEST_ISOLATION": "1",
            "CHRONO_NOTIFY_VERIFY_SETTLE_SECONDS": "0.2",
            "RECONCILER_MODULE": str(ROOT / "scripts/python/registry_reconciler.py")}


def monitor_function(name):
    match = re.search(rf"(?ms)^{name}\(\) \{{\n.*?^\}}\n", MONITOR.read_text())
    if match is None:
        raise AssertionError(f"{name} is missing from squad-monitor.sh")
    return match.group(0)


class MonitorPaneTargetTests(unittest.TestCase):
    def run_alert(self, pane_id="%7", status=0, *, again=False):
        shell = r'''
set -uo pipefail
alerts=0
CHRONO_PANE=monitor-fixture:chrono
chrono_pane_resolve_coordinator_id() {
    [[ "$1" == "$CHRONO_PANE" ]] || return 2
    printf '%s' "$RESOLVED_ID"
    return "$RESOLVE_STATUS"
}
chrono_pane_has_coordinator() { chrono_pane_resolve_coordinator_id "$1" >/dev/null; }
chrono_pane_observed_command() { printf fixture-command; }
tmux() { "$TMUX_BIN" "$@"; }  # a plain call must not reach the host either
''' + monitor_function("send_alert") + '\nsend_alert "fixture alert" first\n'
        if again:
            shell += 'RESOLVED_ID=%8\nsend_alert "second alert" second\n'
        shell += 'printf "TOTAL=%s\\n" "$alerts"\ncat "$SEND_LOG"\n'
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            tmux, sends = root / "tmux", root / "sends"
            tmux.write_text(IDLE_TMUX)
            tmux.chmod(0o755)
            sends.touch()
            result = subprocess.run(
                ["bash", "-c", shell], capture_output=True, text=True, timeout=20,
                env={**monitor_env(root), "RESOLVED_ID": pane_id, "RESOLVE_STATUS": str(status),
                     "TMUX_BIN": str(tmux), "SEND_LOG": str(sends),
                     "CHRONO_NOTIFY_VERIFY_SETTLE_SECONDS": "0"},
            )
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout

    def assert_skipped(self, output):
        self.assertNotIn("<send-keys>", output)
        self.assertIn("pane nudge skipped:", output)
        self.assertIn("coordinator pane unresolved or ambiguous", output)
        self.assertIn("ALERT: fixture alert", output)
        self.assertIn("TOTAL=1", output)

    def test_both_keystrokes_use_validated_pane_id(self):
        output = self.run_alert()
        self.assertIn("<send-keys><-l><-t><%7><[vibesquad] MONITOR: fixture alert>", output)
        self.assertIn("<send-keys><-t><%7><Enter>", output)
        self.assertIn("ALERT: fixture alert", output)
        self.assertIn("TOTAL=1", output)
        self.assertNotIn("pane nudge skipped", output)

    def test_coordinator_is_resolved_again_for_each_alert(self):
        output = self.run_alert(again=True)
        self.assertIn("<send-keys><-l><-t><%7><[vibesquad] MONITOR: fixture alert>", output)
        self.assertIn("<send-keys><-t><%7><Enter>", output)
        self.assertIn("<send-keys><-l><-t><%8><[vibesquad] MONITOR: second alert>", output)
        self.assertIn("<send-keys><-t><%8><Enter>", output)
        self.assertIn("TOTAL=2", output)

    def test_failed_resolution_never_sends_even_if_stdout_has_an_id(self):
        self.assert_skipped(self.run_alert(status=1))

    def test_missing_or_ambiguous_coordinator_keeps_the_alert_in_the_log(self):
        self.assert_skipped(self.run_alert(pane_id="", status=1))

    def test_success_without_one_exact_pane_id_fails_closed(self):
        for pane_id in ("", "monitor-fixture:chrono", "%7\n%8", "%x", "%7 extra"):
            with self.subTest(pane_id=pane_id):
                self.assert_skipped(self.run_alert(pane_id=pane_id))


class MonitorEpisodeTests(unittest.TestCase):
    """One alert over several rounds, by what the safe typing entry answers."""

    def setUp(self):
        self.fresh()

    def fresh(self):
        directory = tempfile.TemporaryDirectory(prefix="monitor-episode-")
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.state = self.root / "_state/monitor"
        self.state.mkdir(parents=True)
        self.task = self.root / "departments/coding/active/TASK-monitor.md"
        self.task.parent.mkdir(parents=True)
        self.task.write_text("fixture")
        os.utime(self.task, (1, 1))
        self.closed = self.state / "coding-stale-TASK-monitor.md-alerted"
        # Stands in for `registry_reconciler.py --type-notice`: notes the call, answers as told.
        self.calls = self.root / "calls"
        self.calls.touch()
        self.sender = self.root / "sender.py"
        self.sender.write_text(
            "import os, sys\n"
            "with open(os.environ['CALLS'], 'a') as calls:\n"
            "    print(os.environ.get('CHRONO_NOTICE_WAITED_SECONDS'), *sys.argv[1:], file=calls)\n"
            "print('pane_state=fixture')\n"
            "raise SystemExit(int(os.environ['ANSWER']))\n")

    def round(self, answer, seconds=0, command="detect_stale_active coding"):
        """One monitor round. Each is a process of its own, as launchd starts them."""
        shell = "\n".join([
            "set -uo pipefail",
            'STATE_DIR="$VAULT_ROOT/_state/monitor"; CHRONO_PANE=fixture:chrono',
            "alerts=0; STALE_THRESHOLD=1800; PARKED_THRESHOLD=300; COMPLETED_ACTIVE_THRESHOLD=7200",
            "chrono_pane_resolve_coordinator_id() { echo %7; }",
            "task_registry_status() { echo blocked; }",
            "task_parked_cause() { echo blocked; }",
            "board_spawn_live() { return 1; }",
            'tmux() { echo "unexpected tmux call"; return 99; }',
            *map(monitor_function, ("send_alert", "detect_stale_active",
                                    "archive_completed_inbox", "auto_archive_completed")),
            command, 'echo "SENT=$sent_alerts"',
        ])
        result = subprocess.run(
            ["bash", "-c", shell], capture_output=True, text=True, timeout=20,
            env={**monitor_env(self.root), "RECONCILER_MODULE": str(self.sender),
                 "CALLS": str(self.calls), "ANSWER": str(answer), "now": str(NOW + seconds)})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("unexpected tmux call", result.stdout)
        return result.stdout

    def test_an_alert_counts_as_sent_only_when_it_was_typed(self):
        # 0 delivered, 4 typed but not proven, 3 not safe, 1 failed, 2 anything else.
        for answer, typed in ((0, True), (4, True), (3, False), (1, False), (2, False)):
            with self.subTest(answer=answer):
                self.fresh()
                for seconds in (0, 120):
                    output = self.round(answer, seconds)
                    self.assertEqual(self.closed.exists(), typed, output)
                    self.assertIn(f"SENT={int(typed and seconds == 0)}", output)
                calls = self.calls.read_text().splitlines()
                self.assertEqual(len(calls), 1 if typed else 2, "once when typed, else every round")
                self.assertIn("--type-notice %7 [vibesquad] MONITOR: blocked: coding/TASK-monitor.md parked",
                              calls[0])
                self.assertFalse((self.root / "_state/notifications").exists())

    def test_a_refused_alert_is_typed_once_in_a_later_round(self):
        self.assertIn("pane_state=fixture", self.round(3), "the log says what stood in the way")
        self.round(0, 120)
        self.round(0, 240)
        self.assertEqual(len(self.calls.read_text().splitlines()), 2)
        self.assertEqual([path.name for path in self.state.iterdir()], [self.closed.name])

    def test_the_typing_check_hears_how_long_the_alert_has_waited(self):
        """It types into a screen it does not know after ten minutes, not before and not never."""
        for seconds in range(0, 601, 120):
            self.round(3, seconds)
        waited = [line.split()[0] for line in self.calls.read_text().splitlines()]
        self.assertEqual(waited, ["0", "120", "240", "360", "480", "600"])

    def test_a_job_that_ended_while_its_alert_waited_leaves_no_marker(self):
        stuck = self.state / "stuck-task-TASK-monitor-codex-alerted"
        self.round(3, command=f'send_alert "fixture alert" {shlex.quote(str(stuck))} || true\n'
                              "detect_stale_active coding")
        self.assertEqual(len(list(self.state.iterdir())), 2, "both alerts wait")
        for name in ("inbox/TASK-monitor.md", "outbox/TASK-monitor-response.md"):
            path = self.root / "departments/coding" / name
            path.parent.mkdir(exist_ok=True)
            path.write_text("fixture")
        self.round(3, 120, "archive_completed_inbox coding\nauto_archive_completed coding")
        self.assertEqual(list(self.state.iterdir()), [])


class IsolatedMonitorTmuxRehearsal(unittest.TestCase):
    """The alert in real windows: Chrono's, and a bystander's beside it."""

    ALERT = "[vibesquad] MONITOR: MONITOR-RECIPIENT-CONTROL"

    def start(self, *, bystander_active=False, valid_identity=True, screen=None):
        tmux = shutil.which("tmux")
        if tmux is None:
            self.skipTest("tmux executable unavailable")
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.root = root = Path(stack.enter_context(
            tempfile.TemporaryDirectory(prefix="monitor-tmux-", dir="/tmp")))
        self.env = monitor_env(root)
        for name in ("TMUX", "TMUX_PANE", "TMUX_TMPDIR"):
            self.env.pop(name, None)
        # The full socket path in every call: this server can never be the host's.
        self.base = [tmux, "-S", str(root / "sock"), "-f", "/dev/null"]
        (root / "tui.py").write_text(TUI)

        def box(name):
            return shlex.join(["python3", "-u", str(root / "tui.py"),
                               str(root / f"{name}.mode"), str(root / f"{name}.log")])

        start = self.call("new-session", "-d", "-s", "monitor-fixture", "-n", "chrono",
                          "-x", "160", "-y", "30", screen or box("chrono"), check=False)
        if start.returncode:
            self.skipTest(f"isolated tmux unavailable (rc={start.returncode}): {start.stderr.strip()}")
        stack.callback(lambda: self.call("kill-server", check=False))
        self.pane = self.call("display-message", "-p", "-t", "monitor-fixture:chrono.0", "#{pane_id}").stdout.strip()
        pid = self.call("display-message", "-p", "-t", self.pane, "#{pane_pid}").stdout.strip()
        self.other = self.call("split-window", "-h", "-P", "-F", "#{pane_id}", "-t", self.pane,
                               box("bystander")).stdout.strip()
        self.wait_for(self.pane, "READY" if screen else "❯")
        self.wait_for(self.other, "❯")
        self.call("select-pane", "-t", self.other if bystander_active else self.pane)

        wrapper = root / "tmux"
        self.sends = root / "sends"
        command = shlex.join(self.base)
        wrapper.write_text(
            '#!/bin/bash\n'
            'if [[ "$1" == send-keys ]]; then\n'
            f'    {{ printf "<%s>" "$@"; printf "\\n"; }} >> {shlex.quote(str(self.sends))}\n'
            'fi\n'
            f'{command} "$@" || exit $?\n'
            'if [[ "$1" == send-keys && "$2" == -l ]]; then\n'
            f'    {command} select-pane -t {shlex.quote(self.other)}\n'
            'fi\n'
        )
        wrapper.chmod(0o755)
        ps = root / "ps"
        ps.write_text(f'#!/bin/bash\nif [[ "$1" == -o ]]; then echo fixture-start; else echo "{pid} 1 S+ /fixture/claude"; fi\n')
        ps.chmod(0o755)
        pidfile = root / "coordinator.pid"
        pidfile.write_text(
            f"pid {pid}\nshape pane\ntarget monitor-fixture:chrono\nstart fixture-start\n"
            if valid_identity else ""
        )
        self.env.update(PATH=f"{root}:{self.env['PATH']}", TMUX_BIN=str(wrapper),
                        CHRONO_COORDINATOR_PIDFILE=str(pidfile))

    def call(self, *args, check=True):
        return subprocess.run(self.base + list(args), env=self.env, capture_output=True,
                              text=True, timeout=10, check=check)

    def screen(self, pane):
        return self.call("capture-pane", "-p", "-J", "-t", pane).stdout

    def wait_for(self, pane, text):
        deadline = time.monotonic() + 8
        while text not in self.screen(pane):
            self.assertLess(time.monotonic(), deadline, f"{text!r} never came on screen")
            time.sleep(0.02)

    def alert(self, seconds=0):
        """One round's alert; returns what it printed. The bystander must never notice."""
        shell = ('set -uo pipefail\nsource "$1"\n'
                 'CHRONO_PANE=monitor-fixture:chrono\nalerts=0\n'
                 + monitor_function("send_alert")
                 + '\nsend_alert MONITOR-RECIPIENT-CONTROL recipient-control\necho "CLOSED=$?"\n')
        result = subprocess.run(["bash", "-c", shell, "monitor-rehearsal", str(HELPER)],
                                env={**self.env, "now": str(NOW + seconds)},
                                capture_output=True, text=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("ALERT: MONITOR-RECIPIENT-CONTROL", result.stdout)
        self.assertEqual(self.events("bystander"), [], "a bystander got keys")
        self.assertNotIn("MONITOR-RECIPIENT-CONTROL", self.screen(self.other))
        return result.stdout

    def events(self, name):
        log = self.root / f"{name}.log"
        return [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []

    def keys(self):
        return self.sends.read_text().splitlines() if self.sends.exists() else []

    def assert_delivered_once(self):
        self.assertEqual(self.keys(), [f"<send-keys><-l><-t><{self.pane}><{self.ALERT}>",
                                       f"<send-keys><-t><{self.pane}><Enter>"])
        self.assertEqual(self.events("chrono"), [{"ev": "SUBMIT", "text": self.ALERT}])

    def test_active_pane_switch_between_text_and_enter_keeps_recipient(self):
        self.start()
        output = self.alert()
        self.assert_delivered_once()
        self.assertIn("CLOSED=0", output)
        self.assertNotIn("pane nudge skipped", output)

    def test_bystander_already_active_never_receives_alert(self):
        self.start(bystander_active=True)
        self.alert()
        self.assert_delivered_once()

    def test_missing_identity_sends_no_keys_but_keeps_the_log_line(self):
        self.start(valid_identity=False)
        self.assertIn("pane nudge skipped:", self.alert())
        self.assertEqual(self.keys(), [])
        self.assertEqual(self.events("chrono"), [])

    def test_an_open_question_is_not_answered_and_the_alert_comes_after_it(self):
        self.start()
        (self.root / "chrono.mode").write_text("dialog")
        self.wait_for(self.pane, "Esc to cancel")
        output = self.alert()
        self.assertEqual(self.events("chrono"), [], "an Enter here answers the question")
        self.assertEqual(self.keys(), [])
        self.assertIn("CLOSED=1", output)
        self.assertIn("pane_state=dialog", output)
        (self.root / "chrono.mode").write_text("idle")
        self.wait_for(self.pane, "auto mode on")
        self.assertIn("CLOSED=0", self.alert(120))
        self.assert_delivered_once()

    def test_a_screen_nobody_knows_gets_the_alert_after_ten_minutes(self):
        # No terminal echo: a captured alert proves Enter reached cat too.
        self.start(screen="stty -echo; printf 'READY\\n'; exec /bin/cat")
        for seconds in (0, 120, 599):
            self.assertIn("CLOSED=1", self.alert(seconds))
        self.assertEqual(self.keys(), [])
        self.assertIn("CLOSED=0", self.alert(600))
        self.wait_for(self.pane, self.ALERT)
        self.assertEqual(len(self.keys()), 2)


if __name__ == "__main__":
    unittest.main()
