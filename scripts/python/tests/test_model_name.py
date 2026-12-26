"""`MODEL=<name>`: Chrono names the model in plain words, and speed picks its effort.

The name is the middle part of a profile id without its number (`opus` for
`claude.opus56.high`), so a new version needs no new name. The type still decides
when no name is given.
"""

from __future__ import annotations

import csv
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[3]
PYTHON_DIR = ROOT / "scripts" / "python"
for entry in (PYTHON_DIR, Path(__file__).resolve().parent):
    if str(entry) not in sys.path:
        sys.path.insert(0, str(entry))

import dispatch_context_builder as dcb  # noqa: E402
import test_work_types as twt  # noqa: E402  (shares the staged-packet helper)

REASON = "This job is small and clear."


def pick(specialist: str, lane: str, **fields: str) -> str:
    return dcb.packet_profile_id(ROOT, twt.runtime_rows()[specialist], lane, fields)


class ResolveModelTests(unittest.TestCase):
    def test_haiku_starts_without_an_effort_claude_does_not_know(self) -> None:
        args = dcb._trusted_lane_args("claude", {"model_id": "claude-haiku-5-5", "effort": "default"})  # noqa: SLF001
        self.assertNotIn("--effort", args)
        self.assertIn("claude-haiku-5-5", args)

    def test_a_name_and_a_speed_give_one_profile(self) -> None:
        for lane, name, speed, want in (
            ("gemini", "helium", "quick", "gemini.helium.medium"),
            ("gemini", "neon", "thorough", "gemini.neon.xhigh"),
            ("claude", "opus", "normal", "claude.opus56.high"),
            ("claude", "opus", None, "claude.opus56.high"),
            ("claude", "sonnet", "quick", "claude.sonnet56.medium"),
            ("claude", "haiku", "quick", "claude.haiku.default"),
            ("claude", "mythos", "normal", "claude.mythos52.max"),
            ("claude", "fable", "quick", "claude.fable.high"),
            ("claude", "fable", "normal", "claude.fable.high"),
            ("gemini", "carbon", "thorough", "gemini.carbon.high"),
            ("codex", "terra", "normal", "codex.terra.default"),
            ("grok", "grok", "thorough", "grok.4.7.default"),
            # Astra and Sol are one model in the table: the effort decides the row.
            ("codex", "astra", "normal", "codex.sol.high"),
            ("codex", "sol", "quick", "codex.astra.default"),
            ("codex", "sol", "thorough", "codex.astra.max"),
            # Ultra is an effort with a name of its own: no speed may turn it into another.
            ("codex", "ultra", None, "codex.sol.ultra"),
            ("codex", "ultra", "quick", "codex.sol.ultra"),
            ("codex", "ultra", "thorough", "codex.sol.ultra"),
        ):
            with self.subTest(name=name, speed=speed):
                self.assertEqual(dcb.resolve_model(lane, name, speed, ROOT), want)

    def test_a_name_from_another_lane_is_refused_with_the_right_names(self) -> None:
        with self.assertRaises(dcb.DispatchContextError) as caught:
            dcb.resolve_model("codex", "helium", "quick", ROOT)
        self.assertEqual(str(caught.exception),
                         "helium is not on the codex lane; codex has: astra, sol, terra, ultra")

    def test_the_newest_version_wins(self) -> None:
        def row(number: str, version: str) -> dict[str, str]:
            return {"profile_id": f"claude.opus{number}.high", "lane": "claude", "effort": "high",
                    "model_id": f"claude-opus-{version}", "flags": "none", "usage": "primary"}

        rows = [row("56", "5-6"), row("6", "6"), row("5", "5")]
        with tempfile.TemporaryDirectory() as raw:
            table = Path(raw) / "shared/registries/profiles.tsv"
            table.parent.mkdir(parents=True)
            with table.open("w", encoding="utf-8", newline="") as handle:
                writer = csv.DictWriter(handle, rows[0], delimiter="\t")
                writer.writeheader()
                writer.writerows(rows)
            self.assertEqual(dcb.resolve_model("claude", "opus", None, Path(raw)), "claude.opus6.high")


