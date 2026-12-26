#!/usr/bin/env python3
"""Q6: weekly hygiene plans read-only and prunes only what is approved and named.

Everything here runs on temporary roots and temporary git repositories. Task ids
and branch names are synthetic; nothing touches the real rescue pool or refs.
"""

from __future__ import annotations

import contextlib
import datetime as dt
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import weekly_hygiene as wh  # noqa: E402

KEEP_A, KEEP_B = sorted(wh.KEEP_RESCUE)
TODAY = dt.date(2026, 11, 8)


class FakeReferences:
    def __init__(self, live=()):
        self.live = set(live)

    def snapshot(self):
        return {}

    def unreferenced(self, task: str) -> bool:
        return task not in self.live


def git(repo: Path, *args: str) -> str:
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True,
                          check=True, env=env).stdout.strip()


def snapshot(root: Path) -> dict[str, int]:
    return {str(p.relative_to(root)): p.stat().st_size for p in sorted(root.rglob("*"))
            if p.is_file() and ".git" not in p.parts}


class Harness(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(prefix="weekly-hygiene-")
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name) / "squad"
        self.pool = self.root / "_state/rescued-worker-artifacts"
        for name in (KEEP_A, KEEP_B, "TASK-2026-11-06-0001-aaaaaaaa", "TASK-2026-11-06-0002-bbbbbbbb",
                     "TASK-2026-11-06-0003-cccccccc"):
            (self.pool / name).mkdir(parents=True)
            (self.pool / name / "report.md").write_text(f"work product of {name}\n")
        self.root.mkdir(exist_ok=True)
        git(self.root, "init", "-q", "-b", "main")
        git(self.root, "config", "user.email", "t@example.invalid")
        git(self.root, "config", "user.name", "t")
        (self.root / "README.md").write_text("x\n")
        git(self.root, "add", "README.md")
        git(self.root, "commit", "-qm", "base")
        self.branches = {}
        for name in ("worktree/TASK-2026-11-06-0001-aaaaaaaa/d-1", "board/TASK-2026-11-06-0002-bbbbbbbb",
                     "worktree/TASK-2026-11-06-0003-cccccccc/d-3", "worktree/no-task-id-here"):
            git(self.root, "branch", name)
            self.branches[name] = git(self.root, "rev-parse", name)

    def run_main(self, *args: str, live=()) -> tuple[int, dict]:
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = wh.main(list(args), root=self.root, references=FakeReferences(live), today=TODAY)
        return code, json.loads(out.getvalue())

    def approve(self) -> None:
        (self.root / wh.APPROVAL_MARKER).write_text("operator approved cleanup 2026-11-08\n")


class PlanTests(Harness):
    def test_plan_is_read_only_and_reports_counts(self) -> None:
        before = snapshot(self.root)
        refs_before = git(self.root, "for-each-ref")
        code, report = self.run_main()
        self.assertEqual(code, 0)
        self.assertEqual(report["mode"], "plan")
        self.assertEqual(report["rescue"]["count"], 5)
        self.assertEqual(report["rescue"]["keep_present"], {KEEP_B: True, KEEP_A: True})
        self.assertEqual(len(report["branches"][0]["candidates"]), 3)
        self.assertEqual([r["reason"] for r in report["branches"][0]["retained"]], ["task id not parseable"])
        self.assertEqual(snapshot(self.root), before)
        self.assertEqual(git(self.root, "for-each-ref"), refs_before)

    def test_checked_out_and_referenced_branches_are_retained(self) -> None:
        wt = Path(self.tmp.name) / "wt"
        git(self.root, "worktree", "add", "-q", str(wt), "worktree/TASK-2026-11-06-0001-aaaaaaaa/d-1")
        _code, report = self.run_main(live={"TASK-2026-11-06-0002-bbbbbbbb"})
        reasons = {r["branch"]: r["reason"] for r in report["branches"][0]["retained"]}
        self.assertEqual(reasons["worktree/TASK-2026-11-06-0001-aaaaaaaa/d-1"], "checked out in a worktree")
        self.assertEqual(reasons["board/TASK-2026-11-06-0002-bbbbbbbb"], "task still referenced")
        self.assertEqual([c["branch"] for c in report["branches"][0]["candidates"]],
                         ["worktree/TASK-2026-11-06-0003-cccccccc/d-3"])


class WorkRepoTests(Harness):
    def test_a_work_repository_branch_of_a_live_task_is_retained(self) -> None:
        work = Path(self.tmp.name) / "work"
        work.mkdir()
        git(work, "init", "-q", "-b", "main")
        git(work, "config", "user.email", "t@example.invalid")
        git(work, "config", "user.name", "t")
        (work / "a.txt").write_text("a\n")
        git(work, "add", "a.txt")
        git(work, "commit", "-qm", "base")
        git(work, "branch", "board/TASK-2026-11-06-0001-aaaaaaaa")
        git(work, "branch", "board/TASK-2026-11-06-0003-cccccccc")
        _code, report = self.run_main("--repo", str(work), live={"TASK-2026-11-06-0001-aaaaaaaa"})
        mine = next(b for b in report["branches"] if b["repo"] == str(work.resolve()))
        self.assertEqual([c["branch"] for c in mine["candidates"]], ["board/TASK-2026-11-06-0003-cccccccc"])
        self.assertEqual([(r["branch"], r["reason"]) for r in mine["retained"]],
                         [("board/TASK-2026-11-06-0001-aaaaaaaa", "task still referenced")])


