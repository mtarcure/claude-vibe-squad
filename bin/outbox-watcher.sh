#!/bin/bash
# Outbox watcher — observes compatibility-outbox responses and asks the shared
# reconciler to settle TASK-* envelopes. Its live notification path is narrower:
# `tmux send-keys` targets only the Chrono (Coordinator) window.
#
# A successful tmux call proves keystrokes reached that pane, NOT that the
# coordinator's input box accepted and submitted them. Measured 2026-10-31 against
# a real Claude Code CLI on a private tmux server: text typed while a dialog (the
# /model picker) was open was dropped and the Enter confirmed the dialog, text
# typed while tmux copy-mode was active was swallowed, and text typed over an
# operator's half-written draft was merged into it and submitted with it -- every
# one of those returned 0 from both send-keys calls. So the send path
# (1) probes the pane's input state first and types only into an EMPTY input box,
# (2) waits (or defers) otherwise, (3) re-checks after Enter that the box emptied
# and the notice is on screen, resubmitting Enter if the notice is still sitting
# in the box, and (4) writes a receipt whose `delivery=` field says exactly what
# was proven. A pane whose UI the probe does not recognise (a shell, a test
# receiver) gets the notice only after it waited 10 minutes, and its receipt says
# `sent-unverified`. A pane with a text editor open gets nothing while it is open.
#
# ONE implementation of steps (1) and (3), the part that touches the pane:
# scripts/python/registry_reconciler.py::type_notice. This file reaches it through
# `registry_reconciler.py --type-notice`; the reconciler's own nudge_chrono (which
# types every TASK settlement notice) calls it in-process. The lock directory,
# receipt path and event-key format are shared by the two senders, so they dedupe
# against each other; the receipt body differs (this one is key=value, the
# reconciler's is JSON) and both carry `delivery` and `pane_state`.
#
# An absent or unattended pane has no live recipient. TASK
# events retain file/registry state, and reconciler-emitted events also retain a
# Chrono-queue record for a later reader; RESP-* replies retain only their file plus
# a best-effort pane nudge.
#
# This is settlement/notification glue, not headless broadcast. A polling controller
# must start bin/board-notify.sh as a best-effort target-state observer and consume
# its stdout; launch-squad starts this outbox watcher, not that registry watcher.
#
# Usage:  bash bin/outbox-watcher.sh <compatibility/mailbox-namespace>
#         bash bin/outbox-watcher.sh all
#         bash bin/outbox-watcher.sh --notify-once <event-key> <message>
#           exit 0 delivered (or already receipted), 1 failed, 2 no coordinator pane,
#           3 pane not safe to type into within CHRONO_NOTIFY_READY_WAIT_SECONDS
#           (nothing typed, no receipt), 4 typed but submission not verified (no receipt)
# Typically launched by launch-squad.sh in the watcher/status window.

set -uo pipefail

NOTIFY_ONCE_EVENT_KEY=""
NOTIFY_ONCE_MESSAGE=""
NOTIFY_ONCE_MODE=0
if [[ "${1:-}" == "--notify-once" ]]; then
    NAMESPACE="coding"
    NOTIFY_ONCE_MODE=1
    NOTIFY_ONCE_EVENT_KEY="${2:-}"
    NOTIFY_ONCE_MESSAGE="${3:-}"
else
    NAMESPACE="${1:-}"
fi
if [[ -z "${NAMESPACE}" ]]; then
    echo "usage: $0 <compatibility/mailbox-namespace>"
    echo "       $0 all"
    echo "       $0 --notify-once <event-key> <message>"
    exit 1
fi

if [[ "$NOTIFY_ONCE_MODE" == 0 ]] && ! command -v fswatch >/dev/null 2>&1; then
    echo "fswatch not installed — install with: brew install fswatch"
    exit 1
fi

# shellcheck source-path=SCRIPTDIR source=../shared/repo-root.sh disable=SC1091
source "$(cd -- "$(dirname -- "$(readlink -f -- "${BASH_SOURCE[0]}" 2>/dev/null || printf '%s' "${BASH_SOURCE[0]}")")/.." && pwd -P)/shared/repo-root.sh"
RECONCILER_MODULE="$(cd -- "$(dirname -- "$(readlink -f -- "${BASH_SOURCE[0]}" 2>/dev/null || printf '%s' "${BASH_SOURCE[0]}")")/.." && pwd -P)/scripts/python/registry_reconciler.py"
SESSION="${SQUAD_SESSION:-squad}"
TMUX_BIN="${TMUX_BIN:-tmux}"
source "${VAULT_ROOT}/shared/chrono-pane.sh"
# Resolve the coordinator anywhere in this window, then keep that exact pane
# through text, Enter, and the receipt even if the active pane changes.
CHRONO_TMUX_TARGET="${SESSION}:chrono"
RESPONSE_MIN_AGE_SECONDS="${RESPONSE_MIN_AGE_SECONDS:-5}"
if [[ ! "$RESPONSE_MIN_AGE_SECONDS" =~ ^[0-9]+$ ]]; then
    echo "RESPONSE_MIN_AGE_SECONDS must be a non-negative integer" >&2
    exit 1
fi
# "all" consolidates every namespace into ONE watcher. Measured 2026-08-08:
# six per-namespace watchers cost 22 MB and 0% CPU, so this is not a
# performance change -- it removes a reliability failure. Each namespace ran
# its own supervisor->watcher->child chain that leaked children over time
# (coding reached 5 processes, security 4), and every extra copy fired its own
# duplicate notification for the same response file. One process cannot
# duplicate itself across namespaces. A single fswatch over all six outboxes
# was measured at 31-48 ms detection for simultaneous writes, faster than the
# 0.3 s loop it replaces.
ALL_NAMESPACES=0
if [[ "${NAMESPACE}" == "all" ]]; then
    ALL_NAMESPACES=1
fi
OUTBOX="${VAULT_ROOT}/departments/${NAMESPACE}/outbox"
STATE_DIR="${VAULT_ROOT}/_state"
CHRONO_NOTIFY_LOCKDIR="${STATE_DIR}/chrono-notify.lockdir"
CHRONO_NOTIFY_RECEIPTS_DIR="${STATE_DIR}/chrono-notify-receipts"
# Liveness for the tmux badge (bin/chrono-status-segment.sh): touched at start,
# on every outbox event and on each 15-minute tick, removed on a clean exit.
# A live watcher never lets it age past ~15 minutes; the badge calls it stale
# at 20. Measured 2026-10-28: the watcher was off ~90 minutes, nothing showed.
WATCHER_HEARTBEAT="${STATE_DIR}/runtime/watcher-fleet/${SESSION}/outbox-watcher.heartbeat"
watcher_heartbeat() {
    mkdir -p -- "${WATCHER_HEARTBEAT%/*}" 2>/dev/null || true
    touch -- "${WATCHER_HEARTBEAT}" 2>/dev/null || true
}

