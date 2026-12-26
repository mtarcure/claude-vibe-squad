"""Run the sender's real conflict check without dispatch or host admission."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_artifact_locator import init_product

ROOT = Path(__file__).resolve().parents[3]


class WriteScopeConflicts(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.squad = self.root / "squad"
        self.squad.mkdir()
        self.product = self.root / "product one"
        init_product(self.product)
        self.alias = self.root / "alias"
        self.alias.symlink_to(self.product, target_is_directory=True)

    def check_scope(self, active, new, old_scope="hello.txt", new_scope="hello.txt"):
        registry = self.squad / "active-tasks.json"
        registry.write_text(json.dumps({"TASK-first": {
            "status": "in-flight", "write_scope": [old_scope],
            "work_repo_root": str(active) if active else None,
        }}))
        fields = {"work_repo": json.dumps(str(new))} if new else {}
        sender = (ROOT / "bin/send-task.sh").read_text()
        start = sender.index("# ── ITEM 5: write_scope conflict detection")
        end = sender.index("\nassemble_dispatch_packet", start)
        script = """set -eu
die() { echo "$*" >&2; exit 1; }
info() { echo "$*"; }
""" + sender[start:end]
        helper = self.squad / "bin/registry-reconciler.sh"
        helper.parent.mkdir()
        helper.write_text("#!/bin/sh\nexit 0\n")
        helper.chmod(0o700)
        return subprocess.run(
            ["/bin/bash", "-c", script], capture_output=True, text=True, timeout=10,
            env=dict(os.environ, SQUAD_CODE_ROOT=str(ROOT), VAULT_ROOT=str(self.squad),
                     TASK_ID="TASK-second", ACTIVE_REGISTRY=str(registry),
                     WRITE_SCOPE_JSON=json.dumps([new_scope]),
                     TASK_FRONTMATTER_JSON=json.dumps({"fields": fields})))

    def test_same_path_in_two_projects_is_clear(self):
        other = self.root / "other"
        init_product(other)
        result = self.check_scope(other, self.product)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("no conflicts", result.stdout)

    def test_same_path_in_one_project_conflicts(self):
        result = self.check_scope(self.product, self.alias)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("CONFLICT: hello.txt overlaps", result.stderr)

    def test_folder_over_file_in_one_project_conflicts(self):
        result = self.check_scope(self.product, self.product, "src/hello.txt", "src/")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("CONFLICT: src/ overlaps", result.stderr)

    def test_two_jobs_in_the_squad_itself_conflict(self):
        result = self.check_scope(None, None)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("CONFLICT: hello.txt overlaps", result.stderr)
