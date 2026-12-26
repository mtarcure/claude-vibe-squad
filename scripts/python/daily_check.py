#!/usr/bin/env python3
"""The squad's daily check: problems only, worst first, at most eight lines.

Run by `bin/doctor.sh --deep` (the nightly) and shown in the morning brief. The
full list also goes to _state/daily-check.txt, which Chrono's resume capsule
shows. It reports and changes nothing else. Every source is read-only and has a timeout; a
source that cannot be read becomes one low-rank line, never a silent pass and
never a crash.

What it looks at, in the owner's words:
  models        every model name in shared/registries/profiles.tsv against what
                agy, Codex, Grok and Claude say they offer today
  nightly,
  cleaner,
  backup,
  watcher       how long since each background job last succeeded
  github        the private GitHub checks that ran in the last week and failed
  connections   tool connections that no longer answer (doctor's own audit)
  tools         watched command-line tools that are behind
  instructions  how big the instructions each lane loads are, and growth
  guides        a craft guide, taste or tool file that is too long, undated or old
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
import tempfile
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

sys.path.insert(0, str(Path(__file__).resolve().parent))
import guides_check  # noqa: E402

MAX_LINES = 8
SAVED_REL = "_state/daily-check.txt"  # read by chrono_state/resume.py
RUN_TIMEOUT = 45  # seconds for any single external command

# How long before a background job's silence is a problem (seconds).
NIGHTLY_MAX_GAP_DAYS = 2
CLEANER_MAX_AGE = 6 * 3600          # it succeeds every 30 minutes when healthy
CLEANER_BROKEN_AGE = 48 * 3600
BACKUP_MAX_AGE = 36 * 3600          # one snapshot a night
WATCHER_MAX_AGE = 2 * 3600          # it ticks every 15 minutes
GITHUB_NEWS_DAYS = 7                # a check nobody has run for a week is not news

# Commands the owner keeps current by name. brew names, then npm names.
WATCHED_BREW = ("gh", "node", "semgrep", "slither-analyzer", "echidna", "yt-dlp", "codex")
WATCHED_NPM = ("@openai/codex", "@playwright/mcp", "playwright", "chrome-devtools-mcp")

# Instruction budgets in words, per lane (the owner can tune these). A lane also
# counts every repo file its adapter names in backticks, because the lane loads
# those first. Growth of more than 15% (and 100 words) since the last check is
# reported even when the lane is under its limit.
LANE_FILES = {
    "Chrono": (("CLAUDE.md", "chrono/CLAUDE.md"), 3500),  # its own prompt 2,500 at most, the root rules the rest
    "Claude workers": (("CLAUDE.md", "model-lanes/claude/CLAUDE.md"), 1500),
    "Codex": (("AGENTS.md", "model-lanes/gpt-codex/AGENTS.md"), 1500),
    "Gemini": (("GEMINI.md", "model-lanes/gemini/GEMINI.md"), 1500),
    "Grok": (("model-lanes/grok/GROK.md",), 600),
}
ADAPTERS = ("AGENTS.md", "GEMINI.md")  # files whose backticked paths are loaded too
GROWTH_RATIO, GROWTH_MIN_WORDS = 0.15, 100


@dataclass(frozen=True)
class Problem:
    rank: int      # 1 broken now, 2 degraded, 3 stale or tidy-up
    kind: str
    text: str


Runner = Callable[..., subprocess.CompletedProcess]


def _write_report(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as tmp:
        try:
            tmp.write(text)
            tmp.flush()
            os.fsync(tmp.fileno())
            os.replace(tmp.name, path)
        finally:
            Path(tmp.name).unlink(missing_ok=True)


def _run(run: Runner, command: list[str], **kwargs):
    if os.environ.get("SQUAD_DAILY_CHECK_OFFLINE") == "1":
        return None  # test fixtures: never call the host's agy, gh, brew or npm
    try:
        return run(command, capture_output=True, text=True, timeout=RUN_TIMEOUT, **kwargs)
    except (OSError, subprocess.TimeoutExpired):
        return None


def _ago(seconds: float) -> str:
    if seconds >= 2 * 86400:
        return f"{int(seconds // 86400)} days"
    if seconds >= 3600:
        hours = int(seconds // 3600)
        return f"{hours} hour{'s' if hours != 1 else ''}"
    return f"{max(int(seconds // 60), 1)} minutes"


# --- models -----------------------------------------------------------------
def _table_models(root: Path) -> dict[str, set[str]]:
    rows: dict[str, set[str]] = {}
    lines = (root / "shared/registries/profiles.tsv").read_text(encoding="utf-8").splitlines()
    header = lines[0].split("\t")
    lane_i, model_i = header.index("lane"), header.index("model_id")
    for line in lines[1:]:
        cells = line.split("\t")
        if len(cells) > max(lane_i, model_i) and cells[model_i]:
            rows.setdefault(cells[lane_i], set()).add(cells[model_i])
    return rows


def _listed_gemini(run: Runner) -> set[str] | None:
    done = _run(run, ["agy", "models"])
    if done is None or done.returncode != 0:
        return None
    return {w for w in done.stdout.split() if re.fullmatch(r"[a-z0-9][a-z0-9._-]+", w) and w != "fetching"}


def _listed_json(path: Path, pick) -> set[str] | None:
    try:
        return set(pick(json.loads(path.read_text(encoding="utf-8"))))
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None


def _models_of(value):
    return value if isinstance(value, dict) else {m.get("id") or m.get("slug") for m in value}


def check_models(root: Path, home: Path, run: Runner) -> list[Problem]:
    try:
        table = _table_models(root)
    except (OSError, ValueError, KeyError):
        return [Problem(3, "models", "Model names: the table shared/registries/profiles.tsv could not be read.")]
    catalogs = sorted((home / ".claude/cache/model-catalog").glob("*-cc.json"),
                      key=lambda p: p.stat().st_mtime, reverse=True)
    sources = {
        "gemini": lambda: _listed_gemini(run),
        "codex": lambda: _listed_json(home / ".codex/models_cache.json",
                                      lambda d: [m["slug"] for m in d["models"]]),
        "grok": lambda: _listed_json(home / ".grok/models_cache.json", lambda d: _models_of(d["models"])),
        "claude": lambda: (_listed_json(catalogs[0], lambda d: [m["id"] for m in d["catalog"]["config"]["models"]])
                           if catalogs else None),
    }
    found = []
    for lane, read in sources.items():
        if lane not in table:
            continue
        listed = read()
        if listed is None:
            found.append(Problem(3, "models", f"Model names: the {lane} list could not be read, so its names were not checked."))
            continue
        gone = sorted(table[lane] - listed)
        if gone:
            shown = ", ".join(gone[:3]) + (f" (+{len(gone) - 3} more)" if len(gone) > 3 else "")
            found.append(Problem(1, "models", f"Model names our table still calls that {lane} no longer lists: {shown}."))
    return found


# --- background jobs ---------------------------------------------------------
def _nightly_phases(root: Path) -> dict[str, dict[str, bool]]:
    """date -> {phase: passed}, from the nightly's own daily logs."""
    out: dict[str, dict[str, bool]] = {}
    for log in sorted((root / "_state/nightly-failures").glob("????-??-??.log")):
        phases: dict[str, bool] = {}
        for line in log.read_text(encoding="utf-8", errors="replace").splitlines():
            if "nightly start:" in line:
                phases = {}  # a same-day retry replaces the earlier attempt
            m = re.search(r"=== (OK|FAIL)\s+phase: (\S+)", line)
            if m:
                phases[m.group(2)] = m.group(1) == "OK"
        out[log.stem] = phases
    return out


