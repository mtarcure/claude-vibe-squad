#!/bin/bash
# bin/send-task.sh — Dispatch a TASK file through the unified board inbox.
#
# Usage:
#   bin/send-task.sh <task-file> [--dry-run]
#   bin/send-task.sh --close-task <TASK-ID>  # evidence-gated reconciliation
#
# Required frontmatter in task file:
#   id: TASK-YYYY-MM-DD-HHMM-<hash>
#   to_model: gpt-codex | claude | gemini | grok
#   specialist: light | build | media | security
#   source_namespace: shared
#   return_artifact: <repo-relative path>  — internal expected_result_path
#   reviews: none | TASK-YYYY-MM-DD-HHMM-<suffix>
#   parallel_safe: true | false
#   direct_lane_work_allowed: true | false
#
# Optional frontmatter:
#   Omit mode. The modeless token is reserved for transport.
#   write_scope: [path1, path2]     — conflict-checked against active tasks
#   review_triggers: [blast_radius, adversarial_claim, deciding_measurement, architecture] — reasons for review
#   mandatory_review: true | false — must agree with review_triggers (default: false)
#   review_model: <lane> | none    — distinct provider family required for mandatory review
#   model_override_reason: <explanation> — required when to_model differs from the specialist's primary lane
#   authorized_delete_paths: [path1, dir/] — exact file paths, or a directory with ONE trailing slash (expands to the tracked files under it at the base commit); requires operator_approved: true and a pinned contract
#   per_task_versioning: true       — rewrites return_artifact to include TASK-ID subdir
#   memory_aperture: rich|focused|default|cold|pool_blind|none (default: none since 2026-12-23 — workers read no memory unless a packet names an aperture)
#   memory_focus: <exact note target> — required only for focused
#
# Exit codes:
#   0  — dispatched successfully
#   1  — blocked (scope conflict, missing fields)
#   2  — dry-run mode (no writes; print what would happen)

set -euo pipefail
export PATH="${HOME}/.local/bin:/opt/homebrew/bin:/opt/homebrew/sbin:${PATH}"

# SQUAD_CODE_ROOT holds shipped code; ACTIVE_REGISTRY stays on mutable VAULT_ROOT.
# Builder/supervisor preserve fixture overrides; otherwise the builder uses
# shipped code so an operated-on vault need not itself be a checkout.
# shellcheck source-path=SCRIPTDIR source=../shared/repo-root.sh disable=SC1091
source "$(cd -- "$(dirname -- "$(readlink -f -- "${BASH_SOURCE[0]}" 2>/dev/null || printf '%s' "${BASH_SOURCE[0]}")")/.." && pwd -P)/shared/repo-root.sh"

SQUAD_CODE_ROOT="$(cd -- "$(dirname -- "$(readlink -f -- "${BASH_SOURCE[0]}" 2>/dev/null || printf '%s' "${BASH_SOURCE[0]}")")/.." && pwd -P)"
ACTIVE_REGISTRY="${VAULT_ROOT}/_state/active-tasks.json"

# Dispatch only from the main checkout. Invoked from a linked worktree this
# script is silently wrong in two independent ways, both measured 2026-08-15:
#
#   1. `_state/` is gitignored, so the worktree has no registry. This script
#      CREATES a stub holding only the task being dispatched, and the write_scope
#      conflict check then compares against ~1 entry instead of the real ~1900 --
#      reporting "no conflicts" because it can no longer see any. A check whose
#      failure is indistinguishable from its success.
#   2. The base branch derives from the checkout this script lives in, so lanes
#      branch off Chrono's working branch. Chrono rebases that branch; the lane's
#      base is then rewritten mid-flight and integration dies with "target branch
#      no longer descends from the worktree base" -- discarding the finished work.
#      Lane 6100 was lost exactly this way.
#
# The main checkout's branch only ever moves forward (board integration appends),
# so it is the one safe base. Nothing legitimate dispatches from a worktree:
# board-supervisor never re-invokes this script, and workers do not dispatch.
if [[ "$(git -C "$VAULT_ROOT" rev-parse --git-dir 2>/dev/null)" \
   != "$(git -C "$VAULT_ROOT" rev-parse --git-common-dir 2>/dev/null)" ]]; then
    _vs_main_checkout="$(cd "$(git -C "$VAULT_ROOT" rev-parse --git-common-dir)/.." && pwd -P)"
    echo "ERROR: refusing to dispatch from a linked worktree (${VAULT_ROOT})." >&2
    echo "  The task registry here is a stub, so write_scope conflict detection would" >&2
    echo "  silently pass, and lanes would branch off a branch that gets rebased." >&2
    echo "  Run from the main checkout instead: ${_vs_main_checkout}" >&2
    exit 1
fi
TOOLKIT="${SQUAD_CODE_ROOT}/shared/dispatch-toolkit.sh"
RUNTIME_MAP="${SQUAD_CODE_ROOT}/shared/specialist-runtime-map.tsv"
VERIFICATION_CONTRACT_HELPER="${SQUAD_CODE_ROOT}/scripts/python/verification_contract.py"
DISPATCH_CONTEXT_BUILDER="${SQUAD_CODE_ROOT}/scripts/python/dispatch_context_builder.py"
if [[ -f "${VAULT_ROOT}/scripts/python/dispatch_context_builder.py" && ! "${VAULT_ROOT}/scripts/python/dispatch_context_builder.py" -ef "$DISPATCH_CONTEXT_BUILDER" ]]; then
    DISPATCH_CONTEXT_BUILDER="${VAULT_ROOT}/scripts/python/dispatch_context_builder.py"
fi
PLAN_ITEM_BINDING="${SQUAD_CODE_ROOT}/scripts/python/plan_item_binding.py"
DISPATCH_PREFLIGHT="${SQUAD_CODE_ROOT}/scripts/python/dispatch_preflight.py"
if [[ -f "${VAULT_ROOT}/scripts/python/dispatch_preflight.py" && ! "${VAULT_ROOT}/scripts/python/dispatch_preflight.py" -ef "$DISPATCH_PREFLIGHT" ]]; then
    DISPATCH_PREFLIGHT="${VAULT_ROOT}/scripts/python/dispatch_preflight.py"
fi
BOARD_SUPERVISOR="${VAULT_ROOT}/bin/board-supervisor.sh"
SQUAD_DISPATCH_MODE="${SQUAD_DISPATCH_MODE:-board}"
BOARD_ADMITTED_TASK_IDS=() BOARD_ADMITTED_HASHES=()
# SQUAD_BASE_BRANCH derives from the checkout's current branch (on any
# branch, e.g. consolidation, not just a hardcoded v2). A caller-set override
# always wins; only derive when unset. `git branch --show-current` prints
# empty and exits 0 on detached HEAD, and the non-repo case lands here too --
# there is no second signal to fall back on, git already gave its
# authoritative answer. Die rather than guess v2: board-supervisor.sh's own
# detached-HEAD refusal (see its comment below) never fires when reached
# through this script, because this export already leaves it non-empty --
# this is the one place the refusal must actually happen.
if [[ -z "${SQUAD_BASE_BRANCH:-}" ]]; then
    SQUAD_BASE_BRANCH="$(git -C "$VAULT_ROOT" branch --show-current 2>/dev/null || true)"
    if [[ -z "$SQUAD_BASE_BRANCH" ]]; then
        echo "ERROR: SQUAD_BASE_BRANCH is unset and could not be derived from the checkout (detached HEAD or non-repo); refusing to guess a base branch." >&2
        exit 1
    fi
fi
export SQUAD_BASE_BRANCH

# ── helpers ──────────────────────────────────────────────────────────────────

# Armed after registry insertion; the settle helper fails closed unless it can
# prove either queued/no-attempt or an exact descriptor-absent detach abort.
TASK_REGISTERED=0
BOARD_ABORT_PROVEN=0

settle_registered_task_cancelled() {
    [[ "$TASK_REGISTERED" == "1" ]] || return 0
    TASK_REGISTERED=0
    SETTLE_REASON_VALUE="$1" BOARD_ABORT_PROVEN_VALUE="${BOARD_ABORT_PROVEN:-0}" \
        BOARD_ATTEMPT_VALUE="${DELIVERY_ATTEMPT_ID:-}" BOARD_GENERATION_VALUE="${DELIVERY_GENERATION:-0}" \
        python3 - "$VAULT_ROOT" "$TASK_ID" <<'PYEOF' >&2 || true
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

root = Path(sys.argv[1])
task_id = sys.argv[2]
sys.path.insert(0, str(root / "scripts" / "python"))
import registry_reconciler as rr

now = datetime.now(timezone.utc)
reason = " ".join(os.environ.get("SETTLE_REASON_VALUE", "").split())[:2000]
with rr.locked_registry():
    registry = rr.load_registry()
    entry = registry.get(task_id)
    if not isinstance(entry, dict):
        raise SystemExit(0)
    queued = entry.get("delivery_state") == "queued" and int(entry.get("delivery_attempt_count") or 0) == 0 \
        and not entry.get("claimed_at") and not entry.get("started_at")
    attempt = os.environ.get("BOARD_ATTEMPT_VALUE", "")
    generation = int(os.environ.get("BOARD_GENERATION_VALUE") or 0)
    safe_attempt = attempt.isascii() and 0 < len(attempt) <= 200 and all(char.isalnum() or char in "._-" for char in attempt)
    base = root / "_state" / "board-dispatch" / f"{task_id}.{attempt}"
    history = entry.get("delivery_history")
    exact_board_marker = isinstance(history, list) and any(isinstance(item, dict)
        and item.get("event") == "in-progress" and item.get("transport") == "board-supervisor"
        and item.get("attempt_id") == attempt and type(item.get("generation")) is int
        and item.get("generation") == generation for item in history)
    detach_abort = os.environ.get("BOARD_ABORT_PROVEN_VALUE") == "1" and safe_attempt \
        and entry.get("delivery_state") == "in-progress" and entry.get("delivery_attempt_id") == attempt \
        and type(entry.get("delivery_generation")) is int and entry.get("delivery_generation") == generation \
        and entry.get("claimed_at") \
        and entry.get("started_at") and exact_board_marker and not entry.get("delivery_worker_id") \
        and not any(os.path.lexists(f"{base}{suffix}") for suffix in (".dispatch.json", ".receipt.json"))
    if entry.get("status") != "in-flight" or not (queued or detach_abort):
        raise SystemExit(0)
    rr.mark_delivery_terminal(task_id, entry, now, "never-launched")
    entry["status"] = "cancelled"
    entry["never_launched_reason"] = (
        f"dispatcher aborted before launch: {reason}" if reason
        else "dispatcher aborted before launch"
    )
    entry["completed_at"] = now.isoformat()
    entry["reconciled_at"] = now.isoformat()
    entry["auto_reconciled_at"] = now.isoformat()
    rr.atomic_write(
        rr.REGISTRY_PATH,
        json.dumps(registry, indent=2, ensure_ascii=False) + "\n",
    )
print(f"  → Released write_scope for {task_id} (cancelled; never launched)")
PYEOF
}

die()  { settle_registered_task_cancelled "$*"; [[ -z "${WORKING_COPY:-}" || ! -f "$WORKING_COPY" || -L "$WORKING_COPY" ]] || rm -f -- "$WORKING_COPY"; echo "ERROR: $*" >&2; exit 1; }
info() { echo "  → $*"; }

