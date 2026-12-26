"""Safety regressions: external commands are mocked before any tmux can run."""
from __future__ import annotations

import ast
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from scripts.python.tests import test_launch_single_coordinator as launch
from scripts.python.tests import test_launcher_pane_readiness as readiness


class TmuxHarnessIsolationTests(unittest.TestCase):
    def assert_private_call(self, call) -> None:
        argv, = call.args
        env = call.kwargs.get("env", os.environ)
        self.assertFalse("TMUX" in env, "inherited socket escaped into child env")
        self.assertFalse("TMUX_PANE" in env, "inherited pane escaped into child env")
        self.assertIn("-S", argv, "tmux must have an explicit private socket")
        socket = Path(argv[argv.index("-S") + 1])
        self.assertTrue(socket.is_absolute())
        self.assertNotEqual(str(socket), "/tmp/operator-sentinel")

    def test_launch_helpers_scrub_inherited_socket_and_pin_private_argv(self):
        case = launch._IsolatedLaunchTestCase()
        with mock.patch.dict(os.environ, {
            "TMUX": "/tmp/operator-sentinel,123,0", "TMUX_PANE": "%123",
        }), mock.patch.object(launch, "_make_isolated_vault_root", side_effect=lambda p: p), \
                mock.patch.object(launch.subprocess, "run", return_value=subprocess.CompletedProcess([], 0, "", "")) as run:
            # setUp creates only fixtures; every external operation is intercepted.
            case.setUp()
            try:
                for helper, args in ((case._tmux, ("list-sessions",)),
                                     (case._tmux_sessions, ()),
                                     (case._kill_isolated_tmux_server, ())):
                    with self.subTest(helper=helper.__name__):
                        helper(*args)
                        self.assert_private_call(run.call_args)
                case._launch()
                env = run.call_args.kwargs["env"]
                self.assertFalse("TMUX" in env, "launcher inherited TMUX")
                self.assertFalse("TMUX_PANE" in env, "launcher inherited TMUX_PANE")
                # The shell launcher uses bare tmux: PATH must lead to a wrapper.
                wrapper = Path(env["PATH"].split(os.pathsep)[0]) / "tmux"
                self.assertTrue(wrapper.is_file(), "launcher has no private tmux wrapper")
            finally:
                case.doCleanups()

    def test_shell_wrapper_scrubs_env_and_passes_the_same_private_socket(self):
        from scripts.python.tests.tmux_isolation import PrivateTmux
        with tempfile.TemporaryDirectory(prefix="fake tmux '") as root:
            binary = Path(root) / "fake-tmux"
            binary.write_text(
                "#!" + sys.executable + "\n"
                "import json, os, sys\n"
                "print(json.dumps({'argv': sys.argv[1:], 'inherited': "
                "[k for k in ('TMUX', 'TMUX_PANE') if k in os.environ]}))\n"
            )
            binary.chmod(0o755)
            with mock.patch("shutil.which", return_value=str(binary)):
                server = PrivateTmux()
            self.addCleanup(server.close)
            contaminated = dict(os.environ, TMUX="/tmp/operator-sentinel,123,0", TMUX_PANE="%123")
            direct = json.loads(server.run("list-sessions", env=contaminated).stdout)
            env = server.env(contaminated)
            env.update(TMUX="/tmp/operator-sentinel,123,0", TMUX_PANE="%123")
            shell = subprocess.run(["bash", "-c", 'tmux list-sessions'], env=env,
                                   capture_output=True, text=True, check=True)
            wrapped = json.loads(shell.stdout)
            self.assertEqual(direct["inherited"], [])
            self.assertEqual(wrapped["inherited"], [])
            self.assertEqual(direct["argv"], ["-S", str(server.socket), "-f", "/dev/null", "list-sessions"])
            self.assertEqual(wrapped["argv"], direct["argv"])

    def test_readiness_helper_scrubs_inherited_socket_and_pins_private_argv(self):
        with mock.patch.dict(os.environ, {
            "TMUX": "/tmp/operator-sentinel,123,0", "TMUX_PANE": "%123",
        }), mock.patch.object(readiness.subprocess, "run", return_value=subprocess.CompletedProcess([], 0, "", "")) as run:
            readiness._tmux("list-sessions")
            self.assert_private_call(run.call_args)


