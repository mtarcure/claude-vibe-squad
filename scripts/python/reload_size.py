#!/usr/bin/env python3
"""How much does Chrono load again after each automatic summary?

Reads Chrono's own session files and prints sizes, never their text. The total
is what the first request after a summary reported. The parts are estimates from
the number of characters; what they do not explain is shown as "the rest" (the
system prompt, full tool descriptions and the last messages, which are kept).
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass
import json
from pathlib import Path
import re
import statistics
import sys

ROOT = Path(__file__).resolve().parents[2]
PARTS = {  # attachment type: (name, the field that is sent, characters per token)
    "deferred_tools_delta": ("tool names", "addedLines", 2.5),  # long joined names split into many tokens
    "invoked_skills": ("skills opened earlier", "skills", 4),
    "instructions": ("instruction files", "files", 4),
    "skill_listing": ("skill list", "content", 4),
    "mcp_instructions_delta": ("server instructions", "addedBlocks", 4),
    "agent_listing_delta": ("helper list", "addedLines", 4),
    "hook_additional_context": ("start hooks", "content", 4),
}


@dataclass(frozen=True)
class Reload:
    at: str
    tokens: int
    parts: dict[str, float]


def session_folder(project: Path) -> Path:
    """Claude Code names a project's folder after its path, with a dash for every other sign."""
    return Path.home() / ".claude" / "projects" / re.sub(r"[^A-Za-z0-9]", "-", str(project))


def _request_size(row: dict, kept: set[str]) -> int:
    if row.get("type") != "assistant" or row.get("isSidechain") or row.get("uuid") in kept:
        return 0
    usage = (row.get("message") or {}).get("usage") or {}
    return sum(usage.get(key) or 0 for key in (
        "input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens"))


def reloads(folder: Path) -> list[Reload]:
    found: dict[str, Reload] = {}  # by the summary's own ID: a resumed session repeats old rows
    for path in sorted(folder.glob("*.jsonl")):
        summary: dict | None = None
        with path.open(encoding="utf-8", errors="replace") as handle:
            for line in handle:
                if summary is None and '"compact_boundary"' not in line:
                    continue  # these files reach hundreds of megabytes
                try:
                    row = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(row, dict):
                    continue
                if row.get("subtype") == "compact_boundary":
                    summary, parts = row, {}
                    metadata = row.get("compactMetadata") or {}
                    kept = set((metadata.get("preservedMessages") or {}).get("uuids") or ())
                    continue
                if summary is None:
                    continue
                attachment = row.get("attachment") or {}
                if attachment.get("type") in PARTS:
                    name, field, ratio = PARTS[attachment["type"]]
                    size = len(json.dumps(attachment.get(field) or "", ensure_ascii=False))
                    parts[name] = parts.get(name, 0) + size / ratio
                elif row.get("isCompactSummary"):
                    size = len(json.dumps(row.get("message") or "", ensure_ascii=False))
                    parts["the summary"] = size / 4
                elif tokens := _request_size(row, kept):
                    found.setdefault(summary.get("uuid", ""), Reload(summary.get("timestamp", ""), tokens, parts))
                    summary = None
    return sorted(found.values(), key=lambda item: item.at)


def report(found: list[Reload]) -> str:
    lines = [f"{item.at[:16].replace('T', ' ')}  {item.tokens:>9,} tokens" for item in found]
    middle = statistics.median(item.tokens for item in found)
    lines += ["", f"Middle of {len(found)}: {middle:,.0f} tokens", "Rough parts (middle of each):"]
    names = {name for item in found for name in item.parts}
    parts = {name: statistics.median(item.parts.get(name, 0) for item in found) for name in names}
    parts["the rest"] = statistics.median(max(item.tokens - sum(item.parts.values()), 0) for item in found)
    lines += [f"  {name:<22}{size:>9,.0f}" for name, size in sorted(parts.items(), key=lambda p: -p[1])]
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("folder", nargs="?", type=Path, default=session_folder(ROOT / "chrono"),
                        help="a folder with session files (default: Chrono's own)")
    parser.add_argument("--last", type=int, metavar="N", help="only the newest N summaries")
    args = parser.parse_args()
    found = reloads(args.folder)
    if args.last:
        found = found[-args.last:]
    if not found:
        print(f"No summary found in {args.folder}")
        return 1
    print(report(found))
    return 0


if __name__ == "__main__":
    sys.exit(main())