notification_event_key() {
    local task_ref="$1" state="$2"
    printf '%d:%s|%d:%s' "${#task_ref}" "$task_ref" "${#state}" "$state"
}

release_chrono_notify_lock() {
    local owner
    owner="$(cat "${CHRONO_NOTIFY_LOCKDIR}/owner.pid" 2>/dev/null || true)"
    [[ "$owner" == "$$" ]] || {
        echo "chrono notify lock ownership mismatch: owner=${owner:-missing} self=$$" >&2
        return 1
    }
    rm -f "${CHRONO_NOTIFY_LOCKDIR}/owner.pid" || return 1
    rmdir "${CHRONO_NOTIFY_LOCKDIR}" || return 1
}

acquire_chrono_notify_lock() {
    local owner attempts=0 max_attempts=600 lock_mtime now
    mkdir -p "${STATE_DIR}" "${CHRONO_NOTIFY_RECEIPTS_DIR}"
    while ! mkdir "${CHRONO_NOTIFY_LOCKDIR}" 2>/dev/null; do
        attempts=$((attempts + 1))
        if [[ "$attempts" -ge "$max_attempts" ]]; then
            echo "timed out acquiring chrono notify lock after 30s" >&2
            return 75
        fi
        owner="$(cat "${CHRONO_NOTIFY_LOCKDIR}/owner.pid" 2>/dev/null || true)"
        if [[ "$owner" =~ ^[0-9]+$ ]] && kill -0 "$owner" 2>/dev/null; then
            sleep 0.05
            continue
        fi
        if [[ "$owner" =~ ^[0-9]+$ ]]; then
            # A well-formed owner that no longer exists is safe to recover.
            rm -f "${CHRONO_NOTIFY_LOCKDIR}/owner.pid" 2>/dev/null || true
            rmdir "${CHRONO_NOTIFY_LOCKDIR}" 2>/dev/null || true
            sleep 0.05
            continue
        fi
        # mkdir and owner.pid creation cannot be one filesystem transaction.
        # Never break a fresh ownerless/malformed directory: it may belong to
        # a contender between those two operations. Match Python's five-minute
        # stale grace; the local 30-second bound fails closed before then.
        # GNU-first: `stat -c` is a clean no-op on macOS (empty stdout, rc=1),
        # but GNU `stat -f` means --file-system and writes filesystem rows to
        # STDOUT, which concatenate with the fallback and fail the guard below.
        lock_mtime="$(stat -c %Y "${CHRONO_NOTIFY_LOCKDIR}" 2>/dev/null \
            || stat -f %m "${CHRONO_NOTIFY_LOCKDIR}" 2>/dev/null || true)"
        now="$(date +%s)"
        if [[ "$lock_mtime" =~ ^[0-9]+$ ]] && (( now - lock_mtime > 300 )); then
            rm -f "${CHRONO_NOTIFY_LOCKDIR}/owner.pid" 2>/dev/null || true
            rmdir "${CHRONO_NOTIFY_LOCKDIR}" 2>/dev/null || true
        fi
        sleep 0.05
    done
    printf '%s\n' "$$" > "${CHRONO_NOTIFY_LOCKDIR}/owner.pid" || return 1
    owner="$(cat "${CHRONO_NOTIFY_LOCKDIR}/owner.pid" 2>/dev/null || true)"
    [[ -d "${CHRONO_NOTIFY_LOCKDIR}" && "$owner" == "$$" ]] || {
        echo "failed to establish chrono notify lock ownership" >&2
        return 1
    }
}

# --- Verified send to the coordinator pane -----------------------------------
# Tunables. Seconds knobs accept a non-negative number; anything else falls back
# to the default rather than disabling the gate.
notify_number_or_default() {
    local value="$1" default="$2"
    if [[ "$value" =~ ^[0-9]+(\.[0-9]+)?$ ]]; then printf '%s' "$value"; else printf '%s' "$default"; fi
}
CHRONO_NOTIFY_READY_WAIT_SECONDS="$(notify_number_or_default "${CHRONO_NOTIFY_READY_WAIT_SECONDS:-30}" 30)"
CHRONO_NOTIFY_READY_POLL_SECONDS="$(notify_number_or_default "${CHRONO_NOTIFY_READY_POLL_SECONDS:-1}" 1)"
CHRONO_NOTIFY_DEFER_SECONDS="$(notify_number_or_default "${CHRONO_NOTIFY_DEFER_SECONDS:-1200}" 1200)"
CHRONO_NOTIFY_DEFER_POLL_SECONDS="$(notify_number_or_default "${CHRONO_NOTIFY_DEFER_POLL_SECONDS:-5}" 5)"
LAST_PANE_INPUT_STATE="unknown"
LAST_DELIVERY=""

# chrono_type_notice <pane-id> <message>
# The pane-touching half of a send -- state probe, text, Enter, submission check --
# lives in ONE place: registry_reconciler.type_notice, which the reconciler's own
# nudge_chrono calls in-process. This is its shell entry point. It never types into
# a dialog, an operator draft (set aside once the notice waited 10 minutes, see
# CHRONO_NOTICE_WAITED_SECONDS), a text editor or a tmux mode. Sets LAST_PANE_INPUT_STATE
# (ready|mode|draft|dialog|editor|away|unknown) and LAST_DELIVERY (submitted-verified|
# sent-unverified) and returns: 0 delivered; 1 hard failure; 3 pane not safe
# (NOTHING typed); 4 typed but submission not proven. Python output other than the
# two key lines (warnings, a failed import) is shown only on an unexpected result.
# Tunables, read by type_notice: CHRONO_PROMPT_GLYPH, CHRONO_PROMPT_TEXT_COLUMN,
# CHRONO_NOTIFY_VERIFY_SETTLE_SECONDS, CHRONO_NOTIFY_SUBMIT_ATTEMPTS.
chrono_type_notice() {
    local pane_id="$1" message="$2" out rc=0 line
    LAST_PANE_INPUT_STATE="unknown"
    LAST_DELIVERY=""
    out="$(python3 "$RECONCILER_MODULE" --type-notice "$pane_id" "$message" 2>&1)" || rc=$?
    while IFS= read -r line; do
        case "$line" in
            delivery=*) LAST_DELIVERY="${line#delivery=}" ;;
            pane_state=*) LAST_PANE_INPUT_STATE="${line#pane_state=}" ;;
        esac
    done <<<"$out"
    case "$rc" in
        0|3|4) ;;
        *) printf '[%s] chrono pane send failed (rc=%s): %s\n' "$(date '+%H:%M:%S')" "$rc" "${out//$'\n'/ | }" >&2; rc=1 ;;
    esac
    return "$rc"
}