class SuiteIsolationGuardTests(unittest.TestCase):
    def test_package_import_scrubs_inheritance_and_moves_default_socket_root(self):
        probe = '''
import os
from pathlib import Path
import scripts.python.tests
assert "TMUX" not in os.environ, "package retained TMUX"
assert "TMUX_PANE" not in os.environ, "package retained TMUX_PANE"
root = Path(os.environ["TMUX_TMPDIR"])
assert root.is_dir() and str(root) != "/tmp/operator-root", "default root not private"
print("private-default-root")
'''
        env = dict(os.environ, TMUX="/tmp/operator-sentinel,123,0", TMUX_PANE="%123",
                   TMUX_TMPDIR="/tmp/operator-root")
        result = subprocess.run([sys.executable, "-c", probe], env=env,
                                capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), "private-default-root")

    def test_pytest_top_level_startup_applies_the_same_guard(self):
        probe = """
import os, sys
sys.path.insert(0, 'scripts/python/tests')
import conftest
assert 'TMUX' not in os.environ and 'TMUX_PANE' not in os.environ
assert os.environ['TMUX_TMPDIR'] != '/tmp/operator-root'
print('private-pytest-root')
"""
        env = dict(os.environ, TMUX='/tmp/operator-sentinel,123,0', TMUX_PANE='%123',
                   TMUX_TMPDIR='/tmp/operator-root')
        result = subprocess.run([sys.executable, '-c', probe], env=env,
                                capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), 'private-pytest-root')



def unsafe_literal_tmux_calls(source: str) -> list[int]:
    """Fail closed on new literal tmux subprocess calls without a socket.

    This supplements the startup guard for direct-file/discovery invocation.
    It deliberately does not infer arbitrary Python or shell data flow; the
    real-binary inventory in the return artifact covers those existing paths.
    """
    failures = []
    for node in ast.walk(ast.parse(source)):
        if not isinstance(node, ast.Call) or not node.args:
            continue
        function = node.func
        name = function.attr if isinstance(function, ast.Attribute) else getattr(function, "id", "")
        if name not in {"run", "Popen", "call", "check_call", "check_output"}:
            continue
        argv = node.args[0]
        if not isinstance(argv, (ast.List, ast.Tuple)) or not argv.elts:
            continue
        command = argv.elts[0]
        if not isinstance(command, ast.Constant) or not isinstance(command.value, str):
            continue
        if Path(command.value).name != "tmux":
            continue
        # -S after capture-pane is scrollback, not a global socket option.
        pinned = False
        parts = argv.elts[1:]
        index = 0
        while index < len(parts):
            part = parts[index]
            flag = part.value if isinstance(part, ast.Constant) else None
            if flag in {"-S", "-L"}:
                pinned = index + 1 < len(parts)
                break
            if flag == "-f":
                index += 2
            elif flag in {"-u", "-v", "-2", "-8", "-C", "-D", "-N"}:
                index += 1
            else:
                break
        if not pinned:
            failures.append(node.lineno)
    return failures


class StaticTmuxGuardTests(unittest.TestCase):
    def test_unpinned_tmux_is_rejected_with_positive_and_negative_controls(self):
        self.assertEqual(unsafe_literal_tmux_calls('subprocess.run(["tmux", "kill-server"])'), [1])
        self.assertEqual(unsafe_literal_tmux_calls('Popen(["/usr/bin/tmux", "new-session"])'), [1])
        self.assertEqual(unsafe_literal_tmux_calls('subprocess.run(["tmux", "capture-pane", "-S", "-40"])'), [1])
        self.assertEqual(unsafe_literal_tmux_calls('subprocess.run(["tmux", "-S", "/tmp/private/socket", "list-sessions"])'), [])
        self.assertEqual(unsafe_literal_tmux_calls('subprocess.run(["tmux", "-L", "private-fixture", "list-sessions"])'), [])

    def test_no_test_has_a_literal_default_server_invocation(self):
        failures = []
        for path in sorted(Path(__file__).parent.rglob("*.py")):
            for line in unsafe_literal_tmux_calls(path.read_text(encoding="utf-8")):
                failures.append(f"{path.name}:{line}")
        self.assertEqual(failures, [], "pin real tmux calls to a private -S/-L socket")


if __name__ == "__main__":
    unittest.main()
