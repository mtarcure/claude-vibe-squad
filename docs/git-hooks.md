# Git hooks

Vibe Squad installs its private-memory leak guard and a reviewed validator bundle in Git's private hooks directory. The installed files sit outside the mutable worktree, so checking out another branch cannot replace code that Git runs on your next commit.

## Install it (one-time, per clone)

From the repository root:

```sh
bash docs/install/install-pre-commit-hook.sh
```

The installer copies [`scripts/hooks/pre-commit`](../scripts/hooks/pre-commit), the release-version validator, and the declared validator bundle to Git's private hooks directory, then creates a small managed entrypoint. These are regular files, not symlinks; the entrypoint and guard are executable. Re-run the installer after pulling guard or validator updates so the snapshots stay current.

Do not point `core.hooksPath` at a tracked directory, and do not link a file in `.git/hooks/` back into the worktree. Both patterns let a checked-out branch replace code that runs with your user permissions. The tracked `.githooks/pre-commit` file is not an installation target.

## Verify it

```sh
bash bin/doctor.sh --check-pre-commit-hook
git config --show-origin --get-all core.hooksPath  # expect no output and exit 1
git hook run pre-commit                            # expect validation output and exit 0 when checks pass
```

The doctor check resolves Git's effective hooks directory rather than checking local config alone. It fails if a global or system `core.hooksPath` overrides the private directory, or if the entrypoint or copied guard is missing, non-executable, or a symlink. The installer reports the origin of any override and refuses to claim success until it is removed.

## What the local guard does

The installed `vibe-squad-pre-commit` snapshot rejects staged private-memory artifacts:

- restricted-sensitivity frontmatter;
- private engagement paths under `_state/`;
- a literal `${CHRONO_VAULT_ROOT}` phantom path; and
- legacy `kg.db*`, `.db-wal`, and `.db-shm` artifacts.

It reads staged index blobs, so unstaged worktree content cannot hide a staged restricted file or trigger a false rejection. Any failure to enumerate or read staged objects blocks the commit rather than passing silently.

The installer refuses to overwrite an unrelated existing pre-commit hook by default. After reviewing its bytes, pass `--replace-unmanaged-sha256 <sha256>` to replace that exact hook while retaining a regular-file backup. The installer never runs or composes the old hook. `bin/doctor.sh` reports an unresolved installation as an issue.

## Repository-wide checks

The installed hook checks release-version agreement, then runs routing and live capability-home validation. Capability, registry, and skill changes trigger their validators; shell and dispatch-toolkit changes emit format warnings. Staged `moat/` changes trigger Tier-A scanning when Node and the scanner are present; the hook reports a skip when either is absent. Install moat dependencies with `npm ci --prefix moat` before rerunning the installer so its snapshot includes TypeScript.

The local hook executes the reviewed validator snapshots and reads checkout files as data; it never imports validator code from the mutable worktree. Public CI also runs a subset of repository checks (see [Production readiness](production-readiness.md)). The private exact-target Tier-B scanner belongs in private pre-push and CI enforcement; see [`moat/boundary/README.md`](../moat/boundary/README.md).
