#!/usr/bin/env bash
# Weekly trim of _state/chrono/OPEN-WORK.md, using the existing compaction.
#
#   bin/workboard-compact.sh
#
# Keeps every open item and the focus, moves the settled history to
# _state/chrono/OPEN-WORK-archive-<UTC date>.md beside it, and refuses unless the
# census and projection survive (chrono_state.workboard.compact). The nightly
# runs it on Sundays. Quiet no-op when the work list is missing or was already
# compacted today.

set -uo pipefail

script_dir="$(cd -- "$(dirname -- "$(readlink -f -- "${BASH_SOURCE[0]}" 2>/dev/null || printf '%s' "${BASH_SOURCE[0]}")")" && pwd -P)" || exit 1
repo_root="$(cd -- "${script_dir}/.." && pwd -P)" || exit 1
# shellcheck source=../shared/repo-root.sh disable=SC1091
source "$(cd -- "$(dirname -- "$(readlink -f -- "${BASH_SOURCE[0]}" 2>/dev/null || printf '%s' "${BASH_SOURCE[0]}")")/.." && pwd -P)/shared/repo-root.sh"

ledger="${VAULT_ROOT}/_state/chrono/OPEN-WORK.md"
archive="${VAULT_ROOT}/_state/chrono/OPEN-WORK-archive-$(date -u +%Y-%m-%d).md"

if [[ ! -f "${ledger}" ]]; then
    echo "workboard-compact: no work list at ${ledger}; nothing to do"
    exit 0
fi
if [[ -e "${archive}" ]]; then
    echo "workboard-compact: already compacted today (${archive##*/})"
    exit 0
fi

PYTHONDONTWRITEBYTECODE=1 \
PYTHONPATH="${repo_root}/scripts/python${PYTHONPATH:+:${PYTHONPATH}}" \
    exec python3 -m chrono_state.workboard compact --path "${ledger}" --apply
