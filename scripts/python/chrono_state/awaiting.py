"""Add and clear one line in ``_state/chrono/awaiting-operator.md``.

The file is the list of questions Chrono is waiting on the owner to answer, one
line each: ``- <UTC stamp> | <question> | <where it was asked>``. The status bar
(``bin/vs-needs-you-segment.sh``) counts those lines. Chrono used to rewrite the
whole file with a Python heredoc for every add and every answer (313 times in 30
days); ``bin/awaiting-operator.sh`` is the one-line replacement.
"""

from __future__ import annotations

import argparse
import fcntl
import os
from pathlib import Path
import re
import sys
import tempfile
from datetime import datetime, timezone

AWAITING_REL = Path("_state/chrono/awaiting-operator.md")
# The UTC forms bin/vs-needs-you-segment.sh counts: what it counts can be cleared.
_STAMP_RE = re.compile(r"^-\s+(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|\+00:00))\s*\|")


class AwaitingRefused(ValueError):
    """The request cannot be applied; the file is unchanged."""


def _field(value: str, name: str) -> str:
    flat = " ".join(str(value).replace("|", "/").split())
    if not flat:
        raise AwaitingRefused(f"{name} must not be empty")
    return flat


def _path(root: Path | str | None) -> Path:
    base = Path(root) if root is not None else Path(os.environ.get("VAULT_ROOT", "."))
    return base / AWAITING_REL


class _Locked:
    def __init__(self, path: Path) -> None:
        self.path = path

    def __enter__(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.handle = open(self.path.parent / ".awaiting-operator.lock", "w")
        fcntl.flock(self.handle, fcntl.LOCK_EX)
        return self

    def __exit__(self, *exc) -> None:
        fcntl.flock(self.handle, fcntl.LOCK_UN)
        self.handle.close()


def add(question: str, where: str, *, root: Path | str | None = None, now: datetime | None = None) -> str:
    """Append one line and return it."""
    q = _field(question, "question")
    w = _field(where, "where")
    stamp = (now or datetime.now(timezone.utc)).strftime("%Y-%m-%dT%H:%M:%SZ")
    line = f"- {stamp} | {q} | {w}"
    path = _path(root)
    with _Locked(path):
        existing = path.read_text(encoding="utf-8") if path.exists() else ""
        if existing and not existing.endswith("\n"):
            existing += "\n"
        _replace(path, existing + line + "\n")
    return line


def clear(needle: str, *, root: Path | str | None = None) -> str:
    """Remove the one entry whose line contains ``needle`` (text or UTC stamp); return it."""
    needle = " ".join(str(needle).split())
    if not needle:
        raise AwaitingRefused("say which entry: part of its question, or its UTC stamp")
    path = _path(root)
    with _Locked(path):
        if not path.exists():
            raise AwaitingRefused(f"no entry matches {needle!r}: {path} does not exist")
        lines = path.read_text(encoding="utf-8").splitlines()
        hits = [
            index for index, line in enumerate(lines)
            if _STAMP_RE.match(line) and needle in line
        ]
        if not hits:
            raise AwaitingRefused(f"no entry matches {needle!r}")
        if len(hits) > 1:
            stamps = ", ".join(_STAMP_RE.match(lines[i])[1] for i in hits)
            raise AwaitingRefused(
                f"{len(hits)} entries match {needle!r} ({stamps}); give more of the "
                "question, or the UTC stamp"
            )
        removed = lines.pop(hits[0])
        _replace(path, "".join(f"{line}\n" for line in lines))
    return removed


def _replace(path: Path, text: str) -> None:
    descriptor, temporary = tempfile.mkstemp(dir=path.parent, prefix=".awaiting-")
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    except BaseException:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="awaiting-operator.sh", description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    add_parser = sub.add_parser("add", help="append one question")
    add_parser.add_argument("question")
    add_parser.add_argument("where", help="where it was asked, e.g. 'chat, 2026-12-23'")
    clear_parser = sub.add_parser("clear", help="remove the one answered question")
    clear_parser.add_argument("match", help="part of the question, or its UTC stamp")
    sub.add_parser("list", help="print the open questions")
    parser.add_argument("--root", type=Path, default=None)
    args = parser.parse_args(argv)
    try:
        if args.command == "add":
            print(f"added: {add(args.question, args.where, root=args.root)}")
        elif args.command == "clear":
            print(f"cleared 1: {clear(args.match, root=args.root)}")
        else:
            path = _path(args.root)
            if path.exists():
                sys.stdout.write(path.read_text(encoding="utf-8"))
    except AwaitingRefused as exc:
        print(f"awaiting-operator ERROR: {exc}", file=sys.stderr)
        return 3
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
