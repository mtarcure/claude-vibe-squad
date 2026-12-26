#!/usr/bin/env python3
"""Retry and crash-gap coverage for registry-backed Chrono notifications."""

from __future__ import annotations

from contextlib import ExitStack
from datetime import timedelta
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock


ROOT = Path(__file__).resolve().parents[3]
PYTHON_DIR = ROOT / "scripts" / "python"
if str(PYTHON_DIR) not in sys.path:
    sys.path.insert(0, str(PYTHON_DIR))

import registry_reconciler as rr  # noqa: E402
import test_outbox_watcher_pane_target as watcher_fixtures  # noqa: E402


class SimulatedCrash(RuntimeError):
    """Stand in for process death after delivery but before registry ack."""


class NotificationDeliveryRetryTest(unittest.TestCase):
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.state = self.root / "_state"
        self.registry_path = self.state / "active-tasks.json"
        self.queue_path = self.state / "chrono-queue.md"
        self.outbox = self.root / "departments" / "coding" / "outbox"
        self.outbox.mkdir(parents=True)
        self.state.mkdir(parents=True)

        self.task_id = "TASK-2026-08-30-0110-notification-delivery"
        self.event_key = f"{self.task_id}|complete|1"
        self.registry_path.write_text(
            json.dumps(
                {
                    self.task_id: {
                        "status": "in-flight",
                        "specialist": "build",
                        "to_model": "gpt-codex",
                        "compatibility_namespace": "coding",
                        "delivery_generation": 1,
                        "dispatched_at": "2020-01-01T00:00:00+00:00",
                    }
                }
            )
            + "\n",
            encoding="utf-8",
        )
        (self.outbox / f"{self.task_id}-response.md").write_text(
            "---\nstatus: complete\n---\n\nDelivery fixture completed.\n",
            encoding="utf-8",
        )

        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        for patcher in (
            mock.patch.object(rr, "VAULT_ROOT", self.root),
            mock.patch.object(rr, "STATE_DIR", self.state),
            mock.patch.object(rr, "REGISTRY_PATH", self.registry_path),
            mock.patch.object(rr, "CHRONO_QUEUE_PATH", self.queue_path),
            mock.patch.object(
                rr, "CHRONO_NOTIFY_LOCKDIR", self.state / "chrono-notify.lockdir"
            ),
            mock.patch.object(
                rr,
                "CHRONO_NOTIFY_RECEIPTS_DIR",
                self.state / "chrono-notify-receipts",
            ),
            mock.patch.object(rr, "RESPONSE_MIN_AGE", timedelta(seconds=0)),
            mock.patch.object(rr, "registered_in_canonical_registry", return_value=True),
            # These tests exercise delivery, retry and crash recovery for one
            # completion. The routine-finish wait has its own tests in
            # test_notification_batching.py.
        ):
            self.stack.enter_context(patcher)

    def entry(self) -> dict[str, object]:
        return json.loads(self.registry_path.read_text(encoding="utf-8"))[
            self.task_id
        ]

    def test_a_leftover_of_the_old_message_box_changes_nothing(self):
        """`notice_pending_events` waited for a box that is gone. It must not cost a notice."""
        for leftover in ({"old": {"kind": "complete"}}, {}, None, ["old"], "old"):
            with self.subTest(leftover=leftover):
                self.registry_path.write_text(json.dumps({self.task_id: {
                    "status": "in-flight", "delivery_generation": 1,
                    "notice_pending_events": leftover}}))
                with mock.patch.object(rr, "nudge_chrono", return_value=True) as nudge:
                    rr.reconcile(self.task_id, False)
                    settled = self.registry_path.read_bytes()
                    changed, messages = rr.reconcile(self.task_id, False)
                nudge.assert_called_once()
                self.assertEqual((self.entry()["status"], self.entry()["notification_key"]),
                                 ("complete", self.event_key))
                self.assertEqual((changed, self.registry_path.read_bytes()), (0, settled), messages)
        self.assertFalse((self.state / "notifications").exists())

    def test_clean_auto_close_and_coordination_each_nudge_once(self):
        from test_reconciler_close_replay_and_queue_dedup import auto_closed_entry
        entry = auto_closed_entry()
        events = []
        now = rr.datetime.now(rr.timezone.utc)
        rr.append_terminal_event(events, entry, self.task_id, "coding", now,
                                 "AUTO-CLOSED", "clean", "clean")
        registry = {self.task_id: entry}
        rr._prepare_notification_deliveries(registry, events, None)
        self.registry_path.write_text(json.dumps(registry))
        with mock.patch.object(rr, "nudge_chrono", return_value=True) as nudge:
            rr.reconcile(self.task_id, False)
            nudge.assert_called_once()
        self.assertEqual(self.entry()["notification_key"], f"{self.task_id}|AUTO-CLOSED|1")
        entry = {"status": "in-flight", "delivery_generation": 2}
        self.registry_path.write_text(json.dumps({self.task_id: entry}))
        (self.outbox / f"{self.task_id}-response.md").write_text("---\nstatus: complete\n---\nDone.\n\n## COORDINATION REQUESTED\nRoute follow-up.\n")
        with mock.patch.object(rr, "nudge_chrono", return_value=True) as nudge:
            rr.reconcile(self.task_id, False)
            nudge.assert_called_once()
        self.assertIn("Coordination requested", nudge.call_args.args[0])
        queue = self.queue_path.read_text()
        for status in ("AUTO-CLOSED", "complete", "COORDINATION-REQUESTED"):
            self.assertEqual(queue.count(f" | {status} | coding/{self.task_id} | "), 1, queue)

    def test_explicit_close_is_audit_only_and_never_nudged(self):
        rr.close_task(self.task_id, 'operator superseded work', 'superseded')
        with mock.patch.object(rr, "nudge_chrono", return_value=True) as nudge:
            rr.reconcile(self.task_id, False)
            nudge.assert_not_called()
        self.assertIn('operator superseded work', self.queue_path.read_text())
        # Positive control: a newly completed generation is a real obligation.
        self.registry_path.write_text(json.dumps({self.task_id: {
            'status': 'in-flight', 'delivery_generation': 2}}))
        with mock.patch.object(rr, "nudge_chrono", return_value=True) as nudge:
            rr.reconcile(self.task_id, False)
            nudge.assert_called_once()

    def test_failed_nudge_is_retried_by_next_reconcile(self) -> None:
        nudge = self.stack.enter_context(
            mock.patch.object(rr, "nudge_chrono", side_effect=(False, True))
        )

        _changed, first_messages = rr.reconcile(self.task_id, dry_run=False)
        failed = self.entry()
        self.assertNotIn("notification_key", failed)
        pending = failed["notification_pending_events"][self.event_key]
        self.assertEqual(pending["outcome"], "failed")
        self.assertEqual(pending["attempt_count"], 1)
        self.assertTrue(pending["queue_recorded"])
        self.assertIn(
            f"chrono-nudge queued-only coding/{self.task_id}", first_messages
        )

        _changed, second_messages = rr.reconcile(self.task_id, dry_run=False)
        delivered = self.entry()

        self.assertEqual(nudge.call_count, 2)
        self.assertEqual(delivered["notification_key"], self.event_key)
        self.assertNotIn("notification_pending_events", delivered)
        self.assertIn(f"chrono-nudge sent coding/{self.task_id}", second_messages)
        queue = self.queue_path.read_text(encoding="utf-8")
        self.assertEqual(queue.count(f" | coding/{self.task_id} | "), 1, queue)

    def test_successful_delivery_is_not_resent(self) -> None:
        nudge = self.stack.enter_context(
            mock.patch.object(rr, "nudge_chrono", return_value=True)
        )

        rr.reconcile(self.task_id, dry_run=False)
        rr.reconcile(self.task_id, dry_run=False)

        delivered = self.entry()
        self.assertEqual(nudge.call_count, 1)
        self.assertEqual(delivered["notification_key"], self.event_key)
        self.assertNotIn("notification_pending_events", delivered)
        queue = self.queue_path.read_text(encoding="utf-8")
        self.assertEqual(queue.count(f" | coding/{self.task_id} | "), 1, queue)

    def test_repeated_failure_retries_without_registry_churn(self) -> None:
        nudge = self.stack.enter_context(
            mock.patch.object(rr, "nudge_chrono", return_value=False)
        )

        rr.reconcile(self.task_id, dry_run=False)
        after_first_failure = self.registry_path.read_bytes()
        rr.reconcile(self.task_id, dry_run=False)

        self.assertEqual(nudge.call_count, 2)
        self.assertEqual(self.registry_path.read_bytes(), after_first_failure)
        queue = self.queue_path.read_text(encoding="utf-8")
        self.assertEqual(queue.count(f" | coding/{self.task_id} | "), 1, queue)

    def test_crash_after_send_before_key_write_stays_retryable(self) -> None:
        receipts: set[str] = set()
        operator_sends: list[str] = []

        def receipt_backed_nudge(_message: str, event_key: str, **_waited: object) -> bool:
            if event_key not in receipts:
                receipts.add(event_key)
                operator_sends.append(event_key)
            return True

        nudge = self.stack.enter_context(
            mock.patch.object(rr, "nudge_chrono", side_effect=receipt_backed_nudge)
        )
        with mock.patch.object(
            rr,
            "acknowledge_notification_delivery",
            side_effect=SimulatedCrash("process died before registry ack"),
        ):
            with self.assertRaises(SimulatedCrash):
                rr.reconcile(self.task_id, dry_run=False)

        crashed = self.entry()
        self.assertNotIn("notification_key", crashed)
        self.assertIn(self.event_key, crashed["notification_pending_events"])

        rr.reconcile(self.task_id, dry_run=False)
        recovered = self.entry()

        self.assertEqual(nudge.call_count, 2)
        self.assertEqual(
            operator_sends,
            [
                rr.notification_event_key(
                    f"coding/{self.task_id}", "complete"
                )
            ],
        )
        self.assertEqual(recovered["notification_key"], self.event_key)
        self.assertNotIn("notification_pending_events", recovered)

    def test_existing_receipt_is_success_without_another_send(self) -> None:
        receipt_key = rr.notification_event_key(
            f"coding/{self.task_id}", "complete"
        )
        receipt = rr.notification_receipt_path(receipt_key)
        receipt.parent.mkdir(parents=True)
        receipt.write_text("{}\n", encoding="utf-8")

        with (
            mock.patch.dict(rr.os.environ, {rr.TEST_ISOLATION_ENV: "0"}),
            mock.patch.object(rr.subprocess, "run") as run,
        ):
            delivered = rr.nudge_chrono("receipt-backed replay", receipt_key)

        self.assertTrue(delivered)
        run.assert_not_called()


class WatcherNoticeTagTests(unittest.TestCase):
    def test_shell_notices_are_typed_once_with_one_tag(self):
        fixture = watcher_fixtures.WatcherPaneTargetTests()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        for index, message in enumerate((
            "ok: TASK-fixture", "blocked: TASK-fixture", "REVIEW-REQUIRED: TASK-fixture",
            "needs_human: TASK-fixture", "BOARD DIGEST: complete=4",
            "RESP from model lane codex", "[vibesquad] already tagged",
        )):
            with self.subTest(message=message):
                event = f"tagged-{index}"
                expected = message if message.startswith("[vibesquad] ") else f"[vibesquad] {message}"
                before = fixture.log.read_text() if fixture.log.exists() else ""
                result = fixture.notify(event, message)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn("message_sha256=" + hashlib.sha256(expected.encode()).hexdigest(),
                              fixture.receipt(event).read_text())
                sent = fixture.log.read_text()
                self.assertEqual(fixture.notify(event, message).returncode, 0)
                self.assertEqual(fixture.log.read_text(), sent)
        self.assertFalse((fixture.root / "_state/notifications").exists())


if __name__ == "__main__":
    unittest.main()
