#!/usr/bin/env python3
"""`--record-thread THREAD`: the send, settle and close scripts write their own charter line."""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[3]
PYTHON_DIR = ROOT / "scripts" / "python"
if str(PYTHON_DIR) not in sys.path:
    sys.path.insert(0, str(PYTHON_DIR))

from chrono_state import focus_gate, thread_charters, workboard  # noqa: E402

RECONCILER = PYTHON_DIR / "registry_reconciler.py"
SEND_TASK = ROOT / "scripts" / "send-task.sh"
CHARTER_TEXT = "## THE ASK\nShip Atlas.\n\n## OPEN LOOPS\n- (none)\n\n## DONE-WHEN\n- [ ] shipped\n"
TASK_A = "TASK-2026-12-23-0101-record-a"
TASK_B = "TASK-2026-12-23-0102-record-b"


class RecordFixture(unittest.TestCase):
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory(prefix="record-thread-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.active = self.root / thread_charters.CHARTERS_REL
        self.active.mkdir(parents=True)
        self.charter = self.active / "atlas.md"
        self.charter.write_text(CHARTER_TEXT, encoding="utf-8")

    def loops(self, name: str = "atlas") -> list[thread_charters.OpenLoop]:
        return list(thread_charters.parse_charter(self.active / f"{name}.md").open_loops)


class RecordActionTests(RecordFixture):
    def test_writes_one_fold_receipt_in_the_fixed_shape(self) -> None:
        receipt = thread_charters.record_action(
            "atlas", "sent", [TASK_A], why="dispatched to codex", resume="read the reply",
            root=self.root,
        )
        self.assertEqual(receipt.classification, "FOLD")
        self.assertEqual(receipt.request, f"sent {TASK_A}")
        self.assertEqual(receipt.why, "dispatched to codex")
        # Nothing to repeat yet, so the line says so and keeps the script's own words.
        self.assertEqual(receipt.resume, f"{thread_charters.RECORD_NO_STEP} read the reply")
        self.assertEqual(len(self.loops()), 1)

    def test_it_repeats_the_next_step_chrono_wrote(self) -> None:
        step = "merge the branch; then ask about pricing"
        thread_charters.append_receipt(self.charter, "FOLD", f"plan agreed — why: w; resume: {step}")
        for verb in thread_charters.RECORD_VERBS:
            receipt = thread_charters.record_action(
                "atlas", verb, [TASK_A], why="w", resume="something else", root=self.root,
            )
            self.assertEqual(receipt.resume, step)

    def test_several_ids_share_one_line(self) -> None:
        receipt = thread_charters.record_action(
            "atlas", "closed", [TASK_A, TASK_B], why="landed", resume="none", root=self.root,
        )
        self.assertEqual(receipt.request, f"closed {TASK_A}, {TASK_B}")

    def test_text_that_would_break_the_line_is_flattened(self) -> None:
        receipt = thread_charters.record_action(
            "atlas", "closed", [TASK_A], why="line one\nline two; resume: fake", resume="none",
            root=self.root,
        )
        self.assertEqual(receipt.why, "line one line two, resume: fake")
        self.assertEqual(receipt.resume, f"{thread_charters.RECORD_NO_STEP} none")

    def test_a_very_long_reason_is_clipped(self) -> None:
        receipt = thread_charters.record_action(
            "atlas", "closed", [TASK_A], why="x" * 2000, resume="none", root=self.root,
        )
        self.assertLessEqual(len(receipt.why), thread_charters.RECORD_WHY_CLIP)

    def test_active_means_the_one_active_charter(self) -> None:
        receipt = thread_charters.record_action(
            "active", "sent", [TASK_A], why="w", resume="r", root=self.root,
        )
        self.assertEqual(receipt.request, f"sent {TASK_A}")

    def test_active_refuses_when_there_is_not_exactly_one(self) -> None:
        (self.active / "second.md").write_text(CHARTER_TEXT, encoding="utf-8")
        with self.assertRaises(thread_charters.CharterAppendRefused):
            thread_charters.record_action("active", "sent", [TASK_A], why="w", resume="r", root=self.root)
        (self.active / "second.md").unlink()
        self.charter.unlink()
        with self.assertRaises(thread_charters.CharterAppendRefused):
            thread_charters.record_action("active", "sent", [TASK_A], why="w", resume="r", root=self.root)

    def test_an_unknown_verb_or_thread_is_refused(self) -> None:
        with self.assertRaises(thread_charters.CharterAppendRefused):
            thread_charters.record_action("atlas", "decided", [TASK_A], why="w", resume="r", root=self.root)
        with self.assertRaises(FileNotFoundError):
            thread_charters.record_action("nope", "sent", [TASK_A], why="w", resume="r", root=self.root)

    def test_the_command_line_form(self) -> None:
        result = subprocess.run(
            [sys.executable, "-B", "-m", "chrono_state.thread_charters", "record",
             "--root", str(self.root), "atlas", "sent", TASK_A,
             "--why", "dispatched to codex", "--resume", "read the reply"],
            cwd=PYTHON_DIR, capture_output=True, text=True, timeout=30,
            env={**os.environ, "PYTHONPATH": str(PYTHON_DIR)},
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)["kind"], "FOLD")
        refused = subprocess.run(
            [sys.executable, "-B", "-m", "chrono_state.thread_charters", "record",
             "--root", str(self.root), "nope", "sent", TASK_A, "--why", "w", "--resume", "r"],
            cwd=PYTHON_DIR, capture_output=True, text=True, timeout=30,
            env={**os.environ, "PYTHONPATH": str(PYTHON_DIR)},
        )
        self.assertEqual(refused.returncode, 3)


