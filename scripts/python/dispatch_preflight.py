#!/usr/bin/env python3
"""Mandatory, packet-bound checks immediately before board host admission.

Packet selection, review and verification checks are shared with the launch builder.
"""

from __future__ import annotations

import argparse
from collections import Counter, deque
from dataclasses import dataclass
import hashlib
import hmac
import json
from pathlib import Path, PurePosixPath
import re
import subprocess
import sys
from typing import Any, Mapping, Sequence
import unicodedata

import board_process_truth as process_truth
import dispatch_context_builder as context_builder


VERDICT_SCHEMA = "dispatch-preflight/v1"
ACK_FIELD = "dispatch_preflight_ack"
OWNER_MISMATCH = "owner_mismatch"
DIRTY_WRITE_SCOPE = "dirty_write_scope"
COUPLED_HASH_PIN = "coupled_hash_pin"
ADVISORY_SCAN_FAILED = "advisory_scan_failed"
KNOWN_ACKS = frozenset({OWNER_MISMATCH})
RECENT_DISPATCH_WINDOW = 50

EXIT_PASS = 0
EXIT_INTERNAL = 2
EXIT_REFUSE = 3
EXIT_ACK_REQUIRED = 4


class ExactContractViolation(ValueError):
    """The final packet contradicts a deterministic dispatch contract."""


@dataclass(frozen=True)
class PacketContract:
    fields: Mapping[str, str]
    body: str
    task_id: str
    specialist: str
    to_model: str
    write_scope: tuple[str, ...]
    route: Mapping[str, Any]
    assembled_prompt_bytes: int


@dataclass(frozen=True)
class PreflightVerdict:
    packet_sha256: str
    task_id: str
    decision: str
    refusals: tuple[Mapping[str, Any], ...] = ()
    warnings: tuple[Mapping[str, Any], ...] = ()
    informational: tuple[Mapping[str, Any], ...] = ()
    warning_set_sha256: str | None = None
    ack_sha256: str | None = None

    @property
    def exit_code(self) -> int:
        if self.decision == "deny":
            return EXIT_REFUSE
        if self.decision == "needs_ack":
            return EXIT_ACK_REQUIRED
        return EXIT_PASS

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema": VERDICT_SCHEMA,
            "packet_sha256": self.packet_sha256,
            "task_id": self.task_id,
            "decision": self.decision,
            "refusals": list(self.refusals),
            "warnings": list(self.warnings),
            "informational": list(self.informational),
            "warning_set_sha256": self.warning_set_sha256,
            "ack_sha256": self.ack_sha256,
        }


def _field(fields: Mapping[str, str], name: str) -> str:
    return context_builder._unquote(fields.get(name, ""))  # noqa: SLF001


def has_explanatory_override_reason(value: str) -> bool:
    """Require letters; reject decorated and common look-alike forms of 'none'.

    Validation only: retain the original reason in the packet. No minimum word
    length or ASCII-only rule, so brief and non-English explanations still work.
    Both preflight and the shell override guard use this predicate.
    """
    normalized = unicodedata.normalize("NFKD", value).casefold()
    # Compatibility forms fold above; Greek/Cyrillic confusables need an explicit
    # mapping. Ignore punctuation, spaces, combining marks and invisible padding.
    letters = "".join(character for character in normalized if character.isalpha())
    letters = letters.translate(str.maketrans({
        "п": "n", "ν": "n", "η": "n", "о": "o", "ο": "o", "е": "e", "ε": "e",
    }))
    return bool(letters) and letters != "none"


