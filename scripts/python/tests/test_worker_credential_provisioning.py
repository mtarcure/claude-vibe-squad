from __future__ import annotations

import errno
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
from types import MappingProxyType, SimpleNamespace
from typing import Any
import unittest
from unittest import mock


ROOT = Path(__file__).resolve().parents[3]
SUPERVISOR = ROOT / "bin" / "board-supervisor.sh"
RESEARCH_ARSENAL = ROOT / "plugins" / "chrono-research-arsenal" / "mcp_server.py"
CAPABILITY_SOURCE = ROOT / "model-lanes" / "specialist-lane-capabilities.v1.json"
GROK_AUTH_MESSAGES = (
    "You are not authenticated", "Token expired", "Your session has expired",
    "Authentication rejected by server", "Not logged in. Run `grok login`.",
    "Auth recovery exhausted; re-authentication required. Run `grok login` to sign in.",
    "authentication required",
)
sys.path.insert(0, str(ROOT / "scripts" / "python"))

from lane_capability_enforcement import (  # noqa: E402
    RESEARCH_API_KEY_NAMES,
    load_tool_classes,
    partition_absent_mcps,
)
import worktree_isolation as wti  # noqa: E402


def balanced_call(source: str, marker: str) -> str:
    """Return one complete call expression starting at ``marker``.

    The supervisor is a bash file with an embedded Python program, so it cannot
    be parsed whole. Slicing a call by paren balance lets a test EXECUTE the
    real expression instead of asserting on its text, which is the difference
    between pinning behavior and pinning a string.
    """

    start = source.index(marker)
    depth = 0
    for offset in range(source.index("(", start), len(source)):
        character = source[offset]
        if character == "(":
            depth += 1
        elif character == ")":
            depth -= 1
            if depth == 0:
                return source[start : offset + 1]
    raise AssertionError(f"unbalanced call for marker {marker!r}")


# Hermetic: no system/global config, no credential helper, no terminal prompt.
# One home for these four settings — a second copy is how one fixture quietly
# starts reading the operator's real ~/.gitconfig.
FIXTURE_GIT_ENV = MappingProxyType(
    {
        "LC_ALL": "C",
        "PATH": "/usr/bin:/bin:/usr/sbin:/sbin",
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": "/dev/null",
        "GIT_TERMINAL_PROMPT": "0",
    }
)


def run_git(
    case: unittest.TestCase,
    *args: str,
    cwd: Path,
    check: bool = True,
) -> subprocess.CompletedProcess[str]:
    """Run one git command against a throwaway fixture repository."""

    completed = subprocess.run(
        ["/usr/bin/git", *args],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
        env=dict(FIXTURE_GIT_ENV),
    )
    if check and completed.returncode != 0:
        case.fail(
            f"git {args!r} failed with {completed.returncode}: "
            f"{completed.stderr.strip()}"
        )
    return completed


def make_fixture_repo(case: unittest.TestCase, root: Path) -> Path:
    """Initialise a committed one-file repository on branch ``v2``."""

    repo = root / "repo"
    repo.mkdir()
    run_git(case, "init", "-q", "-b", "v2", cwd=repo)
    run_git(case, "config", "user.email", "test@example.com", cwd=repo)
    run_git(case, "config", "user.name", "Test", cwd=repo)
    (repo / "README.md").write_text("fixture\n", encoding="utf-8")
    run_git(case, "add", "README.md", cwd=repo)
    run_git(case, "commit", "-q", "-m", "fixture", cwd=repo)
    return repo


def add_linked_worktree(case: unittest.TestCase, repo: Path, root: Path) -> Path:
    """Register a linked worktree that predates any WorktreePool instance."""

    run_git(
        case,
        "worktree",
        "add",
        "-q",
        "-b",
        f"worktree/existing/{root.name}",
        str(root),
        "v2",
        cwd=repo,
    )
    return root


def credential_status(
    case: unittest.TestCase, worktree_root: Path
) -> subprocess.CompletedProcess[str]:
    return run_git(
        case,
        "status",
        "--porcelain",
        "--untracked-files=normal",
        "--",
        ".role-capabilities",
        cwd=worktree_root,
    )


def check_ignore(
    case: unittest.TestCase, worktree_root: Path
) -> subprocess.CompletedProcess[str]:
    return run_git(
        case,
        "check-ignore",
        "-v",
        "--",
        ".role-capabilities",
        cwd=worktree_root,
        check=False,
    )


def plant_credential_config(worktree_root: Path) -> Path:
    config = worktree_root / ".role-capabilities" / "kimi-mcp.json"
    config.parent.mkdir()
    config.write_text("synthetic config\n", encoding="utf-8")
    return config


def strip_exclusion_rule(repo: Path) -> None:
    """Remove the containment rule from the common exclude, leaving the rest."""

    exclude_path = repo / ".git" / "info" / "exclude"
    try:
        original = exclude_path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return
    retained = [
        line for line in original.splitlines() if line != "/.role-capabilities/"
    ]
    exclude_path.write_text(
        ("\n".join(retained) + "\n") if retained else "", encoding="utf-8"
    )


class WorkerCredentialProvisioningTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.supervisor_source = SUPERVISOR.read_text(encoding="utf-8")
        cls.research_arsenal_source = RESEARCH_ARSENAL.read_text(encoding="utf-8")

    def _credential_functions(self):
        start = self.supervisor_source.index("MANAGED_CREDENTIAL_NAMES = (")
        end = self.supervisor_source.index("\n\ntrusted_environment =", start)
        namespace = {
            "MappingProxyType": MappingProxyType,
            "load_solodit_api_key": mock.Mock(return_value="synthetic-solodit"),
            "load_grok_api_key": mock.Mock(return_value="synthetic-xai"),
            "load_github_mcp_token": mock.Mock(return_value="synthetic-github"),
        }
        exec(compile(self.supervisor_source[start:end], "board-supervisor.sh", "exec"), namespace)
        return namespace

    def _scrubbed_environment(self, worker_lane, ambient):
        start = self.supervisor_source.index("def trusted_worker_environment(")
        end = self.supervisor_source.index("\n\n", self.supervisor_source.index("    return environment", start))
        namespace = {
            "os": os,
            "Path": Path,
            "attempt_id": None,
            "_validated_trusted_host_path": lambda: "/usr/bin:/bin",
        }
        exec(compile(self.supervisor_source[start:end], "board-supervisor.sh", "exec"), namespace)
        with mock.patch.dict(os.environ, ambient, clear=True):
            return namespace["trusted_worker_environment"](worker_lane)

    def _grok_functions(self):
        start = self.supervisor_source.index("def require_grok_subscription_login(")
        end = self.supervisor_source.index("\n\ndef load_github_mcp_token", start)
        def deny(reason):
            raise RuntimeError(reason)

        namespace = {"subprocess": subprocess, "json": json, "deny": deny}
        exec(compile(self.supervisor_source[start:end], "board-supervisor.sh", "exec"), namespace)
        return namespace

    def test_grok_admission_removes_key_and_does_not_infer_sign_in(self) -> None:
        namespace = self._grok_functions()
        probe = namespace["require_grok_subscription_login"]
        ambient = {"HOME": "/synthetic/home", "XAI_API_KEY": "synthetic-never-log"}
        signed_in = "You are logged in with fixture@example.test\n\nAvailable models:\n"
        with mock.patch.object(subprocess, "run") as run:
            run.return_value = SimpleNamespace(returncode=0, stdout=signed_in, stderr="")
            probe("/fixture/grok", ambient, Path("/fixture/cwd"))
            self.assertEqual(run.call_args.args[0], ("/fixture/grok", "models"))
            self.assertEqual(run.call_args.kwargs["env"], {"HOME": "/synthetic/home"})
            self.assertEqual(run.call_args.kwargs["cwd"], "/fixture/cwd")
            self.assertEqual(run.call_args.kwargs["timeout"], 10)
            self.assertIn("XAI_API_KEY", ambient)
            for output in (signed_in,
                "You are not authenticated.\nAvailable models:\n  grok-4.6",
                "Session expired, re-authentication required",
                "You are logged in with ",
                "", "Available models:\n  grok-4.6", "unknown vendor banner",
            ):
                with self.subTest(output=output):
                    run.return_value = SimpleNamespace(returncode=0, stdout=output, stderr="")
                    probe("/fixture/grok", ambient, "/fixture/cwd")
            for output in (
                "You are using XAI_API_KEY.",
                "You are authenticated via deployment key.",
                signed_in + "Model 'custom' is using its own API key.",
                "API KEY mode", "Deployment Key enabled",
            ):
                for stream in ("stdout", "stderr"):
                    with self.subTest(output=output, stream=stream):
                        run.return_value = SimpleNamespace(returncode=0, stdout="", stderr="")
                        setattr(run.return_value, stream, output)
                        with self.assertRaisesRegex(RuntimeError, "grok login.*fallback is disabled") as caught:
                            probe("/fixture/grok", ambient, "/fixture/cwd")
                        self.assertNotIn("fixture@example.test", str(caught.exception))
                        self.assertNotIn("synthetic-never-log", str(caught.exception))
            run.return_value = SimpleNamespace(returncode=1, stdout=signed_in, stderr="")
            with self.assertRaisesRegex(RuntimeError, "grok login"):
                probe("/fixture/grok", ambient, "/fixture/cwd")
            for error in (OSError("fixture failure"), subprocess.TimeoutExpired("grok", 10)):
                run.side_effect = error
                with self.assertRaisesRegex(RuntimeError, "failed or timed out.*grok login"):
                    probe("/fixture/grok", ambient, "/fixture/cwd")

    def test_grok_auth_variables_never_pass_worker_allowlist(self) -> None:
        auth_names = ("GROK_AUTH", "GROK_AUTH_PATH", "GROK_HOME",
                      "GROK_DEPLOYMENT_KEY", "GROK_ALPHA_TEST_KEY", "XAI_API_KEY")
        ambient = {"HOME": "/synthetic/home", **{name: "synthetic-auth" for name in auth_names}}
        for lane in ("grok", "claude", "codex", "gemini"):
            with self.subTest(lane=lane):
                environment = self._scrubbed_environment(lane, ambient)
                self.assertEqual(environment["HOME"], ambient["HOME"])
                self.assertFalse(set(auth_names).intersection(environment))

    def test_grok_first_request_auth_errors_block_with_private_receipt(self) -> None:
        import textwrap
        functions = self._grok_functions()
        start = self.supervisor_source.index('    if execution_kind == "lane" and lane == "grok":\n        stdout, stderr, auth_failed')
        end = self.supervisor_source.index("    # If the launcher already streamed", start)
        branch = textwrap.dedent(self.supervisor_source[start:end])
        reason = "Grok sign-in needed: run `grok login` on the host"
        for message in GROK_AUTH_MESSAGES:
            for stream in ("stdout", "stderr"):
                for returncode in (0, 1):
                    for diagnostic in (message, "Error: " + message,
                                       json.dumps({"type": "error", "message": message})):
                        with self.subTest(message=message, stream=stream, returncode=returncode,
                                          diagnostic=diagnostic):
                            output = {"stdout": "", "stderr": ""}
                            output[stream] = diagnostic + "\nfixture@example.test\n"
                            completed = subprocess.CompletedProcess(("grok",), returncode, **output)
                            transcript = mock.Mock()
                            block = mock.Mock(side_effect=RuntimeError("blocked"))
                            quarantine = {"response_status": "needs_review"}
                            recover = mock.Mock(return_value=quarantine)
                            namespace = {**functions, "execution_kind": "lane", "lane": "grok",
                                         "completed": completed, "write_board_transcript": transcript,
                                         "block_after_provision": block,
                                         "recover_validated_outputs_for_transport_failure": recover}
                            with self.assertRaisesRegex(RuntimeError, "blocked"):
                                exec(compile(branch, "board-supervisor.sh", "exec"), namespace)
                            self.assertEqual(block.call_args.args, (reason,))
                            self.assertEqual(block.call_args.kwargs["returncode"], returncode)
                            self.assertEqual(block.call_args.kwargs["cli_stdout"], "")
                            self.assertEqual(block.call_args.kwargs["cli_stderr"], reason + "\n")
                            self.assertEqual(block.call_args.kwargs["controller_quarantine"], quarantine)
                            recover.assert_called_once_with()
                            transcript.assert_called_once_with("", reason + "\n")
        # Positive success control: an ordinary answer remains successful, and
        # the same text on another lane never takes this Grok-only branch.
        answer = json.dumps({"type": "assistant", "message": {
            "role": "assistant", "content": [{"type": "text", "text": "ok"}]}}) + "\n"
        for lane, stdout in (("grok", answer), ("codex", "Token expired")):
            block = mock.Mock()
            completed = subprocess.CompletedProcess((lane,), 0, stdout, "")
            namespace = {**functions, "execution_kind": "lane", "lane": lane,
                         "completed": completed, "write_board_transcript": mock.Mock(),
                         "block_after_provision": block}
            exec(compile(branch, "board-supervisor.sh", "exec"), namespace)
            block.assert_not_called()
            self.assertEqual(namespace["completed"].stdout, stdout)

    def test_grok_request_diagnostics_omit_account_banners(self) -> None:
        scrub = self._grok_functions()["grok_cli_diagnostics"]
        answer = json.dumps({"type": "result", "is_error": False, "result": "ok"}) + "\n"
        for banner in ("You are logged in with ", "Signed in as ", "signed in as ",
                       "Logged out (was signed in as "):
            with self.subTest(banner=banner):
                stdout, stderr, failed = scrub(
                    banner + "fixture@example.test\n" + answer,
                    banner + "fixture-account-id\n",
                )
                self.assertFalse(failed)
                self.assertEqual(stdout, "[Grok account banner omitted]\n" + answer)
                self.assertEqual(stderr, "[Grok account banner omitted]\n")

    def test_grok_quoted_auth_messages_preserve_real_failure_and_recovery(self) -> None:
        import textwrap
        functions = self._grok_functions()
        start = self.supervisor_source.index('    if execution_kind == "lane" and lane == "grok":\n        stdout, stderr, auth_failed')
        end = self.supervisor_source.index('    # A truncated agy turn exits ZERO.', start)
        branch = textwrap.dedent(self.supervisor_source[start:end])
        init = {"type": "system", "subtype": "init", "session_id": "fixture-session",
                "tools": [], "model": "grok-fixture", "apiKeySource": "user"}
        events = (
            {"type": "assistant", "message": {"role": "assistant", "content": [
                {"type": "text", "text": "The supervisor matches 'token expired'"}]}},
            {"type": "user", "message": {"role": "user", "content": [
                {"type": "tool_result", "tool_use_id": "fixture-tool", "is_error": True,
                 "content": "markers = ('you are not authenticated',)"}]}},
            {"type": "result", "is_error": True,
             "result": "The supervisor matches 'token expired'"},
        )
        for event in events:
            stdout = "\n".join(json.dumps(item) for item in (init, event)) + "\n"
            for returncode in (0, 1):
                for stderr in ("panic: index out of bounds\n", "Error: rate limited (429)\n"):
                    with self.subTest(event=event["type"], returncode=returncode, stderr=stderr):
                        transcript = mock.Mock()
                        block = mock.Mock(side_effect=RuntimeError("blocked"))
                        quarantine = {"response_status": "needs_review"}
                        recover = mock.Mock(return_value=quarantine)
                        namespace = {**functions, "execution_kind": "lane", "lane": "grok",
                                     "completed": subprocess.CompletedProcess(("grok",), returncode, stdout, stderr),
                                     "write_board_transcript": transcript, "block_after_provision": block,
                                     "_board_stdout_streamed": [False],
                                     "recover_validated_outputs_for_transport_failure": recover}
                        if returncode:
                            with self.assertRaisesRegex(RuntimeError, "blocked"):
                                exec(compile(branch, "board-supervisor.sh", "exec"), namespace)
                            self.assertEqual(block.call_args.args, ("fresh lane CLI returned nonzero",))
                            self.assertEqual(block.call_args.kwargs, {
                                "failure_class": "cli_nonzero", "returncode": returncode,
                                "cli_stdout": stdout, "cli_stderr": stderr,
                                "controller_quarantine": quarantine})
                            recover.assert_called_once_with()
                        else:
                            exec(compile(branch, "board-supervisor.sh", "exec"), namespace)
                            block.assert_not_called()
                            recover.assert_not_called()
                        transcript.assert_called_once_with(stdout, stderr)

    def test_grok_auth_markers_require_a_diagnostic_message_prefix(self) -> None:
        scrub = self._grok_functions()["grok_cli_diagnostics"]
        for message in GROK_AUTH_MESSAGES:
            diagnostics = (
                "The source quotes " + message,
                json.dumps({"type": "error", "message": "panic while quoting " + message}),
                json.dumps({"type": "error", "message": "rate limited (429)", "detail": message}),
                json.dumps({"type": "error", "message": {"text": message}}),
                json.dumps({"type": "system", "subtype": "init", "message": message}),
                json.dumps({"type": "assistant", "message": {"role": "assistant", "content": [
                    {"type": "text", "text": message}]}}),
                json.dumps({"type": "user", "message": {"role": "user", "content": [
                    {"type": "tool_result", "tool_use_id": "fixture-tool", "content": message,
                     "is_error": True}]}}),
                json.dumps({"type": "result", "is_error": True, "result": message}),
                json.dumps([message]), json.dumps(message),
            )
            for diagnostic in diagnostics:
                with self.subTest(message=message, diagnostic=diagnostic):
                    self.assertEqual(scrub(diagnostic, "", request_failed=True), (diagnostic, "", False))
            # Positive control: an actual diagnostic starts with the marker.
            self.assertTrue(scrub("", "Error: " + message, request_failed=True)[2])
            self.assertTrue(scrub(json.dumps({"type": "error", "error": message}), "")[2])

    def test_grok_timeout_with_auth_rejection_uses_sign_in_reason(self) -> None:
        import textwrap
        start = self.supervisor_source.index('        timeout_stdout = _cli_text(')
        end = self.supervisor_source.index('        if _board_stdout_streamed[0]:', start)
        block = mock.Mock(side_effect=RuntimeError("blocked"))
        transcript = mock.Mock()
        recover = mock.Mock(return_value=None)
        namespace = {**self._grok_functions(), "execution_kind": "lane", "lane": "grok",
                     "exc": subprocess.TimeoutExpired("grok", 1,
                         output="Token expired\nfixture@example.test\n", stderr="fixture-account-id"),
                     "_cli_text": lambda value: value or "", "block_after_provision": block,
                     "write_board_transcript": transcript,
                     "recover_validated_outputs_for_transport_failure": recover}
        with self.assertRaisesRegex(RuntimeError, "blocked"):
            exec(compile(textwrap.dedent(self.supervisor_source[start:end]), "board-supervisor.sh", "exec"), namespace)
        self.assertEqual(block.call_args.args, ("Grok sign-in needed: run `grok login` on the host",))
        self.assertNotIn("fixture", str(block.call_args))
        recover.assert_called_once_with()
        transcript.assert_called_once_with("", "Grok sign-in needed: run `grok login` on the host\n")
        self.assertIsNone(block.call_args.kwargs["controller_quarantine"])

    def test_key_free_probe_and_first_request_with_real_stub_cli(self) -> None:
        functions = self._grok_functions()
        with tempfile.TemporaryDirectory(prefix="grok-request-fixture-") as temp:
            root = Path(temp)
            cli = root / "grok"
            cli.write_text(f"#!{sys.executable}\n" + '''import json, os, sys
assert not any(name in os.environ for name in (
    "XAI_API_KEY", "GROK_AUTH", "GROK_AUTH_PATH", "GROK_HOME",
    "GROK_DEPLOYMENT_KEY", "GROK_ALPHA_TEST_KEY"))
if sys.argv[1] == "models":
    print("You are not authenticated.")
    sys.exit(0)
if sys.argv[-1] == "ok":
    print(json.dumps({"type": "system", "subtype": "init", "tools": [], "apiKeySource": "user"}))
    print(json.dumps({"type": "assistant", "message": {"role": "assistant", "content": [{"type": "text", "text": "ok"}]}}))
    print(json.dumps({"type": "result", "is_error": False, "result": "ok"}))
    sys.exit(0)
print("Error: " + sys.argv[-1], file=sys.stderr)
print("fixture@example.test", file=sys.stderr)
sys.exit(1)
''')
            cli.chmod(0o700)
            environment = self._scrubbed_environment("grok", {
                "HOME": temp, "XAI_API_KEY": "synthetic-key",
                "GROK_AUTH": "synthetic-token", "GROK_DEPLOYMENT_KEY": "synthetic-key",
            })
            snapshot, _ = self._credential_functions()["load_managed_credentials"]("grok", [])
            environment = self._credential_functions()["project_worker_credentials"](environment, snapshot)
            functions["require_grok_subscription_login"](cli, environment, root)
            for message in ("ok", *GROK_AUTH_MESSAGES):
                completed = subprocess.run([str(cli), "-p", message], env=environment,
                    cwd=root, capture_output=True, text=True, timeout=5, check=False)
                stdout, stderr, failed = functions["grok_cli_diagnostics"](
                    completed.stdout, completed.stderr, request_failed=completed.returncode != 0)
                self.assertEqual(failed, message != "ok")
                self.assertEqual(completed.returncode, 0 if message == "ok" else 1)
                self.assertNotIn("fixture@example.test", stdout + stderr)

    def test_grok_media_notice_does_not_load_or_invent_credentials(self) -> None:
        start = self.supervisor_source.index('if execution_kind == "lane":\n    if credential_snapshot is None:')
        end = self.supervisor_source.index("\ncapability_projection_bytes =", start)
        for lane, mcps, expect_notice in (
            ("grok", ["chrono-media-studio"], True),
            ("grok", [], False),
            ("codex", ["chrono-media-studio"], False),
            ("claude", ["chrono-media-studio"], False),
            ("gemini", ["chrono-media-studio"], False),
        ):
            with self.subTest(lane=lane, mcps=mcps):
                namespace = {**self._credential_functions(), "execution_kind": "lane",
                             "lane": lane, "authorized_mcps": mcps,
                             "credential_snapshot": MappingProxyType({}),
                             "credential_missing": (), "trusted_environment": {},
                             "trusted_context": True, "unhealthy_mcps": [],
                             "unhealthy_mcp_status": {}, "trusted_task_prompt": "task"}
                exec(compile(self.supervisor_source[start:end], "board-supervisor.sh", "exec"), namespace)
                self.assertEqual("xAI image/video routes are unavailable" in namespace["trusted_task_prompt"], expect_notice)
                self.assertEqual(namespace["trusted_environment"], {})
                self.assertEqual(dict(namespace["credential_snapshot"]), {})
                self.assertEqual(namespace["credential_missing"], ())
                namespace["load_grok_api_key"].assert_not_called()

    def test_grok_sign_in_is_checked_before_mcp_discovery(self) -> None:
        gate = self.supervisor_source.index('if execution_kind == "lane" and lane in {"claude", "gemini", "grok"}:')
        admission = self.supervisor_source.index("require_grok_subscription_login(\n", gate)
        inventory = self.supervisor_source.index("inventory_command = (", gate)
        self.assertLess(admission, inventory)
        self.assertNotIn("def load_grok_api_key", self.supervisor_source)

    def test_arxiv_and_grok_sign_in_need_no_managed_credentials(self) -> None:
        namespace = self._credential_functions()
        load = namespace["load_managed_credentials"]
        project = namespace["project_worker_credentials"]
        for worker_lane in ("claude", "codex", "gemini", "kimi", "unsupported"):
            with self.subTest(worker_lane=worker_lane):
                snapshot, missing = load(worker_lane, ["chrono-research-arsenal"])
                self.assertEqual(dict(snapshot), {})
                self.assertEqual(missing, ())
        for loader in ("load_solodit_api_key", "load_grok_api_key", "load_github_mcp_token"):
            namespace[loader].assert_not_called()

        snapshot, missing = load("grok", [])
        self.assertEqual(dict(snapshot), {})
        self.assertEqual(missing, ())
        with self.assertRaises(TypeError):
            snapshot["XAI_API_KEY"] = "replacement"
        base = {"PATH": "/usr/bin:/bin", "XAI_API_KEY": "ambient-xai"}
        health = project(base, snapshot)
        self.assertEqual(health, {"PATH": "/usr/bin:/bin"})
        self.assertEqual(project(health, snapshot), health)
        namespace["load_grok_api_key"].assert_not_called()
        self.assertEqual(base["XAI_API_KEY"], "ambient-xai")
        self.assertEqual(project(base, MappingProxyType({})), {"PATH": "/usr/bin:/bin"})
        missing_snapshot, missing = load("grok", ["chrono-research-arsenal"])
        self.assertEqual(dict(missing_snapshot), {})
        self.assertEqual(missing, ())

    def test_each_lane_projects_only_credentials_for_authorized_mcps(self) -> None:
        namespace = self._credential_functions()
        load = namespace["load_managed_credentials"]
        project = namespace["project_worker_credentials"]
        supplied = {
            "SOLODIT_API_KEY": "synthetic-solodit",
            "XAI_API_KEY": "synthetic-xai",
            "GITHUB_PERSONAL_ACCESS_TOKEN": "synthetic-github",
        }
        retired = {"PERPLEXITY_API_KEY", "FIRECRAWL_API_KEY"}
        ambient = {
            "HOME": "/synthetic/home",
            **{name: f"ambient-{name.lower()}" for name in set(supplied) | retired},
        }
        cases = (
            ((), set()),
            (("guarded-solodit",), {"SOLODIT_API_KEY"}),
            (("chrono-research-arsenal",), set()),
            (("github",), {"GITHUB_PERSONAL_ACCESS_TOKEN"}),
            (("guarded-solodit", "chrono-research-arsenal", "github"),
             {"SOLODIT_API_KEY", "GITHUB_PERSONAL_ACCESS_TOKEN"}),
        )
        for worker_lane in ("claude", "codex", "gemini", "grok", "kimi", "unsupported"):
            base = self._scrubbed_environment(worker_lane, ambient)
            self.assertEqual(base["HOME"], ambient["HOME"])
            self.assertFalse((set(supplied) | retired).intersection(base))
            for authorized_mcps, mcp_names in cases:
                with self.subTest(worker_lane=worker_lane, authorized_mcps=authorized_mcps):
                    expected = (set() if worker_lane in {"grok", "kimi", "unsupported"} else mcp_names)
                    snapshot, missing = load(worker_lane, authorized_mcps)
                    # Still scrub live managed names even if a caller adds an ambient value.
                    projected = project({**base, **{name: "ambient" for name in supplied}}, snapshot)
                    self.assertEqual(missing, ())
                    self.assertEqual(dict(snapshot), {name: supplied[name] for name in expected})
                    self.assertEqual(projected, {**base, **dict(snapshot)})
                    self.assertFalse(retired.intersection(projected))

        # Missing credentials remain observable for live MCPs, never for arXiv.
        for loader in ("load_solodit_api_key", "load_grok_api_key", "load_github_mcp_token"):
            namespace[loader].return_value = None
        for worker_lane in ("claude", "codex", "gemini"):
            snapshot, missing = load(worker_lane, ["guarded-solodit", "github", "chrono-research-arsenal"])
            self.assertEqual(dict(snapshot), {})
            self.assertEqual(missing, ("GITHUB_PERSONAL_ACCESS_TOKEN", "SOLODIT_API_KEY"))

    def test_arxiv_search_requests_relevance_ordering(self) -> None:
        start = self.research_arsenal_source.index("@mcp.tool()\ndef arxiv_search(")
        end = self.research_arsenal_source.index(
            '\n\n\nif __name__ == "__main__":', start
        )
        captured: dict[str, Any] = {}

        class FakeMcp:
            @staticmethod
            def tool():
                return lambda function: function

        class FakeClient:
            def __init__(self, **_kwargs: Any) -> None:
                pass

            @staticmethod
            def results(_search: Any) -> tuple[Any, ...]:
                return ()

        def fake_search(**kwargs: Any) -> object:
            captured.update(kwargs)
            return object()

        relevance = object()
        submitted_date = object()
        descending = object()
        fake_arxiv = SimpleNamespace(
            Client=FakeClient,
            Search=fake_search,
            SortCriterion=SimpleNamespace(
                Relevance=relevance,
                SubmittedDate=submitted_date,
            ),
            SortOrder=SimpleNamespace(Descending=descending),
            HTTPError=RuntimeError,
        )
        namespace = {
            "Any": Any,
            "arxiv": fake_arxiv,
            "mcp": FakeMcp(),
            "_ok": lambda payload: {"ok": True, "result": payload},
            "_err": lambda reason, **extra: {
                "ok": False,
                "error": reason,
                **extra,
            },
            "_openalex_fallback": lambda *_args: {},
        }
        exec(
            compile(
                self.research_arsenal_source[start:end],
                "mcp_server.py",
                "exec",
            ),
            namespace,
        )

        response = namespace["arxiv_search"](
            "vector databases", max_results=3, categories=["cs.IR"]
        )

        self.assertTrue(response["ok"])
        self.assertEqual(captured["query"], "(cat:cs.IR) AND (vector databases)")
        self.assertIs(captured["sort_by"], relevance)
        self.assertIsNot(captured["sort_by"], submitted_date)
        self.assertIs(captured["sort_order"], descending)

    def test_codex_config_does_not_add_research_credentials(self) -> None:
        start = self.supervisor_source.index("def _toml_table_header(")
        end = self.supervisor_source.index("\n\ndef _validated_trusted_host_path", start)
        namespace = {"re": re, "json": json, "os": os, "GUARDED_MCP_PREFIX": "guarded-"}
        exec(compile(self.supervisor_source[start:end], "board-supervisor.sh", "exec"), namespace)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            base = root / "base"
            base.mkdir()
            config = ('[mcp_servers.chrono-research-arsenal]\ncommand = "/usr/bin/false"\n'
                      '[mcp_servers.chrono-vault]\ncommand = "/usr/bin/false"\n')
            (base / "config.toml").write_text(config)
            overlay = root / "overlay.toml"
            overlay.write_text('[mcp_servers.guarded-solodit]\ncommand = "/usr/bin/false"\n')
            ambient = {name: f"synthetic-{name}" for name in RESEARCH_API_KEY_NAMES}
            with mock.patch.dict(os.environ, ambient, clear=True):
                added = namespace["_prepare_codex_home"](base, overlay, root / "spawn", "synthetic-context")
            rendered = (root / "spawn/config.toml").read_text()
            self.assertEqual(added, ["guarded-solodit"])
            self.assertIn('CHRONO_VAULT_CONTEXT = "synthetic-context"', rendered)
            self.assertIn('[mcp_servers.chrono-research-arsenal]', rendered)
            for name, value in ambient.items():
                self.assertNotIn(name, rendered)
                self.assertNotIn(value, rendered)
            self.assertEqual((base / "config.toml").read_text(), config)

    def test_codex_gate_enables_authorized_servers_without_forwarding_research_keys(self) -> None:
        start = self.supervisor_source.index("    for server_name in configured_mcps:")
        end = self.supervisor_source.index("    # F6:", start)
        import textwrap
        namespace = {
            "re": re,
            "configured_mcps": ["chrono-research-arsenal", "github"],
            "authorized_mcps": ["chrono-research-arsenal"],
            "capability_lane_args": [],
            "deny": self.fail,
        }
        exec(compile(textwrap.dedent(self.supervisor_source[start:end]), "board-supervisor.sh", "exec"), namespace)
        self.assertEqual(namespace["capability_lane_args"], [
            "-c", "mcp_servers.chrono-research-arsenal.enabled=true",
            "-c", 'mcp_servers.github={enabled=false,command="/usr/bin/false"}',
        ])

    def test_light_preferred_provider_absence_degrades(self) -> None:
        classes = load_tool_classes(
            repo_root=ROOT,
            lane="codex",
            specialist="light",
        )
        mcp_classes = {
            name.removeprefix("mcp:"): details
            for name, details in classes.items()
            if name.startswith("mcp:")
        }
        blocking, degraded = partition_absent_mcps(
            authorized=["sequential-thinking", "chrono-research-arsenal"],
            configured=["sequential-thinking"],
            mcp_classes=mcp_classes,
        )
        self.assertEqual(blocking, ())
        self.assertEqual(degraded, ("chrono-research-arsenal",))

    def test_required_or_unknown_mcp_absence_still_blocks(self) -> None:
        for classes in (
            {"github": {"requirement": "required"}},
            {"github": {"requirement": "unexpected"}},
            {},
        ):
            with self.subTest(classes=classes):
                blocking, degraded = partition_absent_mcps(
                    authorized=["github"],
                    configured=[],
                    mcp_classes=classes,
                )
                self.assertEqual(blocking, ("github",))
                self.assertEqual(degraded, ())

    def test_supervisor_does_not_use_legacy_research_key_projection(self) -> None:
        # No live supervisor path may revive the retired research-key loader
        # or forwarding.
        for retired in ("RESEARCH_API_KEY_NAMES", "load_research_api_keys",
                        "kimi_research_environment", "PERPLEXITY_API_KEY", "FIRECRAWL_API_KEY"):
            self.assertNotIn(retired, self.supervisor_source)
        namespace = self._credential_functions()
        self.assertEqual(set(namespace["MANAGED_CREDENTIAL_NAMES"]), {
            "SOLODIT_API_KEY", "XAI_API_KEY", "GITHUB_PERSONAL_ACCESS_TOKEN",
        })

    def test_worktree_pool_excludes_credential_configs_for_existing_and_new_attempts(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            repo = make_fixture_repo(self, root)

            pool_root = root / "pool"
            pool_root.mkdir()
            existing_root = add_linked_worktree(
                self, repo, pool_root / ("d-" + "a" * 32)
            )
            plant_credential_config(existing_root)

            # Positive control for the defect: before WorktreePool applies its
            # local exclusion, an already-live linked worktree exposes the
            # credential-bearing directory as ordinary untracked content.
            before = credential_status(self, existing_root)
            self.assertEqual(before.stdout, "?? .role-capabilities/\n")

            pool = wti.WorktreePool(repo, pool_root, base_branch="v2")
            fresh = pool.provision(
                "TASK-2026-08-30-1030-sec02-test",
                "d-" + "b" * 32,
            )
            plant_credential_config(fresh.worktree_root)
            legitimate_output = fresh.worktree_root / "worker-result.txt"
            legitimate_output.write_text("legitimate output\n", encoding="utf-8")

            for worktree_root in (existing_root, fresh.worktree_root):
                with self.subTest(worktree_root=worktree_root.name):
                    status = credential_status(self, worktree_root)
                    self.assertEqual(status.stdout, "")
                    ignored = check_ignore(self, worktree_root)
                    self.assertIn("info/exclude", ignored.stdout)
                    self.assertIn("/.role-capabilities/", ignored.stdout)

            visible_output = run_git(
                self,
                "status",
                "--porcelain",
                "--untracked-files=normal",
                "--",
                legitimate_output.name,
                cwd=fresh.worktree_root,
            )
            self.assertEqual(visible_output.stdout, "?? worker-result.txt\n")

            # Mutation-sensitive negative control: remove exactly the
            # containment rule and prove the same path becomes visible again.
            exclude_path = repo / ".git" / "info" / "exclude"
            original_line_count = len(
                exclude_path.read_text(encoding="utf-8").splitlines()
            )
            strip_exclusion_rule(repo)
            self.assertLess(
                len(exclude_path.read_text(encoding="utf-8").splitlines()),
                original_line_count,
            )

            no_rule = check_ignore(self, fresh.worktree_root)
            self.assertEqual(no_rule.returncode, 1)
            for worktree_root in (existing_root, fresh.worktree_root):
                exposed = credential_status(self, worktree_root)
                self.assertEqual(exposed.stdout, "?? .role-capabilities/\n")

    # The test above is satisfied by EITHER install site alone: info/exclude is
    # common to the whole repository, so installing the rule during provision()
    # of a new attempt retroactively covers the pre-existing fixture worktree
    # too. The two tests below separate the sites, one each.

    def test_pool_construction_alone_retrofits_an_already_live_worktree(
        self,
    ) -> None:
        """Pins the __init__ retrofit; no provision() call can satisfy it.

        Constructing the pool over a pre-existing worktree and provisioning
        nothing is the only state the reassert cannot have produced.
        """

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            repo = make_fixture_repo(self, root)
            pool_root = root / "pool"
            pool_root.mkdir()
            existing_root = add_linked_worktree(
                self, repo, pool_root / ("d-" + "c" * 32)
            )
            plant_credential_config(existing_root)

            # Positive control: the rule is genuinely absent beforehand, so a
            # later pass cannot be inherited from the fixture's own state.
            self.assertEqual(check_ignore(self, existing_root).returncode, 1)
            self.assertEqual(
                credential_status(self, existing_root).stdout,
                "?? .role-capabilities/\n",
            )

            pool = wti.WorktreePool(repo, pool_root, base_branch="v2")
            # Nothing was provisioned, so only __init__ can have installed it.
            self.assertEqual(pool.active(), ())

            ignored = check_ignore(self, existing_root)
            self.assertEqual(ignored.returncode, 0)
            self.assertIn("info/exclude", ignored.stdout)
            self.assertIn("/.role-capabilities/", ignored.stdout)
            self.assertEqual(credential_status(self, existing_root).stdout, "")

    def test_provision_reasserts_the_rule_after_a_post_construction_edit(
        self,
    ) -> None:
        """Pins the provision() reassert; the __init__ retrofit cannot satisfy it.

        The rule __init__ installed is deleted after construction, exactly the
        operator edit the reassert exists for, so only the reassert can put it
        back before the new worktree is created.
        """

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            repo = make_fixture_repo(self, root)
            pool_root = root / "pool"
            pool_root.mkdir()
            existing_root = add_linked_worktree(
                self, repo, pool_root / ("d-" + "d" * 32)
            )
            plant_credential_config(existing_root)

            pool = wti.WorktreePool(repo, pool_root, base_branch="v2")

            # An operator rewrites the repository-local excludes after the pool
            # was constructed, keeping their own patterns and dropping ours.
            exclude_path = repo / ".git" / "info" / "exclude"
            exclude_path.write_text(
                "# operator pattern\n/scratch/\n/.role-capabilities/\n",
                encoding="utf-8",
            )
            strip_exclusion_rule(repo)

            # Positive control: the rule really is gone at this point.
            self.assertEqual(check_ignore(self, existing_root).returncode, 1)
            self.assertEqual(
                credential_status(self, existing_root).stdout,
                "?? .role-capabilities/\n",
            )

            fresh = pool.provision(
                "TASK-2026-08-30-1030-sec02-reassert",
                "d-" + "e" * 32,
            )
            plant_credential_config(fresh.worktree_root)

            for worktree_root in (existing_root, fresh.worktree_root):
                with self.subTest(worktree_root=worktree_root.name):
                    ignored = check_ignore(self, worktree_root)
                    self.assertEqual(ignored.returncode, 0)
                    self.assertIn("info/exclude", ignored.stdout)
                    self.assertIn("/.role-capabilities/", ignored.stdout)
                    self.assertEqual(
                        credential_status(self, worktree_root).stdout, ""
                    )

            # The reassert appends; it must not discard operator patterns.
            self.assertIn("/scratch/", exclude_path.read_text(encoding="utf-8"))

    def test_exclusion_lock_failure_raises_the_module_error_and_frees_the_fd(
        self,
    ) -> None:
        """A raw OSError from flock would escape the only handler there is.

        `bin/board-supervisor.sh` catches WorktreeIsolationError at the
        WorktreePool construction site and nothing else, so every OS call in
        this helper has to convert.
        """

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            repo = make_fixture_repo(self, root)

            operations: list[int] = []
            lock_descriptors: list[int] = []
            closed: list[int] = []
            real_open, real_close = os.open, os.close

            def failing_flock(descriptor: int, operation: int) -> None:
                operations.append(operation)
                raise OSError(errno.EDEADLK, "resource deadlock avoided")

            def spy_open(path: Any, flags: int, mode: int = 0o777) -> int:
                descriptor = real_open(path, flags, mode)
                if str(path).endswith("board-integration.lock"):
                    lock_descriptors.append(descriptor)
                return descriptor

            def spy_close(descriptor: int) -> None:
                closed.append(descriptor)
                real_close(descriptor)

            with mock.patch.object(wti.fcntl, "flock", failing_flock):
                with mock.patch.object(wti.os, "open", spy_open):
                    with mock.patch.object(wti.os, "close", spy_close):
                        with self.assertRaises(wti.WorktreeIsolationError) as caught:
                            wti._ensure_worker_credential_exclusion(repo)

            self.assertIn("board-integration.lock", str(caught.exception))
            self.assertIsInstance(caught.exception.__cause__, OSError)
            # Released, and no LOCK_UN issued for a lock never acquired.
            self.assertEqual(len(lock_descriptors), 1)
            self.assertIn(lock_descriptors[0], closed)
            self.assertEqual(operations, [wti.fcntl.LOCK_EX])

            # Positive control: the flock is what failed, not the fixture — the
            # same call installs the rule once flock works again.
            wti._ensure_worker_credential_exclusion(repo)
            self.assertIn(
                "/.role-capabilities/",
                (repo / ".git" / "info" / "exclude").read_text(encoding="utf-8"),
            )
    def test_credential_gate_authorizes_brokered_servers_too(self) -> None:
        # Cause 1, executed rather than asserted as text: a Kimi role declares
        # `lead:chrono-research-arsenal`, which `load_projection` strips into
        # `brokered_mcps`, leaving `mcps` empty.
        snippet = balanced_call(
            self.supervisor_source,
            "credential_snapshot, credential_missing = load_managed_credentials(",
        )
        captured: dict[str, Any] = {}

        def fake_load(worker_lane: str, authorized: Any) -> tuple[Any, tuple[()]]:
            captured["lane"] = worker_lane
            captured["authorized"] = tuple(authorized)
            return MappingProxyType({}), ()

        namespace = {
            "lane": "kimi",
            "capability_projection": {
                "mcps": [],
                "brokered_mcps": ["chrono-research-arsenal", "chrono-vault"],
            },
            "load_managed_credentials": fake_load,
        }
        exec(compile(snippet, "board-supervisor.sh", "exec"), namespace)

        self.assertEqual(captured["lane"], "kimi")
        self.assertIn("chrono-research-arsenal", captured["authorized"])

        # Negative control: the same expression on a direct-declaration role
        # must not invent an authorization the projection never made.
        namespace["capability_projection"] = {"mcps": ["guarded-solodit"], "brokered_mcps": []}
        exec(compile(snippet, "board-supervisor.sh", "exec"), namespace)
        self.assertEqual(captured["authorized"], ("guarded-solodit",))

    def test_capability_source_contains_only_typed_mcp_requirements(self) -> None:
        payload = json.loads(CAPABILITY_SOURCE.read_text(encoding="utf-8"))
        requirements = {
            capability.get("requirement")
            for entry in payload["entries"]
            for capability in entry.get("mcps", [])
        }
        self.assertEqual(requirements, {"preferred", "required"})


if __name__ == "__main__":
    unittest.main()