# One locked attempt. Returns: 0 delivered or already receipted; 1 hard failure;
# 2 no coordinator pane; 3 pane not safe to type into (NOTHING typed, no
# receipt); 4 typed, but submission could not be verified (no receipt, so the
# doctor's receipt reconciliation still reports it as owed). The lock is never
# held while waiting, only across state probe + text + Enter + verification, so
# another notifier cannot interleave its text with this notice.
attempt_chrono_send_locked() {
    local event_key="$1" message="$2" receipt_hash receipt tmp pane_id state delivery
    acquire_chrono_notify_lock || return $?
    receipt_hash="$(printf '%s' "$event_key" | shasum -a 256 | awk '{print $1}')"
    receipt="${CHRONO_NOTIFY_RECEIPTS_DIR}/${receipt_hash}.sent"
    tmp="${receipt}.tmp.$$.$RANDOM"
    if [[ -f "$receipt" ]]; then
        release_chrono_notify_lock || return 1
        echo "[$(date '+%H:%M:%S')] duplicate chrono nudge suppressed: ${event_key}"
        return 0
    fi
    if ! "$TMUX_BIN" has-session -t "$SESSION" 2>/dev/null \
        || ! "$TMUX_BIN" list-windows -t "$SESSION" -F '#{window_name}' 2>/dev/null | grep -qx "chrono"; then
        echo "[$(date '+%H:%M:%S')] chrono pane nudge skipped: target=${CHRONO_TMUX_TARGET} unavailable; no notification lost: registry/outbox records persist and bin/board-notify.sh serves headless registry readers" >&2
        release_chrono_notify_lock || return 1
        return 2
    fi
    if ! pane_id="$(chrono_pane_resolve_coordinator_id "$CHRONO_TMUX_TARGET")" \
        || ! [[ "$pane_id" =~ ^%[0-9]+$ ]]; then
        printf "[%s] chrono pane nudge skipped: target=%s coordinator pane unresolved or ambiguous (observed command: %s); no notification lost: registry/outbox records persist and bin/board-notify.sh serves headless registry readers\n" \
            "$(date '+%H:%M:%S')" "$CHRONO_TMUX_TARGET" \
            "$(chrono_pane_observed_command "$CHRONO_TMUX_TARGET")" >&2
        release_chrono_notify_lock || return 1
        return 2
    fi
    case "$message" in
        '[vibesquad] '*) ;;
        *) message="[vibesquad] ${message}" ;;
    esac
    chrono_type_notice "$pane_id" "$message"
    case $? in
        0) ;;
        3) release_chrono_notify_lock || return 1; return 3 ;;
        4)
            echo "[$(date '+%H:%M:%S')] chrono pane nudge typed but NOT verified as submitted: ${event_key}; no receipt written" >&2
            release_chrono_notify_lock || return 1
            return 4
            ;;
        *) release_chrono_notify_lock || return 1; return 1 ;;
    esac
    delivery="$LAST_DELIVERY"
    state="$LAST_PANE_INPUT_STATE"
    if ! printf 'event_key=%s\nmessage_sha256=%s\nsent_at=%s\ntarget=%s\ndelivery=%s\npane_state=%s\n' \
        "$event_key" \
        "$(printf '%s' "$message" | shasum -a 256 | awk '{print $1}')" \
        "$(date -u +%FT%TZ)" \
        "$pane_id" "$delivery" "$state" > "$tmp" \
        || ! mv "$tmp" "$receipt"; then
        rm -f "$tmp" 2>/dev/null || true
        release_chrono_notify_lock || true
        return 1
    fi
    release_chrono_notify_lock || return 1
    return 0
}

# send_chrono_notification_once <event-key> <message> [wait-seconds]
# wait-seconds (default CHRONO_NOTIFY_READY_WAIT_SECONDS) bounds how long to wait
# for the pane to become safe to type into; 0 tries once. Exit codes as above.
send_chrono_notification_once() {
    local event_key="$1" message="$2" wait_seconds="${3:-$CHRONO_NOTIFY_READY_WAIT_SECONDS}" rc deadline
    deadline=$((SECONDS + ${wait_seconds%.*}))
    while :; do
        attempt_chrono_send_locked "$event_key" "$message"
        rc=$?
        [[ "$rc" -eq 3 ]] || break
        (( SECONDS < deadline )) || break
        sleep "$CHRONO_NOTIFY_READY_POLL_SECONDS"
    done
    if [[ "$rc" -eq 3 ]]; then
        echo "[$(date '+%H:%M:%S')] chrono pane nudge deferred: pane not safe to type into (state=${LAST_PANE_INPUT_STATE}); nothing typed, no receipt; the sender has to try again: ${event_key}" >&2
    fi
    return "$rc"
}

if [[ "$NOTIFY_ONCE_MODE" == 1 ]]; then
    [[ -n "$NOTIFY_ONCE_MESSAGE" ]] || {
        echo "usage: $0 --notify-once <event-key> <message>" >&2
        exit 64
    }
    send_chrono_notification_once "$NOTIFY_ONCE_EVENT_KEY" "$NOTIFY_ONCE_MESSAGE"
    exit $?
fi

