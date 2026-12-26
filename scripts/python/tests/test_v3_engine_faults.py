"""Exercise the supervisor budgets and the worker validation-to-landing path."""
import ast
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/python"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import worktree_isolation as wti
from test_worktree_isolation import _git, _init_repo


class ToolLists(unittest.TestCase):
    def test_tool_list_may_take_60_seconds(self):
        source = (ROOT / "bin/board-supervisor.sh").read_text()
        tree = ast.parse(source.rsplit("<<'PYEOF'\n", 1)[1].split("\nPYEOF", 1)[0])
        calls = []
        constants = {}
        for node in ast.walk(tree):
            if not isinstance(node, ast.Assign):
                continue
            name = getattr(node.targets[0], "id", None)
            if name == "LANE_LIST_TIMEOUT":
                constants[name] = ast.literal_eval(node.value)
            if name in ("mcp_listing", "plugin_listing"):
                calls.append(next(k.value for k in node.value.keywords if k.arg == "timeout"))

        def slow_list(timeout):
            if timeout < 40:
                raise subprocess.TimeoutExpired("tool list", timeout)
            return "listed"

        self.assertEqual(len(calls), 3)
        for expr in calls:
            budget = constants[expr.id] if isinstance(expr, ast.Name) else ast.literal_eval(expr)
            self.assertEqual(slow_list(budget), "listed")
        self.assertEqual(constants["LANE_LIST_TIMEOUT"], 90)
        self.assertTrue(all(expr.id == "LANE_LIST_TIMEOUT" for expr in calls))


class WorkerLanding(unittest.TestCase):
    scope = ("src/",)

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name).resolve()
        self.repo = _init_repo(root)
        pool = wti.WorktreePool(self.repo, root / "pool", base_branch="v2",
                                external_work_repo=True)
        self.handle = pool.provision("TASK-2026-12-23-1200-fixture", "d-" + "a" * 32)
        self.worker = self.handle.worktree_root
        (self.worker / "src").mkdir()
        (self.repo / "src").mkdir()

    def commit(self, root, file="a", value="worker"):
        (root / "src").mkdir(exist_ok=True)
        (root / "src" / file).write_text(value)
        _git(["add", "src/" + file], cwd=root)
        _git(["commit", "-qm", value], cwd=root)

    def land(self):
        candidate = wti.validate_worker_residue(self.handle, self.scope, (), self.repo / "absent-hook")
        wti.commit_worker_residue(self.handle, self.scope, candidate=candidate)
        receipt = wti.integrate_worktree_commits(self.handle, self.scope, candidate=candidate)
        self.assertEqual(_git(["show", receipt.target_branch + ":src/a"], cwd=self.repo).stdout,
                         "worker")
        return receipt

    def test_detached_worker_that_only_moved_forward_is_accepted(self):
        _git(["checkout", "--detach", "-q"], cwd=self.worker)
        self.commit(self.worker)
        (self.worker / "src/b").write_text("pending")
        self.assertIn("src/b", self.land().integrated_paths)
        self.assertEqual(_git(["symbolic-ref", "--short", "HEAD"], cwd=self.worker).stdout.strip(),
                         self.handle.branch)

    def test_detached_worker_on_other_history_is_refused(self):
        self.commit(self.worker, "original")
        old = _git(["rev-parse", "HEAD"], cwd=self.worker).stdout
        _git(["checkout", "--detach", "-q", self.handle.base_commit], cwd=self.worker)
        self.commit(self.worker)
        with self.assertRaises(wti.WorktreeIsolationError):
            self.land()
        self.assertEqual(_git(["rev-parse", self.handle.branch], cwd=self.repo).stdout, old)

    def test_uncommitted_node_modules_link_is_ignored(self):
        self.commit(self.worker)
        for parent in (self.worker, self.worker / "src"):
            (parent / "node_modules").symlink_to(self.repo / "src")
        self.assertEqual(self.land().integrated_paths, ("src/a",))

    def test_committed_link_is_still_refused(self):
        (self.worker / "src/node_modules").symlink_to(self.repo / "src")
        _git(["add", "src/node_modules"], cwd=self.worker)
        self.commit(self.worker)
        with self.assertRaisesRegex(wti.WorktreeIsolationError, "120000"):
            self.land()

    def test_uncommitted_ordinary_link_is_refused(self):
        self.commit(self.worker)
        (self.worker / "src/build").symlink_to(self.repo / "src")
        with self.assertRaisesRegex(wti.WorktreeIsolationError, "symlink in worker output"):
            self.land()

    def test_target_changed_other_file_in_same_folder(self):
        self.commit(self.worker)
        self.commit(self.repo, "b", "target")
        receipt = self.land()
        self.assertEqual(_git(["show", receipt.target_branch + ":src/b"], cwd=self.repo).stdout,
                         "target")

    def test_target_changed_same_file(self):
        self.commit(self.worker)
        self.commit(self.repo, "a", "target")
        with self.assertRaisesRegex(wti.WorktreeIsolationError, "target write scope changed"):
            self.land()
