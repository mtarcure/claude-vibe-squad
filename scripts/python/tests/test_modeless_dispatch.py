#!/usr/bin/env python3
"""Only modeless transport is admitted for new work.

A missing packet mode becomes the explicit transport token before admission.
Reject stale modes and capability grants, restrict all memory writes and bind
the extended launch budget to the security work type.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
import textwrap
import unittest
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path


ROOT = Path(__file__).resolve().parents[3]
PYTHON_SCRIPTS = ROOT / "scripts" / "python"
CHRONO_VAULT = ROOT / "plugins" / "chrono-vault"
for entry in (str(PYTHON_SCRIPTS), str(CHRONO_VAULT)):
    if entry not in sys.path:
        sys.path.insert(0, entry)

import clearance  # noqa: E402
from verification_contract import (  # noqa: E402
    ARCHIVED_CONTRACT_MODES,
    MODELESS_MODE,
    SUPPORTED_MODES,
    SUPPORTED_TYPED_MODES,
    ContractError,
    derive_verification_contract,
    validate_verification_contract,
    verification_contract_sha256,
)


def _admission(
    *,
    mode: object,
    result_type: str = "normal",
    to_model: str = "claude",
    capability: object = None,
) -> dict[str, object]:
    """A minimal, ordinary-internal-work admission (no capability card, no gates)."""
    admission: dict[str, object] = {
        "task_id": "TASK-TEST-MODELESS",
        "run_id": "MDL-TEST-001",
        "mode": mode,
        "result_type": result_type,
        "to_model": to_model,
        "dispatch_kind": "single",
    }
    if capability is not None:
        admission["capability"] = capability
    return admission


class ModelessContractTests(unittest.TestCase):
    def test_modeless_is_the_only_supported_mode(self) -> None:
        self.assertEqual(SUPPORTED_MODES, {"modeless"})
        self.assertFalse(SUPPORTED_TYPED_MODES)
        self.assertEqual(MODELESS_MODE, "modeless")
        self.assertEqual(len(ARCHIVED_CONTRACT_MODES), 2)
        for mode in ARCHIVED_CONTRACT_MODES:
            with self.subTest(mode=mode), self.assertRaisesRegex(ContractError, "unsupported mode"):
                derive_verification_contract(_admission(mode=mode))

    def test_modeless_requires_verification_without_scope_authority(self) -> None:
        contract = derive_verification_contract(_admission(mode="modeless"))
        self.assertEqual(contract["mode"], "modeless")
        self.assertEqual(
            contract["required_verification_kinds"],
            ["project_tests", "recipient_contract"],
        )
        self.assertEqual(
            contract["memory_policy"], {"recall": "required", "record": "required"}
        )
        self.assertIsNone(contract["bounty_policy"])
        # And it round-trips through the validator unchanged.
        self.assertEqual(validate_verification_contract(contract), contract)

    def test_modeless_denies_dry_run_as_a_result_type(self) -> None:
        with self.assertRaisesRegex(ContractError, "modeless result_type"):
            derive_verification_contract(_admission(mode="modeless", result_type="dry_run"))
        contract = derive_verification_contract(_admission(mode="modeless"))
        self.assertEqual(contract["result_type"], "normal")

    def test_modeless_accepts_normal_and_typed_review_results(self) -> None:
        for result_type in ("normal", "review", "verification"):
            with self.subTest(result_type=result_type):
                # review/verification need typed-review evidence; deriving with a
                # bare admission raises a DIFFERENT error than the mode gate, so
                # the mode itself is what we assert is accepted here.
                admission = _admission(mode="modeless", result_type=result_type)
                try:
                    derive_verification_contract(admission)
                except ContractError as exc:
                    self.assertNotIn("result_type must be", str(exc))

    def test_modeless_may_not_carry_a_capability_card(self) -> None:
        card = {"id": "fixture/example", "card_sha256": "a" * 64, "derived_state": "live"}
        with self.assertRaisesRegex(ContractError, "modeless dispatch cannot carry"):
            derive_verification_contract(_admission(mode="modeless", capability=card))
        contract = derive_verification_contract(_admission(mode="modeless"))
        self.assertIsNone(contract["capability"]["id"])

    def test_modeless_contract_carries_no_gates_by_default(self) -> None:
        contract = derive_verification_contract(_admission(mode="modeless"))
        self.assertEqual(contract["expected_gates"], [])

    def test_unhashable_modes_raise_the_domain_error(self) -> None:
        for bad in ([], {}):
            with self.subTest(bad=bad):
                with self.assertRaisesRegex(ContractError, "unsupported mode"):
                    derive_verification_contract(_admission(mode=bad))


class ModelessClearanceTests(unittest.TestCase):
    """Even an explicitly lower sensitivity must leave each allowed write restricted."""

    def setUp(self) -> None:
        self._saved = os.environ.get(clearance.CONTEXT_ENV)

    def tearDown(self) -> None:
        if self._saved is None:
            os.environ.pop(clearance.CONTEXT_ENV, None)
        else:
            os.environ[clearance.CONTEXT_ENV] = self._saved

    @contextmanager
    def _engagement(self, *, mode: str, aperture: str):
        start = (
            datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
        )
        context = {
            "schema": clearance.CONTEXT_SCHEMA,
            "task_id": "TASK-2026-08-28-2210-u3",
            "attempt_id": "d-" + "0" * 32,
            "generation": 1,
            "mode": mode,
            "aperture": aperture,
            # `focused` is the one aperture that requires an exact focus target;
            # every other aperture requires focus to be absent.
            "focus": "shared/protocol.md" if aperture == "focused" else None,
            "engagement_start": start,
        }
        os.environ[clearance.CONTEXT_ENV] = json.dumps(context)
        try:
            yield
        finally:
            os.environ.pop(clearance.CONTEXT_ENV, None)

    def _record_sensitivity(self, *, mode: str, aperture: str) -> object:
        with self._engagement(mode=mode, aperture=aperture):
            result = clearance.apply_record_policy("learning", {"title": "t", "body": "b"})
        return result.get("sensitivity")

    def _record_allowing_apertures(self) -> list[str]:
        policies = clearance.memory_policies()
        return [name for name, row in policies.items() if row["record"] == "allow"]

    def test_modeless_memory_write_floor_is_restricted_for_every_writable_aperture(self) -> None:
        policies = clearance.memory_policies()
        writable = self._record_allowing_apertures()
        self.assertCountEqual(writable, ("rich", "default", "focused", "cold", "pool_blind"))
        for aperture in writable:
            with self.subTest(aperture=aperture):
                self.assertEqual(policies[aperture]["write_floor"], clearance.RESTRICTED)
                self.assertEqual(self._record_sensitivity(mode="modeless", aperture=aperture),
                                 clearance.RESTRICTED)
        with self.assertRaises(clearance.ClearanceError):
            self._record_sensitivity(mode="modeless", aperture="none")

    def test_an_explicit_sensitivity_cannot_lower_the_write_floor(self) -> None:
        for aperture in self._record_allowing_apertures():
            with self.subTest(aperture=aperture), self._engagement(mode="modeless", aperture=aperture):
                result = clearance.apply_record_policy("learning", {"sensitivity": clearance.INTERNAL})
                self.assertEqual(result["sensitivity"], clearance.RESTRICTED)
                self.assertEqual(result["status"], "candidate")

    def test_dropped_or_unknown_mode_fails_closed_at_the_memory_boundary(self) -> None:
        for bad in (None, "", "modeless ", "ambient", "none", "MODELESS", *ARCHIVED_CONTRACT_MODES):
            with self.subTest(bad=bad):
                context = {
                    "schema": clearance.CONTEXT_SCHEMA,
                    "task_id": "TASK-2026-08-28-2210-u3",
                    "attempt_id": "d-" + "0" * 32,
                    "generation": 1,
                    "mode": bad,
                    "aperture": "cold",
                    "focus": None,
                    "engagement_start": datetime.now(timezone.utc)
                    .isoformat()
                    .replace("+00:00", "Z"),
                }
                with self.assertRaises(clearance.ClearanceError):
                    clearance.validate_memory_context(context)

    def test_modeless_is_admitted_when_the_token_is_affirmative(self) -> None:
        # The mirror of the test above: the exact `modeless` token IS accepted,
        # so the fail-closed rejection above is about the value, not a blanket ban.
        context = {
            "schema": clearance.CONTEXT_SCHEMA,
            "task_id": "TASK-2026-08-28-2210-u3",
            "attempt_id": "d-" + "0" * 32,
            "generation": 1,
            "mode": "modeless",
            "aperture": "cold",
            "focus": None,
            "engagement_start": datetime.now(timezone.utc)
            .isoformat()
            .replace("+00:00", "Z"),
        }
        self.assertEqual(
            clearance.validate_memory_context(context)["mode"], "modeless"
        )

    def test_unhashable_modes_raise_the_clearance_domain_error(self) -> None:
        for bad in ([], {}):
            with self.subTest(bad=bad):
                context = {
                    "schema": clearance.CONTEXT_SCHEMA,
                    "task_id": "TASK-2026-08-28-2210-u3",
                    "attempt_id": "d-" + "0" * 32,
                    "generation": 1,
                    "mode": bad,
                    "aperture": "cold",
                    "focus": None,
                    "engagement_start": datetime.now(timezone.utc)
                    .isoformat()
                    .replace("+00:00", "Z"),
                }
                with self.assertRaisesRegex(
                    clearance.ClearanceError,
                    "unsupported memory engagement mode",
                ):
                    clearance.validate_memory_context(context)


class ModelessEntryPointTests(unittest.TestCase):
    def test_protocol_explains_work_type_and_transport(self) -> None:
        protocol = self._one_line("shared/protocol.md")
        self.assertIn("Choose one work type in `specialist` and omit `mode`.", protocol)
        self.assertIn("The dispatcher writes the `modeless` transport value", protocol)

    # Every guide that tells Chrono or a contributor how to call the wrapper.
    WRAPPER_GUIDES = (
        "chrono/CLAUDE.md",
        "shared/protocol.md",
        "README.md",
        ".claude/skills/dispatch-packet-authoring/SKILL.md",
    )

    def _one_line(self, relative: str) -> str:
        """The guide with its line breaks removed, so a wrapped sentence still matches."""

        if not (ROOT / relative).exists():
            self.skipTest(f"{relative} is not in the public copy")
        return " ".join((ROOT / relative).read_text(encoding="utf-8").split())

    def test_no_guide_says_the_wrapper_refuses_an_omitted_mode(self) -> None:
        stale = re.compile(
            r"REFUSES an omitted|rejects (?:an )?omi(?:ssion|tted)|rejects either omission"
            r"|required-mode guard|required packet mode|operator-approved-(?:mode|state)>"
            r"|(?:requires?|requires an explicit)(?: operator-approved)? `(?:--mode|mode)"
            r"|explicit operator-approved mode|approved mode explicitly"
            r"|passe?d? (?:`--mode modeless` )?explicitly|never supplies a default"
            r"|will not infer it|cannot express field absence",
            re.IGNORECASE,
        )
        for relative in self.WRAPPER_GUIDES:
            with self.subTest(guide=relative):
                self.assertEqual(stale.findall(self._one_line(relative)), [])

    def test_no_guide_asks_the_owner_to_approve_a_mode_for_everyday_work(self) -> None:
        stale = re.compile(
            r"Name the mode to the operator and get approval before dispatching"
            r"|Default is not automatic|always names the mode and asks"
            r"|Approving the work is not approving the mode"
            r"|approval of the work does not approve",
            re.IGNORECASE,
        )
        for relative in self.WRAPPER_GUIDES:
            with self.subTest(guide=relative):
                self.assertEqual(stale.findall(self._one_line(relative)), [])

    def test_chrono_is_told_there_is_no_mode_to_choose(self) -> None:
        prompt = self._one_line("chrono/CLAUDE.md")
        self.assertIn("No modes. For a bug hunt on someone else's program", prompt)
        self.assertNotIn("--mode", prompt)

    def test_only_security_work_gets_the_long_stop(self) -> None:
        from dispatch_context_builder import timeout_budget_for_mode

        for mode in ("modeless", *ARCHIVED_CONTRACT_MODES):
            with self.subTest(mode=mode):
                self.assertEqual(timeout_budget_for_mode(mode, "security"), 7200)
                for work_type in ("light", "build", "media", "security-other", ""):
                    self.assertEqual(timeout_budget_for_mode(mode, work_type), 5400)

    def test_the_prompt_writes_down_no_count_of_specialists(self) -> None:
        # The table changes, and a number in the text goes stale: it said 22 of 71.
        self.assertNotRegex(self._one_line("chrono/CLAUDE.md"), r"\d+ of \d+ in `|\ball \d+ have")

    def _prepared_packet(self, task_id: str, run_id: str) -> str:
        return f"""---
