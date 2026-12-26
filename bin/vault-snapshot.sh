#!/usr/bin/env bash
# Snapshot the private memory vault to a verified, timestamped archive.
#
# Design spec §2.5 calls the vault "the only copy of squad memory" and puts it
# out of scope for every repo operation. On 2026-08-09 that copy had no
# protection at all: no git, no Time Machine destination, no sync container, and
# an empty backups/ directory INSIDE the vault with nothing writing to it. A
# backup stored inside the thing it protects dies with it, which is why the
# default destination here is a sibling of the vault, never a child.
#
# Non-destructive by construction: it only ever reads the vault and writes one
# new archive. It never deletes a previous snapshot -- pruning is a separate
# operator decision, because "the cleanup deleted the backups" is the failure
# this exists to prevent.
#
# The one archive also carries Chrono's private notes, decisions and open-work
# list under a second top-level folder, chrono-private/ (memory/, decisions.jsonl,
# OPEN-WORK.md). The vault's search index (index/) and audit files (audit/) are
# left out on purpose: the index is rebuilt from the notes on restore and the
# audit files have no reader.
#
# Usage:
#   bin/vault-snapshot.sh                 # snapshot to the default destination
#   bin/vault-snapshot.sh --dest DIR      # snapshot elsewhere
#   bin/vault-snapshot.sh --verify FILE   # re-verify an existing archive
set -uo pipefail

# shellcheck source-path=SCRIPTDIR source=../shared/vault-snapshot-dest.sh disable=SC1091
source "$(cd -- "$(dirname -- "$(readlink -f -- "${BASH_SOURCE[0]}" 2>/dev/null || printf '%s' "${BASH_SOURCE[0]}")")/.." && pwd -P)/shared/vault-snapshot-dest.sh" || exit $?

VAULT="${CHRONO_VAULT_ROOT:-$HOME/Obsidian-Chrono}"
REPO_ROOT="$(cd -- "$(dirname -- "$(readlink -f -- "${BASH_SOURCE[0]}" 2>/dev/null || printf '%s' "${BASH_SOURCE[0]}")")/.." && pwd -P)"
# Chrono's private notes are Claude Code's per-project memory folder; the folder
# name is the repo path with every non-alphanumeric character turned into "-".
PRIVATE_NOTES="${CHRONO_PRIVATE_NOTES_DIR:-$HOME/.claude/projects/$(printf '%s' "$REPO_ROOT" | sed 's/[^A-Za-z0-9]/-/g')/memory}"
CHRONO_STATE="${CHRONO_STATE_DIR:-$REPO_ROOT/_state/chrono}"
DEST="$(vault_snapshot_dest)" || exit $?
MODE="snapshot"
VERIFY_TARGET=""

while [[ $# -gt 0 ]]; do
    case "$1" in
        --dest) DEST="$2"; shift 2 ;;
        --verify) MODE="verify"; VERIFY_TARGET="$2"; shift 2 ;;
        --help|-h) sed -n '2,25p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
        *) echo "unknown argument: $1" >&2; exit 2 ;;
    esac
done

note_count() { find "$1/notes" -name '*.md' -type f 2>/dev/null | wc -l | tr -d ' '; }

verify_archive() {
    local archive="$1" expected="$2" private_expected="${3:-}"
    [[ -f "$archive" ]] || { echo "ERROR: archive not found: $archive" >&2; return 1; }
    # Read the archive back rather than trusting the writer: a snapshot nobody can
    # restore is not a backup.
    local actual
    actual="$(tar -tzf "$archive" 2>/dev/null | grep -cE '^[^/]*/notes/.*\.md$')"
    echo "  archive notes: ${actual}"
    if [[ -n "$expected" ]]; then
        echo "  source notes : ${expected}"
        if [[ "$actual" != "$expected" ]]; then
            echo "ERROR: note count mismatch — archive is NOT a faithful copy" >&2
            return 1
        fi
    fi
    if ! tar -tzf "$archive" >/dev/null 2>&1; then
        echo "ERROR: archive does not list cleanly; treat it as corrupt" >&2
        return 1
    fi
    if [[ -n "$private_expected" ]]; then
        local private_actual
        private_actual="$(tar -tzf "$archive" 2>/dev/null | grep -cE '^chrono-private/.*[^/]$')"
        echo "  archive private files: ${private_actual} (source ${private_expected})"
        if [[ "$private_actual" != "$private_expected" ]]; then
            echo "ERROR: private file count mismatch — archive is NOT a faithful copy" >&2
            return 1
        fi
    fi
    return 0
}

if [[ "$MODE" == "verify" ]]; then
    echo "Verifying ${VERIFY_TARGET}"
    verify_archive "$VERIFY_TARGET" "" || exit 1
    echo "OK: archive lists cleanly."
    exit 0
fi

[[ -d "$VAULT" ]] || { echo "ERROR: vault not found: $VAULT" >&2; exit 1; }
[[ -f "$VAULT/.chrono-vault" ]] || {
    echo "ERROR: $VAULT has no .chrono-vault marker; refusing to snapshot the wrong directory" >&2
    exit 1
}

