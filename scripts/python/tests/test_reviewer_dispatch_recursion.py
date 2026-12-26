#!/usr/bin/env python3
"""A read-only review must never demand a review of its own.

Every work type can review another job. A security implementation always needs
a second opinion, even when it declares no trigger. The same type can review
a held job without recursion. Terminal settlement still needs typed evidence.
"""

from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


sys.path.insert(0, str(Path(__file__).resolve().parent))
from ci_host_independence import (  # noqa: E402
    skip_if_trusted_lane_executable_missing,
)
from dispatch_checkout import normal_checkout_root  # noqa: E402

# send-task.sh refuses to dispatch from a linked worktree, and that refusal runs
# before every guard this suite is about -- so without this the result would
# depend on where the repo was checked out, not on the behaviour under test.
REPO = normal_checkout_root(Path(__file__).resolve().parents[3])
SEND_TASK = REPO / "bin" / "send-task.sh"
RUNTIME_MAP = REPO / "shared" / "specialist-runtime-map.tsv"

# Reconciler assertions must cover the working tree, not the HEAD-only checkout
# used by the shell dry-run fixture.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from registry_reconciler import (  # noqa: E402
    LANE_AUTHOR_FAMILY,
    _has_terminal_review_contract,
)
import test_review_enforcement as review_tests  # noqa: E402

REMOVED_SAFETY_GATE = "requires mandatory_review:true"
# `--dry-run` deliberately exits 2 once a packet clears every gate, so a caller
# chaining `--dry-run && <real dispatch>` can never mistake a rehearsal for a
# dispatch. `die` exits 1. Both codes are load-bearing assertions here.
DRY_RUN_ADMITTED = 2
DIE = 1

# Review eligibility comes from the packet. The runtime map selects a
# primary lane for each kind and permits a cross-family override.
VERDICT_ROLES = {
    "build": ("gpt-codex", "shared"),
    "security": ("gpt-codex", "shared"),
    "light": ("gemini", "shared"),
    "media": ("gemini", "shared"),
}
HIGH_SAFETY_VERDICT_ROLES = frozenset({"security"})
MEDIUM_SAFETY_VERDICT_ROLES = frozenset({"build", "media"})
LOW_SAFETY_VERDICT_ROLES = frozenset({"light"})
HIGH_SAFETY_IMPLEMENTER = ("security", "gpt-codex", "shared")
REVIEW_TARGET = "TASK-2026-07-26-0099-held"


def gated_verdict_roles() -> list[tuple[str, tuple[str, str]]]:
    """The formerly gated verdict roles used as safety-level controls."""
    return [(name, VERDICT_ROLES[name]) for name in sorted(HIGH_SAFETY_VERDICT_ROLES)]


def map_row(specialist: str) -> list[str]:
    for line in RUNTIME_MAP.read_text(encoding="utf-8").splitlines():
        fields = line.split("\t")
        if fields and fields[0] == specialist:
            return fields
    raise AssertionError(f"{specialist} is missing from {RUNTIME_MAP}")


def evidence_outputs_for(write_scope: str) -> str:
    """Declare every non-artifact write_scope path as a promoted output.

    ``bin/send-task.sh`` refuses a packet whose write_scope names a git-ignored
    path that is neither the ``return_artifact`` nor listed in
    ``evidence_outputs`` -- such a path has no promotion route, so the work
    would be destroyed at worktree cleanup. These fixtures write under
    ``_state/`` (git-ignored), so the declaration is what makes them dispatchable
    at all. It is incidental to the trigger behaviour under test; without it the
    packet dies before any review-inference code runs.
    """
    return write_scope


def packet(
    *,
    task_id: str,
    specialist: str,
    to_model: str,
    source_namespace: str,
    write_scope: str,
    review_triggers: str = "[]",
    mandatory_review: str = "false",
    review_model: str = "none",
    reviews: str = "none",
) -> str:
    fields = {
        "id": task_id,
        "to_model": to_model,
        "model_override_reason": "Exercise both reviewer families.",
        "specialist": specialist,
        "source_namespace": source_namespace,
        "risk": "[]",
        "run_id": "REVIEW-RECURSION",
        "result_type": "normal",
        "write_scope": write_scope,
        "evidence_outputs": evidence_outputs_for(write_scope),
        "read_scope": "[]",
        "operator_approved": "true",
        "parallel_safe": "true",
        "direct_lane_work_allowed": "false",
        "mandatory_review": mandatory_review,
        "review_triggers": review_triggers,
        "review_model": review_model,
        "reviews": reviews,
        "return_artifact": "_state/reviewer-recursion/out.md",
        "success_criteria": "[]",
        "out_of_scope": "[]",
    }
    rows = "\n".join(f"{key}: {value}" for key, value in fields.items())
    return f"---\n{rows}\n---\n\nRead-only review probe.\n"


