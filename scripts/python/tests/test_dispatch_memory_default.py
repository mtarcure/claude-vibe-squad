"""The dispatch default is the single switch for worker memory.

Measured 2026-08-17: 2,665 of 2,669 packets ran with memory off because
this defaulted to `cold`; it was turned on to `default` that day.

Turned off again on purpose on 2026-12-23, to `none`: workers spent about 1 in
10 of their steps on the vault and rated 68% of what came back as not useful.
Chrono pastes in what matters. A packet that wants the vault says so itself.

The second half of this module pins the aperture vocabulary. The set of
recognised apertures is one fact with four independent homes in this
repository -- `clearance._APERTURES`, `broker.CONTEXT_APERTURES`,
`dispatch_context_builder.MEMORY_APERTURES`, and a `case` alternation in
`bin/send-task.sh`. `clearance` owns the vocabulary because it is the
module that validates the policy TSV against it; the other three are
copies, and these tests are what CLAUDE.md rule 10 requires of a copy that
must exist. Without them, adding an aperture in one place and not the
others emits a dispatch the broker rejects outright.
"""
from __future__ import annotations

import importlib.util
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import ModuleType

ROOT = Path(__file__).resolve().parents[3]
PYTHON_DIR = ROOT / "scripts" / "python"
if str(PYTHON_DIR) not in sys.path:
    sys.path.insert(0, str(PYTHON_DIR))

import dispatch_context_builder as dcb  # noqa: E402
from dispatch_context_builder import resolve_memory_aperture  # noqa: E402

VAULT_DIR = ROOT / "plugins" / "chrono-vault"
SEND_TASK = ROOT / "bin" / "send-task.sh"


