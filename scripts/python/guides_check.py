#!/usr/bin/env python3
"""Check the craft guides, and the owner's taste and tool files, against their rules.

    python3 -m guides_check            this squad's guides, then the private vault's
    python3 -m guides_check <folder>   one folder of public guides

Prints one problem per line and exits 1, or prints `guides ok`.

A guide: a name from the lists below, at most 700 words, a line `Updated: YYYY-MM-DD`
in the first six lines, not older than 60 days. The two private guides hold server and
wallet details, so they live in the vault and must never appear in guides/.
A taste or tool file: at most 900 words, every content line
`YYYY-MM-DD | rule | why | source`.
The daily check (daily_check.py) reports the same lines.
"""

from __future__ import annotations

from datetime import date
import os
from pathlib import Path
import re
import sys

PUBLIC_GUIDES = (
    "video", "image-design", "audio-music", "websites-apps", "code", "security",
    "bug-hunting", "words-research", "models", "agents-mcp",
)
PRIVATE_GUIDES = ("shipping", "money")
MAX_WORDS = 700
STALE_DAYS = 60
TASTE_MAX_WORDS = 900  # every correction adds a line; three files passed 600 on their first night
DATED_LINE = re.compile(r"^\d{4}-\d{2}-\d{2} \| ")
UPDATED = re.compile(r"^Updated: (\d{4}-\d{2}-\d{2})\s*$", re.M)


def problems(
    folder: Path, today: date, stale_days: int = STALE_DAYS, allowed: tuple[str, ...] = PUBLIC_GUIDES
) -> list[str]:
    if not folder.is_dir():
        return ["guides folder is missing"]
    found: list[str] = []
    for path in sorted(folder.glob("*.md")):
        name, stem = path.name, path.stem
        if allowed is PUBLIC_GUIDES and stem in PRIVATE_GUIDES:
            found.append(f"{name}: private guide; it lives in the vault, not here")
            continue
        if stem not in allowed:
            found.append(f"{name}: not on the list of guides")
            continue
        text = path.read_text(encoding="utf-8")
        words = len(text.split())
        if words > MAX_WORDS:
            found.append(f"{name}: {words} words (limit {MAX_WORDS})")
        match = UPDATED.search("\n".join(text.splitlines()[:6]))
        try:
            updated = date.fromisoformat(match.group(1)) if match else None
        except ValueError:
            updated = None
        if updated is None:
            found.append(f"{name}: no 'Updated: YYYY-MM-DD' line in the first 6 lines")
            continue
        age = (today - updated).days
        if age > stale_days:
            found.append(f"{name}: updated {updated}, {age} days ago (limit {stale_days})")
    return found


def taste_problems(folder: Path) -> list[str]:
    found: list[str] = []
    for path in sorted(folder.glob("*.md")) if folder.is_dir() else []:
        text = path.read_text(encoding="utf-8")
        if len(text.split()) > TASTE_MAX_WORDS:
            found.append(f"{path.name}: {len(text.split())} words (limit {TASTE_MAX_WORDS})")
        for number, line in enumerate(text.splitlines(), 1):
            if line.strip() and not line.startswith("#") and not DATED_LINE.match(line):
                found.append(f"{path.name}: line {number} does not start 'YYYY-MM-DD | '")
                break
    return found


def all_problems(root: Path, vault: Path, today: date) -> list[str]:
    """This squad's guides, then the vault's private guides, taste and tools if it has them."""
    found = problems(root / "guides", today)
    private = vault / "Chrono"
    if (private / "guides").is_dir():
        found += [f"vault guides/{line}" for line in problems(private / "guides", today, allowed=PRIVATE_GUIDES)]
    for sub in ("taste", "tools"):
        found += [f"vault {sub}/{line}" for line in taste_problems(private / sub)]
    return found


def main(argv: list[str]) -> int:
    if argv:
        found = problems(Path(argv[0]), date.today())
    else:
        vault = Path(os.environ.get("CHRONO_VAULT_ROOT") or Path.home() / "Obsidian-Chrono")
        found = all_problems(Path(__file__).resolve().parents[2], vault, date.today())
    print("\n".join(found) if found else "guides ok")
    return 1 if found else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