def check_nightly(root: Path, now: float) -> list[Problem]:
    nights = _nightly_phases(root)
    if not nights:
        return [Problem(1, "nightly", "The nightly has no log at all, so it has never run here.")]
    today = datetime.fromtimestamp(now, timezone.utc).date()
    days = sorted(nights)
    gap = (today - datetime.strptime(days[-1], "%Y-%m-%d").date()).days
    if gap > NIGHTLY_MAX_GAP_DAYS:
        return [Problem(1, "nightly", f"The nightly has not run since {days[-1]} ({gap} days).")]
    found = []
    latest = nights[days[-1]]
    # During the nightly doctor run, later phases have no result yet. Keep
    # yesterday's outcome visible without counting it twice in the streak.
    if len(days) > 1 and "doctor" not in latest and "vault-snapshot" in latest:
        latest = {**nights[days[-2]], **latest}
    for phase, passed in sorted(latest.items()):
        if passed:
            continue
        streak, last_pass = 0, None
        for day in reversed(days):
            if nights[day].get(phase) is False:
                streak += 1
            elif nights[day].get(phase) is True:
                last_pass = day
                break
        tail = f" (last passed {last_pass})" if last_pass else ""
        if streak >= 2:
            found.append(Problem(1, "nightly", f"Nightly step '{phase}' has failed {streak} nights in a row{tail}."))
        else:
            found.append(Problem(2, "nightly", f"Nightly step '{phase}' failed last night{tail}."))
    return found