def _load_vault_module(name: str) -> ModuleType:
    """Import a chrono-vault module without putting its directory on sys.path.

    `plugins/chrono-vault/` holds generic names (`index`, `query`, `notes`,
    `audit`), and `unittest discover` runs every test module in one process.
    Inserting that directory into `sys.path` would change which module a
    *different* test file resolves those names to, so load by file location.
    """

    synthetic = f"_aperture_pin_{name}"
    spec = importlib.util.spec_from_file_location(synthetic, VAULT_DIR / f"{name}.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    # `@dataclass` resolves its own module out of sys.modules during class
    # creation, so the entry has to exist before exec_module. The synthetic
    # name cannot collide with a real import.
    sys.modules[synthetic] = module
    spec.loader.exec_module(module)
    return module


class MemoryDefaultTests(unittest.TestCase):
    def test_absent_aperture_resolves_to_none_so_workers_read_no_memory(self):
        # 2026-12-23 (v3 spec section 5). Was `default` from 2026-08-17 and `cold` before that.
        self.assertEqual(resolve_memory_aperture({}), "none")

    def test_explicit_default_is_still_honoured(self):
        self.assertEqual(resolve_memory_aperture({"memory_aperture": "default"}), "default")

    def test_explicit_cold_is_still_honoured(self):
        self.assertEqual(resolve_memory_aperture({"memory_aperture": "cold"}), "cold")

    def test_explicit_none_is_still_honoured(self):
        self.assertEqual(resolve_memory_aperture({"memory_aperture": "none"}), "none")

    def test_empty_aperture_resolves_to_the_default(self):
        # An author who writes the key with no value gets the default, not a
        # validation error -- this is the shape `bin/send-task.sh` produces for
        # `memory_aperture:` with an empty value.
        self.assertEqual(resolve_memory_aperture({"memory_aperture": ""}), "none")

    def test_packet_contract_uses_the_resolver(self):
        aperture, focus = dcb.packet_memory_contract({})
        self.assertEqual(aperture, "none")
        self.assertIsNone(focus)


class DefaultAperturePermitsReadsTests(unittest.TestCase):
    """The launch prompt must agree with the policy the broker enforces.

    `memory.default.v1` allows recall, get_note and browse. A prompt that
    tells the worker not to call recall would switch memory off again in the
    only place that actually runs -- exactly the failure `shared/protocol.md`
    records for `record_usage` between 2026-07-25 and 2026-08-17.
    """

    def _prompt(self, aperture: str) -> str:
        return dcb.assemble_trusted_launch_prompt(
            "packet body",
            task_id="TASK-2026-08-17-0000-memory-default",
            attempt_id="d-" + "0" * 32,
            generation=1,
            memory_aperture=aperture,
        )

    def test_default_aperture_is_told_to_recall(self):
        prompt = self._prompt("default")
        self.assertIn("Recall prior context ONCE", prompt)
        self.assertNotIn("Do not call recall or get_note", prompt)

    def test_cold_aperture_is_still_told_not_to_recall(self):
        self.assertIn("Do not call recall or get_note", self._prompt("cold"))

    def test_pool_blind_aperture_is_still_told_not_to_recall(self):
        self.assertIn("Do not call recall or get_note", self._prompt("pool_blind"))


class ApertureVocabularyPinTests(unittest.TestCase):
    """One fact, four homes. These tests are the validator rule 10 asks for."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.clearance = _load_vault_module("clearance")
        cls.broker = _load_vault_module("broker")

    def test_dispatch_builder_matches_clearance(self):
        self.assertEqual(set(dcb.MEMORY_APERTURES), set(self.clearance._APERTURES))

    def test_broker_context_decoder_matches_clearance(self):
        self.assertEqual(
            set(self.broker.CONTEXT_APERTURES), set(self.clearance._APERTURES)
        )

    def test_policy_registry_defines_every_aperture(self):
        rows = (
            (ROOT / "shared" / "registries" / "memory-apertures.tsv")
            .read_text(encoding="utf-8")
            .splitlines()
        )
        declared = {line.split("\t")[1] for line in rows[1:] if line.strip()}
        self.assertEqual(declared, set(self.clearance._APERTURES))

    def test_rich_and_default_declare_the_same_policy_deliberately(self):
        """M2/rule 10: two names for one policy needs a stated winner.

        `memory.rich.v1` and `memory.default.v1` are byte-identical apart
        from `policy_id` and `aperture`. `shared/protocol.md` records that
        `default` is the one that wins -- it is the name a packet writes to
        open memory -- and `rich` is kept because live packets declare it. This is the enforcement that keeps the two in agreement:
        if they ever diverge, that has to be a decision someone made on
        purpose, not drift, and this test is where they will notice.
        """
        rows = (
            (ROOT / "shared" / "registries" / "memory-apertures.tsv")
            .read_text(encoding="utf-8")
            .splitlines()
        )
        header = rows[0].split("\t")
        policies = {}
        for line in rows[1:]:
            if not line.strip():
                continue
            cells = dict(zip(header, line.split("\t")))
            policies[cells["aperture"]] = {
                key: value
                for key, value in cells.items()
                if key not in {"policy_id", "aperture"}
            }
        self.assertIn("rich", policies)
        self.assertIn("default", policies)
        self.assertEqual(
            policies["rich"],
            policies["default"],
            "rich and default have diverged. That may be right -- but "
            "shared/protocol.md states they are the same policy with "
            "`default` as the winner, so update that paragraph in the same "
            "change rather than leaving two answers.",
        )

    def test_protocol_and_chrono_know_that_workers_have_no_memory(self):
        protocol = (ROOT / "shared" / "protocol.md").read_text(encoding="utf-8")
        self.assertIn("defaults to `none`", protocol)
        self.assertNotIn("defaults to `default`", protocol)
        # Chrono used to send note numbers. A worker can no longer open them.
        chrono = (ROOT / "chrono" / "CLAUDE.md").read_text(encoding="utf-8")
        self.assertIn("Nothing from a restricted note goes into a brief", chrono)
        for old in ("Retrieve cited notes via", "include only its memory ID"):
            self.assertNotIn(old, chrono)

    def test_send_task_case_arm_matches_clearance(self):
        text = SEND_TASK.read_text(encoding="utf-8")
        match = re.search(
            r'case "\$MEMORY_APERTURE" in\n\s*([a-z_|]+)\)\s*;;', text
        )
        self.assertIsNotNone(match, "send-task.sh no longer validates the aperture")
        self.assertEqual(set(match.group(1).split("|")), set(self.clearance._APERTURES))

    def test_send_task_default_matches_the_dispatch_default(self):
        text = SEND_TASK.read_text(encoding="utf-8")
        match = re.search(
            r'\[\[ -n "\$MEMORY_APERTURE" \]\] \|\| MEMORY_APERTURE="([a-z_]+)"', text
        )
        self.assertIsNotNone(match, "send-task.sh no longer defaults the aperture")
        self.assertEqual(match.group(1), resolve_memory_aperture({}))


class WrapperApertureTests(unittest.TestCase):
    """`scripts/send-task.sh` opens the vault on request only. The dispatcher behind it is a stub."""

    FILES = ("shared/lead-windows.sh", "shared/namespaces.sh", "shared/specialist-runtime-map.tsv",
             "shared/specialists/security.md", "shared/specialists/light.md",
             "shared/specialists/build.md")

    def _run(self, specialist: str, **env: str) -> tuple[subprocess.CompletedProcess, str]:
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            for name in self.FILES:
                (root / name).parent.mkdir(parents=True, exist_ok=True)
                (root / name).write_bytes((ROOT / name).read_bytes())
            (root / "body.md").write_text("Tidy the notes.\n", encoding="utf-8")
            stub = root / "bin/send-task.sh"
            stub.parent.mkdir()
            stub.write_text('#!/bin/bash\ncat "$1" > "$PACKET_CAPTURE"\n', encoding="utf-8")
            stub.chmod(0o755)
            capture = root / "packet.md"
            clean = {k: v for k, v in os.environ.items() if k != "MEMORY_APERTURE"}
            done = subprocess.run(
                ["bash", str(ROOT / "scripts/send-task.sh"), "coding", str(root / "body.md"), specialist],
                env={**clean, "RISK": "[]", "PACKET_CAPTURE": str(capture), "REVIEWS": "TASK-2026-12-23-0900-aabbccdd",
                     "VAULT_ROOT": str(root), **env},
                capture_output=True, text=True, check=False, timeout=30)
            return done, capture.read_text(encoding="utf-8") if capture.exists() else ""

    def test_ordinary_work_types_can_open_memory_and_unset_leaves_it_off(self):
        for role in ("light", "build"):
            with self.subTest(role=role):
                done, text = self._run(role, MEMORY_APERTURE="default")
                self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
                fields, _body = dcb._parse_task_text(text)
                self.assertEqual(dcb.packet_memory_contract(fields), ("default", None))
                self.assertNotIn("memory_aperture:", self._run(role)[1])

    def test_only_the_engines_own_words_pass_and_nothing_is_staged(self):
        # `focused` also needs a note to focus on, which this wrapper cannot name.
        for value in ("", "open", "Default", "default\nid: x", "focused"):
            with self.subTest(value=value):
                done, text = self._run("light", MEMORY_APERTURE=value)
                self.assertEqual(done.returncode, 1, done.stdout)
                self.assertIn("invalid MEMORY_APERTURE", done.stderr)
                self.assertEqual(text, "")

    def test_a_blind_role_never_reads_notes_this_way(self):
        # The engine cuts by the job's `target`, and the wrapper writes none.
        for aperture in ("default", "rich"):
            with self.subTest(aperture=aperture):
                done, text = self._run("security", MEMORY_APERTURE=aperture)
                self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
                self.assertNotIn("memory_aperture:", text)
                self.assertIn("Memory stays off", done.stdout)
        self.assertIn("\nmemory_aperture: cold\n", self._run("security", MEMORY_APERTURE="cold")[1])

    def test_both_guides_document_explicit_memory_access(self):
        wrapper = (ROOT / "scripts/send-task.sh").read_text(encoding="utf-8").split("set -euo pipefail", 1)[0]
        routing = (ROOT / "shared/routing.md").read_text(encoding="utf-8")
        words = ("MEMORY_APERTURE=default", "light")
        for name, blocks in (("wrapper", wrapper.split("\n#\n")), ("routing", routing.split("\n\n"))):
            with self.subTest(guide=name):
                self.assertTrue(any(all(word in block for word in words) for block in blocks))


if __name__ == "__main__":
    unittest.main()
