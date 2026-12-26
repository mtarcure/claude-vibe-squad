"""Wave-2 dispatcher + reconciler security/correctness fixes.

FIX 1 — send-task.sh rejects a path-traversal task id before any write.
FIX 2 — the reconciler treats a corrupt registry as a hard error: it refuses to
        write (never erasing in-flight tasks) and preserves a diagnostic copy.
FIX 3 — one canonical settleable-status set: unknown/empty/typo statuses keep the
        task open (fail closed); a sanctioned alias canonicalizes.
"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from dispatch_checkout import normal_checkout_root  # noqa: E402

# See dispatch_checkout: send-task.sh refuses to dispatch from a linked
# worktree, and that refusal runs before the guards this suite tests -- so
# without this the result depends on checkout shape, not on behaviour.
# The helper returns the root unchanged in a main checkout.
REPO = normal_checkout_root(Path(__file__).resolve().parents[3])
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from scripts.python.tests.supervisor_lifecycle import (  # noqa: E402
    cleanup_supervisors_before_root,
)

if str(REPO / "scripts" / "python") not in sys.path:
    sys.path.insert(0, str(REPO / "scripts" / "python"))
import dispatch_context_builder as dcb  # noqa: E402
import registry_reconciler as reconciler_module  # noqa: E402

RECONCILER = REPO / "scripts" / "python" / "registry_reconciler.py"
SEND_TASK = REPO / "bin" / "send-task.sh"
OUTBOX_WATCHER = REPO / "bin" / "outbox-watcher.sh"

RUNTIME_MAP = "\t".join(["specialist", "c2", "c3", "c4", "c5", "c6", "primary_lane"]) + "\n"
RUNTIME_MAP += "\t".join(["claude-spec", "x", "x", "x", "x", "x", "claude"]) + "\n"


def envelope(fm: dict, body: str = "done.") -> str:
    return "---\n" + "\n".join(f"{k}: {v}" for k, v in fm.items()) + "\n---\n\n" + body + "\n"


class Fix1TaskIdTraversal(unittest.TestCase):
    """FIX 1: a crafted task id cannot redirect the inbox write."""

    def _run(self, task_id: str) -> subprocess.CompletedProcess:
        # The id allowlist fires early (before any map lookup or file write), so
        # running against the real repo is a safe, side-effect-free early die.
        with tempfile.NamedTemporaryFile("w", suffix=".md", delete=False) as fh:
            fh.write(envelope({
                "id": task_id, "to_model": "claude", "specialist": "claude-spec",
                "source_namespace": "coding", "parallel_safe": "true",
                "direct_lane_work_allowed": "true",
            }, "body"))
            path = fh.name
        try:
            return subprocess.run([str(SEND_TASK), path, "--dry-run"],
                                  # Reach the ID guard even in detached/non-repo CI fixtures.
                                  env={**os.environ, "SQUAD_BASE_BRANCH": "v2"},
                                  capture_output=True, text=True, timeout=60)
        finally:
            os.unlink(path)

    def test_traversal_ids_rejected(self):
        for bad in ("../../../tmp/evil", "TASK-2026-07-16-0055-a/b",
                    "TASK-2026-07-16-0055-../x", "TASK-2026-07-16-0055-a.b",
                    "TASK-2026-07-16-0055- space"):
            r = self._run(bad)
            self.assertNotEqual(r.returncode, 0, msg=f"{bad!r} should be rejected")
            self.assertIn("invalid task id", (r.stdout + r.stderr).lower(), msg=f"{bad!r}")

    def test_valid_id_passes_id_gate(self):
        r = self._run("TASK-2026-07-16-0055-wave2sec")
        # A valid id must NOT trip the id allowlist (it may still exit later for
        # unrelated reasons — we only assert the id gate did not reject it).
        self.assertNotIn("invalid task id", (r.stdout + r.stderr).lower())


class ReconcilerFixture:
    def fixture(self, registry_bytes: bytes | None, responses: dict | None = None):
        root = Path(tempfile.mkdtemp(prefix="wave2-"))
        (root / "shared").mkdir(parents=True)
        (root / "shared" / "specialist-runtime-map.tsv").write_text(RUNTIME_MAP, encoding="utf-8")
        state = root / "_state"
        state.mkdir(parents=True)
        if registry_bytes is not None:
            (state / "active-tasks.json").write_bytes(registry_bytes)
        for rel, content in (responses or {}).items():
            dest = root / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_text(content, encoding="utf-8")
        env = {
            **os.environ, "VAULT_ROOT": str(root), "RESPONSE_MIN_AGE_SECONDS": "0",
            "TMUX_BIN": "/nonexistent/tmux", "SQUAD_SESSION": "none", "PYTHONDONTWRITEBYTECODE": "1",
        }
        return root, state, env

    def reconcile(self, env, task_id="TASK-2026-07-16-0000-probe"):
        return subprocess.run([sys.executable, str(RECONCILER), "--task-id", task_id],
                              env=env, capture_output=True, text=True, timeout=60)

    def register(self, env, task_id, entry_json):
        return subprocess.run([sys.executable, str(RECONCILER),
                               "--register-task", task_id, "--entry-json", entry_json],
                              env=env, capture_output=True, text=True, timeout=60)


class Fix2CorruptRegistry(ReconcilerFixture, unittest.TestCase):
    """FIX 2: corrupt registry is a hard error; never silently reset to empty."""

    def test_malformed_json_is_hard_error_and_preserved(self):
        corrupt = b'{ this is not valid json '
        root, state, env = self.fixture(corrupt)
        r = self.reconcile(env)
        self.assertEqual(r.returncode, 2)
        self.assertIn("not valid JSON", r.stderr)
        # original file untouched; diagnostic copy preserved
        self.assertEqual((state / "active-tasks.json").read_bytes(), corrupt)
        self.assertTrue(list(state.glob("active-tasks.json.corrupt.*")))

    def test_non_object_json_is_hard_error(self):
        root, state, env = self.fixture(b'[1, 2, 3]')
        r = self.reconcile(env)
        self.assertEqual(r.returncode, 2)
        self.assertIn("not a JSON object", r.stderr)
        self.assertEqual((state / "active-tasks.json").read_bytes(), b'[1, 2, 3]')

    def test_register_on_corrupt_registry_does_not_erase(self):
        # THE data-loss scenario: a dispatch registration must NOT replace a
        # corrupt (but recoverable) registry with a one-entry registry.
        corrupt = b'{"in-flight-task": broken'
        root, state, env = self.fixture(corrupt)
        r = self.register(env, "TASK-2026-07-16-0001-new", "{}")
        self.assertEqual(r.returncode, 2)
        self.assertEqual((state / "active-tasks.json").read_bytes(), corrupt)  # not erased
        self.assertTrue(list(state.glob("active-tasks.json.corrupt.*")))

    def test_absent_registry_is_legitimate_empty(self):
        root, state, env = self.fixture(None)  # no file at all
        r = self.reconcile(env)
        self.assertEqual(r.returncode, 0)


class Fix3CanonicalStatus(ReconcilerFixture, unittest.TestCase):
    """FIX 3: only canonical statuses settle; unknown/empty keep the task open."""

    def _entry(self):
        # non-mandatory so it settles to its own response status (no cross-family hold)
        return {"compatibility_namespace": "coding", "specialist": "claude-spec",
                "to_model": "claude", "source_namespace": "coding",
                "review_model": "none", "mandatory_review": "false", "status": "in-flight"}

    def _settle_entry(self, response_status: str, overrides: dict | None = None) -> dict:
        t = "TASK-2026-07-16-0002-status"
        resp = {f"departments/coding/outbox/{t}-response.md": envelope({
            "id": f"{t}-response", "in_response_to": t, "from": "claude",
            "to": "chrono", "type": "RESULT", "status": response_status,
        })}
        entry = {**self._entry(), **(overrides or {})}
        root, state, env = self.fixture(json.dumps({t: entry}).encode(), resp)
        self.reconcile(env, t)
        return json.loads((state / "active-tasks.json").read_text())[t]

    def _settle_to(self, response_status: str) -> str:
        return self._settle_entry(response_status)["status"]

    def test_typo_status_keeps_task_open(self):
        self.assertEqual(self._settle_to("compelted"), "in-flight")

    def test_empty_status_keeps_task_open(self):
        self.assertEqual(self._settle_to(""), "in-flight")

    def test_canonical_statuses_settle(self):
        self.assertEqual(self._settle_to("complete"), "complete")
        self.assertEqual(self._settle_to("blocked"), "blocked")

    def test_untriggered_needs_review_settles_complete_with_a_coordination_flag(self):
        """b92a55f2: a worker cannot manufacture review debt.

        `needs_review` is still a canonical settleable status -- it is what a
        TRIGGERED packet settles to.  Absent a trusted packet trigger the
        reconciler now records the outcome (`complete`) separately from the
        nonblocking coordination request, preserving the raw spelling in
        `worker_reported_status`.  Asserting only the old identity mapping would
        re-admit the escalation this fix removed.
        """
        entry = self._settle_entry("needs_review")
        self.assertEqual(entry["status"], "complete")
        self.assertIs(entry.get("coordination_requested"), True)
        self.assertEqual(entry.get("worker_reported_status"), "needs_review")

    def test_triggered_needs_review_still_settles_as_review_debt(self):
        """The control: with a trusted trigger the review hold is real."""
        entry = self._settle_entry(
            "needs_review",
            overrides={"mandatory_review": "true", "review_model": "gpt-codex"},
        )
        self.assertEqual(entry["status"], reconciler_module.REVIEW_REQUIRED)

    def test_sanctioned_alias_canonicalizes(self):
        self.assertEqual(self._settle_to("completed"), "complete")


# ── codex BLOCK re-review regressions (wave2fix1) ──────────────────────────────


class Block1SymlinkedInbox(unittest.TestCase):
    """BLOCK1: a pre-existing inbox symlink pointing OUTSIDE the vault must be
    rejected — comparing dest-parent to the (attacker-controlled) inbox is not
    enough because both resolve through the same symlink."""

    def test_symlinked_inbox_is_rejected_and_nothing_escapes(self):
        root = Path(tempfile.mkdtemp(prefix="wave2-b1-"))
        try:
            outside = root / "outside"
            outside.mkdir()
            vault = root / "vault"
            vault.mkdir()
            for name in ("bin", "shared", "scripts", "model-lanes"):
                (vault / name).symlink_to(REPO / name)
            (vault / "_state").mkdir()
            dept = vault / "departments" / "coding"
            dept.mkdir(parents=True)
            for sub in ("active", "outbox", "archive"):
                (dept / sub).mkdir()
            # THE attack: inbox is a symlink to a directory outside the vault
            (dept / "inbox").symlink_to(outside)

            task_id = "TASK-2026-07-16-0245-b1probe"
            pkt = root / f"{task_id}.md"
            pkt.write_text(envelope({
                "id": task_id, "to_model": "claude", "specialist": "light",
                "model_override_reason": "hermetic physical inbox fixture",
                "source_namespace": "shared", "compatibility_namespace": "coding",
                "run_id": "wave2-b1-symlinked-inbox",
                "parallel_safe": "true", "direct_lane_work_allowed": "false",
                "reviews": "none",
                "write_scope": "[]",
                "return_artifact": f"{dept}/outbox/{task_id}-response.md",
            }, "body"), encoding="utf-8")

            # vault is a plain tempdir, not a git checkout, so send-task.sh
            # cannot derive a branch and now refuses to guess one; supply
            # it explicitly.
            env = {**os.environ, "VAULT_ROOT": str(vault), "SKIP_NUDGE": "1",
                   "SQUAD_BASE_BRANCH": "v2",
                   }
            r = subprocess.run([str(SEND_TASK), str(pkt)], env=env,
                               capture_output=True, text=True, timeout=120)
            out = r.stdout + r.stderr
            self.assertNotEqual(r.returncode, 0, msg=out)
            self.assertRegex(out, r"expected physical directory|symlinked mailbox")
            # security property: nothing was written into the outside target
            self.assertEqual(list(outside.iterdir()), [], msg=f"escaped: {out}")
        finally:
            shutil.rmtree(root, ignore_errors=True)

    def test_legitimate_real_inbox_still_dispatches(self):
        # guard: the containment fix must NOT reject a normal (real-dir) inbox, even
        # when VAULT_ROOT lives under a symlinked prefix like macOS /tmp->/private/tmp.
        # Keep the real dispatcher and context handoff, but replace the detached
        # board process and context builder with fixture-local recorders. This test
        # is about the physical inbox boundary, not an installed model CLI.
        root = Path(tempfile.mkdtemp(prefix="wave2-b1ok-"))
        try:
            vault = root / "vault"
            vault.mkdir()
            for name in ("shared", "model-lanes"):
                (vault / name).symlink_to(REPO / name)

            fixture_bin = vault / "bin"
            fixture_bin.mkdir()
            for entry in (REPO / "bin").iterdir():
                if entry.name != "board-supervisor.sh":
                    (fixture_bin / entry.name).symlink_to(
                        entry, target_is_directory=entry.is_dir()
                    )
            launch_marker = root / "board-launch.args"
            supervisor = fixture_bin / "board-supervisor.sh"
            supervisor.write_text(
                "#!/bin/sh\n"
                "set -eu\n"
                ": \"${WAVE2_BOARD_LAUNCH_MARKER:?}\"\n"
                ": \"${BOARD_DISPATCH_DESCRIPTOR_PATH:?}\"\n"
                "while [ ! -f \"$BOARD_DISPATCH_DESCRIPTOR_PATH\" ]; do "
                "sleep 0.01; done\n"
                "printf '%s\\n' \"$@\" > \"$WAVE2_BOARD_LAUNCH_MARKER\"\n",
                encoding="utf-8",
            )
            supervisor.chmod(0o755)

            fixture_scripts = vault / "scripts"
            fixture_scripts.mkdir()
            for entry in (REPO / "scripts").iterdir():
                if entry.name != "python":
                    (fixture_scripts / entry.name).symlink_to(
                        entry, target_is_directory=entry.is_dir()
                    )
            fixture_python = fixture_scripts / "python"
            fixture_python.mkdir()
            for entry in (REPO / "scripts" / "python").iterdir():
                if entry.name not in {
                    "board_process_truth.py",
                    "dispatch_context_builder.py",
                    "host_admission.py",
                }:
                    (fixture_python / entry.name).symlink_to(
                        entry, target_is_directory=entry.is_dir()
                    )
            (fixture_python / "board_process_truth.py").write_text(
                "import hashlib, json, os, tempfile\n"
                "from datetime import datetime, timezone\n"
                "def utc_now():\n"
                "    return datetime.now(timezone.utc).isoformat()\n"
                "def observe_process(pid):\n"
                "    pid = int(pid)\n"
                "    return {'pid': pid, 'pgid': pid, "
                "'process_start_token': 'fixture:physical-inbox', "
                "'argv_sha256': hashlib.sha256(str(pid).encode()).hexdigest()}\n"
                "def atomic_write_json(path, payload, *, exclusive=False):\n"
                "    path = os.fspath(path)\n"
                "    parent = os.path.dirname(path) or '.'\n"
                "    fd, temporary = tempfile.mkstemp(prefix='.fixture-', dir=parent)\n"
                "    try:\n"
                "        with os.fdopen(fd, 'w', encoding='utf-8') as handle:\n"
                "            json.dump(payload, handle, sort_keys=True)\n"
                "            handle.write('\\n')\n"
                "            handle.flush()\n"
                "            os.fsync(handle.fileno())\n"
                "        if exclusive and os.path.exists(path): return False\n"
                "        os.replace(temporary, path)\n"
                "        return True\n"
                "    finally:\n"
                "        if os.path.exists(temporary): os.unlink(temporary)\n",
                encoding="utf-8",
            )
            # Production binds the admission decision to the exact candidate
            # vector: host_admission.py computes candidate_vector_sha256 and
            # send-task.sh refuses a reply whose hash does not match, so a stub
            # that omits the field is rejected with "candidate vector binding
            # mismatch" before the behaviour under test is ever reached. Echo
            # back the vector we were handed so the stub honours that contract.
            (fixture_python / "host_admission.py").write_text(
                "import json, sys\n"
                "argv = sys.argv[1:]\n"
                "vector = (argv[argv.index('--vector-sha256') + 1]\n"
                "          if '--vector-sha256' in argv else '')\n"
                "print(json.dumps({'admitted': True, 'action': 'admit',\n"
                "                  'candidate_vector_sha256': vector}))\n",
                encoding="utf-8",
            )
            context_builder = fixture_python / "dispatch_context_builder.py"
            context_builder.write_text(
                "#!/usr/bin/env python3\n"
                "import json\n"
                "from pathlib import Path\n"
                "import sys\n"
                "if len(sys.argv) < 2 or sys.argv[1] != 'build':\n"
                "    raise SystemExit(64)\n"
                "pairs = iter(sys.argv[2:])\n"
                "args = {flag: next(pairs) for flag in pairs}\n"
                "required = {'--repo-root', '--task-file', '--attempt-id', "
                "'--generation', '--output'}\n"
                "if set(args) != required:\n"
                "    raise SystemExit(64)\n"
                "Path(args['--output']).write_text(\n"
                "    json.dumps({'fixture': 'physical-inbox', **args}, sort_keys=True) "
                "+ '\\n', encoding='utf-8'\n"
                ")\n",
                encoding="utf-8",
            )

            (vault / "_state").mkdir()
            dept = vault / "departments" / "coding"
            for sub in ("inbox", "active", "outbox", "archive"):
                (dept / sub).mkdir(parents=True)
            task_id = "TASK-2026-07-16-0245-b1okprobe"
            artifact = f"departments/coding/outbox/{task_id}-response.md"
            pkt = root / f"{task_id}.md"
            pkt.write_text(envelope({
                "id": task_id, "to_model": "claude", "specialist": "light",
                "model_override_reason": "hermetic physical inbox fixture",
                "source_namespace": "shared", "compatibility_namespace": "coding",
                "run_id": "P1-7-PHYSICAL-INBOX",
                "result_type": "normal", "read_scope": "[]",
                "parallel_safe": "true", "direct_lane_work_allowed": "false",
                "mandatory_review": "false", "review_model": "none",
                "reviews": "none",
                "write_scope": f"[{artifact}]", "return_artifact": artifact,
            }, "body"), encoding="utf-8")
            # vault is a plain tempdir, not a git checkout; see the sibling
            # env dicts above in this class for why this is required now.
            env = {**os.environ, "VAULT_ROOT": str(vault), "SKIP_NUDGE": "1",
                   "SQUAD_DISPATCH_MODE": "board",
                   "SQUAD_BASE_BRANCH": "v2",
                   "UV_CACHE_DIR": str(root / "uv-cache"),
                   "WAVE2_BOARD_LAUNCH_MARKER": str(launch_marker)}
            r = subprocess.run([str(SEND_TASK), str(pkt)], env=env,
                               capture_output=True, text=True, timeout=120)
            self.assertEqual(r.returncode, 0, msg=r.stdout + r.stderr)
            delivered = dept / "inbox" / f"{task_id}.md"
            self.assertTrue(delivered.is_file())
            delivered_text = delivered.read_text(encoding="utf-8")
            self.assertIn(f"return_artifact: {artifact}\n", delivered_text)
            self.assertIn(f"write_scope: [{artifact}]\n", delivered_text)

            deadline = time.monotonic() + 5
            while not launch_marker.is_file() and time.monotonic() < deadline:
                time.sleep(0.01)
            self.assertTrue(launch_marker.is_file(), msg="fixture supervisor did not run")
            launch_args = launch_marker.read_text(encoding="utf-8").splitlines()
            self.assertEqual(launch_args[0], "detached-launch")
            self.assertTrue(any(arg.endswith(".context.json") for arg in launch_args))
            descriptors = list((vault / "_state" / "board-dispatch").glob("*.dispatch.json"))
            self.assertEqual(len(descriptors), 1)
            process_record = json.loads(descriptors[0].read_text(encoding="utf-8"))
            self.assertEqual(process_record["schema"], "board-dispatch-process/v2")
            self.assertEqual(process_record["task_id"], task_id)
            self.assertIn("process_start_token", process_record)
            self.assertIn("argv_sha256", process_record)
        finally:
            cleanup_supervisors_before_root(root, vault)

    def test_compatibility_namespace_cannot_steer_the_mailbox_at_all(self):
        """The traversal is unreachable: the mailbox is no longer packet-derived.

        The transport collapse (`shared/protocol.md` § board-native transport)
        pinned every dispatch to `dispatch_context_builder.CANONICAL_MAILBOX_ROOT`,
        so `bin/send-task.sh` never reads `compatibility_namespace` from the
        packet.  The old assertion looked for a rejection MESSAGE; a message that
        no longer exists because the field is no longer honoured is a stronger
        guarantee, not a weaker one -- but only if the pin itself is asserted.
        So this checks both halves: the constant still matches, and a
        traversal-shaped value reaches neither the announced mailbox nor disk.
        """
        # Half 1 -- the pin. If a future change reintroduces a packet-derived
        # mailbox, this fails even though half 2 might still look clean.
        self.assertEqual(
            dcb.CANONICAL_MAILBOX_ROOT.as_posix(), "departments/coding"
        )
        send_task_source = SEND_TASK.read_text(encoding="utf-8")
        self.assertIn('MAILBOX_NAMESPACE="coding"', send_task_source)
        self.assertNotIn("compatibility_namespace", send_task_source)

        # Half 2 -- live behaviour. `--dry-run` exits DRY_RUN_ADMITTED after
        # every gate and before any mailbox write, so the announced paths are
        # the ones a real dispatch would use.
        root = Path(tempfile.mkdtemp(prefix="wave2-b1compat-"))
        try:
            from scripts.python.tests.dispatch_checkout import install_dispatch_assets
            from scripts.python.tests.ci_host_independence import hermetic_lane_cli_environment

            for name in ("shared", "model-lanes"):
                shutil.copytree(REPO / name, root / name)
            install_dispatch_assets(root)
            task_id = "TASK-2026-07-16-0330-compatprobe"
            pkt = root / f"{task_id}.md"
            pkt.write_text(envelope({
                "id": task_id, "to_model": "claude", "specialist": "light",
                "model_override_reason": "hermetic physical inbox fixture",
                "source_namespace": "shared",
                "compatibility_namespace": "../../escaped-compat",
                "run_id": "wave2-compat-pin",
                "result_type": "normal", "review_triggers": "[]",
                "parallel_safe": "true", "direct_lane_work_allowed": "false",
                "reviews": "none",
                "write_scope": "[]",
                "return_artifact":
                    f"departments/coding/outbox/{task_id}-response.md",
            }, "body"), encoding="utf-8")

            env = {
                **hermetic_lane_cli_environment(self, ("claude",)),
                "VAULT_ROOT": str(root),
                "SKIP_NUDGE": "1",
                "SQUAD_BASE_BRANCH": "v2",
            }
            r = subprocess.run([str(SEND_TASK), str(pkt), "--dry-run"], env=env,
                               capture_output=True, text=True, timeout=120)
            out = r.stdout + r.stderr
            self.assertEqual(r.returncode, 2, msg=out)
            self.assertIn(
                f"Board inbox: departments/coding/inbox/{task_id}.md", out
            )
            self.assertNotIn("escaped-compat", out)
            self.assertFalse((REPO / "escaped-compat").exists(), msg=out)
            self.assertFalse(
                (REPO.parent / "escaped-compat").exists(), msg=out
            )
        finally:
            shutil.rmtree(root, ignore_errors=True)

    def test_static_mailbox_symlink_components_reject_before_external_write(self):
        for component in ("departments", "mailbox", "inbox"):
            with self.subTest(component=component):
                root = Path(tempfile.mkdtemp(prefix=f"wave2-b1-{component}-"))
                try:
                    vault = root / "vault"
                    outside = root / "outside"
                    vault.mkdir()
                    outside.mkdir()
                    from scripts.python.tests.dispatch_checkout import install_dispatch_assets

                    install_dispatch_assets(vault)
                    if component == "departments":
                        (vault / "departments").symlink_to(outside)
                    elif component == "mailbox":
                        (vault / "departments").mkdir()
                        (vault / "departments" / "coding").symlink_to(outside)
                    else:
                        dept = vault / "departments" / "coding"
                        dept.mkdir(parents=True)
                        (dept / "inbox").symlink_to(outside)

                    task_id = f"TASK-2026-07-16-0330-{component}probe"
                    pkt = root / f"{task_id}.md"
                    pkt.write_text(envelope({
                        "id": task_id, "to_model": "claude", "specialist": "light",
                        "model_override_reason": "hermetic physical inbox fixture",
                        "run_id": "wave2-static-symlink",
                        "result_type": "normal",
                        "review_triggers": "[]",
                        "source_namespace": "shared", "compatibility_namespace": "coding",
                        "parallel_safe": "true", "direct_lane_work_allowed": "false",
                        "reviews": "none",
                        "write_scope": f"[departments/coding/outbox/{task_id}-response.md]",
                        "return_artifact": f"departments/coding/outbox/{task_id}-response.md",
                    }, "body"), encoding="utf-8")
                    # vault is a plain tempdir, not a git checkout; see the
                    # sibling env dicts above in this class for why this is
                    # required now.
                    env = {**os.environ, "VAULT_ROOT": str(vault), "SKIP_NUDGE": "1",
                           "SQUAD_BASE_BRANCH": "v2",
                           }

                    r = subprocess.run([str(SEND_TASK), str(pkt)], env=env,
                                       capture_output=True, text=True, timeout=60)
                    out = r.stdout + r.stderr
                    self.assertNotEqual(r.returncode, 0, msg=out)
                    self.assertIn("symlinked mailbox path component", out)
                    self.assertEqual(list(outside.iterdir()), [], msg=out)
                finally:
                    shutil.rmtree(root, ignore_errors=True)


class Med5NulTaskId(unittest.TestCase):
    """MED5: a raw NUL in the id frontmatter is stripped by $(...) and would collide
    to a different valid id — it must be rejected on the raw bytes."""

    def test_nul_in_task_id_is_rejected(self):
        with tempfile.NamedTemporaryFile("wb", suffix=".md", delete=False) as fh:
            fh.write(
                b"---\nid: TASK-2026-07-16-0245-a\x00b\nto_model: claude\n"
                b"specialist: build\nsource_namespace: shared\nrisk: []\n"
                b"parallel_safe: true\ndirect_lane_work_allowed: true\n---\n\nbody\n"
            )
            path = fh.name
        try:
            r = subprocess.run([str(SEND_TASK), path, "--dry-run"],
                               # Reach raw-byte validation before any branch-dependent work.
                               env={**os.environ, "SQUAD_BASE_BRANCH": "v2"},
                               capture_output=True, text=True, timeout=60)
            out = (r.stdout + r.stderr).lower()
            self.assertNotEqual(r.returncode, 0, msg=out)
            self.assertIn("nul byte", out)
        finally:
            os.unlink(path)


class Med4InvalidUtf8Registry(ReconcilerFixture, unittest.TestCase):
    """MED4: an invalid-UTF-8 registry must fail closed (exit 2) with a byte-for-byte
    diagnostic, not an uncaught UnicodeDecodeError."""

    def test_invalid_utf8_registry_is_hard_error_and_preserved(self):
        corrupt = b'\xff\xfe\xfd not valid utf-8 { "in-flight":'
        root, state, env = self.fixture(corrupt)
        r = self.reconcile(env)
        self.assertEqual(r.returncode, 2, msg=r.stderr)
        self.assertIn("not valid UTF-8", r.stderr)
        self.assertEqual((state / "active-tasks.json").read_bytes(), corrupt)  # not erased
        diags = list(state.glob("active-tasks.json.corrupt.*"))
        self.assertTrue(diags)
        self.assertEqual(diags[0].read_bytes(), corrupt)  # byte-for-byte


class Block2InvalidStatusReviewHold(ReconcilerFixture, unittest.TestCase):
    """BLOCK2: an invalid-status response WITH a fresh return artifact must NOT
    settle a mandatory cross-family task to work-done-no-envelope (which bypasses the
    Option-A hold). It must keep the task open and flag the invalid status."""

    def test_invalid_status_with_artifact_keeps_mandatory_task_open(self):
        t = "TASK-2026-07-16-0245-b2probe"
        entry = {
            "compatibility_namespace": "coding", "specialist": "claude-spec",
            "to_model": "claude", "source_namespace": "coding",
            "review_model": "gpt-codex", "mandatory_review": "true",
            "status": "in-flight",
            "dispatched_at": "2020-01-01T00:00:00+00:00",  # long ago -> grace path open
            "return_artifact": "return.md",
        }
        resp = {f"departments/coding/outbox/{t}-response.md": envelope({
            "id": f"{t}-response", "in_response_to": t, "from": "claude",
            "to": "chrono", "type": "RESULT", "status": "compelted"})}  # typo status
        root, state, env = self.fixture(json.dumps({t: entry}).encode(), resp)
        artifact = root / "return.md"
        artifact.write_text("work output\n", encoding="utf-8")
        old = time.time() - 3600  # aged past the no-envelope grace so the OLD code settled
        os.utime(artifact, (old, old))

        r = self.reconcile(env, t)
        self.assertEqual(r.returncode, 0, msg=r.stderr)
        final = json.loads((state / "active-tasks.json").read_text())[t]
        self.assertEqual(final["status"], "in-flight")          # NOT work-done-no-envelope
        self.assertNotIn("review_required_by", final)           # never settled to review
        self.assertEqual(final.get("invalid_response_status"), "compelted")

    def test_unready_invalid_response_suppresses_backstop_then_stays_open(self):
        t = "TASK-2026-07-16-0330-ageprobe"
        entry = {
            "compatibility_namespace": "coding", "specialist": "claude-spec",
            "to_model": "claude", "source_namespace": "coding",
            "review_model": "gpt-codex", "mandatory_review": "true",
            "status": "in-flight", "dispatched_at": "2020-01-01T00:00:00+00:00",
            "return_artifact": "return.md",
        }
        rel = f"departments/coding/outbox/{t}-response.md"
        root, state, env = self.fixture(json.dumps({t: entry}).encode(), {
            rel: envelope({"id": f"{t}-response", "in_response_to": t,
                           "from": "claude", "to": "chrono", "type": "RESULT",
                           "status": "compelted"}),
        })
        artifact = root / "return.md"
        artifact.write_text("work output\n", encoding="utf-8")
        old = time.time() - 3600
        os.utime(artifact, (old, old))
        env.update({"RESPONSE_MIN_AGE_SECONDS": "300", "NO_ENVELOPE_GRACE_SECONDS": "0",
                    "NO_ENVELOPE_MIN_DISPATCH_AGE_SECONDS": "0"})

        first = self.reconcile(env, t)
        self.assertEqual(first.returncode, 0, msg=first.stderr)
        first_entry = json.loads((state / "active-tasks.json").read_text())[t]
        self.assertEqual(first_entry["status"], "in-flight")
        self.assertNotIn("missing_envelope_artifact", first_entry)
        self.assertNotIn("invalid_response_status", first_entry)  # not parsed until ready

        response = root / rel
        os.utime(response, (old, old))
        second = self.reconcile(env, t)
        self.assertEqual(second.returncode, 0, msg=second.stderr)
        final = json.loads((state / "active-tasks.json").read_text())[t]
        self.assertEqual(final["status"], "in-flight")
        self.assertEqual(final.get("invalid_response_status"), "compelted")
        self.assertNotIn("review_required_by", final)

    def test_unready_response_reopens_provisional_backstop_state(self):
        t = "TASK-2026-07-16-0330-reopenprobe"
        entry = {
            "compatibility_namespace": "coding", "specialist": "claude-spec",
            "to_model": "claude", "source_namespace": "coding",
            "review_model": "gpt-codex", "mandatory_review": "true",
            "status": "work-done-no-envelope",
            "work_landed_at": "2020-01-01T00:00:00+00:00",
            "missing_envelope_artifact": "return.md",
            "prior_missing_envelope_status": "work-done-no-envelope",
        }
        rel = f"departments/coding/outbox/{t}-response.md"
        root, state, env = self.fixture(json.dumps({t: entry}).encode(), {
            rel: envelope({"id": f"{t}-response", "in_response_to": t,
                           "from": "claude", "to": "chrono", "type": "RESULT",
                           "status": "compelted"}),
        })
        env["RESPONSE_MIN_AGE_SECONDS"] = "300"

        r = self.reconcile(env, t)
        self.assertEqual(r.returncode, 0, msg=r.stderr)
        final = json.loads((state / "active-tasks.json").read_text())[t]
        self.assertEqual(final["status"], "in-flight")
        self.assertNotIn("work_landed_at", final)
        self.assertNotIn("missing_envelope_artifact", final)
        self.assertNotIn("prior_missing_envelope_status", final)

    def test_genuinely_absent_response_still_reaches_backstop(self):
        t = "TASK-2026-07-16-0330-absentprobe"
        entry = {
            "compatibility_namespace": "coding", "specialist": "claude-spec",
            "to_model": "claude", "source_namespace": "coding",
            "review_model": "none", "mandatory_review": "false",
            "status": "in-flight", "dispatched_at": "2020-01-01T00:00:00+00:00",
            "return_artifact": "return.md",
        }
        root, state, env = self.fixture(json.dumps({t: entry}).encode())
        artifact = root / "return.md"
        artifact.write_text("work output\n", encoding="utf-8")
        old = time.time() - 3600
        os.utime(artifact, (old, old))
        env.update({"NO_ENVELOPE_GRACE_SECONDS": "0",
                    "NO_ENVELOPE_MIN_DISPATCH_AGE_SECONDS": "0"})

        r = self.reconcile(env, t)
        self.assertEqual(r.returncode, 0, msg=r.stderr)
        final = json.loads((state / "active-tasks.json").read_text())[t]
        self.assertEqual(final["status"], "work-done-no-envelope")

    def test_corrected_canonical_response_clears_invalid_status_diagnostic(self):
        t = "TASK-2026-07-16-0330-correctedprobe"
        entry = {
            "compatibility_namespace": "coding", "specialist": "claude-spec",
            "to_model": "claude", "source_namespace": "coding",
            "review_model": "gpt-codex", "mandatory_review": "true",
            "status": "in-flight", "invalid_response_status": "compelted",
        }
        rel = f"departments/coding/outbox/{t}-response.md"
        root, state, env = self.fixture(json.dumps({t: entry}).encode(), {
            rel: envelope({"id": f"{t}-response", "in_response_to": t,
                           "from": "claude", "to": "chrono", "type": "RESULT",
                           "status": "complete"}),
        })

        r = self.reconcile(env, t)
        self.assertEqual(r.returncode, 0, msg=r.stderr)
        final = json.loads((state / "active-tasks.json").read_text())[t]
        self.assertEqual(final["status"], "review-required")
        self.assertNotIn("invalid_response_status", final)


class Block3WatcherNoArchive(unittest.TestCase):
    """BLOCK3: the outbox watcher must NOT archive the actionable packet when the
    shared reconciler did not canonically settle (e.g. unknown status)."""

    def _vault(self, root: Path):
        vault = root / "vault"
        (vault / "bin").mkdir(parents=True)
        (vault / "bin" / "outbox-watcher.sh").symlink_to(OUTBOX_WATCHER)
        # a fast reconciler shim: real reconciler logic, no uv startup cost
        shim = vault / "bin" / "registry-reconciler.sh"
        shim.write_text(f'#!/bin/bash\nexec "{sys.executable}" "{RECONCILER}" "$@"\n',
                        encoding="utf-8")
        shim.chmod(0o755)
        for name in ("shared", "scripts"):
            (vault / name).symlink_to(REPO / name)
        (vault / "_state").mkdir()
        # non-coding namespace: the "coding" watcher spawns a `while true` periodic
        # reconciler that would hold the captured stdout pipe open forever.
        dept = vault / "departments" / "security"
        for sub in ("inbox", "active", "outbox", "archive"):
            (dept / sub).mkdir(parents=True)
        return vault, dept

    def test_unknown_status_response_is_not_archived(self):
        root = Path(tempfile.mkdtemp(prefix="wave2-b3-"))
        try:
            vault, dept = self._vault(root)
            t = "TASK-2026-07-16-0245-b3probe"
            entry = {"compatibility_namespace": "security", "specialist": "claude-spec",
                     "to_model": "claude", "source_namespace": "security",
                     "review_model": "none", "mandatory_review": "false",
                     "status": "in-flight"}
            (vault / "_state" / "active-tasks.json").write_text(json.dumps({t: entry}))
            packet = dept / "active" / f"{t}.md"
            packet.write_text(f"---\nid: {t}\n---\nbody\n", encoding="utf-8")
            resp = dept / "outbox" / f"{t}-response.md"
            resp.write_text(envelope({"id": f"{t}-response", "in_response_to": t,
                                      "from": "claude", "to": "chrono", "type": "RESULT",
                                      "status": "compelted"}), encoding="utf-8")  # unknown
            fakebin = root / "fakebin"
            fakebin.mkdir()
            fsw = fakebin / "fswatch"
            fsw.write_text("#!/bin/bash\nprintf '%s\\0' \"$FAKE_FSWATCH_EMIT\"\n",
                           encoding="utf-8")
            fsw.chmod(0o755)
            env = {**os.environ, "VAULT_ROOT": str(vault), "SQUAD_SESSION": "none",
                   "RESPONSE_MIN_AGE_SECONDS": "0", "FAKE_FSWATCH_EMIT": str(resp),
                   "PATH": f"{fakebin}:{os.environ['PATH']}"}
            env.pop("CHRONO_VAULT_ROOT", None)  # autocapture returns immediately
            r = subprocess.run(["bash", str(vault / "bin" / "outbox-watcher.sh"), "security"],
                               env=env, capture_output=True, text=True, timeout=60)
            out = r.stdout + r.stderr
            self.assertTrue(packet.exists(), msg=f"packet was archived!\n{out}")
            self.assertFalse((dept / "archive" / f"{t}.md").exists(), msg=out)
            self.assertIn("not archiving", out)
        finally:
            shutil.rmtree(root, ignore_errors=True)

    def test_reconciler_failure_cannot_fall_back_to_terminal_status(self):
        root = Path(tempfile.mkdtemp(prefix="wave2-reconcile-fail-"))
        try:
            vault, dept = self._vault(root)
            reconciler = vault / "bin" / "registry-reconciler.sh"
            reconciler.write_text("#!/bin/bash\necho 'forced failure' >&2\nexit 70\n",
                                  encoding="utf-8")
            task_id = "TASK-2026-08-07-1010-reconcile-fail"
            entry = {
                "compatibility_namespace": "security",
                "specialist": "claude-spec",
                "to_model": "claude",
                "source_namespace": "security",
                "review_model": "none",
                "mandatory_review": "false",
                "status": "in-flight",
            }
            registry = vault / "_state" / "active-tasks.json"
            registry.write_text(json.dumps({task_id: entry}), encoding="utf-8")
            packet = dept / "active" / f"{task_id}.md"
            packet.write_text(f"---\nid: {task_id}\n---\nbody\n", encoding="utf-8")
            response = dept / "outbox" / f"{task_id}-response.md"
            response.write_text(
                envelope({
                    "id": f"{task_id}-response",
                    "in_response_to": task_id,
                    "from": "claude",
                    "to": "chrono",
                    "type": "RESULT",
                    "status": "complete",
                }),
                encoding="utf-8",
            )
            fakebin = root / "fakebin"
            fakebin.mkdir()
            fswatch = fakebin / "fswatch"
            fswatch.write_text("#!/bin/bash\nexit 0\n", encoding="utf-8")
            fswatch.chmod(0o755)
            env = {
                **os.environ,
                "VAULT_ROOT": str(vault),
                "SQUAD_SESSION": "none",
                "RESPONSE_MIN_AGE_SECONDS": "0",
                "PATH": f"{fakebin}:{os.environ['PATH']}",
            }
            env.pop("CHRONO_VAULT_ROOT", None)

            result = subprocess.run(
                ["bash", str(vault / "bin" / "outbox-watcher.sh"), "security"],
                env=env,
                capture_output=True,
                text=True,
                timeout=10,
                check=False,
            )
            output = result.stdout + result.stderr
            current = json.loads(registry.read_text(encoding="utf-8"))[task_id]
            queue_path = vault / "_state" / "chrono-queue.md"
            queue = queue_path.read_text(encoding="utf-8") if queue_path.exists() else ""
            self.assertEqual(result.returncode, 0, output)
            self.assertEqual(current["status"], "in-flight", output)
            self.assertTrue(packet.is_file(), output)
            self.assertTrue(response.is_file(), output)
            self.assertFalse((dept / "archive" / f"{task_id}.md").exists(), output)
            self.assertIn("warning: failed registry reconciliation", output)
            self.assertNotIn(f" | complete | security/{task_id} |", queue)
            self.assertNotIn("fallback queued chrono status entry", output)
            self.assertNotIn("✅ DONE", output)
        finally:
            shutil.rmtree(root, ignore_errors=True)

    def test_preexisting_response_is_replayed_before_fswatch_events(self):
        root = Path(tempfile.mkdtemp(prefix="wave2-startup-replay-"))
        try:
            vault, dept = self._vault(root)
            t = "TASK-2026-07-16-0245-startup-replay"
            entry = {"compatibility_namespace": "security", "specialist": "claude-spec",
                     "to_model": "claude", "source_namespace": "security",
                     "review_model": "none", "mandatory_review": "false",
                     "status": "in-flight"}
            (vault / "_state" / "active-tasks.json").write_text(json.dumps({t: entry}))
            packet = dept / "active" / f"{t}.md"
            packet.write_text(f"---\nid: {t}\n---\nbody\n", encoding="utf-8")
            resp = dept / "outbox" / f"{t}-response.md"
            resp.write_text(envelope({"id": f"{t}-response", "in_response_to": t,
                                      "from": "claude", "to": "chrono", "type": "RESULT",
                                      "status": "complete"}), encoding="utf-8")
            fakebin = root / "fakebin"
            fakebin.mkdir()
            fsw = fakebin / "fswatch"
            fsw.write_text("#!/bin/bash\nexit 0\n", encoding="utf-8")
            fsw.chmod(0o755)
            env = {**os.environ, "VAULT_ROOT": str(vault), "SQUAD_SESSION": "none",
                   "RESPONSE_MIN_AGE_SECONDS": "0",
                   "PATH": f"{fakebin}:{os.environ['PATH']}"}
            env.pop("CHRONO_VAULT_ROOT", None)

            r = subprocess.run(["bash", str(vault / "bin" / "outbox-watcher.sh"), "security"],
                               env=env, capture_output=True, text=True, timeout=60)
            out = r.stdout + r.stderr
            final = json.loads((vault / "_state" / "active-tasks.json").read_text())[t]
            self.assertEqual(r.returncode, 0, msg=out)
            self.assertEqual(final["status"], "complete", msg=out)
            self.assertFalse(packet.exists(), msg=out)
            self.assertTrue((dept / "archive" / f"{t}.md").exists(), msg=out)
            self.assertIn("shared reconciler handled registry entry", out)
        finally:
            shutil.rmtree(root, ignore_errors=True)

    def test_v2_atomic_response_reconciles_before_legacy_age_gate(self):
        root = Path(tempfile.mkdtemp(prefix="wave2-v2-immediate-"))
        try:
            vault, dept = self._vault(root)
            task_id = "TASK-2026-08-07-1006-watcher-immediate"
            attempt_id = "d-" + "6" * 32
            generation = 1
            board = vault / "_state" / "board-dispatch"
            board.mkdir()
            base = board / f"{task_id}.{attempt_id}"
            descriptor = Path(f"{base}.dispatch.json")
            descriptor.write_text(
                json.dumps(
                    {
                        "schema": "board-dispatch-process/v2",
                        "task_id": task_id,
                        "attempt_id": attempt_id,
                        "generation": generation,
                        "created_at": "2026-08-07T12:00:01Z",
                        "pid": 12345,
                        "pgid": 12345,
                        "process_start_token": "test:1",
                        "argv_sha256": "a" * 64,
                        "context_path": f"{base}.context.json",
                        "log_path": f"{base}.log",
                        "receipt_path": f"{base}.receipt.json",
                    }
                ),
                encoding="utf-8",
            )
            entry = {
                "compatibility_namespace": "security",
                "specialist": "claude-spec",
                "to_model": "claude",
                "source_namespace": "security",
                "review_model": "none",
                "mandatory_review": "false",
                "status": "in-flight",
                "delivery_state": "in-progress",
                "delivery_attempt_id": attempt_id,
                "delivery_generation": generation,
                "delivery_history": [
                    {
                        "event": "in-progress",
                        "transport": "board-supervisor",
                        "attempt_id": attempt_id,
                        "generation": generation,
                    }
                ],
            }
            (vault / "_state" / "active-tasks.json").write_text(
                json.dumps({task_id: entry}), encoding="utf-8"
            )
            packet = dept / "active" / f"{task_id}.md"
            packet.write_text(f"---\nid: {task_id}\n---\nbody\n", encoding="utf-8")
            response = dept / "outbox" / f"{task_id}-response.md"
            response.write_text(
                envelope(
                    {
                        "id": f"{task_id}-response",
                        "in_response_to": task_id,
                        "from": "claude",
                        "to": "chrono",
                        "type": "RESULT",
                        "status": "complete",
                        "delivery_attempt_id": attempt_id,
                        "delivery_generation": str(generation),
                    }
                ),
                encoding="utf-8",
            )
            fakebin = root / "fakebin"
            fakebin.mkdir()
            fswatch = fakebin / "fswatch"
            fswatch.write_text("#!/bin/bash\nexit 0\n", encoding="utf-8")
            fswatch.chmod(0o755)
            env = {
                **os.environ,
                "VAULT_ROOT": str(vault),
                "SQUAD_SESSION": "none",
                "SQUAD_TEST_ISOLATION": "1",
                "RESPONSE_MIN_AGE_SECONDS": "3600",
                "PATH": f"{fakebin}:{os.environ['PATH']}",
            }
            env.pop("CHRONO_VAULT_ROOT", None)

            result = subprocess.run(
                ["bash", str(vault / "bin" / "outbox-watcher.sh"), "security"],
                env=env,
                capture_output=True,
                text=True,
                timeout=10,
                check=False,
            )
            output = result.stdout + result.stderr
            final = json.loads(
                (vault / "_state" / "active-tasks.json").read_text(encoding="utf-8")
            )[task_id]
            self.assertEqual(result.returncode, 0, output)
            self.assertEqual(final["status"], "complete", output)
            self.assertTrue((dept / "archive" / f"{task_id}.md").is_file(), output)
            self.assertIn("shared reconciler handled registry entry", output)
        finally:
            shutil.rmtree(root, ignore_errors=True)

    def test_v2_stale_response_hold_never_falls_back_to_false_done(self):
        root = Path(tempfile.mkdtemp(prefix="wave2-v2-hold-"))
        try:
            vault, dept = self._vault(root)
            task_id = "TASK-2026-08-07-1007-watcher-v2-hold"
            attempt_id = "d-" + "7" * 32
            stale_attempt = "d-" + "1" * 32
            generation = 2
            board = vault / "_state" / "board-dispatch"
            board.mkdir()
            base = board / f"{task_id}.{attempt_id}"
            Path(f"{base}.dispatch.json").write_text(
                json.dumps(
                    {
                        "schema": "board-dispatch-process/v2",
                        "task_id": task_id,
                        "attempt_id": attempt_id,
                        "generation": generation,
                        "created_at": "2026-08-07T12:00:01Z",
                        "pid": 12345,
                        "pgid": 12345,
                        "process_start_token": "test:1",
                        "argv_sha256": "a" * 64,
                        "context_path": f"{base}.context.json",
                        "log_path": f"{base}.log",
                        "receipt_path": f"{base}.receipt.json",
                    }
                ),
                encoding="utf-8",
            )
            entry = {
                "compatibility_namespace": "security",
                "specialist": "claude-spec",
                "to_model": "claude",
                "source_namespace": "security",
                "review_model": "none",
                "mandatory_review": "false",
                "status": "in-flight",
                "delivery_state": "in-progress",
                "delivery_attempt_id": attempt_id,
                "delivery_generation": generation,
                "delivery_history": [
                    {
                        "event": "in-progress",
                        "transport": "board-supervisor",
                        "attempt_id": attempt_id,
                        "generation": generation,
                    }
                ],
            }
            registry = vault / "_state" / "active-tasks.json"
            registry.write_text(json.dumps({task_id: entry}), encoding="utf-8")
            packet = dept / "active" / f"{task_id}.md"
            packet.write_text(f"---\nid: {task_id}\n---\nbody\n", encoding="utf-8")
            response = dept / "outbox" / f"{task_id}-response.md"

            def write_response(response_attempt: str, response_generation: int) -> None:
                response.write_text(
                    envelope(
                        {
                            "id": f"{task_id}-response",
                            "in_response_to": task_id,
                            "from": "claude",
                            "to": "chrono",
                            "type": "RESULT",
                            "status": "complete",
                            "delivery_attempt_id": response_attempt,
                            "delivery_generation": str(response_generation),
                        }
                    ),
                    encoding="utf-8",
                )

            fakebin = root / "fakebin"
            fakebin.mkdir()
            fswatch = fakebin / "fswatch"
            fswatch.write_text("#!/bin/bash\nexit 0\n", encoding="utf-8")
            fswatch.chmod(0o755)
            env = {
                **os.environ,
                "VAULT_ROOT": str(vault),
                "SQUAD_SESSION": "none",
                "SQUAD_TEST_ISOLATION": "1",
                "RESPONSE_MIN_AGE_SECONDS": "0",
                "PATH": f"{fakebin}:{os.environ['PATH']}",
            }
            env.pop("CHRONO_VAULT_ROOT", None)

            write_response(stale_attempt, 1)
            for _ in range(2):
                held = subprocess.run(
                    ["bash", str(vault / "bin" / "outbox-watcher.sh"), "security"],
                    env=env,
                    capture_output=True,
                    text=True,
                    timeout=10,
                    check=False,
                )
                held_output = held.stdout + held.stderr
                current = json.loads(registry.read_text(encoding="utf-8"))[task_id]
                self.assertEqual(held.returncode, 0, held_output)
                self.assertEqual(current["status"], "in-flight", held_output)
                self.assertTrue(packet.is_file(), held_output)
                self.assertIn("authoritative V2 settlement hold", held_output)
                self.assertNotIn("fallback queued chrono status entry: complete", held_output)
                self.assertNotIn("✅ DONE", held_output)

            queue = (vault / "_state" / "chrono-queue.md").read_text(encoding="utf-8")
            self.assertNotIn(f" | complete | security/{task_id} |", queue)

            for review_state in ("review-required", "needs_review"):
                with self.subTest(review_state=review_state):
                    registry_payload = json.loads(registry.read_text(encoding="utf-8"))
                    registry_payload[task_id]["status"] = review_state
                    if review_state == "needs_review":
                        registry_payload[task_id]["mandatory_review"] = "true"
                        registry_payload[task_id]["review_model"] = "gpt-codex"
                    registry.write_text(json.dumps(registry_payload), encoding="utf-8")
                    held = subprocess.run(
                        ["bash", str(vault / "bin" / "outbox-watcher.sh"), "security"],
                        env=env,
                        capture_output=True,
                        text=True,
                        timeout=10,
                        check=False,
                    )
                    held_output = held.stdout + held.stderr
                    self.assertEqual(held.returncode, 0, held_output)
                    self.assertTrue(packet.is_file(), held_output)
                    self.assertIn("authoritative V2 settlement hold", held_output)
                    self.assertNotIn("fallback queued chrono status entry: complete", held_output)
                    self.assertNotIn("✅ DONE", held_output)

            registry_payload = json.loads(registry.read_text(encoding="utf-8"))
            registry_payload[task_id]["status"] = "in-flight"
            registry_payload[task_id]["mandatory_review"] = "false"
            registry_payload[task_id]["review_model"] = "none"
            registry.write_text(json.dumps(registry_payload), encoding="utf-8")
            write_response(attempt_id, generation)
            corrected = subprocess.run(
                ["bash", str(vault / "bin" / "outbox-watcher.sh"), "security"],
                env=env,
                capture_output=True,
                text=True,
                timeout=10,
                check=False,
            )
            corrected_output = corrected.stdout + corrected.stderr
            current = json.loads(registry.read_text(encoding="utf-8"))[task_id]
            self.assertEqual(corrected.returncode, 0, corrected_output)
            self.assertEqual(current["status"], "complete", corrected_output)
            self.assertTrue((dept / "archive" / f"{task_id}.md").is_file())
        finally:
            shutil.rmtree(root, ignore_errors=True)

    def test_gnu_stat_mtime_probe_never_uses_filesystem_report_as_epoch(self):
        root = Path(tempfile.mkdtemp(prefix="wave2-gnu-stat-"))
        try:
            vault, dept = self._vault(root)
            # A successful, unhandled V1 reconciliation keeps the legacy status
            # fallback. Stub it so the stale lock is consumed by the watcher.
            reconciler = vault / "bin" / "registry-reconciler.sh"
            reconciler.write_text("#!/bin/bash\necho 'successful V1 fallback'\nexit 0\n",
                                  encoding="utf-8")
            t = "TASK-2026-07-16-2010-gnustatprobe"
            entry = {"compatibility_namespace": "security", "specialist": "claude-spec",
                     "to_model": "claude", "source_namespace": "security",
                     "review_model": "none", "mandatory_review": "false",
                     "status": "in-flight"}
            (vault / "_state" / "active-tasks.json").write_text(json.dumps({t: entry}))
            (dept / "active" / f"{t}.md").write_text(
                f"---\nid: {t}\n---\nbody\n", encoding="utf-8")
            resp = dept / "outbox" / f"{t}-response.md"
            resp.write_text(envelope({"id": f"{t}-response", "in_response_to": t,
                                      "from": "claude", "to": "chrono", "type": "RESULT",
                                      "status": "compelted"}), encoding="utf-8")

            # Force append_chrono_queue through its stale-lock mtime probe too,
            # so both watcher call sites are covered by the GNU-stat simulation.
            (vault / "_state" / "chrono-queue.md.lockdir").mkdir()
            fakebin = root / "fakebin"
            fakebin.mkdir()
            fsw = fakebin / "fswatch"
            fsw.write_text("#!/bin/bash\nprintf '%s\\0' \"$FAKE_FSWATCH_EMIT\"\n",
                           encoding="utf-8")
            fsw.chmod(0o755)
            stat_log = root / "stat.log"
            stat = fakebin / "stat"
            stat.write_text(
                "#!/bin/bash\n"
                "printf '%s\\n' \"$*\" >> \"$STAT_LOG\"\n"
                "if [[ \"$1\" == '-c' && \"$2\" == '%Y' ]]; then\n"
                "    printf '1\\n'\n"
                "    exit 0\n"
                "fi\n"
                "if [[ \"$1\" == '-f' && \"$2\" == '%m' ]]; then\n"
                "    printf '  File: \\\"%s\\\"\\n' \"$3\"\n"
                "    exit 0\n"
                "fi\n"
                "exit 64\n",
                encoding="utf-8",
            )
            stat.chmod(0o755)
            env = {**os.environ, "VAULT_ROOT": str(vault), "SQUAD_SESSION": "none",
                   "RESPONSE_MIN_AGE_SECONDS": "0", "FAKE_FSWATCH_EMIT": str(resp),
                   "STAT_LOG": str(stat_log), "PATH": f"{fakebin}:{os.environ['PATH']}"}
            env.pop("CHRONO_VAULT_ROOT", None)

            r = subprocess.run(["bash", str(vault / "bin" / "outbox-watcher.sh"), "security"],
                               env=env, capture_output=True, text=True, timeout=10)
            out = r.stdout + r.stderr
            self.assertEqual(r.returncode, 0, msg=out)
            self.assertNotIn("File:", out)
            self.assertNotIn("unbound variable", out)
            self.assertIn(f"unknown | security/{t}",
                          (vault / "_state" / "chrono-queue.md").read_text(encoding="utf-8"))
            calls = stat_log.read_text(encoding="utf-8").splitlines()
            self.assertGreaterEqual(len(calls), 2, msg=calls)
            self.assertTrue(all(call.startswith("-c %Y ") for call in calls), msg=calls)
            self.assertFalse(any(call.startswith("-f %m ") for call in calls), msg=calls)

            source = OUTBOX_WATCHER.read_text(encoding="utf-8")
            self.assertEqual(source.count("stat -c %Y"), 4)
            # Match the SHAPE, not two literal argument spellings. This guard
            # used to assert the absence of exactly `"$file"` and `"$lockdir"`,
            # so when a third site spelled its argument `"${CHRONO_NOTIFY_LOCKDIR}"`
            # the BSD-first bug walked straight past a test written to catch it
            # and shipped: the 300s stale-lock breaker silently never fired.
            # GNU `stat -f` means --file-system and writes filesystem rows to
            # stdout, so BSD-first poisons the capture on Linux no matter how the
            # argument is written.
            flattened = re.sub(r"\\\s*\n\s*", " ", source)
            bsd_first = re.findall(r"stat +-f +%\w+[^|\n]*\|\| *stat +-c", flattened)
            self.assertEqual(
                bsd_first, [],
                msg=f"BSD-first stat fallback(s) found in {OUTBOX_WATCHER}: {bsd_first}",
            )
        finally:
            shutil.rmtree(root, ignore_errors=True)


class WatcherSupervisorWiring(unittest.TestCase):
    def test_launch_restarts_one_consolidated_outbox_watcher(self):
        """One supervised outbox watcher in "all" mode, not one per namespace.

        This pinned the per-namespace spawn until 2026-08-09. outbox-watcher.sh
        gained an "all" mode that derives the namespace per event from the path,
        measured at four simultaneous writes -> four detections in 31-48 ms, and
        launch-squad.sh now starts exactly one supervised watcher. The old shape
        is asserted absent so a revert cannot pass silently: nothing reaped the
        per-namespace fleet across restarts, which is how six intended watchers
        became 43.
        """
        lines = (REPO / "bin" / "launch-squad.sh").read_text(
            encoding="utf-8"
        ).splitlines()
        matches = [
            index for index, line in enumerate(lines)
            if "watcher supervisor restart: kind=outbox" in line
        ]
        self.assertEqual(len(matches), 1, "expected exactly one outbox supervisor")
        command = lines[matches[0]]
        arguments = lines[matches[0] + 1]
        self.assertIn('while true; do bash "$1" all', command)
        self.assertIn("namespace=all rc=$rc", command)
        self.assertIn("sleep 2; done", command)
        self.assertIn('"watcher-supervisor:outbox:all"', arguments)
        self.assertIn('"${VAULT_ROOT}/bin/outbox-watcher.sh"', arguments)
        self.assertTrue(arguments.rstrip().endswith("&"), arguments)
        self.assertFalse(any("watcher-supervisor:inbox:" in line for line in lines))
        # The retired per-namespace shape must not come back.
        self.assertFalse(
            any('"watcher-supervisor:outbox:${namespace}"' in line for line in lines)
        )


if __name__ == "__main__":
    unittest.main()
