# Rollback runbook

Rollback covers four independent surfaces: Git refs, launchd/runtime,
repository-local state, and the private memory vault. Restore one surface at a
time and verify it before moving to the next. Every live mutation still requires
the applicable operator gate.

---

## 1. Git rollback

To roll back a checkout from v3 to v2.0.0, stop the squad first. Verify that the
tag resolves to the commit you expect before switching:

```bash
git ls-remote --tags origin refs/tags/v2.0.0 'refs/tags/v2.0.0^{}'
```

If the command fails, returns no tag, or resolves to an unexpected commit, stop.
Otherwise create a local branch at the `v2.0.0` tag, sync Python dependencies,
and reinstall the pre-commit hook:

```bash
bin/squad stop
git switch -c v2 v2.0.0
uv sync
bash docs/install/install-pre-commit-hook.sh
```

Do not use `git checkout v2.0.0`. Checking out a tag directly leaves Git on a
detached HEAD, and v2.0.0's `bin/send-task.sh` refuses every job with
`SQUAD_BASE_BRANCH is unset and could not be derived from the checkout (detached HEAD or non-repo); refusing to guess a base branch.`

Return to v3 with:

```bash
git switch main
uv sync
bash docs/install/install-pre-commit-hook.sh
```

On macOS 27.2, v2.0.0 cannot start any job, so stay on v3. Neither command
pushes, moves, or creates a remote ref.

## 2. Runtime config and processes

### Stop the squad runtime

Use the lifecycle command rather than a raw tmux kill:

```bash
bin/squad stop
```

`bin/squad stop` writes a handoff and stops Chrono and the tmux session.
Detached board workers already running keep running until they finish; cancel an
individual running worker with `bin/vs-cancel-spawn.sh`.

### Restore a tracked plist safely

Repository plists are install templates. List them with
`git ls-files 'launchd/*.plist'`. Most carry literal `__VAULT_ROOT__` and
`__HOME__` tokens (check with `grep -lE '__[A-Z][A-Z0-9_]*__' launchd/*.plist`),
and the render step below fails closed on any token that survives. Never copy a
repository plist directly into `~/Library/LaunchAgents`. Render it, reject every
remaining token, lint it, install it atomically, then bootstrap it.

Set `AGENT` to one tracked filename such as `com.claudevibesquad.nightly.plist`.
This procedure refuses to overwrite an existing installed plist; preserve and
review the old file first if the destination already exists.

<!-- plist-restore-script: begin -->
```bash
set -euo pipefail

REPO_ROOT="${REPO_ROOT:-$(pwd)}"
AGENT="${AGENT:?set AGENT to one tracked .plist filename}"
LAUNCH_AGENTS_DIR="${LAUNCH_AGENTS_DIR:-${HOME}/Library/LaunchAgents}"

case "${AGENT}" in
    *.plist) ;;
    *) echo "ERROR: AGENT must end in .plist" >&2; exit 64 ;;
esac
case "${AGENT}" in
    */*) echo "ERROR: AGENT must be a filename, not a path" >&2; exit 64 ;;
esac

source_plist="${REPO_ROOT}/launchd/${AGENT}"
target_plist="${LAUNCH_AGENTS_DIR}/${AGENT}"
[[ -f "${source_plist}" ]] || { echo "ERROR: missing ${source_plist}" >&2; exit 1; }
mkdir -p "${LAUNCH_AGENTS_DIR}"
[[ ! -e "${target_plist}" ]] || {
    echo "ERROR: ${target_plist} already exists; preserve and review it before replacement" >&2
    exit 1
}

rendered_plist="$(mktemp "${LAUNCH_AGENTS_DIR}/${AGENT}.rendered.XXXXXX")"
cleanup_rendered() {
    if [[ -n "${rendered_plist:-}" && -f "${rendered_plist}" ]]; then
        rm -f -- "${rendered_plist}"
    fi
}
trap cleanup_rendered EXIT

python3 - "${source_plist}" "${rendered_plist}" "${REPO_ROOT}" "${HOME}" <<'PY'
from pathlib import Path
import sys

source, destination, repo_root, home = sys.argv[1:]
rendered = (
    Path(source)
    .read_text()
    .replace("__VAULT_ROOT__", repo_root)
    .replace("__HOME__", home)
)
Path(destination).write_text(rendered)
PY

if LC_ALL=C grep -Eq '__[A-Z][A-Z0-9_]*__' "${rendered_plist}"; then
    echo "ERROR: rendered plist still contains a template token" >&2
    exit 1
fi
plutil -lint "${rendered_plist}"
chmod 0644 "${rendered_plist}"
mv "${rendered_plist}" "${target_plist}"
rendered_plist=""

launchctl bootstrap "gui/$(id -u)" "${target_plist}"
launchctl print "gui/$(id -u)/${AGENT%.plist}"
```
<!-- plist-restore-script: end -->

The final `launchctl print` is the load postcondition. A successful file render
without a loaded agent is not a successful runtime restore.

### Start after shutdown

```bash
bin/squad up
```

## 3. Schemas and repository-local state

Literal command (unpiped):

```bash
git ls-files _state
```

Result in a public clone: exit 0 with only `_state/.gitkeep` tracked. Runtime
state under `_state/` is ignored and withheld from publication.

Git rollback therefore does not restore the untracked runtime registry,
receipts, or other local state under `_state/`. Do not include that directory in
a Git cleanup or reset procedure. Any cleanup remains a separate operator-gated
action with its own backup and recovery evidence.

## 4. Private memory vault

Create a new verified snapshot on demand with:

```bash
bin/vault-snapshot.sh
```

The optional nightly agent also invokes this command daily at 03:00 when
installed. Confirm a usable archive exists before rollback; the schedule alone
is not recovery evidence.

For a restore to a different path, extract the archive and rebuild the FTS index
because the index contains absolute note paths:

```bash
tar -xzf ~/vault-snapshots/chrono-vault-<stamp>.tar.gz -C <target-parent>
CHRONO_VAULT_ROOT=<target-parent>/Obsidian-Chrono .venv/bin/python -c \
  "import sys;sys.path.insert(0,'plugins/chrono-vault');import index;print(index.rebuild_index())"
```

Treat the restore as unverified until a separate, safe exercise measures both
RPO and RTO against a scratch destination.

---

## Current status

| Surface | Rollback status |
|---|---|
| Git ref | Switch to a local branch at `v2.0.0` (`git switch -c v2 v2.0.0`), run `uv sync` and the hook installer, and return with `git switch main`. Not usable on macOS 27.2. |
| Runtime config | Every tracked launchd agent renders to an install path via section 2; install state is host-specific, not a repository fact. |
| Squad shutdown | `bin/squad stop` stops Chrono and tmux; cancel detached board workers with `bin/vs-cancel-spawn.sh`. |
| Plist restore | Template rendering, unresolved-token rejection, lint, atomic install, bootstrap, and load verification are required. |
| Repository-local `_state/` | Not restored by Git; runtime state is untracked. |
| Memory vault | On-demand snapshots via `bin/vault-snapshot.sh` (or daily at 03:00 if the optional nightly routine is installed); scratch restore validation remains separate. |
