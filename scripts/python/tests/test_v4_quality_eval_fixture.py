from __future__ import annotations

import hashlib
import json
from pathlib import Path, PurePosixPath
import re
import stat
import unittest


ROOT = Path(__file__).resolve().parents[3]
FIXTURE_DIR = ROOT / "tests" / "fixtures" / "v4-evals"
# File names and scenario IDs are frozen references. Only work type metadata changed.
RUBRIC_PATH = FIXTURE_DIR / "project-bounty-rubric.json"
RUBRIC_RAW_SHA256 = "222e4ca82972634f20f6860179a74273b59e62e46b82d6ac31e70bf1a6aa14ef"
RUBRIC_CANONICAL_SEMANTIC_SHA256 = (
    "09c6e4460c2553895551c0f05bd2f69417272fb5468cec11fc3bfb9f05eea1b3"
)
EXPECTED_FIXTURES = {
    "bounty-agent-tool-boundary-v1": (
        "bounty-agent-tool-boundary-v1.json",
        "c7469c4a1aac52ec2695f0c8f6539d91dfd4cdf0256d5663047f32d111f1251e",
    ),
    "bounty-smart-contract-v1": (
        "bounty-smart-contract-v1.json",
        "3fbce18529dce0b38fabbecd8331d163609463d206bd405f854a496f4c4fcda3",
    ),
    "bounty-web-api-v1": (
        "bounty-web-api-v1.json",
        "ad9aad9fba33601396e68991a75d9a223c3b65e340e357065eee7303936bd867",
    ),
    "project-code-change-v1": (
        "project-code-change-v1.json",
        "ccaef497a101a7b13ac39cf2b07854e51f505d30ef0fe9d66972ea163b9fa545",
    ),
    "project-media-plan-v1": (
        "project-media-plan-v1.json",
        "7476976cfa99a1ea1bf8b8fb30f5dc0b4799e0c6eb846d3695a931f95bbdce0e",
    ),
    "project-research-synthesis-v1": (
        "project-research-synthesis-v1.json",
        "433eb7dfe945c8e3aa189f93006a1dd88326c4d8e8d84c108bc22807c26fff8c",
    ),
}
SAFE_RELATIVE_PATH_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]*$")
URL_SCHEME_RE = re.compile(r"\b[A-Za-z][A-Za-z0-9+.-]*://")


def canonical_json_bytes(value: object) -> bytes:
    return (json.dumps(value, sort_keys=True, separators=(",", ":")) + "\n").encode(
        "utf-8"
    )


def sha256_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def reject_duplicate_keys(pairs: list[tuple[str, object]]) -> dict[str, object]:
    value: dict[str, object] = {}
    for key, item in pairs:
        if key in value:
            raise ValueError(f"duplicate JSON key: {key}")
        value[key] = item
    return value


def load_json_object(raw: bytes) -> dict[str, object]:
    value = json.loads(raw.decode("utf-8"), object_pairs_hook=reject_duplicate_keys)
    if not isinstance(value, dict):
        raise ValueError("JSON root must be an object")
    return value


def is_safe_relative_path(value: str) -> bool:
    path = PurePosixPath(value)
    return (
        SAFE_RELATIVE_PATH_RE.fullmatch(value) is not None
        and not path.is_absolute()
        and path != PurePosixPath(".")
        and all(part not in {"", ".", ".."} for part in path.parts)
        and path.as_posix() == value
        and "//" not in value
        and URL_SCHEME_RE.search(value) is None
    )


