#!/usr/bin/env python3
"""CC-04 regression coverage for task-frontmatter -> Python boundaries.

The real dispatcher runs only against an isolated ``VAULT_ROOT``.  Its board
supervisor is deliberately absent, so every fixture stops after active-registry
construction and no model CLI can launch.

Select ``SendTaskShellSourceTests`` for the static heredoc gate, or pass
``--shellcheck`` for CI's warning gate. Both enumerate the same source hints
without executing any dispatch code.
"""

from __future__ import annotations

import ast
import json
import os
from pathlib import Path
import re
import shlex
import shutil
# Fixed local test executable; no attacker-selected command or shell.
import subprocess  # nosec B404
import sys
import tempfile
import unittest


REPO = Path(__file__).resolve().parents[3]
SEND_TASK = REPO / "bin" / "send-task.sh"
LINKED_SUBTREES = ("shared", "model-lanes")
MAILBOXES = ("inbox", "active", "outbox", "archive")


def dispatch_shell_sources(repo: Path = REPO) -> tuple[Path, ...]:
    """Follow the dispatcher's existing ShellCheck source hints, transitively.

    Hints resolve relative to the including script. Standalone source
    statements must carry a hint; missing or
    out-of-tree hinted dependencies fail instead of shrinking the scan. Follow
    every hint, including ones attached to conditional source statements.
    """
    repo = repo.resolve()
    pending = [repo / "bin" / "send-task.sh"]
    seen: set[Path] = set()
    while pending:
        script = pending.pop().resolve()
        if not script.is_relative_to(repo) or not script.is_file():
            raise ValueError(f"dispatch source must be an existing repo file: {script}")
        if script in seen:
            continue
        seen.add(script)
        source_hint = None
        for number, line in enumerate(script.read_text(encoding="utf-8").splitlines(), 1):
            stripped = line.strip()
            if stripped.startswith("# shellcheck "):
                for directive in shlex.split(stripped.removeprefix("# shellcheck ")):
                    if directive.startswith("source="):
                        source_hint = directive.removeprefix("source=")
                        pending.append(script.parent / source_hint)
                continue
            if not stripped or stripped.startswith("#"):
                continue
            if re.match(r"(?:source|\.)\s+", stripped):
                if not source_hint:
                    raise ValueError(
                        f"{script.relative_to(repo)}:{number}: "
                        "source statement needs a repo-local ShellCheck source= hint"
                    )
            source_hint = None
    return tuple(sorted(seen))


def packet_bytes(fields: dict[str, str], body: str = "CC-04 fixture") -> bytes:
    rows = "\n".join(f"{key}: {value}" for key, value in fields.items())
    return f"---\n{rows}\n---\n\n{body}\n".encode()


class SendTaskFrontmatterInjectionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp(prefix="cc04-sendtask-"))
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)
        self.vault = self.root / "vault"
        self.vault.mkdir()
        for name in LINKED_SUBTREES:
            (self.vault / name).symlink_to(REPO / name)
        scripts = self.vault / "scripts"
        scripts.mkdir()
        for entry in (REPO / "scripts").iterdir():
            if entry.name != "python":
                (scripts / entry.name).symlink_to(entry, target_is_directory=entry.is_dir())
        python_dir = scripts / "python"
        python_dir.mkdir()
        for entry in (REPO / "scripts" / "python").iterdir():
            if entry.name != "host_admission.py":
                (python_dir / entry.name).symlink_to(entry, target_is_directory=entry.is_dir())
        (python_dir / "host_admission.py").write_text(
            "import json, sys\n"
            "args = sys.argv[1:]\n"
            "vector = args[args.index('--vector-sha256') + 1]\n"
            "print(json.dumps({'admitted': True, 'action': 'admit', "
            "'candidate_vector_sha256': vector}))\n",
            encoding="utf-8",
        )

        # Link every dispatcher helper except the board supervisor.  The missing
        # executable is a deterministic post-registration stop: the vulnerable
        # registry builder runs, but no child process or model CLI can launch.
        (self.vault / "bin").mkdir()
        for entry in (REPO / "bin").iterdir():
            if entry.name != "board-supervisor.sh":
                (self.vault / "bin" / entry.name).symlink_to(entry)

        state = self.vault / "_state"
        state.mkdir()
        # An existing registry makes non-empty scopes traverse the conflict
        # checker before they reach active-registry construction.
        (state / "active-tasks.json").write_text("{}\n", encoding="utf-8")
        for mailbox in MAILBOXES:
            (self.vault / "departments" / "coding" / mailbox).mkdir(parents=True)

    def fields(self, **overrides: str) -> dict[str, str]:
        # Ordinary dispatches require run_id to derive the verification contract.
        fields = {
            "id": "TASK-2026-07-27-0400-cc04fixture",
            "to_model": "claude",
            "specialist": "light",
            "model_override_reason": "exercise the Claude admission path",
            "source_namespace": "shared",
            "compatibility_namespace": "coding",
            "run_id": "CC04-FRONTMATTER-INJECTION",
            "parallel_safe": "true",
            "direct_lane_work_allowed": "false",
            "reviews": "none",
            "write_scope": "[_state/cc04/out.md]",
            "return_artifact": "_state/cc04/out.md",
        }
        fields.update(overrides)
        return fields

    def dispatch(self, content: bytes) -> subprocess.CompletedProcess[str]:
        task = self.root / "task.md"
        task.write_bytes(content)
        # Fixed argv to the local dispatcher; shell execution is disabled.
        return subprocess.run(  # nosec B603
            [str(SEND_TASK), str(task)],
            env={
                **os.environ,
                "VAULT_ROOT": str(self.vault),
                "SKIP_NUDGE": "1",
                "UV_CACHE_DIR": str(self.root / "uv-cache"),
                # self.vault is a plain directory, not a git checkout, so
                # send-task.sh cannot derive a branch and now refuses to guess
                # one -- correct for a real checkout in detached HEAD, but
                # irrelevant to what this fixture exercises. Supply it
                # explicitly rather than weakening the production guard.
                "SQUAD_BASE_BRANCH": "v2",
            },
            capture_output=True,
            text=True,
            timeout=180,
        )

    def output(self, completed: subprocess.CompletedProcess[str]) -> str:
        return completed.stdout + completed.stderr

    def registry_entry(self, task_id: str) -> dict:
        registry = json.loads(
            (self.vault / "_state" / "active-tasks.json").read_text(encoding="utf-8")
        )
        self.assertIn(task_id, registry)
        return registry[task_id]

    def test_old_closing_triple_quote_scope_payload_is_rejected_as_data(self) -> None:
        marker = self.root / "scope-code-executed"
        payload = (
            '[]"""; __import__("pathlib").Path("'
            f"{marker}"
            '").write_text("owned"); scope_raw = """[`ticks`$()]'
        )

        # This is not merely suspicious text: splicing it into the old
        # ``scope_raw = triple-quoted packet value`` statement produces a real
        # top-level __import__ call in the Python AST.
        old_source = f'scope_raw = """{payload}"""\n'
        old_tree = ast.parse(old_source)
        self.assertTrue(
            any(
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Name)
                and node.func.id == "__import__"
                for node in ast.walk(old_tree)
            ),
            msg=old_source,
        )

        completed = self.dispatch(packet_bytes(self.fields(write_scope=payload)))
        output = self.output(completed)
        self.assertNotEqual(completed.returncode, 0, msg=output)
        self.assertIn("invalid write_scope", output)
        self.assertFalse(marker.exists(), msg=output)

    def assert_spaces_refused(self, completed, shown: str, entry: str, before: list) -> None:
        output = self.output(completed)
        self.assertNotEqual(completed.returncode, 0, msg=output)
        self.assertEqual(
            completed.stderr.splitlines()[-1],
            f'ERROR: {shown}: put a comma between paths, like "src/a.ts, docs/". '
            f'This entry holds a space: "{entry}". '
            "A file with a space in its name: give its folder.",
        )
        self.assertEqual(before, self.vault_files())

    def vault_files(self) -> list:
        return sorted(str(path) for path in self.vault.rglob("*"))

    def test_a_ready_packet_with_spaces_between_paths_is_refused(self) -> None:
        before = self.vault_files()
        for raw, entry in (("[_state/cc04/out.md, a.ts b.ts c/]", "a.ts b.ts c/"),
                           ('["_state/cc04/out.md", "a.ts b.ts"]', "a.ts b.ts")):
            with self.subTest(raw=raw):
                self.assert_spaces_refused(
                    self.dispatch(packet_bytes(self.fields(write_scope=raw))), "WRITE_SCOPE", entry, before)
        self.assert_spaces_refused(
            self.dispatch(packet_bytes(self.fields(authorized_delete_paths="[old.ts older.ts]"))),
            "AUTHORIZED_DELETE_PATHS", "old.ts older.ts", before)

    def test_the_send_command_with_spaces_between_paths_is_refused(self) -> None:
        body = self.root / "brief.md"
        body.write_text("Change three files.\n", encoding="utf-8")
        before = self.vault_files()
        for name in ("WRITE_SCOPE", "AUTHORIZED_DELETE_PATHS"):
            for dry_run in ([], ["--dry-run"]):
                with self.subTest(name=name, dry_run=dry_run):
                    completed = subprocess.run(  # nosec B603
                        [str(REPO / "scripts/send-task.sh"), "coding", str(body), "light", "gemini", *dry_run],
                        env={**os.environ, "VAULT_ROOT": str(self.vault), "SQUAD_BASE_BRANCH": "v2",
                             "REVIEWS": "none", "SPEED": "normal", name: "a.ts b.ts c/"},
                        capture_output=True, text=True, timeout=60)
                    self.assert_spaces_refused(completed, name, "a.ts b.ts c/", before)

    def test_other_frontmatter_metacharacters_remain_registry_data(self) -> None:
        marker = self.root / "metadata-code-executed"
        payload = (
            'true", "injected": __import__("pathlib").Path("'
            f"{marker}"
            '").write_text("owned"), "tail": "`ticks`$()'
        )
        old_source = f'entry = {{"parallel_safe": "{payload}"}}\n'
        old_tree = ast.parse(old_source)
        self.assertTrue(
            any(
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Name)
                and node.func.id == "__import__"
                for node in ast.walk(old_tree)
            ),
            msg=old_source,
        )

        fields = self.fields(parallel_safe=payload)
        completed = self.dispatch(packet_bytes(fields))
        output = self.output(completed)
        self.assertNotEqual(completed.returncode, 0, msg=output)
        self.assertIn("write_scope: no conflicts", output)
        self.assertIn("missing board supervisor", output)
        self.assertFalse(marker.exists(), msg=output)
        entry = self.registry_entry(fields["id"])
        self.assertEqual(entry["parallel_safe"], payload)

    def test_multiline_frontmatter_values_are_rejected_before_use(self) -> None:
        marker = self.root / "newline-code-executed"
        multiline_scope = (
            "[_state/cc04/,\n"
            f'  __import__("pathlib").Path("{marker}").write_text("owned")]'
        )
        completed = self.dispatch(
            packet_bytes(self.fields(write_scope=multiline_scope))
        )
        output = self.output(completed)
        self.assertNotEqual(completed.returncode, 0, msg=output)
        self.assertIn("must be one top-level key/value pair", output)
        self.assertFalse(marker.exists(), msg=output)

    def test_nul_bytes_in_scope_or_other_fields_are_rejected_from_raw_bytes(self) -> None:
        for field_name in ("write_scope", "parallel_safe"):
            with self.subTest(field=field_name):
                marker = self.root / f"nul-{field_name}-code-executed"
                fields = self.fields()
                fields[field_name] = (
                    f'prefix\0__import__("pathlib").Path("{marker}")'
                    '.write_text("owned")'
                )
                completed = self.dispatch(packet_bytes(fields))
                output = self.output(completed)
                self.assertNotEqual(completed.returncode, 0, msg=output)
                self.assertIn("contains a NUL byte", output)
                self.assertFalse(marker.exists(), msg=output)

    def test_memory_aperture_contract_rejects_before_registration(self) -> None:
        cases = (
            ({"memory_aperture": "wide-open"}, "invalid memory_aperture"),
            ({"memory_aperture": "focused"}, "focused memory requires"),
            (
                {"memory_aperture": "cold", "memory_focus": "campaign-a"},
                "memory_focus is valid only",
            ),
        )
        for index, (overrides, expected) in enumerate(cases):
            with self.subTest(overrides=overrides):
                task_id = f"TASK-2026-07-27-041{index}-memoryfixture"
                completed = self.dispatch(
                    packet_bytes(self.fields(id=task_id, **overrides))
                )
                output = self.output(completed)
                self.assertNotEqual(completed.returncode, 0, msg=output)
                self.assertIn(expected, output)
                registry = json.loads(
                    (self.vault / "_state" / "active-tasks.json").read_text(
                        encoding="utf-8"
                    )
                )
                self.assertNotIn(task_id, registry)


