#!/bin/bash
# Host memory tripwire wrapper: runs scripts/python/memory_tripwire.py from launchd.
# Independent of the squad tmux session. See the module docstring for policy.
set -euo pipefail
export PATH="${HOME}/.local/bin:/opt/homebrew/bin:/opt/homebrew/sbin:/usr/sbin:/usr/bin:/bin:${PATH}"

# shellcheck source-path=SCRIPTDIR source=../shared/repo-root.sh disable=SC1091
source "$(cd -- "$(dirname -- "$(readlink -f -- "${BASH_SOURCE[0]}" 2>/dev/null || printf '%s' "${BASH_SOURCE[0]}")")/.." && pwd -P)/shared/repo-root.sh"

export PYTHONPATH="${VAULT_ROOT}/scripts/python${PYTHONPATH:+:${PYTHONPATH}}"
exec "${VAULT_ROOT}/.venv/bin/python" -m memory_tripwire "$@"