class VerdictRoleSetTests(unittest.TestCase):
    """Reviewer fixtures cover both families; only typed evidence grants exemption."""

    def test_every_kind_can_review(self) -> None:
        self.assertEqual(set(VERDICT_ROLES), {"light", "build", "media", "security"})

    def test_the_verdict_partition_matches_the_runtime_map(self) -> None:
        levels = {
            "high": HIGH_SAFETY_VERDICT_ROLES,
            "medium": MEDIUM_SAFETY_VERDICT_ROLES,
            "low": LOW_SAFETY_VERDICT_ROLES,
        }
        self.assertCountEqual([name for names in levels.values() for name in names], VERDICT_ROLES)
        for level, names in levels.items():
            for name in names:
                with self.subTest(specialist=name):
                    row = map_row(name)
                    self.assertEqual(row[3], level)
                    lane = "gpt-codex" if row[6] == "codex" else row[6]
                    self.assertEqual((lane, row[1]), VERDICT_ROLES[name])

    def test_each_kind_spans_both_review_families(self) -> None:
        for specialist in VERDICT_ROLES:
            with self.subTest(specialist=specialist):
                row = map_row(specialist)
                lanes = [row[i] for i in (6, 8, 10, 13)]
                families = {LANE_AUTHOR_FAMILY["gpt-codex" if lane == "codex" else lane]
                            for lane in lanes}
                self.assertIn("anthropic", families)
                self.assertIn("openai", families)

    def test_read_only_classification_still_requires_an_empty_scope(self) -> None:
        for specialist in sorted(VERDICT_ROLES):
            with self.subTest(specialist=specialist):
                self.assertFalse(
                    _has_terminal_review_contract(
                        {"specialist": specialist, "write_scope": []}
                    )
                )
                entry = review_tests.TypedReviewContractTests.entry(specialist)
                self.assertTrue(_has_terminal_review_contract(entry))
                entry["write_scope"] = ["bin/send-task.sh"]
                self.assertFalse(_has_terminal_review_contract(entry))

    def test_terminal_review_is_typed_not_role_allowlisted(self) -> None:
        entry = review_tests.TypedReviewContractTests.entry(HIGH_SAFETY_IMPLEMENTER[0])
        self.assertTrue(_has_terminal_review_contract(entry))


