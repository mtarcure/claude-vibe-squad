from __future__ import annotations

import importlib.util
import os
import re
import shutil
import subprocess
import tempfile
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import runner_python  # noqa: E402

ROOT = Path(__file__).resolve().parents[3]
RUNNER = ROOT / "bin" / "test"


class UnifiedTestRunnerContractTests(unittest.TestCase):
    def run_runner(self, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["bash", str(RUNNER), *args],
            cwd=ROOT,
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )

    def test_private_self_test_covers_typed_results_and_exit_precedence(self) -> None:
        result = self.run_runner("--runner-self-test")

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("RUNNER SELFTEST PASS", result.stdout)
        self.assertIn("BLOCKED: synthetic dependency", result.stderr)
        self.assertIn("FAIL: synthetic product failure", result.stderr)
        self.assertIn("WARNING: SKIP synthetic non-applicable", result.stderr)
        self.assertIn("N/A: synthetic private projection", result.stdout)

    def test_invalid_arguments_are_usage_errors(self) -> None:
        result = self.run_runner("--unknown")

        self.assertEqual(result.returncode, 64)
        self.assertIn("Usage: bin/test", result.stderr)

    def test_multiple_arguments_are_usage_errors(self) -> None:
        result = self.run_runner("--fast", "--full")

        self.assertEqual(result.returncode, 64)
        self.assertIn("Usage: bin/test", result.stderr)

    def test_orphan_supervisor_detector_is_an_explicit_runner_gate(self) -> None:
        runner = RUNNER.read_text(encoding="utf-8")

        self.assertIn(
            '"$PYTHON_BIN" scripts/python/tests/orphan_supervisor_leak_test.py',
            runner,
        )
        self.assertIn('--scan-root "$suite_tmp"', runner)

    @unittest.skipUnless(importlib.util.find_spec("pytest"), "pytest is not installed")
    def test_plain_pytest_functions_run_next_to_unittest_discovery(self) -> None:
        """unittest discovery finds no plain test functions, so they need pytest."""
        source = re.search(
            r"^run_dispatch_enforcement\(\) \{\n.*?^\}\n",
            RUNNER.read_text(encoding="utf-8"), re.MULTILINE | re.DOTALL,
        )
        self.assertIsNotNone(source)
        plain = "from sibling import check\n\ndef test_plain():\n    check('plain')\n"
        case = (
            "import unittest\nfrom sibling import check\n\nclass Case(unittest.TestCase):\n"
            "    def test_case(self):\n        check('case')\n"
        )
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            tests = root / "scripts/python/tests"
            tests.mkdir(parents=True)
            (root / "scripts/python/chrono_state").mkdir()
            (tests / "__init__.py").touch()
            (tests / "sibling.py").write_text(
                "import os\n\ndef check(name):\n"
                "    with open('ran', 'a') as log:\n        log.write(name + '\\n')\n"
                "    assert os.environ.get('BREAK') != name\n"
            )
            (tests / "test_plain.py").write_text(plain)
            (tests / "test_case.py").write_text(case)
            (root / "scripts/python/chrono_state/test_thread_charters.py").write_text(
                case.replace("from sibling import check\n", "").replace("check('case')", "pass")
            )
            (tests / "orphan_supervisor_leak_test.py").touch()
            for broken, expected in (("", 0), ("case", 1), ("plain", 1)):
                with self.subTest(broken=broken):
                    (root / "ran").unlink(missing_ok=True)
                    result = subprocess.run(
                        ["bash", "-c", source.group(0) + "run_dispatch_enforcement"],
                        cwd=root, capture_output=True, text=True, timeout=60, check=False,
                        env={**os.environ, "PYTHON_BIN": sys.executable,
                             "TMPDIR": str(root), "BREAK": broken, "PYTHONDONTWRITEBYTECODE": "1"},
                    )
                    self.assertEqual(result.returncode, expected, result.stdout + result.stderr)
                    self.assertEqual((root / "ran").read_text().split(), ["case", "plain"])

    def test_unsupported_explicit_python_blocks_without_running_python_suites(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            fake_python = Path(temp_dir) / "python"
            fake_python.write_text("#!/bin/sh\nprintf '3.12.9\\n'\n")
            fake_python.chmod(0o755)
            for command in ("basename", "dirname"):
                command_path = shutil.which(command)
                self.assertIsNotNone(command_path)
                (Path(temp_dir) / command).symlink_to(command_path)
            env = os.environ.copy()
            env.update(
                {
                    "PATH": temp_dir,
                    "PYTHON_BIN": str(fake_python),
                    "SQUAD_CI_HOST_INDEPENDENT": "1",
                }
            )
            result = subprocess.run(
                ["/bin/bash", str(RUNNER), "--fast"],
                cwd=ROOT,
                env=env,
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )

        self.assertEqual(result.returncode, 2)
        self.assertIn("environment:python-version:3.12.9", result.stderr)
        self.assertNotIn("FAIL:", result.stderr)
        summary = re.search(
            r"Total suites: (\d+) \(pass=(\d+), fail=(\d+), blocked=(\d+), "
            r"skip=(\d+), na=(\d+)\)",
            result.stdout,
        )
        self.assertIsNotNone(summary, result.stdout)
        total, passed, failed, blocked, skipped, not_applicable = map(
            int, summary.groups()
        )
        self.assertEqual((passed, failed), (0, 0))
        self.assertEqual(blocked, total - skipped - not_applicable)

    def test_optimized_python_blocks_before_test_execution(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            for command in ("basename", "dirname"):
                command_path = shutil.which(command)
                self.assertIsNotNone(command_path)
                (Path(temp_dir) / command).symlink_to(command_path)
            env = os.environ.copy()
            env.update(
                {
                    "PATH": temp_dir,
                    # The version gate runs BEFORE the -O gate, so handing the
                    # runner the (possibly 3.14) interpreter running this suite
                    # would assert nothing about PYTHONOPTIMIZE at all.
                    "PYTHON_BIN": runner_python.require_runner_python(self, ROOT),
                    "PYTHONOPTIMIZE": "1",
                    "SQUAD_CI_HOST_INDEPENDENT": "1",
                }
            )
            result = subprocess.run(
                ["/bin/bash", str(RUNNER), "--fast"],
                cwd=ROOT,
                env=env,
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )

        self.assertEqual(result.returncode, 2)
        self.assertIn("environment:python-optimized", result.stderr)
        self.assertNotIn("FAIL:", result.stderr)

    def test_forced_host_denial_is_not_applicable_before_dispatch(self) -> None:
        env = os.environ.copy()
        env.update(
            {
                "PYTHON_BIN": runner_python.require_runner_python(self, ROOT),
                "SQUAD_RUNNER_TEST_HOST_PREFLIGHT": "deny-loopback",
            }
        )
        result = subprocess.run(
            ["/bin/bash", str(RUNNER), "--runner-host-preflight"],
            cwd=ROOT,
            env=env,
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )

        self.assertEqual(result.returncode, 0)
        self.assertIn(
            "N/A: dispatch host preflight: "
            "not-applicable:environment:sandbox:loopback",
            result.stdout,
        )
        self.assertIn("blocked=0", result.stdout)
        self.assertIn("na=1", result.stdout)
        self.assertNotIn("dispatch enforcement", result.stdout)

    def test_suite_inventory_matches_the_current_tracked_tree(self) -> None:
        result = self.run_runner("--suite-inventory-only")

        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("suite inventory", result.stdout)
        self.assertNotIn("STALE", result.stdout + result.stderr)
        self.assertNotIn("UNCLAIMED", result.stdout + result.stderr)

    def test_suite_inventory_discovers_hyphenated_test_prefix(self) -> None:
        """The motivating file shape must remain visible even when none exist."""
        runner = RUNNER.read_text(encoding="utf-8")
        match = re.search(
            r"^SUITE_INVENTORY_DISCOVERY='([^']+)'$", runner, re.MULTILINE
        )
        self.assertIsNotNone(match, "suite inventory discovery ERE is missing")
        probe = subprocess.run(
            ["grep", "-E", match.group(1)],
            input="scripts/test-hyphen-canary.sh\n",
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(probe.returncode, 0, probe.stderr)
        self.assertEqual(probe.stdout.strip(), "scripts/test-hyphen-canary.sh")

    def test_suite_inventory_hyphenated_canary_is_a_real_failure(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            fake_git = Path(temp) / "git-with-canary"
            fake_git.write_text(
                "#!/usr/bin/env bash\n"
                "set -uo pipefail\n"
                "/usr/bin/git \"$@\" || exit $?\n"
                "if [[ \"$*\" == \"ls-files\" ]]; then\n"
                "  echo scripts/test-hyphen-canary.sh\n"
                "fi\n",
                encoding="utf-8",
            )
            fake_git.chmod(0o755)
            env = {
                **os.environ,
                "SQUAD_SUITE_INVENTORY_GIT_UNDER_TEST": str(fake_git),
            }
            result = subprocess.run(
                ["bash", str(RUNNER), "--suite-inventory-only"],
                cwd=ROOT,
                env=env,
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )

        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("scripts/test-hyphen-canary.sh", result.stderr)
        self.assertIn("claimed by no row", result.stderr)

    def test_suite_inventory_git_failure_is_blocked(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            fake_git = Path(temp) / "git-fails"
            fake_git.write_text("#!/bin/sh\nexit 42\n", encoding="utf-8")
            fake_git.chmod(0o755)
            env = {
                **os.environ,
                "SQUAD_SUITE_INVENTORY_GIT_UNDER_TEST": str(fake_git),
            }
            result = subprocess.run(
                ["bash", str(RUNNER), "--suite-inventory-only"],
                cwd=ROOT,
                env=env,
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )

        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        self.assertIn("BLOCKED: suite inventory", result.stderr)

    def test_sealed_clone_dependencies_use_the_repository_lockfiles(self) -> None:
        runner = RUNNER.read_text(encoding="utf-8")

        self.assertIn('uv sync --locked --project "$ROOT"', runner)
        self.assertIn('npm ci --prefix "$ROOT/moat" --no-audit --no-fund', runner)
        self.assertIn('UV_CACHE_DIR="${UV_CACHE_DIR:-${TMPDIR:-/tmp}/uv-cache}"', runner)
        self.assertIn("dependency:command:uv-or-python3.13", runner)
        self.assertIn("MOAT_NODE_MODULES", runner)

    def test_supported_python_pin_is_mirrored_from_the_runner(self) -> None:
        """`runner_python` copies bin/test's version guard; keep them identical.

        One fact, one home: bin/test owns the pin, this asserts the copy has not
        drifted. Without it, moving the runner to 3.14 would leave the helper
        skipping every suite it is supposed to enable, silently.
        """
        runner = RUNNER.read_text(encoding="utf-8")
        self.assertIn(
            r'if [[ ! "$PYTHON_VERSION" =~ ^3\.13\.[0-9]+$ ]]; then',
            runner,
        )
        self.assertEqual(
            runner_python.SUPPORTED_VERSION_RE.pattern, r"^3\.13\.[0-9]+$"
        )
        self.assertIsNone(runner_python.SUPPORTED_VERSION_RE.fullmatch("3.14.6"))
        self.assertIsNotNone(runner_python.SUPPORTED_VERSION_RE.fullmatch("3.13.0"))

    def test_provisioned_interpreter_receives_test_dependencies_and_fails_closed(self) -> None:
        interpreter = runner_python.require_runner_python(self, ROOT)
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            (root / "bin").mkdir()
            shutil.copy2(RUNNER, root / "bin/test")
            (root / ".venv/bin").mkdir(parents=True)
            for name in ("python", "python3"):
                (root / ".venv/bin" / name).symlink_to(interpreter)
            log = root / "uv-calls"
            uv = root / "bin/uv"
            uv.write_text(
                '#!/bin/sh\nprintf "%s\\n" "$*" >> "$UV_TEST_LOG"\n'
                'if [ "$1" = pip ]; then exit "${UV_TEST_PIP_EXIT:-0}"; fi\n'
            )
            uv.chmod(0o755)
            env = {k: v for k, v in os.environ.items() if k != "PYTHON_BIN"}
            env.update(PATH=f"{root / 'bin'}:{env['PATH']}", UV_TEST_LOG=str(log),
                       SQUAD_RUNNER_TEST_HOST_PREFLIGHT="deny-loopback")
            for pip_exit, expected in (("0", 0), ("19", 2)):
                env["UV_TEST_PIP_EXIT"] = pip_exit
                result = subprocess.run(
                    ["bash", str(root / "bin/test"), "--runner-host-preflight"],
                    env=env, capture_output=True, text=True, timeout=30,
                )
                self.assertEqual(result.returncode, expected, result.stdout + result.stderr)
                if expected:
                    self.assertIn("dependency:python:test-dependencies", result.stderr)
            self.assertEqual(log.read_text().splitlines(), [
                f"sync --locked --project {root}",
                f"pip install --python {root}/.venv/bin/python -r {root}/requirements-dev.txt",
            ] * 2)

    def test_public_projection_keeps_all_published_route_checks(self) -> None:
        source = re.search(
            r"^run_projection_and_specialist_validation\(\) \{\n.*?^\}\n",
            RUNNER.read_text(encoding="utf-8"), re.MULTILINE | re.DOTALL,
        )
        self.assertIsNotNone(source)
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "bin").mkdir()
            (root / "bin/validate-specialists.sh").write_text(
                'echo "routes:$VAULT_ROOT"\nexit "$VALIDATOR_EXIT"\n', encoding="utf-8"
            )
            script = (
                'path_is_deliberately_private() { [[ "$1" == shared/registries/skill-tool-registry.tsv ]]; }\n'
                + source.group(0) + "run_projection_and_specialist_validation"
            )
            for expected in (0, 1):
                with self.subTest(validation_exit=expected):
                    result = subprocess.run(
                        ["bash", "-c", script], cwd=root, capture_output=True, text=True,
                        env={**os.environ, "ROOT": str(root), "PYTHON_BIN": "echo",
                             "VALIDATOR_EXIT": str(expected)}, check=False,
                    )
                    self.assertEqual(result.returncode, expected, result.stdout + result.stderr)
                    self.assertIn("gen_runtime_tool_summary.py --check", result.stdout)
                    self.assertIn("lane_adapter_registry.py --check", result.stdout)
                    self.assertIn("gen_crew_cards.py --check", result.stdout)
                    self.assertIn(f"routes:{root}", result.stdout)
                    self.assertNotIn("build_public_catalog.py --check", result.stdout)

    def test_private_projection_suite_has_an_explicit_na_contract(self) -> None:
        runner = RUNNER.read_text(encoding="utf-8")

        self.assertNotIn("^scripts/test-[^/]+\\.sh$|", runner)
        self.assertIn(
            "^plugins/chrono-dedup/tests/test_[^/]+\\.py$|bin-test-private|",
            runner,
        )
        self.assertIn("profile:public-projection-withholds-private-dedup", runner)


if __name__ == "__main__":
    unittest.main()
