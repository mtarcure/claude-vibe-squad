from __future__ import annotations

import csv
import importlib.util
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock


ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/python"))
import gen_runtime_tool_summary  # noqa: E402
from specialist_capability_source import (  # noqa: E402
    LANES,
    WORK_TYPES,
    SURFACE_SCHEMA,
    CapabilityRef,
    CapabilitySourceError,
    SOURCE_RELATIVE,
    accepted_source_sha256s,
    available_arrays,
    load_source,
    role_surface_payload,
    role_surface_sha256,
    source_sha256,
)

VALIDATOR_SPEC = importlib.util.spec_from_file_location(
    "validate_capability_homes_source_tests",
    ROOT / "scripts/python/validate_capability_homes.py",
)
validator = importlib.util.module_from_spec(VALIDATOR_SPEC)
assert VALIDATOR_SPEC.loader is not None
VALIDATOR_SPEC.loader.exec_module(validator)

REGISTRY_SPEC = importlib.util.spec_from_file_location(
    "lane_adapter_registry_source_tests",
    ROOT / "scripts/python/lane_adapter_registry.py",
)
registry = importlib.util.module_from_spec(REGISTRY_SPEC)
assert REGISTRY_SPEC.loader is not None
REGISTRY_SPEC.loader.exec_module(registry)


