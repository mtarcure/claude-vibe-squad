#!/usr/bin/env python3
"""Draw and verify the five public dashboard cards."""
from __future__ import annotations

import argparse
import difflib
import os
from pathlib import Path
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[2]
FRAME_W = 11
# Motif, tagline and four rows. Paired rows show idle and active states.
CARDS = {
    "claude": ("[v]", "Check every angle", (
        ".__/^\\__.",
        ("|     / |", "| *   / |"),
        r"\  \/ /",
        "'._.'",
    )),
    "codex": ("</>", "One line at a time", (
        ".::-----.",
        "|       |",
        ("|  </>  |", "|  </>_ |"),
        "'-------'",
    )),
    "gemini": ("[^]", "Frame by frame", (
        "+-------+",
        (r"| o  /\ |", r"| *  /\ |"),
        r"| /\/  \|",
        "+-------+",
    )),
    "grok": ("(...)", "Ask another question", (
        ".-------.",
        ("( . . . )", "( o O o )"),
        "'-. .---'",
        "|/    ",
    )),
    "chrono": ("(L)", "Keep time together", (
        ".---------.",
        (r"|(|_) (_|)|", r"|(/_) (_\)|"),
        r"|   \_/   |",
        "'---------'",
    )),
}


def card_directory(root: Path) -> Path:
    """The export installs just the public set under shared/cards."""
    source = root / "tools/export/public-cards"
    return source if source.is_dir() else root / "shared/cards"


def render(lane: str) -> str:
    motif, tagline, art = CARDS[lane]
    name = lane.title()
    lines = [f"name: {name}", f"short: {name}", f"motif: {motif}", f"tagline: {tagline}"]
    for state, section in enumerate(("idle", "active")):
        lines += [f"---{section}---", "." + "-" * FRAME_W + "."]
        for row in art:
            text = row[state] if isinstance(row, tuple) else row
            if len(text) > FRAME_W or not text.isascii() or not text.isprintable():
                raise ValueError(f"{lane}: invalid art row {text!r}")
            lines.append("|" + text.center(FRAME_W) + "|")
        lines.append("'" + "-" * FRAME_W + "'")
    return "\n".join(lines) + "\n"


def write_card(path: Path, text: str) -> None:
    tmp = tempfile.NamedTemporaryFile(dir=path.parent, mode="w", encoding="ascii", delete=False)
    try:
        with tmp:
            tmp.write(text)
            tmp.flush()
            os.fsync(tmp.fileno())
        os.replace(tmp.name, path)
    finally:
        Path(tmp.name).unlink(missing_ok=True)


def update(directory: Path, *, check: bool) -> bool:
    # If the source set is missing, never regenerate over hand-drawn cards.
    style = directory / "STYLE.md"
    if not style.is_file() or "<!-- crew-cards: generated -->" not in style.read_text(encoding="utf-8"):
        print(f"FAIL crew-card: {directory} has no generated set marker", file=sys.stderr)
        return False
    clean = True
    for path in sorted(directory.glob("*.card")):
        if path.stem not in CARDS:
            print(f"FAIL crew-card: unexpected {path}", file=sys.stderr)
            clean = False
    for lane in CARDS:
        path = directory / f"{lane}.card"
        expected = render(lane)
        actual = path.read_bytes() if path.is_file() else None
        if actual == expected.encode("ascii"):
            continue
        if not check:
            write_card(path, expected)
        elif actual is None:
            print(f"FAIL crew-card: missing {path}", file=sys.stderr)
            clean = False
        else:
            clean = False
            print(f"FAIL crew-card: {path} is stale. Run scripts/python/gen_crew_cards.py", file=sys.stderr)
            sys.stderr.writelines(difflib.unified_diff(
                actual.decode("utf-8", errors="replace").splitlines(keepends=True),
                expected.splitlines(keepends=True), fromfile=path.name, tofile=f"generated:{path.name}",
            ))
    if clean:
        print("PASS crew-card" if check else f"Wrote {len(CARDS)} cards in {directory}")
    return clean


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="report missing or stale cards without writing")
    args = parser.parse_args()
    return 0 if update(card_directory(ROOT), check=args.check) else 1


if __name__ == "__main__":
    raise SystemExit(main())
