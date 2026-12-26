#!/bin/bash
# Nightly refresh preserves the authenticated profile. Tabs depend on Chrome's
# session restore (chrome-bootstrap.sh currently passes --restore-last-session).
# Set CHRONO_SKIP_CHROME_REFRESH=1 to retain the current browser processes.
# After the orphan sweep, a bloated persistent Chrome that launchd owns is
# restarted (launchctl kickstart -k) so it respawns with session restore:
#   CHRONO_CHROME_REFRESH_FOOTPRINT_GIB      positive float, default 2.5
#   CHRONO_CHROME_REFRESH_MIN_UPTIME_HOURS   non-negative float, default 12
set -euo pipefail

if [[ "${CHRONO_SKIP_CHROME_REFRESH:-0}" == 1 ]]; then
    echo "chrome-refresh: skipped by CHRONO_SKIP_CHROME_REFRESH=1"
    exit 0
fi

# shellcheck source-path=SCRIPTDIR source=../shared/repo-root.sh disable=SC1091
source "$(cd -- "$(dirname -- "$(readlink -f -- "${BASH_SOURCE[0]}" 2>/dev/null || printf '%s' "${BASH_SOURCE[0]}")")/.." && pwd -P)/shared/repo-root.sh"

exec python3 - "$VAULT_ROOT" <<'PY'
import json
import math
import os
from pathlib import Path
import re
import subprocess
import sys
import time

root = Path(sys.argv[1])
uid = os.getuid()
home = Path.home().resolve()
persistent_profile = (home / ".chrono/chrome-persistent-profile").resolve()
BROWSER_TOOLS = {"playwright", "chrome-devtools", "browser-use", "computer-use"}
LAUNCHD_LABEL = "com.vibesquad.chrome"
GIB = 2 ** 30


def board_browser_idle():
    # Like the other maintenance phases, consume the canonical task-id map.
    # Recheck it at each mutation boundary; unreadable/unknown means retain.
    path = root / "_state/active-tasks.json"
    def identity(stat):
        return (stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns)

    with path.open() as stream:
        before = identity(os.fstat(stream.fileno()))
        registry = json.load(stream)
        if before != identity(os.fstat(stream.fileno())) or before != identity(path.stat()):
            raise ValueError("registry changed during read")
    if not isinstance(registry, dict):
        raise ValueError("registry is not a task map")
    active = []
    for task, entry in registry.items():
        if not isinstance(entry, dict) or not isinstance(entry.get("status"), str):
            raise ValueError("registry contains an invalid task record")
        if entry["status"] == "in-flight":
            active.append((task, entry))
    if not active:
        return True
    source = json.loads((root / "model-lanes/specialist-lane-capabilities.v1.json").read_text())
    capabilities = {(entry["specialist"], entry["lane"]): entry for entry in source["entries"]}
    for task, entry in active:
        lane = entry.get("to_model")
        if lane == "codex":
            lane = "gpt-codex"
        role = capabilities.get((entry.get("specialist"), lane))
        # Global-MCP lanes can expose browser tools beyond their role map.
        if role is None or lane in {"gemini", "grok"}:
            print(f"chrome-refresh: deferred; browser access unknown for {task}")
            return False
        tools = {item["id"] for group in ("tools", "mcps") for item in role[group]}
        if tools & BROWSER_TOOLS:
            print(f"chrome-refresh: deferred; browser-capable lane in flight: {task}")
            return False
    return True


def process_table():
    result = subprocess.run(
        ["ps", "-axo", "uid=,pid=,ppid=,lstart=,command="],
        check=True, capture_output=True, text=True, timeout=15,
    )
    rows = {}
    for line in result.stdout.splitlines():
        fields = line.split(None, 8)
        if len(fields) != 9:
            raise ValueError("incomplete process census")
        owner, pid, parent = map(int, fields[:3])
        rows[pid] = (owner, parent, " ".join(fields[3:8]), fields[8])
    if not rows:
        raise ValueError("empty process census")
    return rows


