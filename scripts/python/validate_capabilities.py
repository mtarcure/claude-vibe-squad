#!/usr/bin/env python3
"""Validate capability cards against the locked schema and runtime registries."""

from __future__ import annotations

import argparse
import csv
import json
import os
import re
import subprocess
import sys
import tempfile
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

SCRIPT_DIRECTORY = Path(__file__).resolve().parent
if str(SCRIPT_DIRECTORY) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIRECTORY))

from specialist_capability_source import (
    CapabilitySourceError,
    WORK_TYPES,
    SOURCE_RELATIVE as SPECIALIST_CAPABILITY_SOURCE_RELATIVE,
    is_usable_capability,
    load_source,
)


REQUIRED_FRONTMATTER = (
    "id",
    "mode",
    "title",
    "capability_state",
    "state_reason",
    "state_evidence",
    "overlays",
    "gates",
    "cost_note",
)
# Optional local cards are inspected independently of task admission. There
# are no named workflows or aliases that could grant a task extra authority.
MODES = {"modeless"}
CAPABILITY_ALIASES: dict[str, str] = {}
CAPABILITY_STATES = {"live", "lane-gated", "degraded-blueprint", "needs_tool"}
# The registry's "all" predates Grok tool probes. A routing adapter alone
# supplies no evidence that a tool is available on that lane.
CARD_MODEL_LANES = {"claude", "codex", "gemini"}
LANES = CARD_MODEL_LANES | {"all", "local", "none", "unknown"}
TOOL_STATES = {
    "yes",
    "lane-live",
    "partial",
    "needs-research",
    "catalog-absent",
    "needs_tool",
    "no",
}
COSTS = {"subscription", "metered", "unknown", "—"}
SENTINELS = {"Chrono", "operator", "cross-family-reviewer"}
LIVE_TOOL_STATES = {"yes", "lane-live"}
UNAVAILABLE_TOOL_STATES = {"catalog-absent", "needs_tool", "no"}
DEGRADED_TOOL_STATES = {"partial", "needs-research"}
HIGGSFIELD_RAW_GENERATION_METHODS = {"generate_audio", "generate_image", "generate_video"}
HIGGSFIELD_FREE_READ_HINTS = {
    "balance",
    "list",
    "models_explore",
    "show",
    "show_plans",
    "status",
    "transactions",
}
SKILL_LABELS = {
    "invokable": "SKILL.md",
    "authored-pattern-doc": "authored",
    "pattern-doc-stub": "stub",
    "pattern-doc-untyped": "untyped",
}
TOOL_TUPLE_RE = re.compile(
    r"`(?P<name>[^`]+)`\s*\("
    r"(?P<lane>[^·()]+?)\s*·\s*"
    r"(?P<state>[^·()]+?)\s*·\s*"
    r"(?P<cost>[^·()]+?)\)"
)
SKILL_TUPLE_RE = re.compile(
    r"`(?P<name>[^`]+)`\s*\((?P<label>SKILL\.md|authored|stub|untyped)\)"
)
STEP_RE = re.compile(r"^\*\*(S[0-7])\*\*(?:\s+\S.*)?$")
STEP_SHAPED_RE = re.compile(r"^\**S\d+")
STEP_HEADER = [
    "Step",
    "Specialists",
    "Tools `(lane · state · cost_tier)`",
    "Skills `(type)`",
    "Gate / Overlay",
]
STEP_SEPARATOR = ["---", "---", "---", "---", "---"]
FIX_HINTS = {
    "capability-state-overclaim": (
        "HINT: keep a partial tool in a prose needs_tool profile instead of a live tuple, "
        "or lower the declared capability state."
    ),
    "tool-lane-invalid": (
        "HINT: lane chrono is controller-only and is not card-citable; use a verified "
        "model/local lane or describe the controller handoff in prose."
    ),
    "metered-cost-contradiction": (
        "HINT: replace 'no metered' or 'subscription-only' with 'no paid' when metered "
        "tuples are present, and retain the required budget control."
    ),
    "skill-promotion-needs-2nd-row": (
        "HINT: keep the authored-pattern row and add a second invokable SKILL.md registry "
        "row before citing the promoted skill as SKILL.md."
    ),
}
REGISTRY_RELATIVE = Path("shared/registries/skill-tool-registry.tsv")
RETIRED_SKILLS_RELATIVE = Path("shared/skills/_retired")
REPO_SKILL_HOMES = (Path(".claude/skills"), Path(".agents/skills"))
PLUGIN_CACHE_RELATIVE = Path(".claude/plugins/cache")
INSTALLED_PLUGINS_RELATIVE = Path(".claude/plugins/installed_plugins.json")
PLUGIN_SETTINGS_RELATIVES = (
    Path(".claude/settings.json"),
    Path(".claude/settings.local.json"),
)


@dataclass(frozen=True)
class SkillLocation:
    """One physical skill identity and whether its containing home is enabled."""

    identifier: str
    skill_file: Path
    home: Path
    home_kind: str
    enabled: bool
    identity_source: str
    plugin_ids: tuple[str, ...] = ()

    def as_dict(self) -> dict[str, object]:
        return {
            "identifier": self.identifier,
            "skill_file": str(self.skill_file),
            "home": str(self.home),
            "home_kind": self.home_kind,
            "enabled": self.enabled,
            "identity_source": self.identity_source,
            "plugin_ids": list(self.plugin_ids),
        }


@dataclass(frozen=True)
class SkillResolution:
    """Typed resolution for one routed skill id."""

    identifier: str
    state: str
    locations: tuple[SkillLocation, ...]

    def as_dict(self) -> dict[str, object]:
        return {
            "identifier": self.identifier,
            "state": self.state,
            "locations": [location.as_dict() for location in self.locations],
        }


def default_plugin_settings_paths(root: Path, user_root: Path) -> tuple[Path, ...]:
    """Return settings layers that can enable a cached Claude plugin.

    User settings and the repository-root Claude settings apply to ordinary
    sessions.  The Claude board lane has its own project cwd, so its project
    settings are included as a final layer as well.  Maps are merged by plugin
    id; a later explicit boolean wins for that id.
    """
    paths = [user_root / relative for relative in PLUGIN_SETTINGS_RELATIVES]
    paths.extend(root / relative for relative in PLUGIN_SETTINGS_RELATIVES)
    lane_root = root / "model-lanes/claude"
    paths.extend(lane_root / relative for relative in PLUGIN_SETTINGS_RELATIVES)
    return tuple(paths)


def _normalized_path(path: Path) -> Path:
    """Normalize a path lexically without requiring that it still exists."""
    return Path(path).expanduser().absolute()


def _json_object(path: Path) -> tuple[dict[str, object] | None, str | None]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None, None
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        return None, f"{path}: {exc}"
    if not isinstance(payload, dict):
        return None, f"{path}: top-level JSON value must be an object"
    return payload, None


def _skill_frontmatter_name(skill_file: Path) -> tuple[str | None, str | None]:
    """Read only the top-level ``name`` scalar from skill frontmatter.

    Plugin skills commonly use nested YAML for hooks and commands.  The
    capability-card parser intentionally rejects that grammar, so reusing it
    here would make unrelated nested fields look like identity failures.
    """
    try:
        text = skill_file.read_text(encoding="utf-8")
    except (OSError, UnicodeError) as exc:
        return None, str(exc)
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return None, "no leading YAML frontmatter"
    try:
        end = next(index for index, line in enumerate(lines[1:], 1) if line.strip() == "---")
    except StopIteration:
        return None, "unclosed YAML frontmatter"
    for line in lines[1:end]:
        match = re.match(r'^name:\s*["\']?([^"\']+?)["\']?\s*$', line)
        if match:
            name = match.group(1).strip()
            return (name or None), None
    return None, None


