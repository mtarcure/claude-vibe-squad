#!/usr/bin/env bash
# Existing watcher timer owns scheduling. --check is read-only; --periodic and
# --task-id use the preservation-first pruner, never a second worktree reaper.
set -euo pipefail
# shellcheck source-path=SCRIPTDIR source=../shared/repo-root.sh disable=SC1091
source "$(cd -- "$(dirname -- "$(readlink -f -- "${BASH_SOURCE[0]}" 2>/dev/null || printf '%s' "${BASH_SOURCE[0]}")")/.." && pwd -P)/shared/repo-root.sh"
cd "$VAULT_ROOT"

# Operator pause switch: while this file exists, the automatic periodic sweep
# deletes nothing. Manual --plan/--check still run so the survey stays visible.
if [[ " $* " == *" --periodic "* && -e "_state/disk-hygiene.paused" ]]; then
    echo "disk-hygiene: periodic sweep paused ($(head -1 _state/disk-hygiene.paused 2>/dev/null))"
    exit 0
fi

python3 - "$@" <<'PY'
import argparse
import fcntl
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time

parser = argparse.ArgumentParser(description="Board disk headroom and guarded cleanup")
mode = parser.add_mutually_exclusive_group(required=True)
mode.add_argument("--check", action="store_true")
mode.add_argument("--periodic", action="store_true")
mode.add_argument("--task-id")
# Disk step of the clean-up skill: survey (dry-run, default), Tier 1, Tier 1+2. Never Tier 3.
mode.add_argument("--plan", action="store_true")
mode.add_argument("--apply-safe", dest="apply_safe", action="store_true")
mode.add_argument("--apply-preserve", dest="apply_preserve", action="store_true")
parser.add_argument("--now", action="store_true", help="bypass periodic cadence only; keep all safety guards")
args = parser.parse_args()
if args.now and not args.periodic:
    parser.error("--now requires --periodic")
root = Path(os.environ.get("VAULT_ROOT", Path.cwd())).resolve()
state = root / "_state"
sys.path.insert(0, str(root / "scripts/python"))
from disk_hygiene import (DISK_CLEAN_BELOW, DISK_PAUSE_BELOW, DISK_TARGET, cleanup_plan,
                          disk_report, run_safe_sweep)

if args.plan:
    raise SystemExit(cleanup_plan(root, "plan"))
if args.apply_safe:
    raise SystemExit(cleanup_plan(root, "apply-safe"))
if args.apply_preserve:
    raise SystemExit(cleanup_plan(root, "apply-preserve"))

interval = 30 * 60
GIB = 2**30
stamp = state / "disk-hygiene.json"


def remembered():
    try:
        return dict(json.loads(stamp.read_text()))
    except (OSError, ValueError, TypeError):
        return {}


def remember(**news):
    temporary = stamp.with_suffix(f".tmp.{os.getpid()}")
    with temporary.open("w") as stream:
        json.dump({**remembered(), **news}, stream)
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(temporary, stamp)


def free_bytes():
    volume = Path("/System/Volumes/Data")
    if os.environ.get("SQUAD_TEST_ISOLATION") == "1" or not volume.is_dir():
        volume = root
    return shutil.disk_usage(volume).free


def check_disk():
    free = free_bytes()
    told = remembered().get("told_free")  # free bytes in the last notice Chrono got
    if args.periodic and told is not None:
        if free >= DISK_TARGET:
            remember(told_free=None)
        elif told < DISK_PAUSE_BELOW <= free:
            told = DISK_PAUSE_BELOW  # out of the pause: the next fall under the line counts again
            remember(told_free=told)
    if free >= DISK_CLEAN_BELOW:
        print(f"disk: {free / GIB:.1f} GiB free (cleaning starts below {DISK_CLEAN_BELOW // GIB} GiB, "
              f"new work pauses below {DISK_PAUSE_BELOW // GIB} GiB)")
        return 0
    detail = disk_report(root)
    action = (f"NEW WORK IS PAUSED until more than {DISK_PAUSE_BELOW // GIB} GiB is free"
              if free < DISK_PAUSE_BELOW else "cleaning runs now")
    print(f"[vibesquad] DISK WARNING: {free / GIB:.1f} GiB free, below {DISK_CLEAN_BELOW // GIB} GiB; "
          f"{action} (goal {DISK_TARGET // GIB} GiB); {detail}", flush=True)
    if args.periodic and (told is None or free <= told - 5 * GIB or free < DISK_PAUSE_BELOW <= told):
        notice = f"[vibesquad] Disk: {free / GIB:.1f} GB free. " + (
            f"New work waits until more than {DISK_PAUSE_BELOW // GIB} GB are free. The cleaner has started."
            if free < DISK_PAUSE_BELOW else "The cleaner has started, nothing for you to do.")
        try:
            result = subprocess.run(["bash", str(root / "bin/outbox-watcher.sh"),
                                     "--notify-once", f"disk-low:{time.time()}", notice], timeout=40)
            notified = result.returncode == 0
        except (OSError, subprocess.TimeoutExpired):
            notified = False
        if notified:
            remember(told_free=free)
        else:
            print("disk warning remains in watcher log; pane notification unavailable", flush=True)
    return 3  # warning, not a failed measurement


if args.task_id:
    raise SystemExit(subprocess.call(["bash", "bin/prune-board-worktrees.sh", "--apply",
                                     "--task-id", args.task_id]))

def measured_check():
    try:
        return check_disk()
    except (OSError, subprocess.TimeoutExpired) as exc:
        print(f"disk headroom UNKNOWN: {exc}")
        return 2


if args.check:
    raise SystemExit(measured_check())

state.mkdir(exist_ok=True)
with (state / "disk-hygiene.lock").open("a") as lock:
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        measured_check()
        raise SystemExit(0)
    try:
        last_run = float(remembered()["last_success"])
    except (ValueError, KeyError, TypeError):
        last_run = 0
    now = time.time()
    # Under the clean threshold the 30-minute cooldown is ignored: every tick cleans.
    if not args.now and 0 <= now - last_run < interval and free_bytes() >= DISK_CLEAN_BELOW:
        measured_check()
        raise SystemExit(0)
    # Operator 2026-09-30: safe regenerable pools sweep by default. The rescue
    # archive and unrecognised/user files remain alert-only. This same Tier-1
    # board sweep backs the explicit `--apply-safe` skill path (one home).
    sweep_status = run_safe_sweep(root)
    check_status = measured_check()  # Alert on the data volume AFTER all sweeps.
    status = sweep_status or (2 if check_status == 2 else 0)
    if status == 0:
        remember(last_success=now)
    raise SystemExit(status)
PY