# Normalize only an in-vault absolute artifact for blocked settlement.
board_settlement_artifact() {
    local artifact="$1" logical physical
    [[ "$artifact" == /* ]] || { printf '%s\n' "$artifact"; return 0; }
    logical="${VAULT_ROOT%/}"
    physical="$(cd "$VAULT_ROOT" 2>/dev/null && pwd -P)" || physical="$logical"
    case "$artifact" in
        "${logical}/"*)  printf '%s\n' "${artifact#"${logical}/"}" ;;
        "${physical}/"*) printf '%s\n' "${artifact#"${physical}/"}" ;;
        *)               printf '%s\n' "$artifact" ;;
    esac
}

board_host_admit() {
    local packet physical task_id decision digest vector_sha admitted_vector preflight preflight_hash
    local -a admission_args=(--repo-root "$VAULT_ROOT") vector_fields=()
    BOARD_ADMITTED_TASK_IDS=() BOARD_ADMITTED_HASHES=()
    (( $# > 0 )) || die "board host admission requires a candidate vector"
    [[ -f "$DISPATCH_PREFLIGHT" ]] || die "missing dispatch preflight: ${DISPATCH_PREFLIGHT}"
    for packet in "$@"; do
        physical="$(cd "$(dirname "$packet")" && pwd -P)/$(basename "$packet")" || die "cannot resolve admission packet"
        task_id="$(frontmatter_field "$physical" "id")" || die "cannot read admission task id"
        # Stdout is the machine channel consumed below; leave stderr inherited
        # so warnings and refusal diagnostics remain visible without corrupting
        # the single JSON verdict.
        if ! preflight="$(python3 "$DISPATCH_PREFLIGHT" --repo-root "$VAULT_ROOT" --packet "$physical")"; then die "dispatch preflight refused: ${preflight}"; fi
        preflight_hash="$(python3 -c 'import json,sys; print(json.load(sys.stdin).get("packet_sha256", ""))' <<<"$preflight")" || die "dispatch preflight returned invalid JSON"
        digest="$(shasum -a 256 "$physical" | awk '{print $1}')" || die "cannot hash admission packet"
        [[ "$digest" == "$preflight_hash" ]] || die "dispatch preflight packet binding changed before host admission"
        info "Dispatch preflight: ${preflight}"
        BOARD_ADMITTED_TASK_IDS+=("$task_id") BOARD_ADMITTED_HASHES+=("$digest")
        vector_fields+=("$physical" "$task_id" "$digest")
        admission_args+=(--candidate "$physical" "$task_id" "$digest")
    done
    vector_sha="$(printf '%s\0' "${vector_fields[@]}" | shasum -a 256 | awk '{print $1}')" || die "cannot hash admission vector"
    admission_args+=(--vector-sha256 "$vector_sha")
    # A QUEUE verdict means "wait", not "fail".
    #
    # host_admission.py already models backpressure correctly: it returns
    # `{"action": "queue", "backoff_seconds": N}` when the host is momentarily
    # too loaded, which is a request to retry. This call site used to `die` on
    # it -- while printing the word "queued" -- so a saturated host turned every
    # correct dispatch into a dead one. Measured 2026-08-31: clause-4 refused
    # three dispatches in a session on genuine memory pressure, and each was
    # lost rather than delayed, on a machine that used to run 8 lanes at once.
    # Backpressure being real is evidence the budget works, not that finished
    # work should be discarded.
    #
    # Retry on the admission's own backoff up to a bounded budget, then give up
    # loudly. A non-queue verdict (a real refusal) still dies immediately.
    local admission_waited=0 admission_action admission_backoff admission_budget
    admission_budget="${SQUAD_ADMISSION_MAX_WAIT_SECONDS:-900}"
    [[ "$admission_budget" =~ ^[0-9]+$ ]] || die "SQUAD_ADMISSION_MAX_WAIT_SECONDS must be an integer"
    while ! decision="$(python3 "${VAULT_ROOT}/scripts/python/host_admission.py" "${admission_args[@]}")"; do
        admission_action="$(python3 -c 'import json,sys
try: print(json.load(sys.stdin).get("action",""))
except Exception: print("")' <<<"$decision")"
        [[ "$admission_action" == "queue" ]] \
            || die "board host admission refused candidate vector: ${decision}"
        admission_backoff="$(python3 -c 'import json,sys
try:
    v=json.load(sys.stdin).get("backoff_seconds",5)
    print(v if isinstance(v,int) and 0 < v <= 60 else 5)
except Exception: print(5)' <<<"$decision")"
        if (( admission_waited + admission_backoff > admission_budget )); then
            die "board host admission still queued after ${admission_waited}s (budget ${admission_budget}s): ${decision}"
        fi
        info "Board host admission queued; retrying in ${admission_backoff}s (waited ${admission_waited}s/${admission_budget}s)"
        sleep "$admission_backoff"
        admission_waited=$(( admission_waited + admission_backoff ))
    done
    (( admission_waited > 0 )) && info "Board host admission cleared after ${admission_waited}s of backpressure"
    admitted_vector="$(python3 -c 'import json,sys; print(json.load(sys.stdin).get("candidate_vector_sha256", ""))' <<<"$decision")" || die "board host admission returned invalid JSON"
    [[ "$admitted_vector" == "$vector_sha" ]] || die "candidate vector binding mismatch"
    info "Board host admission: ${decision}"
}

admitted_packet_bytes() {
    local file="$1" index="${2:-0}" digest task_id
    [[ "$index" =~ ^[0-9]+$ && -n "${BOARD_ADMITTED_HASHES[$index]+x}" ]] || return 1
    digest="$(shasum -a 256 "$file" | awk '{print $1}')" || return 1; task_id="$(frontmatter_field "$file" "id")" || return 1
    [[ "$digest" == "${BOARD_ADMITTED_HASHES[$index]}" && "$task_id" == "${BOARD_ADMITTED_TASK_IDS[$index]}" ]]
}

frontmatter_field() {
    local file="$1" field="$2"
    awk "
        /^---/{p=!p; next}
        p && /^${field}:/ {
            sub(/^${field}: */, \"\")
            print
            exit
        }
    " "$file"
}

[[ -r "${SQUAD_CODE_ROOT}/shared/send-task-input-guards.sh" ]] \
    || die "missing or unreadable send-task input guards: ${SQUAD_CODE_ROOT}/shared/send-task-input-guards.sh"
# shellcheck source=../shared/send-task-input-guards.sh
source "${SQUAD_CODE_ROOT}/shared/send-task-input-guards.sh" \
    || die "failed to load send-task input guards: ${SQUAD_CODE_ROOT}/shared/send-task-input-guards.sh"

task_frontmatter_field() {
    local field="$1"
    TASK_FRONTMATTER_JSON_VALUE="$TASK_FRONTMATTER_JSON" \
        python3 - "$field" <<'PYEOF'
import json
import os
import sys

snapshot = json.loads(os.environ["TASK_FRONTMATTER_JSON_VALUE"])
value = snapshot["fields"].get(sys.argv[1], "")
if not isinstance(value, str):
    raise SystemExit("task frontmatter snapshot contains a non-string field")
print(value, end="")
PYEOF
}

task_frontmatter_has_field() {
    TASK_FRONTMATTER_JSON_VALUE="$TASK_FRONTMATTER_JSON" python3 -c \
        'import json,os,sys; sys.exit(sys.argv[1] not in json.loads(os.environ["TASK_FRONTMATTER_JSON_VALUE"])["fields"])' "$1"
}

# One inline-list parser for every path list a packet may carry (write_scope and
# authorized_delete_paths). A second parser would be a parser differential -- the
# exact class CC-04 removed -- so the field name travels as a message label only.
parse_inline_path_list() {
    local scope_raw="$1" field_label="${2:-write_scope}"
    WRITE_SCOPE_RAW_VALUE="$scope_raw" INLINE_LIST_FIELD_VALUE="$field_label" \
        python3 - <<'PYEOF'
import json
import os

field = os.environ.get("INLINE_LIST_FIELD_VALUE", "write_scope")
raw = os.environ.get("WRITE_SCOPE_RAW_VALUE", "").strip()
if not raw:
    print("[]")
    raise SystemExit(0)
if not (raw.startswith("[") and raw.endswith("]")):
    raise SystemExit("expected a single-line YAML inline list")

items = []
token = []
quote = None
quoted = False
closed_quote = False
escaped = False
for character in raw[1:-1]:
    if quote is not None:
        if escaped:
            token.append(character)
            escaped = False
        elif quote == '"' and character == "\\":
            escaped = True
        elif character == quote:
            quote = None
            closed_quote = True
        else:
            token.append(character)
        continue
    if character in {"'", '"'}:
        if "".join(token).strip() or closed_quote:
            raise SystemExit(f"quotes must wrap an entire {field} item")
        quote = character
        quoted = True
    elif character == ",":
        value = "".join(token).strip()
        if not value and not quoted:
            raise SystemExit(f"{field} contains an empty item")
        items.append(value)
        token = []
        quoted = False
        closed_quote = False
    elif closed_quote:
        if not character.isspace():
            raise SystemExit(f"unexpected data after a quoted {field} item")
    elif ord(character) < 0x20:
        raise SystemExit(f"{field} contains a control character")
    else:
        token.append(character)
if quote is not None or escaped:
    raise SystemExit(f"{field} contains an unterminated quoted item")
value = "".join(token).strip()
if value or quoted:
    items.append(value)
elif items:
    raise SystemExit(f"{field} contains an empty item")
if any(not item for item in items):
    raise SystemExit(f"{field} items must be non-empty")
print(json.dumps(items, ensure_ascii=False, separators=(",", ":")))
PYEOF
}

parse_review_triggers() {
    local raw="$1" parsed
    parsed="$(parse_inline_path_list "$raw" review_triggers)" || return 1
    REVIEW_TRIGGERS_JSON_VALUE="$parsed" python3 - <<'PYEOF'
import json
import os

allowed = {
    "blast_radius",
    "adversarial_claim",
    "deciding_measurement",
    "architecture",
}
items = json.loads(os.environ["REVIEW_TRIGGERS_JSON_VALUE"])
unknown = sorted(set(items) - allowed)
if unknown:
    raise SystemExit(
        "review_triggers contains unknown value(s): " + ", ".join(unknown)
    )
if len(items) != len(set(items)):
    raise SystemExit("review_triggers contains duplicate values")
print(json.dumps(items, separators=(",", ":")))
PYEOF
}

add_review_trigger() {
    python3 -c 'import json,sys; items, new = json.loads(sys.argv[1]), sys.argv[2]
print(json.dumps(items + [new] * (new not in items), separators=(",", ":")))' "$REVIEW_TRIGGERS_JSON" "$1"
}

derive_verification_contract_snapshot() {
    [[ -f "$VERIFICATION_CONTRACT_HELPER" ]] \
        || die "missing verification contract helper: ${VERIFICATION_CONTRACT_HELPER}"
    local admission_json result
    admission_json="$(
        TASK_ID_VALUE="$TASK_ID" RUN_ID_VALUE="$RUN_ID" MODE_VALUE="$MODE" \
        RESULT_TYPE_VALUE="$RESULT_TYPE" TO_MODEL_VALUE="$TO_MODEL" \
        AUTHORIZED_DELETE_PATHS_VALUE="$AUTHORIZED_DELETE_PATHS_JSON" \
        MANDATORY_REVIEW_VALUE="$MANDATORY_REVIEW" \
        REVIEW_TRIGGERS_VALUE="$REVIEW_TRIGGERS_JSON" \
        MAP_OPERATOR_GATE_VALUE="$MAP_OPERATOR_GATE" python3 - <<'PYEOF'
import json
import os

runtime_raw = os.environ.get("MAP_OPERATOR_GATE_VALUE", "")
try:
    runtime_gates = json.loads(runtime_raw) if runtime_raw else []
except json.JSONDecodeError:
    runtime_gates = [
        item.strip().strip("[]\"'")
        for item in runtime_raw.split(",")
        if item.strip().strip("[]\"'")
    ]
if runtime_gates in (None, "none"):
    runtime_gates = []
elif isinstance(runtime_gates, str):
    runtime_gates = [runtime_gates]

admission = {
    "task_id": os.environ["TASK_ID_VALUE"],
    "run_id": os.environ.get("RUN_ID_VALUE", ""),
    "mode": os.environ["MODE_VALUE"],
    "result_type": os.environ.get("RESULT_TYPE_VALUE", "") or "normal",
    "to_model": os.environ["TO_MODEL_VALUE"],
    "dispatch_kind": "single",
    "capability": None,
    "runtime_map_gates": runtime_gates,
    # The producer half of the derived deliverable-review demand. Before this,
    # the contract hardcoded required=True for every dispatch while
    # mandatory_review came from the four change-level triggers and was usually
    # false, so every worker asked for a review that policy said was not owed
    # and the task stayed open forever: 46 accumulated that way. Absent or
    # non-bool still fails closed to True in the contract.
    "review_required": (
        os.environ.get("MANDATORY_REVIEW_VALUE", "").strip().lower() == "true"
        or bool(json.loads(os.environ.get("REVIEW_TRIGGERS_VALUE", "") or "[]"))
    ),
}

# Present iff non-empty, mirroring the rule the contract enforces: an admission
# carrying an explicit [] re-derives to a contract without the key, so omitting
# it here keeps every no-deletion admission byte-identical to before.
# NOTE: bash lexes this heredoc inside a command substitution, so the count of
# the ASCII apostrophe character in this body must stay EVEN or the whole file
# fails to parse. Avoid contractions here.
authorized_delete_paths = json.loads(
    os.environ.get("AUTHORIZED_DELETE_PATHS_VALUE", "") or "[]"
)
if authorized_delete_paths:
    admission["authorized_delete_paths"] = authorized_delete_paths

print(json.dumps(admission, separators=(",", ":")))
PYEOF
    )" || die "failed to build verification contract admission"
    # Preserve the helper's typed field-level reason on the single failure line.
    if ! result="$(python3 "$VERIFICATION_CONTRACT_HELPER" derive --admission-json "$admission_json" 2>&1)"; then
        die "typed verification contract admission failed: $(
            printf '%s' "$result" | tr '\n' ' ' | sed 's/  */ /g; s/ *$//'
        )"
    fi
    VERIFICATION_CONTRACT_JSON="$(python3 -c 'import json,sys; print(json.dumps(json.load(sys.stdin)["verification_contract"], separators=(",",":"), ensure_ascii=False))' <<<"$result")"
    VERIFICATION_CONTRACT_SHA256="$(python3 -c 'import json,sys; print(json.load(sys.stdin)["verification_contract_sha256"])' <<<"$result")"
    AUTHOR_FAMILY="$(python3 -c 'import json,sys; print(json.load(sys.stdin)["verification_contract"]["author_family"])' <<<"$result")"
}