class SendTaskShellSourceTests(unittest.TestCase):
    """Static gate: no dispatcher, registry, or model process is started."""

    def test_every_python_heredoc_is_literal_and_packet_is_snapshotted_once(self) -> None:
        snapshots = 0
        body_count = 0
        for script in dispatch_shell_sources():
            label = str(script.relative_to(REPO))
            source = script.read_text(encoding="utf-8")
            with self.subTest(script=label):
                self.assertNotRegex(source, r"python3?[^\n]*<<PY[A-Z_]*", msg=label)
                self.assertNotIn('scope_raw = """${WRITE_SCOPE_RAW}"""', source, msg=label)
                snapshots += source.count('parse_task_frontmatter "$TASK_FILE"')
                self.assertNotRegex(
                    source,
                    r'frontmatter_(?:field|has_field) "\$TASK_FILE"',
                    msg=label,
                )

                python_bodies = re.findall(
                    r"<<'PYEOF'\n(.*?)\nPYEOF",
                    source,
                    flags=re.DOTALL,
                )
                body_count += len(python_bodies)
                for body in python_bodies:
                    self.assertNotRegex(body, r"\$\{[A-Z_][A-Z0-9_]*\}", msg=label)
                    self.assertNotIn("$(", body, msg=label)
        self.assertEqual(snapshots, 1)
        self.assertGreaterEqual(body_count, 10)


if __name__ == "__main__":
    if sys.argv[1:] == ["--shellcheck"]:
        raise SystemExit(subprocess.run(
            ["shellcheck", "--severity=warning", *map(str, dispatch_shell_sources())],
            cwd=REPO,
            check=False,
            timeout=30,
        ).returncode)
    unittest.main()