def check_cleaner_backup_watcher(root: Path, home: Path, now: float) -> list[Problem]:
    found = []
    try:
        age = now - float(json.loads((root / "_state/disk-hygiene.json").read_text())["last_success"])
        if age > CLEANER_MAX_AGE:
            found.append(Problem(1 if age > CLEANER_BROKEN_AGE else 2, "cleaner",
                                 f"The disk cleaner has not succeeded for {_ago(age)} (it should every 30 minutes)."))
    except (OSError, ValueError, KeyError, TypeError):
        found.append(Problem(2, "cleaner", "The disk cleaner has never recorded a success."))
    destination = Path(os.environ.get("VAULT_SNAPSHOT_DEST") or home / "vault-snapshots")
    snapshots = sorted(destination.glob("chrono-vault-*.tar.gz"),
                       key=lambda p: p.stat().st_mtime, reverse=True)
    if not snapshots:
        found.append(Problem(1, "backup", "There is no vault backup at all."))
    elif now - snapshots[0].stat().st_mtime > BACKUP_MAX_AGE:
        found.append(Problem(1, "backup",
                             f"The newest vault backup is {_ago(now - snapshots[0].stat().st_mtime)} old (one a night is expected)."))
    beats = sorted((root / "_state/runtime/watcher-fleet").glob("*/outbox-watcher.heartbeat"),
                   key=lambda p: p.stat().st_mtime, reverse=True)
    if beats and now - beats[0].stat().st_mtime > WATCHER_MAX_AGE:
        found.append(Problem(1, "watcher", f"The watcher that wakes Chrono and runs the cleaner has not ticked for "
                                           f"{_ago(now - beats[0].stat().st_mtime)}."))
    return found