inject_verification_contract() {
    local contract_copy
    contract_copy=$(mktemp "${TASK_FILE%.md}.verification.md.XXXXXX")
    awk \
        -v author_family="$AUTHOR_FAMILY" \
        -v contract="$VERIFICATION_CONTRACT_JSON" \
        -v contract_sha="$VERIFICATION_CONTRACT_SHA256" '
        NR == 1 && $0 == "---" { in_frontmatter=1; print; next }
        in_frontmatter && $0 == "---" && !inserted {
            print "author_family: " author_family
            print "verification_contract: " contract
            print "verification_contract_sha256: " contract_sha
            inserted=1
            in_frontmatter=0
        }
        { print }
        END { if (!inserted) exit 42 }
    ' "$WORKING_COPY" > "$contract_copy" \
        || die "failed to inject verification contract frontmatter"
    mv "$contract_copy" "$WORKING_COPY"
}

assemble_dispatch_packet() {
# Assemble the contract, toolkit and versioned paths exactly as published.
# Extracted so `--dry-run` can preflight the ASSEMBLED packet rather than the
# raw one. Checking the raw packet would be worse than useless: it carries no
# `verification_contract` row yet and none of the injected body, so the
# contract validator and the assembled-prompt ceiling would both judge a file
# that never launches. Body left unindented because it embeds heredocs.
# Sets ACTUAL_TASK_FILE (and RETURN_ARTIFACT under per_task_versioning).
# ── ITEM 4: inject toolkit + no-delete rule ───────────────────────────────────
# Attach the required worker and deletion rules to a working copy.

WORKING_COPY=$(mktemp "${TASK_FILE%.md}.working.md.XXXXXX")
cp "$TASK_FILE" "$WORKING_COPY"

# `none` is admission evidence, not review provenance. The launch context's
# reconciliation echo intentionally accepts only task ids, so erase only this
# sentinel from the post-admission working copy. A real target remains in the
# assembled packet and is projected into both registry and launch authority.
if [[ "$REVIEWS_DECLARATION" == "none" ]]; then
    ORDINARY_COPY=$(mktemp "${TASK_FILE%.md}.ordinary.md.XXXXXX")
    awk '
        NR == 1 && $0 == "---" { in_frontmatter=1; print; next }
        in_frontmatter && $0 == "---" { in_frontmatter=0; print; next }
        in_frontmatter && /^reviews:[[:space:]]*none[[:space:]]*$/ { next }
        { print }
    ' "$WORKING_COPY" > "$ORDINARY_COPY" \
        || die "failed to normalize ordinary reviews declaration"
    mv "$ORDINARY_COPY" "$WORKING_COPY"
fi

if [[ -n "$VERIFICATION_CONTRACT_SHA256" ]]; then
    inject_verification_contract
fi

[[ -f "$TOOLKIT" ]] || die "missing worker rules: $TOOLKIT"
bash "$TOOLKIT" "$MAILBOX_NAMESPACE" "$TO_MODEL" "$MODE" "$SPECIALIST" >> "$WORKING_COPY" \
    || die "failed to assemble worker rules for $SPECIALIST"
info "Toolkit injected for ${MAILBOX_NAMESPACE}/${TO_MODEL}"

if [[ -n "$VERIFICATION_CONTRACT_SHA256" ]]; then
    cat >> "$WORKING_COPY" <<EOF

## Verification contract

Echo \`verification_contract\` and \`verification_contract_sha256\` from the frontmatter exactly in your run manifest (author family \`${AUTHOR_FAMILY}\`).
EOF
fi

# ── ITEM 3: per-task version dirs ─────────────────────────────────────────────
# If per_task_versioning: true, rewrite return_artifact path to embed TASK-ID
# as a subdirectory. Prevents output collisions across SUPP dispatches.

ACTUAL_TASK_FILE="$WORKING_COPY"
if [[ "$PER_TASK_VERSIONING" == "true" ]]; then
    if [[ -n "$RETURN_ARTIFACT" ]]; then
        ART_DIR=$(dirname "$RETURN_ARTIFACT")
        ART_FILE=$(basename "$RETURN_ARTIFACT")
        NEW_ART="${ART_DIR}/${TASK_ID}/${ART_FILE}"
        VERSIONED_COPY=$(mktemp "${TASK_FILE%.md}.versioned.md.XXXXXX")
        sed "s|return_artifact:.*|return_artifact: ${NEW_ART}|" "$WORKING_COPY" > "$VERSIONED_COPY"
        ACTUAL_TASK_FILE="$VERSIONED_COPY"
        RETURN_ARTIFACT="$NEW_ART"
        info "Per-task versioning: return_artifact → ${NEW_ART}"
    fi
fi

}

map_field() {
    local specialist="$1" field_index="$2"
    [[ -f "$RUNTIME_MAP" ]] || return 1
    awk -F '\t' -v s="$specialist" -v idx="$field_index" '$1 == s {print $idx; exit}' "$RUNTIME_MAP"
}

ranked_route_selection() {
    local specialist="$1" selected_model="$2"
    [[ -f "$RUNTIME_MAP" ]] || return 1
    awk -F '\t' -v s="$specialist" -v selected="$selected_model" '
        NR == 1 {
            for (column = 1; column <= NF; column++) {
                if ($column ~ /^(primary|backup|escalate|review|throughput)_lane$/) {
                    route_columns[++route_count] = column
                }
            }
            next
        }
        $1 == s {
            if (selected == "gpt-codex") selected = "codex"
            for (position = 1; position <= route_count; position++) {
                lane = $(route_columns[position])
                if (lane == "gpt-codex") lane = "codex"
                if (lane == "" || lane == "none" || seen[lane]++) continue
                rank++
                routes = routes (routes == "" ? "" : ",") lane "(" rank ")"
                if (lane == selected) selected_rank = rank
            }
            selected_route = selected "(" (selected_rank ? selected_rank : "unranked") ")"
            print "routes=[" routes "] selected=" selected_route
            found = 1
            exit
        }
        END { if (!found) exit 1 }
    ' "$RUNTIME_MAP"
}

validate_native_adapter() {
    local model="$1" specialist="$2" adapter agent_name
    case "$model" in
        gpt-codex)
            adapter="${VAULT_ROOT}/model-lanes/gpt-codex/.codex/agents/${specialist}.toml"
            agent_name="${specialist//-/_}"
            [[ -f "$adapter" ]] || die "predispatch blocked: missing Codex adapter for specialist '${specialist}'"
            grep -q "name = \"${agent_name}\"" "$adapter" || die "predispatch blocked: Codex adapter name mismatch for specialist '${specialist}'"
            ;;
        claude)
            adapter="${VAULT_ROOT}/model-lanes/claude/.claude/agents/${specialist}.md"
            [[ -f "$adapter" ]] || die "predispatch blocked: missing Claude adapter for specialist '${specialist}'"
            [[ "$(head -n 1 "$adapter")" == "---" ]] || die "predispatch blocked: Claude adapter missing YAML frontmatter for specialist '${specialist}'"
            ;;
        gemini)
            adapter="${VAULT_ROOT}/model-lanes/gemini/.gemini/agents/${specialist}.md"
            [[ -f "$adapter" ]] || die "predispatch blocked: missing Gemini adapter for specialist '${specialist}'"
            [[ "$(head -n 1 "$adapter")" == "---" ]] || die "predispatch blocked: Gemini adapter missing YAML frontmatter for specialist '${specialist}'"
            grep -q "^name: ${specialist}$" "$adapter" || die "predispatch blocked: Gemini adapter name mismatch for specialist '${specialist}'"
            ;;
        grok)
            adapter="${VAULT_ROOT}/model-lanes/grok/.grok/agents/${specialist}.yaml"
            [[ -f "$adapter" ]] || die "predispatch blocked: missing Grok adapter for specialist '${specialist}'"
            grep -q "^[[:space:]]*${specialist}:" "${VAULT_ROOT}/model-lanes/grok/main.yaml" || die "predispatch blocked: Grok main.yaml missing subagent '${specialist}'"
            ;;
    esac
    python3 "${VAULT_ROOT}/scripts/python/lane_adapter_registry.py" \
        --repo-root "$VAULT_ROOT" --lane "$model" --validate-adapter "$adapter" >/dev/null \
        || die "predispatch blocked: adapter violates the ${model} lane capability registry for specialist '${specialist}'"
}

validate_task_capabilities() {
    local task_file="$1" target_model="$2" latest_audit
    latest_audit="$(find "${VAULT_ROOT}/_state/audit-logs" -maxdepth 1 -name '*-mcp-audit.md' -type f -print 2>/dev/null | sort | tail -1 || true)"
    python3 - "$task_file" "$latest_audit" \
        "${VAULT_ROOT}/shared/registries/skill-tool-registry.tsv" "$target_model" <<'PYEOF'
import csv
import re
import sys
from pathlib import Path

task_path = Path(sys.argv[1])
audit_path = Path(sys.argv[2]) if len(sys.argv) > 2 and sys.argv[2] else None
registry_path = Path(sys.argv[3])
target_lane = {"gpt-codex": "codex"}.get(sys.argv[4], sys.argv[4])
text = task_path.read_text(errors="replace")

legacy_aliases = {
    "brave_search": "Brave Search",
    "apify_search": "Apify",
    "serper_search": "Serper",
}
blocked_states = {"no", "needs-research", "catalog-absent", "needs_tool"}
registry: dict[str, dict[str, str]] = {}
if registry_path.exists():
    with registry_path.open(encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle, delimiter="\t"):
            if row.get("record_kind") == "tool":
                registry[row["name"]] = row

def explicit_registry_references() -> set[str]:
    references = {
        canonical
        for alias, canonical in legacy_aliases.items()
        if re.search(rf"(?<![A-Za-z0-9_]){re.escape(alias)}(?![A-Za-z0-9_])", text)
    }
    for quoted in re.findall(r"`([^`]+)`", text):
        if quoted in registry:
            references.add(quoted)
    return references

issues = []
warnings = []
if not registry and any(
    re.search(rf"(?<![A-Za-z0-9_]){re.escape(alias)}(?![A-Za-z0-9_])", text)
    for alias in legacy_aliases
):
    issues.append("tool-registry-unavailable:cannot verify referenced registry tool")
for name in sorted(explicit_registry_references()):
    row = registry.get(name)
    if row is None:
        issues.append(f"unregistered-tool:{name}")
        continue
    state = row["verified_state"]
    lanes = {lane.strip() for lane in re.split(r"[,|+]", row["lanes"]) if lane.strip()}
    if state in blocked_states:
        issues.append(f"unavailable-tool:{name} (registry-state:{state})")
    elif target_lane not in lanes and "all" not in lanes and "direct-api" not in lanes:
        warnings.append(
            f"tool-lane-mismatch:{name} (registry-lanes:{','.join(sorted(lanes))}; target:{target_lane})"
        )

# This child-tool spelling is a runtime-schema claim, not a registry tool name.
# Keep it fail-closed until a registry row or tools/list proof makes it citable.
if re.search(r"(?<![A-Za-z0-9_])elevenlabs__check_subscription(?![A-Za-z0-9_])", text):
    issues.append("unavailable-tool:elevenlabs__check_subscription (absent from governed wrapper schema)")

tools_by_server: dict[str, set[str]] = {}
if audit_path and audit_path.exists():
    for line in audit_path.read_text(errors="replace").splitlines():
        match = re.match(r"- (chrono-[a-z-]+): .* tools=([^ ]+)", line)
        if not match:
            continue
        server, tools_csv = match.groups()
        tools = {tool for tool in tools_csv.split(",") if tool and tool != "none"}
        tools_by_server.setdefault(server, set()).update(tools)
else:
    warnings.append(
        "MCP tools/list audit unavailable: no audit log found; live tool availability "
        "is UNMEASURED, and explicit MCP tool references still require tools/list proof"
    )

patterns = [
    re.compile(r"`?(chrono-[a-z-]+)`?\s+MCP server's\s+`?([A-Za-z_][A-Za-z0-9_]*)`?\s+tool", re.I),
    re.compile(r"`?(chrono-[a-z-]+)`?\s+MCP\s+tool\s+`?([A-Za-z_][A-Za-z0-9_]*)`?", re.I),
]
for pattern in patterns:
    for server, tool in pattern.findall(text):
        if server not in tools_by_server:
            issues.append(f"unverified-mcp-server:{server} has no tools/list proof in latest audit")
            continue
        if tool not in tools_by_server[server]:
            available = ",".join(sorted(tools_by_server[server])) or "none"
            issues.append(f"unavailable-tool:{server}.{tool} (available:{available})")

if warnings:
    print("predispatch capability warning: " + "; ".join(sorted(set(warnings))), file=sys.stderr)
if issues:
    print("predispatch capability validation failed: " + "; ".join(sorted(set(issues))), file=sys.stderr)
    raise SystemExit(1)
PYEOF
}

# Manual/compat reconciliation; the outbox watcher calls registry-reconciler.sh --task-id directly.
# Requires a valid landed envelope or guarded return artifact; never force-promotes a task.

if [[ "${1:-}" == "--close-task" ]]; then
    CLOSE_ID="${2:-}"
    [[ -z "$CLOSE_ID" ]] && die "Usage: $0 --close-task <TASK-ID>"
    exec "${VAULT_ROOT}/bin/registry-reconciler.sh" --task-id "$CLOSE_ID"
fi

# ── arg parse ─────────────────────────────────────────────────────────────────

send_task_main() {
TASK_FILE=""
DRY_RUN=false

while [[ $# -gt 0 ]]; do
    case "$1" in
        --nudge-pane|--nudge-unavailable) die "pane nudge options are unsupported" ;;
        --dry-run)    DRY_RUN=true; shift ;;
        --*)          die "unsupported option '$1'; dispatch one ordinary task packet per call" ;;
        *)
            [[ -z "$TASK_FILE" ]] || die "only one task file may be dispatched per call"
            TASK_FILE="$1"
            shift
            ;;
    esac
done

[[ -z "$TASK_FILE" ]] && die "Usage: $0 <task-file> [--dry-run]"
[[ -f "$TASK_FILE" ]] || die "Task file not found: $TASK_FILE"
[[ "$SQUAD_DISPATCH_MODE" == "board" ]] \
    || die "pane transport is unsupported; expected SQUAD_DISPATCH_MODE=board"

# ── read task metadata ────────────────────────────────────────────────────────

# MED5 (wave-2): command substitution silently strips NUL bytes, so a raw NUL in
# the id frontmatter would collide to a different valid id instead of being
# rejected (overwrite / identity ambiguity). A task packet must never contain a
# NUL byte — validate the raw file bytes before parsing/trusting any frontmatter
# field, because $(frontmatter_field ...) can no longer reveal an embedded NUL.
# Both references are read-only: tr filters stdin and cmp compares that stream
# with the original bytes. ShellCheck cannot infer that cmp never writes it.
# shellcheck disable=SC2094
if [[ -f "$TASK_FILE" ]] && ! LC_ALL=C tr -d '\000' < "$TASK_FILE" | cmp -s - "$TASK_FILE"; then
    die "invalid task file (contains a NUL byte): $TASK_FILE"
fi

if ! TASK_FRONTMATTER_JSON="$(parse_task_frontmatter "$TASK_FILE" 2>&1)"; then
    die "invalid task frontmatter: ${TASK_FRONTMATTER_JSON}"
fi

TASK_ID=$(task_frontmatter_field "id")
TO_LEAD=$(task_frontmatter_field "to_lead")
# shellcheck disable=SC2034  # retained compatibility metadata for legacy packets
RUN_ID=$(task_frontmatter_field "run_id")
RESULT_TYPE=$(task_frontmatter_field "result_type")
WRITE_SCOPE_RAW=$(task_frontmatter_field "write_scope")
AUTHORIZED_DELETE_PATHS_RAW=$(task_frontmatter_field "authorized_delete_paths")
PER_TASK_VERSIONING=$(task_frontmatter_field "per_task_versioning")
OWNING_LEAD=$(task_frontmatter_field "owning_lead")
SPECIALIST=$(task_frontmatter_field "specialist")
PRIMARY_RUNTIME=$(task_frontmatter_field "primary_runtime")
TO_MODEL=$(task_frontmatter_field "to_model")
SOURCE_NAMESPACE=$(task_frontmatter_field "source_namespace")
REVIEW_MODEL=$(task_frontmatter_field "review_model")
MANDATORY_REVIEW=$(task_frontmatter_field "mandatory_review")
REVIEW_TRIGGERS_RAW=$(task_frontmatter_field "review_triggers")
REVIEW_TRIGGERS_PRESENT=false
task_frontmatter_has_field "review_triggers" && REVIEW_TRIGGERS_PRESENT=true
REVIEWS_DECLARATION=$(task_frontmatter_field "reviews")
REVIEWS_PRESENT=false
task_frontmatter_has_field "reviews" && REVIEWS_PRESENT=true
REVIEW_CLASS=$(task_frontmatter_field "review_class")
MODEL_OVERRIDE_REASON=$(task_frontmatter_field "model_override_reason")
DIRECT_LANE_WORK_ALLOWED=$(task_frontmatter_field "direct_lane_work_allowed")
LEGACY_LEAD_DIRECT_ALLOWED=$(task_frontmatter_field "lead_direct_allowed")
PARALLEL_SAFE=$(task_frontmatter_field "parallel_safe")
RETURN_ARTIFACT=$(task_frontmatter_field "return_artifact")
SWARM_SPEC_SHA256=$(task_frontmatter_field "swarm_spec_sha256")
PLAN_ITEM_IDS_RAW=$(task_frontmatter_field "plan_item_ids") PHASE=$(task_frontmatter_field "phase")
MODE=$(task_frontmatter_field "mode")
# Absent mode means modeless; explicitly empty remains invalid; the wrapper sets it explicitly.
# Mirror resolve_packet_mode in dispatch_context_builder.py so contract derivation agrees with its gate.
# test_dryrun_parity.py pins parity; Python callers use the resolver directly rather than another copy.
MODE_PRESENT=false
task_frontmatter_has_field "mode" && MODE_PRESENT=true
if ! $MODE_PRESENT; then
    MODE="modeless"
fi
CAPABILITY=$(task_frontmatter_field "capability")
MEMORY_APERTURE=$(task_frontmatter_field "memory_aperture")
MEMORY_FOCUS=$(task_frontmatter_field "memory_focus")
CAPABILITY_PRESENT=false
AUTHOR_FAMILY=""
VERIFICATION_CONTRACT_JSON=""
VERIFICATION_CONTRACT_SHA256=""
task_frontmatter_has_field "capability" && CAPABILITY_PRESENT=true
MAP_BACKUP="none"
MAP_OPERATOR_GATE="[]"
MAP_SAFETY=""
ROUTE_RANKING=""
# Source namespaces locate role markdown only. All task transport uses this
# single collision-free mailbox; scripts/python/tests/test_board_dispatch.py
# pins it to dispatch_context_builder.CANONICAL_MAILBOX_ROOT.
MAILBOX_NAMESPACE="coding"

[[ -z "$TASK_ID" ]]  && die "Task file missing 'id' frontmatter: $TASK_FILE"
# FIX 1 (wave-2): TASK_ID becomes a path component for inbox/temp/outbox files.
# Require the exact canonical task-id format so it cannot contain a path
# separator, '.', '..', NUL, or whitespace and redirect a write outside the inbox.
CANONICAL_TASK_ID_PATTERN='^TASK-[0-9]{4}-[0-9]{2}-[0-9]{2}-[0-9]{4}-[A-Za-z0-9][A-Za-z0-9-]*$'
if [[ ! "$TASK_ID" =~ $CANONICAL_TASK_ID_PATTERN ]]; then
    die "invalid task id '${TASK_ID}': must match TASK-YYYY-MM-DD-HHMM-<suffix> (alphanumeric/hyphen)"
fi
# Mirror dispatch_context_builder.resolve_dispatch_fields before staging, registration
# or any lookup that might obscure the migration message with a missing file.
WORK_TYPE_HINT="Use specialist: light, build, media or security and omit mode."
case "$SPECIALIST" in
    light|build|media|security) ;;
    "") die "Task file missing 'specialist' frontmatter. $WORK_TYPE_HINT" ;;
    *) die "unknown specialist '${SPECIALIST}'. $WORK_TYPE_HINT" ;;