class TriggerReviewGateTests(unittest.TestCase):
    """``bin/send-task.sh`` derives review from the packet, not role safety."""

    def dispatch(
        self,
        *,
        specialist: str,
        to_model: str,
        source_namespace: str,
        write_scope: str,
        review_triggers: str = "[]",
        mandatory_review: str = "false",
        review_model: str = "none",
        reviews: str = "none",
        vault: Path | None = None,
    ) -> subprocess.CompletedProcess:
        directory = Path(tempfile.mkdtemp(prefix="reviewer-recursion-"))
        self.addCleanup(shutil.rmtree, directory, ignore_errors=True)
        task_file = directory / "task.md"
        task_file.write_text(
            packet(
                task_id="TASK-2026-07-26-0100-revrec",
                specialist=specialist,
                to_model=to_model,
                source_namespace=source_namespace,
                write_scope=write_scope,
                review_triggers=review_triggers,
                mandatory_review=mandatory_review,
                review_model=review_model,
                reviews=reviews,
            ),
            encoding="utf-8",
        )
        # Keep the fixture's v2 convention for both the plain tempdir and the
        # real checkout (which CI detaches). Dry-run review admission never
        # provisions or integrates this branch; its derivation is not the subject.
        env = {
            **os.environ,
            "VAULT_ROOT": str(vault or REPO),
            "SKIP_NUDGE": "1",
            "SQUAD_BASE_BRANCH": "v2",
        }
        completed = subprocess.run(
            [str(SEND_TASK), str(task_file), "--dry-run"],
            env=env,
            capture_output=True,
            text=True,
            timeout=180,
        )
        return skip_if_trusted_lane_executable_missing(completed)

    def output(self, completed: subprocess.CompletedProcess) -> str:
        return completed.stdout + completed.stderr

    # ---- no-trigger controls across role safety levels ---------------------
    def test_read_only_verdict_roles_dispatch_without_mandatory_review(self) -> None:
        for specialist, (lane, namespace) in gated_verdict_roles():
            with self.subTest(specialist=specialist):
                completed = self.dispatch(
                    specialist=specialist,
                    to_model=lane,
                    source_namespace=namespace,
                    write_scope="[]",
                    reviews=REVIEW_TARGET,
                )
                output = self.output(completed)
                self.assertEqual(completed.returncode, DRY_RUN_ADMITTED, msg=output)
                self.assertNotIn(REMOVED_SAFETY_GATE, output)
                self.assertNotIn("read-only review packet", output)
                self.assertIn("[DRY RUN] write_scope=[]", output)

    def test_medium_safety_verdict_roles_dispatch_without_mandatory_review(self) -> None:
        """Medium roles follow the same empty-trigger contract as high roles."""
        for specialist in sorted(MEDIUM_SAFETY_VERDICT_ROLES):
            lane, namespace = VERDICT_ROLES[specialist]
            with self.subTest(specialist=specialist):
                completed = self.dispatch(
                    specialist=specialist,
                    to_model=lane,
                    source_namespace=namespace,
                    write_scope="[]",
                    reviews=REVIEW_TARGET,
                )
                output = self.output(completed)
                self.assertEqual(completed.returncode, DRY_RUN_ADMITTED, msg=output)
                self.assertNotIn(REMOVED_SAFETY_GATE, output)
                self.assertNotIn("read-only review packet", output)
                self.assertIn("[DRY RUN] write_scope=[]", output)

    def test_high_safety_implementation_without_a_reviewer_is_refused(self) -> None:
        specialist, lane, namespace = HIGH_SAFETY_IMPLEMENTER
        for scope in ("[_state/reviewer-recursion/out.md]", "[]"):
            with self.subTest(write_scope=scope):
                completed = self.dispatch(
                    specialist=specialist, to_model=lane, source_namespace=namespace,
                    write_scope=scope,
                )
                output = self.output(completed)
                self.assertEqual(completed.returncode, DIE, msg=output)
                self.assertIn("a second opinion is required for security work", output)

    def test_cross_family_review_on_claude_does_not_recurse(self) -> None:
        completed = self.dispatch(
            specialist="light", to_model="claude", source_namespace="shared",
            write_scope="[]", reviews=REVIEW_TARGET,
        )
        self.assertEqual(completed.returncode, DRY_RUN_ADMITTED, msg=self.output(completed))
        self.assertIn("[DRY RUN] write_scope=[]", self.output(completed))

    def test_verdict_role_with_a_write_scope_does_not_infer_review(self) -> None:
        for specialist in sorted(LOW_SAFETY_VERDICT_ROLES | MEDIUM_SAFETY_VERDICT_ROLES):
            lane, namespace = VERDICT_ROLES[specialist]
            with self.subTest(specialist=specialist):
                completed = self.dispatch(
                    specialist=specialist,
                    to_model=lane,
                    source_namespace=namespace,
                    write_scope="[_state/reviewer-recursion/out.md]",
                )
                output = self.output(completed)
                self.assertEqual(completed.returncode, DRY_RUN_ADMITTED, msg=output)
                self.assertNotIn(REMOVED_SAFETY_GATE, output)
                self.assertNotIn("read-only review packet", output)

    def test_adversarial_trigger_fires_and_keeps_cross_family_review(self) -> None:
        specialist, lane, namespace = HIGH_SAFETY_IMPLEMENTER
        completed = self.dispatch(
            specialist=specialist,
            to_model=lane,
            source_namespace=namespace,
            write_scope="[]",
            review_triggers="[adversarial_claim]",
            mandatory_review="true",
            review_model="claude",
        )
        output = self.output(completed)
        self.assertEqual(completed.returncode, DRY_RUN_ADMITTED, msg=output)
        self.assertIn("cross-family review required by", output)
        self.assertIn("adversarial_claim", output)

    def test_adversarial_trigger_rejects_same_family_reviewer(self) -> None:
        specialist, lane, namespace = HIGH_SAFETY_IMPLEMENTER
        completed = self.dispatch(
            specialist=specialist,
            to_model=lane,
            source_namespace=namespace,
            write_scope="[]",
            review_triggers="[adversarial_claim]",
            mandatory_review="true",
            review_model=lane,
        )
        output = self.output(completed)
        self.assertEqual(completed.returncode, DIE, msg=output)
        self.assertIn("review_model to differ from to_model", output)

    def test_unreadable_verdict_set_does_not_recreate_a_safety_default(self) -> None:
        """A missing reconciler module cannot turn role safety into review policy.

        Dispatch no longer imports the reconciler merely to decide whether a
        high-safety role gets a review. Removing that module from a fixture
        therefore cannot resurrect the retired specialist-wide default.
        """
        root = Path(tempfile.mkdtemp(prefix="reviewer-recursion-vault-"))
        self.addCleanup(shutil.rmtree, root, ignore_errors=True)
        vault = root / "vault"
        vault.mkdir()
        for name in ("shared", "bin", "plugins"):
            source = REPO / name
            if source.exists():
                (vault / name).symlink_to(source)
        shutil.copytree(REPO / "model-lanes", vault / "model-lanes", symlinks=True)
        # Give the test its own writable mailbox directory.
        shutil.copytree(REPO / "departments", vault / "departments", symlinks=True)
        (vault / "_state").mkdir()
        # Link each scripts/python entry individually so exactly one module can
        # be absent while every other validator send-task.sh calls still works.
        (vault / "scripts").mkdir()
        for entry in (REPO / "scripts").iterdir():
            if entry.name != "python":
                (vault / "scripts" / entry.name).symlink_to(entry)
        (vault / "scripts" / "python").mkdir()
        for entry in (REPO / "scripts" / "python").iterdir():
            if entry.name != "registry_reconciler.py":
                (vault / "scripts" / "python" / entry.name).symlink_to(entry)

        completed = self.dispatch(
            specialist="security",
            to_model="gpt-codex",
            source_namespace="shared",
            write_scope="[]",
            reviews=REVIEW_TARGET,
            vault=vault,
        )
        output = self.output(completed)
        self.assertEqual(completed.returncode, DRY_RUN_ADMITTED, msg=output)
        self.assertNotIn(REMOVED_SAFETY_GATE, output)


if __name__ == "__main__":
    unittest.main()
