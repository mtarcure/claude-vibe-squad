#!/usr/bin/env python3
"""Orphan classification against a synthetic process table; no host ps or signals."""
from __future__ import annotations

import unittest

import doctor_fixture
from test_doctor_auth_probes import DoctorAuthRunner


class DoctorOrphanCliTest(DoctorAuthRunner):
    def check_rows(self, rows):
        def setup(_root, _home, local_bin, _environment):
            stub = doctor_fixture.EMPTY_PS
            # Only the orphan audit receives these rows; keep other ps shapes empty.
            stub = stub.rsplit("exit 0", 1)[0] + (
                'if [[ "$*" == "-eo pid=,ppid=,etime=,args=" ]]; then\n'
                "cat <<'ROWS'\n" + rows + "\nROWS\nfi\nexit 0\n"
            )
            doctor_fixture.write_stub(local_bin, "ps", stub)
        return self.run_doctor(setup=setup)

    def test_codex_app_server_daemon_is_not_an_orphan(self):
        _result, summary, report = self.check_rows(
            "100 1 2-00:00:00 /usr/bin/codex app-server daemon\n"
            "101 1 2-00:00:00 /usr/bin/node /opt/bin/codex app-server daemon"
        )
        self.assertFalse(any("orphaned lane CLI" in w for w in summary["warnings"]))
        self.assertNotIn("codex PID 100", report)
        self.assertNotIn("codex PID 101", report)

    def test_real_codex_exec_orphans_are_reported(self):
        _result, summary, _report = self.check_rows(
            "200 1 01:02:03 /usr/bin/codex exec dummy-prompt\n"
            "201 1 01:02:03 /usr/bin/node /opt/bin/codex exec dummy-prompt"
        )
        warnings = "\n".join(summary["warnings"])
        self.assertIn("2 orphaned lane CLI", warnings)
        self.assertIn("codex PID 200", warnings)
        self.assertIn("codex PID 201", warnings)
        self.assertNotIn("dummy-prompt", warnings)

    def test_existing_claude_harnesses_and_attached_sessions_remain_excluded(self):
        _result, summary, report = self.check_rows(
            "300 1 01:00:00 /usr/bin/claude bg-pty-host\n"
            "301 1 01:00:00 /usr/bin/claude daemon\n"
            "302 1 01:00:00 /usr/bin/claude bg-spare\n"
            "303 1 01:00:00 /usr/bin/claude mcp\n"
            "304 42 01:00:00 /usr/bin/codex exec dummy-prompt"
        )
        self.assertFalse(any("orphaned lane CLI" in w for w in summary["warnings"]))
        self.assertIn("codex PID 304", report)


if __name__ == "__main__":
    unittest.main()
