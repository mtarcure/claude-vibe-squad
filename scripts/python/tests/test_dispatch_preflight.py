from __future__ import annotations

from contextlib import redirect_stderr, redirect_stdout
import csv
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock


ROOT = Path(__file__).resolve().parents[3]
PYTHON_DIR = ROOT / "scripts" / "python"
if str(PYTHON_DIR) not in sys.path:
    sys.path.insert(0, str(PYTHON_DIR))

import dispatch_preflight as preflight  # noqa: E402
from verification_contract import (  # noqa: E402
    author_family_for_lane,
    derive_verification_contract,
)


SAMPLE_BRIEF = "Check local dispatch routing and document the results."


class DispatchPreflightTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.repo = Path(self.temporary.name)
        self._copy_sources()

    def _copy(self, relative: str) -> None:
        source = ROOT / relative
        destination = self.repo / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, destination)

    def _copy_sources(self) -> None:
        for relative in (
            "shared/specialist-runtime-map.tsv",
            "shared/registries/profiles.tsv",
            "shared/specialists/build.md",
            "shared/specialists/media.md",
            "shared/specialists/security.md",
            "shared/specialists/light.md",
            "model-lanes/specialist-lane-capabilities.v1.json",
        ):
            self._copy(relative)
        source = ROOT / "model-lanes/specialist-lane-capabilities.v1.json"
        digest = hashlib.sha256(source.read_bytes()).hexdigest()
        grep = subprocess.run(
            ["git", "grep", "-lz", digest, "--"],
            cwd=ROOT,
            check=False,
            capture_output=True,
        )
        self.coupled_hash_pinners = tuple(
            path.decode()
            for path in grep.stdout.split(b"\0")
            if path and path.decode() != source.relative_to(ROOT).as_posix()
        )
        for relative in self.coupled_hash_pinners:
            self._copy(relative)
        (self.repo / "_state").mkdir(exist_ok=True)
        subprocess.run(
            ["git", "init", "-q"], cwd=self.repo, check=True, stdout=subprocess.DEVNULL
        )
        subprocess.run(
            ["git", "add", "."], cwd=self.repo, check=True, stdout=subprocess.DEVNULL
        )
        subprocess.run(
            [
                "git",
                "-c",
                "user.name=Dispatch Preflight Test",
                "-c",
                "user.email=dispatch-preflight@example.invalid",
                "commit",
                "-qm",
                "baseline",
            ],
            cwd=self.repo,
            check=True,
            stdout=subprocess.DEVNULL,
        )

    def _packet(
        self,
        *,
        specialist: str,
        acknowledgement: bool = False,
        corrupt_contract_hash: bool = False,
        body: str = SAMPLE_BRIEF,
        write_scope: tuple[str, ...] | None = None,
    ) -> Path:
        suffix = specialist
        if acknowledgement:
            suffix += "-ack"
        task_id = f"TASK-2026-08-10-0771-{suffix}"
        contract = derive_verification_contract(
            {
                "task_id": task_id,
                "run_id": "V4-PREFLIGHT-TEST",
                "mode": "modeless",
                "result_type": "normal",
                "to_model": "claude",
                "dispatch_kind": "single",
                "capability": None,
                "expected_gates": [],
            }
        )
        contract_text = json.dumps(contract, sort_keys=True, separators=(",", ":"))
        contract_hash = hashlib.sha256(contract_text.encode("ascii")).hexdigest()
        if corrupt_contract_hash:
            contract_hash = "0" * 64
        ack = (
            f"{preflight.ACK_FIELD}: [{preflight.OWNER_MISMATCH}]\n"
            if acknowledgement
            else ""
        )
        return_artifact = "_state/v4-runtime/orchestration/result.md"
        declared_scope = write_scope or ("_state/v4-runtime/orchestration/",)
        packet = self.repo / "packets" / f"{task_id}.md"
        packet.parent.mkdir(exist_ok=True)
        packet.write_text(
            "---\n"
            f"id: {task_id}\n"
            "run_id: V4-PREFLIGHT-TEST\n"
            "to_model: claude\n"
            "model_override_reason: Isolate owner advisories from runtime routing changes.\n"
            f"specialist: {specialist}\n"
            "source_namespace: shared\n"
            "compatibility_namespace: coding\n"
            "risk: []\n"
            "mode: modeless\n"
            "result_type: normal\n"
            f"write_scope: [{', '.join(declared_scope)}]\n"
            "read_scope: []\n"
            f"return_artifact: {return_artifact}\n"
            "parallel_safe: false\n"
            "direct_lane_work_allowed: true\n"
            "mandatory_review: false\n"
            "review_model: none\n"
            f"{ack}"
            f"verification_contract: {contract_text}\n"
            f"verification_contract_sha256: {contract_hash}\n"
            "---\n\n"
            f"{body}\n",
            encoding="utf-8",
        )
        return packet

    def test_preflight_module_stays_small(self) -> None:
        # Ratchet, not a target. Raised 665 -> 682 for `_scan_failed_advisory`:
        # the two advisory handlers used to answer a crashed scan with `()`,
        # which is the same answer a clean packet gets.
        module = ROOT / "scripts" / "python" / "dispatch_preflight.py"
        nonblank = sum(bool(line.strip()) for line in module.read_text().splitlines())
        self.assertLessEqual(nonblank, 682)

    def test_exact_contract_violation_is_refused(self) -> None:
        packet = self._packet(
            specialist="light", corrupt_contract_hash=True
        )
        verdict = preflight.evaluate_packet(self.repo, packet)
        self.assertEqual(verdict.decision, "deny")
        self.assertEqual(verdict.exit_code, preflight.EXIT_REFUSE)
        self.assertEqual(verdict.refusals[0]["code"], "exact_contract_violation")
        self.assertIn("does not match", verdict.refusals[0]["message"])

    def test_retired_work_cannot_be_acknowledged_into_dispatch(self) -> None:
        for acknowledgement in (False, True):
            with self.subTest(acknowledgement=acknowledgement):
                packet = self._packet(specialist="retired-work", acknowledgement=acknowledgement)
                verdict = preflight.evaluate_packet(self.repo, packet)
                self.assertEqual(verdict.decision, "deny")
                self.assertEqual(verdict.exit_code, preflight.EXIT_REFUSE)
                self.assertIn("light, build, media or security", verdict.refusals[0]["message"])
                self.assertEqual(verdict.warnings, ())
                self.assertIsNone(verdict.ack_sha256)

    def test_stale_owner_acknowledgement_cannot_create_authority(self) -> None:
        packet = self._packet(specialist="light", acknowledgement=True)
        verdict = preflight.evaluate_packet(self.repo, packet)
        self.assertEqual(verdict.decision, "allow")
        self.assertEqual(verdict.exit_code, preflight.EXIT_PASS)
        self.assertEqual(verdict.warnings, ())
        self.assertEqual(verdict.informational[-1]["code"], "unused_preflight_acknowledgement")
        self.assertIsNone(verdict.warning_set_sha256)
        self.assertIsNone(verdict.ack_sha256)

    def test_unused_acknowledgement_does_not_hide_dirty_advisory(self) -> None:
        target = self.repo / "shared/specialists/media.md"
        target.write_text(
            target.read_text(encoding="utf-8") + "\ndirty\n", encoding="utf-8"
        )
        packet = self._packet(
            specialist="light",
            acknowledgement=True,
            body=SAMPLE_BRIEF,
            write_scope=(
                "_state/v4-runtime/orchestration/result.md",
                "shared/specialists/media.md",
            ),
        )
        verdict = preflight.evaluate_packet(self.repo, packet)
        self.assertEqual(verdict.decision, "allow")
        self.assertEqual(
            [item["code"] for item in verdict.warnings],
            [preflight.DIRTY_WRITE_SCOPE],
        )
        self.assertIsNone(verdict.ack_sha256)
        self.assertEqual(verdict.informational[-1]["acknowledgements"], ["owner_mismatch"])

    def test_coupled_hash_pin_ordinary_packet_stays_silent(self) -> None:
        artifact = "_state/v4-runtime/orchestration/result.md"
        packet = self._packet(
            specialist="build",
            body="Update `shared/specialists/media.md` to clarify the route.",
            write_scope=(artifact, "shared/specialists/media.md"),
        )
        self.assertEqual(preflight.authoring_warnings(self.repo, packet), ())

    def test_dirty_tracked_write_scope_warns_but_allows(self) -> None:
        target = self.repo / "shared/specialists/media.md"
        target.write_text(
            target.read_text(encoding="utf-8") + "\ndirty\n", encoding="utf-8"
        )
        artifact = "_state/v4-runtime/orchestration/result.md"
        packet = self._packet(
            specialist="build",
            body="Update `shared/specialists/media.md` to clarify the route.",
            write_scope=(artifact, "shared/specialists/media.md"),
        )
        verdict = preflight.evaluate_packet(self.repo, packet)
        self.assertEqual(verdict.decision, "allow")
        self.assertEqual(verdict.exit_code, preflight.EXIT_PASS)
        self.assertEqual(
            [item["code"] for item in verdict.warnings],
            [preflight.DIRTY_WRITE_SCOPE],
        )
        self.assertEqual(
            verdict.warnings[0]["paths"], ["shared/specialists/media.md"]
        )

    def test_empty_scope_does_not_treat_every_dirty_path_as_in_scope(self) -> None:
        target = self.repo / "shared/specialists/media.md"
        target.write_text(
            target.read_text(encoding="utf-8") + "\ndirty\n", encoding="utf-8"
        )
        packet = self._packet(
            specialist="build",
            body="Inspect the current dispatch design and report the result.",
            write_scope=(),
        )
        packet.write_text(
            packet.read_text(encoding="utf-8").replace(
                "write_scope: [_state/v4-runtime/orchestration/]", "write_scope: []"
            ).replace(
                "return_artifact: _state/v4-runtime/orchestration/result.md",
                'return_artifact: ""',
            ),
            encoding="utf-8",
        )
        self.assertEqual(preflight.authoring_warnings(self.repo, packet), ())

    def test_advisory_failure_is_fail_open_but_not_fail_silent(self) -> None:
        """A crashed advisory scan still allows dispatch, and now says it crashed.

        This used to assert `warnings == ()` -- the same verdict a clean packet
        produces, so a scan that never ran was indistinguishable from a scan
        that found nothing. Fail-open is about the decision, not the reporting.
        """
        packet = self._packet(
            specialist="build",
            body="Update `shared/specialists/media.md` to clarify the route.",
        )
        with mock.patch.object(
            preflight, "_git_paths", side_effect=RuntimeError("diagnostic failed")
        ):
            verdict = preflight.evaluate_packet(self.repo, packet)
        self.assertEqual(verdict.decision, "allow")
        self.assertEqual(verdict.exit_code, preflight.EXIT_PASS)
        self.assertEqual(
            [warning["code"] for warning in verdict.warnings],
            [preflight.ADVISORY_SCAN_FAILED],
        )
        self.assertIn("diagnostic failed", verdict.warnings[0]["message"])

    def test_malformed_advisory_output_is_fail_open(self) -> None:
        packet = self._packet(specialist="build")
        with mock.patch.object(
            preflight,
            "authoring_warnings",
            return_value=({"gate": "advisory"},),
        ):
            status = preflight.main(
                [
                    "--repo-root",
                    str(self.repo),
                    "--packet",
                    str(packet),
                    "--authoring-warnings-only",
                ]
            )
        self.assertEqual(status, preflight.EXIT_PASS)

    def test_coupled_hash_pin_prints_in_dry_and_live_paths_without_gating(self) -> None:
        artifact = "_state/v4-runtime/orchestration/result.md"
        source = "model-lanes/specialist-lane-capabilities.v1.json"
        pinners = list(self.coupled_hash_pinners)
        self.assertTrue(pinners, "fixture must include a tracked digest pinner")
        packet = self._packet(
            specialist="build",
            body=f"Update `{source}` to change a projected capability.",
            write_scope=(artifact, source),
        )
        live_stdout, live_stderr = io.StringIO(), io.StringIO()
        with redirect_stdout(live_stdout), redirect_stderr(live_stderr):
            live_status = preflight.main(
                ["--repo-root", str(self.repo), "--packet", str(packet)]
            )
        dry_stdout, dry_stderr = io.StringIO(), io.StringIO()
        with redirect_stdout(dry_stdout), redirect_stderr(dry_stderr):
            dry_status = preflight.main(
                [
                    "--repo-root",
                    str(self.repo),
                    "--packet",
                    str(packet),
                    "--authoring-warnings-only",
                ]
            )
        self.assertEqual((dry_status, live_status), (preflight.EXIT_PASS,) * 2)
        rendered_live = json.loads(live_stdout.getvalue())
        self.assertEqual(rendered_live["decision"], "allow")
        warning = next(
            item
            for item in rendered_live["warnings"]
            if item["code"] == preflight.COUPLED_HASH_PIN
        )
        self.assertEqual(warning["source_path"], source)
        self.assertEqual(warning["missing_count"], len(pinners))
        # `paths` is a deliberate SAMPLE -- dispatch_preflight caps it at
        # `missing[:10]` so a warning cannot dump 166 paths into a dispatch
        # envelope. `missing_count` above already pins the true total, so
        # comparing the sample to the full list asserted the cap did not exist.
        # It only passed while the fixture happened to have fewer than ten
        # pinners; regenerating the capability source took it to 166.
        self.assertEqual(warning["paths"], pinners[:10])
        self.assertLessEqual(len(warning["paths"]), 10)
        self.assertFalse(warning["blocking"])
        self.assertEqual(dry_stdout.getvalue(), "")
        for rendered in (dry_stderr.getvalue(), live_stderr.getvalue()):
            self.assertIn(f"[{preflight.COUPLED_HASH_PIN}]", rendered)
            self.assertIn(pinners[0], rendered)

    def test_build_route_reports_concentration_without_gating(self) -> None:
        dispatch_log = self.repo / "_state" / "dispatch-log.jsonl"
        dispatch_log.write_text(
            "".join(
                json.dumps(
                    {
                        "specialist": "build",
                        "model_lane": "claude",
                    }
                )
                + "\n"
                for _ in range(60)
            ),
            encoding="utf-8",
        )
        packet = self._packet(specialist="build")
        verdict = preflight.evaluate_packet(self.repo, packet)
        self.assertEqual(verdict.decision, "allow")
        self.assertEqual(verdict.warnings, ())
        route = next(
            item for item in verdict.informational if item["code"] == "route_resolution"
        )
        self.assertEqual(route["profile_id"], "claude.opus56.high")
        self.assertEqual(route["registry_model"], route["effective_model"])
        concentration = next(
            item
            for item in verdict.informational
            if item["code"] == "recent_dispatch_concentration"
        )
        self.assertEqual(concentration["gate"], "informational")
        self.assertEqual(concentration["window_records"], 50)
        self.assertEqual(concentration["selected_specialist_count"], 50)

    def test_verdict_binding_rejects_changed_packet_bytes(self) -> None:
        packet = self._packet(
            specialist="light", acknowledgement=True
        )
        verdict = preflight.evaluate_packet(self.repo, packet)
        self.assertTrue(preflight.verdict_matches_packet(verdict, packet))
        packet.write_bytes(packet.read_bytes() + b"\nchanged after verdict\n")
        self.assertFalse(preflight.verdict_matches_packet(verdict, packet))
        rebound = preflight.evaluate_packet(self.repo, packet)
        self.assertNotEqual(verdict.packet_sha256, rebound.packet_sha256)
        self.assertTrue(preflight.verdict_matches_packet(rebound, packet))

    def test_oversized_final_prompt_is_an_exact_refusal(self) -> None:
        packet = self._packet(
            specialist="build",
            body="x" * (preflight.context_builder.TRUSTED_LAUNCH_PROMPT_LIMIT + 1),
        )
        verdict = preflight.evaluate_packet(self.repo, packet)
        self.assertEqual(verdict.decision, "deny")
        self.assertIn("too large", verdict.refusals[0]["message"])

    def test_cli_emits_the_bound_refusal_verdict_and_nonzero_status(self) -> None:
        packet = self._packet(specialist="retired-work")
        output = io.StringIO()
        with redirect_stdout(output):
            status = preflight.main(
                ["--repo-root", str(self.repo), "--packet", str(packet)]
            )
        rendered = json.loads(output.getvalue())
        self.assertEqual(status, preflight.EXIT_REFUSE)
        self.assertEqual(rendered["schema"], "dispatch-preflight/v1")
        self.assertEqual(rendered["decision"], "deny")
        self.assertIn("light, build, media or security", rendered["refusals"][0]["message"])
        self.assertEqual(
            rendered["packet_sha256"], hashlib.sha256(packet.read_bytes()).hexdigest()
        )

    def test_send_task_invokes_preflight_before_single_host_admission(self) -> None:
        sender = (ROOT / "bin" / "send-task.sh").read_text(encoding="utf-8")
        host_admit = sender.split("board_host_admit() {", 1)[1].split("\n}", 1)[0]
        invocation = host_admit.index('python3 "$DISPATCH_PREFLIGHT"')
        packet_digest = host_admit.index('digest="$(shasum -a 256')
        binding = host_admit.index('[[ "$digest" == "$preflight_hash" ]]')
        host_policy = host_admit.index("host_admission.py")
        self.assertLess(invocation, packet_digest)
        self.assertLess(packet_digest, binding)
        self.assertLess(binding, host_policy)
        self.assertEqual(sender.count('python3 "$DISPATCH_PREFLIGHT"'), 1)

        common = sender.index('board_host_admit "$ACTUAL_TASK_FILE"')
        inbox_publish = sender.index("# ── copy to unified board inbox", common)
        self.assertLess(common, inbox_publish)
        self.assertEqual(sender.count('board_host_admit "$ACTUAL_TASK_FILE"'), 1)

        wrapper = (ROOT / "scripts" / "send-task.sh").read_text(encoding="utf-8")
        dry_advisory = wrapper.index("--authoring-warnings-only")
        hardened = wrapper.index('"${HARDENED_DISPATCH}" "${DISPATCH_ARGS[@]}"')
        self.assertLess(dry_advisory, hardened)
        advisory_block = wrapper[dry_advisory - 300 : dry_advisory + 100]
        self.assertIn('[[ "${DRY_RUN}" == "true"', advisory_block)
        self.assertIn("|| true", advisory_block)


