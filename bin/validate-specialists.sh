#!/usr/bin/env bash
# Validate the four shared work types, all sixteen adapters, and their capability
# declarations. The maintained Python engines also serve the installed hook.
# No `set -e`: each python call's $? is captured to decide the exit code, and
# -e would abort before the capture.
set -uo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)"
VALIDATION_ROOT="${VAULT_ROOT:-${REPO_ROOT}}"

# Name the interpreter that will actually run. The 2026-08-31 settlement outage
# cost five tasks partly because nothing said WHICH python3 ran, so a failure
# that was really "the caller gave us macOS 3.9" read as "the repository is
# unhealthy". One line, and it makes that class of failure self-describing.
_vs_python="$(command -v python3 2>/dev/null || echo '<none>')"
echo "INFO: python3 -> ${_vs_python} ($("${_vs_python}" -V 2>&1))" >&2

python3 "${REPO_ROOT}/scripts/python/validate_specialists.py" \
    --root "${VALIDATION_ROOT}" "$@"
specialist_status=$?

capability_args=()
if [[ ! -f "${VALIDATION_ROOT}/shared/registries/skill-tool-registry.tsv" ]]; then
    # Public CI and local clones use the same checks, with no private history.
    # The engines distinguish an unpublished registry from a missing tracked file.
    capability_args=(--only boundary,index,source,required,existence)
    echo "INFO: private registry absent — checking public work types, adapters and index." >&2
elif [[ "${SQUAD_CI_HOST_INDEPENDENT:-0}" == "1" ]]; then
    capability_args=(--only boundary,parity,index,source,required)
    echo "INFO: capability-home gate is using the host-independent CI subset; live existence remains enforced by the local pre-commit hook." >&2
fi

# `"${capability_args[@]}"` on an EMPTY array is an unbound-variable error under
# `set -u` in bash 3.2, which is what macOS ships. The `+` form expands to
# nothing when unset and to the elements otherwise.
python3 "${REPO_ROOT}/scripts/python/validate_capability_homes.py" \
    --repo-root "${VALIDATION_ROOT}" ${capability_args[@]+"${capability_args[@]}"}
capability_status=$?

if (( specialist_status != 0 )); then
    exit "$specialist_status"
fi
exit "$capability_status"