esac
if [[ "$MODE" != "modeless" ]]; then
    if [[ -n "$AUTHORIZED_DELETE_PATHS_RAW" && "$AUTHORIZED_DELETE_PATHS_RAW" != "[]" ]]; then
        die "authorized_delete_paths requires a contract-bearing packet. $WORK_TYPE_HINT"
    fi
    [[ -n "$MODE" ]] || die "task packet has an empty mode field. $WORK_TYPE_HINT"
    die "unsupported mode '${MODE}'. $WORK_TYPE_HINT"
fi
# This must precede every side effect below (mailbox creation, registration and
# launch). `none` is the deliberate ordinary-work sentinel; only a task id has
# review-target authority. Packet prose and specialist names never substitute.
if ! $REVIEWS_PRESENT; then
    die "task packet is missing required reviews declaration; use 'reviews: none' for ordinary work or a canonical task id for a review"
fi
if [[ -z "$REVIEWS_DECLARATION" ]]; then
    die "task packet carries an empty reviews declaration; use 'reviews: none' for ordinary work or a canonical task id for a review"
fi
if [[ "$REVIEWS_DECLARATION" != "none" && ! "$REVIEWS_DECLARATION" =~ $CANONICAL_TASK_ID_PATTERN ]]; then
    die "invalid reviews declaration '${REVIEWS_DECLARATION}'; expected exactly none or a canonical TASK-YYYY-MM-DD-HHMM-<suffix> id"
fi
if [[ "$REVIEWS_DECLARATION" == "$TASK_ID" ]]; then
    die "review task may not target itself: ${TASK_ID}"
fi
[[ -z "$PARALLEL_SAFE" ]] && die "Task file missing 'parallel_safe' frontmatter: $TASK_FILE"
if [[ -z "$DIRECT_LANE_WORK_ALLOWED" ]]; then
    DIRECT_LANE_WORK_ALLOWED="$LEGACY_LEAD_DIRECT_ALLOWED"
fi
[[ -z "$DIRECT_LANE_WORK_ALLOWED" ]] && die "Task file missing 'direct_lane_work_allowed' frontmatter: $TASK_FILE"

# Snapshot and retired transport fields are controller-owned. The sole retained
# cross-packet provenance field is the inert, fixed-width swarm_spec_sha256 pin.
for RESERVED_DISPATCH_FIELD in \
    capability_id capability_card_path capability_card_sha256 \
    capability_derived_state capability_gates capability_snapshot capability_state \
    author_family verification_contract verification_contract_sha256 \
    dispatch_kind swarm_parent_id swarm_spec swarm_role swarm_member_result \
    swarm_diff_path fanout_parent_id fanout_member_id panel_id panel_mode \
    panel_members panel_member_ids panel_policy panel_quorum \
    panel_timeout_seconds panel_max_parallel panel_return_contract \
    panel_member_write_scope; do
    ! task_frontmatter_has_field "$RESERVED_DISPATCH_FIELD" \
        || die "task packet may not pre-populate controller-owned field '${RESERVED_DISPATCH_FIELD}'"
done
if [[ -n "$SWARM_SPEC_SHA256" && ! "$SWARM_SPEC_SHA256" =~ ^[0-9a-f]{64}$ ]]; then
    die "swarm_spec_sha256 must be a lowercase SHA-256 digest"
fi
if $CAPABILITY_PRESENT && [[ -z "$CAPABILITY" ]]; then
    die "task packet carries an empty capability field; omit it or use 'none'"
elif $CAPABILITY_PRESENT && [[ "$CAPABILITY" != "none" ]]; then
    die "modeless dispatch cannot carry a capability card"
fi
# Temporary bridge: older prepared packets may still carry to_lead,
# owning_lead, or primary_runtime. New packets use model-lane fields and let
# this dispatcher choose the one board mailbox independently of role location.
if [[ -z "$TO_MODEL" ]]; then
    TO_MODEL="$PRIMARY_RUNTIME"
fi
if [[ -z "$REVIEW_MODEL" ]]; then
    REVIEW_MODEL="none"
fi
if [[ -z "$MANDATORY_REVIEW" ]]; then
    MANDATORY_REVIEW="false"
fi
if $REVIEW_TRIGGERS_PRESENT && [[ -z "$REVIEW_TRIGGERS_RAW" ]]; then
    die "review_triggers must be an explicit inline list; use [] for none"
elif [[ -z "$REVIEW_TRIGGERS_RAW" ]]; then
    REVIEW_TRIGGERS_RAW="[]"
fi
if [[ -z "$REVIEW_CLASS" ]]; then
    REVIEW_CLASS="standard"
fi
if [[ -z "$PRIMARY_RUNTIME" ]]; then
    PRIMARY_RUNTIME="$TO_MODEL"
fi
if [[ -z "$SOURCE_NAMESPACE" ]]; then
    SOURCE_NAMESPACE="${TO_LEAD:-$OWNING_LEAD}"
fi
if [[ -z "$TO_LEAD" ]]; then
    TO_LEAD="$SOURCE_NAMESPACE"
fi
if [[ -z "$OWNING_LEAD" ]]; then
    OWNING_LEAD="$SOURCE_NAMESPACE"
fi