id: {task_id}
run_id: {run_id}
to_model: gpt-codex
specialist: build
risk: []
source_namespace: shared
compatibility_namespace: coding
write_scope: []
parallel_safe: false
direct_lane_work_allowed: false
mandatory_review: false
review_model: none
review_triggers: []
reviews: none
return_artifact: departments/coding/outbox/{task_id}-response.md
---

Exercise the prepared-packet modeless path.
"""

    def test_prepared_packet_without_mode_dry_runs_as_modeless_with_contract(
        self,
    ) -> None:
        task_id = "TASK-2026-08-29-0011-modeless-dry-run"
        run_id = "MODELLESS-DISPATCH-TEST"
        with tempfile.TemporaryDirectory(prefix="modeless-dispatch-") as directory:
            from scripts.python.tests.dispatch_checkout import install_dispatch_assets

            root = Path(directory)
            install_dispatch_assets(root)
            packet = root / "packet.md"
            packet.write_text(
                self._prepared_packet(task_id, run_id), encoding="utf-8"
            )
            environment = {
                **os.environ,
                "VAULT_ROOT": str(root),
                "SQUAD_BASE_BRANCH": "v2",
                "PYTHONDONTWRITEBYTECODE": "1",
            }
            environment.pop("SQUAD_DISPATCH_MODE", None)

            result = subprocess.run(
                ["bash", str(ROOT / "bin/send-task.sh"), str(packet), "--dry-run"],
                cwd=ROOT,
                env=environment,
                capture_output=True,
                text=True,
                check=False,
                timeout=20,
            )

            self.assertEqual(result.returncode, 2, result.stderr)
            emitted = re.search(
                r"Verification contract: version=verification-contract/v1 "
                r"sha256=([0-9a-f]{64})",
                result.stdout,
            )
            self.assertIsNotNone(emitted, result.stdout + result.stderr)
            expected = derive_verification_contract(
                {
                    "task_id": task_id,
                    "run_id": run_id,
                    "mode": "modeless",
                    "result_type": "normal",
                    "to_model": "gpt-codex",
                    "dispatch_kind": "single",
                    "capability": None,
                    "runtime_map_gates": [],
                    "review_required": False,
                }
            )
            self.assertEqual(
                emitted.group(1), verification_contract_sha256(expected)
            )
            self.assertFalse(
                (root / f"departments/coding/inbox/{task_id}.md").exists()
            )

    def test_generating_wrapper_defaults_to_modeless_and_accepts_it_explicitly(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory(prefix="modeless-wrapper-") as directory:
            root = Path(directory)
            tools = root / "tools"
            tools.mkdir(parents=True)
            (root / "shared").mkdir()
            (root / "bin").mkdir()
            body = root / "body.md"
            body.write_text("Exercise the generating wrapper.\n", encoding="utf-8")
            packet_capture = root / "packet-capture.md"
            (root / "shared/lead-windows.sh").write_text(
                "COMPATIBILITY_NAMESPACES=(coding security content sysmgmt research)\n"
                "MODEL_LANES=(gpt-codex claude gemini grok)\n"
                'is_compatibility_namespace() { [[ "$1" == coding ]]; }\n',
                encoding="utf-8",
            )
            runtime_fields = ["light", "shared", "judgment", "medium"]
            runtime_fields.extend(
                ["x", "x", "claude", "x", "x", "x", "x", "x", "x", "gpt-codex"]
            )
            (root / "shared/specialist-runtime-map.tsv").write_text(
                "\t".join(runtime_fields) + "\n", encoding="utf-8"
            )
            hardened = root / "bin/send-task.sh"
            hardened.write_text(
                "#!/bin/bash\n"
                'cp "$1" "$PACKET_CAPTURE"\n',
                encoding="utf-8",
            )
            hardened.chmod(0o755)
            uuidgen = tools / "uuidgen"
            uuidgen.write_text(
                "#!/bin/sh\nprintf '12345678-1234-1234-1234-123456789abc\\n'\n",
                encoding="utf-8",
            )
            uuidgen.chmod(0o755)
            environment = {
                **os.environ,
                "PACKET_CAPTURE": str(packet_capture),
                "PATH": f"{tools}:/usr/bin:/bin",
                "REVIEWS": "none",
                "VAULT_ROOT": str(root),
            }
            command = [
                "bash",
                str(ROOT / "scripts/send-task.sh"),
                "coding",
                str(body),
                "light",
                "claude",
            ]

            omitted = subprocess.run(
                command,
                env=environment,
                capture_output=True,
                text=True,
                check=False,
                timeout=10,
            )
            self.assertEqual(omitted.returncode, 0, omitted.stdout + omitted.stderr)
            self.assertIn(
                "mode: modeless\n", packet_capture.read_text(encoding="utf-8")
            )
            packet_capture.unlink()

            explicit = subprocess.run(
                [*command, "--mode", "modeless"],
                env=environment,
                capture_output=True,
                text=True,
                check=False,
                timeout=10,
            )
            self.assertEqual(explicit.returncode, 0, explicit.stderr)
            self.assertIn(
                "mode: modeless\n", packet_capture.read_text(encoding="utf-8")
            )


class ModelessPreflightAdmissionTests(unittest.TestCase):
    """dispatch_preflight.py: the real-dispatch admission gate agrees with --dry-run.

    bin/send-task.sh runs this preflight BINARY on the prepared packet at host
    admission (`python3 scripts/python/dispatch_preflight.py --repo-root ... --packet ...`).
    The prepared-packet dispatcher already translates an omitted `mode` to
    `modeless`, and the --dry-run path (returning before admission) derives the
    modeless contract -- but --dry-run never reaches this binary. So a packet
    that OMITS `mode` must be ADMITTED here too, or it passes --dry-run and dies
    only on the live attempt (workboard DISP-01). These tests drive the real
    binary against the real repo, exactly as the board does.

    The negative controls are the load-bearing half: an explicitly empty `mode:`
    or an unknown token must STILL be refused. The translation is key-presence,
    not a value default -- the same boundary bin/send-task.sh reads verbatim when
    the field is PRESENT, which also guards deletion authorization.
    """

    SPECIALIST = "light"
    NAMESPACE = "shared"
    TO_MODEL = "gemini"
    TASK_ID = "TASK-2026-08-29-0145-preflight-modeless"
    RUN_ID = "MODELESS-PREFLIGHT-TEST"

    def _packet(self, mode_line: object) -> str:
        artifact = f"departments/coding/outbox/{self.TASK_ID}-response.md"
        contract = derive_verification_contract(
            {
                "task_id": self.TASK_ID,
                "run_id": self.RUN_ID,
                "mode": "modeless",
                "result_type": "normal",
                "to_model": self.TO_MODEL,
                "dispatch_kind": "single",
                "capability": None,
                "runtime_map_gates": [],
                "review_required": False,
            }
        )
        contract_json = json.dumps(contract, separators=(",", ":"), ensure_ascii=False)
        contract_sha = verification_contract_sha256(contract)
        lines = [
            "---",
            f"id: {self.TASK_ID}",
            f"run_id: {self.RUN_ID}",
            f"to_model: {self.TO_MODEL}",
            f"specialist: {self.SPECIALIST}",
            f"source_namespace: {self.NAMESPACE}",
        ]
        # `None` models a packet with NO `mode` line at all (true absence); a
        # string models an explicit `mode:` row (present key, possibly empty).
        if mode_line is not None:
            lines.append(mode_line)
        lines += [
            "mandatory_review: false",
            "review_model: none",
            "review_triggers: []",
            "parallel_safe: true",
            f"return_artifact: {artifact}",
            f'write_scope: ["{artifact}"]',
            f"verification_contract: {contract_json}",
            f"verification_contract_sha256: {contract_sha}",
            "---",
            "",
            "Exercise the real-dispatch preflight modeless admission path.",
            "",
        ]
        return "\n".join(lines)

    def _preflight(self, mode_line: object) -> tuple[int, dict[str, object]]:
        with tempfile.TemporaryDirectory(prefix="modeless-preflight-") as directory:
            packet = Path(directory) / "packet.md"
            packet.write_text(self._packet(mode_line), encoding="utf-8")
            result = subprocess.run(
                [
                    "python3",
                    str(ROOT / "scripts/python/dispatch_preflight.py"),
                    "--repo-root",
                    str(ROOT),
                    "--packet",
                    str(packet),
                ],
                cwd=ROOT,
                capture_output=True,
                text=True,
                check=False,
                timeout=30,
            )
        self.assertTrue(result.stdout, result.stderr)
        return result.returncode, json.loads(result.stdout)

    def test_absent_mode_is_admitted_as_modeless(self) -> None:
        # The DISP-01 fix. A truly-absent mode is translated to modeless and the
        # packet is ADMITTED -- the same modeless the --dry-run path derives.
        code, verdict = self._preflight(None)
        self.assertEqual(verdict["decision"], "allow", verdict)
        self.assertEqual(code, 0, verdict)
        self.assertEqual(verdict["refusals"], [])

    def test_empty_mode_is_still_refused(self) -> None:
        # Negative control: an explicitly empty `mode:` is a PRESENT key with an
        # empty value, not absence, so it stays on the fail-closed path.
        code, verdict = self._preflight("mode:")
        self.assertEqual(verdict["decision"], "deny", verdict)
        self.assertEqual(code, 3, verdict)
        self.assertIn(
            "missing required frontmatter field(s): mode",
            verdict["refusals"][0]["message"],
        )

    def test_unknown_and_retired_modes_are_refused_with_migration_help(self) -> None:
        for mode in ("invalid", *ARCHIVED_CONTRACT_MODES):
            with self.subTest(mode=mode):
                code, verdict = self._preflight(f"mode: {mode}")
                self.assertEqual(verdict["decision"], "deny", verdict)
                self.assertEqual(code, 3, verdict)
                self.assertIn("light, build, media or security and omit mode", verdict["refusals"][0]["message"])

    def test_explicit_modeless_is_admitted(self) -> None:
        # The mirror of the absent case: the token spelled out is admitted too,
        # so absent-mode acceptance is the modeless path, not a blanket relaxation.
        code, verdict = self._preflight("mode: modeless")
        self.assertEqual(verdict["decision"], "allow", verdict)
        self.assertEqual(code, 0, verdict)


class ModelessSupervisorBudgetTests(unittest.TestCase):
    """Only security work gets the extended launch budget."""

    def _budget_block(self) -> str:
        source = (ROOT / "bin" / "board-supervisor.sh").read_text(encoding="utf-8")
        anchor = 'authority["budgets"]'
        start = source.index(anchor)
        end = source.index("authenticated launch budget is invalid", start)
        return "\n".join(
            line
            for line in source[start:end].splitlines()
            if not line.strip().startswith("#")
        )

    def _accepts(self, mode: str, specialist: str, seconds: int) -> bool:
        """Run the supervisor's own budget check, cut out of its launch script."""

        source = (ROOT / "bin" / "board-supervisor.sh").read_text(encoding="utf-8")
        start = source.index('    budgets = authority["budgets"]\n')
        end = source.index('    launch_timeout = float(budgets["timeout_seconds"])', start)

        class Denied(Exception):
            pass

        def deny(reason: str) -> None:
            raise Denied(reason)

        scope = {
            "authority": {"mode_profile": mode, "budgets": {"timeout_seconds": seconds}},
            "specialist": specialist, "lane": "codex", "deny": deny,
        }
        try:
            exec(textwrap.dedent(source[start:end]), scope)  # noqa: S102 - our own tracked code
        except Denied:
            return False
        return True

    def test_the_longer_stop_is_accepted_only_for_security(self) -> None:
        for mode in ("modeless", *ARCHIVED_CONTRACT_MODES):
            for specialist in ("light", "build", "media", "security", "security-other"):
                with self.subTest(mode=mode, specialist=specialist):
                    self.assertTrue(self._accepts(mode, specialist, 5400))
                    self.assertIs(self._accepts(mode, specialist, 5401), specialist == "security")
                    self.assertIs(self._accepts(mode, specialist, 7200), specialist == "security")
                    self.assertFalse(self._accepts(mode, specialist, 7201))

    def test_extended_budget_uses_the_exact_work_type(self) -> None:
        block = self._budget_block()
        self.assertIn('specialist == "security"', block)
        self.assertNotIn('mode_profile', block)
        self.assertIn("5400", block)
        self.assertIn("7200", block)


if __name__ == "__main__":
    unittest.main()