def _parse_acknowledgements(raw: str) -> frozenset[str]:
    raw = raw.strip()
    if not raw:
        return frozenset()
    if not raw.startswith("[") or not raw.endswith("]"):
        raise ExactContractViolation(f"{ACK_FIELD} must be a YAML inline list")
    inner = raw[1:-1].strip()
    if not inner:
        return frozenset()
    acknowledgements = []
    for item in inner.split(","):
        value = item.strip().strip("'\"")
        if not re.fullmatch(r"[a-z][a-z0-9_]*", value):
            raise ExactContractViolation(
                f"{ACK_FIELD} contains an invalid acknowledgement: {value!r}"
            )
        acknowledgements.append(value)
    if len(acknowledgements) != len(set(acknowledgements)):
        raise ExactContractViolation(f"{ACK_FIELD} contains duplicate entries")
    unknown = sorted(set(acknowledgements) - KNOWN_ACKS)
    if unknown:
        raise ExactContractViolation(
            f"{ACK_FIELD} contains unknown acknowledgement(s): {', '.join(unknown)}"
        )
    return frozenset(acknowledgements)


def _contains(scope: str, target: str) -> bool:
    scope_path = PurePosixPath(scope)
    target_path = PurePosixPath(target)
    return scope_path == target_path or scope_path in target_path.parents


def _role_path(repo_root: Path, row: Mapping[str, str]) -> Path:
    if row.get("source_namespace") != "shared":
        raise ExactContractViolation("work type briefs must use the shared namespace")
    path = repo_root / "shared" / "specialists" / f"{row['specialist']}.md"
    if not path.is_file():
        raise ExactContractViolation(
            f"canonical specialist brief is unavailable: {path}"
        )
    return path


def _validate_contract(
    repo_root: Path,
    fields: Mapping[str, str],
    body: str,
    packet_text: str,
) -> PacketContract:
    # Delegated, not restated: a copy here could drift from the layer that gates.
    fields = context_builder.resolve_dispatch_fields(fields)
    work_binding = context_builder.resolve_work_repo(repo_root, fields)
    write_scope = context_builder.parse_scope(
        fields.get("write_scope", ""), field="write_scope"
    )
    if not work_binding and any(PurePosixPath(path).parts[:1] == ("media",) for path in write_scope):
        raise ExactContractViolation(
            "media/ write_scope requires an external work_repo. "
            "Dispatch with WORK_REPO=/path/to/your/project"
        )
    task_id = _field(fields, "id")
    specialist = _field(fields, "specialist")
    to_model = _field(fields, "to_model")
    if not context_builder.TASK_RE.fullmatch(task_id):
        raise ExactContractViolation("task id is invalid")
    try:
        lane = context_builder.MODEL_TO_LANE[to_model]
    except KeyError as exc:
        raise ExactContractViolation(f"unsupported to_model: {to_model!r}") from exc

    context_builder.require_packet_fields(fields)
    row = context_builder._runtime_row(repo_root, specialist)  # noqa: SLF001
    namespace = _field(fields, "source_namespace")
    if row.get("source_namespace") != namespace:
        raise ExactContractViolation("packet namespace does not match runtime map")
    try:
        context_builder.require_second_opinion(row, fields)
    except context_builder.DispatchContextError as exc:
        raise ExactContractViolation(str(exc)) from exc
    override_reason = _field(fields, "model_override_reason").strip().lower()
    if lane != row.get("primary_lane") and not has_explanatory_override_reason(override_reason):
        raise ExactContractViolation(
            "packet lane differs from the runtime-map primary without a non-placeholder "
            "model_override_reason (empty, punctuation-only or a look-alike of none is not a reason)"
        )

    # These calls bind the packet to the selected runtime/profile registries and
    # prove that its canonical role exists. They intentionally do not probe a
    # lane executable; host admission and trusted-context build own that gate.
    profile_id = context_builder.packet_profile_id(repo_root, row, lane, fields)
    profile = context_builder._profile_row(  # noqa: SLF001
        repo_root, lane=lane, profile_id=profile_id
    )
    _role_path(repo_root, row)

    return_artifact = context_builder._safe_relative(  # noqa: SLF001
        fields.get("return_artifact", ""), field="return_artifact"
    )
    if return_artifact and write_scope and not any(
        _contains(scope, return_artifact) for scope in write_scope
    ):
        raise ExactContractViolation("return_artifact is outside packet write_scope")

    contract = context_builder.validate_verification_contract(fields)
    if contract.get("run_id") != _field(fields, "run_id") or contract.get(
        "mode"
    ) != _field(fields, "mode"):
        raise ExactContractViolation("verification contract run/mode mismatch")

    memory_aperture, _memory_focus = context_builder.packet_memory_contract(fields)
    prompt = context_builder.assemble_trusted_launch_prompt(
        packet_text,
        task_id=task_id,
        attempt_id="d-" + "0" * 32,
        generation=1,
        memory_aperture=memory_aperture,
    )
    prompt_bytes = len(prompt.encode("utf-8"))
    if prompt_bytes > context_builder.TRUSTED_LAUNCH_PROMPT_LIMIT:
        raise ExactContractViolation("task packet is too large for trusted launch prompt")

    return PacketContract(
        fields,
        body,
        task_id,
        specialist,
        to_model,
        write_scope,
        {
            "profile_id": profile_id,
            "registry_model": profile["model_id"],
            "effective_model": profile["model_id"],
            "review_lane": context_builder.MODEL_TO_LANE.get(
                _field(fields, "review_model"), _field(fields, "review_model") or "none"
            ),
            "model_override": lane != row.get("primary_lane") or (
                profile_id != context_builder._selected_profile(  # noqa: SLF001
                    row, lane, route_tier=context_builder.packet_route_tier(fields)
                )
            ),
            **(
                {"route_profile": context_builder.packet_route_profile(fields)}
                if "route_profile" in fields else {}
            ),
            **({"speed_line": line} if (line := context_builder.speed_line(repo_root, row, lane, fields)) else {}),
        },
        prompt_bytes,
    )


