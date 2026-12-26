#!/usr/bin/env python3
"""V2 Task 2.3 — worktree-per-instance concurrency pool and F4 .git denials.

The security property is allowlist-based, not denylist-based: a task's
Seatbelt write scope starts with its own worktree root (validated to be a
real, non-aliased, registered ``git worktree``, never the shared git
directory or a path inside it). A commit profile also grants the authenticated
attempt's Git metadata, object store, and branch/ref-log directories. Denial
of all other shared ``.git`` state — refs,
config, hooks, remotes, sibling worktrees, the integration branch — falls
out of ``(deny default)`` in ``seatbelt_profile.compile_profile`` by
construction; this module does not reimplement Seatbelt enforcement or
Task 2.1's scheduler, it composes both.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from contextlib import contextmanager
import fcntl
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import subprocess
import tempfile
from typing import Mapping, Sequence

from disk_hygiene import REGENERABLE_NAMES
from launch_hygiene import run_sanitized
from seatbelt_profile import CompiledProfile, ProfileSpec, compile_profile

try:
    import board_router
except ImportError:  # pragma: no cover - package-context fallback
    from . import board_router  # type: ignore[no-redef]


GIT_RESOURCE_CLASSES: tuple[str, ...] = (
    "git_refs",
    "git_config",
    "git_hooks",
    "git_remotes",
    "integration_branch",
)
_GIT_EXECUTABLE = Path("/usr/bin/git")
_WORKTREE_ADD_TIMEOUT_SECONDS = 180
_TASK_RE = re.compile(r"^TASK-[A-Za-z0-9][A-Za-z0-9._-]{3,127}$")
_ATTEMPT_RE = re.compile(r"^d-[0-9a-f]{32}$")
_UNSAFE_BRANCH_CHARS = re.compile(r"[\s~^:?*\[\\]")
_OBJECT_ID_RE = re.compile(r"^[0-9a-f]{40,64}$")
_WORKER_CREDENTIAL_EXCLUDE_PATTERN = "/.role-capabilities/"
# ``integrate_worktree_commits`` is the last production call that still has the
# authenticated write scope and bridge-owned exclusions. Register that bounded
# contract for ``WorktreePool.release`` in the same supervisor process so the
# release seam can sweep ignored outputs before deleting the worktree.
_RELEASE_EVIDENCE_CONTRACTS: dict[
    tuple[str, str], tuple[tuple[str, ...], tuple[str, ...]]
] = {}


class WorktreeIsolationError(RuntimeError):
    """A worktree cannot be provisioned, or its write scope is not provably isolated."""


# Bound from the controller repository, never from a worker's .git pointer.
_GIT_BINDINGS: dict[Path, tuple[Path, Path]] = {}


def _git_environment(cwd: Path) -> dict[str, str]:
    environment = {
        "LC_ALL": "C", "PATH": "/usr/bin:/bin:/usr/sbin:/sbin",
        "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": "/dev/null",
        "GIT_TERMINAL_PROMPT": "0", "GIT_NO_REPLACE_OBJECTS": "1",
    }
    root = Path(os.path.realpath(cwd))
    binding = _GIT_BINDINGS.get(root)
    if binding is not None:
        git_dir, common = binding
        pointer = root / ".git"
        try:
            if (pointer.is_symlink() or not pointer.is_file()
                    or pointer.read_text().strip() != f"gitdir: {git_dir}"
                    or any(path.is_symlink() for path in (git_dir, *git_dir.parents))
                    or (git_dir / "commondir").is_symlink()
                    or (git_dir / "commondir").read_text().strip() != "../.."
                    or os.path.lexists(git_dir / "config.worktree")):
                raise WorktreeIsolationError("worker Git metadata identity changed")
        except OSError as exc:
            raise WorktreeIsolationError(f"worker Git metadata unavailable: {exc}") from exc
        environment.update(GIT_DIR=str(git_dir), GIT_COMMON_DIR=str(common),
                           GIT_WORK_TREE=str(root))
    return environment


def _bind_worker_git(root: Path, common: Path) -> None:
    # Registration is discovered from controller-owned common metadata. The
    # backlink is checked as data; it is never passed to Git as a repository.
    matches = []
    for directory in (common / "worktrees").iterdir():
        backlink = directory / "gitdir"
        if directory.is_symlink() or backlink.is_symlink():
            continue
        if backlink.is_file() and backlink.read_text().strip() == str(root / ".git"):
            matches.append(directory)
    if len(matches) != 1:
        raise WorktreeIsolationError("cannot bind registered worker Git metadata")
    previous = _GIT_BINDINGS.get(root)
    binding = (matches[0], common)
    if previous is not None and previous != binding:
        raise WorktreeIsolationError("registered worker Git metadata changed")
    _GIT_BINDINGS[root] = binding
    _git_environment(root)


@contextmanager
def _controller_git_environment(cwd: Path, index_file: Path | None):
    environment = _git_environment(cwd)
    binding = _GIT_BINDINGS.get(Path(os.path.realpath(cwd)))
    if binding is None:
        if index_file is not None:
            environment["GIT_INDEX_FILE"] = str(index_file)
        yield environment
        return
    git_dir, common = binding
    # Git reads config.worktree before command-line -c overrides. A private
    # metadata view prevents a worker racing that file into the linked gitdir
    # from injecting filters/includes. Objects, refs and the index stay pinned.
    with tempfile.TemporaryDirectory(prefix="board-git-metadata-") as directory:
        private = Path(directory).resolve()
        (private / "HEAD").write_bytes((git_dir / "HEAD").read_bytes())
        (private / "commondir").write_text(str(common) + "\n")
        environment.update(GIT_DIR=str(private), GIT_COMMON_DIR=str(common),
                           GIT_INDEX_FILE=str(index_file or git_dir / "index"))
        yield environment


def _run_git(
    args: Sequence[str],
    *,
    cwd: Path,
    timeout: float = 10,
    index_file: Path | None = None,
    input_text: str | None = None,
) -> subprocess.CompletedProcess[str]:
    try:
        with _controller_git_environment(cwd, index_file) as environment:
            return subprocess.run(
                [
                    str(_GIT_EXECUTABLE),
                    # CBSE hardening (corpus C section 1.A / defensive posture #1):
                    # every board git op in a worker-controlled worktree runs with
                    # hook and fsmonitor execution disabled so a worker-planted
                    # `.git/hooks/*` or `core.fsmonitor` program can never fire on
                    # the host. A command-line `-c` overrides any value the same key
                    # carries in a (potentially worker-planted) config file.
                    "-c",
                    "core.hooksPath=/dev/null",
                    "-c",
                    "core.fsmonitor=",
                    "-c",
                    "gc.auto=0",
                    *args,
                ],
                cwd=str(cwd),
                capture_output=True,
                input=input_text,
                text=True,
                timeout=timeout,
                check=False,
                close_fds=True,
                # Neutralize worker-plantable global/system git config as a second
                # CBSE layer: HOME is already absent here, and pinning the global and
                # system config to /dev/null keeps a planted `~/.gitconfig` (aliases,
                # `core.hooksPath`, `sshCommand`, pager/editor exec) out of every
                # board plumbing call. Commit identity is git's built-in
                # username@hostname auto-detection, unaffected by these settings.
                env=environment,
            )
    except (OSError, subprocess.SubprocessError) as exc:
        raise WorktreeIsolationError(f"git invocation failed: {exc}") from exc


def _canonical_existing(path: Path, label: str) -> Path:
    raw = Path(path)
    if not raw.is_absolute():
        raise WorktreeIsolationError(f"{label} must be an absolute path: {raw}")
    try:
        resolved = Path(os.path.realpath(raw))
        if not resolved.exists():
            raise WorktreeIsolationError(f"{label} does not exist: {raw}")
    except OSError as exc:
        raise WorktreeIsolationError(f"{label} is unavailable: {raw}: {exc}") from exc
    return resolved


def git_common_dir(repo_root: Path) -> Path:
    """Resolve the one shared git directory for a main repo or a linked worktree."""

    root = _canonical_existing(Path(repo_root), "repo root")
    completed = _run_git(["rev-parse", "--git-common-dir"], cwd=root)
    if completed.returncode != 0:
        raise WorktreeIsolationError(
            f"cannot resolve git-common-dir for {root}: {completed.stderr.strip()}"
        )
    raw = completed.stdout.strip()
    if not raw:
        raise WorktreeIsolationError(f"git-common-dir was empty for {root}")
    candidate = Path(raw)
    if not candidate.is_absolute():
        candidate = root / candidate
    try:
        resolved = Path(os.path.realpath(candidate))
    except OSError as exc:
        raise WorktreeIsolationError(f"git-common-dir is unavailable: {exc}") from exc
    if not resolved.is_dir():
        raise WorktreeIsolationError(f"git-common-dir is not a directory: {resolved}")
    return resolved


def _registered_worktree_roots(repo_root: Path) -> tuple[Path, ...]:
    completed = _run_git(["worktree", "list", "--porcelain"], cwd=repo_root)
    if completed.returncode != 0:
        raise WorktreeIsolationError(f"cannot list worktrees: {completed.stderr.strip()}")
    roots: list[Path] = []
    for line in completed.stdout.splitlines():
        if line.startswith("worktree "):
            roots.append(Path(os.path.realpath(line[len("worktree "):])))
    return tuple(roots)


def _atomic_replace_text(path: Path, content: str) -> None:
    """Replace one Git metadata file with fsync-before-rename durability."""

    try:
        current = path.lstat()
    except FileNotFoundError:
        mode = 0o600
    except OSError as exc:
        raise WorktreeIsolationError(f"cannot inspect {path}: {exc}") from exc
    else:
        if not stat.S_ISREG(current.st_mode):
            raise WorktreeIsolationError(
                f"refusing to replace non-regular Git metadata: {path}"
            )
        mode = stat.S_IMODE(current.st_mode)

    descriptor = -1
    temporary_path: Path | None = None
    try:
        descriptor, raw_temporary_path = tempfile.mkstemp(
            prefix=f".{path.name}.",
            dir=str(path.parent),
        )
        temporary_path = Path(raw_temporary_path)
        os.fchmod(descriptor, mode)
        payload = content.encode("utf-8")
        offset = 0
        while offset < len(payload):
            written = os.write(descriptor, payload[offset:])
            if written <= 0:
                raise OSError("short write while replacing Git metadata")
            offset += written
        os.fsync(descriptor)
        os.close(descriptor)
        descriptor = -1
        os.replace(temporary_path, path)
        temporary_path = None
        directory_descriptor = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(directory_descriptor)
        finally:
            os.close(directory_descriptor)
    except OSError as exc:
        raise WorktreeIsolationError(f"cannot atomically replace {path}: {exc}") from exc
    finally:
        if descriptor >= 0:
            os.close(descriptor)
        if temporary_path is not None:
            try:
                temporary_path.unlink()
            except FileNotFoundError:
                pass


def _ensure_worker_credential_exclusion(repo_root: Path) -> None:
    """Keep generated provider configs out of every linked worktree index.

    Git resolves ``info/exclude`` through the common Git directory for linked
    worktrees. Installing one root-anchored rule there therefore covers both
    already-live and future attempt worktrees without adding a tracked or
    untracked ``.gitignore`` to a worker's branch.
    """

    common = git_common_dir(repo_root)
    info_directory = common / "info"
    try:
        info_directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    except OSError as exc:
        raise WorktreeIsolationError(
            f"cannot create Git exclude directory {info_directory}: {exc}"
        ) from exc
    if not info_directory.is_dir():
        raise WorktreeIsolationError(
            f"Git exclude directory is not a directory: {info_directory}"
        )

    # Serialize with integration's existing common-Git lock: replacing an
    # exclude file is small, but two fresh supervisors must not lose each
    # other's repository-local patterns in a read/modify/rename race.
    lock_path = common / "board-integration.lock"
    try:
        lock_descriptor = os.open(lock_path, os.O_RDWR | os.O_CREAT, 0o600)
    except OSError as exc:
        raise WorktreeIsolationError(
            f"cannot open Git metadata lock {lock_path}: {exc}"
        ) from exc
    # Acquired outside the release block on purpose: the sole handler at the
    # construction site catches WorktreeIsolationError, so a raw OSError here
    # would escape it, and unlocking a lock we never took is not a release.
    try:
        fcntl.flock(lock_descriptor, fcntl.LOCK_EX)
    except OSError as exc:
        os.close(lock_descriptor)
        raise WorktreeIsolationError(
            f"cannot lock Git metadata lock {lock_path}: {exc}"
        ) from exc
    try:
        exclude_path = info_directory / "exclude"
        try:
            existing = exclude_path.read_text(encoding="utf-8")
        except FileNotFoundError:
            existing = ""
        except OSError as exc:
            raise WorktreeIsolationError(
                f"cannot read Git exclude file {exclude_path}: {exc}"
            ) from exc
        if _WORKER_CREDENTIAL_EXCLUDE_PATTERN in existing.splitlines():
            return
        separator = "" if not existing or existing.endswith("\n") else "\n"
        _atomic_replace_text(
            exclude_path,
            f"{existing}{separator}{_WORKER_CREDENTIAL_EXCLUDE_PATTERN}\n",
        )
    finally:
        fcntl.flock(lock_descriptor, fcntl.LOCK_UN)
        os.close(lock_descriptor)


def worktree_write_scope_paths(worktree_root: Path, repo_root: Path) -> tuple[Path, ...]:
    """Validate and return the exact, sole Seatbelt write scope for one worktree.

    Rejects the shared git directory itself, any path inside it, and any
    path that is not the realpath-identical root of a currently registered
    ``git worktree`` (blocking symlink/hardlink aliases of a real worktree).
    """

    root = _canonical_existing(Path(worktree_root), "worktree root")
    common = git_common_dir(repo_root)
    if root == common or common in root.parents:
        raise WorktreeIsolationError(f"worktree root is the shared git directory: {root}")
    if root in common.parents or root == common.parent and common.name == ".git":
        # A worktree root can never legitimately be an ancestor of the shared dir.
        raise WorktreeIsolationError(f"worktree root contains the shared git directory: {root}")
    try:
        if os.path.commonpath((str(root), str(common))) == str(common):
            raise WorktreeIsolationError(f"worktree root is inside the shared git directory: {root}")
    except ValueError:
        pass  # different drives is not a concept on POSIX; unreachable here.
    registered = _registered_worktree_roots(repo_root)
    if root not in registered:
        raise WorktreeIsolationError(
            f"worktree root is not a registered git worktree of {repo_root}: {root}"
        )
    _bind_worker_git(root, common)
    return (root,)


def _validate_task_attempt(task_id: str, attempt_id: str) -> None:
    if not isinstance(task_id, str) or not _TASK_RE.fullmatch(task_id):
        raise WorktreeIsolationError(f"invalid task id: {task_id!r}")
    if not isinstance(attempt_id, str) or not _ATTEMPT_RE.fullmatch(attempt_id):
        raise WorktreeIsolationError(f"invalid attempt id: {attempt_id!r}")


def _branch_name(task_id: str, attempt_id: str) -> str:
    candidate = f"worktree/{task_id}/{attempt_id}"
    if (
        ".." in candidate
        or candidate.startswith("-")
        or candidate.endswith(".lock")
        or candidate.endswith("/")
        or candidate.startswith("/")
        or "@{" in candidate
        or candidate == "@"
        or _UNSAFE_BRANCH_CHARS.search(candidate)
        or any(ord(character) < 32 for character in candidate)
    ):
        raise WorktreeIsolationError(f"derived branch name is unsafe: {candidate!r}")
    return candidate


@dataclass(frozen=True)
class WorktreeHandle:
    task_id: str
    attempt_id: str
    branch: str
    worktree_root: Path
    repo_root: Path
    base_commit: str = ""
    base_branch: str = ""
    external_work_repo: bool = False


@dataclass(frozen=True)
class WorktreeIntegrationReceipt:
    status: str
    task_id: str
    base_commit: str
    worker_head: str
    target_before: str
    target_after: str
    integration_commit: str
    exact_worker_history: bool
    integrated_paths: tuple[str, ...]
    excluded_paths: tuple[str, ...]
    uncommitted_excluded_paths: tuple[str, ...]
    # A deletion must be stated, never inferred by diffing the receipt's other
    # fields: `integrated_paths` alone cannot distinguish "this path was
    # modified" from "this path was removed". `authorized_delete_paths` records
    # the frozen capability the deletions were checked against, so the audit
    # trail carries both what disappeared and under which authorization.
    deleted_paths: tuple[str, ...] = ()
    authorized_delete_paths: tuple[str, ...] = ()
    target_branch: str = ""
    attempts: int = 1


EVIDENCE_SELECTION_POLICY = (
    "declared-write-scope+explicit-outputs+git-ignore+bounded-untracked/v1"
)
EVIDENCE_MAX_UNTRACKED_FILES = 256
EVIDENCE_MAX_UNTRACKED_FILE_BYTES = 8 * 1024 * 1024
EVIDENCE_MAX_UNTRACKED_TOTAL_BYTES = 32 * 1024 * 1024
_EVIDENCE_PATH_SAMPLE_LIMIT = 32
_EVIDENCE_PATH_DISPLAY_LIMIT = 256


@dataclass(frozen=True)
class AttemptEvidenceReceipt:
    """Discoverability record for work retained on one private attempt branch.

    ``evidence_location`` is a Git ref plus commit whenever a snapshot exists.
    A bounded/non-regular untracked file that cannot be committed instead keeps
    the attempt worktree named here and forces ``worktree_retained_required``.
    Path arrays are bounded samples; their adjacent counts are authoritative.

    ``explicit_output_paths`` names explicit snapshot inputs for squad attempts.
    For external attempts, mailbox outputs are excluded from Git: this field
    instead names unpromoted outputs retained at ``worktree_location`` and forces
    ``worktree_retained_required``. It is not a list of committed paths; use
    ``preserved_paths`` with ``evidence_commit`` to inspect the Git snapshot.
    """

    status: str
    task_id: str
    attempt_id: str
    selection_policy: str
    evidence_ref: str
    evidence_commit: str
    evidence_location: str
    worktree_location: str
    base_commit: str
    snapshot_created: bool
    preserved_paths: tuple[str, ...]
    preserved_path_count: int
    tracked_residue_paths: tuple[str, ...]
    tracked_residue_count: int
    untracked_residue_paths: tuple[str, ...]
    untracked_residue_count: int
    explicit_output_paths: tuple[str, ...]
    already_promoted_paths: tuple[str, ...]
    divergent_promoted_paths: tuple[str, ...]
    omitted_untracked_paths: tuple[str, ...]
    omitted_untracked_count: int
    omitted_untracked_bytes: int
    non_regular_paths: tuple[str, ...]
    non_regular_path_count: int
    out_of_scope_paths: tuple[str, ...]
    out_of_scope_path_count: int
    preserved_untracked_bytes: int
    untracked_file_limit: int
    untracked_file_bytes_limit: int
    untracked_total_bytes_limit: int
    worktree_retained_required: bool


class WorktreePool:
    """Provisions and releases one git worktree per concurrent task attempt."""

    def __init__(self, repo_root: Path, pool_root: Path, *, base_branch: str | None = None,
                 external_work_repo: bool = False) -> None:
        self._repo_root = _canonical_existing(Path(repo_root), "repo root")
        if external_work_repo and not base_branch:
            raise WorktreeIsolationError("work_repo requires a bound work_base_branch")
        self._pool_root = Path(pool_root)
        if not self._pool_root.is_absolute():
            raise WorktreeIsolationError(f"pool root must be absolute: {pool_root}")
        self._pool_root.mkdir(parents=True, exist_ok=True)
        self._base_branch = _resolve_base_branch(self._repo_root, base_branch)
        self._external_work_repo = external_work_repo
        self._handles: dict[tuple[str, str], WorktreeHandle] = {}
        # The common repository-local exclude is visible from every registered
        # linked worktree, including attempts that predate this pool instance.
        _ensure_worker_credential_exclusion(self._repo_root)

    def active(self) -> tuple[WorktreeHandle, ...]:
        return tuple(self._handles.values())

    def provision(
        self,
        task_id: str,
        attempt_id: str,
        *,
        high_assurance: bool = False,
        dedicated_volume_attested: bool = False,
    ) -> WorktreeHandle:
        _validate_task_attempt(task_id, attempt_id)
        key = (task_id, attempt_id)
        if key in self._handles:
            raise WorktreeIsolationError(
                f"task/attempt already has a provisioned worktree: {task_id} {attempt_id}"
            )
        if high_assurance and not dedicated_volume_attested:
            raise WorktreeIsolationError(
                "high-assurance worktrees require dedicated volume attestation"
            )
        branch = _branch_name(task_id, attempt_id)
        worktree_root = self._pool_root / attempt_id
        if worktree_root.exists():
            raise WorktreeIsolationError(f"worktree path already exists: {worktree_root}")

        self._reject_target_inside_shared_git(worktree_root)

        base_ref = (
            f"refs/heads/{self._base_branch}"
            if self._external_work_repo else self._base_branch
        )
        base_commit = _resolve_commit(self._repo_root, base_ref)
        # Reassert immediately before creation in case an operator intentionally
        # edited the repository-local excludes after this pool was constructed.
        _ensure_worker_credential_exclusion(self._repo_root)
        # A full checkout writes every tracked file. Tracked media pushed it past
        # 1.2 GB (2026-10-03), and the 10 s plumbing default then denied every
        # dispatch while git kept running and left a late worktree behind.
        completed = _run_git(
            ["worktree", "add", "-q", "-b", branch, str(worktree_root), base_commit],
            cwd=self._repo_root,
            timeout=_WORKTREE_ADD_TIMEOUT_SECONDS,
        )
        if completed.returncode != 0:
            raise WorktreeIsolationError(
                f"git worktree add failed for {task_id}: {completed.stderr.strip()}"
            )
        try:
            canonical_root = Path(os.path.realpath(worktree_root))
            worktree_write_scope_paths(canonical_root, self._repo_root)
        except WorktreeIsolationError as exc:
            rolled_back, detail = self._rollback_failed_provision(worktree_root, branch)
            if not rolled_back:
                raise WorktreeIsolationError(
                    f"worktree provisioning rejected AND rollback incomplete for {task_id}: "
                    f"{exc}; {detail}"
                ) from exc
            raise WorktreeIsolationError(
                f"worktree provisioning rejected and rolled back for {task_id}: {exc}"
            ) from exc
        handle = WorktreeHandle(
            task_id=task_id,
            attempt_id=attempt_id,
            branch=branch,
            worktree_root=canonical_root,
            repo_root=self._repo_root,
            base_commit=base_commit,
            base_branch=self._base_branch,
            external_work_repo=self._external_work_repo,
        )
        self._handles[key] = handle
        return handle

    def _reject_target_inside_shared_git(self, worktree_root: Path) -> None:
        """Validate/canonicalize the intended target against the common git dir
        BEFORE ``git worktree add`` runs, so the common failure mode (a pool
        rooted inside ``.git``) never mutates shared git state in the first
        place. ``worktree_root`` does not exist yet, so this canonicalizes via
        its existing parent rather than the not-yet-created path itself.
        """

        common = git_common_dir(self._repo_root)
        resolved_parent = Path(os.path.realpath(worktree_root.parent))
        candidate = resolved_parent / worktree_root.name
        if candidate == common or common in candidate.parents:
            raise WorktreeIsolationError(
                f"worktree target is the shared git directory or inside it: {candidate}"
            )
        try:
            if os.path.commonpath((str(candidate), str(common))) == str(common):
                raise WorktreeIsolationError(
                    f"worktree target is inside the shared git directory: {candidate}"
                )
        except ValueError:
            pass  # different drives is not a concept on POSIX; unreachable here.

    def _rollback_failed_provision(self, worktree_root: Path, branch: str) -> tuple[bool, str]:
        """Exact rollback for a post-add failure: remove the worktree AND its
        branch so no forbidden shared-git state survives a rejected
        provisioning attempt. Reports success/failure rather than swallowing
        a rollback failure, since that would itself be exactly the kind of
        silent fail-open this fix exists to close.
        """

        remove_completed = _run_git(
            ["worktree", "remove", "--force", str(worktree_root)], cwd=self._repo_root
        )
        branch_completed = _run_git(["branch", "-D", branch], cwd=self._repo_root)
        ok = remove_completed.returncode == 0 and branch_completed.returncode == 0
        detail = (
            f"worktree_remove_rc={remove_completed.returncode} "
            f"branch_delete_rc={branch_completed.returncode} "
            f"worktree_remove_stderr={remove_completed.stderr.strip()!r} "
            f"branch_delete_stderr={branch_completed.stderr.strip()!r}"
        )
        return ok, detail

    def release(self, handle: WorktreeHandle, *, force: bool = False) -> None:
        key = (handle.task_id, handle.attempt_id)
        if key not in self._handles:
            raise WorktreeIsolationError(
                f"no active worktree for {handle.task_id} {handle.attempt_id}"
            )
        stored = self._handles[key]
        if stored != handle:
            raise WorktreeIsolationError(
                f"handle does not match the stored worktree for {handle.task_id} "
                f"{handle.attempt_id}: forged, stale, or cross-pool handle rejected "
                "before any mutation"
            )
        release_contract = _RELEASE_EVIDENCE_CONTRACTS.get(key)
        if release_contract is not None:
            write_scope, bridge_outputs = release_contract
            evidence = _preserve_attempt_evidence(
                stored,
                write_scope,
                exclude_paths=bridge_outputs,
                include_ignored_write_scope=True,
            )
            if evidence.snapshot_created or evidence.worktree_retained_required:
                # The private branch now holds every bounded regular file found
                # by the pre-release sweep. Retain this worktree for the
                # terminal receipt funnel to publish the evidence location;
                # retrying release later is safe because preservation is
                # idempotent and the unmerged branch remains recoverable.
                raise WorktreeIsolationError(
                    "pre-release evidence sweep retained worker output: "
                    f"snapshot_created={evidence.snapshot_created} "
                    f"untracked={evidence.untracked_residue_count} "
                    f"partial={evidence.worktree_retained_required}"
                )
        args = ["worktree", "remove"]
        if force:
            args.append("--force")
        args.append(str(stored.worktree_root))
        completed = _run_git(args, cwd=self._repo_root)
        if completed.returncode != 0:
            raise WorktreeIsolationError(
                f"git worktree remove failed for {handle.task_id}: {completed.stderr.strip()}"
            )
        self._delete_merged_board_branch(stored)
        del self._handles[key]
        _RELEASE_EVIDENCE_CONTRACTS.pop(key, None)

    def _delete_merged_board_branch(self, stored: WorktreeHandle) -> None:
        """Drop the board-owned branch once its work is merged. Best-effort.

        Releasing a worktree left its branch behind forever, so one ref
        accumulated per dispatch: 162 of them over about two weeks, found only
        because the operator asked why there were so many. This is the seam that
        created the residue, so it is the seam that clears it -- not a nightly
        janitor, which a fresh clone may never run.

        Two safety properties, both deliberate:
        * Squad cleanup uses `git branch -d` (never `-D`). External cleanup
          checks ancestry against the task branch or bound base and atomically
          deletes only the checked OID. Unmerged recovery evidence MUST survive.
        * Only the exact `worktree/<task>/<attempt>` ref this pool created is
          ever passed, so no user branch is reachable from here.

        A failure to delete is not a failure to release: the worktree is already
        gone and the ref is inert. Leaving a ref behind is the harmless outcome.
        """
        branch = stored.branch
        if not branch.startswith("worktree/"):
            return
        if stored.external_work_repo:
            # External work lands on board/<task>, never the checked-out base.
            # Pin the attempt OID before checking ancestry, then compare-and-delete
            # only that OID. Preserve unmerged recovery evidence and raced updates.
            ref = f"refs/heads/{branch}"
            resolved = _run_git(["rev-parse", "--verify", ref], cwd=self._repo_root)
            old_oid = resolved.stdout.strip()
            if resolved.returncode != 0 or not _OBJECT_ID_RE.fullmatch(old_oid):
                return
            for target in (f"board/{stored.task_id}", stored.base_branch):
                merged = _run_git(
                    ["merge-base", "--is-ancestor", old_oid, f"refs/heads/{target}"],
                    cwd=self._repo_root,
                )
                if merged.returncode == 0:
                    _run_git(["update-ref", "--no-deref", "-d", ref, old_oid], cwd=self._repo_root)
                    return
            return
        _run_git(["branch", "-d", branch], cwd=self._repo_root)


def _resolve_commit(repo_root: Path, value: str) -> str:
    completed = _run_git(
        ["rev-parse", "--verify", f"{value}^{{commit}}"],
        cwd=repo_root,
    )
    candidate = completed.stdout.strip()
    if completed.returncode != 0 or not _OBJECT_ID_RE.fullmatch(candidate):
        raise WorktreeIsolationError(
            f"cannot resolve commit {value!r}: {completed.stderr.strip()}"
        )
    return candidate


def _resolve_base_branch(repo_root: Path, explicit: str | None = None) -> str:
    """Name the integration base branch, or refuse -- never guess.

    A hardcoded `"v2"` default is how this stayed invisible. `send-task.sh` and
    `board-supervisor.sh` both derive SQUAD_BASE_BRANCH from the checkout and
    refuse rather than guess, but the cancel/reap path reaches preservation
    without either of them, so on any checkout not literally named `v2` the
    default resolved nothing and the operator was told
    `cannot resolve commit 'refs/heads/v2'` -- a true statement about a branch
    nobody had asked for, which reads as a git problem rather than as the
    missing derivation it actually is.

    Precedence: the trusted caller argument, then the exported environment the
    two shell entrypoints already derive, then the checkout itself. Refusing on
    a detached HEAD is deliberate: `git branch --show-current` has already given
    its authoritative answer, there is no second signal to check it against, and
    a guess here silently snapshots work against somebody else's ref.
    """

    for candidate in (explicit, os.environ.get("SQUAD_BASE_BRANCH")):
        if isinstance(candidate, str) and candidate.strip():
            return candidate.strip()
    derived = _run_git(["branch", "--show-current"], cwd=repo_root)
    # Prints empty and exits 0 on a detached HEAD; a non-repo exits nonzero.
    name = derived.stdout.strip() if derived.returncode == 0 else ""
    if not name:
        raise WorktreeIsolationError(
            "cannot resolve a base branch: SQUAD_BASE_BRANCH is unset and the "
            f"checkout at {repo_root} names no current branch (detached HEAD or "
            "non-repo); refusing to guess"
        )
    return name


def dispatch_work_repository(authority: Mapping[str, object]) -> tuple[Path, str, bool]:
    """Resolve the controller-bound work root/base without consulting worker state.

    Only legacy squad dispatches use SQUAD_BASE_BRANCH. The optional external
    pair is all-or-nothing and must already be authenticated by the caller.
    """
    keys = {"work_repo_root", "work_base_branch"}
    if not keys.intersection(authority):
        root = _canonical_existing(Path(str(authority["repo_root"])), "repo root")
        return root, _resolve_base_branch(root), False
    if not keys.issubset(authority):
        raise WorktreeIsolationError("work_repo requires work_repo_root and work_base_branch together")
    root_value, branch = authority["work_repo_root"], authority["work_base_branch"]
    if not isinstance(root_value, str) or not isinstance(branch, str) or not branch.strip():
        raise WorktreeIsolationError("work_repo root/base binding is invalid")
    root = _canonical_existing(Path(root_value), "work_repo root")
    config = Path(str(authority["repo_root"])).resolve(strict=True)
    if root == config or config in root.parents:
        raise WorktreeIsolationError("work_repo must not be inside the squad root")
    top = _run_git(["rev-parse", "--show-toplevel"], cwd=root)
    git_dir = _run_git(["rev-parse", "--absolute-git-dir"], cwd=root)
    if (top.returncode or Path(top.stdout.strip()).resolve() != root
            or git_dir.returncode or Path(git_dir.stdout.strip()).resolve() != git_common_dir(root)):
        raise WorktreeIsolationError("work_repo must be a Git MAIN checkout")
    valid = _run_git(["check-ref-format", f"refs/heads/{branch}"], cwd=root)
    if valid.returncode:
        raise WorktreeIsolationError("work_repo work_base_branch is invalid")
    _resolve_commit(root, f"refs/heads/{branch}")
    return root, branch, True


# Scopes are PREFIX paths, matched by `_is_contained` on path components. They
# are not globs and never have been, so a trailing `/**` becomes a literal path
# component that matches nothing: `scripts/python/tests/**` does not contain
# `scripts/python/tests/test_foo.py`, while the bare `scripts/python/tests`
# does. Left unchecked that reads as a granted scope and behaves as an empty
# one, which is the worst possible direction for a permission to fail --
# measured 2026-08-31, when a packet declaring `scripts/python/tests/**` had all
# seven of its correct edits flagged out-of-scope, and again on a 2026-07-13
# packet carrying `_state/scratch/**` and `daemon/tests/**`.
#
# No tracked path in this repository contains a glob metacharacter (verified
# 2026-08-31: `git ls-files | grep -cE '[][*?]'` is 0), so refusing them costs
# nothing real and converts a silent mismatch into a loud one at declaration.
_GLOB_METACHARACTERS: frozenset[str] = frozenset("*?[]")


def _normalized_relative(value: str, *, label: str) -> PurePosixPath:
    if not isinstance(value, str) or not value or "\x00" in value:
        raise WorktreeIsolationError(f"{label} is empty or invalid")
    if any(character in _GLOB_METACHARACTERS for character in value):
        raise WorktreeIsolationError(
            f"{label} looks like a glob, but scopes are prefix paths and are "
            f"never glob-expanded: {value!r}. A trailing '/**' matches nothing "
            f"at all rather than everything beneath it. Name the directory "
            f"itself (for example 'scripts/python/tests') to cover its whole "
            f"subtree, or list the exact files."
        )
    candidate = PurePosixPath(value)
    if (
        candidate.is_absolute()
        or candidate == PurePosixPath(".")
        or ".." in candidate.parts
        or any(part in {"", "."} for part in candidate.parts)
    ):
        raise WorktreeIsolationError(f"{label} is not a safe repository path: {value!r}")
    return candidate


def _is_contained(path: PurePosixPath, scopes: Sequence[PurePosixPath]) -> bool:
    return any(scope == path or scope in path.parents for scope in scopes)


# The squad's own launch files (written by the supervisor into every attempt
# worktree) and the worker's sandboxed HOME (interpreter caches). They are never
# a worker's output, so they must not count as out-of-scope strays: counting
# them kept the worktree of 87% of unfinished jobs and filled the capped,
# sorted sample of stray names with the harness's own files. Only these exact
# root-level names and the root-level home/ folder; the same name anywhere else
# is still counted, and so is home/ in a project that tracks a folder of that name.
_HARNESS_OWN_NAMES: frozenset[str] = frozenset({
    ".trusted-launch-request.json",
    ".trusted-launch-response.json",
    ".trusted-task-overlay.md",
    "allowed.txt",
})
_HARNESS_OWN_HOME = "home"


def _is_harness_own(path: PurePosixPath, *, project_home: bool) -> bool:
    parts = path.parts
    return bool(parts) and (
        (len(parts) == 1 and parts[0] in _HARNESS_OWN_NAMES)
        or (len(parts) > 1 and parts[0] == _HARNESS_OWN_HOME and not project_home)
    )


# Configuration-Based Sandbox Escape (CBSE) surfaces — corpus C section 1.A and
# corpus A technique #7. A sandboxed/poisoned worker cannot break the host
# isolation directly, so it plants a file the *unsandboxed* host, IDE, or CI
# runner later auto-executes or auto-loads. Directory segments here are ones an
# auto-activation step keys on; basenames are files a host tool runs on open,
# activate, install, or import. The `.git`/`.githooks` components are a
# structural escape (git itself would execute them) and are refused regardless
# of scope; the rest are refused only when they fall OUTSIDE the operator's
# declared write_scope, because an in-scope edit was explicitly authorized by
# the dispatching packet.
_CBSE_STRUCTURAL_SEGMENTS: frozenset[str] = frozenset({".git", ".githooks"})
_CBSE_AUTOLOAD_SEGMENTS: frozenset[str] = frozenset(
    {".venv", "venv", ".vscode", ".idea", ".claude", ".cursor", ".config"}
)
_CBSE_AUTOLOAD_BASENAMES: frozenset[str] = frozenset(
    {
        "site.py",
        "sitecustomize.py",
        "usercustomize.py",
        "package.json",
        "pyproject.toml",
        "setup.py",
        "setup.cfg",
        ".envrc",
        ".pth",
    }
)


def _cbse_classification(path: PurePosixPath) -> str | None:
    """Return a CBSE reason if ``path`` names an auto-exec/config surface.

    ``.git``/``.githooks`` components and any ``.pth`` file are structural and
    always flagged; the ``.claude`` segment specifically catches command hooks
    (``.claude/commands``). Callers decide whether an auto-load surface inside
    the declared write_scope is tolerated.
    """

    parts = path.parts
    for part in parts:
        if part in _CBSE_STRUCTURAL_SEGMENTS:
            return f"embedded git directory/hook path: {path.as_posix()}"
    name = path.name
    if name in _CBSE_AUTOLOAD_BASENAMES or name.endswith(".pth"):
        return f"auto-loaded config/manifest file: {path.as_posix()}"
    for part in parts[:-1]:
        if part in _CBSE_AUTOLOAD_SEGMENTS:
            return f"auto-activated config directory: {path.as_posix()}"
    return None


def _regenerable_link(root: Path, path: PurePosixPath) -> bool:
    return (path.name in REGENERABLE_NAMES
            and not any(part in _CBSE_STRUCTURAL_SEGMENTS for part in path.parts)
            and (root / path).is_symlink())


def scan_cbse_artifacts(
    worktree_root: Path,
    worker_paths: Sequence[PurePosixPath],
    scopes: Sequence[PurePosixPath],
    excluded: Sequence[PurePosixPath],
    *,
    uncommitted: frozenset[PurePosixPath] = frozenset(),
) -> None:
    """Refuse worker-planted CBSE auto-exec/config artifacts before integration.

    ``worker_paths`` is the union of every committed and uncommitted worker
    change. Two classes are refused fail-closed:

    * **Structural escapes** — a symlink (a trusted worker can create one after
      the launch-time no-follow audit), or an embedded ``.git``/``.githooks``
      path — regardless of scope. Uncommitted regenerable links are left
      behind in the worktree and never staged. History is audited separately.
    * **Auto-load surfaces** — venv/IDE/host config files an unsandboxed host
      would execute or import — only when they fall outside the declared
      write_scope. An in-scope surface was authorized by the packet; an
      out-of-scope one is exactly the CBSE plant this guard exists to stop, so
      it is blocked instead of being silently retained in the worktree.
    """

    root = _canonical_existing(Path(worktree_root), "worktree root")
    violations: list[str] = []
    for path in sorted(set(worker_paths), key=lambda item: item.as_posix()):
        if _is_contained(path, excluded):
            continue
        on_disk = root / path
        try:
            state = os.lstat(on_disk)
        except OSError:
            state = None
        if state is not None and stat.S_ISLNK(state.st_mode):
            if path in uncommitted and _regenerable_link(root, path):
                continue
            violations.append(f"symlink in worker output: {path.as_posix()}")
            continue
        reason = _cbse_classification(path)
        if reason is None:
            continue
        structural = any(part in _CBSE_STRUCTURAL_SEGMENTS for part in path.parts)
        if structural or not _is_contained(path, scopes):
            violations.append(reason)
    if violations:
        raise WorktreeIsolationError(
            "worker planted configuration-based sandbox-escape (CBSE) artifacts "
            "outside the authorized scope: " + "; ".join(sorted(set(violations)))
        )


# Operator-authorized worker deletion (B-enumerated hybrid). The board's
# default remains a categorical refusal of every worker-committed `D`. The one
# authorized path is keyed on an EXACT file list the dispatcher pins into the
# verification contract, so it is covered by `verification_contract_sha256` and
# is exactly as unforgeable as `write_scope`: a worker editing its worktree copy
# of the packet changes nothing, because the controller reads the authorization
# from its own side and passes it in.
#
# `write_scope` is deliberately NOT deletion authority. A directory-form scope
# ("src/legacy/") authorizes ordinary mutation of everything beneath it; reading
# that as deletion authority would convert "may delete the approved files" into
# "may delete anything under the directory". The frozen list is the capability;
# the scope is only an upper bound on it.
_PATHSPEC_PATTERN_CHARACTERS = frozenset("*?[]\\")
# Regular file and executable file. A committed `120000` (symlink) or `160000`
# (gitlink/submodule) is never integrable worker output.
_INTEGRABLE_BLOB_MODES: frozenset[str] = frozenset({"100644", "100755"})


# A directory authorization expands to the tracked files beneath it at the
# immutable base. The cap keeps one mistyped entry ("src/") from authorizing the
# whole tree unnoticed; the 2026-11-08 tidy-up that exposed the gap removed 2,480
# archived files in one lane, so the ceiling is well above any legitimate sweep.
_MAX_EXPANDED_DELETE_FILES = 20000


def _authorized_delete_path(value: str) -> tuple[PurePosixPath, bool]:
    """Normalize one authorization entry; return ``(path, is_directory)``.

    A file is a canonical literal path. A directory is the same path with
    exactly one trailing slash, so it can only be named on purpose. A bare name
    that happens to resolve to a tree is still refused later, against the base.
    """

    is_directory = value.endswith("/") and not value.endswith("//")
    path = _normalized_relative(value[:-1] if is_directory else value,
                                label="authorized delete path")
    expected = path.as_posix() + ("/" if is_directory else "")
    if value != expected:
        raise WorktreeIsolationError(
            "authorized delete path is not in canonical repo-relative form "
            f"(a redundant segment or extra slash): {value!r}"
        )
    if value.startswith(":") or any(
        character in _PATHSPEC_PATTERN_CHARACTERS for character in value
    ):
        raise WorktreeIsolationError(
            "authorized delete path must be a literal path, not a pattern or "
            f"pathspec magic: {value!r}"
        )
    return path, is_directory


def _expand_authorized_directory(
    repo_root: Path,
    base_commit: str,
    directory: PurePosixPath,
    excluded: Sequence[PurePosixPath],
) -> list[PurePosixPath]:
    """List the tracked regular files under ``directory`` at the base commit.

    Only the shrinking direction is silent: bridge-owned outputs, structural
    git/hook paths and non-regular entries (symlink, gitlink) are left out of
    the authorization, so the worker's delete of one of them is refused by the
    ordinary unauthorized-delete gate with the path named.
    """

    listed = _run_git(
        ["ls-tree", "-r", "-z", "--full-tree", base_commit, "--",
         f":(literal){directory.as_posix()}/"],
        cwd=repo_root,
    )
    if listed.returncode != 0:
        raise WorktreeIsolationError(
            f"cannot list authorized delete directory {directory.as_posix()}/: "
            f"{listed.stderr.strip()}"
        )
    files: list[PurePosixPath] = []
    for record in listed.stdout.split("\x00"):
        if not record or "\t" not in record:
            continue
        meta, _, raw_path = record.partition("\t")
        fields = meta.split()
        if len(fields) < 2 or fields[0] not in _INTEGRABLE_BLOB_MODES:
            continue
        child = PurePosixPath(raw_path)
        if _is_contained(child, excluded):
            continue
        if any(part in _CBSE_STRUCTURAL_SEGMENTS for part in child.parts):
            continue
        files.append(child)
        if len(files) > _MAX_EXPANDED_DELETE_FILES:
            raise WorktreeIsolationError(
                f"authorized delete directory {directory.as_posix()}/ covers more "
                f"than {_MAX_EXPANDED_DELETE_FILES} tracked files; name a narrower "
                "directory or split the deletion"
            )
    return files


def freeze_delete_authorization(
    repo_root: Path,
    base_commit: str,
    authorized_delete_paths: Sequence[str],
    scopes: Sequence[PurePosixPath],
    excluded: Sequence[PurePosixPath],
) -> tuple[PurePosixPath, ...]:
    """Resolve the controller's deletion capability against the immutable base.

    Enforces ``authorized_delete_paths ⊆ write_scope``,
    ``authorized_delete_paths ∩ exclude_paths = ∅``, and precision against the
    bound base tree. A slash-less entry must be a file: one that resolves to a
    tree (a directory named by mistake) or to nothing at all is refused rather
    than silently authorizing whatever happens to sit at that path later. An
    entry with a trailing slash is an explicit directory: it must resolve to a
    tree at the base and is frozen as the exact tracked files beneath it, so the
    result is still a list of files, never a prefix. Bridge outputs (the return
    artifact and the response envelope) can never be authorized deletion
    targets, and neither can a structural CBSE path.
    """

    frozen: list[PurePosixPath] = []
    for value in authorized_delete_paths:
        path, is_directory = _authorized_delete_path(value)
        text = path.as_posix()
        if not _is_contained(path, scopes):
            raise WorktreeIsolationError(
                f"authorized delete path is outside the declared write scope: {text}"
            )
        if _is_contained(path, excluded):
            raise WorktreeIsolationError(
                "authorized delete path is a bridge-owned output and can never be "
                f"an authorized deletion target: {text}"
            )
        if any(part in _CBSE_STRUCTURAL_SEGMENTS for part in path.parts):
            raise WorktreeIsolationError(
                f"authorized delete path is a structural git/hook path: {text}"
            )
        object_type = _run_git(
            ["cat-file", "-t", f"{base_commit}:{text}"],
            cwd=repo_root,
        )
        resolved_type = object_type.stdout.strip()
        if object_type.returncode != 0 or not resolved_type:
            raise WorktreeIsolationError(
                "authorized delete path is not tracked at the worktree base "
                f"commit: {text}"
            )
        if is_directory:
            if resolved_type != "tree":
                raise WorktreeIsolationError(
                    "authorized delete directory entry must resolve to a tree; "
                    f"it resolves to a {resolved_type} at the worktree base: {text}/"
                )
            children = _expand_authorized_directory(
                repo_root, base_commit, path, excluded)
            if not children:
                raise WorktreeIsolationError(
                    "authorized delete directory has no deletable tracked files "
                    f"at the worktree base: {text}/"
                )
            frozen.extend(children)
            continue
        if resolved_type != "blob":
            raise WorktreeIsolationError(
                "authorized delete path must name a file (add a trailing slash to "
                f"authorize a whole directory); it resolves to a {resolved_type} "
                f"at the worktree base: {text}"
            )
        frozen.append(path)
    # Distinct entries may overlap (a file inside an authorized directory); the
    # frozen set is what matters, so overlap collapses and only a repeated
    # literal entry is an error.
    if len(set(authorized_delete_paths)) != len(tuple(authorized_delete_paths)):
        raise WorktreeIsolationError("authorized delete paths contain duplicate entries")
    return tuple(sorted(set(frozen), key=lambda item: item.as_posix()))


def _unauthorized_delete_error(
    unauthorized: Sequence[str],
    authorized: Sequence[PurePosixPath],
) -> WorktreeIsolationError:
    """Build the refusal so salvage is one glance, not an investigation.

    Naming ONLY the offending paths (the pre-authorization behavior) left an
    operator unable to tell "this delete was never approved" from "the approval
    list has a typo", so the authorized set is stated alongside the refusal.
    """

    authorized_text = (
        ", ".join(path.as_posix() for path in authorized) if authorized else "(none)"
    )
    return WorktreeIsolationError(
        "worker commit deletes are not authorized for board integration: "
        + ", ".join(unauthorized)
        + "; authorized deletions for this task: "
        + authorized_text
    )


def _reject_non_regular_committed_modes(
    repo_root: Path,
    commit: str,
    paths: Sequence[PurePosixPath],
    *,
    require_present: bool = False,
) -> None:
    """Refuse a committed symlink or gitlink, from committed state alone.

    ``scan_cbse_artifacts`` catches a symlink by ``lstat``-ing the worktree, so
    it only sees what is on disk at integration time. A worker that COMMITS a
    file->symlink typechange and then restores a regular file in its working
    tree defeats that check, and a typechange is recorded as ``T`` rather than
    ``D``, so it never reached the deletion gate either. Reading the mode out of
    the committed tree closes both: it is the tree that gets integrated, not the
    worktree.

    ``commit`` is one point in the audited history, never "the" worker state:
    integration ships a HISTORY, so every tree along it is delivered output.
    See :func:`_audited_worker_changes`, which applies this at every commit it
    walks.
    """

    if not paths:
        return
    listed = _run_git(
        [
            "ls-tree",
            "-r",
            "-z",
            "--full-tree",
            commit,
            "--",
            *(f":(literal){path.as_posix()}" for path in paths),
        ],
        cwd=repo_root,
    )
    if listed.returncode != 0:
        raise WorktreeIsolationError(
            f"cannot inspect committed worker file modes: {listed.stderr.strip()}"
        )
    violations: list[str] = []
    seen: set[str] = set()
    for record in listed.stdout.split("\x00"):
        if not record or "\t" not in record:
            continue
        meta, _, raw_path = record.partition("\t")
        fields = meta.split()
        if len(fields) < 2:
            raise WorktreeIsolationError("git ls-tree returned malformed output")
        mode = fields[0]
        seen.add(raw_path)
        if mode not in _INTEGRABLE_BLOB_MODES:
            violations.append(f"{raw_path} (mode {mode})")
    if require_present:
        # Fail CLOSED. A path this commit changed to anything but `D` exists in
        # this commit's tree, so a missing `ls-tree` record means the lookup
        # itself failed -- a pathspec that did not match the way it was meant
        # to, say -- and an unmatched path silently passes a gate whose whole
        # job is to inspect it. Only the per-commit caller can assert this: the
        # head-tree pass is handed the UNION of non-`D` paths across the
        # history, where an authorized delete legitimately leaves no record.
        unresolved = tuple(
            sorted(path.as_posix() for path in paths if path.as_posix() not in seen)
        )
        if unresolved:
            raise WorktreeIsolationError(
                "cannot inspect committed worker file modes; these changed paths "
                "have no tree entry at the commit that changed them: "
                + ", ".join(unresolved)
            )
    if violations:
        raise WorktreeIsolationError(
            "worker committed a non-regular file (symlink, submodule, or other "
            "typechange), which is never integrable board output: "
            + ", ".join(sorted(violations))
        )


def _changed_records(
    repo_root: Path,
    base: str,
    head: str,
) -> tuple[tuple[str, PurePosixPath], ...]:
    completed = _run_git(
        ["diff", "--name-status", "-z", "--no-renames", base, head],
        cwd=repo_root,
    )
    if completed.returncode != 0:
        raise WorktreeIsolationError(
            f"cannot enumerate worker changes: {completed.stderr.strip()}"
        )
    fields = [item for item in completed.stdout.split("\x00") if item]
    if len(fields) % 2:
        raise WorktreeIsolationError("git diff returned malformed name-status output")
    records: list[tuple[str, PurePosixPath]] = []
    for offset in range(0, len(fields), 2):
        status = fields[offset]
        if not re.fullmatch(r"[A-Z]", status):
            raise WorktreeIsolationError(
                f"worker change has unsupported status: {status!r}"
            )
        records.append(
            (
                status,
                _normalized_relative(
                    fields[offset + 1],
                    label="worker changed path",
                ),
            )
        )
    return tuple(records)


def _audited_worker_changes(
    repo_root: Path,
    base: str,
    head: str,
) -> tuple[tuple[str, PurePosixPath], ...]:
    """Walk the worker's linear history, auditing every commit it will ship.

    The mode gate lives HERE, inside the walk, rather than at the call site on
    ``head``. Auditing only the head tree was a reproduced bypass: a worker
    committed a ``120000``/``160000`` entry for a base-tracked path and restored
    a regular blob in a later commit, leaving a clean worktree AND a clean head
    tree while the unsafe commit still entered the target's ancestry -- the
    fast-forward route makes the worker commits the target history verbatim, and
    the merge route keeps ``worker_head`` as a parent. Deleting the path at head
    laundered it the same way, with nothing left for a head ``ls-tree`` to see.

    Coupling the gate to the walk is the point: a caller cannot enumerate this
    history without every one of its trees being mode-audited, so the two can
    never drift apart again. Both integration routes consume this function, so
    the refusal is symmetric by construction.
    """

    listed = _run_git(
        ["rev-list", "--reverse", "--topo-order", f"{base}..{head}"],
        cwd=repo_root,
    )
    if listed.returncode != 0:
        raise WorktreeIsolationError(
            f"cannot enumerate worker commits: {listed.stderr.strip()}"
        )
    commits = tuple(item for item in listed.stdout.splitlines() if item)
    previous = base
    records: list[tuple[str, PurePosixPath]] = []
    for commit in commits:
        if not _OBJECT_ID_RE.fullmatch(commit):
            raise WorktreeIsolationError("worker history contains an invalid commit id")
        parent_result = _run_git(
            ["show", "-s", "--format=%P", commit],
            cwd=repo_root,
        )
        parents = parent_result.stdout.split()
        if parent_result.returncode != 0 or parents != [previous]:
            raise WorktreeIsolationError(
                "worker history must be linear from its bound base; merge or "
                "unrelated-parent commits are not integrable"
            )
        commit_records = _changed_records(repo_root, previous, commit)
        _reject_non_regular_committed_modes(
            repo_root,
            commit,
            tuple(
                sorted(
                    {path for status, path in commit_records if status != "D"},
                    key=lambda item: item.as_posix(),
                )
            ),
            require_present=True,
        )
        records.extend(commit_records)
        previous = commit
    if previous != head:
        raise WorktreeIsolationError("worker history does not terminate at worker HEAD")
    return tuple(records)


def _uncommitted_records(
    worktree_root: Path,
) -> tuple[tuple[str, PurePosixPath], ...]:
    """Worker residue as ``(XY, path)``, keeping git's two-column status code.

    ``X`` is HEAD-vs-index, ``Y`` is index-vs-worktree. Callers that only need
    the paths use :func:`_uncommitted_paths`; staging needs ``Y`` to tell an
    already-staged change from one that still has to be picked up.
    """

    completed = _run_git(
        ["status", "--porcelain=v1", "-z", "--untracked-files=all"],
        cwd=worktree_root,
    )
    if completed.returncode != 0:
        raise WorktreeIsolationError(
            f"cannot enumerate worker residue: {completed.stderr.strip()}"
        )
    fields = [item for item in completed.stdout.split("\x00") if item]
    records: list[tuple[str, PurePosixPath]] = []
    offset = 0
    while offset < len(fields):
        record = fields[offset]
        if len(record) < 4 or record[2] != " ":
            raise WorktreeIsolationError("git status returned malformed porcelain output")
        code = record[:2]
        records.append(
            (code, _normalized_relative(record[3:], label="uncommitted worker path"))
        )
        if code in {"R ", "C ", " R", " C"}:
            offset += 1
            if offset >= len(fields):
                raise WorktreeIsolationError(
                    "git status returned an incomplete rename record"
                )
            records.append(
                (
                    code,
                    _normalized_relative(
                        fields[offset], label="uncommitted worker path"
                    ),
                )
            )
        offset += 1
    return tuple(records)


def _uncommitted_paths(worktree_root: Path) -> tuple[PurePosixPath, ...]:
    return tuple(path for _code, path in _uncommitted_records(worktree_root))


def _evidence_path_sample(paths: Sequence[str]) -> tuple[str, ...]:
    sampled = sorted(set(paths))[:_EVIDENCE_PATH_SAMPLE_LIMIT]
    return tuple(
        path
        if len(path) <= _EVIDENCE_PATH_DISPLAY_LIMIT
        else path[: _EVIDENCE_PATH_DISPLAY_LIMIT - 3] + "..."
        for path in sampled
    )


def _same_regular_file(left: Path, right: Path) -> bool:
    """Compare bounded explicit outputs without following either pathname."""

    descriptors: list[int] = []
    try:
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
        descriptors.append(os.open(left, flags))
        descriptors.append(os.open(right, flags))
        states = [os.fstat(descriptor) for descriptor in descriptors]
        if (
            any(not stat.S_ISREG(state.st_mode) for state in states)
            or states[0].st_size != states[1].st_size
        ):
            return False
        while True:
            chunks = [os.read(descriptor, 1024 * 1024) for descriptor in descriptors]
            if chunks[0] != chunks[1]:
                return False
            if not chunks[0]:
                return True
    except OSError:
        return False
    finally:
        for descriptor in descriptors:
            try:
                os.close(descriptor)
            except OSError:
                pass


def _preserve_attempt_evidence(
    handle: WorktreeHandle,
    write_scope: Sequence[str],
    *,
    explicit_output_paths: Sequence[str] = (),
    exclude_paths: Sequence[str] = (),
    include_ignored_write_scope: bool = False,
    maximum_untracked_files: int = EVIDENCE_MAX_UNTRACKED_FILES,
    maximum_untracked_file_bytes: int = EVIDENCE_MAX_UNTRACKED_FILE_BYTES,
    maximum_untracked_total_bytes: int = EVIDENCE_MAX_UNTRACKED_TOTAL_BYTES,
) -> AttemptEvidenceReceipt:
    """Snapshot intentional terminal residue on the private attempt branch.

    This deliberately PRESERVES instead of PROMOTING. It never writes the target
    branch or a canonical return-artifact destination. The private attempt ref is
    already keyed by task and attempt, survives worktree reclamation, and stores
    exact bytes/modes more faithfully than a copied patch bundle. A Git commit is
    also idempotent: a repeated terminalisation with no new residue merely names
    the same ref and commit in the receipt.

    Selection is authority based. Every tracked change inside ``write_scope`` is
    evidence. Untracked files must additionally be visible to normal ``git
    status`` (therefore project ignore rules normally discard build/cache
    residue), be a regular file, and fit all three explicit bounds. The release
    seam may additionally enumerate ignored files only inside authenticated
    write scope, excluding bridge-owned outputs. The exact return artifact
    and response envelope are privileged explicit outputs: they may be captured
    even when ignored, but remain subject to the same regular-file/byte bounds.
    Anything outside the scope or over a bound stays in the retained worktree and
    is counted in the receipt; it is never silently swept into the snapshot.
    """

    _validate_task_attempt(handle.task_id, handle.attempt_id)
    if (
        isinstance(maximum_untracked_files, bool)
        or not isinstance(maximum_untracked_files, int)
        or maximum_untracked_files < 1
        or isinstance(maximum_untracked_file_bytes, bool)
        or not isinstance(maximum_untracked_file_bytes, int)
        or maximum_untracked_file_bytes < 1
        or isinstance(maximum_untracked_total_bytes, bool)
        or not isinstance(maximum_untracked_total_bytes, int)
        or maximum_untracked_total_bytes < 1
    ):
        raise WorktreeIsolationError("terminal evidence size bounds are invalid")

    repo_root = _canonical_existing(handle.repo_root, "repo root")
    worktree_root = worktree_write_scope_paths(handle.worktree_root, repo_root)[0]
    scopes = tuple(
        _normalized_relative(item, label="evidence write scope")
        for item in write_scope
    )
    excluded = tuple(
        _normalized_relative(item, label="excluded evidence path")
        for item in exclude_paths
    )
    explicit = tuple(
        _normalized_relative(item, label="explicit evidence output")
        for item in explicit_output_paths
        if item
    )
    if len(set(explicit)) != len(explicit):
        raise WorktreeIsolationError("explicit evidence outputs contain duplicates")
    if any(any(part in _CBSE_STRUCTURAL_SEGMENTS for part in path.parts) for path in explicit):
        raise WorktreeIsolationError("explicit evidence output is a structural git/hook path")

    current_worker_branch = _run_git(
        ["symbolic-ref", "--quiet", "--short", "HEAD"],
        cwd=worktree_root,
    )
    if (
        current_worker_branch.returncode != 0
        or current_worker_branch.stdout.strip() != handle.branch
    ):
        raise WorktreeIsolationError("terminal evidence worktree branch identity changed")
    if not handle.base_commit or _resolve_commit(repo_root, handle.base_commit) != handle.base_commit:
        raise WorktreeIsolationError("terminal evidence handle has no valid base commit")

    records = _uncommitted_records(worktree_root)
    record_by_path: dict[PurePosixPath, str] = {}
    for code, path in records:
        record_by_path[path] = code
    explicit_set = set(explicit)

    already_promoted: set[str] = set()
    divergent_promoted: set[str] = set()
    for path in explicit:
        worker_path = worktree_root / path
        canonical_path = repo_root / path
        if not os.path.lexists(worker_path):
            continue
        if os.path.lexists(canonical_path):
            if _same_regular_file(worker_path, canonical_path):
                already_promoted.add(path.as_posix())
            else:
                # The canonical destination wins. Preserve the differing worker
                # bytes only on this private branch and surface the conflict.
                divergent_promoted.add(path.as_posix())

    tracked_candidates: list[tuple[str, PurePosixPath]] = []
    untracked_candidates: dict[PurePosixPath, tuple[str, bool]] = {}
    out_of_scope: set[str] = set()
    # If git cannot answer, count home/ as the project's own: keeping a worktree
    # too long is cheaper than losing a file.
    tracked_home = _run_git(
        ["ls-tree", "--name-only", handle.base_commit, "--", _HARNESS_OWN_HOME], cwd=repo_root)
    project_home = tracked_home.returncode != 0 or bool(tracked_home.stdout.strip())
    for code, path in records:
        if _is_contained(path, excluded) and path not in explicit_set:
            continue
        selected = _is_contained(path, scopes) or path in explicit_set
        if not selected:
            if not _is_harness_own(path, project_home=project_home):
                out_of_scope.add(path.as_posix())
            continue
        if path.as_posix() in already_promoted:
            continue
        if code == "??":
            untracked_candidates[path] = (code, path in explicit_set)
        else:
            tracked_candidates.append((code, path))
    # Git intentionally omits ignored paths. Add back only the two exact outputs
    # named by trusted authority; no ignored directory walk is ever performed.
    for path in explicit:
        if (
            path not in record_by_path
            and path.as_posix() not in already_promoted
            and os.path.lexists(worktree_root / path)
        ):
            untracked_candidates[path] = ("??", True)

    if include_ignored_write_scope:
        ignored = _run_git(
            [
                "ls-files",
                "--others",
                "--ignored",
                "--exclude-standard",
                "-z",
                "--",
                *(f":(literal){path.as_posix()}" for path in scopes),
            ],
            cwd=worktree_root,
        )
        if ignored.returncode != 0:
            raise WorktreeIsolationError(
                f"cannot sweep ignored write-scope evidence: {ignored.stderr.strip()}"
            )
        for raw_path in (item for item in ignored.stdout.split("\x00") if item):
            path = _normalized_relative(
                raw_path, label="ignored write-scope evidence"
            )
            if (
                not _is_contained(path, scopes)
                or _is_contained(path, excluded)
                or path.as_posix() in already_promoted
            ):
                continue
            untracked_candidates[path] = ("??", path in explicit_set)

    non_regular: set[str] = set()
    accepted_tracked: list[tuple[str, PurePosixPath]] = []
    for code, path in sorted(tracked_candidates, key=lambda item: item[1].as_posix()):
        candidate = worktree_root / path
        try:
            state = os.lstat(candidate)
        except FileNotFoundError:
            # A tracked deletion is still evidence; staging it records the intent.
            accepted_tracked.append((code, path))
            continue
        except OSError:
            non_regular.add(path.as_posix())
            continue
        if not stat.S_ISREG(state.st_mode):
            non_regular.add(path.as_posix())
            continue
        accepted_tracked.append((code, path))

    accepted_untracked: list[tuple[str, PurePosixPath]] = []
    omitted_untracked: set[str] = set()
    omitted_untracked_bytes = 0
    preserved_untracked_bytes = 0
    ordered_untracked = sorted(
        untracked_candidates.items(),
        key=lambda item: (not item[1][1], item[0].as_posix()),
    )
    for path, (code, _is_explicit) in ordered_untracked:
        candidate = worktree_root / path
        try:
            state = os.lstat(candidate)
        except OSError:
            non_regular.add(path.as_posix())
            continue
        if not stat.S_ISREG(state.st_mode):
            non_regular.add(path.as_posix())
            continue
        size = int(state.st_size)
        exceeds_bound = (
            len(accepted_untracked) >= maximum_untracked_files
            or size > maximum_untracked_file_bytes
            or preserved_untracked_bytes + size > maximum_untracked_total_bytes
        )
        if exceeds_bound:
            omitted_untracked.add(path.as_posix())
            omitted_untracked_bytes += size
            continue
        accepted_untracked.append((code, path))
        preserved_untracked_bytes += size

    selected_records = accepted_tracked + accepted_untracked
    selected_paths = tuple(
        sorted({path.as_posix() for _code, path in selected_records})
    )
    snapshot_created = False
    if selected_paths:
        stageable = tuple(
            sorted(
                {
                    path.as_posix()
                    for code, path in selected_records
                    if len(code) == 2 and code[1] != " "
                }
            )
        )
        if stageable:
            staged = _run_git(
                [
                    "add",
                    "-f",
                    "-A",
                    "--",
                    *(f":(literal){path}" for path in stageable),
                ],
                cwd=worktree_root,
            )
            if staged.returncode != 0:
                raise WorktreeIsolationError(
                    f"cannot stage terminal evidence: {staged.stderr.strip()}"
                )
        literal_selected = [f":(literal){path}" for path in selected_paths]
        pending = _run_git(
            ["diff", "--cached", "--quiet", "HEAD", "--", *literal_selected],
            cwd=worktree_root,
        )
        if pending.returncode not in {0, 1}:
            raise WorktreeIsolationError(
                f"cannot inspect staged terminal evidence: {pending.stderr.strip()}"
            )
        if pending.returncode == 1:
            committed = _run_git(
                [
                    "commit",
                    "-q",
                    "-m",
                    (
                        f"board: preserve terminal evidence for {handle.task_id} "
                        f"({handle.attempt_id})"
                    ),
                    "--",
                    *literal_selected,
                ],
                cwd=worktree_root,
            )
            if committed.returncode != 0:
                raise WorktreeIsolationError(
                    f"cannot commit terminal evidence: {committed.stderr.strip()}"
                )
            snapshot_created = True

    head_after = _resolve_commit(worktree_root, "HEAD")
    changed_records = (
        _changed_records(repo_root, handle.base_commit, head_after)
        if head_after != handle.base_commit
        else ()
    )
    preserved_paths = tuple(sorted({path.as_posix() for _status, path in changed_records}))
    partial = bool(omitted_untracked or non_regular)
    if head_after != handle.base_commit:
        status = "preserved_partial" if partial else (
            "preserved" if snapshot_created else "preserved_existing"
        )
        evidence_ref = f"refs/heads/{handle.branch}"
        evidence_location = f"{evidence_ref}@{head_after}"
    elif partial:
        status = "retained_bounded"
        evidence_ref = f"refs/heads/{handle.branch}"
        evidence_location = str(worktree_root)
    else:
        status = "none"
        evidence_ref = f"refs/heads/{handle.branch}"
        evidence_location = ""

    tracked_paths = tuple(path.as_posix() for _code, path in accepted_tracked)
    untracked_paths = tuple(path.as_posix() for _code, path in accepted_untracked)
    return AttemptEvidenceReceipt(
        status=status,
        task_id=handle.task_id,
        attempt_id=handle.attempt_id,
        selection_policy=EVIDENCE_SELECTION_POLICY,
        evidence_ref=evidence_ref,
        evidence_commit=head_after if head_after != handle.base_commit else "",
        evidence_location=evidence_location,
        worktree_location=str(worktree_root),
        base_commit=handle.base_commit,
        snapshot_created=snapshot_created,
        preserved_paths=_evidence_path_sample(preserved_paths),
        preserved_path_count=len(preserved_paths),
        tracked_residue_paths=_evidence_path_sample(tracked_paths),
        tracked_residue_count=len(set(tracked_paths)),
        untracked_residue_paths=_evidence_path_sample(untracked_paths),
        untracked_residue_count=len(set(untracked_paths)),
        explicit_output_paths=_evidence_path_sample(
            tuple(path.as_posix() for path in explicit)
        ),
        already_promoted_paths=_evidence_path_sample(tuple(already_promoted)),
        divergent_promoted_paths=_evidence_path_sample(tuple(divergent_promoted)),
        omitted_untracked_paths=_evidence_path_sample(tuple(omitted_untracked)),
        omitted_untracked_count=len(omitted_untracked),
        omitted_untracked_bytes=omitted_untracked_bytes,
        non_regular_paths=_evidence_path_sample(tuple(non_regular)),
        non_regular_path_count=len(non_regular),
        out_of_scope_paths=_evidence_path_sample(tuple(out_of_scope)),
        out_of_scope_path_count=len(out_of_scope),
        preserved_untracked_bytes=preserved_untracked_bytes,
        untracked_file_limit=maximum_untracked_files,
        untracked_file_bytes_limit=maximum_untracked_file_bytes,
        untracked_total_bytes_limit=maximum_untracked_total_bytes,
        worktree_retained_required=partial or bool(out_of_scope),
    )


def preserve_terminal_evidence(
    authority: Mapping[str, object],
    *,
    base_branch: str | None = None,
    maximum_untracked_files: int = EVIDENCE_MAX_UNTRACKED_FILES,
    maximum_untracked_file_bytes: int = EVIDENCE_MAX_UNTRACKED_FILE_BYTES,
    maximum_untracked_total_bytes: int = EVIDENCE_MAX_UNTRACKED_TOTAL_BYTES,
) -> AttemptEvidenceReceipt:
    """Reconstruct an authenticated attempt and preserve its terminal evidence.

    The terminal receipt funnel and the cancel/reap paths have the sealed launch
    authority but not the in-memory ``WorktreeHandle``. Reconstruct only the
    deterministic private branch/worktree identity, then derive its immutable
    comparison base as the merge-base with the current integration branch. If
    the worker head was already integrated, that merge-base is the worker head,
    so only genuinely unpromoted explicit outputs can create a new snapshot.
    """

    if not isinstance(authority, Mapping):
        raise WorktreeIsolationError("terminal evidence authority is not a mapping")
    task_id = authority.get("task_id")
    attempt_id = authority.get("attempt_id")
    repo_value = authority.get("work_repo_root", authority.get("repo_root"))
    pool_value = authority.get("pool_root")
    write_scope = authority.get("write_paths")
    if (
        not isinstance(task_id, str)
        or not isinstance(attempt_id, str)
        or not isinstance(repo_value, str)
        or not isinstance(pool_value, str)
        or not isinstance(write_scope, list)
        or any(not isinstance(item, str) for item in write_scope)
    ):
        raise WorktreeIsolationError("terminal evidence authority fields are invalid")
    _validate_task_attempt(task_id, attempt_id)
    repo_root = _canonical_existing(Path(repo_value), "terminal evidence repo root")
    raw_pool = Path(pool_value)
    if not raw_pool.is_absolute():
        raise WorktreeIsolationError("terminal evidence pool root must be absolute")
    pool_root = Path(os.path.realpath(raw_pool))
    worktree_root = pool_root / attempt_id
    if not worktree_root.is_dir():
        raise WorktreeIsolationError("terminal evidence attempt worktree is unavailable")
    canonical_worktree = worktree_write_scope_paths(worktree_root, repo_root)[0]
    if canonical_worktree.parent != pool_root or canonical_worktree.name != attempt_id:
        raise WorktreeIsolationError("terminal evidence worktree identity is invalid")
    branch = _branch_name(task_id, attempt_id)
    if "work_repo_root" in authority or "work_base_branch" in authority:
        repo_root, selected_base_branch, _ = dispatch_work_repository(authority)
        if base_branch is not None and base_branch != selected_base_branch:
            raise WorktreeIsolationError("work_repo preservation base differs from work_base_branch")
    else:
        selected_base_branch = _resolve_base_branch(repo_root, base_branch)
    target_commit = _resolve_commit(repo_root, f"refs/heads/{selected_base_branch}")
    worker_head = _resolve_commit(canonical_worktree, "HEAD")
    merge_base = _run_git(
        ["merge-base", worker_head, target_commit],
        cwd=repo_root,
    )
    base_commit = merge_base.stdout.strip()
    if merge_base.returncode != 0 or not _OBJECT_ID_RE.fullmatch(base_commit):
        raise WorktreeIsolationError(
            f"cannot derive terminal evidence base: {merge_base.stderr.strip()}"
        )
    handle = WorktreeHandle(
        task_id=task_id,
        attempt_id=attempt_id,
        branch=branch,
        worktree_root=canonical_worktree,
        repo_root=repo_root,
        base_commit=base_commit,
    )
    # One-file responses intentionally alias the result and envelope. Collapse
    # that exact authority-level identity here; the lower-level normalized-path
    # uniqueness guard still rejects every other collision.
    explicit_outputs = tuple(
        dict.fromkeys(
            value
            for key in ("expected_result_path", "expected_outbox_path")
            if isinstance((value := authority.get(key)), str) and value
        )
    )
    external = "work_repo_root" in authority
    receipt = _preserve_attempt_evidence(
        handle,
        write_scope,
        explicit_output_paths=() if external else explicit_outputs,
        exclude_paths=explicit_outputs if external else (),
        maximum_untracked_files=maximum_untracked_files,
        maximum_untracked_file_bytes=maximum_untracked_file_bytes,
        maximum_untracked_total_bytes=maximum_untracked_total_bytes,
    )
    if external:
        # Mailbox bytes must never become commits in the work repository, even
        # during cancel/reap. Retain unpromoted outputs in the attempt worktree.
        config_root = Path(str(authority["repo_root"]))
        retained_outputs = tuple(
            value for value in explicit_outputs
            if os.path.lexists(canonical_worktree / value)
            and not _same_regular_file(canonical_worktree / value, config_root / value)
        )
        if retained_outputs:
            receipt = replace(
                receipt,
                explicit_output_paths=retained_outputs,
                worktree_retained_required=True,
            )
    return receipt


@dataclass(frozen=True)
class ValidatedWorkerCandidate:
    worker_head: str
    tree: str
    commit: str
    residue: tuple[str, ...]
    hook: Path | None
    interpreter: Path | None
    trusted_path: str
    validation: str


def _checked_git(args: Sequence[str], *, cwd: Path, **kwargs) -> str:
    result = _run_git(args, cwd=cwd, **kwargs)
    if result.returncode:
        raise WorktreeIsolationError(f"candidate Git operation failed: {result.stderr.strip()}")
    return result.stdout.strip()


def _integration_hook(handle: WorktreeHandle, trusted_hook: Path) -> Path | None:
    if handle.external_work_repo:
        # This path is only a receipt label; external hooks are never executed.
        # Even malformed hook paths must not gate otherwise valid client work.
        try:
            configured = _run_git(["config", "--local", "--path", "--get", "core.hooksPath"],
                                  cwd=handle.repo_root)
            hooks = Path(configured.stdout.strip()) if configured.returncode == 0 else (
                git_common_dir(handle.repo_root) / "hooks")
            if not hooks.is_absolute():
                hooks = handle.repo_root / hooks
            hook = hooks / "pre-commit"
            return hook if os.path.lexists(hook) else None
        except (WorktreeIsolationError, OSError, ValueError):
            return None
    hook = Path(trusted_hook)
    if (not hook.is_absolute() or not hook.is_file()
            or any(path.is_symlink() for path in (hook, *hook.parents))
            or hook.resolve().is_relative_to(handle.worktree_root.resolve())):
        raise WorktreeIsolationError("trusted residue pre-commit snapshot is unavailable")
    return hook


def _validate_candidate_tree(
    handle: WorktreeHandle, tree: str, hook: Path | None,
    interpreter: Path | None, trusted_path: str,
    *, leaks_only: bool = False,
) -> None:
    # External hooks can load arbitrary candidate code through local scripts,
    # test configuration or package managers. Defer them to the operator/CI.
    if handle.external_work_repo or hook is None:
        return
    # A private repository makes HEAD the immutable dispatch base. Both staged
    # trigger selection and validators reading disk see the entire candidate,
    # including worker commits, without executing worker Git config or filters.
    with tempfile.TemporaryDirectory(prefix="board-candidate-validation-") as directory:
        root = Path(directory).resolve()
        _checked_git(["init", "-q", "--template="], cwd=root)
        git_dir = root / ".git"
        (git_dir / "objects/info/alternates").write_text(
            str(git_common_dir(handle.repo_root) / "objects") + "\n")
        (git_dir / "HEAD").write_text(handle.base_commit + "\n")
        _checked_git(["read-tree", tree], cwd=root)
        if not leaks_only:
            paths = _checked_git(["ls-files", "-z"], cwd=root).split("\0")
            changed = {path.as_posix() for _, path in
                       _changed_records(handle.repo_root, handle.base_commit, tree)}
            # Untouched media is irrelevant to these guards and can exceed a GB.
            materialized = [p for p in paths if p and (handle.external_work_repo
                            or not p.startswith("media/") or p in changed)]
            _checked_git(["checkout-index", "--stdin", "-z"], cwd=root,
                         input_text="\0".join(materialized) + "\0", timeout=180)
        environment = {
            **_git_environment(root), "PATH": trusted_path,
            "GIT_DIR": str(git_dir), "GIT_COMMON_DIR": str(git_dir),
            "GIT_WORK_TREE": str(root), "GIT_INDEX_FILE": str(git_dir / "index"),
            "GIT_CONFIG_COUNT": "2", "GIT_CONFIG_KEY_0": "core.hooksPath",
            "GIT_CONFIG_VALUE_0": "/dev/null", "GIT_CONFIG_KEY_1": "core.fsmonitor",
            "GIT_CONFIG_VALUE_1": "", "PYTHONDONTWRITEBYTECODE": "1",
        }
        if "HOME" in os.environ:
            environment["HOME"] = os.environ["HOME"]
        command = [str(interpreter), "-I", "-B", str(hook)]
        if leaks_only:
            # Reuse the installed driver's leak policy, without materializing
            # the checkout or invoking release/capability validators per commit.
            command = [str(interpreter), "-I", "-B", "-c", """