# The destination must not live inside the vault. A backup that shares the
# vault's fate is not a backup, and the empty in-vault backups/ directory is
# exactly that mistake already made once.
case "$(cd "$DEST" 2>/dev/null && pwd -P || echo "$DEST")" in
    "$(cd "$VAULT" && pwd -P)"|"$(cd "$VAULT" && pwd -P)"/*)
        echo "ERROR: destination is inside the vault; a backup stored inside what it protects dies with it" >&2
        exit 1 ;;
esac

mkdir -p "$DEST" || { echo "ERROR: cannot create $DEST" >&2; exit 1; }

STAMP="$(date -u +%Y%m%d-%H%M%SZ)"
ARCHIVE="${DEST}/chrono-vault-${STAMP}.tar.gz"
SOURCE_NOTES="$(note_count "$VAULT")"

echo "Vault    : ${VAULT}"
echo "Notes    : ${SOURCE_NOTES}"
echo "Archive  : ${ARCHIVE}"

# Chrono's private notes, decisions and open-work list are copied to a stage
# folder first, so the archive holds one consistent copy even while Chrono is
# appending to them. A part that does not exist is said out loud and skipped:
# it must not cost the night the vault backup.
STAGE="$(mktemp -d "${TMPDIR:-/tmp}/vault-snapshot-stage.XXXXXX")" || { echo "ERROR: cannot create a stage folder" >&2; exit 1; }
trap 'rm -rf "$STAGE"' EXIT
mkdir -p "$STAGE/chrono-private" || exit 1
if [[ -d "$PRIVATE_NOTES" ]]; then
    cp -R "$PRIVATE_NOTES" "$STAGE/chrono-private/memory" || exit 1
else
    echo "WARNING: Chrono's private notes folder not found, NOT backed up: ${PRIVATE_NOTES}" >&2
fi
for part in decisions.jsonl OPEN-WORK.md; do
    if [[ -f "$CHRONO_STATE/$part" ]]; then
        cp "$CHRONO_STATE/$part" "$STAGE/chrono-private/$part" || exit 1
    else
        echo "WARNING: ${CHRONO_STATE}/${part} not found, NOT backed up" >&2
    fi
done
# Not every squad has these, so a missing one is no warning.
for part in awaiting-operator.md wallets.md thread-charters; do
    [[ ! -e "$CHRONO_STATE/$part" ]] || cp -R "$CHRONO_STATE/$part" "$STAGE/chrono-private/$part" || exit 1
done
# Everything that is not a folder, so a link counts the same here and in the archive.
PRIVATE_FILES="$(find "$STAGE/chrono-private" ! -type d | wc -l | tr -d ' ')" || exit 1

# -C the parent so the archive contains top-level directories rather than
# absolute paths, which makes restore a plain tar -xzf anywhere. The search
# index and the audit files are left out (rebuilt / unread).
umask 077
# Never overwrite another snapshot: if one was started in this same second, wait
# for the next one.
until (set -C; : > "$ARCHIVE") 2>/dev/null; do
    if [[ ! -e "$ARCHIVE" ]]; then
        echo "ERROR: cannot write to ${DEST}" >&2
        exit 1
    fi
    sleep 1
    ARCHIVE="${DEST}/chrono-vault-$(date -u +%Y%m%d-%H%M%SZ).tar.gz"
    echo "Archive  : ${ARCHIVE}"
done
if ! tar -czf "$ARCHIVE" \
        --exclude "$(basename "$VAULT")/index" --exclude "$(basename "$VAULT")/audit" \
        -C "$(dirname "$VAULT")" "$(basename "$VAULT")" \
        -C "$STAGE" chrono-private 2>/dev/null; then
    echo "ERROR: archive creation failed" >&2
    rm -f "$ARCHIVE"
    exit 1
fi

echo "Size     : $(du -h "$ARCHIVE" | cut -f1)"
echo "Verifying (reading the archive back):"
if ! verify_archive "$ARCHIVE" "$SOURCE_NOTES" "$PRIVATE_FILES"; then
    echo "ERROR: verification failed; the archive is retained at ${ARCHIVE} for inspection" >&2
    exit 1
fi

echo "OK: ${SOURCE_NOTES} notes and ${PRIVATE_FILES} private files captured and verified."
cat <<RESTORE

Restore procedure (rehearsed 2026-08-09; the private-files step added 2026-12-23):

  1. tar -xzf ${ARCHIVE} -C <target-parent>
  2. CHRONO_VAULT_ROOT=<target-parent>/$(basename "$VAULT") \\
       .venv/bin/python -c "import sys;sys.path.insert(0,'plugins/chrono-vault');\\
       import index;print(index.rebuild_index())"
  3. Chrono's private files are under <target-parent>/chrono-private/ : copy
     memory/ back to ${PRIVATE_NOTES},
     and everything else in there back to ${CHRONO_STATE}/.

  Step 2 is ALWAYS required: the archive leaves out the search index (index/) and
  the audit files (audit/), and the index stores ABSOLUTE note paths, so a vault
  without a rebuilt index fails every recall. Rehearsed: restore + rebuild ->
  1839 indexed, 0 quarantined, recall working.
RESTORE
echo
echo "Existing snapshots (none are ever auto-deleted):"
ls -1t "$DEST"/chrono-vault-*.tar.gz 2>/dev/null | head -5 | sed 's/^/  /'
