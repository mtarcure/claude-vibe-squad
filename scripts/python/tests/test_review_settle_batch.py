"""One verdict file can release every held job it names."""

from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys
import unittest

from chrono_state import thread_charters
import test_review_enforcement as base

Base = base.ReviewEnforcementTest
NAMES = ("TASK-2026-12-23-0001-batch-a", "TASK-2026-12-23-0002-batch-b", "TASK-2026-12-23-0003-batch-c")
REVIEW_TASK = "TASK-2026-12-23-0009-batch-review"
REVIEW_REF = f"departments/coding/outbox/{REVIEW_TASK}-response.md"


class BatchSettleTests(unittest.TestCase):
    # Borrow the fixture helpers without inheriting (and re-running) the suite.
    fixture = Base.fixture
    run_reconcile = Base.run_reconcile
    result = Base.result
    _own_response = Base._own_response
    _entry = Base._entry
    _with_review_provenance = Base._with_review_provenance

    def run_batch(self, env, ids, *, expected_returncode, ref=REVIEW_REF, extra=()):
        command = [sys.executable, str(base.RECONCILER)]
        for task_id in ids:
            command += ["--settle-review", task_id]
        command += ["--review-ref", ref, *extra]
        result = subprocess.run(command, env=env, capture_output=True, text=True, timeout=60)
        self.assertEqual(result.returncode, expected_returncode, msg=result.stderr)
        return result

    def case(self, *, named=NAMES, registry_target=NAMES[0], verdict="APPROVE", held=NAMES):
        responses = {}
        for task_id in held:
            responses.update(self._own_response(task_id, "claude", "needs_review"))
        responses[REVIEW_REF] = base.envelope({
            "id": f"{REVIEW_TASK}-response", "in_response_to": REVIEW_TASK,
            "reviews": ", ".join(named), "from": "gpt-codex", "reviewer_family": "openai",
            "to": "chrono", "type": "RESULT", "status": "complete", "verdict": verdict,
        })
        entries = {task_id: self._entry(author_family="anthropic") for task_id in held}
        entries = self._with_review_provenance(entries, REVIEW_REF, registry_target, "gpt-codex")
        _root, state, env = self.fixture(entries, responses)
        for task_id in held:
            self.run_reconcile(env, task_id)
        return state, env

    def test_one_approval_releases_every_job_it_names(self):
        state, env = self.case()
        result = self.run_batch(env, NAMES, expected_returncode=0)
        for task_id in NAMES:
            entry, _queue = self.result(state, task_id)
            self.assertEqual(entry["status"], "complete", task_id)
            self.assertEqual(entry["cross_family_review_ref"], REVIEW_REF)
            self.assertEqual(entry["verdict"], "APPROVE")
            self.assertIn(f"settled task={task_id}", result.stdout)

    def test_a_second_run_reports_already_settled(self):
        _state, env = self.case()
        self.run_batch(env, NAMES, expected_returncode=0)
        again = self.run_batch(env, NAMES, expected_returncode=0)
        self.assertEqual(again.stdout.count("already-settled"), 3)

    def test_a_job_the_file_does_not_name_stops_everything_first(self):
        state, env = self.case(named=NAMES[:2])
        refused = self.run_batch(env, NAMES, expected_returncode=2)
        self.assertIn(f"does not name: {NAMES[2]}", refused.stderr)
        for task_id in NAMES:
            self.assertEqual(self.result(state, task_id)[0]["status"], "review-required")

    def test_a_rejecting_verdict_releases_nothing(self):
        state, env = self.case(verdict="REJECT")
        refused = self.run_batch(env, NAMES, expected_returncode=2)
        self.assertIn("must be exactly APPROVE", refused.stderr)
        for task_id in NAMES:
            self.assertEqual(self.result(state, task_id)[0]["status"], "review-required")

    def test_a_file_that_drops_the_registry_target_releases_nothing(self):
        state, env = self.case(named=NAMES[1:], registry_target=NAMES[0])
        refused = self.run_batch(env, NAMES[1:], expected_returncode=2)
        self.assertIn("targets a different held task", refused.stderr)
        for task_id in NAMES:
            self.assertEqual(self.result(state, task_id)[0]["status"], "review-required")

    def case_that_stops_at_the_middle_job(self):
        # The middle job is not held for review, so the batch stops there.
        state, env = self.case(held=(NAMES[0], NAMES[2]))
        registry_path = state / "active-tasks.json"
        registry = json.loads(registry_path.read_text())
        registry[NAMES[1]] = self._entry(author_family="anthropic", status="in-flight")
        registry_path.write_text(json.dumps(registry))
        return state, env

    def charter(self, env):
        charter = Path(env["VAULT_ROOT"]) / thread_charters.CHARTERS_REL / "atlas.md"
        charter.parent.mkdir(parents=True)
        charter.write_text(
            "## THE ASK\nShip.\n\n## OPEN LOOPS\n"
            "- 2026-12-23T10:00:00Z | FOLD | plan agreed — why: w; resume: ask about pricing\n"
            "\n## DONE-WHEN\n- [ ] done\n"
        )
        return charter

    def test_a_job_that_cannot_settle_stops_the_batch_and_says_where(self):
        state, env = self.case_that_stops_at_the_middle_job()
        refused = self.run_batch(env, NAMES, expected_returncode=2)
        self.assertIn(f"settled task={NAMES[0]}", refused.stdout)
        self.assertIn(f"STOPPED at {NAMES[1]}", refused.stderr)
        self.assertIn(NAMES[2], refused.stderr)
        self.assertEqual(self.result(state, NAMES[0])[0]["status"], "complete")
        self.assertEqual(self.result(state, NAMES[2])[0]["status"], "review-required")

    def test_a_batch_that_stops_halfway_still_writes_the_line_for_what_it_settled(self):
        _state, env = self.case_that_stops_at_the_middle_job()
        charter = self.charter(env)
        refused = self.run_batch(env, NAMES, expected_returncode=2, extra=("--record-thread", "atlas"))
        self.assertIn(f"STOPPED at {NAMES[1]}", refused.stderr)
        loops = thread_charters.parse_charter(charter).open_loops
        self.assertEqual([loop.request for loop in loops[1:]], [f"settled {NAMES[0]}"])
        # The retry stops at the same job and has settled nothing new, so there is nothing to add.
        self.run_batch(env, NAMES, expected_returncode=2, extra=("--record-thread", "atlas"))
        self.assertEqual(len(thread_charters.parse_charter(charter).open_loops), 2)

    def test_the_release_writes_one_charter_line_when_asked(self):
        _state, env = self.case()
        charter = self.charter(env)
        self.run_batch(env, NAMES, expected_returncode=0, extra=("--record-thread", "atlas"))
        loops = thread_charters.parse_charter(charter).open_loops
        self.assertEqual(len(loops), 2)
        self.assertEqual(loops[1].request, "settled " + ", ".join(NAMES))
        # The next step Chrono wrote is repeated, not replaced.
        self.assertEqual(loops[1].resume, "ask about pricing")
        # A repeat settles nothing new, so it writes nothing more.
        self.run_batch(env, NAMES, expected_returncode=0, extra=("--record-thread", "atlas"))
        self.assertEqual(len(thread_charters.parse_charter(charter).open_loops), 2)

    def test_the_single_job_form_still_works(self):
        state, env = self.case(named=(NAMES[0],), held=(NAMES[0],))
        self.run_batch(env, NAMES[:1], expected_returncode=0)
        self.assertEqual(self.result(state, NAMES[0])[0]["status"], "complete")


# Keep the borrowed class out of this module so the runner does not collect it.
del Base

if __name__ == "__main__":
    unittest.main()