[[ -z "$TO_MODEL" ]] && die "Task file missing 'to_model' frontmatter: $TASK_FILE"
[[ -z "$SOURCE_NAMESPACE" ]] && die "Task file missing 'source_namespace' frontmatter: $TASK_FILE"

case "$TO_MODEL" in
    gpt-codex|claude|gemini|grok) ;;
    *) die "invalid to_model '${TO_MODEL}'. Expected gpt-codex|claude|gemini|grok." ;;
esac
case "$REVIEW_MODEL" in
    gpt-codex|claude|gemini|grok|none) ;;
    *) die "invalid review_model '${REVIEW_MODEL}'. Expected gpt-codex|claude|gemini|grok|none." ;;
esac
[[ -n "$MEMORY_APERTURE" ]] || MEMORY_APERTURE="none" # validation-only mirror of resolve_memory_aperture() in scripts/python/dispatch_context_builder.py; pinned by scripts/python/tests/test_dispatch_memory_default.py
case "$MEMORY_APERTURE" in
    rich|focused|default|cold|pool_blind|none) ;;
    *) die "invalid memory_aperture '${MEMORY_APERTURE}'" ;;
esac
if [[ "$MEMORY_APERTURE" == "focused" ]]; then
    [[ -n "$MEMORY_FOCUS" && "$MEMORY_FOCUS" != *$'\n'* && "$MEMORY_FOCUS" != *$'\r'* ]] \
        || die "focused memory requires one exact memory_focus"
elif [[ -n "$MEMORY_FOCUS" ]]; then
    die "memory_focus is valid only with memory_aperture focused"
fi
case "$SOURCE_NAMESPACE" in
    coding|security|content|sysmgmt|research|shared|chrono) ;;
    *) die "invalid source_namespace '${SOURCE_NAMESPACE}'." ;;
esac
case "$MANDATORY_REVIEW" in
    true|false) ;;
    *) die "mandatory_review must be true or false, got '${MANDATORY_REVIEW}'." ;;
esac
case "$REVIEW_CLASS" in
    standard|factual|security-finding) ;;
    *) die "review_class must be standard, factual, or security-finding, got '${REVIEW_CLASS}'." ;;
esac
if ! REVIEW_TRIGGERS_JSON="$(parse_review_triggers "$REVIEW_TRIGGERS_RAW" 2>&1)"; then
    die "invalid review_triggers: ${REVIEW_TRIGGERS_JSON}"
fi
# Typed review classes already state why review is required, so preserve their
# stronger existing gates while recording them in the four-trigger vocabulary.
if [[ "$REVIEW_CLASS" == "security-finding" ]]; then
    REVIEW_TRIGGERS_JSON="$(add_review_trigger adversarial_claim)"
elif [[ "$REVIEW_CLASS" == "factual" ]]; then
    REVIEW_TRIGGERS_JSON="$(add_review_trigger deciding_measurement)"
elif ! $REVIEW_TRIGGERS_PRESENT && [[ "$MANDATORY_REVIEW" == "true" ]]; then
    # Compatibility for old prepared packets is loud and conservative. New
    # wrapper-authored packets always carry the explicit field.
    printf 'WARNING: legacy mandatory_review:true packet lacks review_triggers; treating it as adversarial_claim. Add the explicit field.\n' >&2
    REVIEW_TRIGGERS_JSON="$(add_review_trigger adversarial_claim)"
elif ! $REVIEW_TRIGGERS_PRESENT; then
    printf 'WARNING: legacy packet lacks review_triggers; treating it as an explicit empty list.\n' >&2
fi
REVIEW_TRIGGER_COUNT="$(REVIEW_TRIGGERS_JSON_VALUE="$REVIEW_TRIGGERS_JSON" python3 -c 'import json,os; print(len(json.loads(os.environ["REVIEW_TRIGGERS_JSON_VALUE"])))')"
if [[ "$REVIEW_TRIGGER_COUNT" != "0" && "$MANDATORY_REVIEW" != "true" ]]; then
    die "review_triggers requires mandatory_review:true"
fi
if [[ "$REVIEW_TRIGGER_COUNT" == "0" && "$MANDATORY_REVIEW" == "true" ]]; then
    die "mandatory_review:true requires at least one review_triggers value"
fi
if [[ "$MANDATORY_REVIEW" == "true" ]]; then
    [[ "$REVIEW_MODEL" != "none" ]] \
        || die "mandatory_review:true requires a distinct-family review_model"
    [[ "$REVIEW_MODEL" != "$TO_MODEL" ]] \
        || die "mandatory_review:true requires review_model to differ from to_model"
fi
if ! WRITE_SCOPE_JSON="$(parse_inline_path_list "$WRITE_SCOPE_RAW" write_scope 2>&1)"; then
    die "invalid write_scope: ${WRITE_SCOPE_JSON}"
fi
refuse_spaces_between_paths WRITE_SCOPE "$WRITE_SCOPE_JSON"

# Normalize retired per-namespace response declarations before registry
# admission; the trusted context builder also normalizes the worker packet.
if ! NORMALIZED_MAILBOX_JSON="$(
    SEND_TASK_CODE_ROOT="$SQUAD_CODE_ROOT" SEND_TASK_ID="$TASK_ID" SEND_TASK_RETURN_ARTIFACT="$RETURN_ARTIFACT" SEND_TASK_WRITE_SCOPE="$WRITE_SCOPE_JSON" \
    python3 - <<'PYEOF' 2>&1
import json, os, sys; from pathlib import Path
sys.path.insert(0, str(Path(os.environ["SEND_TASK_CODE_ROOT"]) / "scripts" / "python"))
from dispatch_context_builder import _canonicalize_mailbox_response
task_id = os.environ["SEND_TASK_ID"]
artifact = _canonicalize_mailbox_response(os.environ.get("SEND_TASK_RETURN_ARTIFACT", ""), task_id)
scope = [_canonicalize_mailbox_response(path, task_id) for path in json.loads(os.environ["SEND_TASK_WRITE_SCOPE"])]
if len(set(scope)) != len(scope):
    raise SystemExit("write_scope aliases the unified mailbox path more than once")
print(json.dumps({"return_artifact": artifact, "write_scope": scope}, separators=(",", ":")))
PYEOF
)"; then
    die "cannot normalize unified mailbox paths: ${NORMALIZED_MAILBOX_JSON}"
fi
RETURN_ARTIFACT="$(python3 -c 'import json,sys; print(json.load(sys.stdin)["return_artifact"])' <<<"$NORMALIZED_MAILBOX_JSON")"
WRITE_SCOPE_JSON="$(python3 -c 'import json,sys; print(json.dumps(json.load(sys.stdin)["write_scope"], separators=(",", ":")))' <<<"$NORMALIZED_MAILBOX_JSON")"

# Refuse a structural path HERE rather than after the worker has done the work.
# worktree_isolation refuses any worker commit touching a structural segment
# (.git, .githooks) regardless of write_scope -- and that refusal discards the
# ENTIRE lane's output, not just the offending file. Granting the path in
# write_scope therefore reads as authorization and behaves as a guaranteed total
# loss. Measured 2026-08-15: lane 6200 lost a full documentation pass this way.
# The segment set is imported, never restated, so this cannot drift from the
# enforcer it is predicting.
if ! STRUCTURAL_SCOPE_ERR="$(
    SEND_TASK_WRITE_SCOPE_JSON="$WRITE_SCOPE_JSON" \
    SEND_TASK_CODE_ROOT="$SQUAD_CODE_ROOT" python3 - <<'PYEOF' 2>&1
import json, os, sys
from pathlib import Path

sys.path.insert(0, str(Path(os.environ["SEND_TASK_CODE_ROOT"]) / "scripts" / "python"))
from worktree_isolation import _CBSE_STRUCTURAL_SEGMENTS  # single home for this fact

offenders = sorted(
    {
        f"{entry} (segment: {part})"
        for entry in json.loads(os.environ["SEND_TASK_WRITE_SCOPE_JSON"])
        for part in Path(entry).parts
        if part in _CBSE_STRUCTURAL_SEGMENTS
    }
)
if offenders:
    print("; ".join(offenders), end="")
    sys.exit(1)
PYEOF
)"; then
    die "write_scope names a structural path a worker can never commit: ${STRUCTURAL_SCOPE_ERR}. \
The isolation layer refuses ANY worker commit touching these segments regardless of scope, and the \
refusal discards the whole lane's work. Make the change Chrono-side and drop the path from write_scope."
fi

# Carry deletion authorization as data; verification_contract owns every path rule.
if ! AUTHORIZED_DELETE_PATHS_JSON="$(
    parse_inline_path_list "$AUTHORIZED_DELETE_PATHS_RAW" authorized_delete_paths 2>&1
)"; then
    die "invalid authorized_delete_paths: ${AUTHORIZED_DELETE_PATHS_JSON}"
fi
refuse_spaces_between_paths AUTHORIZED_DELETE_PATHS "$AUTHORIZED_DELETE_PATHS_JSON"

# Resolve one binding fact: an explicit field wins by presence; otherwise a
# detailed phase is derived. The canonical validator rejects free-form phases,
# while bare phase groupings stay admitted but unbound.
declare -a PLAN_ITEM_PHASE_ARGS=(); task_frontmatter_has_field "plan_item_ids" || PLAN_ITEM_PHASE_ARGS=(--phase="$PHASE")
if ! PLAN_ITEM_IDS_JSON="$(parse_inline_path_list "$PLAN_ITEM_IDS_RAW" plan_item_ids 2>&1)" \
    || ! PLAN_ITEM_IDS_JSON="$(python3 "$PLAN_ITEM_BINDING" declare --json "$PLAN_ITEM_IDS_JSON" "${PLAN_ITEM_PHASE_ARGS[@]}" 2>&1)"; then
    die "invalid plan_item_ids: ${PLAN_ITEM_IDS_JSON}"
fi

[[ -f "$VAULT_ROOT/shared/specialists/${SPECIALIST}.md" ]] \
    || die "missing work type brief shared/specialists/${SPECIALIST}.md"

# Runtime-map columns: source_namespace=2 safety_level=4 primary_lane=7
MAP_MODEL="$(map_field "$SPECIALIST" 7 || true)"
[[ "$MAP_MODEL" == "codex" ]] && MAP_MODEL="gpt-codex"
MAP_BACKUP="$(map_field "$SPECIALIST" 9 || true)"
[[ "$MAP_BACKUP" == "codex" ]] && MAP_BACKUP="gpt-codex"
[[ -n "$MAP_BACKUP" ]] || MAP_BACKUP="none"
MAP_OPERATOR_GATE="$(map_field "$SPECIALIST" 21 || true)"
[[ -n "$MAP_OPERATOR_GATE" ]] || die "specialist '${SPECIALIST}' has no operator_gate in shared/specialist-runtime-map.tsv"
MAP_NAMESPACE="$(map_field "$SPECIALIST" 2 || true)"
MAP_SAFETY="$(map_field "$SPECIALIST" 4 || true)"

[[ -z "$MAP_MODEL" ]] && die "specialist '${SPECIALIST}' is missing from shared/specialist-runtime-map.tsv"
[[ -z "$MAP_SAFETY" ]] && die "specialist '${SPECIALIST}' has no safety_level in shared/specialist-runtime-map.tsv"
ROUTE_RANKING="$(ranked_route_selection "$SPECIALIST" "$TO_MODEL" || true)"