def chrome_profile(row):
    """Resolved --user-data-dir of an owned Chrome root process, else None."""
    owner, _, _, command = row
    # Only browser roots, never helpers, shells containing Chrome argv, or the
    # operator's ordinary Chrome. macOS code-sign clones keep this binary tail.
    executable_roots = ("/Applications/", "/private/var/folders/", "/var/folders/",
                        str(home / "Applications") + "/",
                        str(home / "Library/Caches/ms-playwright") + "/",
                        str(home / ".cache/ms-playwright") + "/")
    if owner != uid or not command.startswith(executable_roots) or not re.match(
        r"^/[^\n]+/Contents/MacOS/(?:Google Chrome(?: for Testing)?|Chromium)(?: |$)",
        command,
    ):
        return None
    match = re.search(r"(?:^| )--user-data-dir=(.+?)(?= --|$)", command)
    if not match:
        return None
    profile = Path(match[1].strip('"\''))
    if not profile.is_absolute():
        return None
    return profile.resolve()


def mcp_chrome(row):
    profile = chrome_profile(row)
    if profile is None:
        return False
    if profile == persistent_profile or persistent_profile in profile.parents:
        return False
    if profile.parent == home / ".cache/chrome-devtools":
        return profile.name == "chrome-profile" or profile.name.startswith("chrome-profile-")
    if profile.parent in (home / ".cache/ms-playwright", home / "Library/Caches/ms-playwright"):
        return profile.name.startswith("mcp-")
    # Playwright's isolated context uses this mkdtemp prefix on macOS/Linux.
    return bool(re.fullmatch(r"playwright_chromiumdev_profile-[A-Za-z0-9_-]+", profile.name))


def orphan(row, rows):
    parent = row[1]
    # Exited parents are normally reparented to launchd/init (PID 1). Any
    # surviving non-init parent is reason to retain, even if it is not an MCP.
    return parent == 1 or (parent > 1 and parent not in rows)


def persistent_roots(census):
    # Helpers match the Chrome executable regex and carry the same
    # --user-data-dir, but only the root has no --type= argument.
    return [pid for pid, row in census.items()
            if chrome_profile(row) == persistent_profile
            and not re.search(r"(?:^| )--type=", row[3])]


def process_tree(root_pid, census):
    children = {}
    for pid, row in census.items():
        children.setdefault(row[1], []).append(pid)
    tree, queue = {root_pid}, [root_pid]
    while queue:
        for child in children.get(queue.pop(), ()):
            if child not in tree:
                tree.add(child)
                queue.append(child)
    return tree


def parse_rss(text):
    """`ps -axo pid=,rss=` text -> {pid: bytes}. Malformed lines are an error."""
    sizes = {}
    for line in text.splitlines():
        if not line.strip():
            continue
        fields = line.split()
        if len(fields) != 2 or not all(item.isdigit() for item in fields):
            raise ValueError(f"unreadable ps rss line: {line!r}")
        sizes[int(fields[0])] = int(fields[1]) * 1024
    return sizes


def parse_size(token):
    match = re.fullmatch(r"(\d+(?:\.\d+)?)([BKMGT]?)[+-]?", token)
    if not match:
        raise ValueError(f"unreadable top size: {token!r}")
    return int(float(match[1]) * 1024 ** "BKMGT".index(match[2] or "B"))


def parse_top_compressed(text):
    """`top -l 1 -stats pid,mem,cmprs` text -> {pid: compressed bytes} or None."""
    columns = None
    sizes = {}
    for line in text.splitlines():
        fields = line.split()
        if columns is None:
            if "PID" in fields and "CMPRS" in fields:
                columns = (fields.index("PID"), fields.index("CMPRS"))
            continue
        if not fields or not fields[0].isdigit() or len(fields) <= max(columns):
            continue
        try:
            sizes[int(fields[columns[0]])] = parse_size(fields[columns[1]])
        except ValueError:
            return None
    return sizes or None


def measure_footprint(tree, rss_text, top_text):
    """Return (bytes, source) for a process tree from raw ps and top text."""
    rss = parse_rss(rss_text)
    total = sum(rss.get(pid, 0) for pid in tree)
    if not any(pid in rss for pid in tree):
        raise ValueError("persistent Chrome absent from ps rss output")
    try:
        compressed = parse_top_compressed(top_text) if top_text else None
    except (ValueError, TypeError):
        compressed = None
    if compressed is None or not any(pid in compressed for pid in tree):
        return total, "rss only; top unavailable"
    return total + sum(compressed.get(pid, 0) for pid in tree), "rss+compressed"


