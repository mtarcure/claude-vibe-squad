"""A finish reaches Chrono at once, and its notice says how the job really ended."""

from datetime import timedelta
import json
from pathlib import Path
import re
import unittest
from unittest import mock

from chrono_state import focus_gate
import registry_reconciler as rr
import test_notification_pipeline as pipeline

Base = pipeline.NotificationPipelineTests
ROOT = Path(__file__).resolve().parents[3]


class BatchingTests(unittest.TestCase):
    # Borrow the fixture and helpers without inheriting (and re-running) the suite.
    tmux = Base.tmux
    events = Base.events
    literal_messages = Base.literal_messages

    def setUp(self):
        pipeline.NotificationPipelineTests.setUp(self)
        self.registry["TASK-still-running"] = {"status": "in-flight"}

    def fresh_receipts(self):
        """Forget earlier subtests' receipts, which would answer for the same event key."""
        import shutil
        shutil.rmtree(rr.CHRONO_NOTIFY_RECEIPTS_DIR, ignore_errors=True)
        self.sends.clear()

    def sweep(self, events):
        return rr.deliver_notification_sweep(events, self.registry, self.now)

    def test_a_finish_goes_out_at_once_while_other_jobs_run(self):
        """For one day it waited for its neighbours: about four minutes for every second finish."""
        for status in ("complete", "AUTO-CLOSED", "completed"):
            with self.subTest(status=status):
                self.fresh_receipts()
                self.assertEqual(self.sweep(self.events([status])), [True])
                self.assertEqual(len(self.literal_messages()), 1)
                self.assertIn("TASK-fixture-0", self.literal_messages()[0])

    def test_four_finishes_at_once_are_one_digest_as_before(self):
        self.assertEqual(self.sweep(self.events(["complete"] * 4)), [True] * 4)
        self.assertEqual(len(self.literal_messages()), 1)
        self.assertTrue(self.literal_messages()[0].startswith("[vibesquad] BOARD DIGEST: complete=4"))

    def test_a_finish_still_waiting_from_the_old_way_is_delivered(self):
        outbox = self.root / "departments/coding/outbox"
        outbox.mkdir(parents=True)
        task = "TASK-held-1"
        rr.REGISTRY_PATH.write_text(json.dumps({"TASK-still-running": {"status": "in-flight"}, task: {
            "status": "in-flight", "specialist": "build", "to_model": "gpt-codex",
            "compatibility_namespace": "coding", "delivery_generation": 1,
            "dispatched_at": "2020-01-01T00:00:00Z",
        }}))
        (outbox / f"{task}-response.md").write_text("---\nstatus: complete\n---\n\nFixture complete.\n")
        with mock.patch.object(rr, "RESPONSE_MIN_AGE", timedelta(0)), \
                mock.patch.object(rr, "deliver_notification_sweep", side_effect=lambda events, *_: [False] * len(events)):
            rr.reconcile(None, dry_run=False)
        rows = json.loads(rr.REGISTRY_PATH.read_text())
        rows[task][rr.NOTIFICATION_PENDING_EVENTS_FIELD][f"{task}|complete|1"].update(outcome="held", queue_recorded=True)
        rr.REGISTRY_PATH.write_text(json.dumps(rows))
        with mock.patch.object(rr, "RESPONSE_MIN_AGE", timedelta(0)):
            rr.reconcile(None, dry_run=False)
            rr.reconcile(None, dry_run=False)
        settled = json.loads(rr.REGISTRY_PATH.read_text())[task]
        self.assertNotIn(rr.NOTIFICATION_PENDING_EVENTS_FIELD, settled)
        self.assertEqual(len(self.literal_messages()), 1)

    # -- how the job really ended ---------------------------------------------------
    SAVED = {
        "terminal_receipt_evidence_status": "preserved", "terminal_receipt_evidence_commit": "a" * 40,
        "terminal_receipt_evidence_ref": "refs/heads/worktree/TASK-fixture-0/d-1",
    }

    def test_an_auto_closed_job_is_named_by_how_it_ended(self):
        saved = "blocked, work saved on worktree/TASK-fixture-0/d-1"
        cases = (
            ("AUTO-CLOSED", {"closed_from_status": "complete"}, "complete"),
            ("AUTO-CLOSED", {"closed_from_status": "blocked"}, "blocked"),
            ("AUTO-CLOSED", {"closed_from_status": "blocked", **self.SAVED}, saved),
            ("blocked", self.SAVED, saved),
            # A finished job names no branch: its work is already where it belongs.
            ("complete", self.SAVED, "complete"),
            # A receipt that saved nothing, or a ref that is no branch name, promises nothing.
            ("blocked", {**self.SAVED, "terminal_receipt_evidence_status": "none"}, "blocked"),
            ("blocked", {**self.SAVED, "terminal_receipt_evidence_commit": ""}, "blocked"),
            ("blocked", {**self.SAVED, "terminal_receipt_evidence_ref": "refs/heads/a b; c"}, "blocked"),
            # An ending nobody recorded is not guessed.
            ("AUTO-CLOSED", {}, "auto-closed"),
            ("needs_human", self.SAVED, "needs-human"),
        )
        del self.registry["TASK-still-running"]
        for status, fields, ending in cases:
            with self.subTest(status=status, fields=fields):
                self.fresh_receipts()
                events = self.events([status])
                self.registry["TASK-fixture-0"].update(fields)
                self.assertEqual(list(self.sweep(events)), [True])
                notice = f"[vibesquad] {ending}: TASK-fixture-0; details: _state/chrono-queue.md."
                self.assertEqual(self.literal_messages(), [notice])
                self.assertTrue(focus_gate.is_harness_notice(notice))
                self.assertFalse(focus_gate.is_harness_notice(notice + " Please investigate."))

    def test_the_digest_counts_and_names_the_endings(self):
        events = self.events(["AUTO-CLOSED"] * 4)
        for index, fields in enumerate(({"closed_from_status": "complete"}, {"closed_from_status": "complete"},
                                        {"closed_from_status": "blocked"},
                                        {"closed_from_status": "blocked", **self.SAVED})):
            self.registry[f"TASK-fixture-{index}"].update(fields)
        self.assertEqual(list(self.sweep(events)), [True] * 4)
        self.assertEqual(self.literal_messages(), [
            "[vibesquad] BOARD DIGEST: blocked=2, complete=2; action: blocked: TASK-fixture-2; "
            "blocked, work saved on worktree/TASK-fixture-0/d-1: TASK-fixture-3; "
            "details: _state/chrono-queue.md."
        ])
        self.assertTrue(focus_gate.is_harness_notice(self.literal_messages()[0]))
        # Only the wording changes: receipts keep the registry status in their key.
        for index in range(4):
            key = rr.notification_event_key(f"coding/TASK-fixture-{index}", "AUTO-CLOSED")
            self.assertTrue(rr.notification_receipt_path(key).is_file())

    def test_only_a_blocked_job_may_carry_the_saved_work_wording(self):
        for text in ("complete, work saved on main: TASK-x; details: _state/chrono-queue.md.",
                     "blocked, work saved on a b: TASK-x; details: _state/chrono-queue.md.",
                     "blocked, please fix it: TASK-x; details: _state/chrono-queue.md."):
            with self.subTest(text=text):
                self.assertFalse(focus_gate.is_harness_notice(f"[vibesquad] {text}"))


# Keep the borrowed class out of this module so the runner does not collect it.
del Base

if __name__ == "__main__":
    unittest.main()
