#!/bin/bash
# Remove unused uv cache entries; uv keeps installed tools and environments.
#
# uv takes an exclusive lock on the cache for `prune`, and every running
# `uvx <tool>` (an MCP server a Claude session spawned) holds a shared lock for
# its whole lifetime. Sessions run 24/7 here, so waiting uv's default 300 s
# only ended in "Timeout (300s) when waiting for lock" and a failed nightly
# (17 consecutive runs, 2026-10-30). UV_LOCK_TIMEOUT (seconds, uv >= 0.10;
# the message uv prints names it) makes the wait short. A busy cache is a skip,
# not a failure: nothing is wrong, the prune just runs on a night it is free.
set -euo pipefail

if ! command -v uv >/dev/null 2>&1; then
    echo "uv-cache-prune: uv is unavailable" >&2
    exit 1
fi

status=0
output="$(UV_LOCK_TIMEOUT="${UV_PRUNE_LOCK_TIMEOUT:-10}" uv cache prune 2>&1)" || status=$?
if [[ ${status} -eq 0 ]]; then
    printf '%s\n' "${output}"
    exit 0
fi

if printf '%s' "${output}" | /usr/bin/grep -q 'when waiting for lock'; then
    lock="${UV_CACHE_DIR:-${HOME}/.cache/uv}/.lock"
    holders="$(lsof -t "${lock}" 2>/dev/null | sort -u | paste -sd, - || true)"
    echo "uv-cache-prune: skipped: uv cache in use by a running uvx tool (pid ${holders:-unknown})"
    exit 0
fi

printf '%s\n' "${output}" >&2
exit "${status}"
