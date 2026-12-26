from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


sys.path.insert(0, str(Path(__file__).resolve().parent))
from dispatch_checkout import normal_checkout_root  # noqa: E402
from ci_host_independence import (  # noqa: E402
    hermetic_lane_cli_environment,
)

# See dispatch_checkout: send-task.sh refuses to dispatch from a linked
# worktree, and that refusal runs before the guards this suite tests -- so
# without this the result depends on checkout shape, not on behaviour.
# The helper returns the root unchanged in a main checkout.
REPO_ROOT = normal_checkout_root(Path(__file__).resolve().parents[3])
SEND_TASK = REPO_ROOT / "bin/send-task.sh"
TOOLKIT = REPO_ROOT / "shared/dispatch-toolkit.sh"
HAS_REGISTRY = (REPO_ROOT / "shared/registries/skill-tool-registry.tsv").is_file()


class DispatchCapabilityRegistryTests(unittest.TestCase):
    def setUp(self) -> None:
        # This suite tests capability-registry decisions through --dry-run; it
        # never launches either lane CLI.  Give every sibling the same admitted
        # executable fixture instead of depending on the host's installations.
        self.dispatch_environment = hermetic_lane_cli_environment(
            self,
            ("codex", "gemini"),
        )

    def _dry_run(
        self,
        body: str,
        *,
        to_model: str = "gpt-codex",
        specialist: str = "build",

        capability: str | None = None,
        acknowledgement: str | None = None,
        include_run_id: bool = True,
    ) -> subprocess.CompletedProcess[str]:
        optional = ""
        if include_run_id:
            optional += "run_id: RUN-DISPATCH-REGISTRY-TEST\n"
        if capability is not None:
            optional += f"capability: {capability}\n"
        if acknowledgement is not None:
            optional += f"capability_degradation_ack: {acknowledgement}\n"
        packet = f"""---
id: TASK-2026-07-17-9999-dispatch-registry-test
to_model: {to_model}
specialist: {specialist}
source_namespace: shared
compatibility_namespace: coding
risk: []
write_scope: [_state/test-dispatch.md]
evidence_outputs: [_state/test-dispatch.md]
parallel_safe: false
direct_lane_work_allowed: false
mandatory_review: false
review_model: none
reviews: none
return_artifact: _state/test-dispatch.md
{optional}---

{body}
"""
        with tempfile.NamedTemporaryFile(
            mode="w", suffix=".md", encoding="utf-8", delete=False
        ) as handle:
            handle.write(packet)
            path = Path(handle.name)
        self.addCleanup(path.unlink, missing_ok=True)
        env = dict(self.dispatch_environment)
        env["VAULT_ROOT"] = str(REPO_ROOT)
        # These real-checkout dry runs stop before branch provisioning. Name
        # main explicitly so detached CI HEAD still reaches capability admission.
        env["SQUAD_BASE_BRANCH"] = "main"
        return subprocess.run(
            [str(SEND_TASK), str(path), "--dry-run"],
            cwd=REPO_ROOT,
            env=env,
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            check=False,
        )

    def test_admitted_dry_run_matrix_uses_registry_state(self) -> None:
        allowed = {
            "existing-valid": "Perform a repository-only review.",
            "brave-legacy-alias": "Use brave_search within the declared budget.",
            "apify-legacy-alias": "Use apify_search after target authorization.",
            "serper-canonical": "Use `Serper` within the credit ceiling.",
        }

        if not HAS_REGISTRY:
            for label in ("brave-legacy-alias", "apify-legacy-alias"):
                with self.subTest(label=label):
                    denied = self._dry_run(allowed.pop(label))
                    self.assertEqual(denied.returncode, 1, denied.stderr)
                    self.assertIn("tool-registry-unavailable", denied.stderr)
        for label, body in allowed.items():
            with self.subTest(label=label):
                result = self._dry_run(body)
                self.assertEqual(result.returncode, 2, result.stderr)
                self.assertIn("[DRY RUN]", result.stdout)

    @unittest.skipUnless(HAS_REGISTRY, "checks the private registry states")
    def test_blocked_dry_run_matrix_uses_registry_state(self) -> None:
        blocked = {
            "registry-no": "Use `DigitalOcean API` for the deployment.",
            "registry-needs-research": "Use `Nano Banana` for image generation.",
            "codex-apply-unproven": "Use `codex apply` to apply the generated diff.",
        }

        for label, body in blocked.items():
            with self.subTest(label=label):
                result = self._dry_run(body)
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertIn("registry-state:", result.stderr)

    @unittest.skipUnless(HAS_REGISTRY, "checks the private registry lane and state")
    def test_cross_lane_yes_warns_but_no_state_still_gates(self) -> None:
        yes_result = self._dry_run(
            "Use `Brave Search` only if the handoff requires it.",
            to_model="gemini",
            specialist="light",
        )
        no_result = self._dry_run(
            "Use `DigitalOcean API` for the research task.",
            to_model="gemini",
            specialist="light",
        )

        self.assertEqual(yes_result.returncode, 2, yes_result.stderr)
        self.assertIn("tool-lane-mismatch:Brave Search", yes_result.stderr)
        self.assertEqual(no_result.returncode, 1, no_result.stderr)
        self.assertIn("registry-state:no", no_result.stderr)

    def test_explicit_none_admits_without_card_authority(self) -> None:
        result = self._dry_run("Work without a card.", capability="none")
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("launch preflight PASSED", result.stdout)
        self.assertNotIn("Capability snapshot:", result.stdout)

    def test_capability_dispatch_refusal_dry_run_matrix(self) -> None:
        # An acknowledgment or a well-formed pointer must not enable a
        # second source of tool authority on a new work-type packet.
        for pointer, acknowledgement in (
            ("application", None),
            ("restricted", "needs_tool"),
            ("restricted", None),
            ("../sample", None),
            ("does-not-exist", None),
            ("invalid/sample", None),
        ):
            with self.subTest(pointer=pointer, acknowledgement=acknowledgement):
                result = self._dry_run("Reject card authority.", capability=pointer,
                                       acknowledgement=acknowledgement)
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertIn("modeless dispatch cannot carry a capability card", result.stderr)
                self.assertNotIn("[DRY RUN]", result.stdout)

    def test_typed_dry_run_without_run_id_fails_admission(self) -> None:
        result = self._dry_run(
            "Missing typed run identifier.",
            include_run_id=False,
        )

        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("run_id must be a nonempty string", result.stderr)
        self.assertNotIn("[DRY RUN]", result.stdout)

    def test_toolkit_renders_research_status_from_registry(self) -> None:
        # The research add-ons block is now conditionally injected (2026-08-10): it
        # renders on the research namespace (and on any security dispatch), and
        # NOT on an ordinary coding task. Target the research namespace so this still
        # exercises the registry-derived rendering it exists to verify. The gating
        # itself is pinned separately by
        # test_board_dispatch.test_toolkit_gates_security_and_research_doctrine_both_ways.
        result = subprocess.run(
            [str(TOOLKIT), "research", "gpt-codex"],
            cwd=REPO_ROOT,
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            check=False,
        )

        self.assertEqual(result.returncode, 0, result.stderr)
        if not HAS_REGISTRY:
            self.assertIn("private tool registry is not included", result.stdout)
            self.assertNotIn("Registry-derived research add-ons", result.stdout)
            return
        self.assertIn("`Brave Search` (codex · yes · metered)", result.stdout)
        self.assertIn("`Apify` (codex · yes · metered)", result.stdout)
        self.assertIn("`Serper` (codex · yes · metered)", result.stdout)
        self.assertNotIn("planned/unverified", result.stdout)


if __name__ == "__main__":
    unittest.main()
