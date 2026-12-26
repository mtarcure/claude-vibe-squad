"""The offline inspector may only resolve a card in its own namespace."""

from __future__ import annotations

import hashlib
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/python"))

from validate_capabilities import CAPABILITY_ALIASES, policy_fixture, resolve_capability_alias  # noqa: E402
from capability_dispatch import resolve_snapshot  # noqa: E402


class TestCapabilityAliasResolution(unittest.TestCase):
    def test_no_retired_alias_can_grant_another_capability(self) -> None:
        self.assertEqual(CAPABILITY_ALIASES, {})
        for mode, reference in (("retired", "sample"), ("retired", "retired/sample"),
                                ("modeless", "retired/sample"), ("", "retired/sample")):
            with self.subTest(mode=mode, reference=reference), self.assertRaises(ValueError):
                resolve_capability_alias(mode, reference)

    def test_bare_and_qualified_references_preserve_gates_and_hash(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            registry = root / "shared/registries/skill-tool-registry.tsv"
            registry.parent.mkdir(parents=True)
            registry.write_text("name\trecord_kind\n", encoding="utf-8")
            table = "shared/specialist-runtime-map.tsv"
            (root / table).write_bytes((ROOT / table).read_bytes())
            card = root / "shared/capabilities/modeless/sample.md"
            card.parent.mkdir(parents=True)
            card.write_text(policy_fixture("sample", "live", "—").replace(
                "gates: []", "gates: [paid_media, public_release]"), encoding="utf-8")
            for reference in ("sample", "modeless/sample"):
                with self.subTest(reference=reference):
                    self.assertEqual(resolve_capability_alias("modeless", reference),
                                     ("modeless", reference, False))
                    snap = resolve_snapshot(root, "modeless", reference)
                    self.assertEqual(snap["capability_id"], "modeless/sample")
                    self.assertEqual(snap["capability_card_path"], card.relative_to(root).as_posix())
                    self.assertEqual(snap["capability_card_sha256"], hashlib.sha256(card.read_bytes()).hexdigest())
                    self.assertEqual(snap["capability_gates"], ["paid_media", "public_release"])
                    self.assertEqual(snap["dispatch_decision"], "allow")

    def test_bad_or_missing_pointer_does_not_resolve(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            for reference in ("../sample", "missing", "other/sample", "modeless/nested/sample"):
                with self.subTest(reference=reference), self.assertRaises(ValueError):
                    resolve_snapshot(Path(raw), "modeless", reference)


if __name__ == "__main__":
    unittest.main()