if [[ "$ALL_NAMESPACES" != "1" ]]; then mkdir -p "${OUTBOX}"; fi
if [[ "$ALL_NAMESPACES" == "1" ]]; then
    WATCH_PATHS=()
    for _ns_dir in "${VAULT_ROOT}"/departments/*/; do
        [[ -d "${_ns_dir}outbox" ]] || mkdir -p "${_ns_dir}outbox"
        WATCH_PATHS+=("${_ns_dir}outbox")
    done
    unset _ns_dir
else
    WATCH_PATHS=("${OUTBOX}")
fi

if [[ "$ALL_NAMESPACES" == "1" ]]; then
    echo "Watching ${#WATCH_PATHS[@]} namespace outboxes (consolidated) for new responses; will nudge squad:chrono pane on each."
else
    echo "Watching ${OUTBOX}/ for new responses; will nudge squad:chrono pane on each."
fi

if [[ "$NAMESPACE" == "coding" || "$ALL_NAMESPACES" == "1" ]]; then
    (
        while true; do
            watcher_heartbeat
            # Use this daemon's existing timer; no additional launchd label.
            # Check headroom each tick; successful sweeps have a 30m cooldown.
            if [[ -x "${VAULT_ROOT}/bin/disk-hygiene.sh" ]]; then
                "${VAULT_ROOT}/bin/disk-hygiene.sh" --periodic \
                    || echo "[$(date '+%H:%M:%S')] warning: periodic disk hygiene deferred or failed" >&2
            fi
            sleep 900
            if ! "${VAULT_ROOT}/bin/registry-reconciler.sh" >/dev/null 2>&1; then
                echo "[$(date '+%H:%M:%S')] warning: periodic registry reconciliation failed" >&2
            fi
            # Move settled rows out of chrono-queue.md so the resume capsule's
            # "awaiting a decision" count stays true. Idempotent, lock-aware,
            # ~50 ms. Left to a manual run it drifted for a week: 300 rows,
            # 297 settled, capsule claiming 116 pending when 1 was real.
            if ! "${VAULT_ROOT}/bin/chrono-queue-backfill.sh" >/dev/null 2>&1; then
                echo "[$(date '+%H:%M:%S')] warning: periodic chrono-queue backfill failed" >&2
            fi
        done
    ) &
    PERIODIC_RECONCILER_PID=$!
fi

# A plain TERM or INT must stop this watcher and everything it started. The old
# trap killed the periodic reconciler and returned, so the shell carried on, and
# bash defers a trap while a foreground pipeline runs; only kill -9 worked
# (2026-10-28). Exiting from the trap runs the EXIT trap, which signals every
# background job: the periodic reconciler, auto-capture jobs, delayed retries,
# and fswatch, whose live loop then drains its current item and ends on EOF
# (`jobs -p` names a pipeline's first process). append_chrono_queue reinstalls
# these traps after its own lock-release traps.
watcher_stop_children() {
    local pids
    rm -f -- "${WATCHER_HEARTBEAT}" 2>/dev/null || true
    pids="$(jobs -p 2>/dev/null)"
    # shellcheck disable=SC2086  # deliberate word-splitting of the pid list
    kill ${pids} ${PERIODIC_RECONCILER_PID:-} 2>/dev/null || true
}
install_watcher_signal_traps() {
    # Main shell only. Delayed retries and the live loop reach this through
    # append_chrono_queue in a subshell, whose EXIT must not reap our jobs.
    [[ "${BASH_SUBSHELL:-0}" == 0 ]] || return 0
    trap watcher_stop_children EXIT
    trap 'exit 130' INT
    trap 'exit 143' TERM
}
install_watcher_signal_traps

frontmatter_field() {
    local file="$1" field="$2"
    awk -v key="$field" -v source="$file" '
        function reject(message) {
            print source ": " message > "/dev/stderr"
            invalid=1
            exit 65
        }

        NR == 1 {
            started=1
            if ($0 != "---") {
                reject("frontmatter must begin with an exact --- delimiter at line 1")
            }
            parsing=1
            next
        }

        parsing && $0 == "---" {
            closed=1
            parsing=0
            exit
        }

        parsing {
            # Blank and comment lines do not end an empty-key lookahead: an
            # indented child after either still belongs to that empty key.
            if ($0 ~ /^[[:space:]]*$/ || $0 ~ /^[[:space:]]*#/) {
                next
            }
            if ($0 ~ /^[[:space:]]/) {
                if (empty_key != "") {
                    reject(sprintf("frontmatter key %c%s%c at line %d has nested content at line %d; flat scalar values are required", 39, empty_key, 39, empty_line, NR))
                }
                reject(sprintf("frontmatter line %d is indented; top-level flat scalar key/value pairs are required", NR))
            }

            separator=index($0, ":")
            if (separator == 0) {
                reject(sprintf("frontmatter line %d is not a top-level key/value pair; flat scalar values are required", NR))
            }
            parsed_key=substr($0, 1, separator - 1)
            if (parsed_key !~ /^[A-Za-z_][A-Za-z0-9_-]*$/) {
                reject(sprintf("frontmatter line %d has an invalid key", NR))
            }
            if (parsed_key in first_line) {
                reject(sprintf("frontmatter key %c%s%c is duplicated at line %d (first declared at line %d); one flat scalar per key is required", 39, parsed_key, 39, NR, first_line[parsed_key]))
            }

            raw_value=substr($0, separator + 1)
            first_line[parsed_key]=NR
            value[parsed_key]=raw_value
            sub(/^[[:space:]]*/, "", value[parsed_key])

            empty_key=""
            empty_line=0
            scalar_probe=raw_value
            gsub(/[[:space:]]/, "", scalar_probe)
            if (scalar_probe == "") {
                empty_key=parsed_key
                empty_line=NR
            }
            next
        }

        END {
            if (invalid) {
                exit 65
            }
            if (!started) {
                print source ": frontmatter is empty; an exact --- delimiter is required at line 1" > "/dev/stderr"
                exit 65
            }
            if (!closed) {
                print source ": frontmatter is unclosed; an exact --- delimiter is required" > "/dev/stderr"
                exit 65
            }
            if (key in first_line) {
                print value[key]
            }
        }
    ' "$file"
}

response_context() {
    local fname="$1" task_id task_file state to_model specialist
    if [[ "$fname" == TASK-*-response.md ]]; then
        task_id="${fname%-response.md}"
        for state in inbox active archive; do
            task_file="${VAULT_ROOT}/departments/${NAMESPACE}/${state}/${task_id}.md"
            if [[ -f "$task_file" ]]; then
                to_model="$(frontmatter_field "$task_file" to_model)"
                specialist="$(frontmatter_field "$task_file" specialist)"
                [[ -n "$to_model" ]] || to_model="unknown-model"
                [[ -n "$specialist" ]] || specialist="unknown-specialist"
                printf '%s/%s' "$to_model" "$specialist"
                return
            fi
        done
    fi
    printf 'unknown-model/unknown-specialist'
}

legacy_response_ready_for_status() {
    local file="$1" mtime now age
    [[ -f "$file" ]] || return 1
    mtime="$(stat -c %Y "$file" 2>/dev/null || stat -f %m "$file" 2>/dev/null || echo 0)"
    now="$(date +%s)"
    age=$((now - mtime))
    # Legacy quiescence/display only. V2 settlement reaches the reconciler first.
    [[ "$age" -ge "$RESPONSE_MIN_AGE_SECONDS" ]] || return 1
    awk '/^---$/{p=!p; next} p && /^status:[[:space:]]*/ {found=1; exit} END{exit found ? 0 : 1}' "$file"
}