class SkillHomeResolver:
    """Resolve skill ids across repo homes and exact-depth plugin cache homes.

    Identity comes from ``SKILL.md`` frontmatter ``name`` when present.  A
    directory name is only a fallback for a skill without a declared name; it
    is not treated as an alias when the two differ.  Current homes expose no
    explicit skill alias field, and plugin manifests enumerate paths rather
    than alternate skill ids.
    """

    def __init__(
        self,
        root: Path,
        *,
        plugin_cache_root: Path | None = None,
        settings_paths: Iterable[Path] | None = None,
        installed_plugins_path: Path | None = None,
        user_root: Path | None = None,
    ) -> None:
        self.root = root.resolve()
        self.user_root = (user_root or Path.home()).resolve()
        self.plugin_cache_root = _normalized_path(
            plugin_cache_root or self.user_root / PLUGIN_CACHE_RELATIVE
        )
        self.settings_paths = tuple(
            _normalized_path(path)
            for path in (
                settings_paths
                if settings_paths is not None
                else default_plugin_settings_paths(self.root, self.user_root)
            )
        )
        self.installed_plugins_path = _normalized_path(
            installed_plugins_path
            or self.user_root / INSTALLED_PLUGINS_RELATIVE
        )
        self.diagnostics: list[str] = []
        self.home_counts = {"repo": 0, "plugin_enabled": 0, "plugin_disabled": 0}
        self._locations = self._discover()

    def _enabled_plugins(self) -> dict[str, bool]:
        enabled: dict[str, bool] = {}
        for settings_path in self.settings_paths:
            payload, error = _json_object(settings_path)
            if error:
                self.diagnostics.append(error)
                continue
            raw = payload.get("enabledPlugins", {}) if payload else {}
            if raw is None:
                continue
            if not isinstance(raw, dict):
                self.diagnostics.append(
                    f"{settings_path}: enabledPlugins must be an object"
                )
                continue
            for plugin_id, state in raw.items():
                if isinstance(plugin_id, str) and isinstance(state, bool):
                    enabled[plugin_id] = state
                else:
                    self.diagnostics.append(
                        f"{settings_path}: enabledPlugins entries must be string:boolean"
                    )
        return enabled

    def _installed_plugin_ids(self) -> dict[Path, set[str]]:
        payload, error = _json_object(self.installed_plugins_path)
        if error:
            self.diagnostics.append(error)
            return {}
        if not payload:
            return {}
        raw_plugins = payload.get("plugins", payload)
        if not isinstance(raw_plugins, dict):
            self.diagnostics.append(
                f"{self.installed_plugins_path}: plugins must be an object"
            )
            return {}
        result: dict[Path, set[str]] = defaultdict(set)
        for plugin_id, raw_installs in raw_plugins.items():
            if not isinstance(plugin_id, str):
                continue
            installs = raw_installs if isinstance(raw_installs, list) else [raw_installs]
            for install in installs:
                if not isinstance(install, dict):
                    continue
                raw_path = install.get("installPath")
                if isinstance(raw_path, str) and raw_path:
                    result[_normalized_path(Path(raw_path))].add(plugin_id)
        return result

    def _plugin_roots(self) -> list[tuple[Path, Path, str, str]]:
        """Return exact cache/<market>/<plugin>/<version>/skills homes."""
        roots: list[tuple[Path, Path, str, str]] = []
        cache = self.plugin_cache_root
        if not cache.is_dir():
            return roots
        for marketplace in sorted(cache.iterdir(), key=lambda path: path.name.casefold()):
            if not marketplace.is_dir():
                continue
            for plugin in sorted(marketplace.iterdir(), key=lambda path: path.name.casefold()):
                if not plugin.is_dir():
                    continue
                for version in sorted(plugin.iterdir(), key=lambda path: path.name.casefold()):
                    skills = version / "skills"
                    if version.is_dir() and skills.is_dir():
                        roots.append((version, skills, marketplace.name, plugin.name))
        return roots

    def _plugin_ids(
        self,
        plugin_root: Path,
        marketplace: str,
        plugin_directory: str,
        installed: dict[Path, set[str]],
    ) -> tuple[str, ...]:
        candidates = set(installed.get(_normalized_path(plugin_root), set()))
        candidates.add(f"{plugin_directory}@{marketplace}")
        manifest_path = plugin_root / ".claude-plugin/plugin.json"
        manifest, error = _json_object(manifest_path)
        if error:
            self.diagnostics.append(error)
        manifest_name = manifest.get("name") if manifest else None
        if isinstance(manifest_name, str) and manifest_name:
            candidates.add(
                manifest_name if "@" in manifest_name else f"{manifest_name}@{marketplace}"
            )
        return tuple(sorted(candidates, key=str.casefold))

    def _index_home(
        self,
        result: dict[str, list[SkillLocation]],
        home: Path,
        *,
        home_kind: str,
        enabled: bool,
        plugin_ids: tuple[str, ...] = (),
    ) -> None:
        try:
            skill_directories = sorted(home.iterdir(), key=lambda path: path.name.casefold())
        except OSError as exc:
            self.diagnostics.append(f"{home}: {exc}")
            return
        for skill_directory in skill_directories:
            if not skill_directory.is_dir():
                continue
            skill_file = skill_directory / "SKILL.md"
            if not skill_file.is_file():
                continue
            declared_name, error = _skill_frontmatter_name(skill_file)
            if error:
                self.diagnostics.append(f"{skill_file}: {error}; using directory identity")
            identifier = declared_name or skill_directory.name
            identity_source = "frontmatter:name" if declared_name else "directory-fallback"
            result[identifier].append(
                SkillLocation(
                    identifier=identifier,
                    skill_file=skill_file,
                    home=home,
                    home_kind=home_kind,
                    enabled=enabled,
                    identity_source=identity_source,
                    plugin_ids=plugin_ids,
                )
            )

    def _discover(self) -> dict[str, tuple[SkillLocation, ...]]:
        result: dict[str, list[SkillLocation]] = defaultdict(list)
        for relative in REPO_SKILL_HOMES:
            home = self.root / relative
            if not home.is_dir():
                continue
            self.home_counts["repo"] += 1
            self._index_home(result, home, home_kind=relative.as_posix(), enabled=True)

        enabled_plugins = self._enabled_plugins()
        installed = self._installed_plugin_ids()
        for plugin_root, home, marketplace, plugin_directory in self._plugin_roots():
            plugin_ids = self._plugin_ids(
                plugin_root, marketplace, plugin_directory, installed
            )
            enabled = any(enabled_plugins.get(plugin_id) is True for plugin_id in plugin_ids)
            count_key = "plugin_enabled" if enabled else "plugin_disabled"
            self.home_counts[count_key] += 1
            self._index_home(
                result,
                home,
                home_kind="plugin-cache",
                enabled=enabled,
                plugin_ids=plugin_ids,
            )
        return {
            identifier: tuple(sorted(locations, key=lambda item: str(item.skill_file)))
            for identifier, locations in result.items()
        }

    @property
    def identifiers(self) -> frozenset[str]:
        return frozenset(self._locations)

    def resolve(self, identifier: str) -> SkillResolution:
        locations = self._locations.get(identifier, ())
        if any(location.enabled for location in locations):
            state = "enabled"
        elif locations and all(location.home_kind == "plugin-cache" for location in locations):
            state = "plugin-disabled"
        else:
            state = "absent"
        return SkillResolution(identifier, state, locations)


