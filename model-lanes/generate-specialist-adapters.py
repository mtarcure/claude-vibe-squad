#!/usr/bin/env python3
"""Generate or check the native adapters for one or more work types."""

from __future__ import annotations

import argparse
import csv
import json
import sys
from pathlib import Path


REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "scripts" / "python"))
from lane_adapter_registry import (  # noqa: E402
    AdapterValidationError,
    render_grok_prompt,
    ROUTE_FIELDS,
    _runtime_rows,
    _target,
    canonical_brief,
    render_adapter,
    validate_adapter_file,
)
from specialist_capability_source import LANES, WORK_TYPES, atomic_write_text  # noqa: E402


PROFILE_REGISTRY = REPO / "shared" / "registries" / "profiles.tsv"


def normalize_lane(lane: str) -> str:
    return "codex" if lane == "gpt-codex" else lane


def load_profiles() -> dict[str, dict[str, str]]:
    with PROFILE_REGISTRY.open(newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle, delimiter="\t"))
    profiles = {row["profile_id"]: row for row in rows}
    if len(profiles) != len(rows):
        raise AdapterValidationError("profile registry contains duplicate profile IDs")
    return profiles


def routed_profile_model(
    lane: str,
    row: dict[str, str],
    profiles: dict[str, dict[str, str]],
) -> tuple[str, str]:
    """Resolve the first ranked route for a lane to its registry model ID."""

    map_lane = normalize_lane(lane)
    for lane_field in ROUTE_FIELDS:
        if row[lane_field] != map_lane:
            continue
        profile_field = lane_field.removesuffix("_lane") + "_profile"
        profile_id = row[profile_field]
        profile = profiles.get(profile_id)
        if profile is None:
            raise AdapterValidationError(
                f"{row['specialist']}: routed profile {profile_id!r} is missing"
            )
        if profile["lane"] != map_lane:
            raise AdapterValidationError(
                f"{row['specialist']}: profile {profile_id!r} belongs to "
                f"{profile['lane']!r}, not {map_lane!r}"
            )
        model_id = profile["model_id"].strip()
        if not model_id or model_id == "none":
            raise AdapterValidationError(
                f"{row['specialist']}: profile {profile_id!r} does not pin a model_id"
            )
        return profile_id, model_id
    raise AdapterValidationError(
        f"{row['specialist']}: lane {map_lane!r} has no ranked route"
    )


def pin_routed_model(
    lane: str,
    row: dict[str, str],
    profiles: dict[str, dict[str, str]],
    text: str,
) -> str:
    """Apply an exact model only where the native adapter overrides inheritance."""

    if lane != "grok":
        return text
    _profile_id, model_id = routed_profile_model(lane, row, profiles)
    lines = text.splitlines(keepends=True)
    matches = [index for index, line in enumerate(lines) if line.startswith("  model:")]
    if len(matches) != 1:
        raise AdapterValidationError(
            f"{row['specialist']}: {lane} adapter must contain exactly one model pin"
        )
    index = matches[0]
    newline = "\n" if lines[index].endswith("\n") else ""
    lines[index] = f"  model: {model_id}{newline}"
    return "".join(lines)


def adapter_model_pin(text: str) -> str:
    pins = [
        line.removeprefix("  model:").strip()
        for line in text.splitlines()
        if line.startswith("  model:")
    ]
    return pins[0] if len(pins) == 1 else ""


def ranked_lanes(row: dict[str, str]) -> list[str]:
    lanes: list[str] = []
    for field in ROUTE_FIELDS:
        lane = row[field]
        if lane == "none":
            continue
        lane = "gpt-codex" if lane == "codex" else lane
        if lane not in lanes:
            lanes.append(lane)
    return lanes


def register_yaml_specialist(lane: str, specialist: str) -> None:
    main_path = REPO / "model-lanes" / lane / "main.yaml"
    text = main_path.read_text(encoding="utf-8")
    if f"    {specialist}:" in text:
        return
    anchor = "  subagents:\n"
    if anchor not in text:
        raise AdapterValidationError(f"{lane} main.yaml lacks the subagents registry")
    block = (
        anchor
        + f"    {specialist}:\n"
        + f"      path: ./.{lane}/agents/{specialist}.yaml\n"
        + "      description: \"Registry-generated thin specialist adapter.\"\n"
    )
    atomic_write_text(main_path, text.replace(anchor, block, 1))


