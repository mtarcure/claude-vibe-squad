from __future__ import annotations

import importlib.util
from pathlib import Path
import re
import shutil
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[3]
MODULE_PATH = ROOT / "scripts" / "python" / "lane_adapter_registry.py"
SPEC = importlib.util.spec_from_file_location("lane_adapter_registry", MODULE_PATH)
registry_module = importlib.util.module_from_spec(SPEC)
assert SPEC.loader is not None
SPEC.loader.exec_module(registry_module)

SOURCE_MODULE_PATH = ROOT / "scripts" / "python" / "specialist_capability_source.py"
SOURCE_SPEC = importlib.util.spec_from_file_location(
    "specialist_capability_source", SOURCE_MODULE_PATH
)
capability_source = importlib.util.module_from_spec(SOURCE_SPEC)
assert SOURCE_SPEC.loader is not None
SOURCE_SPEC.loader.exec_module(capability_source)


def staged_mcps_by_lane() -> dict[str, tuple[str, ...]]:
    """Derive, per lane, the MCPs that are actually awaiting a restart.

    ``staged_mcp_surface`` exists only to back ``pending-restart-activation``
    refs in the capability source -- that state is defined as NOT usable
    ("staged MCP awaiting a lane restart before it can connect"), so an empty
    column means "nothing is waiting", which is the healthy state.
    """
    entries, _meta = capability_source.load_source(ROOT)
    staged: dict[str, set[str]] = {}
    for (_specialist, lane), entry in entries.items():
        pending = staged.setdefault(lane, set())
        for ref in entry.get("mcps", ()):
            if ref.availability == "pending-restart-activation":
                pending.add(ref.identifier)
    return {lane: tuple(sorted(names)) for lane, names in staged.items()}