if [[ "$TO_MODEL" != "$MAP_MODEL" ]]; then
    # Match preflight's unquoting of the trimmed scalar before rejecting placeholder reasons.
    override_reason="$MODEL_OVERRIDE_REASON"
    if [[ "$override_reason" == \"*\" || "$override_reason" == \'*\' ]]; then
        override_reason="${override_reason:1:${#override_reason}-2}"
    fi
    if [[ "$override_reason" =~ ^[[:space:]]*([Nn][Oo][Nn][Ee])?[[:space:]]*$ ]]; then
        die "unsafe model override for '${SPECIALIST}': to_model=${TO_MODEL}, map=${MAP_MODEL}. Add a non-placeholder model_override_reason (empty or none is not a reason)."
    fi
    # Preflight owns the Unicode/content rule so the two gates cannot drift.
    if ! MODEL_OVERRIDE_REASON_VALUE="$MODEL_OVERRIDE_REASON" python3 - "$DISPATCH_PREFLIGHT" <<'PYEOF'
import os
from pathlib import Path
import sys

sys.path.insert(0, str(Path(sys.argv[1]).parent))
from dispatch_preflight import has_explanatory_override_reason

raise SystemExit(0 if has_explanatory_override_reason(os.environ["MODEL_OVERRIDE_REASON_VALUE"]) else 1)
PYEOF
    then
        die "unsafe model override for '${SPECIALIST}': to_model=${TO_MODEL}, map=${MAP_MODEL}. Add an explanatory model_override_reason (punctuation-only or a disguised placeholder is not a reason)."
    fi
fi
# A sanctioned override may intentionally target the mapped backup. There
# is then no distinct cross-family hop left, so degrade to backup:none.
[[ "$TO_MODEL" == "$MAP_BACKUP" ]] && MAP_BACKUP="none"
if [[ "$MAP_NAMESPACE" != "shared" || "$SOURCE_NAMESPACE" != "$MAP_NAMESPACE" ]]; then
    die "source_namespace '${SOURCE_NAMESPACE}' does not match model map (${MAP_NAMESPACE})"
fi
if [[ "$MANDATORY_REVIEW" == "true" ]]; then
    info "cross-family review required by ${REVIEW_TRIGGERS_JSON}: ${SPECIALIST} (${TO_MODEL}) will stay review-required until a ${REVIEW_MODEL} review response lands."
fi

# Prepared packets must pass the same profile registry and override-reason
# checks as the builder, before any staging or host admission.
if task_frontmatter_has_field "route_profile"; then
    if ! ROUTE_PROFILE_ERROR="$(python3 - "$DISPATCH_CONTEXT_BUILDER" "$VAULT_ROOT" "$TASK_FILE" 2>&1 <<'PYEOF'
from pathlib import Path
import sys

sys.path.insert(0, str(Path(sys.argv[1]).parent))
from dispatch_context_builder import DispatchContextError, MODEL_TO_LANE, _runtime_row, _unquote, packet_profile_id, parse_task_packet

try:
    root = Path(sys.argv[2])
    fields, _ = parse_task_packet(Path(sys.argv[3]))
    packet_profile_id(root, _runtime_row(root, _unquote(fields.get("specialist", ""))),
                      MODEL_TO_LANE[_unquote(fields.get("to_model", ""))], fields)
except DispatchContextError as exc:
    print(str(exc), file=sys.stderr)
    raise SystemExit(1)
PYEOF
    )"; then
        die "invalid route_profile: ${ROUTE_PROFILE_ERROR}"
    fi
fi

validate_native_adapter "$TO_MODEL" "$SPECIALIST"

validate_task_capabilities "$TASK_FILE" "$TO_MODEL" \
    || die "task references unavailable or unverified live capability"

# The worker contract and promotion bridge call this expected_result_path, but
# packet authors can only act on the public frontmatter name. Refuse both a
# missing row and YAML's common quoted-empty spellings before dry-run can claim
# the packet would dispatch or any registry entry can be created.
case "$RETURN_ARTIFACT" in
    ""|"''"|'""')
        die "task packet requires a non-empty return_artifact (internal expected_result_path)"
        ;;
esac

# Refuse the irrecoverable subset before a disposable worktree exists. Tracked
# omissions remain notices; ignored omissions cannot reach Git or promotion.
validate_unpromoted_write_scope() {
    python3 - "$TASK_FILE" "$VAULT_ROOT" <<'PYWARN'
import re, subprocess, sys
from pathlib import Path
task, root = Path(sys.argv[1]), sys.argv[2]
try:
    text = task.read_text()
except Exception as exc:
    print(f"predispatch error: cannot inspect write_scope promotion routes: {exc}", file=sys.stderr)
    sys.exit(2)
def field(name):
    m = re.search(rf"^{name}:[ \t]*([^\n]*)$", frontmatter, re.M)
    return m.group(1).strip() if m else ""
lines = text.splitlines()
if not lines or lines[0].strip() != "---":
    print("predispatch error: missing task frontmatter block", file=sys.stderr)
    sys.exit(2)
end = next((i for i in range(1, len(lines)) if lines[i].strip() == "---"), None)
if end is None:
    print("predispatch error: unterminated task frontmatter block", file=sys.stderr)
    sys.exit(2)
frontmatter = "\n".join(lines[1:end])
if re.search(r"^work_repo:", frontmatter, re.M):
    sys.path.insert(0, str(Path(root) / "scripts/python"))
    from dispatch_context_builder import resolve_work_repo, DispatchContextError
    try:
        root = resolve_work_repo(Path(root), {"work_repo": field("work_repo")})[0]
    except DispatchContextError as exc:
        print(f"predispatch error: {exc}", file=sys.stderr)
        sys.exit(2)
ret = field("return_artifact")
ws  = field("write_scope").strip("[]")
paths = [p.strip().strip("'\"") for p in ws.split(",") if p.strip()]
# Paths named by either authenticated evidence declaration ARE promoted
# (dispatch_context_builder validates, hashes and publishes them), so they are
# not omissions. Only undeclared ones are.
ev  = field("evidence_outputs").strip("[]")
declared = {p.strip().strip("'\"") for p in ev.split(",") if p.strip()}
extra = [p for p in paths if p and p != ret and p not in declared]
if not extra:
    sys.exit(0)
ignored = []
for p in extra:
    r = subprocess.run(["git", "check-ignore", "-q", "--", p], cwd=root, capture_output=True, text=True)
    if r.returncode == 0:
        ignored.append(p)
    elif r.returncode != 1:
        detail = " ".join((r.stderr or "").split())[:400]
        message = "predispatch error: cannot classify undeclared write_scope against Git ignore rules"
        print(message + (f": {detail}" if detail else ""), file=sys.stderr)
        sys.exit(2)
if ignored:
    message = "predispatch error: undeclared git-ignored write_scope path(s) have no promotion route: "
    print(message + ", ".join(ignored) + ". Declare each exact output in evidence_outputs or remove it from write_scope.", file=sys.stderr)
    sys.exit(1)
message = "predispatch notice: `return_artifact` is always promoted; another write_scope path is promoted only if the packet declares it in `evidence_outputs`. "
print(message + f"{len(extra)} undeclared write_scope path(s) will NOT be promoted: " + ", ".join(extra) + ". Sweep the attempt worktree before settling this task.")
PYWARN
}
# Warn before low disk pauses new work.
warn_low_disk() {
    local free_mb
    free_mb=$(df -Pm "$VAULT_ROOT" 2>/dev/null | awk 'NR==2 {print $4}')
    [[ "$free_mb" =~ ^[0-9]+$ ]] || return 0   # fail-open: unreadable df never blocks a dispatch
    if (( free_mb < 40960 )); then
        printf 'predispatch notice: only %s MB free on the volume holding %s. Cleaning runs below 40 GB; new work pauses below 25 GB (host admission waits, then refuses) until space is freed.\n' \
            "$free_mb" "$VAULT_ROOT"
    fi
}

warn_low_disk
validate_unpromoted_write_scope \
    || die "dispatch refused: undeclared git-ignored write_scope would be silently unpromotable"

# Every admitted packet must bind its review and deletion authority.
derive_verification_contract_snapshot
info "Verification contract: version=verification-contract/v1 sha256=${VERIFICATION_CONTRACT_SHA256}"
if [[ "$AUTHORIZED_DELETE_PATHS_JSON" != "[]" ]]; then
    info "Deletion authorization pinned into the contract: ${AUTHORIZED_DELETE_PATHS_JSON}"
fi

DEPARTMENTS_ROOT="${VAULT_ROOT}/departments"
MAILBOX_ROOT="${DEPARTMENTS_ROOT}/${MAILBOX_NAMESPACE}"
INBOX="${MAILBOX_ROOT}/inbox"

# Basic path hardening must happen before mailbox creation: otherwise a malformed
# mailbox constant or an existing symlinked component could redirect the
# mkdir itself. VAULT_ROOT may have a benign symlinked prefix (macOS /tmp ->
# /private/tmp), so resolve the configured root and reject symlinks only inside
# the squad-owned mailbox hierarchy.
VAULT_PHYS="$(cd "$VAULT_ROOT" 2>/dev/null && pwd -P)" || VAULT_PHYS=""
[[ -n "$VAULT_PHYS" ]] || die "cannot resolve VAULT_ROOT: ${VAULT_ROOT}"
for MAILBOX_COMPONENT in \
    "$DEPARTMENTS_ROOT" "$MAILBOX_ROOT" \
    "$INBOX" "${MAILBOX_ROOT}/active" "${MAILBOX_ROOT}/outbox" "${MAILBOX_ROOT}/archive"; do
    [[ ! -L "$MAILBOX_COMPONENT" ]] \
        || die "refusing to create or publish through a symlinked mailbox path component: ${MAILBOX_COMPONENT}"
done

mkdir -p "$INBOX" "${MAILBOX_ROOT}/active" "${MAILBOX_ROOT}/outbox" "${MAILBOX_ROOT}/archive"
INBOX_PHYS="$(cd "$INBOX" 2>/dev/null && pwd -P)" || INBOX_PHYS=""
EXPECTED_INBOX="${VAULT_PHYS}/departments/${MAILBOX_NAMESPACE}/inbox"
[[ -n "$INBOX_PHYS" && "$INBOX_PHYS" == "$EXPECTED_INBOX" ]] \
    || die "refusing to use mailbox outside the expected physical directory under VAULT_ROOT: ${INBOX}"

# The lane named "gemini" launches the `agy` binary (Antigravity), not the
# retired gemini CLI. Printing the bare lane name has repeatedly led operators
# and Chrono to describe it as "the gemini lane", which is wrong and has cost
# real time. Show the binary alongside the lane until the lane is renamed.
_lane_binary() { case "$1" in gemini) printf ' (agy)';; esac; }
echo "Dispatching ${TASK_ID} → ${TO_MODEL}$(_lane_binary "${TO_MODEL}")/${SPECIALIST}"
echo "  Model lane: ${TO_MODEL}  Specialist: ${SPECIALIST}  Source namespace: ${SOURCE_NAMESPACE}"
echo "  Board inbox: departments/${MAILBOX_NAMESPACE}/inbox/${TASK_ID}.md"
echo "  Board outbox: departments/${MAILBOX_NAMESPACE}/outbox/${TASK_ID}-response.md"
[[ -z "$ROUTE_RANKING" ]] || info "Dispatch preflight routes: ${ROUTE_RANKING}"

if $DRY_RUN; then
    echo "[DRY RUN] Would validate, inject toolkit, copy to inbox, update registry"
    echo "[DRY RUN] per_task_versioning=${PER_TASK_VERSIONING:-false}"
    echo "[DRY RUN] reviews=${REVIEWS_DECLARATION}"
    echo "[DRY RUN] write_scope=${WRITE_SCOPE_JSON:-[]}"
    if [[ -n "$VERIFICATION_CONTRACT_SHA256" ]]; then
        echo "[DRY RUN] verification_contract=verification-contract/v1 sha256=${VERIFICATION_CONTRACT_SHA256}"
    fi
    # Run the SAME validator the launch runs (dispatch_context_builder
    # build_context), against the SAME assembled bytes, through the builder's
    # own `check` subcommand. Before this the dry-run exited here having proved
    # only that the shell rules above passed, while every launch invariant --
    # runtime-map row, canonical role, lane adapter, lane executable, contract
    # agreement, write_scope containment, evidence promotion, assembled-prompt
    # ceiling -- went unmeasured. A green dry-run then said nothing about
    # whether the packet would launch, which is precisely the set that fails.
    # Dry-run and launch now share one validator and cannot diverge without
    # deleting this call.
    assemble_dispatch_packet
    DRY_RUN_PREFLIGHT=""
    DRY_RUN_STATUS=0
    if [[ -f "${VAULT_ROOT}/shared/specialist-runtime-map.tsv" ]]; then
        DRY_RUN_PREFLIGHT="$(
            python3 "$DISPATCH_CONTEXT_BUILDER" check \
                --repo-root "$VAULT_ROOT" --task-file "$ACTUAL_TASK_FILE" --staged 2>&1
        )" || DRY_RUN_STATUS=$?
    else
        # build_context resolves EVERY input -- runtime map, canonical role,
        # lane adapter, capability source, lane policy -- relative to the repo
        # root it is handed. A root without the runtime map is not a checkout it
        # can validate, and running it there would report missing scaffolding
        # rather than anything about this packet. Production always has it.
        DRY_RUN_STATUS=255
    fi
    rm -f "$WORKING_COPY"
    [[ "$ACTUAL_TASK_FILE" == "$WORKING_COPY" ]] || rm -f "$ACTUAL_TASK_FILE"
    # A typed refusal is a verdict ON THE PACKET and must fail the dry-run. A
    # non-zero exit with no typed refusal means the validator never reached a
    # verdict at all (an unbuildable fixture root, a stubbed builder, a crash);
    # calling that green would recreate the bug, and calling it a packet defect
    # would blame the author for the environment. Report it as UNMEASURED.
    DRY_RUN_REASON="$(printf '%s\n' "$DRY_RUN_PREFLIGHT" | grep -o ': error: .*' | tail -1 || true)"
    if (( DRY_RUN_STATUS == 0 )); then
        echo "[DRY RUN] launch preflight PASSED: ${DRY_RUN_PREFLIGHT}"
    elif [[ -n "$DRY_RUN_REASON" ]]; then
        die "dry-run launch preflight refused this packet: ${DRY_RUN_REASON#: error: }"
    else
        echo "[DRY RUN] LAUNCH PREFLIGHT NOT RUN: the launch validator reached no verdict against ${VAULT_ROOT}, so launch invariants are UNMEASURED for this packet. ${DRY_RUN_PREFLIGHT}" >&2
    fi
    exit 2
