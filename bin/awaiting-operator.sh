#!/usr/bin/env bash
# Add and clear entries in _state/chrono/awaiting-operator.md (Chrono's open questions to the owner).
#
#   bin/awaiting-operator.sh add   '<question>' '<where it was asked>'
#   bin/awaiting-operator.sh clear '<part of the question, or its UTC stamp>'
#   bin/awaiting-operator.sh list
#
# add writes `- <UTC now> | <question> | <where>`; clear removes the one line that
# contains the text and refuses (exit 3, file unchanged) when none or several do.
# Never rewrite the file by hand: the status bar counts these lines.

set -uo pipefail

script_dir="$(cd -- "$(dirname -- "$(readlink -f -- "${BASH_SOURCE[0]}" 2>/dev/null || printf '%s' "${BASH_SOURCE[0]}")")" && pwd -P)" || exit 1
repo_root="$(cd -- "${script_dir}/.." && pwd -P)" || exit 1
# shellcheck source=../shared/repo-root.sh disable=SC1091
source "$(cd -- "$(dirname -- "$(readlink -f -- "${BASH_SOURCE[0]}" 2>/dev/null || printf '%s' "${BASH_SOURCE[0]}")")/.." && pwd -P)/shared/repo-root.sh"

if [[ $# -eq 0 || "${1:-}" == "-h" || "${1:-}" == "--help" ]]; then
    sed -n '2,10p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//' >&2
    exit 2
fi

PYTHONDONTWRITEBYTECODE=1 \
PYTHONPATH="${repo_root}/scripts/python${PYTHONPATH:+:${PYTHONPATH}}" \
    exec python3 -m chrono_state.awaiting --root "${VAULT_ROOT}" "$@"
