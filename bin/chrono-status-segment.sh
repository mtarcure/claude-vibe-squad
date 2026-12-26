#!/bin/bash
# Print a tmux-formatted Chrono controller badge.

set -uo pipefail

# shellcheck source-path=SCRIPTDIR source=../shared/repo-root.sh disable=SC1091
source "$(cd -- "$(dirname -- "$(readlink -f -- "${BASH_SOURCE[0]}" 2>/dev/null || printf '%s' "${BASH_SOURCE[0]}")")/.." && pwd -P)/shared/repo-root.sh"

# shellcheck source=doctor-log-home.sh disable=SC1091
source "${VAULT_ROOT}/bin/doctor-log-home.sh" || exit $?
# doctor_state(): the tmux status bar renders the same token from the same
# summary, so the vocabulary lives in one file rather than in each renderer.
# shellcheck source=doctor-state.sh disable=SC1091
source "${VAULT_ROOT}/bin/doctor-state.sh" || exit $?

# Every task count in this badge comes from ONE live source: the registry
# partition in scripts/python/chrono_state/registry.py.
#
# Snapshot files can be stale or include terminal records. registry_view()
# distinguishes live, deferred and unknown tasks.
#
# The status vocabulary is DERIVED from registry.py rather than restated here
# (Hard Rule 10: one fact, one home). A status added there is counted here
# automatically, and a status classified nowhere is reported as `unknown`
# instead of silently vanishing out of all three counts — the previous jq
# hardcoded `failed`, which the board has never once emitted, while missing
# needs_rework / timed_out / work-done-no-envelope, which it does.
#
# Prints "<active> <queued> <blocked> <unknown>", or "unavailable" if the
# partition cannot be computed. `unavailable` is deliberately NOT folded into
# zeros: a counter reading 0 because it is broken is indistinguishable from one
# reading 0 because nothing is wrong, which is the whole defect being fixed.
live_counts() {
    VAULT_ROOT="${VAULT_ROOT}" python3 - <<'PY' 2>/dev/null || echo unavailable
import os
import sys

root = os.environ["VAULT_ROOT"]
sys.path.insert(0, os.path.join(root, "scripts", "python"))
from chrono_state.registry import LIVE_REGISTRY, LIVE_STATUSES, registry_view

# registry_view() returns an empty partition for a missing registry, which reads
# as "nothing is happening". Distinguish absence from emptiness before counting.
if not LIVE_REGISTRY.exists():
    print("unavailable")
    raise SystemExit(0)

QUEUED = {"queued", "pending"}         # accepted, awaiting dispatch
ACTIVE = set(LIVE_STATUSES) - QUEUED   # dispatched / executing / awaiting settle
BLOCKED = {"blocked", "failed", "needs_human"}  # unchanged from the file-read version

view = registry_view()
live = [task["state"] for task in view["live"]]
deferred = [task["state"] for task in view["deferred"]]
unclassified = view["unclassified"]

blocked = sum(1 for state in deferred if state in BLOCKED)
# `failed` is not a status the live board emits, so it would arrive as an
# unclassified status rather than a deferred one. Counting BLOCKED out of both
# buckets keeps the meaning of "blocked" identical to the count this replaced.
blocked += sum(n for state, n in unclassified.items() if state in BLOCKED)

print(
    sum(1 for state in live if state in ACTIVE),
    sum(1 for state in live if state in QUEUED),
    blocked,
    sum(unclassified.values()),
)
PY
}

# Data-volume free space, in whole GiB. Turns red under 25 GiB (the floor at
# which board builds and media jobs start failing) so the leak that drove disk
# to 0.26 GiB is visible on the bar before it bites. `df -Pk` forces the POSIX
# single-line-per-filesystem format, so the 4th field is always Available-KiB.
disk_segment() {
    local volume="/System/Volumes/Data" line avail_kb free_gb bg fg
    [[ -d "$volume" ]] || volume="/"
    line="$(df -Pk "$volume" 2>/dev/null | tail -n 1)"
    read -r _ _ _ avail_kb _ _ <<<"$line"
    if [[ -z "${avail_kb:-}" || ! "$avail_kb" =~ ^[0-9]+$ ]]; then
        printf '#[bg=colour214,fg=colour16,bold] disk:? #[bg=default,fg=colour238]'
        return
    fi
    free_gb=$(( avail_kb / 1024 / 1024 ))
    if (( free_gb < 25 )); then
        bg="colour203"; fg="colour16"
    else
        bg="colour240"; fg="colour252"
    fi
    printf '#[bg=%s,fg=%s,bold] disk %sG #[bg=default,fg=colour238]' "$bg" "$fg" "$free_gb"
}

