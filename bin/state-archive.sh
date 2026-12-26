#!/bin/bash
# Move finished job records out of the live folders. The nightly run passes its
# configured root; by hand, the root is the checkout this script lives in.
set -eu
export VAULT_ROOT="${VAULT_ROOT:-$(cd "$(dirname "$0")/.." && pwd -P)}"
exec python3 -B "${VAULT_ROOT}/scripts/python/state_archive.py" "$@"