# FIX 3 (wave-2): this mapping is DISPLAY-ONLY (it only chooses the nudge prefix).
# It never settles a task — settlement is delegated to registry_reconciler.py via
# `registry-reconciler.sh --task-id` below, and that module's SETTLEABLE_STATUSES
# is the single canonical settle vocabulary. A status this function does not
# recognize maps to 'unknown' (informational) and cannot settle anything here.
response_status() {
    local file="$1" raw
    raw="$(frontmatter_field "$file" status | tr -d '"' | tr -d "'" | xargs)"
    case "$raw" in
        completed|complete) printf 'complete' ;;
        completed_with_partials) printf 'completed_with_partials' ;;
        completed_with_notes) printf 'completed_with_notes' ;;
        needs_review) printf 'needs_review' ;;
        needs_human) printf 'needs_human' ;;
        BLOCKED|blocked) printf 'blocked' ;;
        cancelled|canceled) printf 'cancelled' ;;
        failed|refused|timed_out) printf '%s' "$raw" ;;
        *) printf 'unknown' ;;
    esac
}

status_nudge_prefix() {
    case "$1" in
        completed|complete) printf '✅ DONE' ;;
        completed_with_partials|completed_with_notes) printf '⚠️ PARTIAL' ;;
        needs_review) printf '🔎 NEEDS REVIEW' ;;
        needs_human) printf '🚨 NEEDS HUMAN' ;;
        blocked|failed|refused|timed_out) printf '❌ BLOCKED' ;;
        cancelled) printf '🚫 CANCELLED' ;;
        *) printf '❓ UNKNOWN STATUS' ;;
    esac
}

response_summary() {
    local file="$1"
    awk '
        function emit() {
            gsub(/[|]/, "/", para)
            gsub(/[^ -~]/, "?", para)
            print substr(para, 1, 220)
            printed=1
        }
        NR == 1 && /^---$/ {fm=1; next}
        fm && /^---$/ {fm=0; body=1; next}
        fm {next}
        !body {body=1}
        body {
            if ($0 ~ /^[[:space:]]*$/) {
                if (para != "") { emit(); exit }
                next
            }
            line=$0
            sub(/^#+[[:space:]]*/, "", line)
            gsub(/[[:space:]]+/, " ", line)
            para = para (para ? " " : "") line
        }
        END { if (para != "" && !printed) emit() }
    ' "$file"
}

autocapture_response_best_effort() {
    local path="$1"
    command -v python3 >/dev/null 2>&1 || {
        echo "[$(date '+%H:%M:%S')] warning: python3 unavailable; response auto-capture skipped" >&2
        return 0
    }
    if ! PYTHONPATH="${VAULT_ROOT}/plugins/chrono-vault" python3 -c \
        'from vaultroot import resolve_vault_root; resolve_vault_root()' \
        >/dev/null 2>&1; then
        echo "[$(date '+%H:%M:%S')] warning: response auto-capture vault root unavailable; attempting screened episodic capture" >&2
    fi
    # stderr is KEPT, not discarded. It used to go to /dev/null, so the only
    # thing that reached the log was "auto-capture failed: <file>" -- never
    # WHY. Distiller failures (distillation_failed: / spool_graduation_failed:)
    # fall back to a mechanical note; vault_unavailable still writes no note.
    # Keep the distiller outage visible even when the fallback succeeds.
    # Bounded to one line so a runaway
    # traceback cannot flood the watcher log; the full reason is also counted
    # in _state/autocapture-failures.jsonl, which outlives the log.
    local capture_error
    capture_error="$(
        PYTHONPATH="${VAULT_ROOT}/plugins/chrono-vault" python3 \
            "${VAULT_ROOT}/plugins/chrono-vault/autocapture.py" "$path" \
            2>&1 >/dev/null
    )" || echo "[$(date '+%H:%M:%S')] warning: response auto-capture failed: $(basename "$path"): ${capture_error%%$'\n'*}" >&2
    return 0
}

record_skill_telemetry_best_effort() {
    local task_id="$1" telemetry_error
    telemetry_error="$(
        python3 "${VAULT_ROOT}/scripts/python/dispatch_log.py" record-skills \
            --repo-root "${VAULT_ROOT}" --task-id "$task_id" \
            2>&1 >/dev/null
    )" || echo "[$(date '+%H:%M:%S')] warning: skill telemetry failed for ${task_id}: ${telemetry_error%%$'\n'*}" >&2
    return 0
}

# Bound the auto-capture fan-out. `scan_existing_responses` below replays
# every response file in every outbox on every watcher start -- 1,571 of them
# when this bound was added -- and each one forks two python3 processes. A
# replayed response now returns `duplicate` before any model call
# (`autocapture.capture_response`), but 1,571 CONCURRENT forks is still a
# thundering herd on the operator's live machine, and the fresh-response path
# genuinely does spawn a model subprocess per capture.
#
# Oldest-first: launch, then block on the oldest outstanding job once the
# window is full. `wait -n` would express this directly and does not exist in
# bash 3.2, which is what `#!/bin/bash` resolves to on macOS. A plain `wait`
# is wrong here too: this shell also backgrounds the long-lived legacy
# response pollers, and waiting on those would stall the watcher.
#
# The knob is VALIDATED, because two ordinary values used to hang the whole
# watcher. `[[ "$#" -ge 0 ]]` is always true and `shift` on an empty list
# cannot advance, so a bound of 0 spun the loop below forever; a non-numeric
# value hit the same spin, since `[[ -ge ]]` evaluates an unparseable operand
# as 0. `0` is exactly what an operator reaches for to turn auto-capture off,
# so this was a live hang waiting for an ordinary config edit -- verified
# under /bin/bash 3.2, where both `0` and `bogus` ran until a 5s timeout
# killed them. The two cases resolve differently on purpose:
#
#   0            OFF. Nothing is dispatched and no model subprocess is
#                forked. This is the reading the value invites, and turning
#                auto-capture off is a thing an operator may legitimately
#                want -- silently reinterpreting it as "unbounded" would fork
#                a process per response on a machine asking for none.
#   not a count  The DEFAULT, loudly. A typo must never be able to switch
#                memory capture off by accident: the failure direction for a
#                malformed throttle is "keep capturing, keep the bound",
#                announced on stderr so the operator can see the value did
#                not take.
AUTOCAPTURE_MAX_INFLIGHT_DEFAULT=0
AUTOCAPTURE_MAX_INFLIGHT="${CHRONO_AUTOCAPTURE_MAX_INFLIGHT:-${AUTOCAPTURE_MAX_INFLIGHT_DEFAULT}}"
if [[ ! "${AUTOCAPTURE_MAX_INFLIGHT}" =~ ^[0-9]+$ ]]; then
    echo "[$(date '+%H:%M:%S')] warning: CHRONO_AUTOCAPTURE_MAX_INFLIGHT='${AUTOCAPTURE_MAX_INFLIGHT}' is not a whole number; using ${AUTOCAPTURE_MAX_INFLIGHT_DEFAULT} (auto-capture is OFF by default; set a count such as 8 to turn it on)." >&2
    AUTOCAPTURE_MAX_INFLIGHT="${AUTOCAPTURE_MAX_INFLIGHT_DEFAULT}"