counts="$(live_counts)"
if [[ "$counts" =~ ^([0-9]+)\ ([0-9]+)\ ([0-9]+)\ ([0-9]+)$ ]]; then
    active="${BASH_REMATCH[1]}"
    queued="${BASH_REMATCH[2]}"
    blocked="${BASH_REMATCH[3]}"
    unknown="${BASH_REMATCH[4]}"
    registry_ok=1
else
    active=0
    queued=0
    blocked=0
    unknown=0
    registry_ok=0
fi
doctor="$(doctor_state)"

# Attention ladder, most urgent first. `registry:?` sits ABOVE active/queued/
# healthy on purpose: without a partition every count above it is a false zero,
# so the badge must never be able to read "healthy" merely because its source
# was unreadable. It sits below `issues:` only because a doctor issue count is
# measured independently of the registry and is equally loud and actionable.
if [[ "$blocked" -gt 0 ]]; then
    bg="colour203"
    fg="colour16"
    label="CHRONO blocked:${blocked}"
    if [[ "$unknown" -gt 0 ]]; then
        label="${label} unknown:${unknown}"
    fi
elif [[ "$doctor" == issues:* ]]; then
    bg="colour203"
    fg="colour16"
    label="CHRONO ${doctor}"
elif [[ "$registry_ok" -eq 0 ]]; then
    bg="colour214"
    fg="colour16"
    label="CHRONO registry:?"
elif [[ "$unknown" -gt 0 ]]; then
    bg="colour214"
    fg="colour16"
    label="CHRONO unknown:${unknown}"
elif [[ "$doctor" == warn:* ]]; then
    bg="colour214"
    fg="colour16"
    label="CHRONO ${doctor}"
elif [[ "$active" -gt 0 ]]; then
    bg="colour118"
    fg="colour16"
    label="CHRONO active:${active}"
elif [[ "$queued" -gt 0 ]]; then
    bg="colour214"
    fg="colour16"
    label="CHRONO queued:${queued}"
else
    bg="colour45"
    fg="colour16"
    label="CHRONO healthy"
fi

# Outbox-watcher liveness. bin/outbox-watcher.sh touches the heartbeat at start,
# on every outbox event and on each 15-minute tick, and removes it on a clean
# exit, so missing means down (shown within one status-interval) and older than
# 20 minutes means killed or hung. Healthy prints nothing: silence is only safe
# because both failure states are loud. Measured 2026-10-28: the watcher was
# off for ~90 minutes, Chrono got no completion pings, and the bar showed
# "healthy" throughout. GNU-first stat for the same reason as the watcher's
# own lock code: GNU `stat -f` means --file-system and prints to stdout.
watcher_segment() {
    local session="${SQUAD_SESSION:-squad}" heartbeat mtime now age
    heartbeat="${VAULT_ROOT}/_state/runtime/watcher-fleet/${session}/outbox-watcher.heartbeat"
    if [[ ! -f "$heartbeat" ]]; then
        printf '#[bg=colour203,fg=colour16,bold] watcher:down #[bg=default,fg=colour238]'
        return
    fi
    mtime="$(stat -c %Y "$heartbeat" 2>/dev/null || stat -f %m "$heartbeat" 2>/dev/null || true)"
    now="$(date +%s)"
    if [[ ! "$mtime" =~ ^[0-9]+$ ]]; then
        printf '#[bg=colour214,fg=colour16,bold] watcher:? #[bg=default,fg=colour238]'
        return
    fi
    age=$(( now - mtime ))
    if (( age > 1200 )); then
        printf '#[bg=colour214,fg=colour16,bold] watcher:stale %sm #[bg=default,fg=colour238]' "$(( age / 60 ))"
    fi
}

printf '#[bg=%s,fg=%s,bold] %s #[bg=default,fg=colour238]' "$bg" "$fg" "$label"
disk_segment
watcher_segment
