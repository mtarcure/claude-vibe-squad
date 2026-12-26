"""A plain SIGTERM must stop the outbox watcher and the live loop it started.

Measured live 2026-10-28: `kill <watcher pid>` left the consolidated watcher
running and only kill -9 stopped it. Its TERM trap killed the periodic
reconciler and returned, so the shell carried on, and once the shell sat in the
foreground fswatch pipeline bash deferred any trap until that pipeline ended,
which is never. A queue append failed the other way: it resets INT/TERM to the
default, so a later TERM killed the shell outright and orphaned fswatch and the
loop reading it, which could keep pinging Chrono with no watcher in charge.
"""

from __future__ import annotations

import os
from pathlib import Path
import signal
import subprocess
import tempfile
import time
import unittest


REPO = Path(__file__).resolve().parents[3]
WATCHER = REPO / "bin" / "outbox-watcher.sh"
TASK_ID = "TASK-2026-10-28-0905-sigterm-test"


def _descendants(pid: int) -> list[int]:
    out = subprocess.run(["pgrep", "-P", str(pid)], capture_output=True, text=True).stdout
    found: list[int] = []
    for child in (int(token) for token in out.split()):
        found.append(child)
        found.extend(_descendants(child))
    return found


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


class OutboxWatcherSigtermTests(unittest.TestCase):
    def _start(self, namespace: str, *, with_unhandled_reply: bool):
        tmp = tempfile.TemporaryDirectory(prefix="outbox-sigterm-")
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        vault = root / "vault"
        bin_dir = vault / "bin"
        bin_dir.mkdir(parents=True)
        (bin_dir / "outbox-watcher.sh").symlink_to(WATCHER)
        reconciler = bin_dir / "registry-reconciler.sh"
        reconciler.write_text("#!/bin/bash\nexit 0\n", encoding="utf-8")
        reconciler.chmod(0o755)
        (vault / "shared").mkdir()
        (vault / "shared" / "chrono-pane.sh").write_text(
            "chrono_pane_resolve_coordinator_id() { printf '%s' '%7'; }\n"
            "chrono_pane_has_coordinator() { return 0; }\n"
            "chrono_pane_observed_command() { echo fixture-command; }\n",
            encoding="utf-8",
        )
        (vault / "_state").mkdir()
        department = vault / "departments" / "security"
        for subdirectory in ("inbox", "active", "outbox", "archive"):
            (department / subdirectory).mkdir(parents=True)
        if with_unhandled_reply:
            # Not in the handled archive: the replay appends it to the
            # fallback queue, which is the code path that used to reset
            # INT/TERM to their defaults.
            (department / "outbox" / f"{TASK_ID}-response.md").write_text(
                "---\n"
                f"id: {TASK_ID}-response\n"
                f"in_response_to: {TASK_ID}\n"
                "from: gpt-codex\n"
                "to: chrono\n"
                "type: RESULT\n"
                "status: complete\n"
                "---\n\nfinished work.\n",
                encoding="utf-8",
            )

        fakebin = root / "fakebin"
        fakebin.mkdir()
        fswatch_pidfile = root / "fswatch.pid"
        fswatch = fakebin / "fswatch"
        # exec keeps the recorded pid: the live loop's upstream is this sleep.
        fswatch.write_text(
            "#!/bin/bash\nprintf '%s\\n' \"$$\" > \"$FSWATCH_PIDFILE\"\nexec sleep 60\n",
            encoding="utf-8",
        )
        fswatch.chmod(0o755)
        tmux = fakebin / "tmux"
        tmux.write_text(
            "#!/bin/bash\n"
            'case "$1" in\n'
            "  has-session) exit 0 ;;\n"
            "  list-windows) echo chrono ;;\n"
            "esac\n"
            "exit 0\n",
            encoding="utf-8",
        )
        tmux.chmod(0o755)

        environment = {
            **os.environ,
            "VAULT_ROOT": str(vault),
            "SQUAD_SESSION": "sigterm-fixture",
            "TMUX_BIN": str(tmux),
            "FSWATCH_PIDFILE": str(fswatch_pidfile),
            "RESPONSE_MIN_AGE_SECONDS": "0",
            "CHRONO_AUTOCAPTURE_MAX_INFLIGHT": "0",
            "PATH": f"{fakebin}:{os.environ['PATH']}",
            "PYTHONDONTWRITEBYTECODE": "1",
        }
        for name in ("CHRONO_VAULT_ROOT", "TMUX", "TMUX_PANE"):
            environment.pop(name, None)
        self.vault = vault
        watcher = subprocess.Popen(
            ["/bin/bash", str(bin_dir / "outbox-watcher.sh"), namespace],
            env=environment,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        tracked: list[int] = []

        def _cleanup() -> None:
            # Never leak fixture processes, whatever the assertions decided.
            for pid in tracked + _descendants(watcher.pid) + [watcher.pid]:
                if _alive(pid):
                    os.kill(pid, signal.SIGKILL)
            watcher.wait(timeout=5)

        self.addCleanup(_cleanup)
        deadline = time.monotonic() + 15
        while not (fswatch_pidfile.exists() and fswatch_pidfile.read_text().strip()):
            if watcher.poll() is not None or time.monotonic() > deadline:
                self.fail("watcher never reached its live fswatch loop")
            time.sleep(0.05)
        fswatch_pid = int(fswatch_pidfile.read_text().strip())
        tracked.extend([fswatch_pid, *_descendants(watcher.pid)])
        return watcher, fswatch_pid

    def _assert_term_stops_everything(self, watcher, fswatch_pid: int) -> None:
        os.kill(watcher.pid, signal.SIGTERM)
        try:
            watcher.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self.fail("watcher ignored a plain SIGTERM")
        deadline = time.monotonic() + 3
        while _alive(fswatch_pid) and time.monotonic() < deadline:
            time.sleep(0.05)
        self.assertFalse(_alive(fswatch_pid), "SIGTERM orphaned the live fswatch loop")

    def test_sigterm_stops_consolidated_watcher_in_live_loop(self) -> None:
        watcher, fswatch_pid = self._start("all", with_unhandled_reply=False)
        self._assert_term_stops_everything(watcher, fswatch_pid)

    def test_sigterm_still_stops_watcher_after_a_queue_append(self) -> None:
        watcher, fswatch_pid = self._start("security", with_unhandled_reply=True)
        self._assert_term_stops_everything(watcher, fswatch_pid)

    def test_subshell_exit_never_reaps_the_main_watcher_jobs(self) -> None:
        # Delayed retries and the live loop run handle_response_path in a
        # subshell, and its queue append reinstalls the watcher traps. Were
        # they installed there, the subshell's EXIT would kill the main
        # watcher's jobs, starting with the periodic reconciler.
        from test_board_spawn_stall_alert import _shell_function

        source = WATCHER.read_text(encoding="utf-8")
        shell = "\n".join([
            _shell_function(source, "watcher_stop_children"),
            _shell_function(source, "install_watcher_signal_traps"),
            "sleep 30 & PERIODIC_RECONCILER_PID=$!",
            "( install_watcher_signal_traps; exit 0 )",
            "sleep 0.3",
            'if kill -0 "$PERIODIC_RECONCILER_PID" 2>/dev/null; then echo alive; else echo reaped; fi',
            'kill "$PERIODIC_RECONCILER_PID" 2>/dev/null',
        ])
        run = subprocess.run(["/bin/bash", "-c", shell], capture_output=True, text=True, timeout=15)
        self.assertEqual(run.stdout.strip(), "alive", run.stderr)

    def test_heartbeat_is_written_on_start_and_removed_on_clean_exit(self) -> None:
        # The tmux badge reads this file: missing = down, older than 20 min = stale.
        watcher, fswatch_pid = self._start("all", with_unhandled_reply=False)
        heartbeat = (
            self.vault / "_state" / "runtime" / "watcher-fleet" / "sigterm-fixture"
            / "outbox-watcher.heartbeat"
        )
        self.assertTrue(heartbeat.is_file(), "no heartbeat after the watcher reached its live loop")
        self.assertLess(time.time() - heartbeat.stat().st_mtime, 60)
        self._assert_term_stops_everything(watcher, fswatch_pid)
        self.assertFalse(heartbeat.exists(), "heartbeat survived a clean exit; the badge would read a dead watcher as live")


if __name__ == "__main__":
    unittest.main()
