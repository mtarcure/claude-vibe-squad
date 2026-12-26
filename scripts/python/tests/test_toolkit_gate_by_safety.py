"""Drive the same toolkit and safety columns used by the packet sender.

The four work types share a mailbox and source namespace. A namespace-based
selector would silently remove security guidance or send it to every job.
"""

from __future__ import annotations

import csv
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
TOOLKIT = ROOT / "shared" / "dispatch-toolkit.sh"
RUNTIME_MAP = ROOT / "shared" / "specialist-runtime-map.tsv"
SEND_TASK = ROOT / "bin" / "send-task.sh"

# Doctrine markers, verbatim from the toolkit's rendered output. These are the
# same strings the parent's renderer test pins, so a marker rename fails both.
SECURITY = "## Security toolchain available to this dispatch"
VERDICT = "## Verdict discipline"


def load_specialist_rows() -> list[dict[str, str]]:
    with RUNTIME_MAP.open(encoding="utf-8", newline="") as handle:
        return [row for row in csv.DictReader(handle, delimiter="\t") if row["specialist"]]


def is_high_or_heightened(row: dict[str, str]) -> bool:
    """The exact predicate the corrected gate keys on: high safety OR heightened risk."""
    return row["safety_level"] == "high" or row["heightened_risk"] == "true"


def render(namespace: str, specialist: str, *, toolkit: Path = TOOLKIT, lane: str = "claude") -> str:
    """Render the same four-argument invocation the sender uses."""
    proc = subprocess.run(
        ["bash", str(toolkit), namespace, lane, "modeless", specialist],
        capture_output=True,
        text=True,
        cwd=str(ROOT),
        timeout=180,
    )
    if proc.returncode != 0:
        raise AssertionError(f"toolkit render failed for {specialist!r}: {proc.stderr}")
    return proc.stdout