class GitProbeError(RuntimeError):
    """git could not answer -- distinct from git answering "nothing"."""


def _git_paths(repo_root: Path, *arguments: str) -> tuple[str, ...]:
    """Paths from a git query, or raise if the query never ran.

    Swallowing failures here made a scan that could not run look exactly like a
    scan that found nothing, so `_write_scope_advisories` returned `()` and the
    caller read that as "clean". `_scan_failed_advisory` was written to prevent
    precisely that, but it sits one level up and never saw these errors -- its
    tests inject RuntimeError, which this function does not catch. Raising lets
    the real failures reach it. The scan stays FAIL-OPEN (the advisory never
    gates dispatch); it stops being fail-SILENT.
    """
    try:
        result = subprocess.run(
            ("git", "-C", str(repo_root), *arguments),
            check=False,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=3,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise GitProbeError(f"git {arguments[0]} did not run: {exc}") from exc
    if result.returncode:
        # `git grep` exits 1 for "no matches" -- a real answer, not a failure
        # (measured). Every other nonzero exit means the query did not run:
        # `ls-files` exits 128 outside a repository, for instance.
        if arguments[:1] == ("grep",) and result.returncode == 1:
            return ()
        raise GitProbeError(
            f"git {arguments[0]} failed with exit {result.returncode}"
        )
    return tuple(
        item.decode("utf-8", "surrogateescape")
        for item in result.stdout.split(b"\0")
        if item
    )


def _write_scope_advisories(
    repo_root: Path, fields: Mapping[str, str], body: str
) -> tuple[Mapping[str, Any], ...]:
    """Return fail-open authoring diagnostics; these must never gate dispatch."""
    try:
        work_binding = context_builder.resolve_work_repo(repo_root, fields)
        if work_binding:
            repo_root = work_binding[0]
        write_scope = context_builder.parse_scope(
            fields.get("write_scope", ""), field="write_scope"
        )
        warnings: list[Mapping[str, Any]] = []
        tracked_paths = _git_paths(repo_root, "ls-files", "-z")
        for source in sorted(set(write_scope) & set(tracked_paths)):
            digest = hashlib.sha256((repo_root / source).read_bytes()).hexdigest()
            pins = _git_paths(repo_root, "grep", "-lz", digest, "--")
            missing = tuple(
                path for path in pins
                if not any(_contains(scope, path) for scope in write_scope)
            )
            if missing:
                sample = ", ".join(missing[:3])
                warnings.append({
                    "code": COUPLED_HASH_PIN, "gate": "advisory", "blocking": False,
                    "message": f"{source} hash is pinned outside write_scope by "
                    f"{len(missing)} tracked path(s) (sample: {sample})",
                    "source_path": source, "missing_count": len(missing),
                    "paths": list(missing[:10]),
                })

        dirty = set()
        if write_scope:
            dirty.update(
                _git_paths(
                    repo_root, "diff", "--name-only", "-z", "--", *write_scope
                )
            )
            dirty.update(
                _git_paths(
                    repo_root,
                    "diff",
                    "--cached",
                    "--name-only",
                    "-z",
                    "--",
                    *write_scope,
                )
            )
        if dirty:
            warnings.append(
                {
                    "code": DIRTY_WRITE_SCOPE,
                    "gate": "advisory",
                    "blocking": False,
                    "message": "tracked main-checkout changes already overlap write_scope",
                    "paths": sorted(dirty),
                }
            )
        return tuple(warnings)
    except Exception as exc:  # Fail-open, including future drift -- but not silent.
        return (_scan_failed_advisory(exc),)


def _scan_failed_advisory(exc: BaseException) -> Mapping[str, Any]:
    """Loud marker: the scan did not finish, so its silence proves nothing.

    Returning `()` said "scanned, no warnings" about a scan that never ran,
    making a broken packet the cleanest-looking packet on the board. Shaped as
    an advisory on purpose -- no `required_ack`, not blocking -- so it reports
    the blind spot without becoming the gate these diagnostics may not be.
    """
    return {
        "code": ADVISORY_SCAN_FAILED,
        "gate": "advisory",
        "blocking": False,
        "message": (
            f"authoring advisories could not be computed ({type(exc).__name__}: "
            f"{exc}); an empty warning list below is not evidence of a clean packet"
        ),
    }


def authoring_warnings(repo_root: Path, packet: Path) -> tuple[Mapping[str, Any], ...]:
    try:
        fields, body = context_builder._parse_task_text(  # noqa: SLF001
            Path(packet).read_text(encoding="utf-8")
        )
        root = Path(repo_root).resolve(strict=True)
    except Exception as exc:  # Unparsable packet: a scan that could not run.
        return (_scan_failed_advisory(exc),)
    return _write_scope_advisories(root, fields, body)


def _concentration_information(
    repo_root: Path, contract: PacketContract
) -> Mapping[str, Any]:
    path = repo_root / "_state" / "dispatch-log.jsonl"
    recent: deque[str] = deque(maxlen=RECENT_DISPATCH_WINDOW)
    try:
        with path.open(encoding="utf-8") as stream:
            for line in stream:
                if line.strip():
                    recent.append(line)
    except OSError:
        return {
            "code": "recent_dispatch_concentration",
            "gate": "informational",
            "available": False,
            "note": "dispatch log unavailable; concentration never changes verdict",
        }

    records = []
    malformed = 0
    for line in recent:
        try:
            value = json.loads(line)
        except (json.JSONDecodeError, TypeError):
            malformed += 1
            continue
        if isinstance(value, dict):
            records.append(value)
        else:
            malformed += 1
    specialist_counts = Counter(str(item.get("specialist", "")) for item in records)
    lane_counts = Counter(str(item.get("model_lane", "")) for item in records)
    return {
        "code": "recent_dispatch_concentration",
        "gate": "informational",
        "available": True,
        "window_records": len(records),
        "malformed_records": malformed,
        "selected_specialist_count": specialist_counts[contract.specialist],
        "selected_model_lane_count": lane_counts[contract.to_model],
        "note": (
            "raw counts contain neither task shape nor eligible-owner set and "
            "never change this verdict"
        ),
    }


def evaluate_packet(repo_root: Path, packet: Path) -> PreflightVerdict:
    repo_root = Path(repo_root).resolve(strict=True)
    raw = Path(packet).read_bytes()
    packet_sha256 = hashlib.sha256(raw).hexdigest()
    task_id = ""
    try:
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise ExactContractViolation(f"task packet is not valid UTF-8: {exc}") from exc
        fields, body = context_builder._parse_task_text(text)  # noqa: SLF001
        task_id = _field(fields, "id")
        acknowledgements = _parse_acknowledgements(fields.get(ACK_FIELD, ""))
        contract = _validate_contract(repo_root, fields, body, text)
        warnings = _write_scope_advisories(repo_root, fields, body)
    except (context_builder.DispatchContextError, ExactContractViolation, OSError) as exc:
        return PreflightVerdict(
            packet_sha256=packet_sha256,
            task_id=task_id,
            decision="deny",
            refusals=(
                {
                    "code": "exact_contract_violation",
                    "message": str(exc),
                },
            ),
        )

    informational = [
        {"code": "route_resolution", "gate": "required", **contract.route},
        {
            "code": "trusted_launch_prompt",
            "gate": "required",
            "assembled_prompt_bytes": contract.assembled_prompt_bytes,
            "assembled_prompt_limit": context_builder.TRUSTED_LAUNCH_PROMPT_LIMIT,
        },
        _concentration_information(repo_root, contract),
    ]
    unused = sorted(acknowledgements - {item["code"] for item in warnings})
    if unused:
        informational.append(
            {
                "code": "unused_preflight_acknowledgement",
                "gate": "informational",
                "acknowledgements": unused,
            }
        )

    return PreflightVerdict(
        packet_sha256=packet_sha256,
        task_id=contract.task_id,
        decision="allow",
        warnings=warnings,
        informational=tuple(informational),
    )


def verdict_matches_packet(
    verdict: PreflightVerdict | Mapping[str, Any], packet: Path
) -> bool:
    declared = (
        verdict.packet_sha256
        if isinstance(verdict, PreflightVerdict)
        else verdict.get("packet_sha256")
    )
    if not isinstance(declared, str) or not process_truth.SHA256.fullmatch(declared):
        return False
    try:
        actual = hashlib.sha256(Path(packet).read_bytes()).hexdigest()
    except OSError:
        return False
    return hmac.compare_digest(declared, actual)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo-root", required=True, type=Path)
    parser.add_argument("--packet", required=True, type=Path)
    parser.add_argument("--authoring-warnings-only", action="store_true")
    return parser


def _print_advisories(warnings: Sequence[Mapping[str, Any]]) -> None:
    for warning in warnings:
        try:
            if warning.get("gate") == "advisory":
                print(
                    f"dispatch preflight warning [{warning['code']}]: "
                    f"{warning['message']}",
                    file=sys.stderr,
                )
        except Exception:
            continue


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    if args.authoring_warnings_only:
        _print_advisories(authoring_warnings(args.repo_root, args.packet))
        return EXIT_PASS
    try:
        verdict = evaluate_packet(args.repo_root.resolve(strict=True), args.packet)
    except OSError as exc:
        print(f"dispatch preflight internal error: {exc}", file=sys.stderr)
        return EXIT_INTERNAL
    _print_advisories(verdict.warnings)
    for item in verdict.informational:
        if item.get("speed_line"):  # stdout is the machine's; the sender reads stderr
            print(item["speed_line"], file=sys.stderr)
    print(
        json.dumps(
            verdict.as_dict(), sort_keys=True, separators=(",", ":"), ensure_ascii=False
        )
    )
    return verdict.exit_code


if __name__ == "__main__":
    raise SystemExit(main())
