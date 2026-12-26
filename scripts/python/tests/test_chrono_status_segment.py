from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
import unittest


ROOT = Path(__file__).resolve().parents[3]


class ChronoStatusSegmentTests(unittest.TestCase):
    def test_unclassified_registry_status_is_visible(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            fixture_root = Path(directory)
            (fixture_root / "bin").mkdir()
            # The badge sources both of its sibling libraries out of the vault's
            # bin/, so the fixture vault needs both.
            for library in ("doctor-log-home.sh", "doctor-state.sh"):
                shutil.copy2(ROOT / "bin" / library, fixture_root / "bin" / library)
            package = fixture_root / "scripts" / "python" / "chrono_state"
            package.mkdir(parents=True)
            shutil.copy2(
                ROOT / "scripts" / "python" / "chrono_state" / "__init__.py",
                package / "__init__.py",
            )
            shutil.copy2(
                ROOT / "scripts" / "python" / "chrono_state" / "registry.py",
                package / "registry.py",
            )
            state = fixture_root / "_state"
            state.mkdir()
            (state / "active-tasks.json").write_text(
                json.dumps(
                    {
                        "TASK-future-status": {
                            "status": "future_registry_status"
                        }
                    }
                ),
                encoding="utf-8",
            )
            doctor_logs = fixture_root / "doctor-logs"
            doctor_logs.mkdir()
            environment = {
                **os.environ,
                "VAULT_ROOT": str(fixture_root),
                "CHRONO_DOCTOR_LOG_DIR": str(doctor_logs),
            }

            completed = subprocess.run(
                ["bash", str(ROOT / "bin" / "chrono-status-segment.sh")],
                check=False,
                capture_output=True,
                text=True,
                env=environment,
            )

        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertIn("CHRONO unknown:1", completed.stdout)

    def test_watcher_heartbeat_states_are_loud_and_healthy_is_silent(self) -> None:
        # 2026-10-28: the outbox watcher was off ~90 minutes while the bar said
        # healthy. Missing heartbeat = down, older than 20 minutes = stale,
        # fresh = nothing printed.
        with tempfile.TemporaryDirectory() as directory:
            fixture_root = Path(directory)
            (fixture_root / "bin").mkdir()
            for library in ("doctor-log-home.sh", "doctor-state.sh"):
                shutil.copy2(ROOT / "bin" / library, fixture_root / "bin" / library)
            package = fixture_root / "scripts" / "python" / "chrono_state"
            package.mkdir(parents=True)
            for module in ("__init__.py", "registry.py"):
                shutil.copy2(ROOT / "scripts" / "python" / "chrono_state" / module, package / module)
            state = fixture_root / "_state"
            state.mkdir()
            (state / "active-tasks.json").write_text("{}", encoding="utf-8")
            doctor_logs = fixture_root / "doctor-logs"
            doctor_logs.mkdir()
            environment = {
                **os.environ,
                "VAULT_ROOT": str(fixture_root),
                "CHRONO_DOCTOR_LOG_DIR": str(doctor_logs),
                "SQUAD_SESSION": "fixture",
            }
            heartbeat = state / "runtime" / "watcher-fleet" / "fixture" / "outbox-watcher.heartbeat"

            def render() -> str:
                completed = subprocess.run(
                    ["bash", str(ROOT / "bin" / "chrono-status-segment.sh")],
                    check=False, capture_output=True, text=True, env=environment,
                )
                self.assertEqual(completed.returncode, 0, completed.stderr)
                return completed.stdout

            self.assertIn("watcher:down", render())
            heartbeat.parent.mkdir(parents=True)
            heartbeat.touch()
            self.assertNotIn("watcher", render())
            stale = time.time() - 1500
            os.utime(heartbeat, (stale, stale))
            self.assertIn("watcher:stale 25m", render())


if __name__ == "__main__":
    unittest.main()