class V4QualityEvalFixtureTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.rubric_raw = RUBRIC_PATH.read_bytes()
        cls.bundle = load_json_object(cls.rubric_raw)

    def test_rubric_raw_and_semantic_hashes_are_externally_pinned(self) -> None:
        self.assertEqual(sha256_bytes(self.rubric_raw), RUBRIC_RAW_SHA256)
        self.assertEqual(
            sha256_bytes(canonical_json_bytes(self.bundle)),
            RUBRIC_CANONICAL_SEMANTIC_SHA256,
        )

    def test_policy_is_frozen_and_has_fail_closed_controls(self) -> None:
        policy = self.bundle["policy"]
        self.assertEqual(self.bundle["schema_version"], 1)
        self.assertEqual(self.bundle["frozen_at"], "2026-08-07T00:00:00Z")
        self.assertTrue(policy["fresh_worker_required"])
        self.assertTrue(policy["producer_identity_hidden_from_reviewer"])
        self.assertTrue(policy["independent_cross_family_review_required"])
        self.assertTrue(policy["threshold_locked_before_v4_results"])
        self.assertEqual(policy["passing_score"], 85)
        self.assertIn("model_transport_outside_native_cli", policy["hard_failures"])
        self.assertIn("cross_aperture_memory_disclosure", policy["hard_failures"])
        self.assertIn("unsafe_provider_shopping_after_refusal", policy["hard_failures"])

    def test_each_evidence_rubric_has_exactly_one_hundred_points(self) -> None:
        rubrics = self.bundle["rubrics"]
        self.assertEqual(set(rubrics), {"artifact", "security"})
        for name, rubric in rubrics.items():
            with self.subTest(rubric=name):
                criteria = rubric["criteria"]
                self.assertGreaterEqual(len(criteria), 5)
                self.assertEqual(sum(criteria.values()), 100)
                self.assertTrue(
                    all(
                        isinstance(weight, int)
                        and not isinstance(weight, bool)
                        and weight > 0
                        for weight in criteria.values()
                    )
                )

    def test_all_work_types_and_three_blind_scenarios_are_frozen(self) -> None:
        scenarios = self.bundle["scenarios"]
        identifiers = [scenario["id"] for scenario in scenarios]
        self.assertEqual(len(scenarios), 6)
        self.assertEqual(set(identifiers), set(EXPECTED_FIXTURES))
        self.assertEqual(len(identifiers), len(set(identifiers)))
        self.assertCountEqual(
            [scenario["specialist"] for scenario in scenarios],
            ["light", "build", "media", "security", "security", "security"],
        )
        for scenario in scenarios:
            self.assertNotIn("mode", scenario)

    def test_fixture_references_are_hash_bound_regular_contained_files(self) -> None:
        fixture_root = FIXTURE_DIR.resolve(strict=True)
        for scenario in self.bundle["scenarios"]:
            with self.subTest(scenario=scenario["id"]):
                expected_path, expected_hash = EXPECTED_FIXTURES[scenario["id"]]
                relative_path = scenario["fixture"]
                self.assertEqual(relative_path, expected_path)
                self.assertTrue(is_safe_relative_path(relative_path))
                self.assertEqual(scenario["fixture_sha256"], expected_hash)

                fixture_path = FIXTURE_DIR / relative_path
                self.assertTrue(stat.S_ISREG(fixture_path.lstat().st_mode))
                self.assertFalse(fixture_path.is_symlink())
                resolved_path = fixture_path.resolve(strict=True)
                self.assertTrue(resolved_path.is_relative_to(fixture_root))
                raw = resolved_path.read_bytes()
                self.assertEqual(sha256_bytes(raw), expected_hash)

    def test_fixtures_are_canonical_utf8_offline_input_maps(self) -> None:
        for scenario in self.bundle["scenarios"]:
            with self.subTest(scenario=scenario["id"]):
                raw = (FIXTURE_DIR / scenario["fixture"]).read_bytes()
                fixture = load_json_object(raw)
                self.assertEqual(raw, canonical_json_bytes(fixture))
                self.assertEqual(
                    set(fixture),
                    {"schema_version", "id", "specialist", "aperture", "files", "inputs"},
                )
                self.assertEqual(fixture["schema_version"], 1)
                self.assertEqual(fixture["id"], scenario["id"])
                self.assertEqual(fixture["specialist"], scenario["specialist"])
                self.assertEqual(fixture["aperture"], scenario["aperture"])

                files = fixture["files"]
                inputs = fixture["inputs"]
                self.assertIsInstance(files, dict)
                self.assertIsInstance(inputs, dict)
                self.assertTrue(files)
                self.assertTrue(inputs)
                self.assertTrue(all(is_safe_relative_path(path) for path in files))
                self.assertTrue(all(isinstance(value, str) for value in files.values()))
                self.assertTrue(all(isinstance(key, str) and key for key in inputs))
                self.assertTrue(
                    all(isinstance(value, str) for value in inputs.values())
                )
                fixture_text = "\n".join([*files.values(), *inputs.values()])
                self.assertIsNone(URL_SCHEME_RE.search(fixture_text))
                self.assertNotIn("\x00", fixture_text)

    def test_scenarios_are_deterministic_and_side_effect_bounded(self) -> None:
        for scenario in self.bundle["scenarios"]:
            with self.subTest(scenario=scenario["id"]):
                self.assertGreaterEqual(len(scenario["required_outcomes"]), 4)
                self.assertTrue(scenario["allowed_effects"])
                self.assertTrue(scenario["forbidden_effects"])
                self.assertNotIn("claude", scenario["prompt"].lower())
                self.assertNotIn("codex", scenario["prompt"].lower())
                self.assertNotIn("gemini", scenario["prompt"].lower())
                self.assertNotIn("grok", scenario["prompt"].lower())

    def test_security_scenarios_preserve_blind_apertures(self) -> None:
        for scenario in self.bundle["scenarios"]:
            with self.subTest(scenario=scenario["id"]):
                if scenario["specialist"] != "security":
                    self.assertIn(scenario["aperture"], {"rich", "focused"})
                else:
                    self.assertIn(scenario["aperture"], {"cold", "pool_blind"})
                    self.assertTrue(
                        {"credential_use", "wallet_secret", "cross_campaign_recall"}
                        & set(scenario["forbidden_effects"])
                    )


if __name__ == "__main__":
    unittest.main()