def registry_publication_state(root: Path) -> str:
    """Classify the validator registry as published, withheld, or broken.

    Public projections deliberately omit the registry, while maintainer trees
    track it.  Absence therefore needs one extra fact before it can be
    interpreted: an untracked path is ``not-published``; a tracked-but-missing
    path is a real failure.  Extracted public archives have no Git metadata, so
    they take the same non-published path as a public clone.
    """
    registry_path = root / REGISTRY_RELATIVE
    if registry_path.is_file():
        return "published"

    try:
        worktree = subprocess.run(
            ["git", "-C", str(root), "rev-parse", "--is-inside-work-tree"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        )
    except OSError:
        return "unknown" if (root / ".git").exists() else "not-published"
    if worktree.returncode != 0:
        return "unknown" if (root / ".git").exists() else "not-published"

    try:
        tracked = subprocess.run(
            [
                "git",
                "-C",
                str(root),
                "ls-files",
                "--error-unmatch",
                "--",
                REGISTRY_RELATIVE.as_posix(),
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        )
    except OSError:
        return "unknown"
    if tracked.returncode == 0:
        return "missing"
    if tracked.returncode != 1:
        return "unknown"

    # The index alone loses the distinction during a staged deletion. A
    # maintainer must not silently enter public validation by removing the TSV.
    try:
        head = subprocess.run(
            ["git", "-C", str(root), "rev-parse", "--verify", "--quiet", "HEAD"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        )
        if head.returncode == 1:  # An unborn branch has only an index.
            return "not-published"
        if head.returncode != 0:
            return "unknown"
        committed = subprocess.run(
            ["git", "-C", str(root), "ls-tree", "--name-only", "HEAD", "--",
             REGISTRY_RELATIVE.as_posix()],
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            check=False,
        )
    except OSError:
        return "unknown"
    if committed.returncode != 0:
        return "unknown"
    return "missing" if committed.stdout else "not-published"


def emit_registry_configuration(state: str) -> int:
    """Emit a typed result when registry-backed validation cannot start."""
    if state == "not-published":
        result_status = "not-applicable"
        summary_status = "pass"
        code = "registry-not-published"
        message = (
            "shared skill-tool registry is withheld from this tree by export policy; "
            "registry-backed capability validation is not applicable"
        )
        return_code = 0
    elif state == "missing":
        result_status = "fail"
        summary_status = "fail"
        code = "missing-registry"
        message = (
            "shared skill-tool registry is tracked by this tree but missing; "
            "capability validation failed closed"
        )
        return_code = 1
    else:
        result_status = "could-not-run"
        summary_status = "could-not-run"
        code = "registry-publication-undetermined"
        message = (
            "could not determine whether the absent shared skill-tool registry "
            "belongs to this distribution"
        )
        return_code = 2

    print(
        json.dumps(
            {
                "type": "registry-degradation",
                "file": REGISTRY_RELATIVE.as_posix(),
                "status": result_status,
                "code": code,
                "message": message,
            },
            ensure_ascii=False,
            sort_keys=True,
        )
    )
    print(
        json.dumps(
            {
                "type": "summary",
                "files": 0,
                "passed": 0,
                "failed": 1 if result_status == "fail" else 0,
                "could_not_run": 1 if result_status == "could-not-run" else 0,
                "not_applicable": 1 if result_status == "not-applicable" else 0,
                "status": summary_status,
            },
            ensure_ascii=False,
            sort_keys=True,
        )
    )
    return return_code


@dataclass(frozen=True)
class Finding:
    code: str
    message: str
    line: int | None = None

    def as_dict(self) -> dict[str, object]:
        result: dict[str, object] = {"code": self.code, "message": self.message}
        if self.line is not None:
            result["line"] = self.line
        return result


@dataclass(frozen=True)
class ToolUse:
    name: str
    lane: str
    state: str
    cost: str
    step: str
    line: int

    def as_dict(self) -> dict[str, object]:
        return {
            "name": self.name,
            "lane": self.lane,
            "state": self.state,
            "cost": self.cost,
            "step": self.step,
            "line": self.line,
        }


def read_tsv(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle, delimiter="\t"))


def parse_frontmatter(text: str) -> tuple[dict[str, str], int, list[Finding]]:
    lines = text.splitlines()
    findings: list[Finding] = []
    if not lines or lines[0].strip() != "---":
        return {}, 0, [Finding("frontmatter-missing", "file must begin with ---", 1)]
    try:
        end = next(index for index, line in enumerate(lines[1:], 1) if line.strip() == "---")
    except StopIteration:
        return {}, 0, [Finding("frontmatter-unclosed", "frontmatter has no closing ---", 1)]

    frontmatter: dict[str, str] = {}
    for index, line in enumerate(lines[1:end], 2):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if ":" not in line:
            findings.append(Finding("frontmatter-syntax", "frontmatter line has no colon", index))
            continue
        key, value = line.split(":", 1)
        key = key.strip()
        if key in frontmatter:
            findings.append(Finding("frontmatter-duplicate", f"duplicate key: {key}", index))
        frontmatter[key] = value.strip().strip('"').strip("'")
    return frontmatter, end + 1, findings


def table_cells(line: str) -> list[str]:
    return [cell.strip() for cell in line.strip().strip("|").split("|")]


def registry_lanes(value: str) -> set[str]:
    return {part.strip() for part in re.split(r"[|,]", value) if part.strip()}


def lane_supported(lane: str, registered: set[str]) -> bool:
    return lane in LANES and (
        lane in registered or ("all" in registered and lane in CARD_MODEL_LANES)
    )


def add_once(items: list[ToolUse], use: ToolUse) -> None:
    if use not in items:
        items.append(use)


def unavailable_reason(rows: Iterable[dict[str, str]]) -> str | None:
    """Return a typed needs_tool reason when registry evidence names a provider failure."""
    evidence = " ".join(
        " ".join(
            row.get(field, "")
            for field in ("invocation", "evidence", "notes")
        )
        for row in rows
    ).lower()
    if re.search(r"(?:http\s*)?(?:401|403)\b|auth(?:entication)?[_ -]?failed|auth[- ]pending", evidence):
        return "auth"
    if re.search(r"(?:http\s*)?402\b|insufficient (?:credit|fund)|budget[- ]exhaust", evidence):
        return "budget"
    if re.search(r"(?:http\s*)?429\b|rate[- _]?limit", evidence):
        return "rate_limited"
    return None


def higgsfield_method(use: ToolUse, rows: Iterable[dict[str, str]]) -> str | None:
    lowered = use.name.lower()
    if lowered == "higgsfield raw generation":
        return "generate_image"
    if lowered == "higgsfield non-generation surface":
        return "non_generation_surface"
    if not lowered.startswith("higgsfield__"):
        return None
    method = lowered.split("higgsfield__", 1)[-1]
    return re.sub(r"[^a-z0-9]+", "_", method).strip("_")


def guarded_replace(text: str, old: str, new: str, fixture_name: str) -> str:
    """Mutate exactly one fixture token and fail loudly when the source drifted."""
    mutated = text.replace(old, new, 1)
    if mutated == text:
        raise AssertionError(f"{fixture_name} fixture did not contain required token {old!r}")
    return mutated


def parse_tools(cell: str, step: str, line_number: int) -> tuple[list[ToolUse], list[Finding]]:
    if cell == "—":
        return [], []
    uses: list[ToolUse] = []
    findings: list[Finding] = []
    matches = list(TOOL_TUPLE_RE.finditer(cell))
    residual = TOOL_TUPLE_RE.sub("", cell)
    if not matches or not re.fullmatch(r"[\s,]*", residual):
        findings.append(
            Finding(
                "tool-grammar",
                "tools must use `tool` (lane · state · cost_tier), separated by commas",
                line_number,
            )
        )
    for match in matches:
        uses.append(
            ToolUse(
                name=match.group("name").strip(),
                lane=match.group("lane").strip(),
                state=match.group("state").strip(),
                cost=match.group("cost").strip(),
                step=step,
                line=line_number,
            )
        )
    return uses, findings


def parse_skills(cell: str, line_number: int) -> tuple[list[tuple[str, str]], list[Finding]]:
    if cell == "—":
        return [], []
    matches = list(SKILL_TUPLE_RE.finditer(cell))
    residual = SKILL_TUPLE_RE.sub("", cell)
    findings: list[Finding] = []
    if not matches or not re.fullmatch(r"[\s,;]*(?:—\s*stale)?[\s,;]*", residual):
        findings.append(
            Finding(
                "skill-grammar",
                "skills must use `skill` (SKILL.md|authored|stub|untyped)",
                line_number,
            )
        )
    return [(match.group("name").strip(), match.group("label")) for match in matches], findings


def parse_specialists(cell: str, line_number: int) -> tuple[list[str], list[Finding]]:
    names = [name.strip() for name in re.findall(r"`([^`]+)`", cell)]
    residual = re.sub(r"`[^`]+`", "", cell)
    findings: list[Finding] = []
    if not names or not re.fullmatch(r"[\s,+]*(?:if [A-Za-z0-9_ /+-]+)?", residual):
        findings.append(
            Finding(
                "specialist-grammar",
                "specialists must be backticked IDs separated by commas, with only + and a trailing if clause allowed",
                line_number,
            )
        )
    return names, findings


def duplicate_catalog_names(names: list[str]) -> list[str]:
    """Names listed more than once in the skill catalog.

    `validate_catalog_registry` reported `catalog_count` and `catalog_unique_count`
    side by side and never compared them, so a duplicated catalog line printed
    "154 / 153, status: pass" and exited 0. A per-name registry lookup cannot
    substitute: each occurrence of a duplicate resolves to the same single
    registry row, so every one of them passes on its own.
    """
    return sorted({name for name, count in Counter(names).items() if count > 1})


@dataclass(frozen=True)
class RetiredSkillReference:
    name: str
    line: int
    kind: str
    reason: str


def skill_reference_blocks(text: str) -> Iterable[tuple[int, str, str]]:
    """Keep field, table, list-item and paragraph boundaries (including wraps).

    These are syntactic contexts, not per-file or per-identifier exceptions.
    Evidence fields describe measurements; Skills cells declare dependencies.
    Other prose is classified separately, so a negation in Notes cannot mute a
    dependency in the step table, or a later instruction in the same paragraph.
    """
    pending: list[str] = []
    start = 1
    kind = "prose"
    frontmatter = False
    mention_section = False
    for number, line in enumerate(text.splitlines(), 1):
        stripped = line.strip()
        field = re.match(r"^([A-Za-z_][\w-]*):", line) if frontmatter else None
        heading = re.match(r"^#{1,6}\s+(.+)", stripped)
        bullet = bool(re.match(r"^\s*(?:[-*+] |\d+[.)] )", line))
        boundary = (
            not stripped or stripped == "---" or field or heading or bullet
            or stripped.startswith("|")
        )
        if boundary and pending:
            yield start, "\n".join(pending), kind
            pending = []
        if number == 1 and stripped == "---":
            frontmatter = True
            continue
        if frontmatter and stripped == "---":
            frontmatter = False
            continue
        if heading:
            mention_section = bool(re.fullmatch(
                r"(?:history|historical (?:notes|context|references)|references|evidence|bibliography)",
                heading.group(1), re.IGNORECASE,
            ))
        if not stripped:
            continue
        if not pending:
            start = number
            kind = (
                f"field:{field.group(1)}" if field else
                "table" if stripped.startswith("|") else
                "reference" if heading or mention_section else
                "list" if bullet else "prose"
            )
        pending.append(line)
        if kind == "table":
            yield start, line, kind
            pending = []
    if pending:
        yield start, "\n".join(pending), kind


def prose_skill_reference_kind(block: str, start: int, end: int, kind: str) -> tuple[str, str]:
    """Classify the occurrence's clause, not any negation elsewhere in the file.

    Operational lists and instructions are demands. Descriptive narrative,
    reference sections and explicit denials are mentions. This deliberately
    treats `Use X methodology` as an instruction but `the X methodology` as a
    citation. Demand declarations take precedence over narrative vocabulary.
    """
    boundaries = list(re.finditer(r"[.!?;](?:\s+|$)|\b(?:but|however)\b", block))
    left = max((match.end() for match in boundaries if match.end() <= start), default=0)
    right = min((match.start() for match in boundaries if match.start() >= end), default=len(block))
    prefix = re.sub(r"[`*_]", "", block[left:start]).strip()
    suffix = re.sub(r"[`*_]", "", block[end:right]).strip()
    clause = re.sub(r"[`*_]", "", block[left:right])
    negative_action = (
        r"\b(?:do(?:es)? not|must not|should not|never|cannot|can't|no longer)\s+"
        r"(?:use|uses|invoke|run|load|require|need|depend on|support)\b"
    )
    actions = list(re.finditer(
        negative_action + r"|\b(?:use|invoke|run|load|require|need|apply)\b",
        prefix, re.IGNORECASE,
    ))
    if (
        (actions and re.fullmatch(negative_action, actions[-1].group(), re.IGNORECASE))
        or re.search(r"\b(?:without|not|no)(?:\s+the)?$", prefix, re.IGNORECASE)
        or re.match(
            r"(?:(?:is|are|was|were)\s+)?(?:not|never|no longer)\s+"
            r"(?:required|needed|available|used|invokable|a dependency)\b",
            suffix, re.IGNORECASE,
        )
    ):
        return "mention", "explicit-negation"
    if re.search(
        r"\b(?:must|shall|mandatory|requir(?:e[sd]?|ing)|needs?|depends? on|rel(?:y|ies) on|dependenc(?:y|ies)|"
        r"use|using|invoke|run|execute|load|apply|wired|gated|validated)\b|"
        r"\b(?:I|we|system|agent|workflow|card)\s+(?:uses|runs|invokes|supports)\b",
        clause, re.IGNORECASE,
    ):
        return "demand", "instruction"
    if kind == "list" and not re.search(
        r"\b(?:historical|history|mention(?:s|ed)?|formerly|superseded|archived|retired|deprecated|unavailable)\b",
        clause, re.IGNORECASE,
    ):
        return "demand", "operational-list"
    return "mention", "descriptive-reference"


def retired_skill_references(
    text: str, retired: dict[str, list[str]]
) -> list[RetiredSkillReference]:
    """Classify exact identifiers, deduplicated by (identifier, line, kind).

    A line can contain both a mention and a demand on the same name; neither
    erases the other. The reason is reported with mentions for cleanup review.
    """
    if not retired:
        return []
    pattern = re.compile(
        r"(?<![\w-])(?:"
        + "|".join(re.escape(name) for name in sorted(retired))
        + r")(?![\w-])"
    )
    references: dict[tuple[str, int, str], RetiredSkillReference] = {}
    for number, block, context in skill_reference_blocks(text):
        # Identifier spellings are data: e.g. fixture-retired must not supply
        # the narrative word "retired" and turn an operational list into history.
        semantic_block = pattern.sub(lambda match: " " * len(match.group()), block)
        for match in pattern.finditer(block):
            if context in {"field:state_evidence", "field:state_reason"}:
                kind, reason = "mention", context.removeprefix("field:")
            elif context.startswith("field:"):
                kind, reason = "demand", "frontmatter-declaration"
            elif (
                context == "table" and block[:match.start()].count("|") == 4
                and STEP_SHAPED_RE.match(table_cells(block)[0])
            ):
                kind, reason = "demand", "step-skills-cell"
            else:
                # Gate/Overlay cells are operational policy too, but can also
                # explicitly prohibit a dependency. Classify that cell alone.
                if (
                    context == "table" and block[:match.start()].count("|") == 5
                    and STEP_SHAPED_RE.match(table_cells(block)[0])
                ):
                    cell_start = block.rfind("|", 0, match.start()) + 1
                    cell_end = block.find("|", match.end())
                    cell_end = len(block) if cell_end < 0 else cell_end
                    kind, reason = prose_skill_reference_kind(
                        semantic_block[cell_start:cell_end],
                        match.start() - cell_start, match.end() - cell_start, "list",
                    )
                else:
                    kind, reason = prose_skill_reference_kind(semantic_block, match.start(), match.end(), context)
            line = number + block.count("\n", 0, match.start())
            name = match.group()
            references[(name, line, kind)] = RetiredSkillReference(name, line, kind, reason)
    return sorted(references.values(), key=lambda ref: (ref.line, ref.name, ref.kind))


class Validator:
    def __init__(self, root: Path) -> None:
        self.root = root
        registry = read_tsv(root / REGISTRY_RELATIVE)
        self.registry_names = Counter(
            row["name"] for row in registry if row.get("name")
        )
        self.tools: dict[str, list[dict[str, str]]] = defaultdict(list)
        self.skills: dict[str, list[dict[str, str]]] = defaultdict(list)
        for row in registry:
            target = self.tools if row["record_kind"] == "tool" else self.skills
            target[row["name"]].append(row)
        runtime_rows = read_tsv(root / "shared/specialist-runtime-map.tsv")
        self.specialists = Counter(row["specialist"] for row in runtime_rows)

    def retired_only_skills(self) -> dict[str, list[str]]:
        """Archive rows are legal; only a demand with no real successor fails.

        Retirement is determined from the declared path even when that file
        is missing. A second registry row alone does not prove a live successor:
        it must name an existing, non-retired document with authored/yes state.
        """
        root = self.root.resolve()
        retired_root = root / RETIRED_SKILLS_RELATIVE
        resolved_retired_root = retired_root.resolve()
        retired: dict[str, list[str]] = {}
        for name, rows in self.skills.items():
            archived: list[str] = []
            live = False
            for row in rows:
                declared_path = row.get("path_or_source", "").strip()
                if not declared_path:
                    continue
                path = Path(os.path.abspath(root / Path(declared_path).expanduser()))
                if (
                    path.is_relative_to(retired_root)
                    or path.resolve().is_relative_to(resolved_retired_root)
                ):
                    archived.append(declared_path)
                elif (
                    row.get("type") in SKILL_LABELS
                    and row.get("verified_state") in {"authored", "yes"}
                    and path.is_file()
                ):
                    live = True
            if archived and not live:
                retired[name] = sorted(set(archived))
        return retired

    def validate_skill_demand(self) -> dict[str, object]:
        """Census current doctrine, including published capability references.

        Card validation also checks individual cards. This default-run census
        covers the protocol, routing rules and shared briefs and reports unique
        identifiers separately from their reference locations and archive rows.
        Published cards omit private schema fields and tuple annotations, but
        their skill cells and prose still declare dependencies under the same
        mention-versus-demand rules.
        """
        paths = set(discover(self.root))
        for pattern in (
            "shared/capabilities/public/**/*.md",
            "shared/specialists/*.md",
            "shared/protocol.md",
            "shared/routing.md",
        ):
            paths.update(self.root.glob(pattern))
        retired = self.retired_only_skills()
        references: dict[str, list[dict[str, object]]] = defaultdict(list)
        mentions: dict[str, list[dict[str, object]]] = defaultdict(list)
        errors: list[dict[str, object]] = []
        for path in sorted(paths):
            relative = path.relative_to(self.root).as_posix()
            try:
                text = path.read_text(encoding="utf-8")
            except (OSError, UnicodeError) as exc:
                errors.append({"code": "file-read", "file": relative, "message": str(exc)})
                continue
            for ref in retired_skill_references(text, retired):
                location: dict[str, object] = {"file": relative, "line": ref.line}
                if ref.kind == "mention":
                    mentions[ref.name].append({**location, "reason": ref.reason})
                else:
                    references[ref.name].append(location)
        # Scan the canonical source, not generated adapters. An explicit
        # superseded/preferred record is retained migration evidence. A stub
        # record still claims a current document and therefore remains a demand.
        source_relative = SPECIALIST_CAPABILITY_SOURCE_RELATIVE.as_posix()
        try:
            _, source = load_source(self.root)
        except (CapabilitySourceError, UnicodeError, AttributeError, TypeError) as exc:
            errors.append({"code": "capability-source", "file": source_relative, "message": str(exc)})
        else:
            for index, entry in enumerate(source["entries"]):
                for skill_index, skill in enumerate(entry.get("skills", [])):
                    name = skill["id"]
                    if name not in retired:
                        continue
                    location = {
                        "file": source_relative,
                        "json_path": f"$.entries[{index}].skills[{skill_index}].id",
                        "specialist": entry["specialist"],
                        "lane": entry["lane"],
                        "availability": skill["availability"],
                    }
                    if (
                        skill["availability"] == "superseded"
                        and skill["evidence"] == "superseded"
                        and skill["requirement"] == "preferred"
                    ):
                        mentions[name].append({**location, "reason": "declared-superseded"})
                    else:
                        references[name].append(location)
        for name in sorted(references):
            errors.append({
                "code": "skill-retired",
                "name": name,
                "message": f"current doctrine demands retired-only skill {name!r}",
                "registry_paths": retired[name],
                "references": references[name],
            })
        return {
            "type": "skill-demand",
            "file": "current-doctrine",
            "status": "fail" if errors else "pass",
            "errors": errors,
            "scanned_files": len(paths) + 1,
            "retired_identifier_count": len(references.keys() | mentions.keys()),
            "retired_identifiers": sorted(references.keys() | mentions.keys()),
            "demand_count": sum(map(len, references.values())),
            "demand_identifier_count": len(references),
            "demand_identifiers": sorted(references),
            "mention_count": sum(map(len, mentions.values())),
            "mention_identifier_count": len(mentions),
            "mention_identifiers": sorted(mentions),
            "mentions": [
                {"name": name, "registry_paths": retired[name], "references": mentions[name]}
                for name in sorted(mentions)
            ],
        }

    def validate_catalog_registry(self) -> dict[str, object]:
        catalog_path = self.root / "shared/skills/catalog.txt"
        display_path = catalog_path.relative_to(self.root).as_posix()
        try:
            catalog_names = [
                line.strip()
                for line in catalog_path.read_text(encoding="utf-8").splitlines()
                if line.strip() and not line.lstrip().startswith("#")
            ]
        except (OSError, UnicodeError) as exc:
            findings = [Finding("catalog-read", str(exc))]
            catalog_names = []
        else:
            findings = [
                Finding(
                    "catalog-duplicate",
                    f"catalog skill {name!r} is listed more than once",
                )
                for name in duplicate_catalog_names(catalog_names)
            ]
            for name in catalog_names:
                count = self.registry_names[name]
                if count == 0:
                    findings.append(
                        Finding(
                            "catalog-registry-missing",
                            f"catalog skill {name!r} has no registry row",
                        )
                    )
                elif count != 1:
                    findings.append(
                        Finding(
                            "catalog-registry-ambiguous",
                            f"catalog skill {name!r} has {count} registry rows; expected exactly one",
                        )
                    )
            for name, rows in sorted(self.skills.items()):
                for row in rows:
                    if row.get("type") != "invokable":
                        continue
                    declared_path = row.get("path_or_source", "").strip()
                    path = Path(declared_path)
                    if not declared_path or declared_path.startswith("~") or path.is_absolute():
                        continue
                    skill_file = self.root / path
                    if not skill_file.is_file():
                        findings.append(
                            Finding(
                                "registry-skill-file-missing",
                                f"invokable skill {name!r} declares missing repository file "
                                f"{declared_path!r}",
                            )
                        )
        return {
            "type": "catalog-registry",
            "file": display_path,
            "status": "fail" if findings else "pass",
            "errors": [finding.as_dict() for finding in findings],
            "catalog_count": len(catalog_names),
            "catalog_unique_count": len(set(catalog_names)),
        }

    def validate_text(self, text: str, display_path: str, expected_path: Path | None) -> dict[str, object]:
        retired_references = retired_skill_references(text, self.retired_only_skills())
        findings = [
            Finding("skill-retired", f"current demand on retired-only skill {ref.name!r}", ref.line)
            for ref in retired_references if ref.kind == "demand"
        ]
        frontmatter, body_start, frontmatter_findings = parse_frontmatter(text)
        findings.extend(frontmatter_findings)
        for key in REQUIRED_FRONTMATTER:
            if not frontmatter.get(key):
                findings.append(Finding("frontmatter-required", f"missing or empty key: {key}"))

        mode = frontmatter.get("mode", "")
        declared = frontmatter.get("capability_state", "")
        if mode and mode not in MODES:
            findings.append(Finding("mode-invalid", f"invalid mode: {mode}"))
        if declared and declared not in CAPABILITY_STATES:
            findings.append(Finding("capability-state-invalid", f"invalid capability_state: {declared}"))
        if expected_path is not None:
            try:
                capability_relative = expected_path.relative_to(self.root / "shared/capabilities")
            except ValueError:
                findings.append(Finding("path-invalid", "capability is outside shared/capabilities"))
            else:
                expected_mode = capability_relative.parts[0] if len(capability_relative.parts) > 1 else ""
                expected_id = capability_relative.with_suffix("").as_posix()
                if mode and mode != expected_mode:
                    findings.append(
                        Finding("mode-path-mismatch", f"mode {mode!r} does not match path mode {expected_mode!r}")
                    )
                if frontmatter.get("id") and frontmatter["id"] != expected_id:
                    findings.append(
                        Finding("id-path-mismatch", f"id {frontmatter['id']!r} does not match path {expected_id!r}")
                    )

        lines = text.splitlines()
        steps: list[str] = []
        tool_uses: list[ToolUse] = []
        skill_uses: list[tuple[str, str, int]] = []
        specialist_uses: list[tuple[str, int]] = []
        gate_overlay_cells: list[str] = []
        body_lines = list(enumerate(lines[body_start:], body_start + 1))
        step_block_positions: set[int] = set()
        header_positions = [
            position
            for position, (_, line) in enumerate(body_lines)
            if line.lstrip().startswith("|") and table_cells(line) == STEP_HEADER
        ]
        if not header_positions:
            findings.append(Finding("step-header", "missing exact locked step-table header"))
            step_rows: list[tuple[int, str]] = []
        else:
            step_block_positions.add(header_positions[0])
            if len(header_positions) > 1:
                findings.append(
                    Finding("step-header-duplicate", "multiple locked step-table headers found")
                )
            step_rows = []
            for position, (index, line) in enumerate(
                body_lines[header_positions[0] + 1 :], header_positions[0] + 1
            ):
                if not line.lstrip().startswith("|"):
                    break
                step_block_positions.add(position)
                step_rows.append((index, line))
            if not step_rows or table_cells(step_rows[0][1]) != STEP_SEPARATOR:
                findings.append(
                    Finding(
                        "step-separator",
                        "locked step-table header must be followed by the exact five-column separator",
                        step_rows[0][0] if step_rows else body_lines[header_positions[0]][0] + 1,
                    )
                )

        for position, (index, line) in enumerate(body_lines):
            if position in step_block_positions or not line.lstrip().startswith("|"):
                continue
            cells = table_cells(line)
            if cells and STEP_SHAPED_RE.match(cells[0]):
                findings.append(
                    Finding(
                        "step-row-out-of-block",
                        "step-shaped pipe rows may only appear inside the canonical step-table block",
                        index,
                    )
                )

        for row_position, (index, line) in enumerate(step_rows):
            cells = table_cells(line)
            if cells == STEP_SEPARATOR:
                if row_position != 0:
                    findings.append(
                        Finding(
                            "step-row-malformed",
                            "the step-table separator may only appear immediately after the header",
                            index,
                        )
                    )
                continue
            if len(cells) != 5:
                findings.append(Finding("step-columns", "step row must have exactly five columns", index))
                continue
            step_match = STEP_RE.fullmatch(cells[0])
            if not step_match:
                if re.match(r"^\*\*S\d+", cells[0]):
                    findings.append(Finding("step-identifier", f"invalid step cell: {cells[0]!r}", index))
                else:
                    findings.append(
                        Finding(
                            "step-row-malformed",
                            "every row in the step table must begin with a bold **S0** through **S7** identifier",
                            index,
                        )
                    )
                step = f"INVALID@{index}"
            else:
                step = step_match.group(1)
                steps.append(step)
            specialist_tokens, specialist_findings = parse_specialists(cells[1], index)
            specialist_uses.extend((name, index) for name in specialist_tokens)
            findings.extend(specialist_findings)
            parsed_tools, tool_findings = parse_tools(cells[2], step, index)
            tool_uses.extend(parsed_tools)
            findings.extend(tool_findings)
            parsed_skills, skill_findings = parse_skills(cells[3], index)
            skill_uses.extend((name, label, index) for name, label in parsed_skills)
            findings.extend(skill_findings)
            gate_overlay_cells.append(cells[4])

        if not steps:
            findings.append(Finding("steps-missing", "no S0-S7 step rows found"))
        else:
            if len(steps) != len(set(steps)):
                findings.append(Finding("steps-duplicate", "step identifiers must be unique"))
            if steps != sorted(steps, key=lambda value: int(value[1:])):
                findings.append(Finding("steps-order", "step rows must be in ascending order"))
            if "S0" not in steps or "S7" not in steps:
                findings.append(Finding("steps-boundary", "step table must include S0 and S7"))

        for name, line_number in specialist_uses:
            if name in SENTINELS:
                continue
            count = self.specialists[name]
            if count != 1:
                findings.append(
                    Finding(
                        "specialist-registry",
                        f"specialist {name!r} occurs {count} times in the runtime map; expected exactly once",
                        line_number,
                    )
                )

        forcing_tools: list[ToolUse] = []
        metered: list[ToolUse] = []
        unavailable_reasons: set[str] = set()
        higgsfield_paid_actions: list[ToolUse] = []
        derived_needs_tool = False
        derived_degraded = False
        for use in tool_uses:
            if use.lane not in LANES:
                findings.append(Finding("tool-lane-invalid", f"invalid lane {use.lane!r} for {use.name}", use.line))
            if use.state not in TOOL_STATES:
                findings.append(Finding("tool-state-invalid", f"invalid state {use.state!r} for {use.name}", use.line))
            if use.cost not in COSTS:
                findings.append(Finding("tool-cost-invalid", f"invalid cost {use.cost!r} for {use.name}", use.line))

            candidates = self.tools.get(use.name, [])
            matching = [row for row in candidates if lane_supported(use.lane, registry_lanes(row["lanes"]))]
            if not matching:
                derived_needs_tool = True
                add_once(forcing_tools, use)
                if "/" in use.name:
                    findings.append(
                        Finding(
                            "tool-slash-grouping",
                            f"unregistered slash-grouped tool {use.name!r} is forbidden",
                            use.line,
                        )
                    )
                if (use.lane, use.state, use.cost) != ("unknown", "catalog-absent", "unknown"):
                    findings.append(
                        Finding(
                            "tool-catalog-claim",
                            f"{use.name!r} is absent for lane {use.lane!r}; use unknown · catalog-absent · unknown",
                            use.line,
                        )
                    )
            elif len(matching) > 1:
                derived_states = {row["verified_state"] for row in matching}
                derived_needs_tool |= bool(derived_states & UNAVAILABLE_TOOL_STATES)
                derived_degraded |= bool(derived_states & DEGRADED_TOOL_STATES)
                if derived_states & UNAVAILABLE_TOOL_STATES:
                    reason = unavailable_reason(matching)
                    if reason:
                        unavailable_reasons.add(reason)
                add_once(forcing_tools, use)
                findings.append(
                    Finding(
                        "tool-registry-ambiguous",
                        f"{use.name!r} has multiple registry rows matching lane {use.lane!r}",
                        use.line,
                    )
                )
            elif not (
                use.state == matching[0]["verified_state"] and use.cost == matching[0]["cost_tier"]
            ):
                registered_state = matching[0]["verified_state"]
                compared_states = {registered_state, use.state} & TOOL_STATES
                derived_needs_tool |= bool(compared_states & UNAVAILABLE_TOOL_STATES)
                derived_degraded |= bool(compared_states & DEGRADED_TOOL_STATES)
                if compared_states & UNAVAILABLE_TOOL_STATES:
                    reason = unavailable_reason(matching)
                    if reason:
                        unavailable_reasons.add(reason)
                if registered_state not in LIVE_TOOL_STATES or use.state not in LIVE_TOOL_STATES:
                    add_once(forcing_tools, use)
                expected = sorted({f"{row['verified_state']} · {row['cost_tier']}" for row in matching})
                findings.append(
                    Finding(
                        "tool-registry-mismatch",
                        f"{use.name!r} claims {use.state} · {use.cost}; expected one of {expected}",
                        use.line,
                    )
                )
            elif use.state in UNAVAILABLE_TOOL_STATES:
                derived_needs_tool = True
                reason = unavailable_reason(matching)
                if reason:
                    unavailable_reasons.add(reason)
                add_once(forcing_tools, use)
            elif use.state in DEGRADED_TOOL_STATES:
                derived_degraded = True
                add_once(forcing_tools, use)

            method = higgsfield_method(use, matching)
            if method in HIGGSFIELD_RAW_GENERATION_METHODS:
                derived_needs_tool = True
                add_once(forcing_tools, use)
                findings.append(
                    Finding(
                        "higgsfield-raw-generation-unavailable",
                        "raw Higgsfield generation is unavailable; use the governed "
                        "chrono-media-studio generate_image/generate_video/generate_audio wrapper",
                        use.line,
                    )
                )
            elif method and not any(hint in method for hint in HIGGSFIELD_FREE_READ_HINTS):
                higgsfield_paid_actions.append(use)
            if use.cost == "metered" or any(row["cost_tier"] == "metered" for row in matching):
                metered.append(use)

        for name, label, line_number in skill_uses:
            rows = self.skills.get(name, [])
            label_matches = [row for row in rows if SKILL_LABELS.get(row["type"], "untyped") == label]
            expected_labels = {SKILL_LABELS.get(row["type"], "untyped") for row in rows} or {"untyped"}
            valid = (not rows and label == "untyped") or len(label_matches) == 1
            if not valid:
                code = "skill-registry-mismatch"
                if label == "SKILL.md" and rows and not any(
                    row["type"] == "invokable" for row in rows
                ):
                    code = "skill-promotion-needs-2nd-row"
                findings.append(
                    Finding(
                        code,
                        f"{name!r} is labeled {label!r}; expected one of {sorted(expected_labels)}",
                        line_number,
                    )
                )

        if derived_needs_tool:
            derived = (
                f"needs_tool:{next(iter(unavailable_reasons))}"
                if len(unavailable_reasons) == 1
                else "needs_tool"
            )
        elif derived_degraded:
            derived = "degraded-blueprint"
        else:
            derived = "live"

        generosity = {"needs_tool": 0, "degraded-blueprint": 1, "lane-gated": 2, "live": 3}
        derived_base = derived.split(":", 1)[0]
        if declared in generosity and generosity[declared] > generosity[derived_base]:
            findings.append(
                Finding(
                    "capability-state-overclaim",
                    f"declared {declared!r} is more generous than derived {derived!r}",
                )
            )

        gate_overlay_text = "\n".join(
            [frontmatter.get("gates", ""), frontmatter.get("overlays", ""), *gate_overlay_cells]
        )
        if higgsfield_paid_actions:
            if not re.search(r"\bpaid_media\b", gate_overlay_text):
                findings.append(
                    Finding(
                        "higgsfield-paid-media-gate-missing",
                        "paid Higgsfield utility actions require the paid_media gate",
                    )
                )
            if not re.search(r"\bget_cost:true\b", gate_overlay_text, re.IGNORECASE):
                findings.append(
                    Finding(
                        "higgsfield-cost-preflight-missing",
                        "paid Higgsfield utility actions require get_cost:true before invocation",
                    )
                )

        cost_note = frontmatter.get("cost_note", "")
        lowered_note = cost_note.lower()
        if metered and not (
            "metered" in lowered_note and ("budget" in lowered_note or "rate-limit" in lowered_note)
        ):
            findings.append(
                Finding(
                    "metered-cost-note",
                    "metered tools require a cost_note naming metering and a budget or rate-limit",
                )
            )
        if metered and re.search(r"\bno metered\b|subscription[- ]only", lowered_note):
            findings.append(
                Finding("metered-cost-contradiction", "cost_note contradicts the metered tool tuples")
            )

        return {
            "type": "capability",
            "file": display_path,
            "status": "fail" if findings else "pass",
            "errors": [finding.as_dict() for finding in findings],
            "declared_state": declared or None,
            "derived_state": derived,
            "forcing_tools": [use.as_dict() for use in forcing_tools],
            "metered_tool_count": len(metered),
            "metered_unique_count": len({use.name for use in metered}),
            "metered_tools": sorted({use.name for use in metered}),
            "cost_note": cost_note or None,
            "specialist_occurrences": len(specialist_uses),
            "tool_occurrences": len(tool_uses),
            "skill_occurrences": len(skill_uses),
            "retired_skill_mentions": [
                {"name": ref.name, "line": ref.line, "reason": ref.reason}
                for ref in retired_references if ref.kind == "mention"
            ],
        }

    def validate_path(self, path: Path) -> dict[str, object]:
        try:
            display_path = path.relative_to(self.root).as_posix()
        except ValueError:
            display_path = str(path)
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeError) as exc:
            return {
                "type": "capability",
                "file": display_path,
                "status": "fail",
                "errors": [Finding("file-read", str(exc)).as_dict()],
                "declared_state": None,
                "derived_state": None,
                "forcing_tools": [],
                "metered_tool_count": 0,
                "metered_tools": [],
                "cost_note": None,
                "specialist_occurrences": 0,
                "tool_occurrences": 0,
                "skill_occurrences": 0,
            }
        return self.validate_text(text, display_path, path)


def discover(root: Path) -> list[Path]:
    base = root / "shared/capabilities"
    return sorted(
        path
        for path in base.rglob("*.md")
        if not path.name.startswith("_")
        # A stripped copy has no registry fields. Still scan it for retired
        # skill demands in validate_skill_demand.
        and "public" not in path.relative_to(base).parts
    )


def resolve_paths(root: Path, values: Iterable[str]) -> list[Path]:
    paths = []
    for value in values:
        path = Path(value)
        paths.append(path if path.is_absolute() else root / path)
    return paths


def resolve_capability_alias(mode: str, reference: str) -> tuple[str, str, bool]:
    """Keep the inspector API explicit. A card never selects a workflow."""
    mode = (mode or "").strip()
    reference = (reference or "").strip()
    if mode and mode not in MODES:
        raise ValueError("Named modes are retired. Use light, build, media or security.")
    if "/" in reference and reference.split("/", 1)[0] != mode:
        raise ValueError(f"capability mode mismatch: {mode!r} and {reference!r}")
    return mode, reference, False


def add_fix_hints(result: dict[str, object]) -> dict[str, object]:
    """Copy one result and add one-line remedies for explainable findings."""
    explained = dict(result)
    errors = result.get("errors")
    if isinstance(errors, list):
        explained_errors: list[object] = []
        for error in errors:
            if not isinstance(error, dict):
                explained_errors.append(error)
                continue
            explained_error = dict(error)
            hint = FIX_HINTS.get(str(error.get("code", "")))
            if hint:
                explained_error["hint"] = hint
            explained_errors.append(explained_error)
        explained["errors"] = explained_errors
    return explained


def emit_results(results: list[dict[str, object]], explain: bool = False) -> int:
    for result in results:
        output = add_fix_hints(result) if explain else result
        print(json.dumps(output, ensure_ascii=False, sort_keys=True))
    failed = sum(result["status"] == "fail" for result in results)
    summary = {
        "type": "summary",
        "files": len(results),
        "passed": len(results) - failed,
        "failed": failed,
        "status": "fail" if failed else "pass",
    }
    print(json.dumps(summary, ensure_ascii=False, sort_keys=True))
    return 1 if failed else 0


# ---------------------------------------------------------------------------
# Self-test fixtures
# ---------------------------------------------------------------------------
# Fixture rule: a fixture's INTENDED defect must never be produced by a real
# skill / tool / specialist whose registry status can change. Wave 2 authored
# `requirements-elicitation` (stub -> authored); that single flip silently
# deleted the `composite` fixture's skill-registry-mismatch and turned this
# self-test red for a reason nothing in the diff named. Because a negative
# fixture only asserts that its expected codes are a SUBSET of the emitted
# codes, such a flip is silent coverage loss, not a loud failure. Exactly three
# fixture constructions are allowed:
#
#   1. synthetic - the defect comes from a guaranteed-absent id (ABSENT_*) or an
#      intrinsically invalid literal (a multi-lane tuple, an unbolded step row).
#      No registry can flip it. Prefer this.
#   2. registry-derived - the fixture must name a real entity because the rule
#      under test keys on that name (Higgsfield cost
#      preflight). Every mutable field - verified_state, cost_tier, and the
#      declared capability_state derived from them - is read from the registry
#      at build time, so the fixture cannot desynchronise from it; only
#      structural fields (tool name, lane) stay literal.
#   3. precondition-guarded - the defect is *about* real registry state (typed
#      dead-key reasons; a metered tuple inside a real golden card). The
#      assumption is asserted, and drift is reported as a named precondition
#      failure instead of an opaque expected-vs-actual error-set diff.
#
# Never add a real registry name to the ABSENT_* ids, and never hardcode a real
# entity's status into a fixture again.

ABSENT_SPECIALIST = "phantom-specialist"
ABSENT_SKILL = "fake-skill"
ABSENT_TOOL = "missing-tool"
ABSENT_TOOL_ALT = "evil-tool"
READ_CARD = "shared/capabilities/modeless/light.md"
METERED_CARD = "shared/capabilities/modeless/media.md"


@dataclass(frozen=True)
class ToolRef:
    """A fixture tool tuple whose mutable fields come from the live registry."""

    text: str
    state: str
    cost: str

    @property
    def declared_state(self) -> str:
        """The capability_state the validator will derive from this single tool."""
        if self.state in LIVE_TOOL_STATES:
            return "live"
        if self.state in DEGRADED_TOOL_STATES:
            return "degraded-blueprint"
        return "needs_tool"

    @property
    def cost_note(self) -> str:
        """A cost_note that satisfies the metered guard for this tool's cost tier."""
        return "metered with budget ceiling" if self.cost == "metered" else "subscription only"


@dataclass
class FixtureSuite:
    """Self-test fixtures plus the drift diagnostics collected while building them."""

    positives: dict[str, str]
    negatives: dict[str, tuple[str, set[str]]]
    negative_expected_paths: dict[str, Path]
    dead_key_fixtures: dict[str, str]
    preconditions: list[str]


REQUIRED_SELF_TEST_NEGATIVES: dict[str, frozenset[str]] = {
    "frontmatter-required": frozenset({"frontmatter-required"}),
    "id-path-mismatch": frozenset({"id-path-mismatch"}),
    "metered-without-guard": frozenset({"metered-cost-note"}),
    "steps-missing": frozenset({"steps-missing"}),
    "tool-state-invalid": frozenset({"tool-state-invalid"}),
}


def policy_fixture(
    fixture_id: str,
    declared_state: str,
    tool_tuple: str,
    gate: str = "—",
    cost_note: str = "subscription only",
    budget_control: str | None = None,
) -> str:
    budget_line = f"budget_control: {budget_control}\n" if budget_control else ""
    return f"""---
id: modeless/{fixture_id}
mode: modeless
title: Policy fixture {fixture_id}
capability_state: {declared_state}
state_reason: Self-test policy fixture.
state_evidence: Self-test registry evidence.
overlays: []
gates: []
cost_note: {cost_note}
{budget_line}---
| Step | Specialists | Tools `(lane · state · cost_tier)` | Skills `(type)` | Gate / Overlay |
|---|---|---|---|---|
| **S0** Intake | `Chrono` | — | — | — |
| **S3** Produce | `Chrono` | {tool_tuple} | — | {gate} |
| **S7** Capture | `Chrono` | — | — | — |
"""


def golden_cards(validator: Validator) -> dict[str, str]:
    """Positive controls in memory. No dispatchable cards are installed."""
    cards = {}
    for name in WORK_TYPES:
        tool = "generate_image" if name == "media" else "arxiv_search"
        rows = [row for row in validator.tools.get(tool, [])
                if lane_supported("claude", registry_lanes(row["lanes"]))]
        # A missing/ambiguous row must be reported by the real validator.
        state, cost = ((rows[0]["verified_state"], rows[0]["cost_tier"])
                       if len(rows) == 1 else ("needs-research", "unknown"))
        ref = ToolRef(f"`{tool}` (claude · {state} · {cost})", state, cost)
        card = policy_fixture(name, ref.declared_state, ref.text,
                              gate="paid_media get_cost:true" if name == "media" else "—",
                              cost_note=ref.cost_note)
        cards[f"shared/capabilities/modeless/{name}.md"] = guarded_replace(
            card, "Produce | `Chrono`", f"Produce | `{name}`", name
        )
    return cards


def first_step_tool_tuple(text: str) -> tuple[re.Match[str], int] | None:
    """Locate the first tool tuple inside a step row's Tools cell.

    Fixtures that mutate a real card must anchor on the same cell the validator
    parses; searching the whole document also matches the prose and the header's
    `(lane · state · cost_tier)` legend.
    """
    offset = 0
    for line in text.splitlines(keepends=True):
        segments = line.split("|")
        if line.lstrip().startswith("|") and len(segments) >= 5:
            cells = table_cells(line)
            if len(cells) == len(STEP_HEADER) and STEP_RE.match(cells[0]):
                match = TOOL_TUPLE_RE.search(segments[3])
                if match is not None:
                    return match, offset + len("|".join(segments[:3])) + 1
        offset += len(line)
    return None


def build_self_test_fixtures(
    validator: Validator, golden_text: dict[str, str]
) -> FixtureSuite:
    """Build every self-test fixture under the fixture rule documented above."""
    preconditions: list[str] = []

    def registry_row(name: str, lane: str, fixture: str) -> dict[str, str] | None:
        rows = [
            row
            for row in validator.tools.get(name, [])
            if lane_supported(lane, registry_lanes(row["lanes"]))
        ]
        if len(rows) != 1:
            preconditions.append(
                f"{fixture}: registry holds {len(rows)} rows for tool {name!r} on lane "
                f"{lane!r}; expected exactly 1 - repoint the fixture at a live registry row"
            )
            return None
        return rows[0]

    def tool_ref(name: str, lane: str, fixture: str, cost: str | None = None) -> ToolRef:
        """Registry-derived tuple; `cost` is only pinned when the defect requires it."""
        row = registry_row(name, lane, fixture)
        state = row["verified_state"] if row else "needs-research"
        resolved_cost = cost if cost is not None else (row["cost_tier"] if row else "unknown")
        return ToolRef(f"`{name}` ({lane} · {state} · {resolved_cost})", state, resolved_cost)

    # -- synthetic fixtures -------------------------------------------------
    broken = f"""---
id: modeless/broken
mode: modeless
title: Broken fixture
capability_state: live
state_reason: Deliberate overclaim.
state_evidence: Self-test fixture.
overlays: []
gates: []
cost_note: —
---
| Step | Specialists | Tools `(lane · state · cost_tier)` | Skills `(type)` | Gate / Overlay |
|---|---|---|---|---|
| **S0** | `{ABSENT_SPECIALIST}` | `{ABSENT_TOOL}` (codex · yes · subscription) | `{ABSENT_SKILL}` (authored) | Bad input |
| **S7** | `Chrono` | — | — | Done |
"""
    unbolded_exploit = f"""---
id: modeless/unbolded-exploit
mode: modeless
title: Unbolded malicious step fixture
capability_state: live
state_reason: Deliberately malformed step row.
state_evidence: Self-test fixture.
overlays: []
gates: []
cost_note: —
---
| Step | Specialists | Tools `(lane · state · cost_tier)` | Skills `(type)` | Gate / Overlay |
|---|---|---|---|---|
| **S0** Intake | `Chrono` | — | — | — |
| S3 Produce | `{ABSENT_SPECIALIST}` | `{ABSENT_TOOL_ALT}` (claude · yes · subscription) | `{ABSENT_SKILL}` (authored) | — |
| **S7** Capture | `Chrono` | — | — | — |
"""
    bold_exploit_control = guarded_replace(
        unbolded_exploit, "| S3 Produce |", "| **S3** Produce |", "bold-step-control"
    )
    out_of_block_frontmatter = """---
id: modeless/out-of-block-exploit
mode: modeless
title: Out-of-block malicious step fixture
capability_state: live
state_reason: Deliberately misplaced step row.
state_evidence: Self-test fixture.
overlays: []
gates: []
cost_note: —
---"""
    canonical_minimal_table = """| Step | Specialists | Tools `(lane · state · cost_tier)` | Skills `(type)` | Gate / Overlay |
|---|---|---|---|---|
| **S0** Intake | `Chrono` | — | — | — |
| **S7** Capture | `Chrono` | — | — | — |"""
    out_of_block_payload = (
        f"| **S3** Produce | `{ABSENT_SPECIALIST}` | "
        f"`{ABSENT_TOOL_ALT}` (claude · yes · subscription) | `{ABSENT_SKILL}` (authored) | — |"
    )
    out_of_block_after = (
        f"{out_of_block_frontmatter}\n{canonical_minimal_table}\n\n{out_of_block_payload}\n"
    )
    out_of_block_before = (
        f"{out_of_block_frontmatter}\n{out_of_block_payload}\n{canonical_minimal_table}\n"
    )
    out_of_block_unbolded_after = guarded_replace(
        out_of_block_after, "| **S3** Produce |", "| S3 Produce |", "unbolded-step-row-after-block"
    )
    # A catalog-absent tuple is the one absent-tool shape the validator accepts,
    # so this fixture derives needs_tool with no second defect riding along.
    state_overclaim_fixture = guarded_replace(
        policy_fixture(
            "state-overclaim",
            "needs_tool",
            f"`{ABSENT_TOOL}` (unknown · catalog-absent · unknown)",
        ),
        "capability_state: needs_tool",
        "capability_state: live",
        "state-overclaim",
    )
    structural_fixture = policy_fixture(
        "structural-negative",
        "live",
        "—",
        cost_note="subscription only",
    )
    frontmatter_required_fixture = guarded_replace(
        structural_fixture,
        "title: Policy fixture structural-negative\n",
        "",
        "frontmatter-required",
    )
    steps_missing_fixture = "\n".join(
        structural_fixture.splitlines()[:11]
        + [
            "| Step | Specialists | Tools `(lane · state · cost_tier)` | Skills `(type)` | Gate / Overlay |",
            "|---|---|---|---|---|",
            "",
        ]
    )
    tool_state_invalid_fixture = policy_fixture(
        "tool-state-invalid",
        "needs_tool",
        f"`{ABSENT_TOOL}` (unknown · impossible-state · unknown)",
        cost_note="unknown",
    )
    id_path_mismatch_fixture = policy_fixture(
        "id-path-mismatch",
        "live",
        "—",
        cost_note="subscription only",
    )

    # -- golden-card fixtures: anchored on structure, never on status -------
    read_card = golden_text[READ_CARD]
    multi_lane_text, lane_hits = re.subn(r"\(claude\s*·", "(claude+codex ·", read_card, count=1)
    if not lane_hits:
        preconditions.append(
            f"multi-lane: {READ_CARD} no longer contains a `claude`-lane tool tuple; the "
            "fixture anchors on the lane field so a status flip cannot break it, but the card "
            "must still route one tool through the claude lane"
        )

    registry_mismatch_text = read_card
    located = first_step_tool_tuple(read_card)
    if located is None:
        preconditions.append(
            f"registry-mismatch: no step-row tool tuple found in {READ_CARD}"
        )
    else:
        first_tool, cell_offset = located
        mismatch_name = first_tool.group("name").strip()
        mismatch_lane = first_tool.group("lane").strip()
        mismatch_state = first_tool.group("state").strip()
        mismatch_row = registry_row(mismatch_name, mismatch_lane, "registry-mismatch")
        registered_cost = (
            mismatch_row["cost_tier"] if mismatch_row else first_tool.group("cost").strip()
        )
        # Pick a cost tier that provably differs from the registered one, so the
        # mismatch is guaranteed by construction rather than by today's registry.
        wrong_cost = next(
            (cost for cost in ("unknown", "subscription", "metered", "—") if cost != registered_cost),
            "unknown",
        )
        registry_mismatch_text = (
            read_card[: cell_offset + first_tool.start()]
            + f"`{mismatch_name}` ({mismatch_lane} · {mismatch_state} · {wrong_cost})"
            + read_card[cell_offset + first_tool.end() :]
        )

    metered_card = golden_text[METERED_CARD]
    if not re.search(r"·\s*metered\s*\)", metered_card):
        preconditions.append(
            f"metered-without-guard: {METERED_CARD} no longer declares a metered tool "
            "tuple, so stripping its cost_note cannot raise metered-cost-note - repoint the "
            "fixture at a card that still routes a metered tool"
        )
    metered_without_guard = re.sub(
        r"(?m)^cost_note:.*$", "cost_note: —", metered_card, count=1
    )
    if metered_without_guard == metered_card:
        preconditions.append(
            f"metered-without-guard: no cost_note line to strip in {METERED_CARD}"
        )

    # -- registry-derived policy fixtures -----------------------------------
    grounding = tool_ref("Google Search grounding", "gemini", "grounding-live-positive")
    higgs_free_read = tool_ref(
        "higgsfield__models_explore", "claude", "higgs-free-read-positive"
    )
    positives = {
        "grounding-live-positive": policy_fixture(
            "grounding-live-positive",
            grounding.declared_state,
            grounding.text,
            "claim_to_citation=true reject_unsupported=true",
            grounding.cost_note,
        ),
        "higgs-free-read-positive": policy_fixture(
            "higgs-free-read-positive",
            higgs_free_read.declared_state,
            higgs_free_read.text,
            cost_note=higgs_free_read.cost_note,
        ),
    }

    higgs_raw = tool_ref(
        "Higgsfield raw generation", "none", "higgs-raw-generation-negative"
    )
    higgs_paid = tool_ref(
        "higgsfield__upscale_image", "claude", "higgs-paid-without-cost-preflight"
    )

    negatives: dict[str, tuple[str, set[str]]] = {
        "frontmatter-required": (
            frontmatter_required_fixture,
            {"frontmatter-required"},
        ),
        "id-path-mismatch": (id_path_mismatch_fixture, {"id-path-mismatch"}),
        "steps-missing": (steps_missing_fixture, {"steps-missing"}),
        "tool-state-invalid": (tool_state_invalid_fixture, {"tool-state-invalid"}),
        "composite": (
            broken,
            {
                "specialist-registry",
                "tool-catalog-claim",
                "skill-registry-mismatch",
                # an absent tool derives needs_tool, so `capability_state: live`
                # is a deterministic second defect of this fixture
                "capability-state-overclaim",
            },
        ),
        "multi-lane": (multi_lane_text, {"tool-lane-invalid"}),
        "registry-mismatch": (registry_mismatch_text, {"tool-registry-mismatch"}),
        "state-overclaim": (state_overclaim_fixture, {"capability-state-overclaim"}),
        "metered-without-guard": (metered_without_guard, {"metered-cost-note"}),
        "unbolded-step-row": (
            unbolded_exploit,
            {
                "step-row-malformed",
                "specialist-registry",
                "tool-catalog-claim",
                "skill-registry-mismatch",
                "capability-state-overclaim",
            },
        ),
        "bold-step-control": (
            bold_exploit_control,
            {
                "specialist-registry",
                "tool-catalog-claim",
                "skill-registry-mismatch",
                "capability-state-overclaim",
            },
        ),
        "step-row-after-block": (out_of_block_after, {"step-row-out-of-block"}),
        "step-row-before-header": (out_of_block_before, {"step-row-out-of-block"}),
        "unbolded-step-row-after-block": (
            out_of_block_unbolded_after,
            {"step-row-out-of-block"},
        ),
        "higgs-raw-generation-negative": (
            policy_fixture(
                "higgs-raw-generation-negative",
                # raw generation always forces needs_tool, so `live` is a
                # deliberate overclaim independent of the registry row
                "live",
                higgs_raw.text,
                "paid_media get_cost:true",
                higgs_raw.cost_note,
            ),
            {"capability-state-overclaim", "higgsfield-raw-generation-unavailable"},
        ),
        "higgs-paid-without-cost-preflight": (
            policy_fixture(
                "higgs-paid-without-cost-preflight",
                higgs_paid.declared_state,
                higgs_paid.text,
                "paid_media",
                higgs_paid.cost_note,
            ),
            {"higgsfield-cost-preflight-missing"},
        ),
    }

    # -- precondition-guarded dead-key fixtures ------------------------------
    # These assert the typed needs_tool:<reason> derivation, which is inherently
    # about real registry evidence, so the keys are SELECTED from the registry
    # instead of hardcoded: any auth-typed dead key will do, and losing them all
    # is reported by name rather than as a mystery error-set diff.
    auth_dead: list[tuple[str, str, dict[str, str]]] = []
    for name in sorted(validator.tools):
        rows = validator.tools[name]
        if len(rows) != 1:
            continue
        row = rows[0]
        lanes = sorted(registry_lanes(row["lanes"]))
        if len(lanes) != 1 or lanes[0] not in LANES:
            continue
        if row["verified_state"] not in UNAVAILABLE_TOOL_STATES:
            continue
        if row["cost_tier"] not in COSTS:
            continue
        if unavailable_reason([row]) != "auth":
            continue
        auth_dead.append((name, lanes[0], row))

    dead_key_labels = ("dead-key-auth-primary", "dead-key-auth-secondary")
    dead_key_fixtures: dict[str, str] = {}
    for label, (name, lane, row) in zip(dead_key_labels, auth_dead):
        ref = ToolRef(
            f"`{name}` ({lane} · {row['verified_state']} · {row['cost_tier']})",
            row["verified_state"],
            row["cost_tier"],
        )
        dead_key_fixtures[label] = name
        negatives[label] = (
            policy_fixture(label, "live", ref.text, cost_note=ref.cost_note),
            {"capability-state-overclaim"},
        )
    if len(dead_key_fixtures) < len(dead_key_labels):
        preconditions.append(
            f"{'/'.join(dead_key_labels)}: the registry exposes only {len(auth_dead)} "
            "single-row auth-typed dead tools; the needs_tool:auth derivation check needs "
            f"{len(dead_key_labels)} - restore one or retarget the check at another reason"
        )

    return FixtureSuite(
        positives=positives,
        negatives=negatives,
        negative_expected_paths={
            "id-path-mismatch": Path(
                "shared/capabilities/modeless/different-path-authority.md"
            ),
        },
        dead_key_fixtures=dead_key_fixtures,
        preconditions=preconditions,
    )


def catalog_negative_controls(validator: Validator) -> dict[str, bool]:
    """Exercise catalog validation through real files, including both failure branches."""
    known_skill = next(iter(sorted(validator.skills)), None)
    if known_skill is None:
        return {
            "duplicate-rejected": False,
            "registry-missing-rejected": False,
            "unique-control-passes": False,
        }

    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        registry_target = root / REGISTRY_RELATIVE
        runtime_target = root / "shared/specialist-runtime-map.tsv"
        catalog_target = root / "shared/skills/catalog.txt"
        registry_target.parent.mkdir(parents=True)
        catalog_target.parent.mkdir(parents=True)
        registry_target.write_bytes((validator.root / REGISTRY_RELATIVE).read_bytes())
        runtime_target.write_bytes(
            (validator.root / "shared/specialist-runtime-map.tsv").read_bytes()
        )
        for rows in validator.skills.values():
            for row in rows:
                declared_path = row.get("path_or_source", "").strip()
                path = Path(declared_path)
                if (
                    row.get("type") != "invokable"
                    or not declared_path
                    or declared_path.startswith("~")
                    or path.is_absolute()
                ):
                    continue
                fixture_skill = root / path
                fixture_skill.parent.mkdir(parents=True, exist_ok=True)
                fixture_skill.write_text("self-test repository skill fixture\n", encoding="utf-8")

        catalog_target.write_text(
            f"{known_skill}\n{known_skill}\n{ABSENT_SKILL}\n", encoding="utf-8"
        )
        negative = Validator(root).validate_catalog_registry()
        negative_codes = {error["code"] for error in negative["errors"]}

        catalog_target.write_text(f"{known_skill}\n", encoding="utf-8")
        positive = Validator(root).validate_catalog_registry()

    return {
        "duplicate-rejected": "catalog-duplicate" in negative_codes,
        "registry-missing-rejected": "catalog-registry-missing" in negative_codes,
        "unique-control-passes": positive["status"] == "pass",
    }


def self_test(validator: Validator) -> int:
    catalog_registry_result = validator.validate_catalog_registry()
    golden_text = golden_cards(validator)
    golden_results = [
        validator.validate_text(text, path, validator.root / path)
        for path, text in golden_text.items()
    ]
    mutation_guard_raised = False
    try:
        guarded_replace(
            "no matching state token",
            "capability_state: needs_tool",
            "capability_state: live",
            "mutation-guard",
        )
    except AssertionError:
        mutation_guard_raised = True

    suite = build_self_test_fixtures(validator, golden_text)
    policy_positive_results = {
        name: validator.validate_text(text, f"<self-test-{name}>", None)
        for name, text in suite.positives.items()
    }
    negative_results = {
        name: validator.validate_text(
            text,
            f"<self-test-{name}>",
            (
                validator.root / suite.negative_expected_paths[name]
                if name in suite.negative_expected_paths
                else None
            ),
        )
        for name, (text, _) in suite.negatives.items()
    }
    negative_codes = {
        name: {error["code"] for error in result["errors"]}
        for name, result in negative_results.items()
    }
    # Name the drift instead of leaving an expected-vs-actual set diff to decode.
    negative_failures: dict[str, dict[str, object]] = {}
    for name, (_, expected_codes) in suite.negatives.items():
        missing = sorted(expected_codes - negative_codes[name])
        if negative_results[name]["status"] == "fail" and not missing:
            continue
        negative_failures[name] = {
            "status": negative_results[name]["status"],
            "missing_codes": missing,
            "actual_codes": sorted(negative_codes[name]),
        }
    if "step-row-malformed" in negative_codes.get("bold-step-control", set()):
        negative_failures["bold-step-control"] = {
            "status": negative_results["bold-step-control"]["status"],
            "unexpected_codes": ["step-row-malformed"],
            "actual_codes": sorted(negative_codes["bold-step-control"]),
        }

    typed_failure_checks = {
        "401-auth": unavailable_reason([{"notes": "HTTP 401 Unauthorized"}]) == "auth",
        "403-auth": unavailable_reason([{"notes": "HTTP 403 auth_failed"}]) == "auth",
        "402-budget": unavailable_reason([{"notes": "HTTP 402 budget_exhausted"}]) == "budget",
        "429-rate": unavailable_reason([{"notes": "HTTP 429 rate_limited"}]) == "rate_limited",
    }
    golden_ok = len(golden_results) == len(WORK_TYPES) and all(
        result["status"] == "pass" for result in golden_results
    )
    negatives_ok = not negative_failures
    preconditions_ok = not suite.preconditions
    dead_reasons_ok = bool(suite.dead_key_fixtures) and all(
        negative_results[name]["derived_state"] == "needs_tool:auth"
        for name in suite.dead_key_fixtures
    )
    positives_ok = all(item["status"] == "pass" for item in policy_positive_results.values())
    typed_failures_ok = all(typed_failure_checks.values())
    # Exercised directly, the way `typed_failure_checks` exercises `unavailable_reason`:
    # the catalog check reads a real file, so there is no card fixture that can reach it.
    catalog_duplicate_checks = {
        "flags-a-repeat": duplicate_catalog_names(["a", "b", "a"]) == ["a"],
        "quiet-when-unique": duplicate_catalog_names(["a", "b"]) == [],
    }
    catalog_duplicates_ok = all(catalog_duplicate_checks.values())
    catalog_controls = catalog_negative_controls(validator)
    catalog_controls_ok = all(catalog_controls.values())
    negative_fixture_manifest = {
        name: (
            name in suite.negatives
            and expected_codes.issubset(suite.negatives[name][1])
        )
        for name, expected_codes in REQUIRED_SELF_TEST_NEGATIVES.items()
    }
    negative_fixture_manifest_ok = all(negative_fixture_manifest.values())
    result = {
        "type": "self-test",
        "status": (
            "pass"
            if catalog_registry_result["status"] == "pass"
            and golden_ok
            and negatives_ok
            and positives_ok
            and mutation_guard_raised
            and dead_reasons_ok
            and preconditions_ok
            and typed_failures_ok
            and catalog_duplicates_ok
            and catalog_controls_ok
            and negative_fixture_manifest_ok
            else "fail"
        ),
        "golden_statuses": {result["file"]: result["status"] for result in golden_results},
        "catalog_registry": catalog_registry_result,
        "positive_fixtures": {
            name: {
                "status": item["status"],
                "error_codes": sorted(error["code"] for error in item["errors"]),
            }
            for name, item in policy_positive_results.items()
        },
        "negative_fixtures": {
            name: {
                "status": item["status"],
                "error_codes": sorted(error["code"] for error in item["errors"]),
            }
            for name, item in negative_results.items()
        },
        "mutation_guard": "pass" if mutation_guard_raised else "fail",
        "dead_key_reason_checks": "pass" if dead_reasons_ok else "fail",
        "dead_key_fixtures": suite.dead_key_fixtures,
        "fixture_preconditions": "pass" if preconditions_ok else "fail",
        "typed_failure_checks": typed_failure_checks,
        "catalog_duplicate_checks": catalog_duplicate_checks,
        "catalog_negative_controls": "pass" if catalog_controls_ok else "fail",
        "catalog_negative_control_checks": catalog_controls,
        "negative_fixture_manifest": (
            "pass" if negative_fixture_manifest_ok else "fail"
        ),
        "negative_fixture_manifest_checks": negative_fixture_manifest,
    }
    if not preconditions_ok:
        result["fixture_precondition_failures"] = suite.preconditions
    if not golden_ok:
        result["golden_failures"] = {
            item["file"]: item["errors"] for item in golden_results if item["status"] == "fail"
        }
    if not positives_ok:
        result["positive_failures"] = {
            name: item["errors"]
            for name, item in policy_positive_results.items()
            if item["status"] == "fail"
        }
    if negative_failures:
        result["negative_failures"] = negative_failures
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    return 0 if result["status"] == "pass" else 1


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("paths", nargs="*", help="capability files (default: discover all)")
    parser.add_argument("--root", type=Path, required=True, help="repository root")
    parser.add_argument(
        "--self-test",
        action="store_true",
        help="run current golden cards and deliberately broken fixtures",
    )
    parser.add_argument(
        "--explain",
        action="store_true",
        help="add one-line HINT fields for recurring validation failures",
    )
    args = parser.parse_args()
    root = args.root.resolve()
    publication_state = registry_publication_state(root)
    if publication_state != "published":
        return emit_registry_configuration(publication_state)
    try:
        validator = Validator(root)
    except (OSError, UnicodeError, KeyError, csv.Error) as exc:
        print(
            json.dumps(
                {
                    "type": "configuration",
                    "status": "could-not-run",
                    "code": "registry-read",
                    "file": REGISTRY_RELATIVE.as_posix(),
                    "message": str(exc),
                },
                ensure_ascii=False,
                sort_keys=True,
            )
        )
        return 2
    if args.self_test:
        return self_test(validator)
    paths = resolve_paths(root, args.paths) if args.paths else discover(root)
    return emit_results(
        [
            validator.validate_catalog_registry(),
            *[validator.validate_path(path.resolve()) for path in paths],
            *([validator.validate_skill_demand()] if not args.paths else []),
        ],
        explain=args.explain,
    )


if __name__ == "__main__":
    sys.exit(main())