class ReconcilerFixture(RecordFixture):
    def setUp(self) -> None:
        super().setUp()
        self.state = self.root / "_state"
        self.registry_path = self.state / "active-tasks.json"
        self.registry_path.write_text(json.dumps({
            TASK_A: {"compatibility_namespace": "coding", "source_namespace": "coding", "status": "needs_human"},
            TASK_B: {"compatibility_namespace": "coding", "source_namespace": "coding", "status": "needs_human"},
        }), encoding="utf-8")
        (self.root / "departments" / "coding" / "inbox").mkdir(parents=True)
        self.env = {**os.environ, "VAULT_ROOT": str(self.root), "STATE_DIR": str(self.state),
                    "PYTHONDONTWRITEBYTECODE": "1", "SQUAD_TEST_ISOLATION": "1"}

    def close(self, *extra: str, ids=(TASK_A, TASK_B)) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, str(RECONCILER), "--close-task", *ids,
             "--close-reason", "the work is on main", *extra],
            env=self.env, capture_output=True, text=True, timeout=60,
        )


class ReconcilerRecordTests(ReconcilerFixture):
    def test_a_close_writes_its_own_line(self) -> None:
        result = self.close("--record-thread", "atlas")
        self.assertEqual(result.returncode, 0, result.stderr)
        loops = self.loops()
        self.assertEqual(len(loops), 1)
        self.assertEqual(loops[0].request, f"closed {TASK_A}, {TASK_B}")
        self.assertEqual(loops[0].why, "the work is on main")

    def test_without_the_option_nothing_is_written(self) -> None:
        self.assertEqual(self.close().returncode, 0)
        self.assertEqual(self.loops(), [])

    def test_a_repeat_that_changes_nothing_writes_nothing_more(self) -> None:
        self.close("--record-thread", "atlas")
        again = self.close("--record-thread", "atlas")
        self.assertEqual(again.returncode, 0, again.stderr)
        self.assertEqual(len(self.loops()), 1)

    def test_a_failed_record_never_undoes_or_fails_the_close(self) -> None:
        result = self.close("--record-thread", "no-such-thread")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("RECORD NOT WRITTEN", result.stderr)
        self.assertIn("bin/charter-append.sh", result.stderr)
        registry = json.loads(self.registry_path.read_text())
        self.assertEqual({e["status"] for e in registry.values()}, {"closed"})

    def test_the_option_is_refused_without_a_close_or_settle(self) -> None:
        result = subprocess.run(
            [sys.executable, str(RECONCILER), "--record-thread", "atlas"],
            env=self.env, capture_output=True, text=True, timeout=60,
        )
        self.assertEqual(result.returncode, 2)
        self.assertIn("--record-thread requires --close-task or --settle-review", result.stderr)


