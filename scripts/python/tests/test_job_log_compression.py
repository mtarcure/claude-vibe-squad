"""Settled worker job logs are compressed after three days, and every reader
that can still be asked about one keeps working.

Measured 2026-12-23: 20 logs held 1.9 GB (Codex events with embedded images)
and nothing trimmed them until month end. Only settled attempts are touched,
so the live-log readers (squad monitor, spawn viewer, cancel) never see a
compressed file.
"""

from __future__ import annotations

import gzip
import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import dispatch_log  # noqa: E402
import state_archive as archive  # noqa: E402

NOW = 2_000_000_000.0
DAY = 86400
BODY = (json.dumps({"type": "tool_use", "name": "Skill"}) + "\n") * 3 + "x" * 5000 + "\n"


class JobLogCompressionTests(unittest.TestCase):
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.repo = Path(temporary.name).resolve()
        self.state = self.repo / "_state"
        self.board = self.state / "board-dispatch"
        self.archived = self.state / "board-dispatch-archive"
        self.board.mkdir(parents=True)
        self.archived.mkdir()
        self.registry: dict[str, object] = {}

    def attempt(self, task, status, age_days, *, folder=None, pid=None, body=BODY):
        folder = folder or self.board
        self.registry[task] = {"status": status}
        (self.state / "active-tasks.json").write_text(json.dumps(self.registry))
        base = folder / f"{task}.d-{'1' * 32}"
        log = Path(f"{base}.log")
        log.write_text(body, encoding="utf-8")
        stamp = NOW - age_days * DAY
        os.utime(log, (stamp, stamp))
        descriptor = {"schema": "board-dispatch-process/v2", "task_id": task,
                      "attempt_id": f"d-{'1' * 32}", "log_path": str(log)}
        if pid:
            descriptor["pid"] = pid
        Path(f"{base}.dispatch.json").write_text(json.dumps(descriptor))
        return log

    def run_compress(self, apply=True):
        return archive.compress_job_logs(self.state, apply, now=NOW)

    def test_old_settled_logs_are_compressed_in_both_folders_with_same_bytes(self) -> None:
        in_board = self.attempt("TASK-a", "complete", 4)
        in_archive = self.attempt("TASK-b", "closed", 10, folder=self.archived)
        count, saved = self.run_compress()
        self.assertEqual(count, 2)
        self.assertGreater(saved, 0)
        for log in (in_board, in_archive):
            self.assertFalse(log.exists(), log)
            packed = Path(f"{log}.gz")
            with gzip.open(packed, "rt", encoding="utf-8") as stream:
                self.assertEqual(stream.read(), BODY)
            self.assertEqual(int(packed.stat().st_mtime), int(log_time(log, self)))

    def test_young_live_and_non_log_files_are_left_alone(self) -> None:
        young = self.attempt("TASK-young", "complete", 2)
        live = self.attempt("TASK-live", "in-flight", 30)
        running = self.attempt("TASK-running", "complete", 30, pid=os.getpid())
        link = self.board / "TASK-link.d-x.log"
        link.symlink_to(young)
        other = self.board / "notes.log"
        other.write_text("keep")
        os.utime(other, (NOW - 30 * DAY, NOW - 30 * DAY))
        self.assertEqual(self.run_compress()[0], 0)
        for path in (young, live, running, other):
            self.assertTrue(path.is_file() and not Path(f"{path}.gz").exists(), path)
        self.assertTrue(link.is_symlink())

    def test_report_mode_changes_nothing_and_a_second_run_finds_nothing(self) -> None:
        log = self.attempt("TASK-a", "complete", 5)
        self.assertEqual(self.run_compress(apply=False)[0], 1)
        self.assertTrue(log.exists() and not Path(f"{log}.gz").exists())
        self.assertEqual(self.run_compress()[0], 1)
        self.assertEqual(self.run_compress()[0], 0)

    def test_a_crash_between_publish_and_removal_is_repaired_not_duplicated(self) -> None:
        log = self.attempt("TASK-a", "complete", 5)
        with gzip.open(f"{log}.gz", "wt", encoding="utf-8") as stream:
            stream.write(BODY)
        self.assertEqual(self.run_compress()[0], 1)
        self.assertFalse(log.exists())
        self.assertTrue(Path(f"{log}.gz").exists())

    def test_a_mismatching_existing_gz_keeps_both_files(self) -> None:
        log = self.attempt("TASK-a", "complete", 5)
        with gzip.open(f"{log}.gz", "wt", encoding="utf-8") as stream:
            stream.write("something else")
        self.run_compress()
        self.assertTrue(log.exists() and Path(f"{log}.gz").exists())

    # -- readers -----------------------------------------------------------

    def test_skill_telemetry_reads_a_compressed_transcript(self) -> None:
        log = self.attempt("TASK-a", "complete", 5)
        self.run_compress()
        self.assertFalse(log.exists())
        (self.state / "dispatch-log.jsonl").write_text(
            json.dumps({"ts": "now", "task_id": "TASK-a"}) + "\n")
        result = dispatch_log.record_skill_telemetry(self.repo, "TASK-a")
        self.assertEqual(result.skills, 3)
        self.assertEqual(Path(result.transcript).name, f"{log.name}.gz")

    def test_telemetry_after_nightly_moves_a_descriptor_and_log(self):
        log = self.attempt("TASK-moved", "closed", 5)
        for path in self.board.iterdir():
            path.rename(self.archived / path.name)
        self.run_compress()
        (self.state / "dispatch-log.jsonl").write_text(
            json.dumps({"ts": "now", "task_id": "TASK-moved"}) + "\n")
        result = dispatch_log.record_skill_telemetry(self.repo, "TASK-moved")
        self.assertEqual(result.skills, 3)
        self.assertEqual(result.transcript, self.archived / (log.name + ".gz"))

    def test_existing_gzip_symlink_is_not_a_backup(self):
        log = self.attempt("TASK-a", "complete", 4)
        target = self.repo / "unrelated.gz"
        with gzip.open(target, "wb") as stream:
            stream.write(log.read_bytes())
        Path(f"{log}.gz").symlink_to(target)
        self.assertEqual(self.run_compress()[0], 0)
        self.assertTrue(log.exists())

    def test_retention_still_counts_expires_and_removes_a_compressed_transcript(self) -> None:
        recent = self.attempt("TASK-recent", "complete", 10)
        old = self.attempt("TASK-old", "complete", 31)
        self.run_compress()
        report = dispatch_log.enforce_transcript_retention(
            self.repo, retention_days=30, apply=False, now=NOW)
        self.assertEqual((report.retained_recent, report.expired, report.missing), (1, 1, 0))
        applied = dispatch_log.enforce_transcript_retention(
            self.repo, retention_days=30, apply=True, now=NOW)
        self.assertEqual(applied.removed, 1)
        self.assertFalse(Path(f"{old}.gz").exists())
        self.assertTrue(Path(f"{recent}.gz").exists())

    def test_month_packing_still_takes_the_compressed_files(self) -> None:
        self.attempt("TASK-a", "complete", 40, folder=self.archived)
        self.run_compress()
        for descriptor in self.archived.glob("*.dispatch.json"):
            descriptor.unlink()
        self.assertEqual(archive.pack_history(self.state, False, now=NOW), 1)


def log_time(log: Path, case: JobLogCompressionTests) -> float:
    return NOW - {"TASK-a": 4, "TASK-b": 10}[log.name.split(".")[0]] * DAY


if __name__ == "__main__":
    unittest.main()