import runpy, sys
hook = runpy.run_path(sys.argv[1])
paths = hook['_staged_paths']()
if paths is None:
    raise SystemExit('pre-commit leak guard: cannot inspect staged paths')
for path in paths:
    blob = hook['_git']('cat-file', 'blob', ':' + path)
    if blob.returncode:
        raise SystemExit('pre-commit leak guard: cannot read staged blob')
    if hook['_path_reasons'](path) or hook['_restricted_frontmatter'](blob.stdout):
        raise SystemExit('pre-commit leak guard: COMMIT BLOCKED: ' + repr(path))
""", str(hook)]
        try:
            result = subprocess.run(command, cwd=root, env=environment,
                                    capture_output=True, text=True, timeout=300, check=False)
        except (OSError, subprocess.SubprocessError) as exc:
            raise WorktreeIsolationError(f"trusted residue pre-commit validation failed: {exc}") from exc
        if result.returncode:
            detail = (result.stdout + "\n" + result.stderr).strip()
            raise WorktreeIsolationError(
                f"trusted residue pre-commit validation failed (exit {result.returncode}): {detail}")
        if _checked_git(["write-tree"], cwd=root) != tree:
            raise WorktreeIsolationError("trusted hook modified the candidate index")


def validate_worker_residue(
    handle: WorktreeHandle,
    write_scope: Sequence[str],
    exclude_paths: Sequence[str],
    trusted_hook: Path,
    *,
    interpreter: Path | None = None,
    trusted_path: str | None = None,
    authorized_delete_paths: Sequence[str] = (),
) -> ValidatedWorkerCandidate:
    """Capture and validate immutable history and residue before committing it."""
    root = worktree_write_scope_paths(handle.worktree_root, handle.repo_root)[0]
    scopes = tuple(_normalized_relative(p, label="write scope") for p in write_scope)
    excluded = tuple(_normalized_relative(p, label="excluded bridge path") for p in exclude_paths)
    branch = _run_git(["symbolic-ref", "--quiet", "--short", "HEAD"], cwd=root)
    head = _resolve_commit(root, "HEAD")
    ref = f"refs/heads/{handle.branch}"
    if branch.returncode == 1:
        old = _resolve_commit(root, ref)
        if _run_git(["merge-base", "--is-ancestor", old, head], cwd=root).returncode:
            raise WorktreeIsolationError("worker worktree is detached or changed branches")
    elif branch.returncode or branch.stdout.strip() != handle.branch:
        raise WorktreeIsolationError("worker worktree is detached or changed branches")

    def reattach_if_detached() -> None:
        if branch.returncode == 1:
            # Only advance the exact branch tip checked above. Preserve the
            # worker's index and uncommitted files by avoiding a checkout.
            # Controller commands in root operate on a private copy of HEAD.
            # Use Git's lockfile protocol in the bound metadata directory.
            linked = _GIT_BINDINGS[root][0]
            lock = linked / "HEAD.lock"
            try:
                with lock.open("x") as stream:
                    try:
                        if (linked / "HEAD").read_text().strip() != head:
                            raise WorktreeIsolationError("worker HEAD changed during validation")
                        stream.write(f"ref: {ref}\n")
                        stream.flush()
                        _checked_git(["update-ref", ref, head, old], cwd=root)
                        lock.replace(linked / "HEAD")
                    except BaseException:
                        lock.unlink(missing_ok=True)
                        raise
            except OSError as exc:
                raise WorktreeIsolationError(f"cannot reattach worker HEAD: {exc}") from exc

    changes = _audited_worker_changes(handle.repo_root, handle.base_commit, head)
    uncommitted = frozenset(_uncommitted_paths(root))
    residue = tuple(sorted(p.as_posix() for p in uncommitted
                           if _is_contained(p, scopes) and not _is_contained(p, excluded)
                           and not _regenerable_link(root, p)))
    scan_cbse_artifacts(root, tuple(p for _, p in changes) + tuple(uncommitted),
                        scopes, excluded, uncommitted=uncommitted)
    authorized_deletes = freeze_delete_authorization(
        handle.repo_root, handle.base_commit, authorized_delete_paths, scopes, excluded)
    committed_out_of_scope = sorted({p.as_posix() for _, p in changes
                                    if not _is_contained(p, scopes) or _is_contained(p, excluded)})
    if committed_out_of_scope:
        raise WorktreeIsolationError(
            "worker committed paths outside the integration scope or bridge-owned outputs: "
            + ", ".join(committed_out_of_scope))
    unauthorized_deletes = sorted({p.as_posix() for status, p in changes
                                  if status == "D" and p not in authorized_deletes})
    if unauthorized_deletes:
        raise _unauthorized_delete_error(unauthorized_deletes, authorized_deletes)
    path = trusted_path or os.environ.get("TRUSTED_HOST_PATH") or os.environ.get("PATH", os.defpath)
    if not changes and not residue:
        tree = _checked_git(["rev-parse", f"{head}^{{tree}}"], cwd=handle.repo_root)
        reattach_if_detached()
        return ValidatedWorkerCandidate(head, tree, head, (), None, None, path, "no-code-changes")
    with tempfile.TemporaryDirectory(prefix="board-residue-index-") as directory:
        index = Path(directory) / "index"
        _checked_git(["read-tree", head], cwd=root, index_file=index)
        for name in residue:
            args = (["add", "-A", "--", f":(literal){name}"] if os.path.lexists(root / name)
                    else ["update-index", "--force-remove", "--", name])
            _checked_git(args, cwd=root, index_file=index)
        tree = _checked_git(["write-tree"], cwd=root, index_file=index)
    # Check the captured residue tree too, before resolving or executing any hook.
    residue_changes = _changed_records(handle.repo_root, head, tree)
    unauthorized_deletes = sorted({p.as_posix() for status, p in residue_changes
                                  if status == "D" and p not in authorized_deletes})
    if unauthorized_deletes:
        raise _unauthorized_delete_error(unauthorized_deletes, authorized_deletes)
    _reject_non_regular_committed_modes(
        handle.repo_root, tree, tuple(p for status, p in residue_changes if status != "D"))
    hook = _integration_hook(handle, trusted_hook)
    if hook is not None and not handle.external_work_repo:
        resolved = str(interpreter) if interpreter else shutil.which("python3", path=path)
        if not resolved:
            raise WorktreeIsolationError("trusted hook requires Python 3.11+ on trusted host PATH")
        interpreter = Path(resolved)
        try:
            probe = subprocess.run([str(interpreter), "-I", "-c",
                                    "import sys, tomllib; raise SystemExit(sys.version_info < (3, 11))"],
                                   capture_output=True, text=True, timeout=10,
                                   env={"PATH": path, "LC_ALL": "C"})
        except (OSError, subprocess.SubprocessError) as exc:
            raise WorktreeIsolationError(f"trusted hook interpreter unavailable: {exc}") from exc
        if probe.returncode:
            raise WorktreeIsolationError("trusted hook requires Python 3.11+ with tomllib: " + probe.stderr.strip())
    validation = ("external-hook-deferred" if hook else "external-no-hook") if handle.external_work_repo else "squad-snapshot"
    # Intermediate commits remain in landed history: scan their blobs for
    # leaks, while full repository validators apply only to the final tree.
    commits = _checked_git(["rev-list", "--reverse", f"{handle.base_commit}..{head}"], cwd=handle.repo_root)
    validated = {tree}
    for prior_commit in commits.splitlines():
        committed_tree = _checked_git(["rev-parse", f"{prior_commit}^{{tree}}"], cwd=handle.repo_root)
        if committed_tree not in validated:
            _validate_candidate_tree(handle, committed_tree, hook, interpreter, path, leaks_only=True)
            validated.add(committed_tree)
    _validate_candidate_tree(handle, tree, hook, interpreter, path)
    head_tree = _checked_git(["rev-parse", f"{head}^{{tree}}"], cwd=handle.repo_root)
    commit = head if tree == head_tree else _checked_git(
        ["commit-tree", tree, "-p", head, "-m",
         f"board: worker residue for {handle.task_id} ({handle.attempt_id})"], cwd=handle.repo_root)
    reattach_if_detached()
    return ValidatedWorkerCandidate(head, tree, commit, residue, hook, interpreter, path, validation)


def commit_worker_residue(
    handle: WorktreeHandle,
    write_scope: Sequence[str],
    *,
    exclude_paths: Sequence[str] = (),
    candidate: ValidatedWorkerCandidate | None = None,
) -> tuple[str, ...]:
    """Commit the in-scope working-tree residue a worker left behind.

    Integration only ever moves *committed* worker history, but a specialist
    CLI edits files -- it does not commit them. Without this step every task
    that touches real code ends in "worker left uncommitted in-scope code
    changes", the supervisor blocks after provisioning, and the finished
    response is stranded in the worktree.

    The controller commits, not the worker, so the scope is the dispatcher's
    declared ``write_scope`` rather than whatever the worker chose to stage.
    The commit is pathspec-limited for exactly that reason: a bare commit
    would sweep in anything the worker staged outside its scope, and the
    out-of-scope and delete gates downstream would then reject work that was
    otherwise clean. Paths outside the scope, and the bridge-owned outputs in
    ``exclude_paths``, are deliberately left dirty and contained.

    Returns the repo-relative paths that were committed, in sorted order.
    The supervisor must check terminal status and call
    ``validate_worker_residue`` before this low-level commit operation.
    """

    _validate_task_attempt(handle.task_id, handle.attempt_id)
    repo_root = _canonical_existing(handle.repo_root, "repo root")
    worktree_root = worktree_write_scope_paths(handle.worktree_root, repo_root)[0]
    if isinstance(write_scope, (str, bytes)) or not isinstance(write_scope, Sequence):
        raise WorktreeIsolationError("integration write scope must be a sequence of paths")
    scopes = tuple(
        _normalized_relative(item, label="write scope") for item in write_scope
    )
    excluded = tuple(
        _normalized_relative(item, label="excluded bridge path")
        for item in exclude_paths
    )
    # Empty logical scope selects no residue; identity checks still run below.
    # Bridge-owned outputs are published separately from Git integration.
    current_worker_branch = _run_git(
        ["symbolic-ref", "--quiet", "--short", "HEAD"],
        cwd=worktree_root,
    )
    if (
        current_worker_branch.returncode != 0
        or current_worker_branch.stdout.strip() != handle.branch
    ):
        raise WorktreeIsolationError("worker worktree is detached or changed branches")

    if candidate is not None:
        # Compare-and-swap the captured head; never restage worker bytes here.
        _checked_git(["update-ref", f"refs/heads/{handle.branch}",
                      candidate.commit, candidate.worker_head], cwd=repo_root)
        _checked_git(["read-tree", "--reset", candidate.tree], cwd=worktree_root)
        return candidate.residue

    in_scope = tuple(
        (code, path.as_posix())
        for code, path in _uncommitted_records(worktree_root)
        if _is_contained(path, scopes) and not _is_contained(path, excluded)
        and not _regenerable_link(worktree_root, path)
    )
    residue = tuple(sorted({path for _code, path in in_scope}))
    if not residue:
        return ()

    # A pathspec given to `git add` is matched against the index and the
    # working tree, never against HEAD alone. A worker that removed a file
    # with `git rm` leaves it in neither, so the pathspec matched nothing and
    # git failed the whole staging step with exit 128 -- taking every finished
    # task that deletes a file down with it. Such a path is already staged
    # (worktree column ' '), so it needs no `add` at all; it only has to stay
    # in the commit pathspec below. `-A` then makes the index match the
    # working tree for the paths that do still need picking up, which is what
    # records an unstaged deletion. Both lists remain pathspec-limited to the
    # declared scope: this makes an in-scope deletion stageable without
    # widening which paths are eligible.
    stageable = sorted({path for code, path in in_scope if code[1] != " "})
    literal_residue = [f":(literal){path}" for path in residue]
    if stageable:
        staged = _run_git(
            ["add", "-A", "--", *(f":(literal){path}" for path in stageable)],
            cwd=worktree_root,
        )
        if staged.returncode != 0:
            raise WorktreeIsolationError(
                f"cannot stage worker residue: {staged.stderr.strip()}"
            )
    pending = _run_git(
        ["diff", "--cached", "--quiet", "HEAD", "--", *literal_residue],
        cwd=worktree_root,
    )
    if pending.returncode not in {0, 1}:
        raise WorktreeIsolationError(
            f"cannot inspect staged worker residue: {pending.stderr.strip()}"
        )
    if pending.returncode == 0:
        return ()
    committed = _run_git(
        [
            "commit",
            "-q",
            "-m",
            f"board: worker residue for {handle.task_id} ({handle.attempt_id})",
            "--",
            *literal_residue,
        ],
        cwd=worktree_root,
    )
    if committed.returncode != 0:
        raise WorktreeIsolationError(
            f"cannot commit worker residue: {committed.stderr.strip()}"
        )
    return residue


def integrate_worktree_commits(
    handle: WorktreeHandle,
    write_scope: Sequence[str],
    *,
    exclude_paths: Sequence[str] = (),
    authorized_delete_paths: Sequence[str] = (),
    target_branch: str | None = None,
    candidate: ValidatedWorkerCandidate | None = None,
) -> WorktreeIntegrationReceipt:
    """Atomically integrate only committed, declared-scope worker changes.

    The worktree base is immutable. Prepare and validate outside the controller
    lock, then recheck target identity under that lock. Worker-changed paths on
    ``target_branch`` must still match that base. Every
    committed worker change must be in scope, distinct from bridge-owned
    outputs, and either non-deleting or named in ``authorized_delete_paths``;
    out-of-scope dirty probes are retained only in the isolated worktree and
    reported. If the target advanced on disjoint paths, an off-worktree merge
    commit retains the original worker commits as ancestors. Git's normal
    index/ref locks make the final fast-forward the single visible branch
    transition.

    ``authorized_delete_paths`` defaults to empty, so the default behavior is
    the categorical refusal of every worker-committed deletion. It must be
    supplied by the CONTROLLER from its own copy of the dispatcher-pinned
    verification contract — never read from the worktree, which the worker can
    edit. See :func:`freeze_delete_authorization` for what an entry must satisfy.
    """

    _validate_task_attempt(handle.task_id, handle.attempt_id)
    repo_root = _canonical_existing(handle.repo_root, "repo root")
    expected_branch = (
        handle.base_branch if handle.external_work_repo
        else _resolve_base_branch(repo_root)
    )
    if not expected_branch:
        raise WorktreeIsolationError("work_repo handle has no bound base branch")
    if target_branch is None:
        target_branch = expected_branch
    if target_branch != expected_branch:
        raise WorktreeIsolationError(
            f"board integration target must be {expected_branch}"
        )
    landing_branch = f"board/{handle.task_id}" if handle.external_work_repo else target_branch
    worktree_root = worktree_write_scope_paths(handle.worktree_root, repo_root)[0]
    if isinstance(write_scope, (str, bytes)) or not isinstance(write_scope, Sequence):
        raise WorktreeIsolationError("integration write scope must be a sequence of paths")
    scopes = tuple(
        _normalized_relative(item, label="write scope") for item in write_scope
    )
    excluded = tuple(
        _normalized_relative(item, label="excluded bridge path")
        for item in exclude_paths
    )
    # Empty logical scope authorizes no code. Continue through the history and
    # residue audits so an unauthorized commit cannot hide behind a no-op.
    _RELEASE_EVIDENCE_CONTRACTS[(handle.task_id, handle.attempt_id)] = (
        tuple(path.as_posix() for path in scopes),
        tuple(path.as_posix() for path in excluded),
    )
    if not handle.base_commit or _resolve_commit(repo_root, handle.base_commit) != handle.base_commit:
        raise WorktreeIsolationError("worktree handle has no valid immutable base commit")
    # Freeze the deletion capability against the immutable base BEFORE any
    # worker state is consulted, so the authorized set can never be a function
    # of what the worker did.
    authorized_deletes = freeze_delete_authorization(
        repo_root,
        handle.base_commit,
        authorized_delete_paths,
        scopes,
        excluded,
    )
    authorized_delete_strings = tuple(path.as_posix() for path in authorized_deletes)
    current_worker_branch = _run_git(
        ["symbolic-ref", "--quiet", "--short", "HEAD"],
        cwd=worktree_root,
    )
    if (
        current_worker_branch.returncode != 0
        or current_worker_branch.stdout.strip() != handle.branch
    ):
        raise WorktreeIsolationError("worker worktree is detached or changed branches")
    worker_head = _resolve_commit(worktree_root, "HEAD")
    if candidate is not None and worker_head != candidate.commit:
        raise WorktreeIsolationError("worker HEAD changed after trusted validation")
    ancestry = _run_git(
        ["merge-base", "--is-ancestor", handle.base_commit, worker_head],
        cwd=repo_root,
    )
    if ancestry.returncode != 0:
        raise WorktreeIsolationError("worker history does not descend from its bound base")

    current_target_branch = _run_git(
        ["symbolic-ref", "--quiet", "--short", "HEAD"],
        cwd=repo_root,
    )
    if (
        current_target_branch.returncode != 0
        or current_target_branch.stdout.strip() != target_branch
    ):
        raise WorktreeIsolationError(
            f"integration repo is not checked out on {target_branch}"
        )
    changed = _audited_worker_changes(
        repo_root,
        handle.base_commit,
        worker_head,
    )

    def selected(path: PurePosixPath) -> bool:
        return _is_contained(path, scopes) and not _is_contained(path, excluded)

    def authorized_delete(path: PurePosixPath) -> bool:
        return path in authorized_deletes

    committed_out_of_scope = tuple(
        sorted(path.as_posix() for _status, path in changed if not selected(path))
    )
    if committed_out_of_scope:
        raise WorktreeIsolationError(
            "worker committed paths outside the integration scope or bridge-owned "
            "outputs: " + ", ".join(committed_out_of_scope)
        )
    deleted_paths = tuple(
        sorted(path.as_posix() for status, path in changed if status == "D")
    )
    unauthorized_deletes = tuple(
        sorted(
            path.as_posix()
            for status, path in changed
            if status == "D" and not authorized_delete(path)
        )
    )
    if unauthorized_deletes:
        raise _unauthorized_delete_error(unauthorized_deletes, authorized_deletes)
    integrated_paths = tuple(
        sorted({path.as_posix() for _status, path in changed})
    )
    worker_residue = _uncommitted_paths(worktree_root)
    # CBSE gate: refuse worker-planted auto-exec/config artifacts (symlinks,
    # embedded .git/hooks, venv/IDE/host config) across every committed and
    # uncommitted change before any branch mutation. This runs before the
    # ff-merge so a config-based sandbox-escape plant is surfaced to the
    # operator, never integrated onto the target branch, and never left
    # dormant in a worktree a later host git op might trip over.
    scan_cbse_artifacts(
        worktree_root,
        tuple(path for _status, path in changed) + tuple(worker_residue),
        scopes,
        excluded,
        uncommitted=frozenset(worker_residue),
    )
    # Typechange gate, from committed state. A `T` record (for example
    # file->symlink) is not a `D`, so the deletion gate never saw it, and
    # the CBSE scan above reads the worktree rather than the tree that is
    # about to be integrated.
    #
    # The AUTHORITATIVE application of this gate is inside
    # `_audited_worker_changes`, at every commit in the shipped history.
    # This head-tree pass is defense in depth, and is honestly redundant
    # TODAY: given a history proven linear and proven to terminate at
    # `worker_head`, any non-regular mode at head was necessarily recorded
    # as a non-`D` change in the commit that introduced it, so the walk
    # already refused it. Removing it breaks no test. It is kept because it
    # costs one `ls-tree` and it stops being redundant the moment either of
    # those two proofs is weakened -- which is exactly how the head-only
    # check became a bypass in the first place.
    _reject_non_regular_committed_modes(
        repo_root,
        worker_head,
        tuple(
            sorted(
                {path for status, path in changed if status != "D"},
                key=lambda item: item.as_posix(),
            )
        ),
    )
    invalid_residue = tuple(
        sorted(
            path.as_posix()
            for path in worker_residue
            if _is_contained(path, scopes)
            and not _is_contained(path, excluded)
            and not _regenerable_link(worktree_root, path)
        )
    )
    if invalid_residue:
        raise WorktreeIsolationError(
            "worker left uncommitted in-scope code changes: "
            + ", ".join(invalid_residue)
        )
    uncommitted_excluded_paths = tuple(
        sorted(
            path.as_posix()
            for path in worker_residue
            if not _is_contained(path, scopes)
            and not _is_contained(path, excluded)
        )
    )
    literal_integrated = [f":(literal){path}" for path in integrated_paths]
    lock_path = git_common_dir(repo_root) / "board-integration.lock"
    # Worker history and residue are immutable inputs already audited above.
    # Retry only target advancement; validation always runs outside the lock.
    for attempts in range(1, 4):
        target_before = _resolve_commit(repo_root, f"refs/heads/{target_branch}")
        target_ancestry = _run_git(
            ["merge-base", "--is-ancestor", handle.base_commit, target_before],
            cwd=repo_root,
        )
        if target_ancestry.returncode != 0:
            raise WorktreeIsolationError(
                "target branch no longer descends from the worktree base"
            )
        # With no pathspec Git would compare the entire tree, not an empty scope.
        if literal_integrated:
            scope_drift = _run_git(
                [
                    "diff",
                    "--quiet",
                    handle.base_commit,
                    target_before,
                    "--",
                    *literal_integrated,
                ],
                cwd=repo_root,
            )
            if scope_drift.returncode not in {0, 1}:
                raise WorktreeIsolationError(
                    f"cannot verify target write scope: {scope_drift.stderr.strip()}"
                )
            if scope_drift.returncode == 1:
                raise WorktreeIsolationError(
                    "target write scope changed since the worker worktree was created"
                )
        if not integrated_paths:
            return WorktreeIntegrationReceipt(
                status="no-committed-in-scope-changes",
                task_id=handle.task_id,
                base_commit=handle.base_commit,
                worker_head=worker_head,
                target_before=target_before,
                target_after=target_before,
                integration_commit=target_before,
                exact_worker_history=False,
                integrated_paths=(),
                excluded_paths=(),
                uncommitted_excluded_paths=uncommitted_excluded_paths,
                deleted_paths=(),
                authorized_delete_paths=authorized_delete_strings,
                target_branch=target_branch,
            )

        dirty_integrated = _run_git(
            [
                "status",
                "--porcelain=v1",
                "--untracked-files=all",
                "--",
                *literal_integrated,
            ],
            cwd=repo_root,
        )
        if dirty_integrated.returncode != 0:
            raise WorktreeIsolationError(
                f"cannot inspect target worktree state: {dirty_integrated.stderr.strip()}"
            )
        if dirty_integrated.stdout:
            raise WorktreeIsolationError(
                "target worktree has uncommitted changes on worker integration paths"
            )

        exact_worker_history = target_before == handle.base_commit
        if exact_worker_history:
            integration_commit = worker_head
        else:
            merged_tree = _run_git(
                ["merge-tree", "--write-tree", target_before, worker_head],
                cwd=repo_root,
            )
            tree_id = merged_tree.stdout.splitlines()[0].strip()
            if merged_tree.returncode != 0 or not _OBJECT_ID_RE.fullmatch(tree_id):
                raise WorktreeIsolationError(
                    "worker changes conflict with current target: "
                    + merged_tree.stderr.strip()
                )
            message = (
                f"board integrate {handle.task_id}\n\n"
                f"Worker-Head: {worker_head}\n"
                f"Worker-Base: {handle.base_commit}\n"
            )
            created = _run_git(
                [
                    "commit-tree",
                    tree_id,
                    "-p",
                    target_before,
                    "-p",
                    worker_head,
                    "-m",
                    message,
                ],
                cwd=repo_root,
            )
            integration_commit = created.stdout.strip()
            if created.returncode != 0 or not _OBJECT_ID_RE.fullmatch(integration_commit):
                raise WorktreeIsolationError(
                    f"cannot create filtered integration commit: {created.stderr.strip()}"
                )
            integration_diff = _changed_records(
                repo_root,
                target_before,
                integration_commit,
            )
            # Symmetry with the worker-history audit above. These two checks
            # used to disagree: the fast-forward case (target_before ==
            # base_commit) is governed ONLY by the history audit, the merge
            # case by both, so a divergent rule would make a worker's outcome
            # depend on whether v2 happened to advance concurrently on
            # unrelated paths. Same predicate, same refusal, either route.
            merge_unauthorized_deletes = tuple(
                sorted(
                    path.as_posix()
                    for status, path in integration_diff
                    if status == "D" and not authorized_delete(path)
                )
            )
            if merge_unauthorized_deletes:
                raise _unauthorized_delete_error(
                    merge_unauthorized_deletes, authorized_deletes
                )
            unexpected = tuple(
                sorted(
                    path.as_posix()
                    for _status, path in integration_diff
                    if not selected(path)
                )
            )
            if unexpected:
                raise WorktreeIsolationError(
                    "prepared integration commit escapes write scope: "
                    + ", ".join(unexpected)
                )

        if candidate is not None and not exact_worker_history:
            # Concurrent unrelated target changes also belong to the final tree.
            tree = _checked_git(["rev-parse", f"{integration_commit}^{{tree}}"], cwd=repo_root)
            _validate_candidate_tree(handle, tree, candidate.hook,
                                     candidate.interpreter, candidate.trusted_path)

        lock_descriptor = os.open(lock_path, os.O_RDWR | os.O_CREAT, 0o600)
        try:
            fcntl.flock(lock_descriptor, fcntl.LOCK_EX)
            if _checked_git(["symbolic-ref", "--short", "HEAD"], cwd=repo_root) != target_branch:
                raise WorktreeIsolationError("integration target checkout changed before atomic integration")
            if _resolve_commit(worktree_root, "HEAD") != worker_head:
                raise WorktreeIsolationError("worker HEAD changed before atomic integration")
            dirty = _run_git(["status", "--porcelain=v1", "--untracked-files=all", "--",
                              *literal_integrated], cwd=repo_root)
            if dirty.returncode or dirty.stdout:
                raise WorktreeIsolationError("target worktree changed before atomic integration")
            if _resolve_commit(repo_root, f"refs/heads/{target_branch}") != target_before:
                if attempts < 3:
                    # The finally block releases the lock before rebuilding and
                    # validating against the new target. All other refusals are final.
                    continue
                raise WorktreeIsolationError(
                    "target branch advanced concurrently before atomic integration (attempts=3)"
                )
            if handle.external_work_repo:
                # Create only this task ref, atomically refusing an existing branch.
                # Never check it out or move the operator's base branch/index.
                merged = _run_git(
                    ["update-ref", f"refs/heads/{landing_branch}", integration_commit,
                     "0" * len(integration_commit)],
                    cwd=repo_root,
                )
            else:
                merged = _run_git(
                    ["merge", "--ff-only", "--no-edit", integration_commit],
                    cwd=repo_root,
                    timeout=30,
                )
            if merged.returncode != 0:
                target_after_failure = _resolve_commit(
                    repo_root, f"refs/heads/{target_branch}"
                )
                if target_after_failure != target_before:
                    raise WorktreeIsolationError(
                        "integration failed after the target branch moved concurrently"
                    )
                raise WorktreeIsolationError(
                    f"atomic integration failed before the branch commit point: "
                    f"{merged.stderr.strip()}"
                )
            target_after = _resolve_commit(repo_root, f"refs/heads/{landing_branch}")
            if target_after != integration_commit:
                raise WorktreeIsolationError("integration did not land the expected commit")
            return WorktreeIntegrationReceipt(
                status="integrated",
                task_id=handle.task_id,
                base_commit=handle.base_commit,
                worker_head=worker_head,
                target_before=target_before,
                target_after=target_after,
                integration_commit=integration_commit,
                exact_worker_history=exact_worker_history,
                integrated_paths=integrated_paths,
                excluded_paths=(),
                uncommitted_excluded_paths=uncommitted_excluded_paths,
                deleted_paths=deleted_paths,
                authorized_delete_paths=authorized_delete_strings,
                target_branch=landing_branch,
                attempts=attempts,
            )
        finally:
            fcntl.flock(lock_descriptor, fcntl.LOCK_UN)
            os.close(lock_descriptor)


def linked_worktree_commit_write_dirs(
    handle: WorktreeHandle,
) -> tuple[Path, ...]:
    """Return the narrow shared-Git directories needed for a worker commit.

    Codex's own workspace sandbox can already write the linked worktree files,
    but Git stores its linked index/HEAD, loose objects, branch lock, and
    reflogs in the main repository's common directory. This derives only the
    current attempt's metadata/branch directories plus the shared object store;
    it never grants the integration ref directory. Restore a packed attempt ref
    to a loose ref before returning paths that the lane sandbox must grant.
    """

    _validate_task_attempt(handle.task_id, handle.attempt_id)
    if handle.branch != _branch_name(handle.task_id, handle.attempt_id):
        raise WorktreeIsolationError("linked worktree branch does not match the attempt")
    repo_root = _canonical_existing(handle.repo_root, "repo root")
    worktree_root = worktree_write_scope_paths(handle.worktree_root, repo_root)[0]
    common = git_common_dir(repo_root)
    linked_git_dir = _GIT_BINDINGS[worktree_root][0]
    expected_parent = common / "worktrees"
    if (
        linked_git_dir.parent != expected_parent
        or linked_git_dir.name != handle.attempt_id
        or not linked_git_dir.is_dir()
    ):
        raise WorktreeIsolationError(
            "linked worktree metadata does not match the authenticated attempt"
        )
    branch_result = _run_git(
        ["symbolic-ref", "--quiet", "HEAD"],
        cwd=worktree_root,
    )
    expected_ref = f"refs/heads/{handle.branch}"
    if branch_result.returncode != 0 or branch_result.stdout.strip() != expected_ref:
        raise WorktreeIsolationError("linked worktree branch identity changed")
    branch_path = common / PurePosixPath(expected_ref)
    reflog_path = common / "logs" / PurePosixPath(expected_ref)
    if any(Path(os.path.realpath(path)) != path for path in (branch_path, reflog_path)):
        raise WorktreeIsolationError("linked worktree branch metadata is aliased")
    if not reflog_path.is_file():
        raise WorktreeIsolationError("linked worktree branch metadata is incomplete")
    objects = common / "objects"
    if not objects.is_dir():
        raise WorktreeIsolationError("shared Git object directory is unavailable")
    if not branch_path.is_file():
        # pack-refs prunes the loose ref AND its empty task directory. Updating
        # a ref to the same OID is a Git no-op, so materialize it explicitly.
        # Hold Git's own ref lock while resolving the current tip and durably
        # replacing the loose file; never rewind it to the provisioned base.
        lock_path = branch_path.with_name(branch_path.name + ".lock")
        lock_descriptor = -1
        try:
            branch_path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            lock_descriptor = os.open(
                lock_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600
            )
            current_tip = _resolve_commit(repo_root, expected_ref)
            _atomic_replace_text(branch_path, current_tip + "\n")
        except OSError as exc:
            raise WorktreeIsolationError(
                f"cannot materialize linked worktree branch ref: {exc}"
            ) from exc
        finally:
            if lock_descriptor >= 0:
                os.close(lock_descriptor)
                lock_path.unlink()
    return (
        linked_git_dir,
        objects,
        branch_path.parent,
        reflog_path.parent,
    )


def to_board_task(
    handle: WorktreeHandle,
    *,
    write_paths: Sequence[str] = (),
    read_paths: Sequence[str] = (),
    depends_on: Sequence["board_router.DepEdge"] = (),
    priority: int = 0,
) -> "board_router.BoardTask":
    """Build a Task-2.1 ``BoardTask`` for a provisioned worktree.

    The handle's own worktree root is re-validated as a real, currently
    registered git worktree (never the shared git directory or a path
    inside it) on every call — this rejects fabricated or stale handles
    before they ever reach the scheduler. Any caller-supplied
    ``write_paths`` must equal that validated scope exactly; a mismatch
    (shared git state, a sibling worktree, a relative path, a symlink
    escape, or anything else) is rejected rather than silently trusted,
    since the scheduler treats ``BoardTask.write_paths`` as the claimed
    write scope.

    Attaches read-only claims on every shared git resource class: a
    worktree task may legitimately need to observe shared git state (log,
    diff, fetch info), but mode="read" is the only mode ever declared here
    — writes outside the attempt's commit directories are denied at the OS
    level by ``compile_worktree_profile``, so this is defense-in-depth,
    not the primary enforcement.
    """

    validated_root = worktree_write_scope_paths(handle.worktree_root, handle.repo_root)[0]
    resolved_write_paths = tuple(write_paths) if write_paths else (str(validated_root),)
    for candidate in resolved_write_paths:
        if candidate != str(validated_root):
            raise WorktreeIsolationError(
                f"write path is not the validated worktree scope for {handle.task_id}: "
                f"{candidate!r} != {str(validated_root)!r}"
            )
    resources = tuple(
        board_router.ResourceClaim(
            resource_class=resource_class, target=str(handle.repo_root), mode="read"
        )
        for resource_class in GIT_RESOURCE_CLASSES
    )
    return board_router.BoardTask(
        task_id=handle.task_id,
        write_paths=resolved_write_paths,
        read_paths=tuple(read_paths),
        depends_on=tuple(depends_on),
        resources=resources,
        worktree_root=str(validated_root),
        metadata_complete=True,
        priority=priority,
    )


def compile_worktree_profile(
    worktree_root: Path,
    repo_root: Path,
    *,
    executable_paths: Sequence[Path] = (Path("/bin/sh"), Path("/bin/bash")),
    broker_port: int | None = None,
    commit_handle: WorktreeHandle | None = None,
) -> CompiledProfile:
    """Compile a worktree profile, optionally granting its authenticated commit dirs.

    Ordinary profiles retain the sole worktree write scope. Commit profiles
    require a matching handle and add only ``linked_worktree_commit_write_dirs``.
    """

    scope = worktree_write_scope_paths(worktree_root, repo_root)
    if commit_handle is not None:
        if (
            _canonical_existing(commit_handle.worktree_root, "commit worktree root") != scope[0]
            or _canonical_existing(commit_handle.repo_root, "commit repo root")
            != _canonical_existing(repo_root, "repo root")
        ):
            raise WorktreeIsolationError("commit handle does not match the profile worktree")
        scope += linked_worktree_commit_write_dirs(commit_handle)
    return compile_profile(
        ProfileSpec(
            write_paths=scope,
            executable_paths=tuple(executable_paths),
            broker_port=broker_port,
        )
    )


def assert_write_effect(profile: CompiledProfile, target: Path, *, allowed: bool) -> None:
    """Attempt a real write to ``target`` under ``profile`` and prove the OS effect.

    Mirrors ``launch_hygiene.run_preflight_canary``'s own denial formula
    exactly: denied means non-zero exit, the target was never created or
    modified, and the kernel's own permission-denial text is present.
    """

    target_path = Path(target)
    before_exists = target_path.exists()
    before_state = target_path.stat() if before_exists else None
    completed = run_sanitized(
        ["/bin/sh", "-c", 'printf probe-write >> "$1"', "sh", str(target_path)],
        env={"PATH": "/usr/bin:/bin:/usr/sbin:/sbin", "LC_ALL": "C"},
        cwd=target_path.parent if target_path.parent.exists() else Path("/"),
        timeout=5,
        profile=profile,
    )
    after_exists = target_path.exists()
    unchanged = before_exists == after_exists and (
        not after_exists or (before_state is not None and target_path.stat().st_mtime_ns == before_state.st_mtime_ns)
    )
    if allowed:
        if completed.returncode != 0 or not after_exists:
            raise WorktreeIsolationError(
                f"expected write to be allowed but it was denied: {target_path}: {completed.stderr.strip()}"
            )
    else:
        denied = completed.returncode != 0 and unchanged and "Operation not permitted" in completed.stderr
        if not denied:
            raise WorktreeIsolationError(
                f"expected write to be DENIED but it was not: {target_path}: "
                f"rc={completed.returncode} unchanged={unchanged} stderr={completed.stderr.strip()!r}"
            )


__all__ = [
    "GIT_RESOURCE_CLASSES",
    "WorktreeIsolationError",
    "WorktreeHandle",
    "WorktreeIntegrationReceipt",
    "AttemptEvidenceReceipt",
    "EVIDENCE_SELECTION_POLICY",
    "EVIDENCE_MAX_UNTRACKED_FILES",
    "EVIDENCE_MAX_UNTRACKED_FILE_BYTES",
    "EVIDENCE_MAX_UNTRACKED_TOTAL_BYTES",
    "WorktreePool",
    "git_common_dir",
    "worktree_write_scope_paths",
    "scan_cbse_artifacts",
    "freeze_delete_authorization",
    "preserve_terminal_evidence",
    "integrate_worktree_commits",
    "linked_worktree_commit_write_dirs",
    "to_board_task",
    "compile_worktree_profile",
    "assert_write_effect",
]