class LaneAdapterRegistryTests(unittest.TestCase):
    def test_runtime_lane_sets_agree_and_unknown_lane_is_denied(self) -> None:
        import dispatch_context_builder as dispatch
        import host_admission as admission
        import lane_capability_enforcement as enforcement
        import verification_contract as contract

        expected = {"codex", "claude", "gemini", "grok"}
        self.assertEqual(set(dispatch.MODEL_TO_LANE.values()), expected)
        self.assertEqual(set(enforcement.LANES), expected)
        self.assertEqual(set(admission.LANE_FAMILY), expected | {"gpt-codex"})
        self.assertEqual(set(contract.LANE_TO_AUTHOR_FAMILY), expected | {"gpt-codex"})
        with self.assertRaises(enforcement.CapabilityDenied):
            enforcement.plan_lane(lane="retired", projection={}, configured_servers={})
        with self.assertRaises(contract.ContractError):
            contract.author_family_for_lane("retired")

    def test_registry_has_one_fail_closed_row_per_lane(self) -> None:
        registry = registry_module.load_capability_registry(
            ROOT / "model-lanes" / "lane-capabilities.tsv"
        )
        self.assertEqual(
            set(registry), {"gpt-codex", "claude", "gemini", "grok"}
        )
        self.assertEqual(registry["gemini"].grounding, "google-search-grounding")
        # Derive the expectation from the capability source rather than pinning a
        # literal. The previous literal was the guarded trio, authored 2026-07-21;
        # c55b573c promoted that trio pending-restart-activation -> available on
        # 2026-07-26 without touching this column, so the pin outlived the state it
        # described and the tsv only caught up on 2026-08-14.
        #
        # This equality is strictly STRONGER than the one-directional check in
        # validate_capability_homes.py (which only requires that every
        # pending-restart ref has a staged declaration). Equality also forbids the
        # inverse -- a lane declaring an MCP staged that nothing is waiting on --
        # which is exactly the drift that sat in the tree for three weeks.
        expected_staged = staged_mcps_by_lane()
        for lane in ("gpt-codex", "claude", "gemini", "grok"):
            self.assertEqual(
                tuple(sorted(registry[lane].staged_mcp_surface)),
                expected_staged.get(lane, ()),
                f"{lane}: staged_mcp_surface must equal exactly the MCPs whose "
                "capability-source availability is pending-restart-activation. "
                "A promoted MCP must be removed from this column; a newly staged "
                "one must be added.",
            )

    def test_registry_is_the_native_cli_auth_contract(self) -> None:
        registry = registry_module.load_capability_registry(
            ROOT / "model-lanes" / "lane-capabilities.tsv"
        )
        self.assertEqual(
            {lane: row.cli for lane, row in registry.items()},
            {
                "gpt-codex": "codex",
                "claude": "claude",
                "gemini": "agy",
                "grok": "grok",
            },
        )
        self.assertEqual(
            {lane: row.auth_policy for lane, row in registry.items()},
            {
                "gpt-codex": "subscription-drop-provider-keys",
                "claude": "subscription-drop-provider-keys",
                "gemini": "subscription-drop-provider-keys",
                "grok": "subscription-drop-provider-keys",
            },
        )
        self.assertIn("chrono-vault", registry["gpt-codex"].mcp_surface)
        self.assertIn("chrono-vault", registry["claude"].mcp_surface)
        self.assertIn("chrono-vault", registry["gemini"].mcp_surface)
        self.assertIn("chrono-vault", registry["grok"].mcp_surface)


    def test_registry_rejects_adapter_tool_not_held_by_lane(self) -> None:
        registry = registry_module.load_capability_registry(
            ROOT / "model-lanes" / "lane-capabilities.tsv"
        )
        with tempfile.TemporaryDirectory() as directory:
            adapter = Path(directory) / "light.md"
            adapter.write_text(
                "---\n"
                "name: light\n"
                'tools: ["read_file", "imaginary_live_tool"]\n'
                "---\n\n"
                "Canonical specialist instructions live at "
                "`shared/specialists/light.md`.\n",
                encoding="utf-8",
            )
            with self.assertRaisesRegex(
                registry_module.AdapterValidationError,
                "imaginary_live_tool",
            ):
                registry_module.validate_adapter_file(
                    ROOT, "gemini", adapter, registry["gemini"]
                )

    def test_generated_adapters_are_exact_and_close_ranked_gaps(self) -> None:
        report = registry_module.repository_report(ROOT)
        self.assertEqual(report["generated_mismatches"], [])
        self.assertEqual(report["ranked_gaps"], {lane: [] for lane in capability_source.LANES})
        self.assertEqual(set(report["physical_lanes"]), set(capability_source.WORK_TYPES))
        for name in capability_source.WORK_TYPES:
            with self.subTest(work_type=name):
                self.assertCountEqual(report["physical_lanes"][name], capability_source.LANES)

    def test_grok_registry_points_at_each_native_adapter_exactly_once(self) -> None:
        main = (ROOT / "model-lanes/grok/main.yaml").read_text(encoding="utf-8")
        names = re.findall(r"(?m)^    ([\w-]+):$", main)
        self.assertCountEqual(names, capability_source.WORK_TYPES)
        for name in names:
            with self.subTest(work_type=name):
                self.assertIn(f"    {name}:\n      path: ./.grok/agents/{name}.yaml", main)
                adapter = ROOT / "model-lanes/grok/.grok/agents" / f"{name}.yaml"
                registry_module.validate_adapter_file(ROOT, "grok", adapter)

    def test_sync_repairs_missing_and_unmarked_adapters_and_prompt_drift(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            shutil.copytree(ROOT / "model-lanes", root / "model-lanes")
            (root / "shared").mkdir()
            shutil.copyfile(ROOT / "shared/specialist-runtime-map.tsv",
                            root / "shared/specialist-runtime-map.tsv")
            missing = registry_module._target(root, "gpt-codex", "build")
            missing.unlink()
            unmarked = registry_module._target(root, "claude", "security")
            unmarked.write_text(
                unmarked.read_text().replace(registry_module.GENERATED_MARKER, "drift"),
                encoding="utf-8",
            )
            prompt = root / "model-lanes/grok/.grok/prompts/media.md"
            prompt.write_text(prompt.read_text() + "drift\n", encoding="utf-8")
            report = registry_module.repository_report(root)
            self.assertEqual(report["ranked_gaps"]["gpt-codex"], ["build"])
            self.assertIn("projection:claude:security", report["generated_mismatches"])
            self.assertIn("prompt:grok:media", report["generated_mismatches"])
            self.assertEqual(registry_module.sync_derived_adapters(root),
                             {"adapters_created": 1, "adapters_refreshed": 16})
            for target in (missing, unmarked, prompt, root / "model-lanes/generated-specialist-capabilities.json"):
                self.assertEqual(target.read_bytes(), (ROOT / target.relative_to(root)).read_bytes())


if __name__ == "__main__":
    unittest.main()
