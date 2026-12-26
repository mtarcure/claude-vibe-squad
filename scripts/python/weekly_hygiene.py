#!/usr/bin/env python3
"""Weekly disk hygiene: rescue-copy and lane-branch census, guarded prune.

Default is READ-ONLY (``--plan``). Pruning is a held category (``cleanup`` and
``delete`` in CLAUDE.md rule 6), so ``--apply`` refuses unless the operator's
approval marker exists, and it never decides WHAT to delete from age or status:

* Rescue copies (``_state/rescued-worker-artifacts/<TASK>``) may be the only
  surviving work product (operator 2026-09-30, repeated in
  ``disk_hygiene.sweep_rescued``). They are removed only when named in an
  explicit ``--rescue-prune-list`` file, never when in the KEEP set, and never
  while the live-reference census still references the task.
* Lane branches (``worktree/*``, ``board/*``) that no worktree has checked out
  and no live task references are first written to a git bundle, the bundle is
  verified to carry every ref tip, and only then are the refs deleted. A branch
  whose task cannot be parsed or is still referenced is retained.
* Worktrees stay with ``bin/prune-board-worktrees.sh`` (the one reaper).

Approval marker: ``_state/weekly-hygiene.approved`` (non-empty). Chrono writes
it after the operator approves the cleanup; remove it to withdraw approval.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from typing import Iterable, Protocol

KEEP_RESCUE = frozenset({"TASK-2026-11-07-1035-1f3ad185", "TASK-2026-10-30-1642-a0fd703a"})
# for-each-ref matches a bare prefix "up to a slash", so these cover every depth
# beneath them (worktree/<task>/<attempt> is two levels; a "/*" glob is one).
BRANCH_PATTERNS = ("worktree", "board")
TASK_RE = re.compile(r"TASK-[A-Za-z0-9_-]+")
APPROVAL_MARKER = "_state/weekly-hygiene.approved"
RESCUE_REL = "_state/rescued-worker-artifacts"
BUNDLE_REL = "_state/branch-bundles"


class References(Protocol):
    def snapshot(self) -> object: ...
    def unreferenced(self, task: str) -> bool: ...


class Refused(RuntimeError):
    """A failed safety check; the target is retained."""


def _git(repo: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    result = subprocess.run(["git", "-C", str(repo), *args], capture_output=True,
                            text=True, check=False, timeout=300)
    if check and result.returncode:
        raise Refused(f"git {' '.join(args[:2])} failed in {repo}: {result.stderr.strip()}")
    return result


def tree_bytes(path: Path) -> int:
    total = 0
    for current, dirs, files in os.walk(path, followlinks=False):
        for name in (*files, *dirs):
            try:
                total += os.lstat(os.path.join(current, name)).st_size
            except OSError:
                pass
    return total


def live_references(root: Path) -> References:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from disk_hygiene import LiveReferences  # raises Retained on an unreadable census

    references = LiveReferences(root)
    references.snapshot()
    return references


def plan_rescue(root: Path, references: References) -> dict:
    pool = root / RESCUE_REL
    entries = sorted(p for p in pool.iterdir()) if pool.is_dir() else []
    rows, total = [], 0
    for entry in entries:
        size = tree_bytes(entry) if entry.is_dir() and not entry.is_symlink() else 0
        total += size
        rows.append({"task": entry.name, "bytes": size,
                     "kept": entry.name in KEEP_RESCUE,
                     "live": bool(TASK_RE.fullmatch(entry.name)) and not references.unreferenced(entry.name)})
    return {"pool": str(pool), "count": len(rows), "bytes": total,
            "keep": sorted(KEEP_RESCUE),
            "keep_present": {name: (pool / name).is_dir() for name in sorted(KEEP_RESCUE)},
            "entries": rows}


def checked_out_branches(repo: Path) -> set[str]:
    listing = _git(repo, "worktree", "list", "--porcelain").stdout
    return {line.split(" ", 1)[1].removeprefix("refs/heads/")
            for line in listing.splitlines() if line.startswith("branch ")}


def plan_branches(repo: Path, references: References | None) -> dict:
    # Work-repository lane branches carry squad TASK ids, so pass the squad's census
    # for every repository; None disables the live check (tests only).
    held = checked_out_branches(repo)
    out = {"repo": str(repo), "candidates": [], "retained": []}
    for pattern in BRANCH_PATTERNS:
        listing = _git(repo, "for-each-ref", "--format=%(refname:short) %(objectname)",
                       f"refs/heads/{pattern}").stdout
        for line in listing.splitlines():
            name, oid = line.rsplit(" ", 1)
            task = TASK_RE.search(name)
            if name in held:
                reason = "checked out in a worktree"
            elif task is None:
                reason = "task id not parseable"
            elif references is not None and not references.unreferenced(task.group(0)):
                reason = "task still referenced"
            else:
                out["candidates"].append({"branch": name, "oid": oid})
                continue
            out["retained"].append({"branch": name, "reason": reason})
    return out


def bundle_and_prune(repo: Path, candidates: list[dict], bundle: Path) -> dict:
    """Bundle every candidate, verify the tips are inside, then delete the refs."""
    if not candidates:
        return {"bundled": 0, "deleted": 0, "bundle": None}
    bundle.parent.mkdir(parents=True, exist_ok=True)
    if bundle.exists():
        raise Refused(f"bundle already exists, refusing to overwrite: {bundle}")
    refs = [f"refs/heads/{c['branch']}" for c in candidates]
    _git(repo, "bundle", "create", str(bundle), *refs)
    _git(repo, "bundle", "verify", str(bundle))
    heads = _git(repo, "bundle", "list-heads", str(bundle)).stdout
    bundled = {line.split()[1]: line.split()[0] for line in heads.splitlines() if line.strip()}
    deleted = 0
    for candidate in candidates:
        ref = f"refs/heads/{candidate['branch']}"
        if bundled.get(ref) != candidate["oid"]:
            raise Refused(f"bundle does not carry {ref} at {candidate['oid']}; no refs deleted past this point")
        # The old-value argument makes a concurrently advanced branch survive.
        _git(repo, "update-ref", "-d", ref, candidate["oid"])
        deleted += 1
    return {"bundled": len(refs), "deleted": deleted, "bundle": str(bundle)}


def prune_rescue(root: Path, names: Iterable[str], references: References) -> dict:
    pool = (root / RESCUE_REL).resolve()
    removed, retained = [], []
    for name in names:
        path = pool / name
        reason = None
        if not TASK_RE.fullmatch(name):
            reason = "not a task directory name"
        elif name in KEEP_RESCUE:
            reason = "in the keep set"
        elif path.is_symlink() or not path.is_dir():
            reason = "missing or not a plain directory"
        elif path.resolve().parent != pool:
            reason = "escapes the rescue pool"
        elif not references.unreferenced(name):
            reason = "task still referenced"
        if reason:
            retained.append({"task": name, "reason": reason})
            continue
        shutil.rmtree(path)
        removed.append(name)
    return {"removed": removed, "retained": retained}


def read_list(path: Path) -> list[str]:
    names = [line.strip() for line in path.read_text().splitlines()
             if line.strip() and not line.lstrip().startswith("#")]
    return list(dict.fromkeys(names))


def main(argv: list[str] | None = None, *, root: Path | None = None,
         references: References | None = None, today: dt.date | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--apply", action="store_true", help="prune (needs the approval marker)")
    parser.add_argument("--repo", action="append", default=None,
                        help="extra git repository whose lane branches are swept (repeatable)")
    parser.add_argument("--rescue-prune-list", type=Path,
                        help="file of exact TASK ids to remove from the rescue pool")
    args = parser.parse_args(argv)
    root = (root or Path(os.environ.get("VAULT_ROOT", Path.cwd()))).resolve()
    stamp = (today or dt.date.today()).isoformat()
    references = references or live_references(root)

    repos = [root, *(Path(p).resolve() for p in (args.repo or []))]
    report = {"mode": "apply" if args.apply else "plan",
              "rescue": plan_rescue(root, references),
              "branches": [plan_branches(repo, references) for repo in repos]}
    missing = [n for n, ok in report["rescue"]["keep_present"].items() if not ok]
    if missing:
        report["warning"] = f"keep-set copies not found in the pool: {missing}"

    if args.apply:
        marker = root / APPROVAL_MARKER
        if not marker.is_file() or not marker.read_text().strip():
            print(json.dumps(report | {"error": f"refused: operator approval marker {APPROVAL_MARKER} is absent or empty"}, indent=2))
            return 3
        report["applied"] = {"branches": [
            bundle_and_prune(Path(b["repo"]), b["candidates"],
                             root / BUNDLE_REL / f"{Path(b['repo']).name}-{stamp}.bundle")
            for b in report["branches"]]}
        if args.rescue_prune_list:
            report["applied"]["rescue"] = prune_rescue(
                root, read_list(args.rescue_prune_list), references)
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Refused as exc:
        print(f"weekly-hygiene: {exc}", file=sys.stderr)
        raise SystemExit(1)