class DispatchOverrideTests(unittest.TestCase):
    """Execute wrapper authoring and real guards without reaching board dispatch."""

    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory(prefix="dispatch-overrides-")
        self.addCleanup(temporary.cleanup)
        self.repo = Path(temporary.name)
        for relative in (
            "shared/lead-windows.sh",
            "shared/namespaces.sh",
            "shared/specialist-runtime-map.tsv",
            "shared/registries/profiles.tsv",
            "shared/specialists/build.md",
        ):
            destination = self.repo / relative
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(ROOT / relative, destination)
        stub_bin = self.repo / "bin"
        stub_bin.mkdir()
        # The wrapper can only reach this stdout capture, never the real sender.
        dispatcher = stub_bin / "send-task.sh"
        dispatcher.write_text(
            '#!/bin/bash\nset -eu\nprintf "PACKET_BEGIN\\n"\n'
            'cat "$1"\nprintf "\\nPACKET_END\\n"\n', encoding="utf-8"
        )
        dispatcher.chmod(0o755)
        uuidgen = stub_bin / "uuidgen"
        uuidgen.write_text(
            "#!/bin/bash\nprintf '12345678-1234-1234-1234-123456789abc\\n'\n",
            encoding="utf-8",
        )
        uuidgen.chmod(0o755)
        # A cleaned staging directory cannot prove staging was never attempted.
        # Record mktemp entry separately so refusal tests measure that boundary.
        mktemp = stub_bin / "mktemp"
        mktemp.write_text(
            '#!/bin/bash\nprintf "staging\\n" >> "${VAULT_ROOT}/staging-attempted"\n'
            'exec /usr/bin/mktemp "$@"\n', encoding="utf-8",
        )
        mktemp.chmod(0o755)
        self.body = self.repo / "body.md"
        self.body.write_text("Repair the local service build.\n", encoding="utf-8")
        subprocess.run(["git", "init", "-q", str(self.repo)], check=True)

    def _wrapper(
        self,
        *,
        to_model: str | None = "claude",
        review_model: str | None = None,
        reason: str | None = "Primary lane is unavailable.",
        triggers: str = "[architecture]",
        specialist: str = "build",
        write_scope: str | None = None,
        delete_paths: str | None = None,
        namespace: str = "coding",
        route_profile: str | None = None,
    ) -> subprocess.CompletedProcess[str]:
        environment = {
            "PATH": f"{self.repo / 'bin'}:{Path(sys.executable).parent}:/usr/bin:/bin:/usr/sbin:/sbin",
            "VAULT_ROOT": str(self.repo),
            "TMPDIR": str(self.repo),
            "PYTHONDONTWRITEBYTECODE": "1",
            "REVIEWS": "none",
            "REVIEW_TRIGGERS": triggers,
            "RISK": "[]",
        }
        if route_profile is not None:
            environment["ROUTE_PROFILE"] = route_profile
        if review_model is not None:
            environment["REVIEW_MODEL"] = review_model
        if reason is not None:
            environment["MODEL_OVERRIDE_REASON"] = reason
        if write_scope is not None:
            environment["WRITE_SCOPE"] = write_scope
        if delete_paths is not None:
            environment["AUTHORIZED_DELETE_PATHS"] = delete_paths
        arguments = ["/bin/bash", str(ROOT / "scripts/send-task.sh"),
                     namespace, str(self.body), specialist]
        if to_model is not None:
            arguments.append(to_model)
        return subprocess.run(
            [*arguments, "--mode", "modeless"], env=environment,
            capture_output=True, encoding="utf-8", errors="surrogateescape",
            timeout=10, check=False,
        )

    def _captured_packet(self, result: subprocess.CompletedProcess[str]) -> str:
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return result.stdout.split("PACKET_BEGIN\n", 1)[1].split("\nPACKET_END", 1)[0]

    def _guards(self, fields: dict[str, str]) -> subprocess.CompletedProcess[str]:
        sender = (ROOT / "bin/send-task.sh").read_text(encoding="utf-8")
        review_start = sender.index('if [[ "$MANDATORY_REVIEW" == "true" ]]; then\n')
        review_end = sender.index('\nif ! WRITE_SCOPE_JSON=', review_start)
        override_start = sender.index('if [[ "$TO_MODEL" != "$MAP_MODEL" ]]; then\n')
        override_end = sender.index('# A sanctioned override', override_start)
        # Keep the production conditions byte-for-byte. Only die is replaced:
        # exit 64 identifies a guard refusal without cleanup/registry effects.
        script = (
            'set -euo pipefail\ndie() { printf "%s\\n" "$*" >&2; exit 64; }\n'
            + sender[review_start:review_end]
            + "\n"
            + sender[override_start:override_end]
        )
        environment = {
            "PATH": f"{Path(sys.executable).parent}:{os.defpath}",
            "PYTHONDONTWRITEBYTECODE": "1",
            "DISPATCH_PREFLIGHT": str(ROOT / "scripts/python/dispatch_preflight.py"),
            "SPECIALIST": "build",
            "MAP_MODEL": "gpt-codex",
            "TO_MODEL": fields["to_model"],
            "REVIEW_MODEL": fields.get("review_model", "none"),
            "MANDATORY_REVIEW": fields.get("mandatory_review", "false"),
            # parse_task_frontmatter strips the raw scalar before this guard.
            "MODEL_OVERRIDE_REASON": fields.get("model_override_reason", "").strip(),
        }
        return subprocess.run(
            ["/bin/bash", "-c", script], env=environment, capture_output=True,
            text=True, timeout=10, check=False,
        )

    def _preflight(self, packet_text: str) -> tuple[int, dict[str, object]]:
        fields, _ = preflight.context_builder._parse_task_text(packet_text)
        # Emulate only the dispatcher's pure contract derivation, not admission.
        contract = derive_verification_contract({
            "task_id": fields["id"], "run_id": fields["run_id"],
            "mode": fields["mode"], "to_model": fields["to_model"],
            "result_type": "normal", "dispatch_kind": "single",
            "review_required": fields["mandatory_review"] == "true",
            "capability": None, "expected_gates": [],
        })
        encoded = json.dumps(contract, sort_keys=True, separators=(",", ":"))
        packet_text = packet_text.replace(
            "\n---\n", f"\nverification_contract: {encoded}\n"
            f"verification_contract_sha256: {hashlib.sha256(encoded.encode()).hexdigest()}\n---\n",
            1,
        )
        packet = self.repo / "prepared.md"
        packet.write_text(packet_text, encoding="utf-8")
        output = io.StringIO()
        with redirect_stdout(output), redirect_stderr(io.StringIO()):
            status = preflight.main(["--repo-root", str(self.repo), "--packet", str(packet)])
        return status, json.loads(output.getvalue())

    def _reason_packet(self, reason: str | None, *, primary: bool = False) -> str:
        reason_line = "" if reason is None else f"model_override_reason: {reason}\n"
        model = "gpt-codex" if primary else "claude"
        return (
            "---\nid: TASK-2026-09-08-1625-control\nrun_id: none\nmode: modeless\n"
            f"to_model: {model}\nspecialist: build\nsource_namespace: shared\nrisk: []\n"
            "return_artifact: result.md\nwrite_scope: [result.md]\n"
            "direct_lane_work_allowed: false\nmandatory_review: false\n"
            "review_model: none\nreview_triggers: []\nreviews: none\n"
            f"{reason_line}---\n\nRepair the local service build.\n"
        )

    def test_placeholder_reason_is_refused_by_shell_guard(self) -> None:
        for reason in ("none", "NONE", " none ", '"none"', "' None '"):
            with self.subTest(reason=reason):
                fields, _ = preflight.context_builder._parse_task_text(self._reason_packet(reason))
                result = self._guards(fields)
                self.assertEqual(result.returncode, 64, result.stderr)
                self.assertIn("model_override_reason", result.stderr)

    def _assert_build_packet_fields(self, fields: dict[str, str]) -> None:
        # The wrapper fixture declares empty risk for every build. Check the
        # actual keys so an extra field cannot hide a lost required field.
        self.assertEqual(set(fields), {
            "id", "run_id", "from", "mode", "phase", "type", "priority", "status",
            "created", "deadline", "write_scope", "authorized_delete_paths", "reviews",
            "read_context", "return_artifact", "compatibility_namespace", "specialist",
            "to_model", "risk", "model_override_reason", "source_namespace", "review_model",
            "mandatory_review", "review_triggers", "success_criteria", "out_of_scope",
            "parallel_safe", "direct_lane_work_allowed", "operator_approved", "parent_msg_id",
        })
        self.assertEqual(fields["risk"], "[]")

    def _assert_wrapper_single_line(self, parameter: str, variable: str) -> None:
        ordinary = {
            "specialist": "build",
            "to_model": "claude",
            "reason": "Primary lane is unavailable.",
            "write_scope": "scripts/send-task.sh, scripts/python/dispatch_preflight.py",
            "delete_paths": '"scripts/legacy-a.sh", "scripts/legacy-b.sh"',
            "triggers": "[architecture]",
        }
        # Inert formatting inputs only: no added frontmatter keys or dispatch.
        # splitlines has ten individual characters plus the CRLF sequence.
        # Include both edges: checking only the number of splitlines would miss
        # a trailing separator, because splitlines drops the final empty line.
        for separator in ("\n", "\r", "\r\n", "\v", "\f", "\x1c", "\x1d",
                          "\x1e", "\x85", "\u2028", "\u2029"):
            for value in (separator + ordinary[parameter],
                          ordinary[parameter] + separator,
                          ordinary[parameter] + separator + "continued"):
                with self.subTest(variable=variable, value=value):
                    arguments = {**ordinary, parameter: value}
                    result = self._wrapper(review_model="gpt-codex", **arguments)
                    self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
                    self.assertIn(variable, result.stdout + result.stderr)
                    self.assertIn("single-line", result.stdout + result.stderr)
                    self.assertNotIn("PACKET_BEGIN", result.stdout)
                    self.assertFalse((self.repo / "staging-attempted").exists())
                    self.assertEqual(list(self.repo.glob("squad-task.*")), [])

        # Same fixture and inputs, now single-line: retain the caller's bytes.
        packet = self._captured_packet(self._wrapper(review_model="gpt-codex", **ordinary))
        fields, _ = preflight.context_builder._parse_task_text(packet)
        self.assertTrue((self.repo / "staging-attempted").exists())
        self._assert_build_packet_fields(fields)
        self.assertEqual(fields["specialist"], ordinary["specialist"])
        self.assertEqual(fields["to_model"], ordinary["to_model"])
        self.assertEqual(fields["review_triggers"], ordinary["triggers"])
        self.assertEqual(fields["model_override_reason"], ordinary["reason"])
        self.assertEqual(fields["write_scope"],
                         f'[{fields["return_artifact"]}, {ordinary["write_scope"]}]')
        self.assertEqual(fields["authorized_delete_paths"], f'[{ordinary["delete_paths"]}]')
        self.assertEqual(
            preflight.context_builder.parse_scope(fields["write_scope"], field="write_scope"),
            (fields["return_artifact"], "scripts/send-task.sh", "scripts/python/dispatch_preflight.py"),
        )
        self.assertEqual(json.loads(fields["authorized_delete_paths"]),
                         ["scripts/legacy-a.sh", "scripts/legacy-b.sh"])
        self.assertEqual(self._guards(fields).returncode, 0)
        self.assertEqual(self._preflight(packet)[0], 0)

    def test_wrapper_specialist_requires_single_line(self) -> None:
        self._assert_wrapper_single_line("specialist", "SPECIALIST")

    def test_wrapper_model_requires_single_line(self) -> None:
        self._assert_wrapper_single_line("to_model", "TO_MODEL")

    def test_wrapper_override_reason_requires_single_line(self) -> None:
        self._assert_wrapper_single_line("reason", "MODEL_OVERRIDE_REASON")

    def test_wrapper_write_scope_requires_single_line(self) -> None:
        self._assert_wrapper_single_line("write_scope", "WRITE_SCOPE")

    def test_wrapper_delete_paths_require_single_line(self) -> None:
        self._assert_wrapper_single_line("delete_paths", "AUTHORIZED_DELETE_PATHS")

    def test_wrapper_review_triggers_require_single_line(self) -> None:
        self._assert_wrapper_single_line("triggers", "REVIEW_TRIGGERS")

    def test_wrapper_specialist_without_explicit_model_rejects_before_lookup(self) -> None:
        result = self._wrapper(to_model=None, specialist="build\ncontinued")
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("SPECIALIST must be single-line", result.stdout + result.stderr)
        self.assertFalse((self.repo / "staging-attempted").exists())

        packet = self._captured_packet(self._wrapper(to_model=None, reason=None))
        fields, _ = preflight.context_builder._parse_task_text(packet)
        self._assert_build_packet_fields(fields)
        self.assertEqual(fields["specialist"], "build")
        self.assertEqual(fields["to_model"], "gpt-codex")

    def test_wrapper_preserves_single_line_spacing_and_unicode(self) -> None:
        for reason in ("Primary lane is unavailable.", "Quota\tlimit", "Primary\u00a0busy",
                       "不可用", "занято", r"Literal \n text"):
            with self.subTest(reason=reason):
                packet = self._captured_packet(self._wrapper(review_model="gpt-codex", reason=reason))
                fields, _ = preflight.context_builder._parse_task_text(packet)
                self._assert_build_packet_fields(fields)
                self.assertEqual(fields["model_override_reason"], reason)

    def _runtime_rows(self) -> list[dict[str, str]]:
        with (ROOT / "shared/specialist-runtime-map.tsv").open(
            encoding="utf-8", newline=""
        ) as stream:
            return list(csv.DictReader(stream, delimiter="\t"))

    def _set_runtime_fields(self, **updates: str) -> None:
        rows = self._runtime_rows()
        for row in rows:
            if row["specialist"] == "build":
                row.update(updates)
        with (self.repo / "shared/specialist-runtime-map.tsv").open(
            "w", encoding="utf-8", newline=""
        ) as stream:
            writer = csv.DictWriter(stream, fieldnames=list(rows[0]), delimiter="\t")
            writer.writeheader()
            writer.writerows(rows)

    def _assert_before_staging_refusal(
        self, result: subprocess.CompletedProcess[str], *messages: str
    ) -> None:
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        for message in messages:
            self.assertIn(message, result.stdout + result.stderr)
        self.assertNotIn("PACKET_BEGIN", result.stdout)
        self.assertFalse((self.repo / "staging-attempted").exists())
        self.assertEqual(list(self.repo.glob("squad-task.*")), [])

    @staticmethod
    def _must_name_reviewer(row: dict[str, str]) -> str | None:
        """The security work type always owes a second opinion, so its sender names who gives it."""
        return "claude" if row["specialist"] == "security" else None

    def test_wrapper_validates_namespace_after_lookup(self) -> None:
        # The caller namespace already passes its allowlist. A map lookup must
        # not replace it with an unchecked source namespace before emission.
        self._set_runtime_fields(source_namespace="unknown-namespace")
        self._assert_before_staging_refusal(
            self._wrapper(to_model=None, triggers="[]"),
            "SOURCE_NAMESPACE", "unknown-namespace",
        )
        self._set_runtime_fields()
        self._assert_before_staging_refusal(
            self._wrapper(namespace="unknown-namespace", triggers="[]"),
            "compatibility namespace", "unknown-namespace",
        )

        # Derive the positive controls from both real inventories. In particular,
        # shared is a valid role source even though it is not a mailbox namespace.
        inventory = subprocess.run(
            ["/bin/bash", "-c", 'source "$1"; printf "%s\\n" "${COMPATIBILITY_NAMESPACES[@]}"',
             "namespaces", str(ROOT / "shared/namespaces.sh")],
            capture_output=True, text=True, check=True,
        )
        namespaces = inventory.stdout.splitlines()
        self.assertTrue(namespaces)
        for row in self._runtime_rows():
            for namespace in namespaces:
                with self.subTest(specialist=row["specialist"], namespace=namespace):
                    packet = self._captured_packet(self._wrapper(
                        specialist=row["specialist"], namespace=namespace,
                        to_model=None, reason=None, triggers="[]",
                        review_model=self._must_name_reviewer(row),
                    ))
                    fields, _ = preflight.context_builder._parse_task_text(packet)
                    self.assertEqual(fields["source_namespace"], row["source_namespace"])
                    self.assertEqual(fields["compatibility_namespace"], "coding")
                    self.assertEqual(fields["specialist"], row["specialist"])
                    self.assertEqual(fields["to_model"],
                                     "gpt-codex" if row["primary_lane"] == "codex"
                                     else row["primary_lane"])

    def test_wrapper_validates_model_after_lookup(self) -> None:
        for lane in ("unknown-lane", "none", "claude ", r"clau\de"):
            self._assert_before_staging_refusal(
                self._wrapper(to_model=lane, triggers="[]"), "TO_MODEL", lane,
            )
        # An inferred lane must hit the same guard as an explicit argument.
        self._set_runtime_fields(primary_lane="unknown-lane")
        self._assert_before_staging_refusal(
            self._wrapper(to_model=None, triggers="[]"), "TO_MODEL", "unknown-lane",
        )
        self._set_runtime_fields()

        rows = self._runtime_rows()
        lanes = {value for row in rows for field, value in row.items()
                 if field.endswith("_lane") and value not in ("", "none")}
        self.assertTrue(lanes)
        if "codex" in lanes:
            lanes.add("gpt-codex")
        for row in rows:
            for lane in sorted(lanes):
                with self.subTest(specialist=row["specialist"], lane=lane):
                    packet = self._captured_packet(self._wrapper(
                        specialist=row["specialist"], to_model=lane, triggers="[]",
                        review_model=self._must_name_reviewer(row),
                    ))
                    fields, _ = preflight.context_builder._parse_task_text(packet)
                    self.assertEqual(fields["to_model"],
                                     "gpt-codex" if lane == "codex" else lane)
                    self.assertEqual(fields["source_namespace"], row["source_namespace"])

    def _assert_wrapper_utf8(self, parameter: str, variable: str) -> None:
        ordinary = {
            "specialist": "build", "to_model": "claude",
            "reason": "Primary café 不可用 — занято 🛠️ e\u0301 �.",
            "write_scope": "docs/café.md, docs/不可用.md",
            "delete_paths": '"docs/занято.md"', "triggers": "[architecture]",
        }
        # Exercise malformed bytes through the OS argument/environment boundary.
        # surrogateescape preserves the original bytes for subprocess; UTF-8
        # decoding with replacement would silently change these values.
        for raw in (b"\xff", b"\xc3(", b"\xed\xa0\x80"):
            value = "value-" + raw.decode("utf-8", "surrogateescape")
            self._assert_before_staging_refusal(
                self._wrapper(review_model="gpt-codex", **{**ordinary, parameter: value}),
                variable, "UTF-8", "without loss",
            )
        packet = self._captured_packet(self._wrapper(review_model="gpt-codex", **ordinary))
        fields, _ = preflight.context_builder._parse_task_text(packet)
        self.assertEqual(fields["model_override_reason"], ordinary["reason"])
        self.assertEqual(fields["write_scope"],
                         f'[{fields["return_artifact"]}, {ordinary["write_scope"]}]')
        self.assertEqual(fields["authorized_delete_paths"], f'[{ordinary["delete_paths"]}]')
        self.assertEqual(self._guards(fields).returncode, 0)
        self.assertEqual(self._preflight(packet)[0], 0)

    def test_wrapper_specialist_requires_lossless_utf8(self) -> None:
        self._assert_wrapper_utf8("specialist", "SPECIALIST")

    def test_wrapper_model_requires_lossless_utf8(self) -> None:
        self._assert_wrapper_utf8("to_model", "TO_MODEL")

    def test_wrapper_override_reason_requires_lossless_utf8(self) -> None:
        self._assert_wrapper_utf8("reason", "MODEL_OVERRIDE_REASON")

    def test_wrapper_write_scope_requires_lossless_utf8(self) -> None:
        self._assert_wrapper_utf8("write_scope", "WRITE_SCOPE")

    def test_wrapper_delete_paths_require_lossless_utf8(self) -> None:
        self._assert_wrapper_utf8("delete_paths", "AUTHORIZED_DELETE_PATHS")

    def test_wrapper_review_triggers_require_lossless_utf8(self) -> None:
        self._assert_wrapper_utf8("triggers", "REVIEW_TRIGGERS")

    NON_EXPLANATORY_REASONS = (
        "...", "—?!", '"..."', "[ ]", "⚠️", "nоnе", "попе", "ΝΟΝΕ",
        "ｎｏｎｅ", "𝗻𝗼𝗻𝗲", "' n.o.n.e '", "no\u200bne", "n\u0301one",
    )

    def test_non_explanatory_reason_is_refused_by_shell_guard(self) -> None:
        for reason in self.NON_EXPLANATORY_REASONS:
            with self.subTest(reason=reason):
                fields, _ = preflight.context_builder._parse_task_text(self._reason_packet(reason))
                result = self._guards(fields)
                self.assertEqual(result.returncode, 64, result.stderr)
                self.assertIn("model_override_reason", result.stderr)

    def test_non_explanatory_reason_is_refused_by_preflight(self) -> None:
        for reason in self.NON_EXPLANATORY_REASONS:
            with self.subTest(reason=reason):
                status, verdict = self._preflight(self._reason_packet(reason))
                self.assertEqual(status, 3, verdict)
                self.assertEqual(verdict["decision"], "deny")
                self.assertIn("model_override_reason", verdict["refusals"][0]["message"])

    def test_route_report_uses_packet_reviewer(self) -> None:
        for reviewer, triggers, expected in (
            ("gpt-codex", "[architecture]", "codex"),
            ("codex", "[architecture]", "codex"),
            ("gemini", "[architecture]", "gemini"),
            ("gpt-codex", "[]", "none"),
        ):
            with self.subTest(reviewer=reviewer, triggers=triggers):
                packet = self._captured_packet(self._wrapper(review_model=reviewer, triggers=triggers))
                status, verdict = self._preflight(packet)
                self.assertEqual(status, 0, verdict)
                route = next(item for item in verdict["informational"] if item["code"] == "route_resolution")
                self.assertEqual(route["review_lane"], expected)

    def _tier_packet(self, tier: str | None) -> str:
        # The current table has no repeated lanes. Simulate review sharing
        # the escalation lane with a different profile to prove disambiguation.
        self._set_runtime_fields(
            escalate_lane="claude", escalate_profile="claude.fable.max",
            review_lane="claude", review_profile="claude.opus56.max",
        )
        packet = self._reason_packet("Operator requested the mapped review profile.")
        if tier is not None:
            packet = packet.replace("to_model: claude\n", f"to_model: claude\nroute_tier: {tier}\n")
        return packet

    def test_profile_override_emission_and_resolution(self) -> None:
        for profile in ("claude.opus56.max", "claude.sonnet56.high", '"claude.sonnet56.high"'):
            with self.subTest(profile=profile):
                packet = self._captured_packet(self._wrapper(route_profile=profile, triggers="[]"))
                self.assertIn(f"route_profile: {profile}\n", packet.split("\n---\n", 1)[0])
                status, verdict = self._preflight(packet)
                self.assertEqual(status, 0, verdict)
                route = next(item for item in verdict["informational"] if item["code"] == "route_resolution")
                self.assertEqual(route["profile_id"], profile.strip('"'))
                self.assertEqual(route["route_profile"], profile.strip('"'))
                fields, _ = preflight.context_builder._parse_task_text(packet)
                args = preflight.context_builder.trusted_lane_args_for(
                    self.repo, lane="claude", specialist="build",
                    route_profile=preflight.context_builder.packet_route_profile(fields),
                )
                self.assertEqual(args[args.index("--model") + 1], route["effective_model"])

    def test_profile_override_invalid_refused_before_staging_and_by_preflight(self) -> None:
        for profile, message in (("codex.sol.high", "different lane"),
                                 ("claude.unknown", "not in the model table"), ("", "registry id")):
            with self.subTest(profile=profile):
                self._assert_before_staging_refusal(self._wrapper(route_profile=profile, triggers="[]"), "ROUTE_PROFILE", message)
                packet = self._reason_packet("Operator requested Sonnet.").replace("to_model: claude\n", f"to_model: claude\nroute_profile: {profile}\n")
                status, verdict = self._preflight(packet)
                self.assertEqual(status, 3, verdict)
                self.assertIn(message, verdict["refusals"][0]["message"])

    def test_primary_lane_profile_change_requires_reason_but_mapped_profile_does_not(self) -> None:
        for profile, reason, allowed in (("codex.sol.high", "none", True),
                                         ("codex.sol.ultra", "none", False),
                                         ("codex.sol.ultra", "...", False),
                                         ("codex.sol.ultra", "Operator requested more effort.", True)):
            with self.subTest(profile=profile, reason=reason):
                packet = self._reason_packet(reason, primary=True).replace("to_model: gpt-codex\n", f"to_model: gpt-codex\nroute_profile: {profile}\n")
                status, verdict = self._preflight(packet)
                self.assertEqual(status, 0 if allowed else 3, verdict)
                fields, _ = preflight.context_builder._parse_task_text(packet)
                if allowed:
                    self.assertEqual(preflight.context_builder.packet_profile_id(self.repo, preflight.context_builder._runtime_row(self.repo, "build"), "codex", fields), profile)
                else:
                    self.assertIn("model_override_reason", verdict["refusals"][0]["message"])

    def test_fallback_only_profiles_are_refused_by_wrapper_and_preflight(self) -> None:
        for profile in ("claude.sonnet.default", "claude.sonnet.default"):
            with self.subTest(profile=profile):
                self._assert_before_staging_refusal(
                    self._wrapper(route_profile=profile, triggers="[]"),
                    "ROUTE_PROFILE", "native-fallback-only",
                )
                packet = self._reason_packet("Operator requested this profile.").replace(
                    "to_model: claude\n", f"to_model: claude\nroute_profile: {profile}\n"
                )
                status, verdict = self._preflight(packet)
                self.assertEqual(status, 3, verdict)
                self.assertIn("native-fallback-only", verdict["refusals"][0]["message"])

    def test_fallback_exclusion_follows_registry_usage(self) -> None:
        profile = "claude.sonnet56.high"
        packet = self._captured_packet(self._wrapper(route_profile=profile, triggers="[]"))
        self.assertEqual(self._preflight(packet)[0], 0)
        registry = self.repo / "shared/registries/profiles.tsv"
        with registry.open() as stream:
            reader = csv.DictReader(stream, delimiter="\t")
            fields, rows = reader.fieldnames, list(reader)
        for row in rows:
            if row["profile_id"] == profile:
                row["usage"] = "native-fallback-only"
        with registry.open("w") as stream:
            writer = csv.DictWriter(stream, fieldnames=fields, delimiter="\t")
            writer.writeheader()
            writer.writerows(rows)
        (self.repo / "staging-attempted").unlink()
        self._assert_before_staging_refusal(
            self._wrapper(route_profile=profile, triggers="[]"),
            "ROUTE_PROFILE", "native-fallback-only",
        )
        status, verdict = self._preflight(packet)
        self.assertEqual(status, 3, verdict)
        self.assertIn("native-fallback-only", verdict["refusals"][0]["message"])

    def test_profile_override_wins_over_explicit_tier(self) -> None:
        packet = self._tier_packet("review").replace("route_tier: review\n", "route_tier: review\nroute_profile: claude.sonnet56.high\n")
        status, verdict = self._preflight(packet)
        self.assertEqual(status, 0, verdict)
        route = next(item for item in verdict["informational"] if item["code"] == "route_resolution")
        self.assertEqual(route["profile_id"], "claude.sonnet56.high")

    def test_review_tier_reports_the_model_selected_for_launch(self) -> None:
        for tier in ("review", '"review"'):
            with self.subTest(tier=tier):
                packet = self._tier_packet(tier)
                status, verdict = self._preflight(packet)
                self.assertEqual(status, 0, verdict)
                self.assertEqual(verdict["decision"], "allow")
                route = next(item for item in verdict["informational"] if item["code"] == "route_resolution")
                self.assertEqual(route["profile_id"], "claude.opus56.max")
                self.assertEqual(route["effective_model"], "claude-opus-5-6")
                self.assertEqual(route["registry_model"], route["effective_model"])
                fields, _ = preflight.context_builder._parse_task_text(packet)
                launch_args = preflight.context_builder.trusted_lane_args_for(
                    self.repo, lane="claude", specialist="build",
                    route_tier=preflight.context_builder.packet_route_tier(fields),
                )
                self.assertEqual(launch_args[launch_args.index("--model") + 1], route["effective_model"])

    def test_codex_tier_reports_the_model_selected_for_launch(self) -> None:
        self._set_runtime_fields(escalate_lane="codex", escalate_profile="codex.sol.ultra")
        for tier, profile, model in (
            ("primary", "codex.sol.high", "gpt-6.3-astra"),
            ("escalate", "codex.sol.ultra", "gpt-6.3-astra"),
        ):
            with self.subTest(tier=tier):
                packet = self._reason_packet(None, primary=True).replace(
                    "to_model: gpt-codex\n", f"to_model: gpt-codex\nroute_tier: {tier}\n"
                )
                status, verdict = self._preflight(packet)
                self.assertEqual(status, 0, verdict)
                route = next(item for item in verdict["informational"] if item["code"] == "route_resolution")
                self.assertEqual(route["profile_id"], profile)
                self.assertEqual(route["effective_model"], model)
                self.assertEqual(route["registry_model"], model)
                fields, _ = preflight.context_builder._parse_task_text(packet)
                launch_args = preflight.context_builder.trusted_lane_args_for(
                    self.repo, lane="codex", specialist="build",
                    route_tier=preflight.context_builder.packet_route_tier(fields),
                )
                self.assertEqual(launch_args[launch_args.index("--model") + 1], model)

    def test_omitted_tier_preserves_legacy_route_report(self) -> None:
        status, verdict = self._preflight(self._tier_packet(None))
        self.assertEqual(status, 0, verdict)
        self.assertEqual(verdict["decision"], "allow")
        route = next(item for item in verdict["informational"] if item["code"] == "route_resolution")
        self.assertEqual(route, {
            "code": "route_resolution", "gate": "required",
            "profile_id": "claude.fable.max", "registry_model": "claude-fable-5-2",
            "effective_model": "claude-fable-5-2", "review_lane": "none",
            "model_override": True,
        })

    def test_invalid_or_wrong_lane_tier_is_refused(self) -> None:
        for tier in ("", '""', "none", "unknown", "primary"):
            with self.subTest(tier=tier):
                status, verdict = self._preflight(self._tier_packet(tier))
                self.assertEqual(status, 3, verdict)
                self.assertEqual(verdict["decision"], "deny")
                self.assertIn("route_tier", verdict["refusals"][0]["message"])

    def test_review_tier_does_not_bypass_override_reason_refusal(self) -> None:
        packet = self._tier_packet("review").replace(
            "model_override_reason: Operator requested the mapped review profile.",
            "model_override_reason: none",
        )
        status, verdict = self._preflight(packet)
        self.assertEqual(status, 3, verdict)
        self.assertEqual(verdict["decision"], "deny")
        self.assertIn("model_override_reason", verdict["refusals"][0]["message"])

    def test_placeholder_reason_is_refused_by_preflight(self) -> None:
        for reason in ("none", "NONE", " none ", '"none"', "' None '"):
            with self.subTest(reason=reason):
                status, verdict = self._preflight(self._reason_packet(reason))
                self.assertEqual(status, 3, verdict)
                self.assertEqual(verdict["decision"], "deny")
                self.assertIn("model_override_reason", verdict["refusals"][0]["message"])

    def test_empty_reason_stays_refused(self) -> None:
        for reason in (None, "", "   ", '""', "' '"):
            with self.subTest(reason=reason):
                packet = self._reason_packet(reason)
                fields, _ = preflight.context_builder._parse_task_text(packet)
                self.assertEqual(self._guards(fields).returncode, 64)
                self.assertEqual(self._preflight(packet)[0], 3)

    def test_explained_override_remains_allowed(self) -> None:
        for reason in ("Primary lane is unavailable.", '"Operator requested a second perspective."',
                       "none of the primary workers are available", "OOM", "IO", "quota",
                       "429 quota", "不可用", "занято"):
            with self.subTest(reason=reason):
                packet = self._reason_packet(reason)
                fields, _ = preflight.context_builder._parse_task_text(packet)
                self.assertEqual(self._guards(fields).returncode, 0)
                status, verdict = self._preflight(packet)
                self.assertEqual(status, 0, verdict)
                route = next(item for item in verdict["informational"] if item["code"] == "route_resolution")
                self.assertTrue(route["model_override"])

    def test_primary_route_does_not_require_reason(self) -> None:
        for reason in (None, "", "none"):
            with self.subTest(reason=reason):
                packet = self._reason_packet(reason, primary=True)
                fields, _ = preflight.context_builder._parse_task_text(packet)
                self.assertEqual(self._guards(fields).returncode, 0)
                self.assertEqual(self._preflight(packet)[0], 0)

    def test_wrapper_explicit_reviewer_makes_override_dispatchable(self) -> None:
        for reviewer in ("gpt-codex", "codex"):
            with self.subTest(reviewer=reviewer):
                packet = self._captured_packet(self._wrapper(review_model=reviewer))
                fields, _ = preflight.context_builder._parse_task_text(packet)
                self.assertEqual(fields["to_model"], "claude")
                self.assertEqual(fields["review_model"], "gpt-codex")
                self.assertEqual(fields["mandatory_review"], "true")
                self.assertEqual(fields["review_triggers"], "[architecture]")
                self.assertNotEqual(author_family_for_lane(fields["to_model"]),
                                    author_family_for_lane(fields["review_model"]))
                guard = self._guards(fields)
                self.assertEqual(guard.returncode, 0, guard.stderr)
                status, verdict = self._preflight(packet)
                self.assertEqual(status, 0, verdict)

    def test_wrapper_refuses_default_same_family_before_emission(self) -> None:
        # Build is normally reviewed by Gemini, including a Gemini override
        # unless the author explicitly chooses another family.
        result = self._wrapper(to_model="gemini")
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("cross-family", result.stdout + result.stderr)
        self.assertIn("REVIEW_MODEL", result.stdout + result.stderr)
        self.assertNotIn("PACKET_BEGIN", result.stdout)
        self.assertEqual(list(self.repo.glob("squad-task.*")), [])

    def test_wrapper_refuses_no_mapped_reviewer_before_emission(self) -> None:
        path = self.repo / "shared/specialist-runtime-map.tsv"
        with path.open(newline="") as stream:
            reader = csv.DictReader(stream, delimiter="\t")
            rows, fieldnames = list(reader), reader.fieldnames
        for row in rows:
            if row["specialist"] == "build":
                row["review_lane"] = "none"
        with path.open("w", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=fieldnames, delimiter="\t")
            writer.writeheader()
            writer.writerows(rows)
        result = self._wrapper(to_model=None)
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("cross-family", result.stdout + result.stderr)
        self.assertNotIn("PACKET_BEGIN", result.stdout)
        # Same missing-map fixture, now with an explicit independent reviewer.
        packet = self._captured_packet(self._wrapper(to_model=None, review_model="claude"))
        fields, _ = preflight.context_builder._parse_task_text(packet)
        self.assertEqual(self._guards(fields).returncode, 0)
        self.assertEqual(self._preflight(packet)[0], 0)

    def test_wrapper_refuses_same_family_explicit_reviewer(self) -> None:
        for author, reviewer in (("claude", "claude"), ("codex", "gpt-codex"),
                                 ("gpt-codex", "codex"), ("gpt-codex", "gpt-codex")):
            with self.subTest(author=author, reviewer=reviewer):
                result = self._wrapper(to_model=author, review_model=reviewer)
                self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
                self.assertIn("cross-family", result.stdout + result.stderr)
                self.assertNotIn("PACKET_BEGIN", result.stdout)

    def test_wrapper_refuses_unknown_or_absent_explicit_reviewer(self) -> None:
        for reviewer in ("unknown", "none"):
            with self.subTest(reviewer=reviewer):
                result = self._wrapper(review_model=reviewer)
                self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
                self.assertIn("review", (result.stdout + result.stderr).lower())
                self.assertNotIn("PACKET_BEGIN", result.stdout)

    def test_wrapper_primary_and_unreviewed_defaults_unchanged(self) -> None:
        for triggers, reviewer in (("[architecture]", "gemini"), ("[]", "none")):
            with self.subTest(triggers=triggers):
                packet = self._captured_packet(self._wrapper(to_model=None, reason=None, triggers=triggers))
                fields, _ = preflight.context_builder._parse_task_text(packet)
                self.assertEqual(fields["to_model"], "gpt-codex")
                self.assertEqual(fields["review_model"], reviewer)
                self.assertEqual(fields["model_override_reason"], "none")
                self.assertEqual(self._guards(fields).returncode, 0)
                self.assertEqual(self._preflight(packet)[0], 0)
        packet = self._captured_packet(self._wrapper(review_model="gpt-codex", triggers="[]"))
        fields, _ = preflight.context_builder._parse_task_text(packet)
        self.assertEqual(fields["mandatory_review"], "false")
        self.assertEqual(fields["review_model"], "none")
        self.assertEqual(self._guards(fields).returncode, 0)

        # Supplying a reviewer cannot make the wrapper's default reason valid.
        packet = self._captured_packet(self._wrapper(review_model="gpt-codex", reason=None))
        fields, _ = preflight.context_builder._parse_task_text(packet)
        self.assertEqual(fields["model_override_reason"], "none")
        self.assertEqual(self._guards(fields).returncode, 64)
        self.assertEqual(self._preflight(packet)[0], 3)