class GoneRowTests(unittest.TestCase):
    """A row id written from memory may be gone from the table: the refusal names what is there."""

    ROWS = (("codex.astra.default", "medium", "primary"), ("codex.sol.high", "high", "primary"),
            ("codex.sol.ultra", "ultra", "escalation"), ("codex.old.high", "high", "native-fallback-only"),
            ("claude.haiku.default", "default", "primary"), ("claude.opus.high", "high", "primary"),
            ("claude.twice.high", "high", "primary"), ("claude.twice.high", "high", "primary"))

    def _refusal(self, lane: str, profile_id: str) -> str:
        with tempfile.TemporaryDirectory() as raw:
            table = Path(raw) / "shared/registries/profiles.tsv"
            table.parent.mkdir(parents=True)
            table.write_text("profile_id\tlane\tmodel_id\teffort\tflags\tusage\n" + "".join(
                f"{name}\t{name.split('.')[0]}\tsome-model\t{effort}\tnone\t{usage}\n"
                for name, effort, usage in self.ROWS), encoding="utf-8")
            with self.assertRaises(dcb.DispatchContextError) as caught:
                dcb._profile_row(Path(raw), lane=lane, profile_id=profile_id)  # noqa: SLF001
        return str(caught.exception)

    def test_the_refusal_names_the_rows_of_the_lane_and_those_at_the_same_effort(self) -> None:
        self.assertEqual(
            self._refusal("codex", "codex.astra.high"),
            "'codex.astra.high' is not in the model table; codex has: codex.astra.default, codex.sol.high, "
            "codex.sol.ultra. At the same effort: codex.sol.high. Or use MODEL=<name> with SPEED.")

    def test_without_a_row_at_that_effort_the_sentence_is_left_out(self) -> None:
        for name in ("codex.astra.xhigh", "codex.unknown"):
            with self.subTest(name=name):
                self.assertEqual(
                    self._refusal("codex", name),
                    f"'{name}' is not in the model table; codex has: codex.astra.default, codex.sol.high, "
                    "codex.sol.ultra. Or use MODEL=<name> with SPEED.")

    def test_default_is_no_level_so_haiku_is_not_offered_for_opus(self) -> None:
        text = self._refusal("claude", "claude.opus.default")
        self.assertIn("claude has: claude.haiku.default, claude.opus.high", text)
        self.assertNotIn("At the same effort", text)

    def test_a_row_that_is_there_twice_keeps_the_old_sentence(self) -> None:
        self.assertEqual(self._refusal("claude", "claude.twice.high"),
                         "profile registry must contain exactly one row for 'claude.twice.high'")


