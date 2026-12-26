#!/usr/bin/env bash
# vs-lane-status.sh — background poller that writes tmux-consumable status
# files. Runs once as a daemon (spawned by launch-squad.sh); tmux reads the
# files via #(cat /tmp/vs-lane-*.status) in pane-border-format.
#
# Why a poller instead of per-render #() calls:
#   Fable 5 flagged this: tmux runs #() once per pane per status-interval.
#   With 5 panes × 1s refresh that's 5 req/s against the daemon. This poller
#   fetches ONCE per second and writes cached files, so tmux does zero
#   network work on each render.
set -u
if (( $# )); then
    echo "vs-lane-status.sh takes no options: it runs until it is stopped (VS_STATUS_ONCE=1 draws once)" >&2
    exit 64
fi

# shellcheck source-path=SCRIPTDIR source=../shared/repo-root.sh disable=SC1091
source "$(cd -- "$(dirname -- "$(readlink -f -- "${BASH_SOURCE[0]}" 2>/dev/null || printf '%s' "${BASH_SOURCE[0]}")")/.." && pwd -P)/shared/repo-root.sh"
# Where doctor writes its daily summary. Only the DIRECTORY is needed here; the
# token built from the summary is a Python mirror of bin/doctor-state.sh, which
# is the canonical home for that vocabulary.
#
# An inherited value wins outright -- bin/launch-squad.sh exports
# CHRONO_DOCTOR_LOG_DIR before it spawns this poller, and VAULT_ROOT can be
# pointed at a disposable tree that has no bin/ at all. Resolving the default
# is a fallback for a standalone run, and failing to resolve it costs only this
# one segment: the poller keeps polling either way.
if [[ -z "${CHRONO_DOCTOR_LOG_DIR:-}" ]]; then
    # shellcheck source-path=SCRIPTDIR source=doctor-log-home.sh disable=SC1091
    source "${VAULT_ROOT}/bin/doctor-log-home.sh" 2>/dev/null || CHRONO_DOCTOR_LOG_DIR=""
fi
PANEL_ACTIVITY_DIR="${PANEL_ACTIVITY_DIR:-${VAULT_ROOT}/_state/runtime/lane-activity}"
VIBESQUAD_STATUS_DIR="${VIBESQUAD_STATUS_DIR:-/tmp}"
VS_DAEMON_TASKS_FILE="${VS_DAEMON_TASKS_FILE:-}"
# The local web server is hidden (2026-12-23): it only ever answered an empty task
# list. Polling it is off unless VS_DAEMON_POLL=1; with it off the status bar shows
# no daemon segment at all instead of a red "daemon offline".
VS_DAEMON_POLL="${VS_DAEMON_POLL:-0}"
VS_STATUS_ONCE="${VS_STATUS_ONCE:-0}"
VS_STATUS_INTERVAL="${VS_STATUS_INTERVAL:-1}"
VS_STATUS_NOW="${VS_STATUS_NOW:-}"
VS_ORPHAN_GRACE_SECONDS="${VS_ORPHAN_GRACE_SECONDS:-30}"

if [[ -z "$VS_DAEMON_TASKS_FILE" && "$VS_DAEMON_POLL" == "1" ]]; then
    : "${VIBESQUAD_DAEMON_TOKEN:?VIBESQUAD_DAEMON_TOKEN must be exported}"
fi

FRAMES='⣷⣯⣟⡿⢿⣻⣽⣾'
FRAME_COUNT=${#FRAMES}
mkdir -p "$VIBESQUAD_STATUS_DIR"

tick=0
while :; do
    tick=$((tick + 1))
    i=$((tick % FRAME_COUNT))
    spin="${FRAMES:$i:1}"

    daemon_online=1
    if [[ "$VS_DAEMON_POLL" != "1" && -z "$VS_DAEMON_TASKS_FILE" ]]; then
        json='{"tasks":[]}'
        daemon_online=0
    elif [[ -n "$VS_DAEMON_TASKS_FILE" ]]; then
        json="$(timeout 3 /bin/cat "$VS_DAEMON_TASKS_FILE" 2>/dev/null)" || {
            json='{"tasks":[]}'
            daemon_online=0
        }
    else
        json="$(curl -sfm 3 \
            -H "Authorization: Bearer $VIBESQUAD_DAEMON_TOKEN" \
            http://127.0.0.1:9876/tasks 2>/dev/null)" || {
            json='{"tasks":[]}'
            daemon_online=0
        }
    fi

    now="${VS_STATUS_NOW:-$(date +%s)}"
    VS_DAEMON_JSON="$json" \
        VS_PROJECT_NOW="$now" \
        VS_PROJECT_SPIN="$spin" \
        VS_PROJECT_TICK="$tick" \
        VS_DAEMON_ONLINE="$daemon_online" \
        VS_DAEMON_SHOW="$([[ "$VS_DAEMON_POLL" == "1" || ( -n "$VS_DAEMON_TASKS_FILE" && -e "$VS_DAEMON_TASKS_FILE" ) ]] && echo 1 || echo 0)" \
        PANEL_ACTIVITY_DIR="$PANEL_ACTIVITY_DIR" \
        VIBESQUAD_STATUS_DIR="$VIBESQUAD_STATUS_DIR" \
        RUNTIME_MAP="${VAULT_ROOT}/shared/specialist-runtime-map.tsv" \
        CARDS_DIR="${VAULT_ROOT}/shared/cards" \
        VS_ORPHAN_GRACE_SECONDS="$VS_ORPHAN_GRACE_SECONDS" \
        CHRONO_DOCTOR_LOG_DIR="${CHRONO_DOCTOR_LOG_DIR:-}" \
        /usr/bin/python3 - <<'PY'
import json
import os
import re
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

LANES = ("chrono", "gpt-codex", "claude", "gemini", "grok")
CYAN = "#[fg=colour74]"
TEXT = "#[fg=colour252]"
DIM = "#[fg=colour240]"
AMBER = "#[fg=colour214]"
RED = "#[fg=colour167]"
RESET = "#[default]"

now = int(os.environ["VS_PROJECT_NOW"])
spin = os.environ["VS_PROJECT_SPIN"]
tick = int(os.environ["VS_PROJECT_TICK"])
daemon_online = os.environ.get("VS_DAEMON_ONLINE") == "1"
activity_root = Path(os.environ["PANEL_ACTIVITY_DIR"])
status_root = Path(os.environ["VIBESQUAD_STATUS_DIR"])
orphan_grace = int(os.environ["VS_ORPHAN_GRACE_SECONDS"])


def atomic_text(path: Path, value: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w") as handle:
            handle.write(value)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def atomic_json(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w") as handle:
            json.dump(value, handle, indent=2, sort_keys=True)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def work_types() -> set[str]:
    """Only plain labels from the first column may enter tmux markup."""
    try:
        with Path(os.environ["RUNTIME_MAP"]).open(encoding="utf-8", errors="replace") as rows:
            if next(rows, "").partition("\t")[0] != "specialist":
                return set()
            names = (row.partition("\t")[0] for row in rows)
            return {name for name in names if re.fullmatch(r"[a-z][a-z0-9-]*", name)}
    except OSError:
        return set()


allowed = work_types()


def safe_work_type(raw: object) -> str:
    return raw if isinstance(raw, str) and raw in allowed else ""


def card_label(lane: str) -> str:
    """Use the short label on the installed card when available."""
    card = Path(os.environ["CARDS_DIR"]) / f"{lane.removeprefix('gpt-')}.card"
    try:
        match = re.search(r"^short:[ \t]*([A-Za-z0-9_-]+)[ \t]*$", card.read_text(encoding="utf-8"), re.MULTILINE)
    except OSError:
        match = None
    return match[1] if match else lane


def mmss(started: object) -> str:
    try:
        start = int(float(started))
    except (TypeError, ValueError):
        return "--:--"
    if start <= 0:
        return "--:--"
    elapsed = max(0, now - start)
    return f"{elapsed // 60:02d}:{elapsed % 60:02d}"


try:
    daemon = json.loads(os.environ.get("VS_DAEMON_JSON", ""))
except json.JSONDecodeError:
    daemon = {"tasks": []}
    daemon_online = False
if not isinstance(daemon, dict):
    daemon = {"tasks": []}
    daemon_online = False


def numeric(value: object, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default

task_order = {"running": 0, "queued": 1, "done": 2}
daemon_tasks = daemon.get("tasks", [])
if not isinstance(daemon_tasks, list):
    daemon_tasks = []
daemon_by_lane: dict[str, dict] = {}
for lane in LANES:
    tasks = [
        task
        for task in daemon_tasks
        if isinstance(task, dict) and task.get("lane") == lane
    ]
    tasks.sort(key=lambda task: task_order.get(task.get("state", "idle"), 3))
    daemon_by_lane[lane] = tasks[0] if tasks else {}

active_panels: dict[str, dict] = {}
stale_panels: dict[str, dict] = {}
archive_root = activity_root / "archive"
for path in sorted(activity_root.glob("*.json")) if activity_root.exists() else []:
    try:
        record = json.loads(path.read_text())
    except (OSError, json.JSONDecodeError):
        continue
    if not isinstance(record, dict):
        continue
    if record.get("schema_version") != 1 or record.get("dispatch_kind") != "panel":
        continue
    lane = record.get("lane")
    if lane not in LANES or record.get("state") != "running":
        continue
    raw_members = record.get("members", [])
    if not isinstance(raw_members, list) or not any(
        isinstance(member, dict) and safe_work_type(member.get("specialist"))
        for member in raw_members
    ):
        continue

    deadline = record.get("deadline_at_epoch")
    try:
        definitively_orphaned = deadline is not None and now > float(deadline) + orphan_grace
    except (TypeError, ValueError):
        definitively_orphaned = False
    if definitively_orphaned:
        record["state"] = "stale"
        record["orphaned_at_epoch"] = now
        record["updated_at_epoch"] = now
        record_members = record.get("members", [])
        if not isinstance(record_members, list):
            record_members = []
        for member in record_members:
            if not isinstance(member, dict):
                continue
            if member.get("state") in {"queued", "running"}:
                member["state"] = "timed_out"
                member["ended_at_epoch"] = now
                member["detail"] = "panel activity reaped after hard deadline grace"
        try:
            atomic_json(path, record)
            archive_root.mkdir(parents=True, exist_ok=True)
            destination = archive_root / path.name
            if destination.exists():
                destination = archive_root / f"{path.stem}.orphaned-{now}.json"
            os.replace(path, destination)
        except OSError:
            pass
        continue

    try:
        updated = int(float(record.get("updated_at_epoch", 0)))
        ttl = int(float(record.get("stale_ttl_seconds", 300)))
    except (TypeError, ValueError):
        updated, ttl = 0, 300
    is_stale = updated <= 0 or now - updated > max(1, ttl)
    target = stale_panels if is_stale else active_panels
    current = target.get(lane)
    if current is None or numeric(record.get("started_at_epoch")) > numeric(current.get("started_at_epoch")):
        target[lane] = record


def allowed_members(record: dict) -> list[dict]:
    result = []
    members = record.get("members", [])
    if not isinstance(members, list):
        return result
    for member in members:
        if not isinstance(member, dict):
            continue
        name = safe_work_type(member.get("specialist"))
        if name:
            result.append({**member, "specialist": name})
    return result


def panel_detail(record: dict) -> tuple[str, int]:
    members = allowed_members(record)
    count = len(members)
    prefix = f"{CYAN}{spin} {TEXT}{mmss(record.get('started_at_epoch'))}{DIM} · panel[{count}]: "
    if count > 4:
        first = members[0]["specialist"] if members else "panel"
        return prefix + f"{CYAN}×{count} ({first} +{count - 1}){RESET}", count
    rendered = []
    for member in members:
        name = member["specialist"]
        state = member.get("state")
        if state == "done":
            rendered.append(f"{DIM}{name}✓")
        elif state == "timed_out":
            rendered.append(f"{AMBER}{name}")
        elif state == "failed":
            rendered.append(f"{RED}{name}")
        elif state == "refused":
            rendered.append(f"{AMBER}{name}")
        else:
            rendered.append(f"{CYAN}{name}")
    return prefix + " ".join(rendered) + RESET, count


active_tokens = []
stale_tokens = []
swarm_members = 0
for lane in LANES:
    panel = active_panels.get(lane)
    stale = stale_panels.get(lane)
    daemon_task = daemon_by_lane[lane]
    daemon_state = daemon_task.get("state", "idle")

    if panel:
        detail, count = panel_detail(panel)
        atomic_text(status_root / f"vs-lane-{lane}.status", detail)
        active_tokens.append(
            f"{TEXT}{lane} {CYAN}{spin} {TEXT}{mmss(panel.get('started_at_epoch'))} ×{count}{RESET}"
        )
        swarm_members += count
        continue

    if stale:
        members = allowed_members(stale)
        stale_detail = f"{AMBER}stale · panel[{len(members)}]{RESET}"
        atomic_text(status_root / f"vs-lane-{lane}.status", stale_detail)
        stale_tokens.append(f"{AMBER}{lane} stale{RESET}")
        continue
    if not daemon_online and os.environ.get("VS_DAEMON_SHOW") == "1":
        # Preserve the last daemon-derived lane capsule exactly as the original
        # poller did during an outage. Local panel/stale projections above still
        # render because their source of truth does not depend on the daemon.
        continue
    elif daemon_state == "running":
        atomic_text(
            status_root / f"vs-lane-{lane}.status",
            f"{CYAN}{spin} {TEXT}{mmss(daemon_task.get('started_at_epoch'))}{RESET}",
        )
    elif daemon_state == "queued":
        atomic_text(status_root / f"vs-lane-{lane}.status", f"{AMBER}◐ queued{RESET}")
    elif daemon_state == "done":
        atomic_text(status_root / f"vs-lane-{lane}.status", f"{CYAN}● done{RESET}")
    else:
        atomic_text(status_root / f"vs-lane-{lane}.status", f"{DIM}· idle{RESET}")

    if daemon_state == "running":
        work_type = safe_work_type(daemon_task.get("specialist"))
        suffix = f" · {work_type}" if work_type else ""
        active_tokens.append(
            f"{TEXT}{card_label(lane)}{suffix} {CYAN}{spin} {TEXT}{mmss(daemon_task.get('started_at_epoch'))}{RESET}"
        )
    elif daemon_state == "queued":
        active_tokens.append(f"{AMBER}{lane} queued{RESET}")

if active_tokens or stale_tokens:
    swarm = f"{DIM} · {RESET}".join(active_tokens + stale_tokens)
    if swarm_members:
        swarm += f" {DIM}· {AMBER}⚡SWARM ×{swarm_members}{RESET}"
else:
    clocks = "◴◷◶◵"
    clock_index = ((tick * 2) // 3) % len(clocks)
    breathe = (240, 245, 74, 245)[clock_index]
    swarm = f"#[fg=colour{breathe}]{clocks[clock_index]} chrono{RESET}"

# bin/vs-board-dashboard.py writes this file too, once a second, with the lanes
# at work. Board jobs are invisible here, so an idle clock must not replace its line
# while the board is being drawn.
swarm_path = status_root / "vs-swarm.status"
try:
    board_is_fresh = time.time() - swarm_path.stat().st_mtime < 5
except OSError:
    board_is_fresh = False
if active_tokens or stale_tokens or not board_is_fresh:
    atomic_text(swarm_path, swarm)
daemon_status = f"{CYAN}● daemon{RESET}" if daemon_online else f"{RED}● daemon offline{RESET}"
if os.environ.get("VS_DAEMON_SHOW") != "1":
    daemon_status = ""  # the local web server is hidden: no segment, not a red "offline"
atomic_text(status_root / "vs-daemon.status", daemon_status)


# --- doctor token ----------------------------------------------------------
# MIRROR of doctor_state() in bin/doctor-state.sh, which is the canonical home
# for this vocabulary (issues:N / warn:N / healthy / no reading). It is mirrored
# rather than called because this block runs once a second: shelling out would
# re-add the jq + subshell spawns that moving the doctor segment off the tmux
# render path exists to remove. scripts/python/tests/test_doctor_status_token.py
# runs both against the same fixtures and fails if they disagree.
#
# The status bar used to render all five doctor counters --
# `pass:24 failure:1 could-not-run:1 not-applicable:0 warnings:3`, 68 of 163
# columns, in the brightest colour on the bar -- for a value that changes once a
# day, including a `not-applicable:0` that is a permanent zero.
def doctor_token() -> str:
    """(text, colour) collapsed to one pre-formatted tmux segment."""
    log_dir = os.environ.get("CHRONO_DOCTOR_LOG_DIR", "")
    if not log_dir:
        return f"{DIM}doctor:?{RESET}"
    # UTC, because bin/doctor.sh names the file with UTC.
    today = datetime.fromtimestamp(now, timezone.utc).strftime("%Y-%m-%d")
    summary = Path(log_dir) / f"{today}-summary.json"
    try:
        payload = json.loads(summary.read_text())
    except (OSError, ValueError):
        # No summary for today, or one that cannot be parsed. Neither is
        # evidence of health, so neither may render as `healthy`.
        return f"{DIM}doctor:?{RESET}"
    if not isinstance(payload, dict):
        return f"{DIM}doctor:?{RESET}"

    def count(key: str) -> int:
        # Mirror the canonical shell EXACTLY by mirroring its two steps: render
        # the value the way jq's `tostring` does, then accept only ^[0-9]+$.
        # Parallel-but-different logic is how the two copies drift -- `int(True)`
        # is 1 and `int(3.5)` is 3, but jq renders those as "true" and "3.5",
        # which the digit check rejects.
        raw = payload.get(key, 0)
        if raw is None:
            raw = 0
        if isinstance(raw, bool):
            rendered = "true" if raw else "false"
        elif isinstance(raw, float):
            rendered = str(int(raw)) if raw.is_integer() else repr(raw)
        elif isinstance(raw, int):
            rendered = str(raw)
        elif isinstance(raw, str):
            rendered = raw
        else:
            rendered = json.dumps(raw, separators=(",", ":"))
        if not re.fullmatch(r"[0-9]+", rendered):
            return 0
        return int(rendered, 10)

    issues = count("issue_count")
    if issues:
        # The ONLY amber on the bar. A healthy system does not shout.
        return f"{AMBER}issues:{issues}{RESET}"
    warnings = count("warning_count")
    if warnings:
        return f"{TEXT}warn:{warnings}{RESET}"
    return f"{DIM}healthy{RESET}"


atomic_text(status_root / "vs-doctor.status", doctor_token())
PY

    if [[ "$VS_STATUS_ONCE" == "1" ]]; then
        break
    fi
    sleep "$VS_STATUS_INTERVAL"
done