class DispatchGuardObservabilityTests(unittest.TestCase):
    """Exercise sender guards verbatim without admission or task dispatch."""

    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory(prefix="dispatch-guards-")
        self.addCleanup(temporary.cleanup)
        self.repo = Path(temporary.name)
        self.sender = (ROOT / "bin/send-task.sh").read_text(encoding="utf-8")
        self.registry = self.repo / "active-tasks.json"
        self.packet = self.repo / "task.md"

    def _run(self, script: str) -> subprocess.CompletedProcess[str]:
        environment = {
            "PATH": f"{Path(sys.executable).parent}:{os.defpath}",
            "PYTHONDONTWRITEBYTECODE": "1",
            "VAULT_ROOT": str(self.repo),
            "ACTIVE_REGISTRY": str(self.registry),
            "TASK_FILE": str(self.packet),
            "TASK_ID": "TASK-guard-test",
            "WRITE_SCOPE_JSON": '["src/service.py"]',
        }
        return subprocess.run(
            ["/bin/bash", "-c", 'set -euo pipefail\n'
             'die() { printf "%s\\n" "$*" >&2; exit 1; }\n'
             'info() { printf "%s\\n" "$*"; }\n' + script],
            env=environment, capture_output=True, text=True, timeout=10,
            check=False,
        )

    def _conflicts(self) -> subprocess.CompletedProcess[str]:
        start = self.sender.index('if [[ "$WRITE_SCOPE_JSON" != "[]"')
        end = self.sender.index('\nassemble_dispatch_packet', start)
        return self._run(self.sender[start:end])

    def _promotion(self) -> subprocess.CompletedProcess[str]:
        start = self.sender.index('validate_unpromoted_write_scope() {')
        end = self.sender.index('\n# Warn before low disk', start)
        return self._run(self.sender[start:end] + '\nvalidate_unpromoted_write_scope')

    def _capabilities(self) -> subprocess.CompletedProcess[str]:
        start = self.sender.index('validate_task_capabilities() {')
        end = self.sender.index('\nPYEOF\n}', start) + len('\nPYEOF\n}')
        return self._run(self.sender[start:end] + '\nvalidate_task_capabilities "$TASK_FILE" gpt-codex')

    def test_absent_registry_bootstraps_only_when_nothing_has_dispatched(self) -> None:
        # A never-dispatched checkout has no descriptors either, so an absent
        # registry there genuinely measures zero in-flight tasks. Refusing it
        # would deadlock the first dispatch on a fresh clone.
        result = self._conflicts()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("first dispatch on this checkout", result.stdout)

        # Registry lost while prior dispatches exist is the dangerous case and
        # must still refuse loudly: in-flight scopes are genuinely unmeasured.
        self.registry.unlink()
        descriptors = self.registry.parent / "board-dispatch"
        descriptors.mkdir(parents=True, exist_ok=True)
        (descriptors / "prior.json").write_text("{}", encoding="utf-8")
        result = self._conflicts()
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("UNMEASURED", result.stderr)
        self.assertNotIn("no conflicts", result.stdout)

        # Control: a present, empty registry passes and says so.
        self.registry.write_text("{}", encoding="utf-8")
        result = self._conflicts()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("write_scope: no conflicts", result.stdout)

    def test_corrupt_registry_reports_parse_error_not_scope_conflict(self) -> None:
        self.registry.write_text("{broken", encoding="utf-8")
        result = self._conflicts()
        self.assertEqual(result.returncode, 1)
        self.assertIn("registry read failed", result.stderr)
        self.assertIn("JSONDecodeError", result.stderr)
        self.assertNotIn("Resolve in-flight tasks", result.stderr)
        self.registry.write_text(json.dumps({"other": {
            "status": "in-flight", "write_scope": ["src/"]}}), encoding="utf-8")
        result = self._conflicts()
        self.assertEqual(result.returncode, 1)
        self.assertIn("CONFLICT: src/service.py overlaps other scope src/", result.stderr)
        self.assertIn("Resolve in-flight tasks", result.stderr)

    def test_invalid_registry_shapes_report_schema_error(self) -> None:
        for registry in ([], {"other": None}, {"other": {
            "status": "in-flight", "write_scope": "src/"}}):
            with self.subTest(registry=registry):
                self.registry.write_text(json.dumps(registry), encoding="utf-8")
                result = self._conflicts()
                self.assertEqual(result.returncode, 1)
                self.assertIn("registry schema invalid", result.stderr)

    def test_body_evidence_declaration_cannot_promote_ignored_scope(self) -> None:
        subprocess.run(["git", "init", "-q", str(self.repo)], check=True)
        (self.repo / ".gitignore").write_text("ignored/\n", encoding="utf-8")
        frontmatter = "---\nreturn_artifact: result.md\nwrite_scope: [result.md, ignored/proof.md]\n"
        self.packet.write_text(frontmatter + "---\n\nevidence_outputs: [ignored/proof.md]\n", encoding="utf-8")
        result = self._promotion()
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("undeclared git-ignored write_scope", result.stderr)
        self.packet.write_text(frontmatter + "evidence_outputs: [ignored/proof.md]\n---\n", encoding="utf-8")
        result = self._promotion()
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_missing_audit_warns_and_explicit_reference_still_refuses(self) -> None:
        self.packet.write_text("Local code change.\n", encoding="utf-8")
        result = self._capabilities()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("MCP tools/list audit unavailable", result.stderr)
        self.assertIn("UNMEASURED", result.stderr)
        self.packet.write_text("chrono-vault MCP tool recall\n", encoding="utf-8")
        result = self._capabilities()
        self.assertEqual(result.returncode, 1)
        self.assertIn("unverified-mcp-server:chrono-vault", result.stderr)
        logs = self.repo / "_state/audit-logs"
        logs.mkdir(parents=True)
        (logs / "2026-09-15-mcp-audit.md").write_text(
            "- chrono-vault: verified tools=recall\n", encoding="utf-8")
        result = self._capabilities()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("UNMEASURED", result.stderr)


if __name__ == "__main__":
    unittest.main()
