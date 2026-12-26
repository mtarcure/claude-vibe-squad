#!/usr/bin/env bash
# Weekly disk hygiene. Read-only plan unless the operator approved cleanup
# (_state/weekly-hygiene.approved) AND --apply is passed. See
# scripts/python/weekly_hygiene.py for what it will and will not remove.
set -euo pipefail
# shellcheck source-path=SCRIPTDIR source=../shared/repo-root.sh disable=SC1091
source "$(cd -- "$(dirname -- "$(readlink -f -- "${BASH_SOURCE[0]}" 2>/dev/null || printf '%s' "${BASH_SOURCE[0]}")")/.." && pwd -P)/shared/repo-root.sh"
extra=()
# Work repositories whose lane branches are swept too, e.g. HYGIENE_WORK_REPOS="$HOME/my-project"
IFS=':' read -r -a repos <<<"${HYGIENE_WORK_REPOS:-}"
for repo in ${repos[@]+"${repos[@]}"}; do [[ -n "${repo}" ]] && extra+=(--repo "${repo}"); done
exec env VAULT_ROOT="${VAULT_ROOT}" python3 -I -B "${VAULT_ROOT}/scripts/python/weekly_hygiene.py" ${extra[@]+"${extra[@]}"} "$@"
