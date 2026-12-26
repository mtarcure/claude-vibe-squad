from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import csv
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import threading
import textwrap
import unittest
from unittest import mock


ROOT = Path(__file__).resolve().parents[3]
PYTHON_DIR = ROOT / "scripts" / "python"
if str(PYTHON_DIR) not in sys.path:
    sys.path.insert(0, str(PYTHON_DIR))

import dispatch_context_builder as dcb  # noqa: E402
import dispatch_preflight as preflight  # noqa: E402
from verification_contract import derive_verification_contract  # noqa: E402
from scripts.python.tests.dispatch_checkout import install_dispatch_assets  # noqa: E402
from scripts.python.tests.ci_host_independence import (  # noqa: E402
    skip_in_host_independent_ci,
)


TASK = (
    ROOT
    / "departments"
    / "coding"
    / "inbox"
    / "TASK-2026-07-23-0905-v2-cutover-build.md"
)
EXPECTED_AUTHORITY_FIELDS = {
    "schema",
    "task_id",
    "attempt_id",
    "generation",
    "run_id",
    "author_family",
    "workload_class",
    "specialist",
    "lane",
    "mode_profile",
    "execution_kind",
    "repo_root",
    "pool_root",
    "canonical_role_path",
    "canonical_role_sha256",
    "lane_overlay_path",
    "lane_overlay_sha256",
    "executable",
    "executable_sha256",
    "lane_args",
    "write_paths",
    "read_scope",
    "depends_on",
    "resources",
    "scheduler_concurrency",
    "scheduler_capacities",
    "scheduler_settled",
    "network_scope",
    "action_scope",
    "budgets",
    "expected_result_path",
    "expected_outbox_path",
    "evidence_outputs",
    "reconciliation_echo",
    "required_phase_ids",
    "verification_kinds",
    "operator_gates",
    "packet_sha256",
    "plan_sha256",
    "verification_contract_sha256",
    "selected_model_sha256",
    "profile_bundle_sha256",
    "capability_surface_sha256",
    "auth_class",
    "lane_policy_row_sha256",
    "memory_context",
    "active_board_tasks",
    "created_at",
    "expires_at",
    "nonce",
}


# Each work type now routes once per lane. Exercise the shadowing regression
# independently by putting two profiles on a lane in a disposable runtime map.
# These choices span model changes, effort-only changes and explicit budget tiers.
SHADOWED_BINDINGS = tuple(
    (kind, tier, lane, requested, primary)
    for kind in dcb.WORK_TYPES
    for tier in ("backup", "escalate", "review", "throughput")
    for lane, requested, primary in (
        ("codex", "codex.sol.ultra", "codex.sol.high"),
        ("codex", "codex.astra.max", "codex.sol.high"),
        ("claude", "claude.fable.max", "claude.fable.xhigh"),
        ("claude", "claude.opus56.max", "claude.fable.max"),
        ("claude", "claude.mythos52.max", "claude.opus56.high"),
        ("gemini", "gemini.neon.high", "gemini.neon.medium"),
        ("gemini", "gemini.helium.high", "gemini.neon.high"),
    )
)