fi
AUTOCAPTURE_PIDS=""

autocapture_dispatch() {
    local path="$1" pid
    if [[ "${AUTOCAPTURE_MAX_INFLIGHT}" -eq 0 ]]; then
        return 0
    fi
    autocapture_response_best_effort "$path" &
    AUTOCAPTURE_PIDS="${AUTOCAPTURE_PIDS}$! "
    # shellcheck disable=SC2086  # deliberate word-splitting of the pid list
    set -- ${AUTOCAPTURE_PIDS}
    while [[ "$#" -ge "${AUTOCAPTURE_MAX_INFLIGHT}" ]]; do
        wait "$1" 2>/dev/null || true
        shift
    done
    AUTOCAPTURE_PIDS=""
    for pid in "$@"; do
        AUTOCAPTURE_PIDS="${AUTOCAPTURE_PIDS}${pid} "
    done
}

release_chrono_queue_lock() {
    local lockdir="$1" tmp="$2" lock_acquired="$3"
    rm -f "$tmp"
    if [[ "$lock_acquired" == 1 ]]; then
        rm -f "$lockdir/owner.pid"
        rmdir "$lockdir" 2>/dev/null || true
    fi
}

# scan_existing_responses() replays every response file on each watcher start
# so no delivery that landed while the watcher was down is stranded. But
# chrono-queue-backfill.sh separately archives settled entries out of
# chrono-queue.md into chrono-queue-handled.md, and by the time a task's
# response is replayed the registry entry that would make
# registry-reconciler.sh report "already-settled" may itself have been
# pruned -- so the replay falls into the reconciler_handled==0 fallback below
# and would silently undo the backfill's archival on every restart. Both
# writers use the four-column "${ts} | ${status} | ${task_ref} | ${summary}"
# line shape (append_chrono_queue in registry_reconciler.py and below). The
# Python notification marker lives inside the summary column and is absent
# from bash rows. A literal `-F` match on " | ${task_ref} | " is exact --
# task_ref is a bare namespace/task-id with no pipe characters. Reading
# chrono-queue-handled.md here is lock-free by design: its only writer
# (chrono-queue-backfill.sh) replaces it via tempfile+os.replace, an atomic
# rename, so a concurrent reader always sees a fully-old or fully-new file,
# never a torn one.
task_already_handled() {
    local task_ref="$1" handled="${STATE_DIR}/chrono-queue-handled.md"
    [[ -f "$handled" ]] || return 1
    grep -Fq " | ${task_ref} | " "$handled" 2>/dev/null
}

append_chrono_queue() {
    local task_id="$1" status="$2" file="$3" queue lockdir tmp timestamp summary task_ref lock_acquired owner mtime now age
    queue="${STATE_DIR}/chrono-queue.md"
    lockdir="${queue}.lockdir"
    tmp="${queue}.tmp.$$.$RANDOM"
    lock_acquired=0
    mkdir -p "${STATE_DIR}"
    trap 'release_chrono_queue_lock "$lockdir" "$tmp" "${lock_acquired:-0}"' RETURN
    trap 'release_chrono_queue_lock "$lockdir" "$tmp" "${lock_acquired:-0}"; exit 130' HUP INT TERM
    while ! mkdir "$lockdir" 2>/dev/null; do
        owner="$(cat "$lockdir/owner.pid" 2>/dev/null || true)"
        if [[ "$owner" =~ ^[0-9]+$ ]]; then
            if kill -0 "$owner" 2>/dev/null; then
                sleep 0.1
                continue
            fi
            rm -f "$lockdir/owner.pid" 2>/dev/null || true
            rmdir "$lockdir" 2>/dev/null || true
            continue
        fi
        mtime="$(stat -c %Y "$lockdir" 2>/dev/null || stat -f %m "$lockdir" 2>/dev/null || echo 0)"
        now="$(date +%s)"
        age=$((now - mtime))
        if [[ "$age" -gt 300 ]]; then
            rm -f "$lockdir/owner.pid" 2>/dev/null || true
            rmdir "$lockdir" 2>/dev/null || true
            continue
        fi
        sleep 0.1
    done
    lock_acquired=1
    printf '%s\n' "$$" > "$lockdir/owner.pid"
    timestamp="$(date -u +%FT%TZ)"
    summary="$(response_summary "$file")"
    [[ -n "$summary" ]] || summary="(no response summary)"
    task_ref="${NAMESPACE}/${task_id}"
    {
        if [[ -f "$queue" ]]; then
            cat "$queue"
        else
            echo "# Chrono Queue"
            echo "# timestamp | status | namespace/task-id | summary"
            echo
        fi
        echo "${timestamp} | ${status} | ${task_ref} | ${summary}"
    } > "$tmp" || {
        release_chrono_queue_lock "$lockdir" "$tmp" "$lock_acquired"
        lock_acquired=0
        trap - RETURN HUP INT TERM
        if declare -F install_watcher_signal_traps >/dev/null; then install_watcher_signal_traps; fi
        return 1
    }
    sync
    mv "$tmp" "$queue" || {
        release_chrono_queue_lock "$lockdir" "$tmp" "$lock_acquired"
        lock_acquired=0
        trap - RETURN HUP INT TERM
        if declare -F install_watcher_signal_traps >/dev/null; then install_watcher_signal_traps; fi
        return 1
    }
    sync
    rm -f "$lockdir/owner.pid"
    rmdir "$lockdir"
    lock_acquired=0
    trap - RETURN HUP INT TERM
    if declare -F install_watcher_signal_traps >/dev/null; then install_watcher_signal_traps; fi
}

PROCESSED_PATHS="|"
PENDING_PATHS="|"