class ToolkitGateConsumerOracle(unittest.TestCase):
    """For every risky specialist, the RENDERED prompt must still carry doctrine."""

    def test_every_high_or_heightened_specialist_receives_doctrine(self) -> None:
        risky = [r for r in load_specialist_rows() if is_high_or_heightened(r)]
        self.assertGreater(len(risky), 0, "no risky specialists resolved — map read failed")
        for row in risky:
            specialist = row["specialist"]
            namespace = row["source_namespace"]
            with self.subTest(specialist=specialist, namespace=namespace):
                out = render(namespace, specialist)
                self.assertIn(
                    SECURITY,
                    out,
                    f"{specialist} ({namespace}, safety_level={row['safety_level']}, "
                    f"heightened_risk={row['heightened_risk']}) lost the security toolchain",
                )
                self.assertIn(
                    VERDICT,
                    out,
                    f"{specialist} lost the verdict-discipline rail",
                )

    def test_security_gets_the_toolchain_in_the_coding_mailbox(self) -> None:
        row = next(r for r in load_specialist_rows() if r["specialist"] == "security")
        self.assertEqual(row["source_namespace"], "shared")
        self.assertEqual(row["safety_level"], "high")
        self.assertEqual(row["heightened_risk"], "true")
        for lane in ("claude", "gpt-codex", "gemini", "grok"):
            with self.subTest(lane=lane):
                out = render("coding", "security", lane=lane)
                self.assertIn(SECURITY, out)
                self.assertIn(VERDICT, out)

    def test_only_security_is_high_or_heightened_in_the_shared_namespace(self) -> None:
        rows = load_specialist_rows()
        self.assertEqual({r["source_namespace"] for r in rows}, {"shared"})
        self.assertEqual([r["specialist"] for r in rows if is_high_or_heightened(r)], ["security"])

    def _scratch_toolkit(self) -> Path:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        shared = Path(temp.name) / "shared"
        shared.mkdir()
        shutil.copyfile(RUNTIME_MAP, shared / RUNTIME_MAP.name)
        return Path(shutil.copyfile(TOOLKIT, shared / TOOLKIT.name))

    def test_safety_and_heightened_risk_each_suffice_independently(self) -> None:
        toolkit = self._scratch_toolkit()
        for level, heightened in (("high", "false"), ("medium", "true"), ("", "false"),
                                  ("unknown", "false"), ("low", "")):
            with self.subTest(level=level, heightened=heightened):
                # A reordered header also guards against guessing column positions.
                toolkit.with_name(RUNTIME_MAP.name).write_text(
                    "specialist\theightened_risk\ttags\tsafety_level\n"
                    f"build\t{heightened}\t[work-type]\t{level}\n", encoding="utf-8"
                )
                out = render("coding", "build", toolkit=toolkit)
                self.assertIn(SECURITY, out)
                self.assertIn(VERDICT, out)

    def test_missing_private_registry_does_not_remove_safety_guidance(self) -> None:
        toolkit = self._scratch_toolkit()
        for kind in ("security", "unknown-type", ""):
            with self.subTest(kind=kind):
                out = render("coding", kind, toolkit=toolkit)
                self.assertIn("private tool registry is not included", out)
                self.assertNotIn("Registry-derived research add-ons", out)
                self.assertIn(SECURITY, out)
                self.assertIn(VERDICT, out)
                self.assertIn("inventory unavailable", out)
                self.assertNotIn("0 of the 0 registry rows", out)
                self.assertIn("A negative result needs a positive control", out)
                self.assertIn("authorized_delete_paths", out)
        plain = render("coding", "build", toolkit=toolkit)
        self.assertNotIn(SECURITY, plain)
        self.assertNotIn(VERDICT, plain)
        self.assertIn("authorized_delete_paths", plain)

    def test_malformed_private_registry_is_not_treated_as_absent(self) -> None:
        toolkit = self._scratch_toolkit()
        registry = toolkit.parent / "registries/skill-tool-registry.tsv"
        registry.parent.mkdir()
        registry.write_text("name\tlanes\n", encoding="utf-8")
        with self.assertRaisesRegex(AssertionError, "dispatch registry guidance missing rows"):
            render("coding", "security", toolkit=toolkit)

    def test_saving_survives_for_genuinely_low_risk_work(self) -> None:
        fixtures = [row for row in load_specialist_rows()
                    if row["safety_level"] in {"low", "medium"} and row["heightened_risk"] == "false"]
        self.assertCountEqual([row["specialist"] for row in fixtures], ["light", "media", "build"])
        for row in fixtures:
            for mailbox in ("security", "coding", "shared"):
                with self.subTest(kind=row["specialist"], mailbox=mailbox):
                    out = render(mailbox, row["specialist"])
                    self.assertNotIn(SECURITY, out)
                    self.assertNotIn(VERDICT, out)

    def test_byte_saving_is_substantial_for_low_risk_work(self) -> None:
        # Use a fixed inventory so the size bound also runs in a public checkout.
        toolkit = self._scratch_toolkit()
        registry = toolkit.parent / "registries/skill-tool-registry.tsv"
        registry.parent.mkdir()
        registry.write_text(
            "name\tlanes\tverified_state\tcost_tier\ttype\tinvocation\tnotes\n"
            + "".join(f"{provider}\tall\tno\tfree\tservice\t-\t-\n"
                      for provider in ("Brave Search", "Apify", "Serper"))
            + "".join(f"fixture-{i}\tall\tno\tfree\trepo-rig\tfixture-{i}\tFor tests only.\n"
                      for i in range(100)),
            encoding="utf-8",
        )
        heavy = render("coding", "security", toolkit=toolkit)
        light = render("coding", "build", toolkit=toolkit)
        self.assertIn("fixture-99", heavy)
        self.assertNotIn("fixture-99", light)
        self.assertGreater(len(heavy.encode()) - len(light.encode()), 8000)

    def test_production_wires_specialist_into_the_toolkit_call(self) -> None:
        """The oracle above renders through the toolkit directly; this proves that is
        the SAME argv production builds. The ordinary dispatch passes the specialist
        as the 4th argument so the gate cannot silently fall back to fail-open.
        """
        sender = SEND_TASK.read_text(encoding="utf-8")
        self.assertIn(
            'bash "$TOOLKIT" "$MAILBOX_NAMESPACE" "$TO_MODEL" "$MODE" "$SPECIALIST"',
            sender,
        )
        self.assertEqual(sender.count('bash "$TOOLKIT"'), 1)
        self.assertIn('[[ -f "$TOOLKIT" ]] || die', sender)
        self.assertIn('|| die "failed to assemble worker rules', sender)

    def test_selector_source_keys_on_safety_not_namespace(self) -> None:
        """The defect, pinned at the source. The security-doctrine gate must no longer
        key on the mailbox namespace; it must read the safety columns.
        """
        toolkit = TOOLKIT.read_text(encoding="utf-8")
        self.assertNotIn('"$NAMESPACE" == "security"', toolkit)
        self.assertIn('"$SAFETY_LEVEL" == "high"', toolkit)
        self.assertIn('"$HEIGHTENED_RISK" == "true"', toolkit)


if __name__ == "__main__":
    unittest.main()