class SpecialistCapabilitySourceTests(unittest.TestCase):
    def test_retired_lane_entry_is_rejected(self) -> None:
        payload = json.loads((ROOT / SOURCE_RELATIVE).read_text(encoding="utf-8"))
        retired = json.loads(json.dumps(next(e for e in payload["entries"] if e["lane"] == "claude")))
        retired["lane"] = "kimi"
        payload["entries"].append(retired)
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / SOURCE_RELATIVE.name
            source.write_text(json.dumps(payload), encoding="utf-8")
            with self.assertRaisesRegex(CapabilitySourceError, "invalid lane 'kimi'"):
                load_source(ROOT, source)

    def test_runtime_summary_maps_exactly_the_four_lanes(self) -> None:
        self.assertEqual(set(gen_runtime_tool_summary.LANE_NAMES.values()), set(LANES))

    def test_public_prior_art_operation_promise_is_rejected(self) -> None:
        spec = importlib.util.spec_from_file_location(
            "public_operation_control", ROOT / "model-lanes/check_public_plugin_capabilities.py"
        )
        check = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(check)
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            shutil.copytree(ROOT / "model-lanes", root / "model-lanes")
            for relative in ("shared/specialist-runtime-map.tsv",
                             "tools/export/policy/path-policy.json"):
                path = root / relative
                path.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(ROOT / relative, path)
            planted = "model-lanes/gpt-codex/.codex/agents/operation-control.toml"
            (root / planted).write_text('tools = ["prior_art_check"]\n')
            issues = check.audit(root)
            self.assertEqual(
                {issue["identifier"] for issue in issues if issue["path"] == planted},
                {"chrono-dedup"},
            )
            result = subprocess.run(
                [sys.executable, "-B", str(ROOT / "model-lanes/check_public_plugin_capabilities.py"),
                 "--repo-root", str(root)], capture_output=True, text=True,
            )
            self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
            self.assertTrue(any(issue["path"] == planted
                                for issue in json.loads(result.stdout)["diagnostics"]))

    def test_projection_accepts_current_digest_and_only_explicit_migrations(self) -> None:
        _entries, payload = load_source(ROOT)
        accepted = accepted_source_sha256s(ROOT, payload)
        self.assertEqual(accepted, {source_sha256(ROOT)})
        prior = "a" * 64
        payload["projection_compatible_source_sha256s"] = [prior]
        self.assertEqual(accepted_source_sha256s(ROOT, payload), {source_sha256(ROOT), prior})

    def test_role_surface_payload_is_canonical_and_splits_brokered_mcps(self) -> None:
        entry = {
            "specialist": "example",
            "lane": "claude",
            "coverage": "partial",
            "limitations": ("metadata is not part of the surface",),
            "skills": (
                CapabilityRef("z-skill", "preferred", "available", "lane-inventory"),
                CapabilityRef("a-skill", "required", "installed-skill-root", "installed-skill-root"),
                CapabilityRef("draft", "preferred", "authored:stub", "shared-skills:stub"),
            ),
            "tools": (
                CapabilityRef("z-tool", "preferred", "available", "host-PATH"),
                CapabilityRef("missing", "preferred", "uninstalled", "host-PATH:absent"),
                CapabilityRef("a-tool", "required", "available", "host-PATH"),
            ),
            "mcps": (
                CapabilityRef("lead:paper-search", "preferred", "available", "lane-inventory"),
                CapabilityRef("vault", "required", "available", "lane-inventory"),
            ),
        }

        self.assertEqual(
            role_surface_payload(entry),
            {
                "schema": SURFACE_SCHEMA,
                "lane": "claude",
                "skills": ["a-skill", "z-skill"],
                "tools": ["a-tool", "z-tool"],
                "mcps": ["vault"],
                "brokered_mcps": ["paper-search"],
            },
        )

    def test_role_surface_hash_ignores_metadata_but_binds_lane_and_route(self) -> None:
        direct = {
            "specialist": "alpha",
            "lane": "claude",
            "coverage": "full",
            "limitations": (),
            "skills": (),
            "tools": (),
            "mcps": (
                CapabilityRef("vault", "required", "available", "lane-inventory"),
                CapabilityRef("ignored-a", "preferred", "uninstalled", "lane-not-wired"),
            ),
        }
        metadata_changed = {
            **direct,
            "specialist": "beta",
            "coverage": "partial",
            "limitations": ("different",),
            "mcps": (
                CapabilityRef("ignored-b", "preferred", "probe-failed", "pending-reprobe"),
                CapabilityRef("vault", "preferred", "available", "verified-registry:claude-mcp"),
            ),
        }
        brokered = {
            **direct,
            "mcps": (CapabilityRef("lead:vault", "required", "available", "lane-inventory"),),
        }

        self.assertEqual(role_surface_sha256(direct), role_surface_sha256(metadata_changed))
        self.assertNotEqual(role_surface_sha256(direct), role_surface_sha256({**direct, "lane": "gpt-codex"}))
        self.assertNotEqual(role_surface_sha256(direct), role_surface_sha256(brokered))

    def test_source_covers_every_routed_pair_and_every_primary_is_full(self) -> None:
        entries, payload = load_source(ROOT)
        rows = validator.runtime_rows(ROOT)
        expected = {
            (specialist, lane)
            for specialist, row in rows.items()
            for lane in validator.routed_lanes(row)
        }
        self.assertEqual(expected, {(name, lane) for name in WORK_TYPES for lane in LANES})
        self.assertEqual(set(entries), expected)
        self.assertEqual(
            len(entries),
            sum(len(validator.routed_lanes(row)) for row in rows.values()),
        )
        self.assertEqual(
            sum(entry["coverage"] == "full" for entry in entries.values()),
            len(rows),
        )
        self.assertEqual(
            sum("primary_requirements" in entry for entry in entries.values()), 0
        )
        self.assertEqual(validator.source_coverage_diagnostics(rows, entries), [])
        self.assertEqual(
            validator.required_primary_diagnostics(rows, entries, root=ROOT), []
        )

    def test_work_type_primary_capabilities_and_gemini_adapters(self) -> None:
        entries, _ = load_source(ROOT)
        for name, primary in (("security", "gpt-codex"), ("build", "gpt-codex"),
                              ("light", "gemini"), ("media", "gemini")):
            with self.subTest(work_type=name):
                for lane in LANES:
                    self.assertEqual(entries[name, lane]["coverage"],
                                     "full" if lane == primary else "partial")
                self.assertIn("chrono-research-arsenal", available_arrays(entries, name, primary)["mcps"])
                adapter = ROOT / "model-lanes/gemini/.gemini/agents" / f"{name}.md"
                registry.validate_adapter_file(ROOT, "gemini", adapter)
        self.assertIn("generate_image", available_arrays(entries, "media", "gemini")["tools"])
        self.assertIn("semgrep", available_arrays(entries, "security", "gpt-codex")["tools"])
        self.assertFalse(any(lane == "kimi" for _, lane in entries))

    def test_primary_coverage_check_detects_regression_after_migration(self) -> None:
        entries, _payload = load_source(ROOT)
        rows = validator.runtime_rows(ROOT)
        changed = dict(entries)
        changed["security", "gpt-codex"] = {
            **entries["security", "gpt-codex"], "coverage": "partial"}
        issues = validator.source_coverage_diagnostics(rows, changed)
        self.assertTrue(any(item["identifier"] == "security:gpt-codex"
                            and "primary lane must declare full coverage" in item["message"]
                            for item in issues), issues)
        del changed["light", "gemini"]
        issues = validator.source_coverage_diagnostics(rows, changed)
        self.assertTrue(any(item["identifier"] == "light:gemini" for item in issues), issues)

    def test_required_installed_skill_root_is_usable(self) -> None:
        payload = json.loads((ROOT / SOURCE_RELATIVE).read_text(encoding="utf-8"))
        entry = next(item for item in payload["entries"]
                     if (item["specialist"], item["lane"]) == ("light", "claude"))
        skill = {"id": "fixture-skill", "requirement": "required",
                 "availability": "installed-skill-root", "evidence": "installed-skill-root"}
        entry["skills"] = [skill]

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "source.json"
            path.write_text(json.dumps(payload), encoding="utf-8")
            entries, _payload = load_source(ROOT, path)

        self.assertIn(
            skill["id"],
            available_arrays(entries, entry["specialist"], entry["lane"])["skills"],
        )

    def test_operation_provider_relations_are_reciprocal_and_assigned(self) -> None:
        entries, payload = load_source(ROOT)
        servers = {
            item["id"]: set(item["provides"])
            for item in payload["servers"]
        }
        assigned_operations = {
            server_id: set()
            for server_id in servers
            if not server_id.startswith("lead:")
        }
        for entry in entries.values():
            assigned = {ref.identifier for ref in entry["mcps"]}
            for ref in entry["tools"]:
                if not ref.provided_by:
                    continue
                self.assertIn(ref.identifier, servers[ref.provided_by])
                self.assertIn(ref.provided_by, assigned)
                if not ref.provided_by.startswith("lead:"):
                    assigned_operations[ref.provided_by].add(ref.identifier)
        # Keep unused operations in the catalogue so public checks can still
        # detect a promise made by a newly added adapter. Work types request
        # only the image operation. Video and prior-art checks have no route.
        self.assertEqual(assigned_operations, {
            "chrono-dedup": set(),
            "chrono-media-studio": {"generate_image"},
            "chrono-research-arsenal": set(),
        })
        self.assertIn("prior_art_check", servers["chrono-dedup"])
        self.assertIn("generate_video", servers["chrono-media-studio"])
        self.assertIn("arxiv_search", servers["chrono-research-arsenal"])
        if "public_projection" in payload:
            # The public catalogue deliberately retains private operation
            # names so S2 still detects a planted promise. Only providers
            # withheld by the actual export policy may lack assignments.
            sys.path.insert(0, str(ROOT / "tools/export"))
            from path_policy import load_policy
            policy = load_policy(ROOT / "tools/export/policy/path-policy.json")
            declared_providers = set(servers) | {
                ref.identifier for entry in entries.values() for ref in entry["mcps"]
            }
            withheld = {
                identifier for identifier in declared_providers
                if any(policy.classify(f"plugins/{identifier.removeprefix('lead:')}/{suffix}")
                       != "public" for suffix in (".claude-plugin/plugin.json", "mcp_server.py"))
            }
            self.assertEqual(set(payload["public_projection"]["withheld_providers"]), withheld)
            for identifier in withheld:
                self.assertFalse(assigned_operations.get(identifier, set()))

    def test_validator_fails_closed_on_runtime_projection_drift(self) -> None:
        entries, _payload = load_source(ROOT)
        rows = validator.runtime_rows(ROOT)
        with mock.patch.object(validator, "render_runtime_map", return_value="drift\n"):
            issues = validator.required_primary_diagnostics(
                rows,
                entries,
                root=ROOT,
            )
        self.assertIn("runtime-tool-summary", {issue["check"] for issue in issues})

    @unittest.skipUnless(
        (ROOT / "shared/registries/skill-tool-registry.tsv").is_file(),
        "private integration: provider closure requires the withheld skill-tool registry",
    )
    def test_validator_fails_closed_when_provider_registry_record_is_missing(self) -> None:
        entries, _payload = load_source(ROOT)
        rows = validator.runtime_rows(ROOT)
        records = validator.shared_registry_records(ROOT)
        records.pop("chrono-research-arsenal")
        with mock.patch.object(
            validator,
            "shared_registry_records",
            return_value=records,
        ):
            issues = validator.required_primary_diagnostics(
                rows,
                entries,
                root=ROOT,
            )
        self.assertIn("provider-closure", {issue["check"] for issue in issues})

    def test_tool_backed_host_path_absent_cannot_be_required(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "source.json"
            path.write_text(
                json.dumps(
                    {
                        "schema": "specialist-lane-capabilities/v1",
                        "version": 1,
                        "entries": [
                            {
                                "specialist": "x",
                                "lane": "claude",
                                "coverage": "full",
                                "limitations": [],
                                "skills": [],
                                "tools": [
                                    {
                                        "id": "missing",
                                        "requirement": "required",
                                        "availability": "uninstalled",
                                        "evidence": "host-PATH:absent",
                                    }
                                ],
                                "mcps": [],
                            }
                        ],
                    }
                ),
                encoding="utf-8",
            )
            with self.assertRaisesRegex(CapabilitySourceError, "must be preferred"):
                load_source(ROOT, path)

    def test_required_tools_are_satisfied_only_by_primary_available_source(self) -> None:
        entries, _payload = load_source(ROOT)
        rows = validator.runtime_rows(ROOT)
        self.assertEqual(validator.required_primary_diagnostics(rows, entries, root=ROOT), [])
        primary = entries[("media", "gemini")]
        required = {ref.identifier for ref in primary["mcps"] if ref.requirement == "required"}
        self.assertEqual(required, {"chrono-media-studio"})
        self.assertIn("chrono-media-studio", available_arrays(entries, "media", "gpt-codex")["mcps"])
        # The same provider on the backup lane cannot satisfy a broken primary.
        entries[("media", "gemini")] = {
            **primary, "mcps": tuple(ref for ref in primary["mcps"] if ref.identifier not in required)
        }
        issues = validator.required_primary_diagnostics(rows, entries, root=ROOT)
        self.assertTrue(any(issue["check"] == "required-primary"
                            and issue["identifier"] == "media:gemini:chrono-media-studio"
                            for issue in issues), issues)

    @unittest.skipUnless(
        (ROOT / "shared/registries/skill-tool-registry.tsv").is_file(),
        "private integration: authored skill registration requires the withheld skill-tool registry",
    )
    def test_security_capability_skills_are_active_authored_and_registered(self) -> None:
        expected = {
            "detection-as-code",
            "program-rubric-lookup",
            "forensic-timeline-authoring",
            "incident-response-runbook",
            "data-flow-trace",
            "pre-audit-threat-model",
            "security-ownership-map",
            "security-threat-model",
        }
        with (ROOT / "shared/registries/skill-tool-registry.tsv").open(
            encoding="utf-8", newline=""
        ) as handle:
            rows = {row["name"]: row for row in csv.DictReader(handle, delimiter="\t")}
        self.assertTrue(expected.issubset(rows))
        for name in expected:
            self.assertEqual(rows[name]["type"], "authored-pattern-doc")
            self.assertEqual(rows[name]["verified_state"], "authored")
            self.assertIn("status: authored", (ROOT / rows[name]["path_or_source"]).read_text(encoding="utf-8"))

    def test_adapter_render_is_deterministic_and_preserves_gemini_native_tools(self) -> None:
        first = registry.render_adapter(ROOT, "gemini", "security")
        second = registry.render_adapter(ROOT, "gemini", "security")
        self.assertEqual(first, second)
        self.assertIn('tools: ["read_file"', first)
        self.assertIn(f"capability_source: {SOURCE_RELATIVE.as_posix()}", first)
        self.assertNotIn("skills:", first)

    def test_projection_roundtrip_preserves_unrelated_adapter_content(self) -> None:
        codex = (
            'name = "build"\n'
            'sandbox_mode = "workspace-write"\n'
            '# curated-policy: keep-me\n'
            'developer_instructions = """Canonical specialist instructions live at '
            '`shared/specialists/build.md`."""\n'
        )
        first = registry.upsert_capability_projection(
            ROOT, "gpt-codex", "build", codex
        )
        second = registry.upsert_capability_projection(
            ROOT, "gpt-codex", "build", first
        )
        self.assertEqual(first, second)
        self.assertIn('sandbox_mode = "workspace-write"', second)
        self.assertIn("# curated-policy: keep-me", second)
        self.assertEqual(second.count(registry.PROJECTION_BEGIN), 1)

        gemini = (
            "---\nname: light\n"
            'tools: ["read_file","run_shell_command"]\n'
            "---\n\nCanonical specialist instructions live at "
            "`shared/specialists/light.md`.\n"
        )
        projected = registry.upsert_capability_projection(
            ROOT, "gemini", "light", gemini
        )
        self.assertIn('tools: ["read_file","run_shell_command"]', projected)
        self.assertIn(
            'capability_mcps: ["chrono-research-arsenal","sequential-thinking"]',
            projected,
        )
        self.assertNotIn("capability_tools:", projected)
        self.assertEqual(
            projected,
            registry.upsert_capability_projection(
                ROOT, "gemini", "light", projected
            ),
        )

    def test_codex_adapter_render_pins_no_reasoning_effort(self) -> None:
        # `model_reasoning_effort` is a dispatch-time (route-tier) decision applied
        # at launch via `-c model_reasoning_effort=<profile effort>`. A static pin in
        # the codex adapter would shadow the selected profile (e.g. ultra/max), so a
        # fresh render must never emit it, while unrelated policy (sandbox_mode) stays.
        rendered = registry.render_adapter(ROOT, "gpt-codex", "build")
        self.assertNotIn("model_reasoning_effort", rendered)
        self.assertIn('sandbox_mode = "workspace-write"', rendered)

    def test_codex_projection_upsert_strips_legacy_reasoning_effort(self) -> None:
        codex_with_pin = (
            'name = "build"\n'
            'description = "x"\n'
            'model_reasoning_effort = "high"\n'
            'sandbox_mode = "workspace-write"\n'
            "# BEGIN SPECIALIST CAPABILITY PROJECTION\n"
            "# END SPECIALIST CAPABILITY PROJECTION\n"
            'developer_instructions = """Canonical specialist instructions live at '
            '`shared/specialists/build.md`."""\n'
        )
        first = registry.upsert_capability_projection(
            ROOT, "gpt-codex", "build", codex_with_pin
        )
        self.assertNotIn("model_reasoning_effort", first)
        self.assertIn('sandbox_mode = "workspace-write"', first)
        # Idempotent: a second pass on already-clean text keeps it clean.
        second = registry.upsert_capability_projection(
            ROOT, "gpt-codex", "build", first
        )
        self.assertEqual(first, second)

    def test_committed_codex_adapters_pin_no_reasoning_effort(self) -> None:
        import re
        import tomllib

        pin = re.compile(r"(?m)^\s*model_reasoning_effort\s*=")
        adapters = sorted(
            (ROOT / "model-lanes/gpt-codex/.codex/agents").glob("*.toml")
        )
        self.assertTrue(adapters, "no committed codex adapters found")
        offenders = []
        for adapter in adapters:
            text = adapter.read_text(encoding="utf-8")
            data = tomllib.loads(text)
            if pin.search(text) or "model_reasoning_effort" in data:
                offenders.append(adapter.name)
        self.assertEqual(offenders, [], f"codex adapters pin effort: {offenders}")

    def test_static_overlays_cannot_shadow_dispatched_effort(self) -> None:
        self.assertEqual(list((ROOT / "shared/lane-role-overlay").rglob("*.json")), [])

    def test_optional_tool_is_preferred_and_available(self) -> None:
        entries, _ = load_source(ROOT)
        optional = next(ref for ref in entries[("security", "claude")]["tools"]
                        if ref.identifier == "bandit")
        self.assertEqual(optional.requirement, "preferred")
        self.assertEqual(optional.availability, "available")
        self.assertIn("bandit", available_arrays(entries, "security", "claude")["tools"])

    def test_paper_search_provider_survives_without_a_standalone_executable(self) -> None:
        entries, payload = load_source(ROOT)
        self.assertEqual({lane for _, lane in entries}, set(LANES))
        for key, entry in entries.items():
            with self.subTest(pair=key):
                self.assertNotIn("firecrawl", {ref.identifier for ref in entry["tools"]})
                self.assertNotIn("firecrawl", {ref.identifier for ref in entry["mcps"]})
        provider = next(s for s in payload["servers"] if s["id"] == "chrono-research-arsenal")
        self.assertIn("arxiv_search", provider["provides"])
        projected = available_arrays(entries, "light", "gemini")
        self.assertIn(provider["id"], projected["mcps"])
        self.assertNotIn("arxiv_search", projected["tools"])

    def test_four_lane_source_without_retired_arsenal_operations(self) -> None:
        self.assertEqual(set(LANES), {"gpt-codex", "claude", "gemini", "grok"})
        payload = json.loads((ROOT / SOURCE_RELATIVE).read_text(encoding="utf-8"))
        retired = {"xai_search", "perplexity_search", "firecrawl_scrape",
                   "firecrawl_crawl", "firecrawl_parse"}
        self.assertTrue(all(entry["lane"] in LANES for entry in payload["entries"]))
        self.assertTrue(all(retired.isdisjoint(server["provides"]) for server in payload["servers"]))
        self.assertFalse(any(ref["id"] in retired for entry in payload["entries"] for ref in entry["tools"]))
        # Exercise the operation contract using a synthetic assignment.
        light = next(item for item in payload["entries"]
                     if (item["specialist"], item["lane"]) == ("light", "gemini"))
        light["tools"].append({
            "id": "arxiv_search", "requirement": "preferred", "availability": "mcp-operation",
            "provided_by": "chrono-research-arsenal", "evidence": "chrono-research-arsenal",
        })
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / SOURCE_RELATIVE.name
            source.write_text(json.dumps(payload), encoding="utf-8")
            entries, _ = load_source(ROOT, source)
            arxiv = next(ref for ref in entries["light", "gemini"]["tools"]
                         if ref.identifier == "arxiv_search")
            self.assertEqual(arxiv.provided_by, "chrono-research-arsenal")
            self.assertEqual(arxiv.availability, "mcp-operation")
            # Retiring other operations must not bypass the reciprocal provider check.
            server = next(server for server in payload["servers"]
                          if server["id"] == arxiv.provided_by)
            server["provides"].remove("arxiv_search")
            source.write_text(json.dumps(payload), encoding="utf-8")
            with self.assertRaisesRegex(CapabilitySourceError, "not reciprocal"):
                load_source(ROOT, source)

    def test_pending_and_failed_capabilities_are_tracked_but_not_projected(self) -> None:
        entries, _payload = load_source(ROOT)
        from specialist_capability_source import tracked_arrays

        for lane in ("claude", "gpt-codex"):
            current = entries[("security", lane)]
            entries[("security", lane)] = {
                **current,
                "skills": (CapabilityRef("pending-skill", "preferred", "uninstalled", "pending-reprobe"),),
                "mcps": current["mcps"] + (
                    CapabilityRef("pending-server", "preferred", "pending-restart-activation", "lane-inventory"),
                    CapabilityRef("failed-server", "preferred", "probe-failed", "pending-reprobe"),
                    CapabilityRef("retired-server", "preferred", "superseded", "superseded"),
                ),
            }
            tracked = tracked_arrays(entries, "security", lane)
            projected = available_arrays(entries, "security", lane)
            self.assertIn("pending-skill", tracked["skills"])
            self.assertNotIn("pending-skill", projected["skills"])
            self.assertIn("chrono-research-arsenal", projected["mcps"])
            for server in ("pending-server", "failed-server", "retired-server"):
                self.assertIn(server, tracked["mcps"])
                self.assertNotIn(server, projected["mcps"])
            self.assertIn("brakeman", tracked["tools"])
            self.assertNotIn("brakeman", projected["tools"])

    def test_build_browser_is_a_preferred_mcp_on_claude_and_codex(self) -> None:
        entries, _payload = load_source(ROOT)
        for lane in ("claude", "gpt-codex"):
            entry = entries[("build", lane)]
            browser = next(
                ref for ref in entry["mcps"] if ref.identifier == "chrome-devtools"
            )
            self.assertEqual(
                browser,
                CapabilityRef(
                    "chrome-devtools", "preferred", "available", "lane-inventory"
                ),
            )
            projected = available_arrays(entries, "build", lane)
            self.assertIn("chrome-devtools", projected["mcps"])
            self.assertNotIn("chrome-devtools", projected["tools"])
        self.assertEqual(entries[("build", "gpt-codex")]["coverage"], "full")


if __name__ == "__main__":
    unittest.main()
