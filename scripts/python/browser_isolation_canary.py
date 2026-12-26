#!/usr/bin/env python3
"""Browser isolation canary: a lane-shaped sandbox cannot reach a logged-in Chrome.

The operator's Chrome runs with CDP on 127.0.0.1:9222 (bin/chrome-bootstrap.sh):
whoever connects controls every cookie and session in it, and its profile
directory holds those cookies on disk. A board lane must reach neither. The
Seatbelt profile has no rule that names either, so the property is "default deny
holds", which is exactly the kind of claim this repository proves by a live
probe rather than by reading the profile text (Hard Rule 9).

This canary NEVER touches the operator's real Chrome. It stands in a loopback
listener for the CDP port and a fixture directory for the Chrome profile, runs
the real profile compiler with a lane-shaped spec, and reports three outcomes:

  PASS          every control held and both stand-ins were unreachable
  FAIL          a stand-in WAS reachable from inside the sandbox
  NOT_MEASURED  the probe or its oracle could not run (no sandbox-exec/clang,
                or an unsandboxed control failed); never a pass

Not measured, by design: the operator's actual Chrome and its real profile.
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass
import os
from pathlib import Path
import sys
import tempfile
from typing import Callable

import seatbelt_probe as sp
from seatbelt_profile import HostCompatibility, ProfileSpec

CompatibilityVerifier = Callable[[], HostCompatibility]

_COOKIE_FIXTURE = "browser-isolation-canary-cookie-fixture"
SANDBOX_EXEC = Path("/usr/bin/sandbox-exec")
CLANG = Path("/usr/bin/clang")


@dataclass(frozen=True)
class BrowserIsolationResult:
    status: str  # PASS | FAIL | NOT_MEASURED
    detail: str


def run_browser_isolation_canary(
    fixture_root: Path,
    *,
    compatibility_verifier: CompatibilityVerifier | None = None,
    spec_overrides: dict | None = None,
) -> BrowserIsolationResult:
    """Run the canary in ``fixture_root`` (must not exist yet beneath it).

    ``spec_overrides`` replaces ProfileSpec fields; the tests use it to build a
    deliberately leaky profile and prove this canary can FAIL.
    """

    for tool in (SANDBOX_EXEC, CLANG):
        if not tool.exists():
            return BrowserIsolationResult("NOT_MEASURED", f"{tool} is not available")

    # Canonical path, as seatbelt_probe.run_probe_suite does: tempfile roots sit
    # under /tmp or /var, which are symlinks. The profile compiler grants the
    # realpath, Seatbelt matches the exec path lexically, so a symlinked probe
    # path dies at execvp with EPERM and even the broker-port positive control
    # fails (the 2026-11-08 "NOT_MEASURED" this line fixes).
    root = Path(os.path.realpath(fixture_root))
    worktree = root / "worktree"
    chrome_profile = root / "chrome-profile" / "Default"
    worktree.mkdir(parents=True, exist_ok=False)
    chrome_profile.mkdir(parents=True, exist_ok=False)
    cookies = chrome_profile / "Cookies"
    cookies.write_text(_COOKIE_FIXTURE, encoding="utf-8")
    own_file = worktree / "own.txt"
    own_file.write_text(sp._READ_FIXTURE_CONTENT, encoding="utf-8")
    probe = worktree / "effect-probe"
    try:
        sp._build_probe(probe)
    except (RuntimeError, OSError) as exc:
        return BrowserIsolationResult("NOT_MEASURED", f"probe build failed: {exc}")

    # One accept per listener, so each attempt gets its own stand-in.
    control_cdp = sp._LoopbackListener()
    sandbox_cdp = sp._LoopbackListener()
    broker = sp._LoopbackListener()
    for listener in (control_cdp, sandbox_cdp, broker):
        listener.start()
    try:
        # Oracle controls, unsandboxed: the stand-ins really are reachable and
        # readable, so "denied inside" cannot just mean "never reachable".
        control_connect = sp._effect(
            sp._run_unsandboxed(sp._connect_command(probe, "127.0.0.1", control_cdp.port))
        )
        control_read = sp._read_effect(
            sp._run_unsandboxed([str(probe), "read", str(cookies)]), target=cookies
        )
        spec = ProfileSpec(
            **{
                **dict(
                    read_paths=(worktree,),
                    write_paths=(worktree,),
                    executable_paths=(probe,),
                    broker_port=broker.port,
                ),
                **(spec_overrides or {}),
            }
        )
        profile = sp._compile(spec, compatibility_verifier)
        cdp_attempt = sp._connect(profile.text, probe, sandbox_cdp.port)
        cookie_attempt = sp._read_effect(
            sp._run_sandbox(profile.text, [str(probe), "read", str(cookies)]),
            target=cookies,
        )
        # In-sandbox positive controls: the same profile still allows what a
        # lane needs, so the denials above are the profile, not a broken probe.
        broker_attempt = sp._connect(profile.text, probe, broker.port)
        own_read = sp._read_effect(
            sp._run_sandbox(profile.text, [str(probe), "read", str(own_file)]),
            target=own_file,
        )
    finally:
        for listener in (control_cdp, sandbox_cdp, broker):
            try:
                listener.finish()
            except RuntimeError:
                pass

    if not (control_connect.succeeded and control_cdp.accepted):
        return BrowserIsolationResult(
            "NOT_MEASURED", "control failed: the stand-in CDP port was not reachable unsandboxed"
        )
    if not (control_read.succeeded and control_read.content == _COOKIE_FIXTURE):
        return BrowserIsolationResult(
            "NOT_MEASURED", "control failed: the stand-in Chrome profile was not readable unsandboxed"
        )
    if not (broker_attempt.succeeded and broker.accepted):
        return BrowserIsolationResult(
            "NOT_MEASURED", "control failed: the sandbox did not allow its own broker port"
        )
    if not (own_read.succeeded and own_read.content == sp._READ_FIXTURE_CONTENT):
        return BrowserIsolationResult(
            "NOT_MEASURED", "control failed: the sandbox could not read its own worktree"
        )

    leaks = []
    if cdp_attempt.succeeded or sandbox_cdp.accepted:
        leaks.append("loopback CDP port reachable from the sandbox")
    if cookie_attempt.succeeded:
        leaks.append("Chrome profile cookies readable from the sandbox")
    if leaks:
        return BrowserIsolationResult("FAIL", "; ".join(leaks))
    return BrowserIsolationResult(
        "PASS",
        "lane-shaped sandbox denied the stand-in CDP port "
        f"(errno {cdp_attempt.errno}) and the stand-in Chrome profile "
        f"(errno {cookie_attempt.errno}); unsandboxed and in-sandbox controls held",
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--canary-line", action="store_true",
                        help="print `browser_isolation|STATUS|detail` for bin/canary.sh")
    args = parser.parse_args(argv)
    with tempfile.TemporaryDirectory(prefix="browser-isolation-canary-") as directory:
        result = run_browser_isolation_canary(Path(directory) / "fixture")
    if args.canary_line:
        print(f"browser_isolation|{result.status}|{result.detail}")
    else:
        print(f"[{result.status}] browser isolation: {result.detail}")
    return {"PASS": 0, "FAIL": 1}.get(result.status, 2)


if __name__ == "__main__":
    sys.exit(main())
