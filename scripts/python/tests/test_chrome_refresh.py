"""Run the real refresh entrypoint with fake ps/kill/launchctl executables."""
import json
import os
from pathlib import Path
import subprocess
import sys
import time

import pytest


ROOT = Path(__file__).resolve().parents[3]
CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
OLD = "Mon Jan  5 10:00:00 2026"
GIB = 2 ** 30
# Live helpers match the Chrome executable regex and carry --user-data-dir too.
HELPER = ("/Applications/Google Chrome.app/Contents/Frameworks/Google Chrome Framework.framework/"
          "Versions/1/Helpers/Google Chrome Helper.app/Contents/MacOS/Google Chrome Helper "
          "--type=renderer --user-data-dir={profile}")


@pytest.fixture
def harness(tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    vault = tmp_path / "vault"
    (vault / "_state").mkdir(parents=True)
    (vault / "model-lanes").mkdir()
    registry = vault / "_state/active-tasks.json"
    registry.write_text("{}")
    capabilities = vault / "model-lanes/specialist-lane-capabilities.v1.json"
    capabilities.write_text(json.dumps({"entries": [
        {"specialist": "browser", "lane": "gpt-codex", "tools": [{"id": "playwright"}], "mcps": []},
        {"specialist": "writer", "lane": "gpt-codex", "tools": [], "mcps": []},
    ]}))
    fakebin = tmp_path / "fakebin"
    fakebin.mkdir()
    calls = tmp_path / "calls"
    snapshots = tmp_path / "snapshots.json"
    # Every mutation is intercepted, even if a test unexpectedly takes a branch.
    stub = f"#!{sys.executable}\n" + '''import json, os, pathlib, sys
name = pathlib.Path(sys.argv[0]).name
with open(os.environ["CALLS"], "a") as stream:
    stream.write(json.dumps([name, *sys.argv[1:]]) + "\\n")
if name == "ps" and "pid=,rss=" in sys.argv[1:]:
    rss = pathlib.Path(os.environ["RSS_FILE"])
    print(rss.read_text() if rss.exists() else "")
    sys.exit(int(os.environ.get("PS_RSS_EXIT", "0")))
if name == "top":
    out = pathlib.Path(os.environ["TOP_FILE"])
    print(out.read_text() if out.exists() else "")
    sys.exit(int(os.environ.get("TOP_EXIT", "0")))
if name == "launchctl" and sys.argv[1:2] == ["print"]:
    out = pathlib.Path(os.environ["PRINT_FILE"])
    print(out.read_text() if out.exists() else "")
    sys.exit(int(os.environ.get("LAUNCHCTL_PRINT_EXIT", "0")))
if name == "ps":
    state = pathlib.Path(os.environ["PS_COUNT"])
    count = int(state.read_text()) if state.exists() else 0
    state.write_text(str(count + 1))
    rows = json.loads(pathlib.Path(os.environ["SNAPSHOTS"]).read_text())
    print(rows[min(count, len(rows) - 1)])
    if os.environ.get("ACTIVATE_BROWSER"):
        pathlib.Path(os.environ["REGISTRY"]).write_text(json.dumps({"TASK-new": {
            "status": "in-flight", "specialist": "browser", "to_model": "gpt-codex"}}))
sys.exit(int(os.environ.get(name.upper() + "_EXIT", "0")))
'''
    for name in ("ps", "kill", "launchctl", "top", "uv"):
        tool = fakebin / name
        tool.write_text(stub)
        tool.chmod(0o755)

    def row(pid, parent, profile, *, owner=None, started="Mon Oct 26 10:00:00 2026", command=None):
        command = command or f"{CHROME} --user-data-dir={profile} --remote-debugging-port=0"
        return f"{os.getuid() if owner is None else owner} {pid} {parent} {started} {command}"

    def run(rows=None, *, registry_value=None, overrides=None, script="chrome-refresh.sh", later=None,
            rss="100 1024\n", top=None, launchd=None):
        if registry_value is not None:
            registry.write_text(json.dumps(registry_value))
        (tmp_path / "rss.txt").write_text(rss)
        if top is not None:
            (tmp_path / "top.txt").write_text(top)
        if launchd is not None:
            (tmp_path / "print.txt").write_text(launchd)
        rows = rows or [row(100, 1, home / ".chrono/chrome-persistent-profile")]
        snapshots.write_text(json.dumps(["\n".join(rows), "\n".join(later or rows)]))
        environment = {**os.environ, "PATH": f"{fakebin}:{os.environ['PATH']}",
                       "HOME": str(home), "VAULT_ROOT": str(vault), "CALLS": str(calls),
                       "SNAPSHOTS": str(snapshots), "PS_COUNT": str(tmp_path / "ps-count"),
                       "REGISTRY": str(registry), "CHRONO_SKIP_CHROME_REFRESH": "0",
                       "RSS_FILE": str(tmp_path / "rss.txt"), "TOP_FILE": str(tmp_path / "top.txt"),
                       "PRINT_FILE": str(tmp_path / "print.txt")}
        for leaked in ("CHRONO_CHROME_REFRESH_FOOTPRINT_GIB", "CHRONO_CHROME_REFRESH_MIN_UPTIME_HOURS"):
            environment.pop(leaked, None)
        environment.update(overrides or {})
        result = subprocess.run(["/bin/bash", str(ROOT / "bin" / script)], env=environment,
                                capture_output=True, text=True, timeout=10)
        recorded = [json.loads(line) for line in calls.read_text().splitlines()] if calls.exists() else []
        return result, recorded

    return run, row, home, registry


def mutations(calls):
    return [call for call in calls if call[0] in {"kill", "launchctl"}]


def test_idle_refresh_never_restarts_the_persistent_browser(harness):
    run, _, _, _ = harness
    result, calls = run()
    assert result.returncode == 0, result.stderr
    assert not [call for call in calls if call[0] == "launchctl"]


def test_skip_flag_does_not_even_census_processes(harness):
    run, _, _, _ = harness
    result, calls = run(overrides={"CHRONO_SKIP_CHROME_REFRESH": "1"})
    assert result.returncode == 0
    assert "skipped" in result.stdout
    assert calls == []


@pytest.mark.parametrize("specialist,status,allowed", [
    ("browser", "in-flight", False), ("browser", "complete", True),
    ("writer", "in-flight", True), ("unknown", "in-flight", False),
])
def test_registry_gates_browser_capability(harness, specialist, status, allowed):
    run, _, _, _ = harness
    result, calls = run(registry_value={"TASK-fixture": {
        "status": status, "specialist": specialist, "to_model": "gpt-codex"}})
    assert result.returncode == 0, result.stderr
    assert ("deferred" not in result.stdout) is allowed
    if not allowed:
        assert "deferred" in result.stdout
        assert calls == []


@pytest.mark.parametrize("content", ["broken", "[]", '{"TASK-bad": null}'])
def test_unreadable_registry_fails_without_mutation(harness, content):
    run, _, _, registry = harness
    registry.write_text(content)
    result, calls = run()
    assert result.returncode != 0
    assert calls == []


def test_only_owned_orphan_mcp_chrome_roots_are_signalled(harness):
    run, row, home, _ = harness
    persistent = home / ".chrono/chrome-persistent-profile"
    devtools = home / ".cache/chrome-devtools/chrome-profile"
    result, calls = run([
        row(100, 1, persistent),
        row(101, 1, devtools),
        row(102, 55555, home / "Library/Caches/ms-playwright/mcp-chrome-test"),
        row(103, 1, "/tmp/playwright_chromiumdev_profile-test"),
        row(104, 1, home / "ordinary-profile"),
        row(105, 200, devtools),
        row(106, 1, devtools, owner=os.getuid() + 1),
        row(107, 1, persistent / "Default"),
        row(108, 1, devtools, command=f"/bin/sh -c {CHROME} --user-data-dir={devtools}"),
        row(109, 1, devtools, command=f"/Applications/Google Chrome.app/Contents/Frameworks/Google Chrome Helper --user-data-dir={devtools}"),
        row(110, 1, devtools, command=f"/private/var/folders/ab/cd/X/com.google.Chrome.code_sign_clone.fixture/Contents/MacOS/Google Chrome --user-data-dir={devtools}"),
        row(200, 1, "unused", command="node chrome-devtools-mcp"),
    ])
    assert result.returncode == 0, result.stderr
    assert [call for call in calls if call[0] == "kill"] == [
        ["kill", "-TERM", "101"], ["kill", "-TERM", "102"], ["kill", "-TERM", "103"],
        ["kill", "-TERM", "110"],
    ]
    assert not any(call[0] == "launchctl" for call in calls)


def test_pid_reuse_retains_the_replacement(harness):
    run, row, home, _ = harness
    original = row(101, 1, home / ".cache/chrome-devtools/chrome-profile")
    replacement = row(101, 1, home / ".cache/chrome-devtools/chrome-profile",
                      started="Tue Oct 27 10:00:00 2026")
    result, calls = run([original], later=[replacement])
    assert result.returncode == 0
    assert "retained changed process" in result.stdout
    assert not any(call[0] == "kill" for call in calls)


def test_new_browser_lane_blocks_mutation_after_census(harness):
    run, row, home, _ = harness
    result, calls = run([row(101, 1, home / ".cache/chrome-devtools/chrome-profile")],
                        overrides={"ACTIVATE_BROWSER": "1"})
    assert result.returncode == 0
    assert "deferred" in result.stdout
    assert mutations(calls) == []


@pytest.mark.parametrize("tool", ["ps", "kill"])
def test_failed_host_command_is_not_reported_as_success(harness, tool):
    run, row, home, _ = harness
    result, _ = run([row(101, 1, home / ".cache/chrome-devtools/chrome-profile")],
                    overrides={tool.upper() + "_EXIT": "7"})
    assert result.returncode != 0
    assert "failed" in result.stderr


@pytest.mark.parametrize("exit_code", [0, 9])
def test_uv_phase_invokes_prune_and_propagates_failure(harness, exit_code):
    run, _, _, _ = harness
    result, calls = run(script="uv-cache-prune.sh", overrides={"UV_EXIT": str(exit_code)})
    assert result.returncode == exit_code
    assert calls == [["uv", "cache", "prune"]]


# --- persistent Chrome footprint restart -------------------------------------

@pytest.fixture
def refresh_functions(tmp_path, monkeypatch):
    """Load the script's helpers (everything before the entry-point call)."""
    source = (ROOT / "bin/chrome-refresh.sh").read_text().split("<<'PY'\n", 1)[1].rsplit("\nPY\n", 1)[0]
    source = source.split("\ntry:\n    main()", 1)[0]
    monkeypatch.setattr(sys, "argv", ["-", str(tmp_path)])
    namespace = {}
    exec(compile(source, "chrome-refresh.sh", "exec"), namespace)
    return namespace


RSS_FIXTURE = "100 1048576\n101 524288\n102 524288\n999 99999999\n"
TOP_FIXTURE = """Processes: 512 total, 3 running, 509 sleeping, 2400 threads
Load Avg: 1.2, 1.1, 1.0
PhysMem: 15G used (2G wired, 4G compressor), 300M unused.

PID    MEM    CMPRS
100    900M   256M+
101    1G     0B
999    5G     5G
"""


def test_footprint_sums_tree_rss_and_compressed_from_fixture_text(refresh_functions):
    size, source = refresh_functions["measure_footprint"]({100, 101, 102}, RSS_FIXTURE, TOP_FIXTURE)
    assert size == 2 * GIB + 256 * 2 ** 20
    assert source == "rss+compressed"


@pytest.mark.parametrize("top", ["", "garbage", "PID MEM CMPRS\n100 abc xyz\n", "PID MEM CMPRS\n999 1M 1M\n"])
def test_footprint_falls_back_to_rss_only_when_top_is_unusable(refresh_functions, top):
    size, source = refresh_functions["measure_footprint"]({100, 101, 102}, RSS_FIXTURE, top)
    assert size == 2 * GIB
    assert "rss only" in source


@pytest.mark.parametrize("rss", ["100 oops\n", "100\n", "101 5\n"])
def test_footprint_rejects_unreadable_rss(refresh_functions, rss):
    with pytest.raises(ValueError):
        refresh_functions["measure_footprint"]({100}, rss, TOP_FIXTURE)


def test_process_tree_includes_every_descendant(refresh_functions):
    uid = os.getuid()
    census = {pid: (uid, parent, OLD, "x") for pid, parent in
              {1: 0, 100: 1, 101: 100, 102: 101, 200: 1}.items()}
    assert refresh_functions["process_tree"](100, census) == {100, 101, 102}


@pytest.fixture
def bloated(harness):
    """Persistent Chrome root pid 100 plus a helper child; 5 GiB resident."""
    run, row, home, registry = harness
    profile = home / ".chrono/chrome-persistent-profile"

    def go(*, started=OLD, rss="100 4194304\n101 1048576\n", **kwargs):
        rows = [row(100, 1, profile, started=started),
                row(101, 100, profile, command=HELPER.format(profile=profile))]
        return run(rows, rss=rss, **kwargs)

    return go, registry


def kickstarts(calls):
    return [call for call in calls if call[0] == "launchctl" and call[1] == "kickstart"]


def test_under_threshold_leaves_chrome_alone(bloated):
    go, _ = bloated
    result, calls = go(rss="100 1048576\n101 1048576\n")
    assert result.returncode == 0, result.stderr
    assert "persistent Chrome pid=100 footprint=2.00 GiB" in result.stdout
    assert "under 2.5 GiB; left running" in result.stdout
    assert not [call for call in calls if call[0] == "launchctl"]


def test_over_threshold_but_young_chrome_is_retained(bloated):
    go, _ = bloated
    young = time.strftime("%a %b %d %H:%M:%S %Y", time.localtime(time.time() - 3600))
    result, calls = go(started=young, launchd="\tpid = 100\n")
    assert result.returncode == 0, result.stderr
    assert "over 2.5 GiB" in result.stdout
    assert "younger than 12 h minimum" in result.stdout
    assert not [call for call in calls if call[0] == "launchctl"]


def test_over_threshold_old_launchd_owned_chrome_is_kickstarted(bloated):
    go, _ = bloated
    result, calls = go(top=TOP_FIXTURE.replace("256M+", "512M+"),
                       launchd='gui/501/com.vibesquad.chrome = {\n\tstate = running\n\tpid = 100\n}\n')
    assert result.returncode == 0, result.stderr
    assert "footprint=5.50 GiB (rss+compressed) over 2.5 GiB" in result.stdout
    assert "kickstarted com.vibesquad.chrome" in result.stdout
    assert kickstarts(calls) == [["launchctl", "kickstart", "-k",
                                  f"gui/{os.getuid()}/com.vibesquad.chrome"]]
    assert not any(call[0] == "kill" for call in calls)


@pytest.mark.parametrize("listing,exit_code", [("\tpid = 777\n", "0"), ("", "113")])
def test_over_threshold_but_launchd_does_not_own_the_pid_is_retained(bloated, listing, exit_code):
    go, _ = bloated
    result, calls = go(launchd=listing, overrides={"LAUNCHCTL_PRINT_EXIT": exit_code})
    assert result.returncode == 0, result.stderr
    assert "retained, launchd does not own it" in result.stdout
    assert kickstarts(calls) == []
    assert not any(call[0] == "kill" for call in calls)


def test_browser_lane_appearing_before_restart_defers_it(bloated):
    go, _ = bloated
    result, calls = go(launchd="\tpid = 100\n", overrides={"ACTIVATE_BROWSER": "1"})
    assert result.returncode == 0, result.stderr
    assert "deferred; browser-capable lane in flight" in result.stdout
    assert not [call for call in calls if call[0] == "launchctl"]


def test_browser_lane_in_flight_from_the_start_defers_everything(bloated):
    go, _ = bloated
    result, calls = go(launchd="\tpid = 100\n", registry_value={"TASK-x": {
        "status": "in-flight", "specialist": "browser", "to_model": "gpt-codex"}})
    assert "deferred" in result.stdout
    assert calls == []


@pytest.mark.parametrize("value", ["abc", "0", "-1", "nan", "inf"])
def test_invalid_footprint_threshold_retains_and_says_why(bloated, value):
    go, _ = bloated
    result, calls = go(launchd="\tpid = 100\n",
                       overrides={"CHRONO_CHROME_REFRESH_FOOTPRINT_GIB": value})
    assert result.returncode == 0, result.stderr
    assert "retained; invalid CHRONO_CHROME_REFRESH_FOOTPRINT_GIB" in result.stdout
    assert not [call for call in calls if call[0] == "launchctl"]


def test_threshold_and_uptime_env_are_honoured(bloated):
    go, _ = bloated
    result, calls = go(launchd="\tpid = 100\n", overrides={
        "CHRONO_CHROME_REFRESH_FOOTPRINT_GIB": "9", "CHRONO_CHROME_REFRESH_MIN_UPTIME_HOURS": "0"})
    assert "under 9.0 GiB; left running" in result.stdout
    young = time.strftime("%a %b %d %H:%M:%S %Y", time.localtime(time.time() - 60))
    result, calls = go(started=young, launchd="\tpid = 100\n",
                       overrides={"CHRONO_CHROME_REFRESH_MIN_UPTIME_HOURS": "0"})
    assert len(kickstarts(calls)) == 1


def test_top_failure_reports_rss_only_and_still_decides(bloated):
    go, _ = bloated
    result, calls = go(launchd="\tpid = 100\n", overrides={"TOP_EXIT": "1"})
    assert result.returncode == 0, result.stderr
    assert "footprint=5.00 GiB (rss only; top unavailable)" in result.stdout
    assert len(kickstarts(calls)) == 1


def test_failed_kickstart_follows_the_error_contract(bloated):
    go, _ = bloated
    result, _ = go(launchd="\tpid = 100\n", overrides={"LAUNCHCTL_EXIT": "5"})
    assert result.returncode == 1
    assert "chrome-refresh: failed; remaining processes retained:" in result.stderr


def test_absent_persistent_chrome_is_reported_not_failed(harness):
    run, row, home, _ = harness
    result, calls = run([row(101, 1, home / "ordinary-profile")])
    assert result.returncode == 0, result.stderr
    assert "persistent Chrome not running" in result.stdout