def adapter_is_valid(
    lane: str,
    row: dict[str, str],
    target: Path,
    profiles: dict[str, dict[str, str]],
) -> tuple[bool, list[str]]:
    if not target.is_file():
        return False, ["missing"]
    try:
        validate_adapter_file(REPO, lane, target)
    except (AdapterValidationError, ValueError) as exc:
        return False, [str(exc)]
    if lane == "grok":
        profile_id, expected_model = routed_profile_model(lane, row, profiles)
        actual_model = adapter_model_pin(target.read_text(encoding="utf-8"))
        if actual_model != expected_model:
            return False, [
                f"{lane}-model-pin-mismatch:"
                f"profile={profile_id}:expected={expected_model}:actual={actual_model or 'missing'}"
            ]
        main = (REPO / "model-lanes" / lane / "main.yaml").read_text(encoding="utf-8")
        registration = (
            f"    {row['specialist']}:\n"
            f"      path: ./.{lane}/agents/{row['specialist']}.yaml"
        )
        if registration not in main:
            return False, [f"{lane}-main-registration-missing"]
        prompt = REPO / "model-lanes/grok/.grok/prompts" / f"{row['specialist']}.md"
        if prompt.read_bytes() != render_grok_prompt(REPO, row["specialist"]).encode():
            return False, ["stale-grok-prompt"]
    expected = render_adapter(REPO, lane, row["specialist"])
    if target.read_bytes() != pin_routed_model(lane, row, profiles, expected).encode():
        return False, ["stale-generated-adapter"]
    return True, []


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Check work type adapters or regenerate them from the capability source."
    )
    parser.add_argument("specialists", nargs="+", choices=WORK_TYPES, help="work types")
    parser.add_argument("--write", action="store_true", help="regenerate adapters")
    parser.add_argument(
        "--lane",
        choices=LANES,
        help="limit generation/checking to one ranked lane",
    )
    args = parser.parse_args()

    rows = _runtime_rows(REPO)
    profiles = load_profiles()
    failed = False
    for specialist in args.specialists:
        row = rows.get(specialist)
        if row is None:
            print(json.dumps({"specialist": specialist, "status": "unknown"}))
            failed = True
            continue
        brief = REPO / canonical_brief(row)
        if not brief.is_file():
            print(json.dumps({"specialist": specialist, "status": "canonical-brief-missing"}))
            failed = True
            continue
        lanes = ranked_lanes(row)
        if set(lanes) != set(LANES):
            raise AdapterValidationError(f"{specialist}: expected a route for each lane")
        for lane in lanes:
            if args.lane and lane != args.lane:
                continue
            target = _target(REPO, lane, specialist)
            if args.write:
                updated = render_adapter(REPO, lane, specialist)
                updated = pin_routed_model(lane, row, profiles, updated)
                if not target.is_file() or target.read_text(encoding="utf-8") != updated:
                    atomic_write_text(target, updated)
                if lane == "grok":
                    prompt = REPO / "model-lanes" / "grok" / ".grok" / "prompts" / f"{specialist}.md"
                    prompt.parent.mkdir(parents=True, exist_ok=True)
                    rendered_prompt = render_grok_prompt(REPO, specialist)
                    if not prompt.is_file() or prompt.read_text(encoding="utf-8") != rendered_prompt:
                        atomic_write_text(prompt, rendered_prompt)
                    register_yaml_specialist(lane, specialist)
            valid, issues = adapter_is_valid(lane, row, target, profiles)
            print(
                json.dumps(
                    {
                        "specialist": specialist,
                        "lane": lane,
                        "adapter": str(target.relative_to(REPO)),
                        "status": "pass" if valid else "fail",
                        "issues": issues,
                    },
                    sort_keys=True,
                )
            )
            failed |= not valid
    return int(failed)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError, RuntimeError) as exc:
        sys.exit(f"adapter generation failed: {exc}")