schedule_response_retry() {
    local path="$1" mtime now
    case "$PENDING_PATHS" in
        *"|$path|"*) return ;;
    esac
    mtime="$(stat -c %Y "$path" 2>/dev/null || stat -f %m "$path" 2>/dev/null)" || return
    [[ "$mtime" =~ ^[0-9]+$ ]] || return
    now="$(date +%s)"
    if (( now - mtime > 7 * 24 * 60 * 60 )); then
        echo "[$(date '+%H:%M:%S')] response retry skipped: $(basename "$path"); mtime older than 7 days"
        return
    fi
    PENDING_PATHS="${PENDING_PATHS}${path}|"
    echo "[$(date '+%H:%M:%S')] response not status-ready yet: $(basename "$path"); scheduling delayed retry"
    (
        local started=$SECONDS polls=0
        # Bound both elapsed time and polls: a clock change must not keep a
        # status-less legacy envelope alive for the watcher's entire lifetime.
        while [[ -f "$path" ]] && (( SECONDS - started < 600 && polls < 120 )); do
            sleep 5
            polls=$((polls + 1))
            if legacy_response_ready_for_status "$path"; then
                handle_response_path "$path"
                exit
            fi
        done
        if [[ -f "$path" ]]; then
            echo "[$(date '+%H:%M:%S')] response retry expired after 600s: $(basename "$path")"
        fi
    ) &
}

PENDING_NOTICES="|"

# A notice deferred because the coordinator pane was not safe to type into is
# retried in the background (bounded) so a dialog the operator is answering
# neither blocks this loop nor drops the notice. rc 3 (still not safe) keeps
# polling; anything else is final -- including rc 4, which is never retried so a
# possibly-delivered notice is not duplicated.
schedule_chrono_notice_retry() {
    local event_key="$1" message="$2"
    case "$PENDING_NOTICES" in
        *"|$event_key|"*) return ;;
    esac
    PENDING_NOTICES="${PENDING_NOTICES}${event_key}|"
    echo "[$(date '+%H:%M:%S')] chrono pane nudge deferred (pane not safe to type into: ${LAST_PANE_INPUT_STATE}); retrying up to ${CHRONO_NOTIFY_DEFER_SECONDS}s: ${event_key}"
    (
        local started=$SECONDS rc=3
        while (( SECONDS - started < ${CHRONO_NOTIFY_DEFER_SECONDS%.*} )); do
            sleep "$CHRONO_NOTIFY_DEFER_POLL_SECONDS"
            CHRONO_NOTICE_WAITED_SECONDS=$((SECONDS - started)) \
                send_chrono_notification_once "$event_key" "$message" 0 2>/dev/null
            rc=$?
            [[ "$rc" -eq 3 ]] || break
        done
        if [[ "$rc" -eq 3 ]]; then
            echo "[$(date '+%H:%M:%S')] chrono pane nudge retry expired; the reply file stays in the outbox: ${event_key}" >&2
        else
            echo "[$(date '+%H:%M:%S')] chrono pane nudge retry finished (rc=${rc}): ${event_key}"
        fi
    ) &
}