fi

# ── ITEM 5: write_scope conflict detection ────────────────────────────────────
# Match registration by canonical checkout. A null or absent root means the squad.
WORK_REPO_ROOT=""
if [[ "$TASK_FRONTMATTER_JSON" == *'"work_repo"'* && "$WRITE_SCOPE_JSON" != "[]" ]]; then
    WORK_REPO_ROOT="$(TASK_FIELDS="$TASK_FRONTMATTER_JSON" python3 - "$SQUAD_CODE_ROOT" "$VAULT_ROOT" <<'PYEOF'
import json, os, sys
from pathlib import Path
sys.path.insert(0, str(Path(sys.argv[1]) / "scripts/python"))
from dispatch_context_builder import resolve_work_repo
binding = resolve_work_repo(Path(sys.argv[2]), json.loads(os.environ["TASK_FIELDS"])["fields"])
print(binding[0] if binding else "")
PYEOF
    )" || die "write_scope check failed: cannot resolve work_repo"
fi
if [[ -f "$ACTIVE_REGISTRY" ]]; then
    info "Reconciling active-task registry with landed responses..."
    "${VAULT_ROOT}/bin/registry-reconciler.sh" \
        || echo "WARNING: Active-task registry reconciliation failed (non-blocking)" >&2
fi
if [[ "$WRITE_SCOPE_JSON" != "[]" ]]; then
    # A missing registry is safe only on a checkout with no prior dispatches.
    if [[ ! -f "$ACTIVE_REGISTRY" ]]; then
        registry_dir="$(dirname -- "$ACTIVE_REGISTRY")"
        if [[ -d "${registry_dir}/board-dispatch" ]] \
           && compgen -G "${registry_dir}/board-dispatch/*.json" >/dev/null; then
            die "write_scope check unavailable: active-task registry is missing: ${ACTIVE_REGISTRY}, but prior dispatch descriptors exist, so in-flight scopes are UNMEASURED. Restore the registry or reconcile it; refusing dispatch."
        fi
        info "write_scope: no active-task registry and no prior dispatch descriptors; treating this as the first dispatch on this checkout (zero in-flight tasks)."
        printf '{}\n' > "$ACTIVE_REGISTRY"
    fi
    info "Checking write_scope for conflicts..."
    if ! CONFLICT_RESULT=$(
        WORK_REPO_ROOT_VALUE="${WORK_REPO_ROOT:-}" \
        WRITE_SCOPE_JSON_VALUE="$WRITE_SCOPE_JSON" \
        python3 - "$ACTIVE_REGISTRY" <<'PYEOF'
import json, os, sys

try:
    with open(sys.argv[1], encoding="utf-8") as f:
        registry = json.load(f)
except (OSError, ValueError) as exc:
    print(f"registry read failed: {sys.argv[1]}: {type(exc).__name__}: {exc}")
    sys.exit(2)
if not isinstance(registry, dict):
    print(f"registry schema invalid: {sys.argv[1]}: expected an object")
    sys.exit(2)

scope_paths = json.loads(os.environ["WRITE_SCOPE_JSON_VALUE"])
work_root = os.environ["WORK_REPO_ROOT_VALUE"] or None
conflicts = []
for active_id, active in registry.items():
    if not isinstance(active, dict):
        print(f"registry schema invalid: task {active_id} must be an object")
        sys.exit(2)
    if active.get("status") != "in-flight":
        continue
    if active.get("work_repo_root") != work_root:
        continue
    active_scopes = active.get("write_scope", [])
    if not isinstance(active_scopes, list) or any(not isinstance(p, str) for p in active_scopes):
        print(f"registry schema invalid: task {active_id} write_scope must be a list of strings")
        sys.exit(2)
    for active_scope in active_scopes:
        for new_scope in scope_paths:
            if (new_scope == active_scope
                    or new_scope.startswith(active_scope.rstrip("/") + "/")
                    or active_scope.startswith(new_scope.rstrip("/") + "/")):
                conflicts.append(f"{new_scope} overlaps {active_id} scope {active_scope}")

if conflicts:
    print("CONFLICT: " + "; ".join(conflicts))
    sys.exit(1)
print("CLEAR")
sys.exit(0)
PYEOF
    ); then
        case "$CONFLICT_RESULT" in
            CONFLICT:*) die "write_scope blocked: ${CONFLICT_RESULT}. Resolve in-flight tasks first or adjust scope." ;;
            *) die "write_scope check failed: ${CONFLICT_RESULT:-checker returned no diagnostic}. Refusing dispatch because scope conflicts could not be determined." ;;
        esac
    fi

    if [[ "$CONFLICT_RESULT" != "CLEAR" ]]; then
        die "write_scope blocked: ${CONFLICT_RESULT}. Resolve in-flight tasks first or adjust scope."
    fi
    info "write_scope: no conflicts"
fi

assemble_dispatch_packet

board_host_admit "$ACTUAL_TASK_FILE"

# ── copy to unified board inbox ───────────────────────────────────────────────

DEST="${INBOX}/${TASK_ID}.md"
# Re-check immediately before publish so accidental mailbox drift fails closed.
# This is pathname hardening for the trusted single-user squad filesystem, not an
# atomic defense against a concurrent local process replacing directories between
# this check and mktemp; shared/protocol.md documents that explicit boundary.
INBOX_PHYS="$(cd "$INBOX" 2>/dev/null && pwd -P)" || INBOX_PHYS=""
EXPECTED_INBOX="${VAULT_PHYS}/departments/${MAILBOX_NAMESPACE}/inbox"
[[ -n "$VAULT_PHYS" && -n "$INBOX_PHYS" && "$INBOX_PHYS" == "$EXPECTED_INBOX" ]] \
    || die "refusing to publish: inbox is not the expected physical directory under VAULT_ROOT: ${INBOX}"
if [[ -L "$INBOX" || -L "$MAILBOX_ROOT" ]]; then
    die "refusing to publish through a symlinked mailbox path component: ${INBOX}"
fi
if ! INBOX_TEMP=$(mktemp "${INBOX}/.${TASK_ID}.tmp.XXXXXX") \
    || ! cp "$ACTUAL_TASK_FILE" "$INBOX_TEMP" \
    || ! cmp -s "$ACTUAL_TASK_FILE" "$INBOX_TEMP" \
    || ! admitted_packet_bytes "$INBOX_TEMP" \
    || ! python3 - "$INBOX_TEMP" <<'PYEOF'
import os
import sys

with open(sys.argv[1], "rb") as inbox_temp:
    os.fsync(inbox_temp.fileno())
PYEOF
then
    die "failed to deliver ${TASK_ID} to ${INBOX}"
fi
if ! mv -f "$INBOX_TEMP" "$DEST"; then
    die "failed to deliver ${TASK_ID} to ${INBOX}"
fi
if ! python3 - "$INBOX" <<'PYEOF'
import os
import sys

directory_fd = os.open(sys.argv[1], os.O_RDONLY)
try:
    os.fsync(directory_fd)
finally:
    os.close(directory_fd)
PYEOF
then
    die "failed to sync inbox directory after delivering ${TASK_ID}"
fi
rm -f "$WORKING_COPY"
[[ "$ACTUAL_TASK_FILE" != "$WORKING_COPY" ]] && rm -f "$ACTUAL_TASK_FILE"
info "Copied to ${MAILBOX_NAMESPACE}/inbox/${TASK_ID}.md"

# ── ITEM 7: active-task registry ─────────────────────────────────────────────
# Build the entry here, then register it through the shared reconciler so entry
# creation and response reconciliation use the same flock + atomic rename.

if REGISTRY_ENTRY_JSON="$(
    WRITE_SCOPE_JSON_VALUE="$WRITE_SCOPE_JSON" \
    SPECIALIST_VALUE="$SPECIALIST" \
    TO_MODEL_VALUE="$TO_MODEL" SOURCE_NAMESPACE_VALUE="$SOURCE_NAMESPACE" \
    REVIEW_MODEL_VALUE="$REVIEW_MODEL" MANDATORY_REVIEW_VALUE="$MANDATORY_REVIEW" \
    REVIEW_TRIGGERS_VALUE="$REVIEW_TRIGGERS_JSON" \
    REVIEW_CLASS_VALUE="$REVIEW_CLASS" PARALLEL_SAFE_VALUE="$PARALLEL_SAFE" \
    DIRECT_LANE_WORK_ALLOWED_VALUE="$DIRECT_LANE_WORK_ALLOWED" \
    RETURN_ARTIFACT_VALUE="$RETURN_ARTIFACT" \
    SWARM_SPEC_SHA256_VALUE="$SWARM_SPEC_SHA256" \
    AUTHOR_FAMILY_VALUE="$AUTHOR_FAMILY" VERIFICATION_CONTRACT_VALUE="$VERIFICATION_CONTRACT_JSON" \
    VERIFICATION_CONTRACT_SHA256_VALUE="$VERIFICATION_CONTRACT_SHA256" \
    TASK_FRONTMATTER_JSON_VALUE="$TASK_FRONTMATTER_JSON" \
    SQUAD_CODE_ROOT_VALUE="$SQUAD_CODE_ROOT" VAULT_ROOT_VALUE="$VAULT_ROOT" \
    python3 - <<'PYEOF'
import json
import os
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path

scope = json.loads(os.environ["WRITE_SCOPE_JSON_VALUE"])
packet_fields = json.loads(os.environ["TASK_FRONTMATTER_JSON_VALUE"])["fields"]
work_repo = None
if "work_repo" in packet_fields:
    sys.path.insert(0, str(Path(os.environ["SQUAD_CODE_ROOT_VALUE"]) / "scripts/python"))
    from dispatch_context_builder import resolve_work_repo

    work_repo = resolve_work_repo(Path(os.environ["VAULT_ROOT_VALUE"]), packet_fields)

dispatched_at = datetime.now(timezone.utc).isoformat()
delivery_attempt_id = f"d-{uuid.uuid4().hex}"
entry = {
    "specialist": os.environ["SPECIALIST_VALUE"],
    "to_model": os.environ["TO_MODEL_VALUE"],
    "source_namespace": os.environ["SOURCE_NAMESPACE_VALUE"],
    "review_model": os.environ["REVIEW_MODEL_VALUE"],
    "mandatory_review": os.environ["MANDATORY_REVIEW_VALUE"],
    "review_triggers": json.loads(os.environ["REVIEW_TRIGGERS_VALUE"]),
    "review_class": os.environ["REVIEW_CLASS_VALUE"],
    "parallel_safe": os.environ["PARALLEL_SAFE_VALUE"],
    "direct_lane_work_allowed": os.environ["DIRECT_LANE_WORK_ALLOWED_VALUE"],
    "dispatched_at": dispatched_at,
    "return_artifact": os.environ.get("RETURN_ARTIFACT_VALUE", ""),
    "work_repo_root": str(work_repo[0]) if work_repo else None,
    "work_base_branch": work_repo[1] if work_repo else None,
    "write_scope": scope,
    "status": "in-flight",
    "delivery_state": "queued",
    "delivery_attempt_id": delivery_attempt_id,
    "delivery_generation": 1,
    "delivery_lane": os.environ["TO_MODEL_VALUE"],
    "delivery_attempt_count": 0,
    "delivery_last_attempt_at": None,
    "claimed_at": None,
    "started_at": None,
    "delivery_terminal_at": None,
    "delivery_worker_id": None,
    "worker_epoch": None,
    "lease_generation": 0,
    "lease_expires_at": None,
    "heartbeat_observed_at": None,
    "member_id": None,
    "replica_index": None,
    "priority_class": "normal",
    "enqueued_at": dispatched_at,
    "delivery_history": [{
        "event": "queued",
        "at": dispatched_at,
        "attempt_id": delivery_attempt_id,
        "generation": 1,
        "lane": os.environ["TO_MODEL_VALUE"],
    }],
    "dispatch_kind": "single",
}
if spec_pin := os.environ.get("SWARM_SPEC_SHA256_VALUE", ""):
    entry["swarm_spec_sha256"] = spec_pin
contract_raw = os.environ.get("VERIFICATION_CONTRACT_VALUE", "")
if contract_raw:
    entry["author_family"] = os.environ["AUTHOR_FAMILY_VALUE"]
    entry["verification_contract"] = json.loads(contract_raw)
    entry["verification_contract_sha256"] = os.environ["VERIFICATION_CONTRACT_SHA256_VALUE"]
print(json.dumps(entry, separators=(",", ":")))
PYEOF
)" && "${VAULT_ROOT}/bin/registry-reconciler.sh" \
    --register-task "$TASK_ID" --entry-json "$REGISTRY_ENTRY_JSON"; then
    # The task now holds its write_scope: arm synchronous release on any die.
    TASK_REGISTERED=1
    info "Active-task registry updated under shared lock"