def env_float(name, default, *, allow_zero):
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    try:
        value = float(raw)
    except ValueError:
        value = math.nan
    if not math.isfinite(value) or value < 0 or (value == 0 and not allow_zero):
        kind = "non-negative" if allow_zero else "positive"
        raise ValueError(f"invalid {name}={raw!r}; need a {kind} number")
    return value


def start_epoch(started):
    return time.mktime(time.strptime(started, "%a %b %d %H:%M:%S %Y"))


def refresh_persistent(census):
    roots = persistent_roots(census)
    if not roots:
        print("chrome-refresh: persistent Chrome not running; nothing to measure")
        return
    if len(roots) > 1:
        print(f"chrome-refresh: persistent Chrome retained; ambiguous roots {sorted(roots)}")
        return
    pid = roots[0]
    row = census[pid]
    try:
        threshold = env_float("CHRONO_CHROME_REFRESH_FOOTPRINT_GIB", 2.5, allow_zero=False)
        min_hours = env_float("CHRONO_CHROME_REFRESH_MIN_UPTIME_HOURS", 12.0, allow_zero=True)
    except ValueError as exc:
        print(f"chrome-refresh: persistent Chrome retained; {exc}")
        return
    tree = process_tree(pid, census)
    rss = subprocess.run(["ps", "-axo", "pid=,rss="], check=True, capture_output=True,
                         text=True, timeout=15).stdout
    try:
        top = subprocess.run(["top", "-l", "1", "-stats", "pid,mem,cmprs"], check=True,
                             capture_output=True, text=True, timeout=60).stdout
    except (OSError, subprocess.SubprocessError):
        top = ""
    size, source = measure_footprint(tree, rss, top)
    uptime = (time.time() - start_epoch(row[2])) / 3600
    head = (f"chrome-refresh: persistent Chrome pid={pid} "
            f"footprint={size / GIB:.2f} GiB ({source})")
    if size <= threshold * GIB:
        print(f"{head} under {threshold} GiB; left running")
        return
    over = f"{head} over {threshold} GiB, uptime {uptime:.0f} h"
    if uptime < min_hours:
        print(f"{over}; retained, younger than {min_hours:g} h minimum")
        return
    # Mutation boundary: recheck identity and board state immediately before acting.
    if process_table().get(pid) != row:
        print(f"{over}; retained changed process {pid}")
        return
    if not board_browser_idle():
        return
    target = f"gui/{uid}/{LAUNCHD_LABEL}"
    listing = subprocess.run(["launchctl", "print", target], capture_output=True,
                             text=True, timeout=15)
    owner = re.search(r"^\s*pid = (\d+)\s*$", listing.stdout, re.MULTILINE)
    if listing.returncode != 0 or not owner or int(owner[1]) != pid:
        seen = owner[1] if owner and listing.returncode == 0 else "none"
        print(f"{over}; retained, launchd does not own it ({LAUNCHD_LABEL} pid={seen})")
        return
    subprocess.run(["launchctl", "kickstart", "-k", target], check=True, timeout=30)
    print(f"{over}; kickstarted {LAUNCHD_LABEL}")


def main():
    if not board_browser_idle():
        return
    census = process_table()
    reaped = 0
    for pid, row in census.items():
        if pid <= 1 or not mcp_chrome(row) or not orphan(row, census):
            continue
        if not board_browser_idle():
            return
        current = process_table()
        # Compare uid, parent, start time AND full command to reject PID reuse.
        if current.get(pid) != row or not orphan(row, current):
            print(f"chrome-refresh: retained changed process {pid}")
            continue
        subprocess.run(["kill", "-TERM", str(pid)], check=True, timeout=15)
        reaped += 1
        print(f"chrome-refresh: sent TERM to orphan MCP Chrome pid={pid}")
    # Persistent Chrome is left alone unless it is bloated, old enough, owned by
    # launchd (which respawns it with session restore) and the board is idle.
    # The periodic sweep can reclaim code_sign_clone data after it exits.
    print(f"chrome-refresh: orphan TERM signals={reaped}")
    refresh_persistent(process_table())


try:
    main()
except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as exc:
    print(f"chrome-refresh: failed; remaining processes retained: {exc}", file=sys.stderr)
    sys.exit(1)
PY
