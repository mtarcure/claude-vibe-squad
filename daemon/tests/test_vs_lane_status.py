from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess


def test_panel_rendering_uses_tmux_markup_and_allowlists_labels(tmp_path: Path):
    repo = Path(__file__).resolve().parents[2]
    poller = repo / "bin" / "vs-lane-status.sh"
    vault = tmp_path / "vault"
    activity = vault / "_state" / "runtime" / "lane-activity"
    status = tmp_path / "status"
    runtime_map = vault / "shared" / "specialist-runtime-map.tsv"
    tasks = tmp_path / "tasks.json"

    activity.mkdir(parents=True)
    runtime_map.parent.mkdir(parents=True)
    runtime_map.write_text(
        "specialist\tsource_namespace\n"
        "light\tshared\n"
        "build\tshared\n"
        "security\tshared\n"
        "intruder#[fg=colour1]\tshared\n"
    )
    tasks.write_text(json.dumps({"tasks": []}))
    (activity / "TASK-render.json").write_text(
        json.dumps(
            {
                "schema_version": 1,
                "dispatch_kind": "panel",
                "lane": "claude",
                "state": "running",
                "started_at_epoch": 1000,
                "updated_at_epoch": 1950,
                "stale_ttl_seconds": 300,
                "deadline_at_epoch": 2500,
                "members": [
                    {"specialist": "light", "state": "running"},
                    {
                        "specialist": "intruder#[fg=colour1]\nlabel",
                        "state": "running",
                    },
                    {"specialist": "intruder#[fg=colour1]", "state": "running"},
                    {"specialist": "build#[fg=colour1]", "state": "running"},
                    {"specialist": "media", "state": "running"},  # absent from the map
                    {"specialist": "shared", "state": "running"},  # second column
                    {"specialist": "build", "state": "done"},
                    {"specialist": "security", "state": "timed_out"},
                ],
            }
        )
    )

    env = os.environ.copy()
    env.update(
        {
            "VAULT_ROOT": str(vault),
            "PANEL_ACTIVITY_DIR": str(activity),
            "VIBESQUAD_STATUS_DIR": str(status),
            "VS_DAEMON_TASKS_FILE": str(tasks),
            "VS_STATUS_NOW": "2000",
            "VS_STATUS_ONCE": "1",
        }
    )
    subprocess.run(
        ["bash", str(poller)],
        cwd=repo,
        env=env,
        check=True,
        capture_output=True,
        text=True,
        timeout=5,
    )

    lane_status = (status / "vs-lane-claude.status").read_text()
    swarm_status = (status / "vs-swarm.status").read_text()

    assert lane_status == (
        "#[fg=colour74]⣯ #[fg=colour252]16:40"
        "#[fg=colour240] · panel[3]: "
        "#[fg=colour74]light "
        "#[fg=colour240]build✓ "
        "#[fg=colour214]security#[default]"
    )
    assert swarm_status == (
        "#[fg=colour252]claude #[fg=colour74]⣯ "
        "#[fg=colour252]16:40 ×3#[default] "
        "#[fg=colour240]· #[fg=colour214]⚡SWARM ×3#[default]"
    )
    assert "intruder" not in lane_status
    assert "colour1" not in lane_status
    assert "label" not in lane_status


def test_an_option_is_refused_instead_of_starting_a_second_loop():
    """2026-12-24: `--help` started a second status loop beside the live one."""
    script = Path(__file__).resolve().parents[2] / "bin/vs-lane-status.sh"
    done = subprocess.run(["bash", str(script), "--help"], capture_output=True, text=True, timeout=10)
    assert done.returncode == 64
    assert "no options" in done.stderr
