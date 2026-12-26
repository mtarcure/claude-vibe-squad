#!/usr/bin/env bash
# Start, park, resume, close and list Chrono's promises (thread charters). One is active at a time.
#
#   bin/charter.sh start [--park-current] <name> '<ask>' '<done when>' ['<done when>' ...]
#   bin/charter.sh park   <name>    set it aside, finished or not
#   bin/charter.sh resume <name>    bring a parked one back
#   bin/charter.sh close  <name>    file it as complete; refused while a DONE-WHEN box is open
#   bin/charter.sh list             the active and the parked ones
#
# A refusal exits 3 and changes nothing. Log lines go through bin/charter-append.sh.

set -uo pipefail

script_dir="$(cd -- "$(dirname -- "$(readlink -f -- "${BASH_SOURCE[0]}" 2>/dev/null || printf '%s' "${BASH_SOURCE[0]}")")" && pwd -P)" || exit 1
repo_root="$(cd -- "${script_dir}/.." && pwd -P)" || exit 1
# shellcheck source=../shared/repo-root.sh disable=SC1091
source "$(cd -- "$(dirname -- "$(readlink -f -- "${BASH_SOURCE[0]}" 2>/dev/null || printf '%s' "${BASH_SOURCE[0]}")")/.." && pwd -P)/shared/repo-root.sh"

case "${1:-}" in
    start|park|resume|close|list) ;;
    *)
        sed -n '2,10p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//' >&2
        exit 2
        ;;
esac
command="$1"
shift

PYTHONDONTWRITEBYTECODE=1 \
PYTHONPATH="${repo_root}/scripts/python${PYTHONPATH:+:${PYTHONPATH}}" \
    exec python3 -m chrono_state.thread_charters "${command}" --root "${VAULT_ROOT}" "$@"
