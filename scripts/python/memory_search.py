#!/usr/bin/env python3
"""One ranked keyword search over Chrono's private notes, decisions.jsonl and the vault notes.

    bin/memory-search [--source private|decisions|vault] [--limit N] [--json] WORDS...
    bin/memory-search --check-index
    bin/memory-search --rebuild

What it searches (each is a plain folder or file; nothing else is read):
  private     every *.md note in the auto-memory folder, except MEMORY.md,
              MEMORY-*.md and index-older.md.   $MEMORY_NOTES_DIR, else
              ~/.claude/projects/<repo path with every non-letter/digit as "-">/memory
  decisions   _state/chrono/decisions.jsonl under $VAULT_ROOT, one row each
  vault       every *.md under notes, Chrono/taste, Chrono/tools and Chrono/guides
              in $CHRONO_VAULT_ROOT (default ~/Obsidian-Chrono); a folder that
              does not exist yet is skipped

How it ranks: SQLite full-text (FTS5, porter stemming), the words OR-ed together,
SQLite's own bm25 score, nothing added. Common filler words are dropped from the
query. The search file (_state/chrono/memory-search.db) is built from the files
and rebuilt by itself when any of them changes; deleting it is always safe. It
repeats private notes, so the file and its folder are kept owner-only (0600, 0700).

Output, one block per source that has a match, best first, at most --limit
(default 3) results per source:

    == private: 2 shown of 7 matched ==
    1. feedback_oven_door_sticks.md  <title, 90 characters>
       <snippet, matches in [brackets]>
       /full/path/to/the/file.md
    == decisions: ... ==
    1. DEC-0123456789ab  2026-12-01  <statement, 90 characters>  [REPLACED by DEC-...]
       <snippet>
    (a decision that replaces another also shows [replaces DEC-...]; a vault note
    marked restricted shows [RESTRICTED]: nothing from it goes to a worker)

--json prints one list instead: {rank, source, id, title, snippet, path, status,
timestamp, replaced_by, replaces, restricted}. Exit 0 when something matched, 1 when
nothing did ("no match"), 2 for a usage problem or when CHRONO_VAULT_CLEARANCE
is not "restricted" (the vault notes include restricted ones).

--check-index lists private notes that neither MEMORY.md nor index-older.md
links ("unlisted: <file>") and links to files that do not exist ("dangling:
<file>"); exit 0 only when both lists are empty.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
import sys
import time

SOURCES = ("private", "decisions", "vault")
VAULT_FOLDERS = ("notes", "Chrono/taste", "Chrono/tools", "Chrono/guides")
INDEX_FILES = ("MEMORY.md", "index-older.md")
DEFAULT_LIMIT = 3
STOP = frozenset(
    "a an and are as at be by can could did do does for from how i in is it of on or should "
    "that the this to use was we were what when where which who why will with would you about "
    "there any up so than then them they their his he she our us me my not no yes if but also "
    "just into out over much many all one two".split()
)
TERM_RE = re.compile(r"\w+(?:[.+/$'-]\w+)*")
LINK_RE = re.compile(r"\]\(([^)/\s]+\.md)\)")


def vault_root(env=os.environ) -> Path:
    return Path(env.get("VAULT_ROOT") or ".").resolve()


def notes_dir(env=os.environ) -> Path:
    if env.get("MEMORY_NOTES_DIR"):
        return Path(env["MEMORY_NOTES_DIR"])
    project = re.sub(r"[^A-Za-z0-9]", "-", str(vault_root(env)))
    return Path.home() / ".claude" / "projects" / project / "memory"


def decisions_file(env=os.environ) -> Path:
    return vault_root(env) / "_state" / "chrono" / "decisions.jsonl"


def vault_notes_dirs(env=os.environ) -> list[Path]:
    base = Path(env.get("CHRONO_VAULT_ROOT") or Path.home() / "Obsidian-Chrono")
    return [base / name for name in VAULT_FOLDERS]


def db_path(env=os.environ) -> Path:
    return vault_root(env) / "_state" / "chrono" / "memory-search.db"


def private_note_files(folder: Path) -> list[Path]:
    if not folder.is_dir():
        return []
    return sorted(
        path for path in folder.glob("*.md")
        if path.name not in INDEX_FILES and not path.name.startswith("MEMORY")
    )


def vault_note_files(folders: list[Path]) -> list[Path]:
    return [path for folder in folders if folder.is_dir() for path in sorted(folder.rglob("*.md"))]


def front_matter(text: str) -> tuple[dict[str, str], str]:
    """Top-level `key: value` lines of a leading --- block, and the text after it."""
    if not text.startswith("---\n"):
        return {}, text
    end = text.find("\n---", 4)
    if end < 0:
        return {}, text
    fields: dict[str, str] = {}
    for line in text[4:end].splitlines():
        if ":" in line and not line.startswith((" ", "\t")):
            key, value = line.split(":", 1)
            fields[key.strip()] = value.strip().strip('"')
    return fields, text[end + 4:]


def signature(env=os.environ) -> str:
    """Names, sizes and times of every source file; any edit changes it."""
    # Change this word when _fill stores something new, or an old search file keeps answering.
    digest = hashlib.sha256(b"restricted\n")
    paths = [*private_note_files(notes_dir(env)), *vault_note_files(vault_notes_dirs(env))]
    decisions = decisions_file(env)
    if decisions.is_file():
        paths.append(decisions)
    for path in paths:
        try:
            stat = path.stat()
        except FileNotFoundError:  # deleted a moment ago, or a link that points nowhere
            continue
        digest.update(f"{path}:{stat.st_mtime_ns}:{stat.st_size}\n".encode())
    return digest.hexdigest()


def _read(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except FileNotFoundError:  # deleted a moment ago, or a link that points nowhere
        return None


def collect(env=os.environ):
    """Yield (source, doc_id, title, body, path, extra) for every searchable item."""
    for path in private_note_files(notes_dir(env)):
        if (text := _read(path)) is None:
            continue
        fields, body = front_matter(text)
        title = path.stem.replace("_", " ") + " | " + fields.get("description", "")
        yield "private", path.name, title, body.strip(), str(path), {"display": fields.get("description", "")}
    decisions = decisions_file(env)
    rows = []
    if decisions.is_file():
        for line in decisions.read_text(encoding="utf-8", errors="replace").splitlines():
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if isinstance(row, dict) and isinstance(row.get("decision_id"), str):
                rows.append(row)
    # Marking an older decision writes the newer one down again: the last line of an id counts.
    rows = list({row["decision_id"]: row for row in rows}.values())
    replaced_by: dict[str, str] = {}
    for row in rows:
        for old in _id_list(row.get("supersedes")):
            replaced_by[old] = row["decision_id"]
    for row in rows:
        did = row["decision_id"]
        scope = _id_list(row.get("scope"))
        statement = str(row.get("statement", ""))
        extra = {
            "status": row.get("status"),
            "timestamp": str(row.get("timestamp", ""))[:10],
            "replaced_by": replaced_by.get(did),
            "replaces": _id_list(row.get("supersedes")),
        }
        yield "decisions", did, statement, " ".join([statement, *scope]), str(decisions), extra
    for path in vault_note_files(vault_notes_dirs(env)):
        if (text := _read(path)) is None:
            continue
        fields, _ = front_matter(text)
        extra = {
            "status": fields.get("status"),
            "replaced_by": None if fields.get("superseded_by") in (None, "", "null") else fields["superseded_by"],
            "restricted": fields.get("sensitivity") == "restricted",
        }
        yield "vault", fields.get("id") or path.stem, fields.get("title", path.stem), text, str(path), extra


def _id_list(value) -> list[str]:
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, list):
        return []
    return [item for item in value if isinstance(item, str) and item.strip()]


def owner_only(path: Path) -> None:
    """Make the folder, and take away the rights others have on it and on the search file."""
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    for item, mode in ((path.parent, 0o700), (path, 0o600)):
        if item.exists() and stat.S_IMODE(item.stat().st_mode) != mode:
            item.chmod(mode)


def build(path: Path, env=os.environ) -> None:
    owner_only(path)
    temp = path.with_name(path.name + f".tmp{os.getpid()}")
    temp.unlink(missing_ok=True)
    # A search that was stopped halfway leaves a copy of the notes behind.
    for old in path.parent.glob(path.name + ".tmp*"):
        if time.time() - old.stat().st_mtime > 600:
            old.unlink(missing_ok=True)
    try:
        _fill(temp, env)
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def _fill(temp: Path, env) -> None:
    # SQLite would create the file readable by all; it keeps the rights of one that exists.
    os.close(os.open(temp, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
    connection = sqlite3.connect(temp)
    connection.execute("create table meta(k text primary key, v text)")
    connection.execute(
        "create virtual table t using fts5(title, body, source unindexed, doc_id unindexed, "
        "path unindexed, extra unindexed, tokenize='porter unicode61')"
    )
    stamp = signature(env)
    connection.executemany(
        "insert into t(title, body, source, doc_id, path, extra) values (?,?,?,?,?,?)",
        ((title, body, source, doc_id, file, json.dumps(extra))
         for source, doc_id, title, body, file, extra in collect(env)),
    )
    connection.execute("insert into meta values ('signature', ?)", (stamp,))
    connection.commit()
    connection.close()


def connect(env=os.environ, force: bool = False) -> sqlite3.Connection:
    path = db_path(env)
    owner_only(path)
    if not force and path.is_file():
        try:
            connection = sqlite3.connect(path)
            row = connection.execute("select v from meta where k='signature'").fetchone()
            if row and row[0] == signature(env):
                return connection
            connection.close()
        except sqlite3.DatabaseError:
            pass
    build(path, env)
    return sqlite3.connect(path)


def query_terms(text: str) -> list[str]:
    terms: list[str] = []
    for token in TERM_RE.findall(text):
        lowered = token.lower()
        if lowered not in terms:
            terms.append(lowered)
    kept = [term for term in terms if term not in STOP]
    return (kept or terms)[:30]


def search(connection: sqlite3.Connection, words: str, source: str, limit: int) -> tuple[list[dict], int]:
    terms = query_terms(words)
    if not terms:
        return [], 0
    match = " OR ".join('"%s"' % term.replace('"', "") for term in terms)
    matched = connection.execute(
        "select count(*) from t where t match ? and source = ?", (match, source)
    ).fetchone()[0]
    rows = connection.execute(
        "select doc_id, title, snippet(t, -1, '[', ']', '...', 24), path, extra "
        "from t where t match ? and source = ? order by bm25(t) limit ?",
        (match, source, limit),
    ).fetchall()
    results = []
    for rank, (doc_id, title, snippet, path, extra) in enumerate(rows, 1):
        info = json.loads(extra)
        results.append({
            "rank": rank, "source": source, "id": doc_id, "title": info.get("display", title),
            "snippet": " ".join(snippet.split()), "path": path,
            "status": info.get("status"), "timestamp": info.get("timestamp"),
            "replaced_by": info.get("replaced_by"), "replaces": info.get("replaces", []),
            "restricted": info.get("restricted", False),
        })
    return results, matched


def render(source: str, results: list[dict], matched: int) -> list[str]:
    lines = [f"== {source}: {len(results)} shown of {matched} matched =="]
    for item in results:
        head = f"{item['rank']}. {item['id']}"
        title = " ".join(item["title"].split())[:90]
        if source == "decisions":
            head += f"  {item['timestamp']}  {title}"
        elif title:
            head += f"  {title}"
        if item["replaced_by"]:
            head += f"  [REPLACED by {item['replaced_by']}]"
        if item["replaces"]:
            head += f"  [replaces {', '.join(item['replaces'])}]"
        if item["restricted"]:
            head += "  [RESTRICTED]"
        lines.append(head)
        lines.append(f"   {item['snippet'][:240]}")
        if source != "decisions":
            lines.append(f"   {item['path']}")
    return lines


def check_index(env=os.environ) -> int:
    folder = notes_dir(env)
    notes = {path.name for path in private_note_files(folder)}
    listed: set[str] = set()
    for name in INDEX_FILES:
        index = folder / name
        if index.is_file():
            listed |= set(LINK_RE.findall(index.read_text(encoding="utf-8", errors="replace")))
    unlisted = sorted(notes - listed)
    dangling = sorted(name for name in listed - notes if not (folder / name).is_file())
    for name in unlisted:
        print(f"unlisted: {name}")
    for name in dangling:
        print(f"dangling: {name}")
    if unlisted or dangling:
        print(f"index incomplete: {len(unlisted)} unlisted, {len(dangling)} dangling, "
              f"{len(notes)} notes in {folder}")
        return 1
    print(f"index complete: {len(notes)} notes listed")
    return 0


def main(argv: list[str] | None = None, env=os.environ) -> int:
    parser = argparse.ArgumentParser(prog="memory-search", description=__doc__.split("\n\n")[0])
    parser.add_argument("words", nargs="*", help="what to look for")
    parser.add_argument("--source", choices=SOURCES, help="search one source only")
    parser.add_argument("--limit", type=int, default=DEFAULT_LIMIT, help="results per source (default 3, at most 20)")
    parser.add_argument("--json", action="store_true", help="print one JSON list")
    parser.add_argument("--check-index", action="store_true", help="every private note is listed in the index")
    parser.add_argument("--rebuild", action="store_true", help="build the search file again")
    args = parser.parse_args(argv)
    if env.get("CHRONO_VAULT_CLEARANCE") != "restricted":
        print("memory-search: refused; the vault notes include restricted ones and "
              "CHRONO_VAULT_CLEARANCE is not 'restricted' (it is set in the Chrono pane)", file=sys.stderr)
        return 2
    if args.check_index:
        return check_index(env)
    if not 1 <= args.limit <= 20:
        parser.error("--limit must be between 1 and 20")
    if args.rebuild:
        build(db_path(env), env)
        if not args.words:
            print(f"rebuilt {db_path(env)}")
            return 0
    if not args.words:
        parser.error("give the words to look for")
    connection = connect(env)
    words = " ".join(args.words)
    found: list[dict] = []
    blocks: list[str] = []
    for source in ([args.source] if args.source else SOURCES):
        results, matched = search(connection, words, source, args.limit)
        if results:
            found.extend(results)
            blocks.extend(render(source, results, matched))
    connection.close()
    if not found:
        print("no match")
        return 1
    print(json.dumps(found, ensure_ascii=False) if args.json else "\n".join(blocks))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