class ApplyTests(Harness):
    def test_apply_without_the_operator_marker_deletes_nothing(self) -> None:
        refs_before = git(self.root, "for-each-ref")
        listing = self.root / "list.txt"
        listing.write_text("TASK-2026-11-06-0001-aaaaaaaa\n")
        for marker_text in (None, "   \n"):
            with self.subTest(marker=marker_text):
                marker = self.root / wh.APPROVAL_MARKER
                if marker_text is not None:
                    marker.write_text(marker_text)
                code, report = self.run_main("--apply", "--rescue-prune-list", str(listing))
                self.assertEqual(code, 3)
                self.assertIn("approval marker", report["error"])
                self.assertEqual(git(self.root, "for-each-ref"), refs_before)
                self.assertTrue((self.pool / "TASK-2026-11-06-0001-aaaaaaaa").is_dir())

    def test_apply_bundles_verifies_then_deletes_and_the_bundle_restores_the_branches(self) -> None:
        self.approve()
        code, report = self.run_main("--apply")
        self.assertEqual(code, 0)
        applied = report["applied"]["branches"][0]
        self.assertEqual((applied["bundled"], applied["deleted"]), (3, 3))
        bundle = Path(applied["bundle"])
        self.assertEqual(bundle.name, "squad-2026-11-08.bundle")
        gone = git(self.root, "for-each-ref", "refs/heads/worktree", "refs/heads/board")
        self.assertEqual(gone.count("\n") + 1, 1)  # only the unparseable branch remains
        # Positive control: the deleted tips are recoverable from the bundle.
        restore = Path(self.tmp.name) / "restore"
        git(Path(self.tmp.name), "init", "-q", str(restore))
        git(restore, "fetch", "-q", str(bundle), "+refs/heads/*:refs/heads/*")
        for name, oid in self.branches.items():
            if "no-task-id" not in name:
                self.assertEqual(git(restore, "rev-parse", name), oid)

    def test_a_bundle_that_does_not_carry_a_tip_deletes_nothing_past_the_mismatch(self) -> None:
        bad = [{"branch": "board/TASK-2026-11-06-0002-bbbbbbbb", "oid": "0" * 40}]
        with self.assertRaises(wh.Refused):
            wh.bundle_and_prune(self.root, bad, self.root / "_state/branch-bundles/x.bundle")
        self.assertEqual(git(self.root, "rev-parse", "board/TASK-2026-11-06-0002-bbbbbbbb"),
                         self.branches["board/TASK-2026-11-06-0002-bbbbbbbb"])

    def test_an_existing_bundle_is_never_overwritten(self) -> None:
        self.approve()
        self.run_main("--apply")
        git(self.root, "branch", "worktree/TASK-2026-11-06-0009-dddddddd/d-9")
        with self.assertRaises(wh.Refused):
            with contextlib.redirect_stdout(io.StringIO()):
                wh.main(["--apply"], root=self.root, references=FakeReferences(), today=TODAY)
        self.assertTrue(git(self.root, "rev-parse", "worktree/TASK-2026-11-06-0009-dddddddd/d-9"))

    def test_rescue_prune_removes_only_listed_unreferenced_non_kept_copies(self) -> None:
        self.approve()
        outside = Path(self.tmp.name) / "outside"
        outside.mkdir()
        (outside / "precious.txt").write_text("not mine\n")
        (self.pool / "TASK-2026-11-06-0004-linklink").symlink_to(outside)
        listing = self.root / "list.txt"
        listing.write_text("\n".join([
            "# approved by the operator",
            "TASK-2026-11-06-0001-aaaaaaaa",   # prunable
            "TASK-2026-11-06-0002-bbbbbbbb",   # live -> retained
            KEEP_A, KEEP_B,                    # keep set -> retained
            "TASK-2026-11-06-0004-linklink",   # symlink -> retained
            "../escape",                       # not a task name -> retained
            "TASK-2026-11-06-0099-missing0",   # absent -> retained
        ]) + "\n")
        code, report = self.run_main("--apply", "--rescue-prune-list", str(listing),
                                     live={"TASK-2026-11-06-0002-bbbbbbbb"})
        self.assertEqual(code, 0)
        result = report["applied"]["rescue"]
        self.assertEqual(result["removed"], ["TASK-2026-11-06-0001-aaaaaaaa"])
        self.assertEqual({r["task"]: r["reason"] for r in result["retained"]}, {
            "TASK-2026-11-06-0002-bbbbbbbb": "task still referenced",
            KEEP_A: "in the keep set", KEEP_B: "in the keep set",
            "TASK-2026-11-06-0004-linklink": "missing or not a plain directory",
            "../escape": "not a task directory name",
            "TASK-2026-11-06-0099-missing0": "missing or not a plain directory",
        })
        self.assertFalse((self.pool / "TASK-2026-11-06-0001-aaaaaaaa").exists())
        self.assertTrue((self.pool / KEEP_A / "report.md").is_file())
        self.assertTrue((self.pool / KEEP_B / "report.md").is_file())
        self.assertTrue((self.pool / "TASK-2026-11-06-0003-cccccccc").is_dir())  # unlisted: untouched
        self.assertTrue((outside / "precious.txt").is_file())

    def test_no_list_means_no_rescue_copy_is_ever_removed(self) -> None:
        # The 2026-09-30 operator rule: age or status never expires a rescue copy.
        self.approve()
        before = sorted(p.name for p in self.pool.iterdir())
        self.run_main("--apply")
        self.assertEqual(sorted(p.name for p in self.pool.iterdir()), before)


if __name__ == "__main__":
    unittest.main()