handle_response_path() {
    local path="$1" fname ctx status status_prefix task_id NUDGE_MSG state task_file can_nudge dept reconciler_handled reconcile_output event_state event_key nudge_status already_handled=0
    # In consolidated mode the namespace differs per event, so derive it from
    # the path rather than a launch-time global. Every message, task lookup and
    # reconciler call below reads NAMESPACE/OUTBOX, and the loop is
    # single-threaded, so setting them per event is safe.
    if [[ "$ALL_NAMESPACES" == "1" ]]; then
        NAMESPACE="${path#"${VAULT_ROOT}/departments/"}"
        NAMESPACE="${NAMESPACE%%/*}"
        OUTBOX="${VAULT_ROOT}/departments/${NAMESPACE}/outbox"
    fi
    # Only react to actual response files — not partial writes or unrelated edits.
    case "$path" in
        */TASK-*-response.md|*/RESP-*.md) ;;
        *) return ;;
    esac
    case "$PROCESSED_PATHS" in
        *"|$path|"*) return ;;
    esac

    fname="$(basename "$path")"
    # Validate the whole frontmatter region before asking the reconciler to
    # consume it. The field helper scans every row, so a malformed optional key
    # cannot hide behind a valid status field. A held file is deliberately not
    # added to PROCESSED_PATHS: correcting it in place produces a new fswatch
    # event and retries the same response without discarding the deliverable.
    if ! frontmatter_field "$path" status >/dev/null; then
        echo "[$(date '+%H:%M:%S')] response envelope held in outbox: ${fname}; correct the named frontmatter error and republish"
        return
    fi
    ctx="$(response_context "$fname")"
    status="unknown"
    status_prefix="❓ UNKNOWN STATUS"
    task_id=""
    reconciler_handled=0
    if [[ "$fname" == TASK-*-response.md ]]; then
        task_id="${fname%-response.md}"
        # V2 envelopes are atomically published commit markers. Reconcile before
        # consulting the V1 mtime quiescence/display fallback below.
        if reconcile_output="$("${VAULT_ROOT}/bin/registry-reconciler.sh" --task-id "$task_id" 2>&1)"; then
            if grep -Fq "reconciled ${task_id} ->" <<<"$reconcile_output" \
                || grep -Fq "already-settled ${task_id} ->" <<<"$reconcile_output" \
                || grep -Fq "review-required ${task_id} ->" <<<"$reconcile_output" \
                || grep -Fq "review-held ${task_id} ->" <<<"$reconcile_output" \
                || grep -Fq "auto-closed ${task_id} from" <<<"$reconcile_output"; then
                reconciler_handled=1
                echo "[$(date '+%H:%M:%S')] shared reconciler handled registry entry: ${task_id}"
            fi
            if [[ "$reconciler_handled" == 0 ]] \
                && grep -Fq "v2-settlement-hold ${task_id} ->" <<<"$reconcile_output"; then
                echo "[$(date '+%H:%M:%S')] authoritative V2 settlement hold: ${task_id}"
                return
            fi
        else
            echo "[$(date '+%H:%M:%S')] warning: failed registry reconciliation for ${task_id}: ${reconcile_output}" >&2
            return
        fi
        if [[ "$reconciler_handled" == 1 ]] || legacy_response_ready_for_status "$path"; then
            status="$(response_status "$path")"
            status_prefix="$(status_nudge_prefix "$status")"
        else
            schedule_response_retry "$path"
            return
        fi
    fi
    if [[ "$fname" == TASK-*-response.md ]]; then
        autocapture_dispatch "$path"
        # A handled V2 settlement proves the descriptor and completed worker
        # transcript are stable. Record the count before any later cleanup can
        # age that transcript out; replay is idempotent and backfills missed
        # watcher windows.
        if [[ "$reconciler_handled" == 1 ]]; then
            record_skill_telemetry_best_effort "$task_id"
            # Resolve ONLY this task's current attempt. The pruner rechecks
            # terminal evidence, live processes and NEEDS-RESCUE itself.
            if [[ -x "${VAULT_ROOT}/bin/disk-hygiene.sh" ]]; then
                "${VAULT_ROOT}/bin/disk-hygiene.sh" --task-id "$task_id" \
                    || echo "[$(date '+%H:%M:%S')] warning: settlement cleanup retained ${task_id}; periodic sweep will retry" >&2
            fi
        fi
    fi
    can_nudge=1
    if ! "$TMUX_BIN" has-session -t "$SESSION" 2>/dev/null; then
        can_nudge=0
    elif ! "$TMUX_BIN" list-windows -t "$SESSION" -F '#{window_name}' 2>/dev/null | grep -qx "chrono"; then
        can_nudge=0
    fi
    echo "[$(date '+%H:%M:%S')] new: ${fname} from ${ctx} via ${NAMESPACE} namespace -> queueing chrono status"

    if [[ "$fname" == TASK-*-response.md ]]; then
        if [[ "$reconciler_handled" == 0 ]]; then
            if task_already_handled "${NAMESPACE}/${task_id}"; then
                echo "[$(date '+%H:%M:%S')] skipping fallback queue: ${NAMESPACE}/${task_id} already archived in chrono-queue-handled.md"
                already_handled=1
            else
                echo "[$(date '+%H:%M:%S')] shared reconciler found no settled registry entry; using notification fallback: ${task_id}"
                if append_chrono_queue "$task_id" "$status" "$path"; then
                    echo "[$(date '+%H:%M:%S')] fallback queued chrono status entry: ${status} ${NAMESPACE}/${task_id}"
                else
                    echo "[$(date '+%H:%M:%S')] warning: failed to queue chrono status entry: ${status} ${NAMESPACE}/${task_id}" >&2
                    return 1
                fi
            fi
        fi
        # Archive after the shared reconciler confirms either final settlement OR a
        # delivery-terminal review hold. Review-required work is complete lane-side;
        # leaving its packet in the live inbox makes the inbox watcher repeatedly try
        # to deliver work that only Chrono can settle. Invalid/failed reconciliation
        # remains open and is not archived.
        if [[ "$reconciler_handled" == 1 ]]; then
            # A response may land in a non-dispatch namespace. Archive the matching
            # task packet by id wherever it actually lives.
            for dept in "${VAULT_ROOT}"/departments/*; do
                [[ -d "$dept" ]] || continue
                for state in inbox active; do
                    task_file="${dept}/${state}/${task_id}.md"
                    if [[ -f "$task_file" ]]; then
                        mkdir -p "${dept}/archive"
                        mv "$task_file" "${dept}/archive/${task_id}.md"
                        echo "[$(date '+%H:%M:%S')] archived landed task packet: $(basename "$dept")/${state}/${task_id}.md"
                    fi
                done
            done
        else
            echo "[$(date '+%H:%M:%S')] not archiving ${task_id}: registry not canonically settled (kept in active mailbox)"
        fi
    fi

    # TASK responses are queued and nudged by the shared reconciler. Keep this
    # legacy path for RESP-* replies or successful, unhandled V1 reconciliation.
    if [[ "$fname" == TASK-*-response.md && "$reconciler_handled" == 1 ]]; then
        PROCESSED_PATHS="${PROCESSED_PATHS}${path}|"
        return
    fi

    # Compose a best-effort pane nudge. tmux acceptance is not evidence that a
    # human or controller attended, read, or acted on the injected text.
    if [[ -n "${task_id}" ]]; then
        NUDGE_MSG="${status_prefix}: ${task_id} — RESP from model lane ${ctx}: ${fname} landed in compatibility mailbox departments/${NAMESPACE}/outbox/. Read it."
    else
        NUDGE_MSG="RESP from model lane ${ctx}: ${fname} landed in compatibility mailbox departments/${NAMESPACE}/outbox/. Read it."
    fi
    echo "[$(date '+%H:%M:%S')] nudge: ${NUDGE_MSG}"

    if [[ "$already_handled" == 1 ]]; then
        # Chrono already handled this task, so a replay of its old reply owes
        # no ping. Receipts were the only other dedup, and a skipped ping never
        # writes one, so every restart re-pinged these: 1,223 of the 1,231
        # pings one restart replayed on 2026-10-28.
        echo "[$(date '+%H:%M:%S')] chrono ping skipped: ${NAMESPACE}/${task_id} already handled (archived in chrono-queue-handled.md)"
    elif [[ "$can_nudge" == 1 ]]; then
        event_state="$status"
        [[ "$event_state" == "needs_review" ]] && event_state="review-required"
        event_key="$(notification_event_key "${NAMESPACE}/${task_id:-$fname}" "$event_state")"
        # Wait 0: the live loop must keep settling other responses. A pane that is
        # not safe to type into (dialog, draft, editor, copy-mode) gets a bounded
        # background retry instead of a blocked loop or a lost notice.
        if send_chrono_notification_once "$event_key" "$NUDGE_MSG" 0; then
            true
        else
            nudge_status=$?
            case "$nudge_status" in
                2) ;;
                3) schedule_chrono_notice_retry "$event_key" "$NUDGE_MSG" ;;
                4) echo "[$(date '+%H:%M:%S')] chrono pane nudge typed but not verified as submitted; not resent to avoid a duplicate: ${fname}" >&2 ;;
                *) echo "[$(date '+%H:%M:%S')] chrono pane nudge failed; no receipt-backed tmux delivery: ${fname}" >&2 ;;
            esac
        fi
    else
        echo "[$(date '+%H:%M:%S')] chrono pane unavailable; no tmux recipient: ${fname}"
    fi
    PROCESSED_PATHS="${PROCESSED_PATHS}${path}|"
}

# fswatch reports changes that happen after its stream is established. Replay
# already-landed responses first so a watcher restart cannot strand files that
# arrived while the watcher was down. Process substitution keeps the handler in
# this shell, preserving its per-process duplicate suppression for the live
# fswatch stream that follows.
scan_existing_responses() {
    local path
    while IFS= read -r -d '' path; do
        handle_response_path "$path"
    done < <(
        find "${WATCH_PATHS[@]}" -type f \
            \( -name 'TASK-*-response.md' -o -name 'RESP-*.md' \) \
            -print0 2>/dev/null
    )
}

watcher_heartbeat
scan_existing_responses

# Run the live loop in the background and wait on it: bash defers a trap while a
# foreground pipeline runs, but `wait` returns as soon as a trapped signal lands.
fswatch -0 --event=Created --event=Updated --event=Renamed --event=MovedTo \
        -e '\.tmp$' -e '\.swp$' -e '\.lock$' -e '\.gitkeep$' \
        "${WATCH_PATHS[@]}" \
| while IFS= read -r -d '' path; do
    watcher_heartbeat
    handle_response_path "$path"
done &
wait "$!"
