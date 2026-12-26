"""Restart replay must not ping Chrono about work it already handled.

scan_existing_responses() (bin/outbox-watcher.sh) replays every response file
on each watcher start. When a task's registry entry has been pruned, the shared
reconciler no longer reports it settled, so the replay takes the legacy
fallback path. test_outbox_watcher_replay_requeue.py pins that this path does
not RE-QUEUE a task already in _state/chrono-queue-handled.md, but the same
path still sent the tmux ping. Measured live 2026-10-28: one squad restart
replayed 4,288 replies and logged 1,231 pings in 14 minutes, 1,223 of them for
tasks already in the handled archive, and the coordinator took 54 of them in
about a minute. Transport receipts were the only dedup, and a ping skipped for
want of a registered coordinator never writes one, so the same stale pings came
back on every restart.
"""

from __future__ import annotations

import os
from pathlib import Path
import subprocess
import tempfile
import unittest


REPO = Path(__file__).resolve().parents[3]
WATCHER = REPO / "bin" / "outbox-watcher.sh"
TASK_ID = "TASK-2026-10-28-0900-replay-ping-test"
TASK_REF = f"security/{TASK_ID}"


class OutboxWatcherReplayPingTests(unittest.TestCase):
    def _run_watcher(self, *, handled: bool) -> tuple[subprocess.CompletedProcess[str], str, str]:
        with tempfile.TemporaryDirectory(prefix="outbox-replay-ping-") as tmp:
            root = Path(tmp)
            vault = root / "vault"
            bin_dir = vault / "bin"
            bin_dir.mkdir(parents=True)
            (bin_dir / "outbox-watcher.sh").symlink_to(WATCHER)

            # No settled registry entry: the pruned-registry case the live
            # replay hit, which routes the reply to the legacy fallback path.
            reconciler = bin_dir / "registry-reconciler.sh"
            reconciler.write_text("#!/bin/bash\nexit 0\n", encoding="utf-8")
            reconciler.chmod(0o755)

            # A resolvable coordinator pane, so any ping the watcher decides
            # to send actually reaches the fake tmux below.
            (vault / "shared").mkdir()
            (vault / "shared" / "chrono-pane.sh").write_text(
                "chrono_pane_resolve_coordinator_id() { printf '%s' '%7'; }\n"
                "chrono_pane_has_coordinator() { return 0; }\n"
                "chrono_pane_observed_command() { echo fixture-command; }\n",
                encoding="utf-8",
            )

            state_dir = vault / "_state"
            state_dir.mkdir()
            department = vault / "departments" / "security"
            for subdirectory in ("inbox", "active", "outbox", "archive"):
                (department / subdirectory).mkdir(parents=True)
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
            if handled:
                (state_dir / "chrono-queue-handled.md").write_text(
                    f"2026-10-27T00:00:00Z | complete | {TASK_REF} | archived by backfill\n",
                    encoding="utf-8",
                )

            fakebin = root / "fakebin"
            fakebin.mkdir()
            fswatch = fakebin / "fswatch"
            fswatch.write_text("#!/bin/bash\nexit 0\n", encoding="utf-8")
            fswatch.chmod(0o755)
            sends = root / "sends"
            tmux = fakebin / "tmux"
            tmux.write_text(
                "#!/bin/bash\n"
                'case "$1" in\n'
                "  has-session) exit 0 ;;\n"
                "  list-windows) echo chrono ;;\n"
                '  send-keys) { printf "<%s>" "$@"; printf "\\n"; } >> "$SEND_LOG" ;;\n'
                # An idle Claude Code window: an empty box with the cursor in it.
                '  display-message) echo "0 2 1" ;;\n'
                '  capture-pane) printf "────────\\n❯ \\n────────\\n" ;;\n'
                "esac\n"
                "exit 0\n",
                encoding="utf-8",
            )
            tmux.chmod(0o755)

            environment = {
                **os.environ,
                "VAULT_ROOT": str(vault),
                "SQUAD_SESSION": "replay-fixture",
                "TMUX_BIN": str(tmux),
                "SEND_LOG": str(sends),
                "RESPONSE_MIN_AGE_SECONDS": "0",
                "CHRONO_NOTIFY_VERIFY_SETTLE_SECONDS": "0",
                "CHRONO_AUTOCAPTURE_MAX_INFLIGHT": "0",
                "PATH": f"{fakebin}:{os.environ['PATH']}",
                "PYTHONDONTWRITEBYTECODE": "1",
            }
            for name in ("CHRONO_VAULT_ROOT", "TMUX", "TMUX_PANE"):
                environment.pop(name, None)
            result = subprocess.run(
                ["bash", str(bin_dir / "outbox-watcher.sh"), "security"],
                env=environment,
                capture_output=True,
                text=True,
                timeout=20,
                check=False,
            )
            sent = sends.read_text(encoding="utf-8") if sends.exists() else ""
            return result, result.stdout + result.stderr, sent

    def test_replay_does_not_ping_chrono_for_already_handled_task(self) -> None:
        result, output, sent = self._run_watcher(handled=True)

        self.assertEqual(result.returncode, 0, output)
        self.assertIn(f"skipping fallback queue: {TASK_REF} already archived", output)
        self.assertIn(f"chrono ping skipped: {TASK_REF} already handled", output)
        self.assertEqual(sent, "", f"already-handled replay reached the pane:\n{sent}")

    def test_replay_still_pings_chrono_for_unhandled_task(self) -> None:
        # Control: the same harness must deliver a ping for work Chrono has
        # not handled, so the silence above is the fix, not a dead fixture.
        result, output, sent = self._run_watcher(handled=False)

        self.assertEqual(result.returncode, 0, output)
        self.assertNotIn("chrono ping skipped", output)
        self.assertIn(f"<send-keys><-l><-t><%7><[vibesquad] ", sent)
        self.assertIn(TASK_ID, sent)
        self.assertIn("<send-keys><-t><%7><Enter>", sent)


if __name__ == "__main__":
    unittest.main()