# --- GitHub checks -----------------------------------------------------------
def check_github(root: Path, now: float, run: Runner) -> list[Problem]:
    remotes = _run(run, ["git", "-C", str(root), "remote", "-v"])
    slugs = sorted({m.group(1) for m in re.finditer(r"github\.com[:/]([\w.-]+/[\w.-]+?)(?:\.git)?\s",
                                                    (remotes.stdout if remotes else "") + " ")})
    found = []
    for slug in slugs:
        done = _run(run, ["gh", "run", "list", "-R", slug, "-L", "40", "--json", "workflowName,conclusion,createdAt"])
        try:
            runs = json.loads(done.stdout) if done is not None and done.returncode == 0 else None
        except ValueError:
            runs = None
        if runs is None:
            found.append(Problem(3, "github", f"GitHub checks for {slug} could not be read (gh did not answer)."))
            continue
        by_workflow: dict[str, list[tuple[float, str]]] = {}
        for item in runs:
            if item.get("conclusion") not in ("success", "failure", "timed_out"):
                continue  # cancelled, skipped and unfinished runs say nothing
            when = datetime.strptime(item["createdAt"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc).timestamp()
            by_workflow.setdefault(item["workflowName"], []).append((when, item["conclusion"]))
        for workflow, rows in sorted(by_workflow.items()):
            rows.sort(reverse=True)
            if rows[0][1] == "success" or now - rows[0][0] > GITHUB_NEWS_DAYS * 86400:
                continue
            passed = next((w for w, c in rows if c == "success"), None)
            since = f"last passed {_ago(now - passed)} ago" if passed else "no pass in its last runs"
            found.append(Problem(2, "github", f"GitHub check '{workflow}' ({slug}) is failing; {since}."))
    return found


# --- connections and tools ---------------------------------------------------
def check_connections(unusable_required: str, unusable_optional: str, browser: str) -> list[Problem]:
    found = []
    if unusable_required.split():
        found.append(Problem(1, "connections", "Connections that no longer answer (needed): " + ", ".join(unusable_required.split()) + "."))
    if unusable_optional.split():
        found.append(Problem(2, "connections", "Connections that no longer answer (optional): " + ", ".join(unusable_optional.split()) + "."))
    if browser == "false":
        found.append(Problem(1, "connections", "Connections that no longer answer (needed): the persistent browser on port 9222."))
    return found


def _major(version: str) -> str:
    return re.split(r"[._-]", version.strip("v"))[0]


def _trim(version: str) -> str:
    return re.sub(r"_\d+$", "", version)


def check_tools(run: Runner) -> list[Problem]:
    behind: list[tuple[str, str, str]] = []
    done = _run(run, ["brew", "outdated", "--json=v2"], env=_brew_env())
    try:
        rows = json.loads(done.stdout)["formulae"] + json.loads(done.stdout)["casks"] if done and done.returncode == 0 else []
    except (ValueError, KeyError):
        rows = []
    for row in rows:
        if row.get("name") in WATCHED_BREW:
            behind.append((row["name"], _trim(row["installed_versions"][0]), _trim(row["current_version"])))
    done = _run(run, ["npm", "outdated", "-g", "--json"])
    try:
        npm = json.loads(done.stdout) if done and done.stdout.strip() else {}
    except ValueError:
        npm = {}
    for name in WATCHED_NPM:
        if name in npm and npm[name].get("current") != npm[name].get("latest"):
            behind.append((name, npm[name]["current"], npm[name]["latest"]))
    if not behind:
        return []
    major = any(_major(a) != _major(b) for _, a, b in behind)
    shown = ", ".join(f"{n} {a} -> {b}" for n, a, b in behind[:4]) + (f" (+{len(behind) - 4} more)" if len(behind) > 4 else "")
    return [Problem(2 if major else 3, "tools", f"Tools behind: {shown}.")]


def _brew_env():
    return {**os.environ, "HOMEBREW_NO_AUTO_UPDATE": "1", "HOMEBREW_NO_ANALYTICS": "1"}


# --- instruction size --------------------------------------------------------
def _words(path: Path) -> int:
    try:
        return len(path.read_text(encoding="utf-8", errors="replace").split())
    except OSError:
        return 0


def lane_word_counts(root: Path) -> dict[str, int]:
    counts = {}
    for lane, (files, _limit) in LANE_FILES.items():
        loaded = {root / name for name in files if (root / name).is_file()}
        for adapter in ADAPTERS:
            if root / adapter in loaded:
                text = (root / adapter).read_text(encoding="utf-8", errors="replace")
                loaded |= {root / m for m in re.findall(r"`([\w./-]+\.(?:md|tsv|json))`", text)
                           if (root / m).is_file()}
        counts[lane] = sum(_words(p) for p in loaded)
    return counts


def check_instructions(root: Path, state_path: Path | None) -> list[Problem]:
    counts = lane_word_counts(root)
    before: dict = {}
    if state_path is not None:
        try:
            before = json.loads(state_path.read_text()).get("words", {})
        except (OSError, ValueError):
            before = {}
        try:
            _write_report(state_path, json.dumps({"words": counts}, sort_keys=True))
        except OSError:
            pass
    found = []
    for lane, words in counts.items():
        limit = LANE_FILES[lane][1]
        prior = before.get(lane)
        grew = prior is not None and words - prior >= GROWTH_MIN_WORDS and words > prior * (1 + GROWTH_RATIO)
        if words > limit:
            found.append(Problem(3, "instructions", f"{lane} loads {words:,} words of instructions (limit {limit:,})"
                                                    + (f"; it grew from {prior:,}." if grew else ".")))
        elif grew:
            found.append(Problem(3, "instructions", f"{lane} instructions grew from {prior:,} to {words:,} words (limit {limit:,})."))
    return found


def check_guides(root: Path, home: Path, now: float) -> list[Problem]:
    """One line however many there are: guides written on one day also age on one day."""
    lines = guides_check.all_problems(root, home / "Obsidian-Chrono",
                                      datetime.fromtimestamp(now, timezone.utc).date())
    if not lines:
        return []
    more = f" (+{len(lines) - 2} more: python3 -m guides_check)" if len(lines) > 2 else ""
    return [Problem(3, "guides", f"Guides to look at: {'; '.join(lines[:2])}{more}.")]


# --- putting it together -----------------------------------------------------
def collect(*, root: Path, home: Path, now: float, run: Runner = subprocess.run, state_path: Path | None = None,
            unusable_required: str = "", unusable_optional: str = "", browser: str = "unknown") -> list[Problem]:
    checks = {
        "models": lambda: check_models(root, home, run),
        "nightly": lambda: check_nightly(root, now),
        "cleaner": lambda: check_cleaner_backup_watcher(root, home, now),
        "github": lambda: check_github(root, now, run),
        "connections": lambda: check_connections(unusable_required, unusable_optional, browser),
        "tools": lambda: check_tools(run),
        "instructions": lambda: check_instructions(root, state_path),
        "guides": lambda: check_guides(root, home, now),
    }
    found: list[Problem] = []
    for kind, check in checks.items():
        try:
            found.extend(check())
        except Exception as exc:  # one broken check must never hide the others
            found.append(Problem(3, kind, f"The {kind} check could not run ({type(exc).__name__})."))
    return found


def daily_check(*, more_in: Path | None = None, save_to: Path | None = None, **kwargs) -> list[str]:
    """Worst first, at most MAX_LINES. When there are more, the last line says
    so and, if `more_in` is given, the complete list is written there. `save_to`
    always gets the time of the check and then the complete list."""
    problems = sorted(collect(**kwargs), key=lambda p: (p.rank, p.kind, p.text))
    lines = [p.text for p in problems]
    if save_to is not None:
        checked_at = datetime.fromtimestamp(kwargs["now"], timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        try:
            _write_report(save_to, "\n".join([checked_at, *lines]) + "\n")
        except OSError:
            pass  # the old file keeps its old time, so the capsule says the check is overdue
    if len(lines) > MAX_LINES:
        if more_in is not None:
            try:
                _write_report(more_in, "\n".join(lines) + "\n")
            except OSError:
                more_in = None
        where = f" in {more_in.name}" if more_in is not None else ""
        lines = lines[:MAX_LINES - 1] + [f"(+{len(problems) - MAX_LINES + 1} more{where})"]
    return lines


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--home", type=Path, default=Path.home())
    parser.add_argument("--unusable-required", default="")
    parser.add_argument("--unusable-optional", default="")
    parser.add_argument("--browser", default="unknown")
    parser.add_argument("--state", type=Path, default=None, help="where instruction sizes are remembered")
    parser.add_argument("--all-to", type=Path, default=None, help="write the full list here when it is longer than eight lines")
    args = parser.parse_args(argv)
    state = args.state if args.state is not None else args.root / "_state/daily-check-state.json"
    for line in daily_check(root=args.root.resolve(), home=args.home, now=time.time(), state_path=state,
                            unusable_required=args.unusable_required, unusable_optional=args.unusable_optional,
                            browser=args.browser, more_in=args.all_to, save_to=args.root / SAVED_REL):
        print(line)
    return 0


if __name__ == "__main__":
    sys.exit(main())