class ExplicitRouteTierTests(unittest.TestCase):
    def test_throughput_only_lane_requires_explicit_tier(self) -> None:
        changes = dict(primary_lane="codex", primary_profile="codex.sol.high",
                       throughput_lane="gemini", throughput_profile="gemini.neon.medium")
        row = {**dcb._runtime_row(ROOT, "light"), **changes}
        self.assertEqual(row["throughput_lane"], "gemini")
        with self.assertRaisesRegex(dcb.DispatchContextError, "does not select a gemini profile"):
            dcb._selected_profile(row, "gemini")
        self.assertEqual(
            dcb._selected_profile(row, "gemini", route_tier="throughput"),
            "gemini.neon.medium",
        )
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaisesRegex(dcb.DispatchContextError, "does not select a gemini profile"):
                self._build_binding(Path(directory), "light", None, "gemini", changes=changes)
        with tempfile.TemporaryDirectory() as directory:
            root, _packet, authority = self._build_binding(
                Path(directory), "light", "throughput", "gemini", changes=changes
            )
            guard = self._supervisor_profile_guard(root, authority)
            self.assertEqual(guard["controller_model_sha256"], authority["selected_model_sha256"])
            self.assertEqual(
                tuple(authority["lane_args"]),
                dcb._trusted_lane_args("gemini", dcb._profile_row(
                    ROOT, lane="gemini", profile_id="gemini.neon.medium"
                )),
            )


    def test_codex_lane_args_never_wait_for_an_approval(self) -> None:
        profile = dcb._profile_row(ROOT, lane="codex", profile_id="codex.sol.high")
        args = dcb._trusted_lane_args("codex", profile)
        pairs = list(zip(args, args[1:]))
        self.assertIn(("-c", 'approval_policy="never"'), pairs)
        # The effort pin stays last: other tests and the supervisor read args[-2:].
        self.assertEqual(args[-2:], ("-c", 'model_reasoning_effort="high"'))
        for lane in ("claude", "gemini", "grok"):
            other = dcb._trusted_lane_args(lane, {"model_id": "m", "effort": "high"})
            self.assertNotIn('approval_policy="never"', other)

    def test_model_table_is_cut_and_holds_medium_rows(self) -> None:
        with (ROOT / "shared/registries/profiles.tsv").open() as stream:
            table = {row["profile_id"]: row for row in csv.DictReader(stream, delimiter="\t")}
        self.assertEqual(len(table), 25)
        self.assertEqual(list(table), sorted(table))
        for profile_id in ("claude.opus56.medium", "claude.sonnet56.medium", "gemini.neon.medium",
                           "gemini.helium.medium", "codex.astra.default"):
            self.assertEqual(table[profile_id]["effort"], "medium", profile_id)
        # Anthropic: start Fable at high; without this row "normal" ran it at xhigh.
        self.assertEqual(table["claude.fable.high"]["effort"], "high")
        # The owner asked for these two by name (December 20 and 22).
        self.assertLessEqual({"claude.mythos52.max", "gemini.helium.xhigh"}, set(table))
        for retired in ("gpt-daybreak", "claude-mythos-5-1", "claude-opus-5-5", "claude-sonnet-5-5",
                        "gemini-3.8-flash", "gemini-4-argon", "gemini-4-hydrogen", "gpt-6-luna",
                        "grok-4.5", "grok-4.6"):
            named = [p for p, row in table.items() if row["model_id"].startswith(retired)]
            self.assertEqual(named, [], retired)
        self.assertNotIn("claude-opus-5", {row["model_id"] for row in table.values()})
        with (ROOT / "shared/specialist-runtime-map.tsv").open() as stream:
            for row in csv.DictReader(stream, delimiter="\t"):
                for tier in ("primary", "backup", "escalate", "review", "throughput"):
                    cell = row[f"{tier}_profile"]
                    if cell != "none":
                        with self.subTest(specialist=row["specialist"], tier=tier):
                            self.assertIn(cell, table)
                            self.assertEqual(table[cell]["lane"], row[f"{tier}_lane"])

    def test_effort_comparison_detects_codex_high_max_difference(self) -> None:
        args = {}
        for effort, profile_id in (("high", "codex.sol.high"), ("max", "codex.astra.max")):
            profile = dcb._profile_row(ROOT, lane="codex", profile_id=profile_id)
            args[effort] = dcb._trusted_lane_args("codex", profile)
            self.assertEqual(args[effort][-2:], (
                "-c", f'model_reasoning_effort="{effort}"'
            ))
        self.assertEqual(args["high"][:-1], args["max"][:-1])
        self.assertNotEqual(args["high"], args["max"])

    def test_escalate_launch_effort_equals_selected_profile_effort(self) -> None:
        # Regression guard for the harness bug where a static codex adapter/overlay pin
        # of model_reasoning_effort shadowed the selected profile. The launch args are
        # the single source of effort truth and must render the escalate profile's
        # effort even if it is different from the primary effort.
        specialist = "build"
        row = dict(dcb._runtime_row(ROOT, specialist),
                   escalate_lane="codex", escalate_profile="codex.sol.ultra")
        profile_id = dcb._selected_profile(row, "codex", route_tier="escalate")
        self.assertEqual(profile_id, "codex.sol.ultra")
        profile = dcb._profile_row(ROOT, lane="codex", profile_id=profile_id)
        self.assertEqual(profile["effort"], "ultra")
        with mock.patch.object(dcb, "_runtime_row", return_value=row):
            args = dcb.trusted_lane_args_for(
                ROOT, lane="codex", specialist=specialist, route_tier="escalate"
            )
        self.assertEqual(
            args[-2:], ("-c", f'model_reasoning_effort="{profile["effort"]}"')
        )

    def test_known_shadowed_bindings(self) -> None:
        self.assertEqual(len(SHADOWED_BINDINGS), 112)
        self.assertEqual({case[0] for case in SHADOWED_BINDINGS}, set(dcb.WORK_TYPES))
        self.assertEqual(sum(case[1] == "review" for case in SHADOWED_BINDINGS), 28)
        for specialist, tier, lane, expected, previous in SHADOWED_BINDINGS:
            with self.subTest(specialist=specialist, tier=tier):
                # An earlier matching tier must not shadow the explicit one.
                row = {"primary_lane": lane, "primary_profile": previous,
                       f"{tier}_lane": lane, f"{tier}_profile": expected}
                self.assertEqual(dcb._selected_profile(row, lane), previous)
                self.assertEqual(
                    dcb._selected_profile(row, lane, route_tier=tier), expected
                )


    def test_all_declared_bindings_and_legacy_defaults(self) -> None:
        with (ROOT / "shared/specialist-runtime-map.tsv").open() as stream:
            rows = list(csv.DictReader(stream, delimiter="\t"))
        count = 0
        divergences = []
        model_changes = 0
        for row in rows:
            for tier in ("primary", "backup", "escalate", "review", "throughput"):
                lane, profile_id = row[f"{tier}_lane"], row[f"{tier}_profile"]
                if not profile_id or profile_id == "none":
                    continue
                count += 1
                with self.subTest(specialist=row["specialist"], tier=tier):
                    # Independent default rule: budget routes need an explicit tier.
                    legacy_id = next(
                        (row[f"{prefix}_profile"]
                        for prefix in ("primary", "backup", "escalate", "review")
                        if row[f"{prefix}_lane"] == lane
                        and row[f"{prefix}_profile"] not in ("", "none")),
                        None,
                    )
                    expected = dcb._profile_row(ROOT, lane=lane, profile_id=profile_id)
                    selections = [(tier, profile_id, expected)]
                    if legacy_id is None:
                        with self.assertRaises(dcb.DispatchContextError):
                            dcb._selected_profile(row, lane)
                        for resolver in (dcb.trusted_lane_args_for, dcb.selected_model_sha256_for):
                            with self.assertRaises(dcb.DispatchContextError):
                                resolver(ROOT, lane=lane, specialist=row["specialist"])
                    else:
                        legacy = dcb._profile_row(ROOT, lane=lane, profile_id=legacy_id)
                        selections.append((None, legacy_id, legacy))
                    for requested, selected_id, selected in selections:
                        self.assertEqual(
                            dcb._selected_profile(row, lane, route_tier=requested), selected_id
                        )
                        kwargs = dict(lane=lane, specialist=row["specialist"], route_tier=requested)
                        self.assertEqual(
                            dcb.trusted_lane_args_for(ROOT, **kwargs),
                            # `security` is the only Grok-routed role without web search.
                            dcb._trusted_lane_args(
                                lane, selected, web_search=row["specialist"] != "security"),
                        )
                        self.assertEqual(
                            dcb.selected_model_sha256_for(ROOT, **kwargs),
                            hashlib.sha256(dcb._canonical_json(
                                {"profile_id": selected_id, "profile": selected}
                            )).hexdigest(),
                        )
                    if legacy_id is not None and legacy_id != profile_id:
                        divergences.append((row["specialist"], tier, lane, profile_id, legacy_id))
                        model_changes += legacy["model_id"] != expected["model_id"]
        self.assertEqual((len(rows), count, model_changes), (4, 16, 0))
        self.assertEqual(divergences, [])

    @staticmethod
    def _build_binding(base: Path, specialist: str, tier: str | None, lane: str, profile: str | None = None,
                       aperture: str | None = None, changes: dict[str, str] | None = None):
        row = {**dcb._runtime_row(ROOT, specialist), **(changes or {})}
        root, packet = DispatchContextBuilderTests()._fake_repo_for_lane(
            base, lane=lane, model=dcb.LANE_TO_MODEL[lane],
            specialist=specialist, source_namespace=row["source_namespace"],
        )
        with (root / "shared/specialist-runtime-map.tsv").open("w") as stream:
            writer = csv.DictWriter(stream, fieldnames=list(row), delimiter="\t")
            writer.writeheader()
            writer.writerow(row)
        (root / "shared/registries/profiles.tsv").write_text(
            (ROOT / "shared/registries/profiles.tsv").read_text()
        )
        if tier is not None:
            packet.write_text(packet.read_text().replace(
                "mode: modeless\n", f"mode: modeless\nroute_tier: {tier}\n"
            ))
        if aperture is not None:
            packet.write_text(packet.read_text().replace(
                "mode: modeless\n", f"mode: modeless\nmemory_aperture: {aperture}\n"
            ))
        if profile is not None:
            packet.write_text(packet.read_text().replace(
                "mode: modeless\n", f"mode: modeless\nroute_profile: {profile}\n"
                "model_override_reason: Operator requested this model profile.\n"
            ))
        with mock.patch.dict(dcb.LANE_CLI_PATHS, {lane: Path("/bin/sh")}):
            context = dcb.build_context(
                root, packet, attempt_id="d-" + "7" * 32, generation=1,
                now=1_784_800_000, nonce="8" * 64,
            )
        return root, packet, context["authority"]

    @staticmethod
    def _supervisor_profile_guard(root: Path, authority: dict):
        # Execute the actual packet/hash/profile admission block, ending before
        # any launch or action-scope work. No supervisor process is started.
        import verification_contract as vc
        source = (ROOT / "bin/board-supervisor.sh").read_text()
        start = source.index('board_dispatch_context = trusted_context and execution_kind == "lane"')
        end = source.index('if (\n    not isinstance(authority["action_scope"], list)', start)

        def deny(reason):
            raise ValueError(reason)

        namespace = {
            "trusted_context": True, "execution_kind": "lane",
            "authority": authority, "repo_path": root,
            "lane": authority["lane"], "specialist": authority["specialist"],
            "task_id": authority["task_id"], "re": re, "deny": deny,
            "sha256_file": dcb._sha256_file,
            "read_yaml_frontmatter": vc.read_yaml_frontmatter,
            "validate_verification_contract": vc.validate_verification_contract,
            "verification_contract_sha256": vc.verification_contract_sha256,
            "ContractError": vc.ContractError,
            "DispatchContextError": dcb.DispatchContextError,
            "packet_route_tier": dcb.packet_route_tier,
            "parse_task_packet": dcb.parse_task_packet,
            "packet_profile_id": dcb.packet_profile_id,
            "_runtime_row": dcb._runtime_row,
            "trusted_lane_args_for": dcb.trusted_lane_args_for,
            "selected_model_sha256_for": dcb.selected_model_sha256_for,
            "lane_policy_evidence_for": dcb.lane_policy_evidence_for,
        }
        exec(compile(source[start:end], "supervisor-profile-guard", "exec"), namespace)
        return namespace

    def test_builder_and_supervisor_agree_for_every_shadowed_binding(self) -> None:
        for specialist, tier, lane, profile_id, previous in SHADOWED_BINDINGS:
            with self.subTest(specialist=specialist, tier=tier), tempfile.TemporaryDirectory() as directory:
                changes = {"primary_lane": lane, "primary_profile": previous,
                           f"{tier}_lane": lane, f"{tier}_profile": profile_id}
                root, _packet, authority = self._build_binding(
                    Path(directory), specialist, tier, lane, changes=changes
                )
                profile = dcb._profile_row(ROOT, lane=lane, profile_id=profile_id)
                expected_hash = hashlib.sha256(dcb._canonical_json(
                    {"profile_id": profile_id, "profile": profile}
                )).hexdigest()
                self.assertEqual(authority["selected_model_sha256"], expected_hash)
                self.assertEqual(tuple(authority["lane_args"]), dcb._trusted_lane_args(lane, profile))
                # build_context's first selection feeds the plan, separately
                # from its argument and model-pin helper calls.
                plan = {
                    "schema": "board-dispatch-plan/v1",
                    **{key: authority[key] for key in (
                        "task_id", "attempt_id", "generation", "lane",
                        "write_paths", "read_scope", "expected_result_path",
                    )},
                    "profile": profile_id,
                }
                self.assertEqual(authority["plan_sha256"], hashlib.sha256(dcb._canonical_json(plan)).hexdigest())
                guard = self._supervisor_profile_guard(root, authority)
                self.assertEqual(guard["controller_model_sha256"], expected_hash)
                self.assertEqual(guard["controller_lane_args"], tuple(authority["lane_args"]))
                self.assertEqual(set(authority), EXPECTED_AUTHORITY_FIELDS)

    def test_grok_builder_and_supervisor_agree_on_web_search(self) -> None:
        # The fake repo has no role briefs, and an unreadable brief counts as blind,
        # so each case states the answer. The memory setting must not change it.
        for blind in (False, True):
            for aperture in ("none", "default", "cold"):
                with self.subTest(blind=blind, aperture=aperture), \
                        tempfile.TemporaryDirectory() as directory, \
                        mock.patch.object(dcb, "role_requires_blind_discovery", return_value=blind):
                    root, _packet, authority = self._build_binding(
                        Path(directory), "light", "escalate", "grok", aperture=aperture
                    )
                    self.assertEqual(authority["memory_context"]["aperture"], aperture)
                    self.assertEqual("--disable-web-search" in authority["lane_args"], blind)
                    self.assertNotIn("--no-subagents", authority["lane_args"])
                    guard = self._supervisor_profile_guard(root, authority)
                    self.assertEqual(guard["controller_lane_args"], tuple(authority["lane_args"]))
                    if blind:  # a launch that claims web search anyway is refused
                        forged = dict(authority, lane_args=[
                            a for a in authority["lane_args"] if a != "--disable-web-search"
                        ])
                        with self.assertRaisesRegex(ValueError, "lane arguments"):
                            self._supervisor_profile_guard(root, forged)

    def test_primary_positive_control_and_quoted_review(self) -> None:
        for tier in (None, "primary", "review", "'review'", '\"review\"'):
            with self.subTest(tier=tier), tempfile.TemporaryDirectory() as directory:
                lane = "codex" if tier in (None, "primary") else "gemini"
                root, _packet, authority = self._build_binding(
                    Path(directory), "build", tier, lane
                )
                guard = self._supervisor_profile_guard(root, authority)
                self.assertEqual(guard["controller_model_sha256"], authority["selected_model_sha256"])
                profile_id = "codex.sol.high" if lane == "codex" else "gemini.neon.high"
                profile = dcb._profile_row(ROOT, lane=lane, profile_id=profile_id)
                self.assertEqual(tuple(authority["lane_args"]), dcb._trusted_lane_args(lane, profile))

    def test_profile_override_builder_and_supervisor_agree(self) -> None:
        for profile_id in (None, "claude.opus56.max", "claude.sonnet56.high"):
            with self.subTest(profile=profile_id), tempfile.TemporaryDirectory() as directory:
                root, packet, authority = self._build_binding(
                    Path(directory), "build", None, "claude", profile_id
                )
                expected = dcb._profile_row(ROOT, lane="claude", profile_id=profile_id or "claude.opus56.high")
                guard = self._supervisor_profile_guard(root, authority)
                self.assertEqual(guard["controller_model_sha256"], authority["selected_model_sha256"])
                self.assertEqual(guard["controller_lane_args"], dcb._trusted_lane_args("claude", expected))
                self.assertEqual(tuple(authority["lane_args"]), guard["controller_lane_args"])
                # Keep the packet authenticated while independently testing both equality guards.
                for field, wrong, message in (
                    ("lane_args", ["--model", "wrong"], "lane arguments"),
                    ("selected_model_sha256", "0" * 64, "selected model"),
                ):
                    with self.subTest(field=field), self.assertRaisesRegex(ValueError, message):
                        self._supervisor_profile_guard(root, {**authority, field: wrong})

    def test_profile_override_supervisor_refuses_invalid_authenticated_packet(self) -> None:
        for profile in ("codex.sol.high", "claude.unknown"):
            with self.subTest(profile=profile), tempfile.TemporaryDirectory() as directory:
                root, packet, authority = self._build_binding(Path(directory), "build", None, "claude")
                packet.write_text(packet.read_text().replace("mode: modeless\n", f"mode: modeless\nroute_profile: {profile}\n"))
                authority["packet_sha256"] = dcb._sha256_file(packet)
                with self.assertRaisesRegex(ValueError, "trusted launch profile cannot be resolved"):
                    self._supervisor_profile_guard(root, authority)
                with self.assertRaises(dcb.DispatchContextError):
                    self._build_binding(Path(directory) / "invalid", "build", None, "claude", profile)

    def test_native_fallback_profiles_are_refused_by_builder_and_supervisor(self) -> None:
        with (ROOT / "shared/registries/profiles.tsv").open() as stream:
            profiles = {row["profile_id"]: row for row in csv.DictReader(stream, delimiter="\t")}
        for profile_id in ("claude.sonnet.default", "claude.sonnet.default"):
            with self.subTest(profile=profile_id), tempfile.TemporaryDirectory() as directory:
                root, packet, authority = self._build_binding(
                    Path(directory), "build", None, "claude", "claude.sonnet56.high"
                )
                profile = profiles[profile_id]
                packet.write_text(packet.read_text().replace("claude.sonnet56.high", profile_id))
                authority.update(
                    packet_sha256=dcb._sha256_file(packet),
                    lane_args=list(dcb._trusted_lane_args("claude", profile)),
                    selected_model_sha256=hashlib.sha256(dcb._canonical_json(
                        {"profile_id": profile_id, "profile": profile}
                    )).hexdigest(),
                )
                # Arguments, packet hash and model hash all agree with the refused profile.
                with self.assertRaisesRegex(ValueError, "native-fallback-only"):
                    self._supervisor_profile_guard(root, authority)
                with self.assertRaisesRegex(dcb.DispatchContextError, "native-fallback-only"):
                    self._build_binding(Path(directory) / "invalid", "build", None, "claude", profile_id)

    def test_supervisor_requires_reason_even_when_override_hashes_match(self) -> None:
        for lane, profile_id in (("codex", "codex.sol.ultra"), ("claude", "claude.sonnet56.high")):
            for reason in (None, "none", '"none"', "...", ""):
                with self.subTest(lane=lane, reason=reason), tempfile.TemporaryDirectory() as directory:
                    root, packet, authority = self._build_binding(
                        Path(directory), "build", None, lane, profile_id
                    )
                    self._supervisor_profile_guard(root, authority)
                    reason_line = "model_override_reason: Operator requested this model profile.\n"
                    packet.write_text(packet.read_text().replace(
                        reason_line, "" if reason is None else f"model_override_reason: {reason}\n"
                    ))
                    authority["packet_sha256"] = dcb._sha256_file(packet)
                    with self.assertRaisesRegex(ValueError, "explanatory model_override_reason"):
                        self._supervisor_profile_guard(root, authority)
                    fields, _ = dcb.parse_task_packet(packet)
                    with self.assertRaisesRegex(dcb.DispatchContextError, "explanatory model_override_reason"):
                        dcb.packet_profile_id(root, dcb._runtime_row(root, "build"), lane, fields)

    def test_supervisor_and_builder_reject_nested_profile_quotes(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root, packet, authority = self._build_binding(
                Path(directory), "build", None, "claude", "claude.sonnet56.high"
            )
            original = packet.read_text()
            for spelling in ('"claude.sonnet56.high"', "'claude.sonnet56.high'", '\"\'claude.sonnet56.high\'\"'):
                with self.subTest(spelling=spelling):
                    packet.write_text(original.replace("route_profile: claude.sonnet56.high", f"route_profile: {spelling}"))
                    authority["packet_sha256"] = dcb._sha256_file(packet)
                    if spelling == '\"\'claude.sonnet56.high\'\"':
                        with self.assertRaisesRegex(ValueError, "profile registry id"):
                            self._supervisor_profile_guard(root, authority)
                        fields, _ = dcb.parse_task_packet(packet)
                        with self.assertRaisesRegex(dcb.DispatchContextError, "profile registry id"):
                            dcb.packet_profile_id(root, dcb._runtime_row(root, "build"), "claude", fields)
                    else:
                        guard = self._supervisor_profile_guard(root, authority)
                        self.assertEqual(guard["controller_model_sha256"], authority["selected_model_sha256"])

    def test_profile_override_keeps_tier_guards(self) -> None:
        row = dcb._runtime_row(ROOT, "build")
        with self.assertRaisesRegex(dcb.DispatchContextError, "route_tier"):
            dcb._selected_profile(row, "claude", route_tier="primary", route_profile="claude.sonnet56.high")
        self.assertIsNone(dcb.packet_route_profile({}))
        for raw in (None, "", "none", "[]", [], {}, True, 1, "claude.sonnet56.high\ncontinued"):
            with self.subTest(raw=raw), self.assertRaises(dcb.DispatchContextError):
                dcb.packet_route_profile({"route_profile": raw})

    def test_invalid_tiers_and_unbound_routes_fail_closed(self) -> None:
        self.assertIsNone(dcb.packet_route_tier({}))
        for raw in (None, "", "none", "null", "Review", "escalation", "[]", [], {}, True, 1):
            with self.subTest(raw=raw), self.assertRaises(dcb.DispatchContextError):
                dcb.packet_route_tier({"route_tier": raw})
        row = {"primary_lane": "codex", "primary_profile": "codex.sol.high",
               "review_lane": "claude", "review_profile": "claude.opus56.max"}
        for tier, lane in (("review", "codex"), ("backup", "codex"), ("throughput", "codex"), ("typo", "codex")):
            with self.subTest(tier=tier), self.assertRaises(dcb.DispatchContextError):
                dcb._selected_profile(row, lane, route_tier=tier)
        for value in (None, "", "none"):
            with self.subTest(profile=value), self.assertRaises(dcb.DispatchContextError):
                dcb._selected_profile({**row, "review_profile": value}, "claude", route_tier="review")

    def test_invalid_packet_tier_is_rejected_by_builder(self) -> None:
        for tier in ("", "none", "null", "[]", "true", "Review", "review"):
            with self.subTest(tier=tier), tempfile.TemporaryDirectory() as directory:
                with self.assertRaisesRegex(dcb.DispatchContextError, "route_tier"):
                    self._build_binding(Path(directory), "build", tier, "codex")
        # A real heightened row still has no throughput slot to select.
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaisesRegex(dcb.DispatchContextError, "route_tier"):
                self._build_binding(Path(directory), "security", "throughput", "codex")

    def test_explicit_tier_keeps_registry_lane_and_model_checks(self) -> None:
        row = {"review_lane": "claude", "review_profile": "missing-profile"}
        for profile in ("missing-profile", "codex.sol.high"):
            row["review_profile"] = profile
            with mock.patch.object(dcb, "_runtime_row", return_value=row):
                for resolver in (dcb.selected_model_sha256_for, dcb.trusted_lane_args_for):
                    with self.subTest(profile=profile, resolver=resolver.__name__), self.assertRaises(dcb.DispatchContextError):
                        resolver(ROOT, lane="claude", specialist="test", route_tier="review")

    def test_supervisor_rejects_substitution_and_packet_tampering(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root, packet, authority = self._build_binding(
                Path(directory), "media", "review", "claude",
                changes={"backup_lane": "claude", "backup_profile": "claude.fable.max"},
            )
            self._supervisor_profile_guard(root, authority)
            for field, value, reason in (
                ("lane_args", list(dcb.trusted_lane_args_for(root, lane="claude", specialist="media")), "lane arguments"),
                ("selected_model_sha256", dcb.selected_model_sha256_for(root, lane="claude", specialist="media"), "selected model"),
                ("lane_policy_row_sha256", "0" * 64, "auth policy"),
            ):
                with self.subTest(field=field), self.assertRaisesRegex(ValueError, reason):
                    self._supervisor_profile_guard(root, {**authority, field: value})
            original = packet.read_text()
            packet.write_text(original.replace("route_tier: review", "route_tier: backup"))
            with self.assertRaisesRegex(ValueError, "packet content"):
                self._supervisor_profile_guard(root, authority)
            # Even with a matching packet hash, stale review args cannot attest
            # a packet requesting backup; invalid tier values also fail closed.
            for tier in ("backup", "none", "[]", "true", "null", ""):
                packet.write_text(original.replace("route_tier: review", f"route_tier: {tier}"))
                updated = {**authority, "packet_sha256": dcb._sha256_file(packet)}
                with self.subTest(tier=tier), self.assertRaisesRegex(ValueError, "lane arguments|profile cannot be resolved"):
                    self._supervisor_profile_guard(root, updated)


class DispatchContextBuilderTests(unittest.TestCase):
    @staticmethod
    def _supervisor_scope_guard(authority: dict) -> subprocess.CompletedProcess[str]:
        # Execute the actual guard without starting a supervisor or model CLI.
        source = (ROOT / "bin/board-supervisor.sh").read_text(encoding="utf-8")
        start = source.index('write_paths = authority["write_paths"]')
        end = source.index("launch_timeout = 180.0", start)
        guard = source[start:end]
        program = (
            "import json, sys\n"
            "authority = json.loads(sys.argv[1])\n"
            "def deny(reason):\n"
            "    print(reason)\n"
            "    raise SystemExit(74)\n"
            + guard + "\nprint('supervisor scope guard: allow')\n"
        )
        return subprocess.run(
            [sys.executable, "-c", program, json.dumps(authority)],
            capture_output=True, text=True, timeout=10,
        )

    def test_empty_scope_survives_preflight_context_and_supervisor_guard(self) -> None:
        for specialist in dcb.WORK_TYPES:
            for scope, typed in (("[]", False), ("[]", True), ("[_state/canary/]", False)):
                with self.subTest(specialist=specialist, scope=scope, typed=typed):
                    with tempfile.TemporaryDirectory() as directory:
                        lane = "claude" if specialist == "light" else "codex"
                        model = "claude" if lane == "claude" else "gpt-codex"
                        root, packet = self._fake_repo_for_lane(
                            Path(directory), lane=lane, model=model,
                            specialist=specialist,
                        )
                        packet.write_text(packet.read_text().replace(
                            "write_scope: [_state/canary/]", f"write_scope: {scope}"
                        ))
                        if typed:
                            from scripts.python.tests.test_review_enforcement import TypedReviewContractTests
                            fields, _ = dcb.parse_task_packet(packet)
                            entry = TypedReviewContractTests.entry(specialist)
                            entry["verification_contract"]["task_id"] = fields["id"]
                            entry["verification_contract_sha256"] = hashlib.sha256(
                                dcb._canonical_json(entry["verification_contract"])
                            ).hexdigest()
                            fields.update({key: value for key, value in TypedReviewContractTests.fields(entry).items()
                                           if key != "id"})
                            packet.write_text("---\n" + "\n".join(
                                f"{key}: {value}" for key, value in fields.items()
                            ) + "\n---\n\nReview the frozen subject.\n")
                        verdict = preflight.evaluate_packet(root, packet)
                        self.assertEqual(verdict.exit_code, 0, verdict.as_dict())
                        with mock.patch.dict(dcb.LANE_CLI_PATHS, {lane: Path("/bin/sh")}):
                            context = dcb.build_context(
                                root, packet, attempt_id="d-" + "9" * 32,
                                generation=1,
                            )
                        authority = context["authority"]
                        self.assertEqual(authority["write_paths"],
                                         [] if scope == "[]" else ["_state/canary"])
                        self.assertIn(str(packet.relative_to(root)), authority["read_scope"])
                        self.assertEqual(authority["expected_result_path"], "_state/canary/result.md")
                        result = self._supervisor_scope_guard(authority)
                        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                        worktree = Path(directory) / "worker"
                        artifact = worktree / authority["expected_result_path"]
                        artifact.parent.mkdir(parents=True)
                        artifact.write_text("Read-only inspection result.\n")
                        outbox = worktree / authority["expected_outbox_path"]
                        outbox.parent.mkdir(parents=True, exist_ok=True)
                        outbox.write_text(
                            "---\n"
                            f"id: {authority['task_id']}-response\n"
                            f"in_response_to: {authority['task_id']}\n"
                            f"from: {model}\n"
                            "to: chrono\ntype: RESULT\nstatus: complete\n"
                            f"return_artifact: {authority['expected_result_path']}\n"
                            "---\n\nRead-only inspection completed.\n"
                        )
                        receipt = dcb.bridge_worktree_outputs(root, worktree, authority)
                        self.assertTrue(receipt["artifact_published"])
                        self.assertTrue(receipt["envelope_published"])
                        self.assertEqual((root / authority["expected_result_path"]).read_text(),
                                         "Read-only inspection result.\n")

    def test_empty_logical_scope_seals_only_exact_delivery_paths(self) -> None:
        from dataclasses import replace
        from scripts.python.tests.test_runtime_envelope import claims
        from runtime_envelope import EnvelopeError, seal_runtime_envelope

        source = (ROOT / "bin/board-supervisor.sh").read_text()
        start = source.index('    worker_write_scope = tuple(worker_scope_path')
        end = source.index('    claims = RuntimeEnvelopeClaims(', start)
        import textwrap
        block = textwrap.dedent(source[start:end])
        for scope in ([], ["out"]):
            with self.subTest(scope=scope):
                authority = {"write_paths": scope, "read_scope": [],
                             "expected_result_path": "out/result.md",
                             "expected_outbox_path": "out/response.md"}
                namespace = {"authority": authority,
                             "worker_scope_path": lambda path: "/repo/" + path}
                exec(compile(block, "supervisor-worker-scope", "exec"), namespace)
                writes = namespace["worker_write_scope"]
                expected = ("/repo/out",) if scope else (
                    "/repo/out/result.md", "/repo/out/response.md")
                self.assertEqual(writes, expected)
                self.assertEqual(authority["write_paths"], scope)
                bound = replace(claims(), write_scope=writes)
                seal_runtime_envelope(bound, b"test-signing-key")
                with self.assertRaisesRegex(EnvelopeError, "outside the authorized"):
                    seal_runtime_envelope(
                        replace(bound, expected_result_path="/repo/unrelated.md"),
                        b"test-signing-key",
                    )

    def test_supervisor_scope_guard_retains_type_checks(self) -> None:
        for write_paths, read_scope in (
            (None, ["packet.md"]), ("[]", ["packet.md"]), ([1], ["packet.md"]),
            ([], None), ([], "packet.md"), ([], [1]),
        ):
            with self.subTest(write_paths=write_paths, read_scope=read_scope):
                result = self._supervisor_scope_guard(
                    {"write_paths": write_paths, "read_scope": read_scope}
                )
                self.assertEqual(result.returncode, 74, result.stdout + result.stderr)
                self.assertIn("invalid logical read/write scopes", result.stdout)

    def test_supervisor_keeps_exact_packet_read_requirement(self) -> None:
        source = (ROOT / "bin/board-supervisor.sh").read_text(encoding="utf-8")
        start = source.index("    packet_scope_pattern = re.compile(")
        end = source.index("    packet_path = repo_path / packet_scope_entries[0]", start)
        guard = compile(textwrap.dedent(source[start:end]), "supervisor-packet-read-guard", "exec")
        task_id = "TASK-2026-09-07-0001-read-control"
        packet = f"departments/coding/inbox/{task_id}.md"

        def deny(reason: str) -> None:
            raise ValueError(reason)

        for reads in ([], ["other.md"], [packet, packet]):
            with self.subTest(reads=reads):
                with self.assertRaisesRegex(ValueError, "must name the exact inbox packet"):
                    exec(guard, {"re": re, "task_id": task_id,
                                 "authority": {"read_scope": reads}, "deny": deny})
        exec(guard, {"re": re, "task_id": task_id,
                     "authority": {"read_scope": [packet]}, "deny": deny})

    def test_context_admission_requires_return_artifact_by_both_names(self) -> None:
        base_fields = {
            "source_namespace": "shared",
            "run_id": "RUN-RETURN-ARTIFACT",
            "mode": "modeless",
        }
        for raw in (None, "", "''", '\"\"'):
            with self.subTest(raw=raw):
                fields = dict(base_fields)
                if raw is not None:
                    fields["return_artifact"] = raw
                with self.assertRaisesRegex(
                    dcb.DispatchContextError,
                    r"return_artifact.*expected_result_path",
                ):
                    dcb.require_packet_fields(fields)

        dcb.require_packet_fields(
            {**base_fields, "return_artifact": "_state/result.md"}
        )

    def test_send_task_dry_run_refuses_missing_or_empty_return_artifact(self) -> None:
        task_id = "TASK-2026-08-27-2230-returnartifacttest"
        artifact = f"departments/coding/outbox/{task_id}-response.md"

        with tempfile.TemporaryDirectory() as directory:
            fixture_root = Path(directory)
            install_dispatch_assets(fixture_root)
            packet = fixture_root / "packet.md"

            def dispatch(
                return_artifact_row: str | None,
            ) -> subprocess.CompletedProcess[str]:
                rows = [
                    "---",
                    f"id: {task_id}",
                    "run_id: RUN-RETURN-ARTIFACT-DRY-RUN",
                    "to_model: gpt-codex",
                    "specialist: build",
                    "risk: []",
                    "source_namespace: shared",
                    "mode: modeless",
                    "result_type: normal",
                    f"write_scope: [{artifact}]",
                    "parallel_safe: false",
                    "direct_lane_work_allowed: true",
                    "reviews: none",
                    "mandatory_review: false",
                    "review_triggers: []",
                    "review_model: none",
                ]
                if return_artifact_row is not None:
                    rows.append(return_artifact_row)
                rows.extend(("---", "", "Dry-run admission fixture.", ""))
                packet.write_text("\n".join(rows), encoding="utf-8")
                return subprocess.run(
                    [
                        "bash",
                        str(ROOT / "bin" / "send-task.sh"),
                        str(packet),
                        "--dry-run",
                    ],
                    cwd=fixture_root,
                    env={
                        **os.environ,
                        "VAULT_ROOT": str(fixture_root),
                        "SQUAD_BASE_BRANCH": "v2",
                        "SQUAD_DISPATCH_MODE": "board",
                        "PYTHONDONTWRITEBYTECODE": "1",
                    },
                    capture_output=True,
                    text=True,
                    timeout=60,
                )

            for row in (None, "return_artifact:", 'return_artifact: ""'):
                with self.subTest(row=row):
                    refused = dispatch(row)
                    output = refused.stdout + refused.stderr
                    self.assertEqual(refused.returncode, 1, msg=output)
                    self.assertIn("return_artifact", output, msg=output)
                    self.assertIn("expected_result_path", output, msg=output)
                    self.assertNotIn("invalid write_scope", output, msg=output)

            admitted = dispatch(f"return_artifact: {artifact}")
            output = admitted.stdout + admitted.stderr
            self.assertEqual(admitted.returncode, 2, msg=output)
            self.assertIn("[DRY RUN] Would validate", output, msg=output)

    def test_lane_network_scopes_report_the_truthful_auth_class(self) -> None:
        self.assertEqual(
            dcb.LANE_NETWORK_SCOPE,
            {
                "codex": "openai-subscription",
                "claude": "anthropic-subscription",
                "gemini": "google-oauth",
                "grok": "xai-subscription",
            },
        )

    def test_every_lane_launches_its_selected_profile_model(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            for lane in ("codex", "claude", "gemini", "grok"):
                with self.subTest(lane=lane):
                    root, _packet = self._fake_repo_for_lane(
                        Path(directory), lane=lane, model=lane
                    )
                    args = dcb.trusted_lane_args_for(
                        root, lane=lane, specialist="build"
                    )
                    self.assertEqual(
                        args[args.index("--model") + 1], f"{lane}-test-model"
                    )

    def test_gemini_lane_uses_agy_launch_abi(self) -> None:
        args = dcb._trusted_lane_args(
            "gemini",
            {"model_id": "gemini-test-model", "effort": "default"},
        )
        self.assertEqual(
            args,
            (
                "--mode",
                "accept-edits",
                "--dangerously-skip-permissions",
                "--model",
                "gemini-test-model",
            ),
        )
        self.assertFalse(
            {"--prompt", "--approval-mode", "--skip-trust", "--yolo"}
            & set(args)
        )

    def test_grok_lane_uses_single_prompt_launch_abi(self) -> None:
        args = dcb._trusted_lane_args(
            "grok",
            {"model_id": "grok-4.7", "effort": "default"},
        )
        self.assertEqual(
            args,
            (
                "--permission-mode",
                "bypassPermissions",
                "--no-memory",
                "--disable-web-search",
                "--model",
                "grok-4.7",
            ),
        )

    def test_grok_web_search_is_on_only_when_the_caller_allows_it(self) -> None:
        profile = {"model_id": "grok-4.7", "effort": "default"}
        # Grok's own notes stay off whatever web search does.
        self.assertEqual(
            dcb._trusted_lane_args("grok", profile, web_search=True),
            ("--permission-mode", "bypassPermissions", "--no-memory",
             "--model", "grok-4.7"),
        )
        self.assertIn("--disable-web-search", dcb._trusted_lane_args("grok", profile))
        self.assertEqual(
            dcb._trusted_lane_args("codex", profile, web_search=True),
            dcb._trusted_lane_args("codex", profile),
        )

    def test_grok_web_search_is_refused_for_blind_security_and_unknown_work(self) -> None:
        for specialist in ("light", "build", "media"):
            with self.subTest(specialist=specialist):
                self.assertTrue(dcb._grok_web_search_allowed(ROOT, specialist))
        for specialist in ("security", "no-such-type"):
            with self.subTest(specialist=specialist):
                self.assertFalse(dcb._grok_web_search_allowed(ROOT, specialist))
        # Each reason is enough by itself: a blind brief outside security, and the
        # `security` type even if its brief stopped saying it is blind.
        with mock.patch.object(dcb, "role_requires_blind_discovery", return_value=True):
            self.assertFalse(dcb._grok_web_search_allowed(ROOT, "light"))
        with mock.patch.object(dcb, "role_requires_blind_discovery", return_value=False):
            self.assertFalse(dcb._grok_web_search_allowed(ROOT, "security"))

    def test_agy_external_mcp_budget_is_numeric_and_deny_by_default(self) -> None:
        self.assertEqual(dcb.agy_external_mcp_max_calls({}), 0)
        self.assertEqual(
            dcb.agy_external_mcp_max_calls(
                {dcb.AGY_EXTERNAL_MCP_MAX_CALLS_FIELD: "7"}
            ),
            7,
        )
        for raw in ("-1", "1.5", "unbounded", "10001"):
            with self.subTest(raw=raw), self.assertRaises(
                dcb.DispatchContextError
            ):
                dcb.agy_external_mcp_max_calls(
                    {dcb.AGY_EXTERNAL_MCP_MAX_CALLS_FIELD: raw}
                )

    def test_lane_inventory_uses_approved_paths_profiles_and_auth(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            approved = {
                lane: base / "approved" / lane
                for lane in ("claude", "codex", "gemini", "grok")
            }
            calls = []

            def fake_version(path: Path) -> str:
                calls.append(path)
                return f"{path.name} 9.9"

            with (
                mock.patch.dict(os.environ, {"PATH": str(base / "wrong-path")}),
                mock.patch.dict(dcb.LANE_CLI_PATHS, approved, clear=True),
            ):
                rows = dcb.lane_runtime_inventory(ROOT, version_reader=fake_version)

        by_lane = {row["lane"]: row for row in rows}
        self.assertEqual(calls, list(approved.values()))
        self.assertEqual(
            {lane: row["auth_class"] for lane, row in by_lane.items()},
            {
                "claude": "subscription",
                "codex": "subscription",
                "gemini": "subscription",
                "grok": "subscription",
            },
        )
        self.assertEqual(
            {
                lane: {item["profile_id"] for item in row["selections"]}
                for lane, row in by_lane.items()
            },
            {
                "claude": {"claude.opus56.high"},
                "codex": {"codex.sol.high"},
                "gemini": {"gemini.neon.high"},
                "grok": {"grok.4.7.default"},
            },
        )
        for row in rows:
            self.assertEqual(row["literal_executable"], str(approved[row["lane"]]))
            self.assertTrue(row["version"].endswith("9.9"))
            for selection in row["selections"]:
                self.assertEqual(
                    selection["registry_model"], selection["effective_model"]
                )
        self.assertNotIn("google-subscription", json.dumps(rows))

    def test_lane_version_probe_is_exact_and_secret_free(self) -> None:
        completed = mock.Mock(returncode=0, stdout="approved 1.2\nignored\n")
        with (
            mock.patch.dict(
                os.environ,
                {
                    "OPENAI_API_KEY": "secret-sentinel",
                    "GEMINI_API_KEY": "secret-sentinel",
                },
            ),
            mock.patch.object(dcb.subprocess, "run", return_value=completed) as run,
        ):
            self.assertEqual(dcb._lane_version(Path("/approved/cli")), "approved 1.2")
        self.assertEqual(run.call_args.args[0], ("/approved/cli", "--version"))
        self.assertNotIn("OPENAI_API_KEY", run.call_args.kwargs["env"])
        self.assertNotIn("GEMINI_API_KEY", run.call_args.kwargs["env"])

    def test_doctor_consumes_inventory_instead_of_path_lookup(self) -> None:
        doctor = (ROOT / "bin/doctor.sh").read_text(encoding="utf-8")
        cli_block = doctor.split("# --- 1. CLI presence + login ---", 1)[1].split(
            "# --- 2. MCP reachability", 1
        )[0]
        self.assertIn("lane-inventory", cli_block)
        self.assertNotIn('command -v "$cli"', cli_block)
        self.assertNotIn('"$cli" --version', cli_block)

    def test_lane_inventory_command_uses_the_hermetic_probe(self) -> None:
        with (
            mock.patch.object(dcb, "_lane_version", return_value="fake 1.0"),
            mock.patch("builtins.print") as output,
        ):
            self.assertEqual(dcb.main(["lane-inventory", "--repo-root", str(ROOT)]), 0)
        self.assertEqual(output.call_count, 4)
        self.assertTrue(all("\t" in call.args[0] for call in output.call_args_list))

    def _fake_repo_for_lane(
        self,
        base: Path,
        *,
        lane: str,
        model: str,
        specialist: str | None = None,
        source_namespace: str = "shared",
        mailbox_return_namespace: str | None = None,
    ) -> tuple[Path, Path]:
        root = base / lane
        specialist = specialist or "build"
        namespace = source_namespace
        header = (
            (ROOT / "shared" / "specialist-runtime-map.tsv")
            .read_text(encoding="utf-8")
            .splitlines()[0]
            .split("\t")
        )
        row = {field: "none" for field in header}
        row.update(
            {
                "specialist": specialist,
                "source_namespace": namespace,
                "capability_class": "implementation",
                "safety_tags": "[]",
                "safety_level": "high" if specialist == "security" else "medium",
                "tags": "[work-type]",
                "primary_lane": lane,
                "primary_profile": f"{lane}-default",
            }
        )
        runtime_map = root / "shared" / "specialist-runtime-map.tsv"
        runtime_map.parent.mkdir(parents=True)
        runtime_map.write_text(
            "\t".join(header) + "\n" + "\t".join(row[field] for field in header) + "\n",
            encoding="utf-8",
        )
        capability_source = (
            root / "model-lanes" / "specialist-lane-capabilities.v1.json"
        )
        capability_source.parent.mkdir(parents=True)
        capability_source.write_text(
            json.dumps(
                {
                    "schema": "specialist-lane-capabilities/v1",
                    "version": 1,
                    "servers": [],
                    "entries": [
                        {
                            "specialist": specialist,
                            "lane": "gpt-codex" if lane == "codex" else lane,
                            "coverage": "full",
                            "limitations": [],
                            "skills": [],
                            "tools": [],
                            "mcps": [],
                        }
                    ],
                },
                sort_keys=True,
            )
            + "\n",
            encoding="utf-8",
        )
        lane_capabilities = root / "model-lanes" / "lane-capabilities.tsv"
        source_lines = (
            (ROOT / "model-lanes" / "lane-capabilities.tsv")
            .read_text(encoding="utf-8")
            .splitlines()
        )
        source_lane = "gpt-codex" if lane == "codex" else lane
        lane_capabilities.write_text(
            "\n".join(
                (
                    source_lines[0],
                    next(
                        line
                        for line in source_lines[1:]
                        if line.split("\t", 1)[0] == source_lane
                    ),
                )
            )
            + "\n",
            encoding="utf-8",
        )
        profiles = root / "shared" / "registries" / "profiles.tsv"
        profiles.parent.mkdir(parents=True)
        profiles.write_text(
            "profile_id\tlane\tmodel_id\teffort\tflags\tusage\n"
            f"{lane}-default\t{lane}\t{lane}-test-model\thigh\tnone\tprimary\n",
            encoding="utf-8",
        )
        role = (
            root / "shared" / "specialists" / f"{specialist}.md"
            if namespace == "shared"
            else root
            / "departments"
            / namespace
            / "specialists"
            / f"{specialist}.md"
        )
        role.parent.mkdir(parents=True)
        role.write_text(f"# {specialist}\n", encoding="utf-8")
        adapter = {
            "codex": (
                root
                / "model-lanes"
                / "gpt-codex"
                / ".codex"
                / "agents"
                / f"{specialist}.toml"
            ),
            "claude": (
                root
                / "model-lanes"
                / "claude"
                / ".claude"
                / "agents"
                / f"{specialist}.md"
            ),
            "gemini": (
                root
                / "model-lanes"
                / "gemini"
                / ".gemini"
                / "agents"
                / f"{specialist}.md"
            ),
            "grok": (
                root
                / "model-lanes"
                / "grok"
                / ".grok"
                / "agents"
                / f"{specialist}.yaml"
            ),
        }[lane]
        adapter.parent.mkdir(parents=True)
        adapter.write_text(f"name: {specialist}\n", encoding="utf-8")
        task_id = f"TASK-2026-07-23-998{len(lane)}-{lane}"
        return_artifact = (
            f"departments/{mailbox_return_namespace}/outbox/{task_id}-response.md"
            if mailbox_return_namespace
            else "_state/canary/result.md"
        )
        write_scope = (
            f"[{return_artifact}]"
            if mailbox_return_namespace
            else "[_state/canary/]"
        )
        contract = derive_verification_contract(
            {
                "task_id": task_id,
                "run_id": "RUN-TEST",
                "mode": "modeless",
                "result_type": "normal",
                "to_model": model,
                "dispatch_kind": "single",
                "capability": None,
                "expected_gates": [],
            }
        )
        contract_text = json.dumps(contract, sort_keys=True, separators=(",", ":"))
        contract_hash = hashlib.sha256(contract_text.encode("ascii")).hexdigest()
        packet = (
            root
            / dcb.canonical_mailbox_relative("inbox", task_id)
        )
        packet.parent.mkdir(parents=True)
        safety = "risk: []\n" if specialist == "build" else ""
        if specialist == "security":
            reviewer = "gpt-codex" if model == "claude" else "claude"
            safety = ("mandatory_review: true\nreview_triggers: [blast_radius]\n"
                      f"review_model: {reviewer}\n")
        packet.write_text(
            "---\n"
            f"id: {task_id}\n"
            f"to_model: {model}\n"
            f"specialist: {specialist}\n"
            f"source_namespace: {namespace}\n"
            f"{safety}"
            "mode: modeless\n"
            "run_id: RUN-TEST\n"
            f"write_scope: {write_scope}\n"
            f"return_artifact: {return_artifact}\n"
            f"verification_contract: {contract_text}\n"
            f"verification_contract_sha256: {contract_hash}\n"
            "---\n\n"
            "Write the result.\n",
            encoding="utf-8",
        )
        return root, packet

    def test_ordinary_board_context_carries_attempt_generation_fence(self) -> None:
        attempt_id = "d-" + "9" * 32
        with tempfile.TemporaryDirectory() as directory:
            root, packet = self._fake_repo_for_lane(
                Path(directory), lane="codex", model="gpt-codex"
            )
            with mock.patch.dict(dcb.LANE_CLI_PATHS, {"codex": Path("/bin/sh")}):
                context = dcb.build_context(
                    root,
                    packet,
                    attempt_id=attempt_id,
                    generation=2,
                    now=1_784_800_000,
                    nonce="8" * 64,
                )
            authority = context["authority"]
            self.assertEqual(
                {
                    key: authority[key]
                    for key in ("auth_class", "lane_policy_row_sha256")
                },
                dcb.lane_policy_evidence_for(root, "codex"),
            )
            entry = dcb.scs.load_source(root)[0][("build", "gpt-codex")]
            self.assertEqual(
                authority["capability_surface_sha256"],
                dcb.scs.role_surface_sha256(entry),
            )
            worktree = Path(directory) / "worktree"
            artifact = worktree / authority["expected_result_path"]
            artifact.parent.mkdir(parents=True)
            artifact.write_text("result\n", encoding="utf-8")
            envelope = worktree / authority["expected_outbox_path"]
            envelope.parent.mkdir(parents=True)
            envelope.write_text(
                "---\nstatus: complete\n---\n\nfinished\n", encoding="utf-8"
            )
            normalized = dcb.prepare_worktree_outputs(
                root, worktree, authority
            ).envelope_bytes.decode("utf-8")

        self.assertEqual(
            context["authority"]["reconciliation_echo"],
            {
                "delivery_attempt_id": attempt_id,
                "delivery_generation": "2",
            },
        )
        self.assertEqual(normalized.count(f"delivery_attempt_id: {attempt_id}\n"), 1)
        self.assertEqual(normalized.count("delivery_generation: 2\n"), 1)
        self.assertNotIn("delivery_worker_id:", normalized)

    def test_shared_namespace_dispatch_uses_one_response_path(self) -> None:
        attempt_id = "d-" + "6" * 32
        with tempfile.TemporaryDirectory() as directory:
            root, packet = self._fake_repo_for_lane(
                Path(directory),
                lane="codex",
                model="gpt-codex",
                specialist="light",
                source_namespace="shared",
                mailbox_return_namespace="shared",
            )
            with mock.patch.dict(dcb.LANE_CLI_PATHS, {"codex": Path("/bin/sh")}):
                context = dcb.build_context(
                    root,
                    packet,
                    attempt_id=attempt_id,
                    generation=1,
                    now=1_784_800_000,
                    nonce="7" * 64,
                )

        canonical = dcb.canonical_mailbox_relative(
            "outbox", context["authority"]["task_id"], response=True
        )
        self.assertEqual(context["authority"]["expected_result_path"], canonical)
        self.assertEqual(context["authority"]["expected_outbox_path"], canonical)
        self.assertNotIn("departments/shared/outbox/", context["task_prompt"])

    def test_unified_mailbox_names_remain_task_unique(self) -> None:
        first = dcb.canonical_mailbox_relative(
            "outbox", "TASK-2026-08-26-0001-alpha", response=True
        )
        second = dcb.canonical_mailbox_relative(
            "outbox", "TASK-2026-08-26-0002-alpha", response=True
        )
        self.assertNotEqual(first, second)
        self.assertEqual(Path(first).name, "TASK-2026-08-26-0001-alpha-response.md")

    def test_gitignored_undeclared_write_scope_is_refused_at_dispatch(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root, packet = self._fake_repo_for_lane(
                Path(directory), lane="codex", model="gpt-codex"
            )
            subprocess.run(["git", "init", "-q"], cwd=root, check=True)
            (root / ".gitignore").write_text("_state/\n", encoding="utf-8")
            with (
                mock.patch.dict(dcb.LANE_CLI_PATHS, {"codex": Path("/bin/sh")}),
                self.assertRaisesRegex(
                    dcb.DispatchContextError,
                    "undeclared git-ignored write_scope path.*_state/canary",
                ),
            ):
                dcb.build_context(
                    root,
                    packet,
                    attempt_id="d-" + "5" * 32,
                    generation=1,
                    now=1_784_800_000,
                    nonce="9" * 64,
                )

    def test_lane_policy_evidence_is_exact_and_closed(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root, _packet = self._fake_repo_for_lane(
                Path(directory), lane="codex", model="gpt-codex"
            )
            policy = root / "model-lanes" / "lane-capabilities.tsv"
            first = dcb.lane_policy_evidence_for(root, "codex")
            policy.write_text(
                policy.read_text(encoding="utf-8").replace(
                    "\t1\n",
                    "\t2\n",
                ),
                encoding="utf-8",
            )
            second = dcb.lane_policy_evidence_for(root, "codex")
            self.assertNotEqual(
                first["lane_policy_row_sha256"], second["lane_policy_row_sha256"]
            )
            policy.write_text(
                policy.read_text(encoding="utf-8").replace(
                    "subscription-drop-provider-keys",
                    "managed-login-drop-provider-keys",
                ),
                encoding="utf-8",
            )
            with self.assertRaisesRegex(dcb.DispatchContextError, "auth policy"):
                dcb.lane_policy_evidence_for(root, "codex")

    def test_canary_cleanup_accepts_the_reconciled_archive_packet(self) -> None:
        import registry_reconciler as rr

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            task = "TASK-2026-08-08-0001-board-inventory-canary"
            packet = root / "departments/coding/archive" / f"{task}.md"
            packet.parent.mkdir(parents=True)
            packet.write_text(
                "---\nboard_canary_autoclean: true\n---\n", encoding="utf-8"
            )
            attempt = "d-" + "a" * 32
            authority = {
                "task_id": task,
                "attempt_id": attempt,
                "generation": 1,
                "write_paths": ["_state/board-canary-test/"],
                "expected_result_path": "_state/board-canary-test/result.md",
                "read_scope": [f"departments/coding/inbox/{task}.md"],
                "packet_sha256": hashlib.sha256(packet.read_bytes()).hexdigest(),
            }
            context = root / "_state/board-dispatch/canary.context.json"
            context.parent.mkdir(parents=True)
            context.write_text(json.dumps({"authority": authority}), encoding="utf-8")
            malformed_registry = {
                task: {
                    "delivery_attempt_id": attempt,
                    "delivery_generation": [],
                    "status": "complete",
                }
            }
            in_progress_registry = {
                task: {
                    "delivery_attempt_id": attempt,
                    "delivery_generation": 1,
                    "status": "in-flight",
                }
            }
            failed_registry = {
                task: {
                    "delivery_attempt_id": attempt,
                    "delivery_generation": 1,
                    "status": "complete",
                }
            }
            committed_registry = {
                task: {
                    "delivery_attempt_id": attempt,
                    "delivery_generation": 1,
                    "status": "complete",
                }
            }
            writes = []

            def write_registry(*args):
                self.assertTrue(packet.exists())
                writes.append(args)
                if len(writes) == 1:
                    raise OSError("forced registry write failure")

            lock = mock.MagicMock()
            with (
                mock.patch.object(
                    rr, "REGISTRY_PATH", root / "_state/active-tasks.json"
                ),
                mock.patch.object(rr, "locked_registry", return_value=lock),
                mock.patch.object(
                    rr,
                    "load_registry",
                    side_effect=[
                        malformed_registry,
                        in_progress_registry,
                        failed_registry,
                        committed_registry,
                    ],
                ),
                mock.patch.object(rr, "atomic_write", side_effect=write_registry),
            ):
                with self.assertRaisesRegex(
                    dcb.DispatchContextError, "identity changed"
                ):
                    dcb.cleanup_canary(repo_root=root, context_file=context)
                self.assertTrue(packet.exists())
                with self.assertRaisesRegex(dcb.DispatchContextError, "not terminal"):
                    dcb.cleanup_canary(repo_root=root, context_file=context)
                self.assertTrue(packet.exists())
                with self.assertRaisesRegex(OSError, "forced registry write failure"):
                    dcb.cleanup_canary(repo_root=root, context_file=context)
                self.assertTrue(packet.exists())
                receipt = dcb.cleanup_canary(repo_root=root, context_file=context)
            self.assertEqual(receipt["status"], "cleaned")
            self.assertFalse(packet.exists())
            self.assertNotIn(task, committed_registry)
            self.assertEqual(len(writes), 2)

    @skip_in_host_independent_ci("needs the installed Codex lane executable")
    def test_real_packet_builds_exact_trusted_context(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root, packet = self._fake_repo_for_lane(
                Path(directory),
                lane="codex",
                model="gpt-codex",
            )
            context = dcb.build_context(
                root,
                packet,
                attempt_id="d-" + "1" * 32,
                generation=1,
                now=1_784_800_000,
                nonce="2" * 64,
            )

            self.assertEqual(context["schema"], "go-live-trusted-context/v1")
            self.assertEqual(set(context), {"schema", "authority", "task_prompt"})
            authority = context["authority"]
            self.assertEqual(authority["schema"], "go-live-authority/v1")
            self.assertEqual(authority["lane"], "codex")
            self.assertEqual(authority["attempt_id"], "d-" + "1" * 32)
            self.assertEqual(authority["generation"], 1)
            self.assertEqual(
                authority["expected_outbox_path"],
                f"departments/coding/outbox/{packet.stem}-response.md",
            )
            self.assertEqual(
                authority["expected_result_path"],
                "_state/canary/result.md",
            )
            self.assertEqual(
                tuple(authority["lane_args"]),
                dcb.trusted_lane_args_for(
                    root,
                    lane="codex",
                    specialist="build",
                ),
            )
            self.assertEqual(
                authority["packet_sha256"],
                hashlib.sha256(packet.read_bytes()).hexdigest(),
            )
            self.assertIn(str(packet.relative_to(root)), authority["read_scope"])
            self.assertIn(packet.stem, context["task_prompt"])

    def test_ci_profile_does_not_bypass_missing_executable_admission(self) -> None:
        """The host-independent test profile is never a production bypass."""

        with tempfile.TemporaryDirectory() as directory:
            root, packet = self._fake_repo_for_lane(
                Path(directory), lane="codex", model="gpt-codex"
            )
            unavailable = root / "missing-codex"
            with (
                mock.patch.dict(
                    dcb.LANE_CLI_PATHS,
                    {"codex": unavailable},
                    clear=True,
                ),
                mock.patch.dict(
                    os.environ,
                    {"SQUAD_CI_HOST_INDEPENDENT": "1"},
                    clear=False,
                ),
                self.assertRaisesRegex(
                    dcb.DispatchContextError,
                    "trusted lane executable is unavailable",
                ),
            ):
                dcb.build_context(
                    root,
                    packet,
                    attempt_id="d-" + "1" * 32,
                    generation=1,
                    now=1_784_800_000,
                    nonce="2" * 64,
                )

    def test_exact_authority_context_builds_for_all_four_lanes(self) -> None:
        models = {
            "codex": "gpt-codex",
            "claude": "claude",
            "gemini": "gemini",
            "grok": "grok",
        }
        with tempfile.TemporaryDirectory() as directory:
            for lane, model in models.items():
                with self.subTest(lane=lane):
                    root, packet = self._fake_repo_for_lane(
                        Path(directory),
                        lane=lane,
                        model=model,
                    )
                    with mock.patch.dict(
                        dcb.LANE_CLI_PATHS, {lane: Path("/bin/sh")}, clear=True
                    ):
                        context = dcb.build_context(
                            root,
                            packet,
                            attempt_id="d-" + "3" * 32,
                            generation=2,
                            now=1_784_800_000,
                            nonce="4" * 64,
                        )
                    authority = context["authority"]
                    self.assertEqual(authority["lane"], lane)
                    self.assertEqual(
                        {
                            key: authority[key]
                            for key in ("auth_class", "lane_policy_row_sha256")
                        },
                        dcb.lane_policy_evidence_for(root, lane),
                    )
                    self.assertEqual(
                        tuple(authority["lane_args"]),
                        dcb.trusted_lane_args_for(
                            root,
                            lane=lane,
                            specialist="build",
                        ),
                    )
                    self.assertIn("--model", authority["lane_args"])
                    self.assertIn(f"{lane}-test-model", authority["lane_args"])
                    self.assertEqual(authority["generation"], 2)
                    self.assertEqual(
                        authority["budgets"]["timeout_seconds"],
                        5400,  # safety backstop, not a short deadline (all lanes)
                    )
                    if lane == "gemini":
                        self.assertEqual(
                            authority["budgets"],
                            {
                                "timeout_seconds": 5400,
                                dcb.AGY_EXTERNAL_MCP_MAX_CALLS_FIELD: 0,
                            },
                        )
                    else:
                        self.assertEqual(
                            authority["budgets"], {"timeout_seconds": 5400}
                        )
                    self.assertEqual(set(authority), EXPECTED_AUTHORITY_FIELDS)
                    self.assertEqual(
                        authority["profile_bundle_sha256"],
                        dcb.SETTLED_T1P1_BUNDLE_SHA256,
                    )

    def test_memory_aperture_defaults_to_none_and_focused_requires_exact_target(
        self,
    ) -> None:
        # Changed 2026-08-17 (memory-loop spec §4): a packet with no
        # `memory_aperture` used to resolve to `cold`, which is why 2,665 of
        # 2,669 measured dispatches ran memory-blind. The equality below is
        # exact on purpose, so do not relax it to "is a member of
        # MEMORY_APERTURES".
        with tempfile.TemporaryDirectory() as directory:
            root, packet = self._fake_repo_for_lane(
                Path(directory), lane="codex", model="gpt-codex"
            )
            with mock.patch.dict(
                dcb.LANE_CLI_PATHS, {"codex": Path("/bin/sh")}, clear=True
            ):
                omitted = dcb.build_context(
                    root,
                    packet,
                    attempt_id="d-" + "5" * 32,
                    generation=1,
                    now=1_784_800_000,
                    nonce="6" * 64,
                )
            # Changed 2026-12-23 (v3 spec section 5): workers read no memory
            # unless a packet names an aperture, so an omitted field is `none`.
            self.assertEqual(
                omitted["authority"]["memory_context"]["aperture"], "none"
            )
            self.assertIsNone(omitted["authority"]["memory_context"]["focus"])
            self.assertIn("Memory is off", omitted["task_prompt"])
            self.assertNotIn("Recall prior context ONCE", omitted["task_prompt"])
            self.assertNotIn("record_usage", omitted["task_prompt"])

            original = packet.read_text(encoding="utf-8")
            # An explicit `default` still lets the worker recall, and the prompt
            # has to agree with the policy the broker enforces for it.
            packet.write_text(
                original.replace(
                    "\n---\n\nWrite the result.",
                    "\nmemory_aperture: default\n---\n\nWrite the result.",
                ),
                encoding="utf-8",
            )
            with mock.patch.dict(
                dcb.LANE_CLI_PATHS, {"codex": Path("/bin/sh")}, clear=True
            ):
                explicit = dcb.build_context(
                    root, packet, attempt_id="d-" + "5" * 32, generation=1,
                    now=1_784_800_000, nonce="6" * 64,
                )
            self.assertEqual(explicit["authority"]["memory_context"]["aperture"], "default")
            self.assertIn("Recall prior context ONCE", explicit["task_prompt"])
            self.assertNotIn("Do not call recall or get_note", explicit["task_prompt"])
            packet.write_text(original, encoding="utf-8")
            packet.write_text(
                original.replace(
                    "\n---\n\nWrite the result.",
                    "\nmemory_aperture: focused\n---\n\nWrite the result.",
                ),
                encoding="utf-8",
            )
            with mock.patch.dict(
                dcb.LANE_CLI_PATHS, {"codex": Path("/bin/sh")}, clear=True
            ), self.assertRaisesRegex(
                dcb.DispatchContextError, "exact memory_focus"
            ):
                dcb.build_context(
                    root,
                    packet,
                    attempt_id="d-" + "5" * 32,
                    generation=1,
                    now=1_784_800_000,
                    nonce="6" * 64,
                )

            packet.write_text(
                packet.read_text(encoding="utf-8").replace(
                    "memory_aperture: focused\n",
                    "memory_aperture: focused\nmemory_focus: exact-project\n",
                ),
                encoding="utf-8",
            )
            with mock.patch.dict(
                dcb.LANE_CLI_PATHS, {"codex": Path("/bin/sh")}, clear=True
            ):
                focused = dcb.build_context(
                    root,
                    packet,
                    attempt_id="d-" + "5" * 32,
                    generation=1,
                    now=1_784_800_000,
                    nonce="6" * 64,
                )
            self.assertEqual(
                focused["authority"]["memory_context"]["focus"],
                "exact-project",
            )
            self.assertIn("Recall prior context ONCE", focused["task_prompt"])

    def test_invalid_attempt_and_generation_fail_closed(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root, packet = self._fake_repo_for_lane(
                Path(directory),
                lane="codex",
                model="gpt-codex",
            )
            with self.assertRaises(dcb.DispatchContextError):
                dcb.build_context(
                    root,
                    packet,
                    attempt_id="fresh-unregistered-attempt",
                    generation=1,
                )
            with self.assertRaises(dcb.DispatchContextError):
                dcb.build_context(
                    root,
                    packet,
                    attempt_id="d-" + "1" * 32,
                    generation=0,
                )

    def test_contract_hash_mismatch_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            _root, packet = self._fake_repo_for_lane(
                Path(directory),
                lane="codex",
                model="gpt-codex",
            )
            fields, _body = dcb.parse_task_packet(packet)
            fields["verification_contract_sha256"] = "f" * 64
            with self.assertRaises(dcb.DispatchContextError):
                dcb.validate_verification_contract(fields)

    def _review_contract_fields(
        self,
        *,
        review_required: bool,
        mandatory_review: str,
        review_triggers: str,
    ) -> dict[str, str]:
        admission = {
            "task_id": "TASK-2026-08-24-9001-review-agreement",
            "run_id": "PRJ-REVIEW",
            "mode": "modeless",
            "result_type": "normal",
            "to_model": "gpt-codex",
            "dispatch_kind": "single",
            "capability": None,
            "expected_gates": [],
            "review_required": review_required,
        }
        contract = derive_verification_contract(admission)
        contract_text = json.dumps(contract, sort_keys=True, separators=(",", ":"))
        return {
            "id": contract["task_id"],
            "mandatory_review": mandatory_review,
            "review_triggers": review_triggers,
            "verification_contract": contract_text,
            "verification_contract_sha256": hashlib.sha256(
                contract_text.encode("ascii")
            ).hexdigest(),
        }

    def test_routine_packet_no_review_contract_is_accepted(self) -> None:
        # End to end through the builder's validator: a routine packet whose
        # producer set review_required=False yields a contract that does not
        # demand a review, and the builder accepts it. On the pre-fix code the
        # schema validator rejected required=False outright, so this could not
        # happen -- the assertion below is what discriminates fixed from broken.
        fields = self._review_contract_fields(
            review_required=False,
            mandatory_review="false",
            review_triggers="[]",
        )
        contract = dcb.validate_verification_contract(fields)
        self.assertIs(contract["deliverable_review_policy"]["required"], False)

    def test_triggered_packet_may_not_carry_a_no_review_contract(self) -> None:
        # The hard boundary: when the triggers fire, a contract that says no
        # review is owed is refused, and refused for THAT reason (not a generic
        # schema mismatch). The regex pins the agreement failure so the test
        # cannot pass by any other rejection path.
        fields = self._review_contract_fields(
            review_required=False,
            mandatory_review="true",
            review_triggers="[blast_radius]",
        )
        with self.assertRaisesRegex(
            dcb.DispatchContextError, "demand a different-family review"
        ):
            dcb.validate_verification_contract(fields)

    def test_over_claiming_review_contract_is_tolerated_before_producer_wiring(
        self,
    ) -> None:
        # Safety: an un-wired producer still emits required=True for a routine
        # packet. Hard-rejecting that over-claim would break every routine
        # dispatch, so the builder tolerates it. This is why the agreement check
        # is one-directional.
        fields = self._review_contract_fields(
            review_required=True,
            mandatory_review="false",
            review_triggers="[]",
        )
        contract = dcb.validate_verification_contract(fields)
        self.assertIs(contract["deliverable_review_policy"]["required"], True)

    def test_packet_review_is_owed_mirrors_the_trigger_policy(self) -> None:
        owed = dcb._packet_review_is_owed
        self.assertFalse(owed({"mandatory_review": "false", "review_triggers": "[]"}))
        self.assertTrue(owed({"mandatory_review": "true", "review_triggers": "[]"}))
        self.assertTrue(
            owed({"mandatory_review": "false", "review_triggers": "[architecture]"})
        )
        # A malformed review_triggers value fails closed to "owed", exactly as the
        # reconciler holds rather than downgrades a malformed review contract.
        self.assertTrue(
            owed({"mandatory_review": "false", "review_triggers": "not-a-list"})
        )
        # Absent review frontmatter is not "owed" on its own.
        self.assertFalse(owed({}))

    def _board_admission(
        self, task_id: str, dispatch_kind: str, **extra: object
    ) -> dict[str, object]:
        admission: dict[str, object] = {
            "task_id": task_id,
            "run_id": "RUN-TEST",
            "mode": "modeless",
            "result_type": "normal",
            "to_model": "gpt-codex",
            "dispatch_kind": dispatch_kind,
            "capability": None,
            "expected_gates": [],
        }
        admission.update(extra)
        return admission

    def _rewrite_packet_contract(self, packet: Path, contract: dict) -> str:
        """Swap the packet's contract and recompute its packet-local hash.

        This is exactly what a post-admission tamper that controls the packet
        file can do -- the adjacent self-hash authenticates nothing.
        """

        contract_text = json.dumps(contract, sort_keys=True, separators=(",", ":"))
        digest = hashlib.sha256(contract_text.encode("ascii")).hexdigest()
        lines = []
        for line in packet.read_text(encoding="utf-8").splitlines():
            if line.startswith("verification_contract: "):
                line = f"verification_contract: {contract_text}"
            elif line.startswith("verification_contract_sha256: "):
                line = f"verification_contract_sha256: {digest}"
            lines.append(line)
        packet.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return digest

    def _pin_registry_entry(
        self, root: Path, task_id: str, entry: dict[str, object]
    ) -> Path:
        registry = root / "_state" / "active-tasks.json"
        registry.parent.mkdir(parents=True, exist_ok=True)
        registry.write_text(
            json.dumps({task_id: entry}, indent=2) + "\n", encoding="utf-8"
        )
        return registry

    def test_tampered_review_downgrade_is_rejected_at_dispatch_admission(self) -> None:
        # The reviewer's BLOCKER, end to end: a single contract admitted
        # with required=True, then edited to required=False with the
        # packet-local hash recomputed, must be refused by build_context. On
        # the pre-fix code this dispatch was ACCEPTED -- the schema validator
        # recovered `required` from the tampered object itself, and dispatch
        # construction never compared the packet to the registry pin.
        import registry_reconciler as rr

        attempt_id = "d-" + "5" * 32
        with tempfile.TemporaryDirectory() as directory:
            for dispatch_kind in ("single",):
                with self.subTest(dispatch_kind=dispatch_kind):
                    root, packet = self._fake_repo_for_lane(
                        Path(directory) / dispatch_kind,
                        lane="codex",
                        model="gpt-codex",
                    )
                    task_id = packet.stem
                    admitted = derive_verification_contract(
                        self._board_admission(task_id, dispatch_kind)
                    )
                    admitted_text = json.dumps(
                        admitted, sort_keys=True, separators=(",", ":")
                    )
                    registry = self._pin_registry_entry(
                        root,
                        task_id,
                        {
                            "delivery_attempt_id": attempt_id,
                            "delivery_generation": 1,
                            "verification_contract": admitted,
                            "verification_contract_sha256": hashlib.sha256(
                                admitted_text.encode("ascii")
                            ).hexdigest(),
                        },
                    )
                    tampered = json.loads(json.dumps(admitted))
                    tampered["deliverable_review_policy"]["required"] = False
                    self._rewrite_packet_contract(packet, tampered)
                    with (
                        mock.patch.dict(
                            dcb.LANE_CLI_PATHS, {"codex": Path("/bin/sh")}
                        ),
                        mock.patch.object(rr, "REGISTRY_PATH", registry),
                    ):
                        with self.assertRaisesRegex(
                            dcb.DispatchContextError, "registry"
                        ):
                            dcb.build_context(
                                root,
                                packet,
                                attempt_id=attempt_id,
                                generation=1,
                                now=1_784_800_000,
                                nonce="6" * 64,
                            )

    def test_registry_agreed_no_review_contract_admits(self) -> None:
        # The mechanism stays usable once the producer lands: a required=False
        # contract that the registry pin was actually created with builds a
        # context, so the grounding rejects downgrades without rejecting the
        # legitimate value.
        import registry_reconciler as rr

        attempt_id = "d-" + "7" * 32
        with tempfile.TemporaryDirectory() as directory:
            root, packet = self._fake_repo_for_lane(
                Path(directory), lane="codex", model="gpt-codex"
            )
            task_id = packet.stem
            legitimate = derive_verification_contract(
                self._board_admission(task_id, "single", review_required=False)
            )
            digest = self._rewrite_packet_contract(packet, legitimate)
            registry = self._pin_registry_entry(
                root,
                task_id,
                {
                    "delivery_attempt_id": attempt_id,
                    "delivery_generation": 1,
                    "verification_contract": legitimate,
                    "verification_contract_sha256": digest,
                },
            )
            with (
                mock.patch.dict(dcb.LANE_CLI_PATHS, {"codex": Path("/bin/sh")}),
                mock.patch.object(rr, "REGISTRY_PATH", registry),
            ):
                context = dcb.build_context(
                    root,
                    packet,
                    attempt_id=attempt_id,
                    generation=1,
                    now=1_784_800_000,
                    nonce="8" * 64,
                )
        self.assertEqual(
            context["authority"]["verification_contract_sha256"], digest
        )

    def test_registry_pin_check_fails_open_only_when_nothing_to_compare(self) -> None:
        import registry_reconciler as rr

        contract = derive_verification_contract(
            self._board_admission("TASK-2026-08-24-9002-pin-check", "single")
        )
        contract_text = json.dumps(contract, sort_keys=True, separators=(",", ":"))
        digest = hashlib.sha256(contract_text.encode("ascii")).hexdigest()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)

            def check() -> None:
                dcb.require_registry_contract_pin(
                    root,
                    contract["task_id"],
                    contract=contract,
                    declared_sha256=digest,
                )

            # No registry at all: nothing to compare.
            check()
            registry = self._pin_registry_entry(
                root, "TASK-OTHER", {"delivery_attempt_id": "d-" + "1" * 32}
            )
            with mock.patch.object(rr, "REGISTRY_PATH", registry):
                # No entry for this task, then an entry that predates pinning.
                check()
                self._pin_registry_entry(
                    root, contract["task_id"], {"delivery_generation": 1}
                )
                check()
                # A present digest pin that disagrees is fatal on its own.
                self._pin_registry_entry(
                    root,
                    contract["task_id"],
                    {"verification_contract_sha256": "0" * 64},
                )
                with self.assertRaisesRegex(dcb.DispatchContextError, "registry"):
                    check()
                # A pinned object that disagrees is fatal even when the digest
                # row is absent.
                divergent = json.loads(json.dumps(contract))
                divergent["deliverable_review_policy"]["required"] = False
                self._pin_registry_entry(
                    root,
                    contract["task_id"],
                    {"verification_contract": divergent},
                )
                with self.assertRaisesRegex(dcb.DispatchContextError, "registry"):
                    check()

    def test_scope_parser_rejects_traversal_and_absolute_paths(self) -> None:
        for raw in ("[../../outside]", '["/absolute/path"]', "[.]"):
            with self.subTest(raw=raw):
                with self.assertRaises(dcb.DispatchContextError):
                    dcb.parse_scope(raw, field="write_scope")

    def test_ordinary_packet_can_declare_evidence_outputs(self) -> None:
        """A packet declares exact evidence files without scanning its worktree."""

        poc = "_state/v4-audit/example/poc.py"
        log = "_state/v4-audit/example/repro.log"
        self.assertEqual(
            dcb.packet_evidence_outputs(
                {"evidence_outputs": f"[{poc}, {log}]"},
                ("_state/v4-audit/example/",),
            ),
            (
                {"path": poc, "role": "declared-evidence", "declared_by": "evidence_outputs"},
                {"path": log, "role": "declared-evidence", "declared_by": "evidence_outputs"},
            ),
        )
        for raw, scope, expected in (
            (f"[{poc}]", ("_state/other/",), "outside packet write_scope"),
            (f"[{poc}, {poc}]", ("_state/v4-audit/example/",), "duplicate"),
            ("[_state/v4-audit/example/]", ("_state/v4-audit/example/",), "exact files"),
            (f"[../{poc}]", ("_state/v4-audit/example/",), "evidence_outputs"),
            (f"{poc}", ("_state/v4-audit/example/",), "inline list"),
        ):
            with self.subTest(evidence_outputs=raw):
                with self.assertRaisesRegex(dcb.DispatchContextError, expected):
                    dcb.packet_evidence_outputs({"evidence_outputs": raw}, scope)
        over_bound = ", ".join(
            f"_state/v4-audit/example/poc{index}.py"
            for index in range(dcb.MAXIMUM_EVIDENCE_OUTPUTS + 1)
        )
        with self.assertRaisesRegex(dcb.DispatchContextError, "at most"):
            dcb.packet_evidence_outputs(
                {"evidence_outputs": f"[{over_bound}]"},
                ("_state/v4-audit/example/",),
            )

class OutputBridgeTests(unittest.TestCase):
    def test_bridge_rejects_malformed_scope_and_nonempty_scope_mismatch(self) -> None:
        task_id = "TASK-2026-07-24-9996-advisory-bridge"
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for scope in (None, "[]", {}, [None], ["unrelated.md"]):
                with self.subTest(scope=scope):
                    authority = self._authority(task_id)
                    authority["write_paths"] = scope
                    with self.assertRaisesRegex(dcb.DispatchContextError, "write scope is invalid"):
                        dcb.prepare_worktree_outputs(root, root, authority)

    @staticmethod
    def _authority(task_id: str) -> dict[str, object]:
        result = "_state/cutover-canary/ok.md"
        return {
            "task_id": task_id,
            "lane": "codex",
            "write_paths": [result],
            "expected_result_path": result,
            "expected_outbox_path": (
                f"departments/coding/outbox/{task_id}-response.md"
            ),
        }

    def test_artifact_is_promoted_before_valid_envelope_and_retry_is_idempotent(
        self,
    ) -> None:
        task_id = "TASK-2026-07-23-9991-bridge"
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "main"
            worktree = Path(directory) / "worktree"
            (root / "departments" / "coding" / "outbox").mkdir(parents=True)
            result = worktree / "_state" / "cutover-canary" / "ok.md"
            result.parent.mkdir(parents=True)
            result.write_text("OK\n", encoding="utf-8")
            envelope = (
                worktree
                / "departments"
                / "coding"
                / "outbox"
                / f"{task_id}-response.md"
            )
            envelope.parent.mkdir(parents=True)
            envelope.write_text(
                "---\n"
                f"id: {task_id}-response\n"
                f"in_response_to: {task_id}\n"
                "from: gpt-codex\n"
                "to: chrono\n"
                "type: RESULT\n"
                "status: complete\n"
                "return_artifact: _state/cutover-canary/ok.md\n"
                "---\n\n"
                "Canary completed.\n",
                encoding="utf-8",
            )

            receipt = dcb.bridge_worktree_outputs(
                root, worktree, self._authority(task_id)
            )
            self.assertEqual(
                (root / "_state" / "cutover-canary" / "ok.md").read_text(),
                "OK\n",
            )
            self.assertTrue(
                (
                    root
                    / "departments"
                    / "coding"
                    / "outbox"
                    / f"{task_id}-response.md"
                ).is_file()
            )
            self.assertEqual(receipt["status"], "complete")
            self.assertTrue(receipt["artifact_published"])
            self.assertTrue(receipt["envelope_published"])

            retry = dcb.bridge_worktree_outputs(
                root, worktree, self._authority(task_id)
            )
            self.assertTrue(retry["artifact_idempotent"])
            self.assertTrue(retry["envelope_idempotent"])

    def _stage_run_close(
        self,
        directory: str,
        *,
        task_id: str,
        run_id: str,
    ) -> tuple[Path, Path, dict[str, object], str]:
        root = Path(directory) / "main"
        worktree = Path(directory) / "worktree"
        (root / "departments" / "coding" / "outbox").mkdir(parents=True)
        result_relative = "_state/cutover-canary/close.md"
        result = worktree / result_relative
        result.parent.mkdir(parents=True)
        result.write_text("Run close package.\n", encoding="utf-8")
        manifest_relative = f"_state/runs/{run_id}/manifest.yaml"
        manifest = worktree / manifest_relative
        manifest.parent.mkdir(parents=True)
        manifest.write_text('{"schema_version":"verification-run/v1"}\n', encoding="utf-8")
        envelope = (
            worktree / "departments" / "coding" / "outbox" / f"{task_id}-response.md"
        )
        envelope.parent.mkdir(parents=True)
        envelope.write_text(
            "---\n"
            f"id: {task_id}-response\n"
            f"in_response_to: {task_id}\n"
            "from: gpt-codex\n"
            "to: chrono\n"
            "type: RESULT\n"
            "status: complete\n"
            f"return_artifact: {result_relative}\n"
            "---\n\n"
            "Run close completed.\n",
            encoding="utf-8",
        )
        authority = {
            **self._authority(task_id),
            "expected_result_path": result_relative,
            "attempt_id": "d-" + "c" * 32,
            "generation": 1,
            "run_id": run_id,
            "mode_profile": "modeless",
            "write_paths": [result_relative, manifest_relative],
            "evidence_outputs": [
                {
                    "path": manifest_relative,
                    "role": "mode-exit-manifest",
                    "declared_by": "evidence_outputs",
                }
            ],
        }
        return root, worktree, authority, manifest_relative

    def test_run_close_pass_record_releases_result_and_envelope(self) -> None:
        task_id = "TASK-2026-08-11-0771-run-close-pass"
        run_id = "V4-RUN-CLOSE-PASS"
        with tempfile.TemporaryDirectory() as directory:
            root, worktree, authority, manifest_relative = self._stage_run_close(
                directory, task_id=task_id, run_id=run_id
            )
            prepared = dcb.prepare_worktree_outputs(root, worktree, authority)
            resolved_root = root.resolve()
            result = resolved_root / str(authority["expected_result_path"])
            envelope = resolved_root / str(authority["expected_outbox_path"])
            state_record = resolved_root / "_state" / "vibecoding-check" / f"{run_id}.md"
            state_text = (
                "---\n"
                f"run_id: {run_id}\n"
                "mode: modeless\n"
                "verdict: PASS\n"
                "---\n\n"
                "# Run close PASS canary\n"
            )

            def passing_verifier(command, **kwargs):
                self.assertEqual(command[0], "/bin/bash")
                self.assertTrue((resolved_root / manifest_relative).is_file())
                self.assertFalse(result.exists())
                self.assertFalse(envelope.exists())
                state_record.parent.mkdir(parents=True)
                state_record.write_text(state_text, encoding="utf-8")
                return subprocess.CompletedProcess(
                    command,
                    0,
                    stdout=f"State: {state_record}\nVerdict tier: 0 (PASS)\n",
                    stderr="",
                )

            with mock.patch.object(dcb.subprocess, "run", side_effect=passing_verifier):
                receipt = dcb.publish_prepared_worktree_outputs(root, prepared)

            self.assertEqual(state_record.read_text(encoding="utf-8"), state_text)
            self.assertTrue(result.is_file())
            self.assertTrue(envelope.is_file())
            self.assertEqual(
                receipt["mode_exit_verification"]["verdict"],
                "PASS",
            )

    def test_run_close_retry_record_blocks_result_and_envelope(self) -> None:
        task_id = "TASK-2026-08-11-0772-run-close-retry"
        run_id = "V4-RUN-CLOSE-RETRY"
        with tempfile.TemporaryDirectory() as directory:
            root, worktree, authority, manifest_relative = self._stage_run_close(
                directory, task_id=task_id, run_id=run_id
            )
            prepared = dcb.prepare_worktree_outputs(root, worktree, authority)
            resolved_root = root.resolve()
            result = resolved_root / str(authority["expected_result_path"])
            envelope = resolved_root / str(authority["expected_outbox_path"])
            state_record = resolved_root / "_state" / "vibecoding-check" / f"{run_id}.md"
            state_text = (
                "---\n"
                f"run_id: {run_id}\n"
                "mode: modeless\n"
                "verdict: RETRY-NEEDED\n"
                "---\n\n"
                "# Run close RETRY canary\n"
            )

            def failing_verifier(command, **kwargs):
                self.assertTrue((resolved_root / manifest_relative).is_file())
                self.assertFalse(result.exists())
                self.assertFalse(envelope.exists())
                state_record.parent.mkdir(parents=True)
                state_record.write_text(state_text, encoding="utf-8")
                return subprocess.CompletedProcess(
                    command,
                    2,
                    stdout=f"State: {state_record}\nVerdict tier: 2 (RETRY)\n",
                    stderr="",
                )

            with (
                mock.patch.object(dcb.subprocess, "run", side_effect=failing_verifier),
                self.assertRaisesRegex(
                    dcb.ModeExitVerificationError,
                    "blocked settlement.*RETRY-NEEDED",
                ),
            ):
                dcb.publish_prepared_worktree_outputs(root, prepared)

            self.assertEqual(state_record.read_text(encoding="utf-8"), state_text)
            self.assertTrue((resolved_root / manifest_relative).is_file())
            self.assertFalse(result.exists())
            self.assertFalse(envelope.exists())

    def test_invalid_envelope_never_promotes_artifact(self) -> None:
        task_id = "TASK-2026-07-23-9992-bridge"
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "main"
            worktree = Path(directory) / "worktree"
            (root / "departments" / "coding" / "outbox").mkdir(parents=True)
            result = worktree / "_state" / "cutover-canary" / "ok.md"
            result.parent.mkdir(parents=True)
            result.write_text("OK\n", encoding="utf-8")
            envelope = (
                worktree
                / "departments"
                / "coding"
                / "outbox"
                / f"{task_id}-response.md"
            )
            envelope.parent.mkdir(parents=True)
            envelope.write_text("---\nstatus: complete\n---\n", encoding="utf-8")

            with self.assertRaises(dcb.DispatchContextError):
                dcb.bridge_worktree_outputs(root, worktree, self._authority(task_id))
            self.assertFalse((root / "_state" / "cutover-canary" / "ok.md").exists())

    def test_advisory_completed_envelope_promotes_nonempty_artifact(self) -> None:
        task_id = "TASK-2026-07-24-9996-advisory-bridge"
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "main"
            worktree = Path(directory) / "worktree"
            (root / "departments" / "coding" / "outbox").mkdir(parents=True)
            result = worktree / "_state" / "cutover-canary" / "ok.md"
            result.parent.mkdir(parents=True)
            result.write_text("Independent opinion.\n", encoding="utf-8")
            envelope = (
                worktree
                / "departments"
                / "coding"
                / "outbox"
                / f"{task_id}-response.md"
            )
            envelope.parent.mkdir(parents=True)
            envelope.write_text(
                "---\n"
                f"id: {task_id}-response\n"
                f"in_response_to: {task_id}\n"
                "from: gpt-codex\n"
                "to: chrono\n"
                "type: RESULT\n"
                "status: completed\n"
                "return_artifact: _state/cutover-canary/ok.md\n"
                "---\n\n"
                "Advisory completed.\n",
                encoding="utf-8",
            )

            receipt = dcb.bridge_worktree_outputs(
                root, worktree, self._authority(task_id)
            )

            self.assertEqual(receipt["status"], "complete")
            self.assertTrue(receipt["artifact_published"])
            self.assertTrue(receipt["envelope_published"])

    def test_controller_blocked_completion_is_artifact_first(self) -> None:
        task_id = "TASK-2026-07-23-9993-bridge"
        attempt_id = "d-" + "7" * 32
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "departments" / "coding" / "outbox").mkdir(parents=True)
            receipt = dcb.publish_blocked_completion(
                repo_root=root,
                task_id=task_id,
                lane="codex",
                return_artifact="_state/cutover-canary/blocked.md",
                compatibility_namespace="coding",
                reason="supervisor returned 75",
                failure_class="cli_missing",
                attempt_id=attempt_id,
                generation=3,
            )
            self.assertTrue(
                (root / "_state" / "cutover-canary" / "blocked.md").is_file()
            )
            response = (
                root / "departments" / "coding" / "outbox" / f"{task_id}-response.md"
            )
            response_text = response.read_text()
            self.assertIn("status: blocked", response_text)
            self.assertIn("failure_class: cli_missing", response_text)
            self.assertIn(f"delivery_attempt_id: {attempt_id}", response_text)
            self.assertIn("delivery_generation: 3", response_text)
            self.assertEqual(receipt["status"], "blocked")

    def test_cli_transport_failure_classes_are_closed(self) -> None:
        self.assertEqual(
            dcb.CLI_TRANSPORT_FAILURE_CLASSES,
            frozenset({"cli_missing", "cli_nonzero", "cli_timeout"}),
        )
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with self.assertRaises(dcb.DispatchContextError):
                dcb.publish_blocked_completion(
                    repo_root=root,
                    task_id="TASK-2026-08-08-9001-cli-class",
                    lane="codex",
                    return_artifact="_state/cli-class/blocked.md",
                    compatibility_namespace="coding",
                    reason="not a transport failure",
                    failure_class="launch",
                )

    def test_atomic_publish_never_replaces_an_existing_destination(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            destination = root / "_state" / "cutover-canary" / "ok.md"
            destination.parent.mkdir(parents=True)
            destination.write_text("existing\n", encoding="utf-8")

            with self.assertRaises(dcb.DispatchContextError):
                dcb._atomic_publish(
                    root,
                    "_state/cutover-canary/ok.md",
                    b"replacement\n",
                    label="return artifact",
                )
            self.assertEqual(destination.read_text(encoding="utf-8"), "existing\n")

    def test_ordinary_packet_evidence_is_promoted_from_creation_bound_bytes(
        self,
    ) -> None:
        """The full P3.5 path for an ordinary packet.

        The packet declares a PoC and a repro log; both are read and hashed at
        preparation, before integration or worktree cleanup can touch them, and
        published from those captured bytes with producer provenance. Mutating
        the worktree copies after preparation must not change what is promoted.
        """

        task_id = "TASK-2026-08-11-0501-ordinary-evidence"
        attempt_id = "d-" + "a" * 32
        run_id = "V4-ORDINARY-EVIDENCE-TEST"
        poc_relative = "_state/v4-audit/p3-r2/poc.py"
        log_relative = "_state/v4-audit/p3-r2/repro.log"
        original = {
            poc_relative: b"print('proof of concept')\n",
            log_relative: b"repro: 1 of 1 attempts reproduced\n",
        }
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "main"
            worktree = Path(directory) / "worktree"
            (root / "departments" / "coding" / "outbox").mkdir(parents=True)
            result = worktree / "_state" / "cutover-canary" / "ok.md"
            result.parent.mkdir(parents=True)
            result.write_text("OK\n", encoding="utf-8")
            for relative, data in original.items():
                path = worktree / relative
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(data)
            envelope = (
                worktree / "departments" / "coding" / "outbox" / f"{task_id}-response.md"
            )
            envelope.parent.mkdir(parents=True)
            envelope.write_text(
                "---\n"
                f"id: {task_id}-response\n"
                f"in_response_to: {task_id}\n"
                "from: claude\n"
                "to: chrono\n"
                "type: RESULT\n"
                "status: complete\n"
                "return_artifact: _state/cutover-canary/ok.md\n"
                "---\n\n"
                "Ordinary evidence completed.\n",
                encoding="utf-8",
            )
            authority = {
                **self._authority(task_id),
                "attempt_id": attempt_id,
                "generation": 2,
                "run_id": run_id,
                "write_paths": ["_state/cutover-canary/ok.md", "_state/v4-audit/p3-r2/"],
                "evidence_outputs": [
                    {
                        "path": relative,
                        "role": "declared-evidence",
                        "declared_by": "evidence_outputs",
                    }
                    for relative in original
                ],
            }

            prepared = dcb.prepare_worktree_outputs(root, worktree, authority)
            for relative in original:
                (worktree / relative).write_bytes(b"mutated after preparation\n")
            receipt = dcb.publish_prepared_worktree_outputs(root, prepared)

            promotions = {
                promotion["source_path"]: promotion
                for promotion in receipt["artifact_promotions"]
            }
            self.assertEqual(set(promotions), set(original))
            for relative, data in original.items():
                self.assertEqual((root / relative).read_bytes(), data)
                promotion = promotions[relative]
                self.assertEqual(promotion["schema"], "artifact-promotion/v1")
                self.assertEqual(promotion["role"], "declared-evidence")
                self.assertEqual(promotion["declared_by"], "evidence_outputs")
                self.assertEqual(promotion["destination_path"], relative)
                self.assertEqual(
                    promotion["content_sha256"], hashlib.sha256(data).hexdigest()
                )
                self.assertEqual(
                    promotion["producer"],
                    {
                        "task_id": task_id,
                        "attempt_id": attempt_id,
                        "generation": 2,
                        "run_id": run_id,
                    },
                )

    def test_declared_ordinary_evidence_that_is_absent_blocks_completion(self) -> None:
        """Declaring evidence is a commitment, not a hint.

        A missing declared file blocks before anything is published, which is
        what stops a run from settling green while its evidence strands in a
        worktree that is about to be pruned.
        """

        task_id = "TASK-2026-08-11-0502-absent-evidence"
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "main"
            worktree = Path(directory) / "worktree"
            (root / "departments" / "coding" / "outbox").mkdir(parents=True)
            result = worktree / "_state" / "cutover-canary" / "ok.md"
            result.parent.mkdir(parents=True)
            result.write_text("OK\n", encoding="utf-8")
            envelope = (
                worktree / "departments" / "coding" / "outbox" / f"{task_id}-response.md"
            )
            envelope.parent.mkdir(parents=True)
            envelope.write_text(
                "---\n"
                f"id: {task_id}-response\n"
                f"in_response_to: {task_id}\n"
                "from: claude\n"
                "to: chrono\n"
                "type: RESULT\n"
                "status: complete\n"
                "return_artifact: _state/cutover-canary/ok.md\n"
                "---\n\n"
                "Summary.\n",
                encoding="utf-8",
            )
            authority = {
                **self._authority(task_id),
                "attempt_id": "d-" + "b" * 32,
                "generation": 1,
                "run_id": "V4-ABSENT-EVIDENCE-TEST",
                "write_paths": ["_state/cutover-canary/ok.md", "_state/v4-audit/p3-r2/"],
                "evidence_outputs": [
                    {
                        "path": "_state/v4-audit/p3-r2/never-written.py",
                        "role": "declared-evidence",
                        "declared_by": "evidence_outputs",
                    }
                ],
            }
            with self.assertRaises(dcb.DispatchContextError):
                dcb.prepare_worktree_outputs(root, worktree, authority)
            self.assertFalse((root / "_state" / "cutover-canary" / "ok.md").exists())

    def test_concurrent_no_clobber_publish_uses_rename_and_preserves_loser(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            relative = "_state/evidence/race/result.json"
            barrier = threading.Barrier(2)
            original_safe_destination = dcb._safe_destination

            def synchronized_destination(*args, **kwargs):
                destination = original_safe_destination(*args, **kwargs)
                barrier.wait(timeout=5)
                return destination

            def publish(data: bytes):
                try:
                    return (
                        "published",
                        dcb._atomic_publish(
                            root,
                            relative,
                            data,
                            label="evidence record",
                        ),
                    )
                except Exception as exc:  # noqa: BLE001 - race result under test
                    return ("lost", exc)

            contenders = (b'{"writer":"alpha"}\n', b'{"writer":"beta"}\n')
            with (
                mock.patch.object(
                    dcb, "_safe_destination", side_effect=synchronized_destination
                ),
                # The contract is temp + fsync + no-replace RENAME. The old
                # hard-link publisher fails this test even if it happens not to
                # clobber during one scheduler interleaving.
                mock.patch.object(
                    dcb.os,
                    "link",
                    side_effect=AssertionError("hard-link publication is forbidden"),
                ),
                ThreadPoolExecutor(max_workers=2) as executor,
            ):
                outcomes = list(executor.map(publish, contenders))

            self.assertEqual([item[0] for item in outcomes].count("published"), 1)
            self.assertEqual([item[0] for item in outcomes].count("lost"), 1)
            losing_error = next(item[1] for item in outcomes if item[0] == "lost")
            self.assertIsInstance(losing_error, dcb.DispatchContextError)
            destination = root / relative
            winner = destination.read_bytes()
            loser = next(data for data in contenders if data != winner)
            staging = list(destination.parent.glob(f".{destination.name}.bridge.*"))
            self.assertEqual(len(staging), 1)
            self.assertEqual(staging[0].read_bytes(), loser)

    def _stage_completion(
        self,
        directory: str,
        task_id: str,
        *,
        envelope_text: str,
        artifact_text: str = "OK\n",
    ) -> tuple[Path, Path]:
        """Lay out a worktree with a real artifact and a raw worker envelope."""
        root = Path(directory) / "main"
        worktree = Path(directory) / "worktree"
        (root / "departments" / "coding" / "outbox").mkdir(parents=True)
        result = worktree / "_state" / "cutover-canary" / "ok.md"
        result.parent.mkdir(parents=True)
        if artifact_text:
            result.write_text(artifact_text, encoding="utf-8")
        envelope = (
            worktree / "departments" / "coding" / "outbox" / f"{task_id}-response.md"
        )
        envelope.parent.mkdir(parents=True)
        envelope.write_text(envelope_text, encoding="utf-8")
        return root, worktree

    def test_noncanonical_status_is_normalized_and_promoted(self) -> None:
        # The exact K3-wiring repro: a worker minted `complete_with_scoped_exclusion`
        # over real, complete work. Normalize the status intent to `complete` and
        # promote instead of stranding the finished run.
        task_id = "TASK-2026-07-26-8001-normalize"
        with tempfile.TemporaryDirectory() as directory:
            root, worktree = self._stage_completion(
                directory,
                task_id,
                envelope_text=(
                    "---\n"
                    f"id: {task_id}-response\n"
                    f"in_response_to: {task_id}\n"
                    "from: gpt-codex\n"
                    "to: chrono\n"
                    "type: RESULT\n"
                    "status: complete_with_scoped_exclusion\n"
                    "return_artifact: _state/cutover-canary/ok.md\n"
                    "---\n\n"
                    "Wired K3 with one scoped exclusion.\n"
                ),
            )
            receipt = dcb.bridge_worktree_outputs(
                root, worktree, self._authority(task_id)
            )
            self.assertEqual(receipt["status"], "complete")
            self.assertTrue(receipt["envelope_published"])
            published = (
                root / "departments" / "coding" / "outbox" / f"{task_id}-response.md"
            ).read_text(encoding="utf-8")
            self.assertIn("status: complete\n", published)
            self.assertNotIn("scoped_exclusion", published)
            # The worker's summary prose survives the normalization.
            self.assertIn("Wired K3 with one scoped exclusion.", published)
            # Retry is idempotent because reconstruction is deterministic.
            retry = dcb.bridge_worktree_outputs(
                root, worktree, self._authority(task_id)
            )
            self.assertTrue(retry["envelope_idempotent"])

    def test_missing_and_extra_fields_are_normalized_and_promoted(self) -> None:
        # The offense-track repro: a required field missing AND an unexpected
        # extra field, over complete work. Default the missing field from the
        # trusted launch authority, ignore the extra, and promote.
        task_id = "TASK-2026-07-26-8002-repair"
        with tempfile.TemporaryDirectory() as directory:
            root, worktree = self._stage_completion(
                directory,
                task_id,
                envelope_text=(
                    "---\n"
                    f"id: {task_id}-response\n"
                    f"in_response_to: {task_id}\n"
                    # `from` intentionally omitted (missing required field)
                    "to: chrono\n"
                    "type: RESULT\n"
                    "status: complete\n"
                    "phase: S7\n"  # unexpected extra field
                    "return_artifact: _state/cutover-canary/ok.md\n"
                    "---\n\n"
                    "Offense skills landed.\n"
                ),
            )
            receipt = dcb.bridge_worktree_outputs(
                root, worktree, self._authority(task_id)
            )
            self.assertEqual(receipt["status"], "complete")
            self.assertTrue(receipt["envelope_published"])
            published = (
                root / "departments" / "coding" / "outbox" / f"{task_id}-response.md"
            ).read_text(encoding="utf-8")
            # Missing `from` defaulted from authority (codex lane -> gpt-codex).
            self.assertIn("from: gpt-codex\n", published)
            # Unexpected extra dropped from the canonical envelope.
            self.assertNotIn("phase: S7", published)

    def test_wrong_identity_field_is_repaired_from_authority(self) -> None:
        # A worker that put the wrong lane in `from` should be repaired to the
        # authority value, not stranded.
        task_id = "TASK-2026-07-26-8003-identity"
        with tempfile.TemporaryDirectory() as directory:
            root, worktree = self._stage_completion(
                directory,
                task_id,
                envelope_text=(
                    "---\n"
                    f"id: {task_id}-response\n"
                    f"in_response_to: {task_id}\n"
                    "from: gemini\n"  # wrong lane; authority says codex
                    "to: chrono\n"
                    "type: RESULT\n"
                    "status: complete\n"
                    "return_artifact: _state/cutover-canary/ok.md\n"
                    "---\n\n"
                    "Done.\n"
                ),
            )
            dcb.bridge_worktree_outputs(root, worktree, self._authority(task_id))
            published = (
                root / "departments" / "coding" / "outbox" / f"{task_id}-response.md"
            ).read_text(encoding="utf-8")
            self.assertIn("from: gpt-codex\n", published)
            self.assertNotIn("from: gemini", published)

    def test_empty_summary_still_blocks(self) -> None:
        # Genuinely-empty report (no summary) is NOT a recoverable metadata
        # deviation; it must still block and never promote the artifact.
        task_id = "TASK-2026-07-26-8004-empty"
        with tempfile.TemporaryDirectory() as directory:
            root, worktree = self._stage_completion(
                directory,
                task_id,
                envelope_text=(
                    "---\n"
                    f"id: {task_id}-response\n"
                    f"in_response_to: {task_id}\n"
                    "from: gpt-codex\n"
                    "to: chrono\n"
                    "type: RESULT\n"
                    "status: complete\n"
                    "return_artifact: _state/cutover-canary/ok.md\n"
                    "---\n\n"
                    "   \n"
                ),
            )
            with self.assertRaises(dcb.DispatchContextError):
                dcb.bridge_worktree_outputs(root, worktree, self._authority(task_id))
            self.assertFalse((root / "_state" / "cutover-canary" / "ok.md").exists())

    def test_absent_artifact_still_blocks(self) -> None:
        # No return artifact = genuinely-missing work; still blocks even with a
        # perfectly-formed envelope.
        task_id = "TASK-2026-07-26-8005-noartifact"
        with tempfile.TemporaryDirectory() as directory:
            root, worktree = self._stage_completion(
                directory,
                task_id,
                artifact_text="",  # no artifact written
                envelope_text=(
                    "---\n"
                    f"id: {task_id}-response\n"
                    f"in_response_to: {task_id}\n"
                    "from: gpt-codex\n"
                    "to: chrono\n"
                    "type: RESULT\n"
                    "status: complete\n"
                    "return_artifact: _state/cutover-canary/ok.md\n"
                    "---\n\n"
                    "Claims done but wrote nothing.\n"
                ),
            )
            with self.assertRaises(dcb.DispatchContextError):
                dcb.bridge_worktree_outputs(root, worktree, self._authority(task_id))

    def test_unrecognized_status_defaults_to_blocked(self) -> None:
        # An unmappable status cannot authorize integration or auto-completion.
        task_id = "TASK-2026-07-26-8006-unknown"
        with tempfile.TemporaryDirectory() as directory:
            root, worktree = self._stage_completion(
                directory,
                task_id,
                envelope_text=(
                    "---\n"
                    f"id: {task_id}-response\n"
                    f"in_response_to: {task_id}\n"
                    "from: gpt-codex\n"
                    "to: chrono\n"
                    "type: RESULT\n"
                    "status: partially_maybe\n"
                    "return_artifact: _state/cutover-canary/ok.md\n"
                    "---\n\n"
                    "Ambiguous outcome.\n"
                ),
            )
            receipt = dcb.bridge_worktree_outputs(
                root, worktree, self._authority(task_id)
            )
            self.assertEqual(receipt["status"], "blocked")

    def test_coerce_status_mapping(self) -> None:
        self.assertEqual(dcb._coerce_status("complete"), "complete")
        self.assertEqual(dcb._coerce_status("completed"), "complete")
        self.assertEqual(dcb._coerce_status("needs_review"), "needs_review")
        self.assertEqual(dcb._coerce_status("blocked"), "blocked")
        self.assertEqual(
            dcb._coerce_status("complete_with_scoped_exclusion"), "complete"
        )
        self.assertEqual(dcb._coerce_status("done"), "complete")
        self.assertEqual(dcb._coerce_status("failed"), "blocked")
        self.assertEqual(dcb._coerce_status("blocked_on_review"), "blocked")
        # CC-17: `needs_human` is its own escalation level (an operator decision
        # is owed), not a synonym for `needs_review`. The injected no-delete rule
        # instructs workers to emit it, so downgrading it here silently dropped
        # the escalation. It must survive verbatim.
        self.assertEqual(dcb._coerce_status("needs_human"), "needs_human")
        self.assertEqual(dcb._coerce_status("needs human review"), "needs_human")
        self.assertEqual(
            dcb._coerce_status("awaiting operator approval"), "needs_human"
        )
        self.assertEqual(dcb._coerce_status(""), "blocked")
        self.assertEqual(dcb._coerce_status("wat"), "blocked")


class CandidateHealthCausationTests(unittest.TestCase):
    """Whole-tree failures block only when absent from the admitted base."""

    def _git(self, root: Path, *args: str) -> None:
        completed = subprocess.run(
            ("git", *args),
            cwd=str(root),
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)

    def _repo(
        self, directory: str, *, existing: str, introduced: str
    ) -> tuple[Path, Path]:
        root = Path(directory) / "repo"
        root.mkdir()
        self._git(root, "init", "-q")
        self._git(root, "checkout", "-q", "-b", "v2")
        self._git(root, "config", "user.name", "Candidate Health Test")
        self._git(root, "config", "user.email", "health@example.invalid")
        (root / "shared").mkdir()
        (root / "shared/specialist-runtime-map.tsv").write_text(
            "specialist\tprimary_lane\n", encoding="utf-8"
        )
        (root / "existing.txt").write_text(existing + "\n", encoding="utf-8")
        (root / "introduced.txt").write_text(
            introduced + "\n", encoding="utf-8"
        )
        (root / "unrelated.txt").write_text("base\n", encoding="utf-8")
        self._git(root, "add", ".")
        self._git(root, "commit", "-q", "-m", "admitted base")

        verifier = Path(directory) / "health.sh"
        verifier.write_text(
            "#!/bin/bash\n"
            "status=0\n"
            "if [[ $(<\"${VAULT_ROOT}/existing.txt\") == red ]]; then\n"
            "  echo 'existing.txt: FAIL' >&2\n"
            "  status=1\n"
            "fi\n"
            "if [[ $(<\"${VAULT_ROOT}/introduced.txt\") == red ]]; then\n"
            "  echo 'introduced.txt: FAIL' >&2\n"
            "  status=1\n"
            "fi\n"
            "exit ${status}\n",
            encoding="utf-8",
        )
        return root, verifier

    def _verify(self, root: Path, verifier: Path, *write_paths: str) -> dict[str, object]:
        with mock.patch.object(dcb, "RESIDUE_HEALTH_VERIFIER", verifier), mock.patch.dict(
            os.environ, {"SQUAD_BASE_BRANCH": "v2"}, clear=False
        ):
            return dcb._verify_candidate_tree_health(root, write_paths, ())

    def test_inherited_failure_does_not_block_unrelated_diff(self) -> None:
        """A diagnostic present at BASE is warned, not denied."""

        with tempfile.TemporaryDirectory() as directory:
            root, verifier = self._repo(
                directory, existing="red", introduced="green"
            )
            (root / "unrelated.txt").write_text("candidate\n", encoding="utf-8")

            with mock.patch("sys.stderr") as stderr:
                health = self._verify(root, verifier, "unrelated.txt")

            self.assertTrue(stderr.write.called)
            self.assertEqual(health["status"], "inherited_failure")
            self.assertEqual(health["candidate_exit"], 1)
            self.assertEqual(health["base_exit"], 1)

    def _bridge(self, root: Path, verifier: Path, base_branch: str) -> dict[str, object]:
        fixture = AliasedOutputBridgeTests
        response = root / fixture.OUTBOX_RELATIVE
        response.parent.mkdir(parents=True, exist_ok=True)
        response.write_text(fixture._raw_response_text(), encoding="utf-8")
        destination = root.parent / "main"
        destination.mkdir()
        authority = fixture._authority()
        authority["write_paths"].append("introduced.txt")
        with mock.patch.object(dcb, "RESIDUE_HEALTH_VERIFIER", verifier), mock.patch.dict(
            os.environ, {"SQUAD_BASE_BRANCH": base_branch}, clear=False
        ):
            return dcb.bridge_worktree_outputs(destination, root, authority)

    def test_unmeasured_base_is_recorded_in_published_receipt(self) -> None:
        for branch, reason in (("", "SQUAD_BASE_BRANCH is unavailable"),
                               ("absent", "cannot derive admitted merge-base")):
            with self.subTest(branch=branch), tempfile.TemporaryDirectory() as directory:
                root, verifier = self._repo(directory, existing="green", introduced="green")
                (root / "introduced.txt").write_text("red\n", encoding="utf-8")
                with mock.patch("sys.stderr") as stderr:
                    receipt = self._bridge(root, verifier, branch)
                health = receipt["candidate_tree_health"]
                self.assertEqual(health["status"], "fail_open")
                self.assertIn(reason, health["reason"])
                self.assertEqual(health["candidate_exit"], 1)
                self.assertIsNone(health["base_exit"])
                self.assertTrue(receipt["envelope_published"])
                self.assertIn("could not be compared", "".join(
                    str(call.args[0]) for call in stderr.write.call_args_list))

    def test_healthy_candidate_has_passed_receipt(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root, verifier = self._repo(directory, existing="green", introduced="green")
            receipt = self._bridge(root, verifier, "v2")
            self.assertEqual(receipt["candidate_tree_health"], {
                "status": "passed", "candidate_exit": 0})

    def test_measured_new_failure_prevents_publication(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root, verifier = self._repo(directory, existing="green", introduced="green")
            (root / "introduced.txt").write_text("red\n", encoding="utf-8")
            with self.assertRaisesRegex(dcb.DispatchContextError, "exit=1 output=introduced.txt: FAIL"):
                self._bridge(root, verifier, "v2")
            self.assertFalse((root.parent / "main" / AliasedOutputBridgeTests.OUTBOX_RELATIVE).exists())

    def test_new_failure_blocks_when_base_is_healthy(self) -> None:
        """A candidate-only diagnostic still blocks residue promotion."""

        with tempfile.TemporaryDirectory() as directory:
            root, verifier = self._repo(
                directory, existing="green", introduced="green"
            )
            (root / "introduced.txt").write_text("red\n", encoding="utf-8")

            with self.assertRaisesRegex(
                dcb.DispatchContextError,
                "candidate tree health check refused residue promotion",
            ):
                self._verify(root, verifier, "introduced.txt")

    def test_new_failure_blocks_alongside_inherited_failure(self) -> None:
        """An inherited failure cannot mask a second candidate-only failure."""

        with tempfile.TemporaryDirectory() as directory:
            root, verifier = self._repo(
                directory, existing="red", introduced="green"
            )
            (root / "introduced.txt").write_text("red\n", encoding="utf-8")

            with self.assertRaisesRegex(
                dcb.DispatchContextError,
                "candidate tree health check refused residue promotion",
            ):
                self._verify(root, verifier, "introduced.txt")


class AliasedOutputBridgeTests(unittest.TestCase):
    """The standard packet shape: return_artifact IS the outbox envelope path.

    Regression for the 2026-08-18 board incident: ~a dozen consecutive
    completions auto-closed `blocked` with "response envelope destination
    already differs" over finished, correct work. The bridge published the raw
    artifact first and the pin-carrying envelope second at the SAME aliased
    path, colliding with its own first write.
    """

    TASK_ID = "TASK-2026-08-18-9001-aliased"
    ATTEMPT_ID = "d-" + "a" * 32
    OUTBOX_RELATIVE = f"departments/coding/outbox/{TASK_ID}-response.md"

    @classmethod
    def _authority(cls) -> dict[str, object]:
        return {
            "task_id": cls.TASK_ID,
            "lane": "codex",
            "write_paths": [cls.OUTBOX_RELATIVE],
            "expected_result_path": cls.OUTBOX_RELATIVE,
            "expected_outbox_path": cls.OUTBOX_RELATIVE,
            # Live board launches always carry the CC-03 fence, which is what
            # guarantees the rendered envelope differs from the worker's raw
            # file. The original fixtures omitted it and never saw this bug.
            "reconciliation_echo": {
                "delivery_attempt_id": cls.ATTEMPT_ID,
                "delivery_generation": "1",
            },
        }

    @classmethod
    def _raw_response_text(cls) -> str:
        return (
            "---\n"
            f"id: {cls.TASK_ID}-response\n"
            f"in_response_to: {cls.TASK_ID}\n"
            "from: gpt-codex\n"
            "to: chrono\n"
            "type: RESULT\n"
            "status: complete\n"
            f"return_artifact: {cls.OUTBOX_RELATIVE}\n"
            "---\n\n"
            "Aliased completion: the full report body.\n"
        )

    def _stage(self, directory: str) -> tuple[Path, Path, Path]:
        root = Path(directory) / "main"
        worktree = Path(directory) / "worktree"
        (root / "departments" / "coding" / "outbox").mkdir(parents=True)
        response = worktree / self.OUTBOX_RELATIVE
        response.parent.mkdir(parents=True)
        response.write_text(self._raw_response_text(), encoding="utf-8")
        return root, worktree, root / self.OUTBOX_RELATIVE

    def test_aliased_completion_promotes_one_canonical_envelope(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root, worktree, destination = self._stage(directory)
            receipt = dcb.bridge_worktree_outputs(
                root, worktree, self._authority()
            )
            self.assertEqual(receipt["status"], "complete")
            self.assertTrue(receipt["artifact_published"])
            self.assertTrue(receipt["envelope_published"])
            self.assertEqual(receipt["artifact_path"], receipt["envelope_path"])
            self.assertEqual(
                receipt["artifact_sha256"], receipt["envelope_sha256"]
            )
            published = destination.read_text(encoding="utf-8")
            # Canonical: trusted pins present, worker prose preserved.
            self.assertIn(f"delivery_attempt_id: {self.ATTEMPT_ID}\n", published)
            self.assertIn("delivery_generation: 1\n", published)
            self.assertIn("status: complete\n", published)
            self.assertIn("Aliased completion: the full report body.", published)
            # Retry is idempotent because rendering is deterministic.
            retry = dcb.bridge_worktree_outputs(root, worktree, self._authority())
            self.assertTrue(retry["artifact_idempotent"])
            self.assertTrue(retry["envelope_idempotent"])

    def test_aliased_promotion_reclaims_interrupted_artifact_write(self) -> None:
        # The exact state the pre-fix bug left behind: the worker's raw
        # response landed at the destination (artifact write succeeded), the
        # envelope write refused, the task auto-closed blocked. A re-promotion
        # of the same completion must reconcile, not refuse.
        with tempfile.TemporaryDirectory() as directory:
            root, worktree, destination = self._stage(directory)
            destination.write_text(self._raw_response_text(), encoding="utf-8")
            receipt = dcb.bridge_worktree_outputs(
                root, worktree, self._authority()
            )
            self.assertTrue(receipt["envelope_published"])
            published = destination.read_text(encoding="utf-8")
            self.assertIn(f"delivery_attempt_id: {self.ATTEMPT_ID}\n", published)

    def test_aliased_promotion_reclaims_prior_blocked_stub(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root, worktree, destination = self._stage(directory)
            destination.write_text(
                "blocked\n\n"
                f"# Board dispatch blocked — {self.TASK_ID}\n\n"
                "Controller reason: earlier generation refused\n",
                encoding="utf-8",
            )
            receipt = dcb.bridge_worktree_outputs(
                root, worktree, self._authority()
            )
            self.assertTrue(receipt["envelope_published"])
            self.assertIn(
                f"delivery_attempt_id: {self.ATTEMPT_ID}\n",
                destination.read_text(encoding="utf-8"),
            )

    def test_aliased_promotion_still_refuses_unrelated_destination(self) -> None:
        # The clobber protection is intact: bytes that are neither this task's
        # own raw response nor its blocked stub stay refused.
        with tempfile.TemporaryDirectory() as directory:
            root, worktree, destination = self._stage(directory)
            destination.write_text(
                "---\nid: someone-else\n---\n\nAnother task's file.\n",
                encoding="utf-8",
            )
            with self.assertRaisesRegex(
                dcb.DispatchContextError,
                "response envelope destination already differs",
            ):
                dcb.bridge_worktree_outputs(root, worktree, self._authority())
            self.assertIn(
                "Another task's file.",
                destination.read_text(encoding="utf-8"),
            )


if __name__ == "__main__":
    unittest.main()