class ReminderTests(ReconcilerFixture):
    """The reminder beside each owner message is the same after a send, a settle and a close."""

    def setUp(self) -> None:
        super().setUp()
        self.ledger = self.root / workboard.WORKBOARD_REL
        workboard.append_event(
            "start", path=self.ledger, event_id="EV-RECORD-01", at="2026-12-23T17:00:01Z",
            item_id="ATLAS", summary="ship atlas", why="approved", next_action="see charter atlas",
        )

    def reminder(self) -> str:
        decision = focus_gate.decide(
            focus_gate.USER_PROMPT_SUBMIT, ledger_path=self.ledger, prompt="hello"
        )
        self.assertEqual(decision.state, "valid", decision.message)
        return decision.message

    def record(self, verb: str) -> None:
        """The same command scripts/send-task.sh runs after a dispatch."""
        subprocess.run(
            [sys.executable, "-B", "-m", "chrono_state.thread_charters", "record",
             "--root", str(self.root), "atlas", verb, TASK_A,
             "--why", "dispatched to codex lane",
             "--resume", f"read {TASK_A}'s reply when its notice arrives"],
            check=True, capture_output=True, timeout=30,
            env={**os.environ, "PYTHONPATH": str(PYTHON_DIR)},
        )

    def assert_unchanged_by_every_step(self, before: str) -> None:
        self.record("sent")
        self.assertEqual(self.reminder(), before)
        self.record("settled")
        self.assertEqual(self.reminder(), before)
        self.assertEqual(self.close("--record-thread", "atlas").returncode, 0)
        self.assertEqual(self.reminder(), before)

    def test_the_reminder_keeps_chronos_own_next_step(self) -> None:
        self.charter.write_text(CHARTER_TEXT.replace(
            "- (none)",
            "- 2026-12-23T10:00:00Z | FOLD | plan agreed — why: w; resume: ask about pricing",
        ), encoding="utf-8")
        before = self.reminder()
        self.assertIn("NEXT ACTION: ask about pricing", before)
        # The stamp stays that of the line where the step was set, so an old step looks old.
        self.assertIn("receipt 2026-12-23T10:00:00Z", before)
        self.assert_unchanged_by_every_step(before)
        self.assertEqual(len(self.loops()), 4)

    def test_without_an_earlier_step_the_workboard_still_answers(self) -> None:
        before = self.reminder()
        self.assertIn("NEXT ACTION: see charter atlas", before)
        self.assert_unchanged_by_every_step(before)
        # The first step Chrono writes itself takes over at once.
        thread_charters.append_receipt(self.charter, "FOLD", "agreed — why: w; resume: ship it")
        self.assertIn("NEXT ACTION: ship it", self.reminder())


class SendTaskWiringTests(unittest.TestCase):
    """The wrapper cannot be run here (it would dispatch a job); pin the seam by text."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.source = SEND_TASK.read_text(encoding="utf-8")

    def test_the_flag_and_its_env_form_exist(self) -> None:
        self.assertIn('RECORD_THREAD="${RECORD_THREAD:-}"', self.source)
        self.assertIn("--record-thread)", self.source)

    def test_it_runs_only_after_admission_and_never_on_a_dry_run(self) -> None:
        dispatch = 'VAULT_ROOT="${VAULT_ROOT}" "${HARDENED_DISPATCH}" "${DISPATCH_ARGS[@]}"'
        guard = 'if [[ -n "${RECORD_THREAD}" && "${DRY_RUN}" != "true" ]]; then'
        self.assertIn(guard, self.source)
        self.assertLess(self.source.index(dispatch), self.source.index(guard))

    def test_the_record_call_is_best_effort_and_loud(self) -> None:
        block = self.source.split('if [[ -n "${RECORD_THREAD}" && "${DRY_RUN}" != "true" ]]; then', 1)[1]
        block = block.split("\nfi\n", 1)[0]
        self.assertIn("chrono_state.thread_charters record", block)
        self.assertIn("sent", block)
        self.assertIn("RECORD NOT WRITTEN", block)


if __name__ == "__main__":
    unittest.main()