class PacketModelNameTests(unittest.TestCase):
    def test_no_name_keeps_the_types_row(self) -> None:
        self.assertIsNone(dcb.packet_model_name({}))
        self.assertEqual(pick("build", "codex"), "codex.sol.high")

    def test_a_name_is_one_plain_word(self) -> None:
        self.assertEqual(dcb.packet_model_name({"model_name": "Opus"}), "opus")
        for bad in ("", "opus56", "claude.opus56.high", "opus high", "none!"):
            with self.subTest(value=bad), self.assertRaisesRegex(dcb.DispatchContextError, "model_name"):
                dcb.packet_model_name({"model_name": bad})

    def test_a_changed_profile_needs_a_reason_and_speed_alone_does_not(self) -> None:
        with self.assertRaisesRegex(dcb.DispatchContextError, "MODEL_OVERRIDE_REASON"):
            pick("light", "gemini", model_name="helium", speed="quick")
        self.assertEqual(
            pick("light", "gemini", model_name="helium", speed="quick", model_override_reason=REASON),
            "gemini.helium.medium")
        # Naming the model the job already runs on changes nothing.
        self.assertEqual(pick("light", "gemini", model_name="neon", speed="quick"), "gemini.neon.medium")

    def test_ultra_starts_codex_at_ultra_and_says_so_when_a_speed_was_given(self) -> None:
        with self.assertRaisesRegex(dcb.DispatchContextError, "MODEL_OVERRIDE_REASON"):
            pick("build", "codex", model_name="ultra")
        with tempfile.TemporaryDirectory() as raw:
            packet = twt.staged_packet(Path(raw), "build", "codex", model_name="ultra")
            with mock.patch.dict(dcb.LANE_CLI_PATHS, {"codex": Path("/bin/sh")}, clear=True):
                context = dcb.build_context(
                    ROOT, packet, attempt_id="d-" + "0" * 32, generation=1,
                    now=1_800_000_000, nonce="1" * 64, staged=True)
        self.assertEqual(context["authority"]["lane_args"][-1], 'model_reasoning_effort="ultra"')
        self.assertEqual(
            dcb.speed_line(ROOT, twt.runtime_rows()["build"], "codex", {"model_name": "ultra", "speed": "normal"}),
            "speed normal: ultra is an effort of its own; using it")

    def test_only_codex_has_ultra(self) -> None:
        for lane in ("claude", "gemini", "grok"):
            with self.subTest(lane=lane), self.assertRaisesRegex(
                    dcb.DispatchContextError, f"ultra is not on the {lane} lane"):
                dcb.resolve_model(lane, "ultra", None, ROOT)

    def test_a_name_and_a_full_profile_together_are_refused(self) -> None:
        with self.assertRaisesRegex(dcb.DispatchContextError, "model_name and route_profile both set"):
            pick("build", "codex", model_name="astra", route_profile="codex.sol.high",
                 model_override_reason=REASON)

    def test_the_dry_build_launches_the_named_model(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            packet = twt.staged_packet(Path(raw), "light", "gemini", model_name="helium", speed="quick")
            with mock.patch.dict(dcb.LANE_CLI_PATHS, {"gemini": Path("/bin/sh")}, clear=True):
                context = dcb.build_context(
                    ROOT, packet, attempt_id="d-" + "0" * 32, generation=1,
                    now=1_800_000_000, nonce="1" * 64, staged=True)
        self.assertEqual(context["authority"]["lane_args"][-2:], ["--model", "gemini-helium-medium"])
        self.assertEqual(context["authority"]["selected_model_sha256"], dcb.selected_model_sha256_for(
            ROOT, lane="gemini", specialist="light", route_profile="gemini.helium.medium"))


class WrapperModelTests(unittest.TestCase):
    """The real wrapper on the real tables; only the dispatcher behind it is a stub."""

    def _run(self, specialist: str, lane: str, **env: str) -> tuple[subprocess.CompletedProcess, str]:
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            (root / "shared/registries").mkdir(parents=True)
            (root / "bin").mkdir()
            (root / "body.md").write_text("Exercise the wrapper.\n", encoding="utf-8")
            for name in ("lead-windows.sh", "namespaces.sh", "specialist-runtime-map.tsv",
                         "registries/profiles.tsv"):
                (root / "shared" / name).write_bytes((ROOT / "shared" / name).read_bytes())
            stub = root / "bin/send-task.sh"
            stub.write_text('#!/bin/bash\ncat "$1" > "$PACKET_CAPTURE"\n', encoding="utf-8")
            stub.chmod(0o755)
            capture = root / "packet.md"
            clean = {k: v for k, v in os.environ.items() if k not in ("MODEL", "SPEED", "RISK", "REVIEW_MODEL")}
            done = subprocess.run(
                ["bash", str(ROOT / "scripts/send-task.sh"), "coding", str(root / "body.md"), specialist, lane],
                env={**clean, "PACKET_CAPTURE": str(capture), "REVIEWS": "none", "VAULT_ROOT": str(root), **env},
                capture_output=True, text=True, check=False, timeout=30)
            return done, capture.read_text(encoding="utf-8") if capture.exists() else ""

    def test_the_name_reaches_the_job_file(self) -> None:
        done, text = self._run("light", "gemini", MODEL="helium", SPEED="quick", MODEL_OVERRIDE_REASON=REASON)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertIn("\nspeed: quick\n", text)
        self.assertIn("\nmodel_name: helium\n", text)

    def test_chrono_asks_for_ultra_with_one_word(self) -> None:
        done, text = self._run("build", "codex", MODEL="ultra", RISK="[]",
                               MODEL_OVERRIDE_REASON="A big job that splits into four modules.")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertIn("\nmodel_name: ultra\n", text)

    def test_unset_emits_no_field(self) -> None:
        self.assertNotIn("model_name:", self._run("light", "gemini")[1])

    def test_a_wrong_name_is_refused_before_anything_is_staged(self) -> None:
        for name, message in (("helium", "helium is not on the codex lane; codex has: astra, sol, terra, ultra"),
                              ("", "model_name must be"), ("a\nb", "single-line")):
            with self.subTest(name=name):
                done, text = self._run("build", "codex", MODEL=name)
                self.assertEqual(done.returncode, 1, done.stdout)
                self.assertIn(message, done.stderr)
                self.assertEqual(text, "")

    def test_a_row_id_that_is_gone_is_refused_with_the_ones_that_exist(self) -> None:
        done, text = self._run("build", "codex", ROUTE_PROFILE="codex.astra.high", MODEL_OVERRIDE_REASON=REASON)
        self.assertEqual(done.returncode, 1, done.stdout)
        self.assertIn("'codex.astra.high' is not in the model table; codex has: codex.astra.default, ", done.stderr)
        self.assertIn(" At the same effort: codex.sol.high. Or use MODEL=<name> with SPEED.", done.stderr)
        self.assertEqual(text, "")


if __name__ == "__main__":
    unittest.main()