else
    die "active-task registry update failed; refusing unreceipted delivery"
fi
DELIVERY_ATTEMPT_ID=""
DELIVERY_GENERATION=""
    DELIVERY_ATTEMPT_ID="$(
        python3 -c 'import json,sys; print(json.load(sys.stdin)["delivery_attempt_id"])' \
            <<<"$REGISTRY_ENTRY_JSON"
    )"
    DELIVERY_GENERATION="$(
        python3 -c 'import json,sys; print(json.load(sys.stdin)["delivery_generation"])' \
            <<<"$REGISTRY_ENTRY_JSON"
    )"

# ── central dispatch log ─────────────────────────────────────────────────────

DISPATCH_LOG="${VAULT_ROOT}/_state/dispatch-log.jsonl"
mkdir -p "$(dirname "${DISPATCH_LOG}")"
printf '{"ts":"%s","task_id":"%s","model_lane":"%s","source_namespace":"%s","mailbox":"departments/%s","specialist":"%s","review_model":"%s","mandatory_review":"%s","return_artifact":"%s"}\n' \
    "$(date -u +%FT%TZ)" "${TASK_ID}" "${TO_MODEL}" "${SOURCE_NAMESPACE}" "${MAILBOX_NAMESPACE}" "${SPECIALIST}" "${REVIEW_MODEL}" "${MANDATORY_REVIEW}" \
    "${VAULT_ROOT}/departments/${MAILBOX_NAMESPACE}/outbox/${TASK_ID}-response.md" \
    >> "${DISPATCH_LOG}"
info "Dispatch log updated"

# ── dispatch through selected reversible rail ─────────────────────────────────

    [[ -f "$DISPATCH_CONTEXT_BUILDER" ]] \
        || die "missing board context builder: ${DISPATCH_CONTEXT_BUILDER}"
    [[ -x "$BOARD_SUPERVISOR" ]] \
        || die "missing board supervisor: ${BOARD_SUPERVISOR}"
    BOARD_STATE_DIR="${VAULT_ROOT}/_state/board-dispatch"
    mkdir -p "$BOARD_STATE_DIR"
    BOARD_CONTEXT="${BOARD_STATE_DIR}/${TASK_ID}.${DELIVERY_ATTEMPT_ID}.context.json"
    BOARD_LOG="${BOARD_STATE_DIR}/${TASK_ID}.${DELIVERY_ATTEMPT_ID}.log"
    BOARD_RECEIPT="${BOARD_STATE_DIR}/${TASK_ID}.${DELIVERY_ATTEMPT_ID}.receipt.json"
    BOARD_METADATA="${BOARD_STATE_DIR}/${TASK_ID}.${DELIVERY_ATTEMPT_ID}.dispatch.json"
    # Every settlement consumer below (here and inside the detached supervisor)
    # passes this to `dispatch_context_builder blocked`, which takes only a
    # repo-relative path.
    BOARD_SETTLEMENT_ARTIFACT="$(board_settlement_artifact "$RETURN_ARTIFACT")"
    if ! BOARD_BUILD_ERROR="$(
        python3 "$DISPATCH_CONTEXT_BUILDER" build \
            --repo-root "$VAULT_ROOT" \
            --task-file "$DEST" \
            --attempt-id "$DELIVERY_ATTEMPT_ID" \
            --generation "$DELIVERY_GENERATION" \
            --output "$BOARD_CONTEXT" 2>&1
    )"; then
        BOARD_LANE="${TO_MODEL/gpt-codex/codex}"
        BOARD_FAILURE_ARGS=()
        if [[ "$BOARD_BUILD_ERROR" == *"error: trusted lane executable is unavailable: "* ]]; then
            BOARD_FAILURE_ARGS=(--failure-class cli_missing)
        fi
        if ! python3 "$DISPATCH_CONTEXT_BUILDER" blocked \
            --repo-root "$VAULT_ROOT" \
            --task-id "$TASK_ID" \
            --lane "$BOARD_LANE" \
            --return-artifact "$BOARD_SETTLEMENT_ARTIFACT" \
            --compatibility-namespace "$MAILBOX_NAMESPACE" \
            ${BOARD_FAILURE_ARGS[@]+"${BOARD_FAILURE_ARGS[@]}"} \
            --attempt-id "$DELIVERY_ATTEMPT_ID" \
            --generation "$DELIVERY_GENERATION" \
            --reason "context builder failed: ${BOARD_BUILD_ERROR}" >/dev/null; then
            die "board context build and blocked settlement both failed: ${BOARD_BUILD_ERROR}"
        fi
        RESPONSE_MIN_AGE_SECONDS=0 \
            "${VAULT_ROOT}/bin/registry-reconciler.sh" --task-id "$TASK_ID" \
            >/dev/null || true
        die "board context builder failed: ${BOARD_BUILD_ERROR}"
    fi
    ( set -o noclobber; : > "$BOARD_LOG" ) \
        || die "refusing to overwrite existing board log"
    [[ ! -e "$BOARD_RECEIPT" && ! -L "$BOARD_RECEIPT" ]] \
        || die "refusing to overwrite existing board receipt"
    if ! BOARD_START_ERROR="$(
        python3 - "$VAULT_ROOT" "$TASK_ID" "$DELIVERY_ATTEMPT_ID" \
            "$DELIVERY_GENERATION" <<'PYEOF' 2>&1
import json
from datetime import datetime, timezone
from pathlib import Path
import sys

root = Path(sys.argv[1])
task_id = sys.argv[2]
attempt_id = sys.argv[3]
generation = int(sys.argv[4])
sys.path.insert(0, str(root / "scripts" / "python"))
import registry_reconciler as rr

now = datetime.now(timezone.utc).isoformat()
with rr.locked_registry():
    registry = rr.load_registry()
    entry = registry.get(task_id)
    if not isinstance(entry, dict):
        raise RuntimeError("board task is absent from the active registry")
    if (
        entry.get("status") != "in-flight"
        or entry.get("delivery_state") != "queued"
        or entry.get("delivery_attempt_id") != attempt_id
        or int(entry.get("delivery_generation") or 0) != generation
    ):
        raise RuntimeError("board task registry identity or queued state changed")
    entry["delivery_state"] = "in-progress"
    entry["delivery_attempt_count"] = int(entry.get("delivery_attempt_count") or 0) + 1
    entry["delivery_last_attempt_at"] = now
    entry["claimed_at"] = entry.get("claimed_at") or now
    entry["started_at"] = entry.get("started_at") or now
    history = entry.setdefault("delivery_history", [])
    history.extend(
        (
            {
                "event": "board-claimed",
                "at": now,
                "attempt_id": attempt_id,
                "generation": generation,
            },
            {
                "event": "in-progress",
                "at": now,
                "attempt_id": attempt_id,
                "generation": generation,
                "transport": "board-supervisor",
            },
        )
    )
    rr.atomic_write(
        rr.REGISTRY_PATH,
        json.dumps(registry, indent=2, ensure_ascii=False) + "\n",
    )
PYEOF
    )"; then
        BOARD_LANE="${TO_MODEL/gpt-codex/codex}"
        if ! python3 "$DISPATCH_CONTEXT_BUILDER" blocked \
            --repo-root "$VAULT_ROOT" \
            --task-id "$TASK_ID" \
            --lane "$BOARD_LANE" \
            --return-artifact "$BOARD_SETTLEMENT_ARTIFACT" \
            --compatibility-namespace "$MAILBOX_NAMESPACE" \
            --reason "board delivery start failed: ${BOARD_START_ERROR}" >/dev/null; then
            die "board delivery start and blocked settlement both failed: ${BOARD_START_ERROR}"
        fi
        RESPONSE_MIN_AGE_SECONDS=0 \
            "${VAULT_ROOT}/bin/registry-reconciler.sh" --task-id "$TASK_ID" \
            >/dev/null || true
        die "board delivery start failed: ${BOARD_START_ERROR}"
    fi
    BOARD_LANE="${TO_MODEL/gpt-codex/codex}"
    BOARD_PID="$(
        BOARD_PLAN_ITEM_IDS_JSON="$PLAN_ITEM_IDS_JSON" \
        python3 - "$BOARD_SUPERVISOR" "${VAULT_ROOT}/scripts/python" \
            "$BOARD_METADATA" "$TASK_ID" "$DELIVERY_ATTEMPT_ID" \
            "$DELIVERY_GENERATION" "$BOARD_CONTEXT" "$BOARD_LOG" \
            "$BOARD_RECEIPT" "$DISPATCH_CONTEXT_BUILDER" \
            "$VAULT_ROOT" "$TASK_ID" "$BOARD_LANE" "$BOARD_SETTLEMENT_ARTIFACT" \
            "$MAILBOX_NAMESPACE" "${VAULT_ROOT}/bin/registry-reconciler.sh" <<'PYEOF'
import json
import os
import subprocess
import sys
import time

sys.path.insert(0, sys.argv[2])
from board_process_truth import atomic_write_json, observe_process, utc_now

metadata_path = sys.argv[3]
environment = os.environ.copy()
environment["BOARD_DISPATCH_DESCRIPTOR_PATH"] = metadata_path
child = None
try:
    with open("/dev/null", "rb") as stdin, open("/dev/null", "ab") as output:
        child = subprocess.Popen(
            ["/bin/bash", sys.argv[1], "detached-launch", *sys.argv[7:]],
            stdin=stdin, stdout=output, stderr=output, close_fds=True,
            start_new_session=True, env=environment,
        )
    identity = None
    for _ in range(100):
        identity = observe_process(child.pid)
        if identity is not None:
            break
        if child.poll() is not None:
            raise RuntimeError("detached board supervisor exited before identity capture")
        time.sleep(0.01)
    if identity is None or identity["pgid"] != child.pid:
        raise RuntimeError("detached board supervisor process identity is unavailable")
    payload = {
        "schema": "board-dispatch-process/v2",
        "task_id": sys.argv[4],
        "attempt_id": sys.argv[5],
        "generation": int(sys.argv[6]),
        "created_at": utc_now(),
        **identity,
        "context_path": sys.argv[7],
        "log_path": sys.argv[8],
        "receipt_path": sys.argv[9],
    }
    # By environment, not argv: sys.argv[7:] is the exact detached-supervisor
    # argument list, and a slot inserted ahead of it would shift every parameter.
    declared = json.loads(os.environ.get("BOARD_PLAN_ITEM_IDS_JSON") or "[]")
    if declared:
        payload["plan_item_ids"] = declared
    if not atomic_write_json(metadata_path, payload, exclusive=True):
        raise RuntimeError("board dispatch descriptor already exists")
except Exception:
    if child is not None:
        child.terminate()
        try:
            child.wait(timeout=1)
        except subprocess.TimeoutExpired:
            child.kill()
            child.wait()
    if not os.path.lexists(metadata_path):
        print("BOARD_DETACH_ABORT_PROVEN")
    raise
print(child.pid)
PYEOF
    )" || { [[ "$BOARD_PID" != "BOARD_DETACH_ABORT_PROVEN" ]] || BOARD_ABORT_PROVEN=1; die "failed to detach board supervisor"; }
    [[ "$BOARD_PID" =~ ^[0-9]+$ ]] \
        || die "detached board supervisor returned an invalid PID"
    info "Board dispatch detached pid=${BOARD_PID} context=${BOARD_CONTEXT} log=${BOARD_LOG}"

echo "✓ Dispatched ${TASK_ID} → ${TO_MODEL}/${SPECIALIST} (unified ${MAILBOX_NAMESPACE} mailbox)"

# The board's own notice wakes Chrono's window. Every other session has to look for itself.
# shellcheck source=../shared/chrono-pane.sh disable=SC1091
if [[ -n "${TMUX_PANE:-}" ]] && source "${VAULT_ROOT}/shared/chrono-pane.sh" 2>/dev/null \
    && chrono_pane_has_coordinator "${TMUX_PANE}" 2>/dev/null; then
    echo "  The board wakes you when it ends: attach no watcher."
    return 0
fi
cat <<WATCHER
  ATTACH A WATCHER — this session gets no board alert when the lane lands:
    OUT=${VAULT_ROOT}/departments/${MAILBOX_NAMESPACE}/outbox/${TASK_ID}-response.md
    for i in \$(seq 1 200); do
      [ -f "\$OUT" ] && { echo LANDED; exit 0; }
      s=\$(python3 -c "import json;print(json.load(open('${VAULT_ROOT}/_state/active-tasks.json')).get('${TASK_ID}',{}).get('status','READ_FAILED'))" 2>/dev/null || echo READ_FAILED)
      case "\$s" in
        READ_FAILED|"") : ;;            # unreadable registry is NOT a verdict — keep waiting
        in-flight)      : ;;
        *)              echo "TERMINAL status=\$s"; exit 0 ;;
      esac
      sleep 20
    done; echo TIMEOUT; exit 3
  Run it BACKGROUNDED so its exit re-invokes the session. One watcher per batch is enough.
WATCHER
}

send_task_main "$@"
