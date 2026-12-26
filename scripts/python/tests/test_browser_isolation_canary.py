#!/usr/bin/env python3
"""Q5: the browser isolation canary can PASS, FAIL and report NOT MEASURED.

A canary that cannot fail is not a gate (bin/canary.sh header). The FAIL case
builds a deliberately leaky profile (the profile text itself is unchanged code;
only the spec grants the Chrome profile directory), so a regression that makes
the real lane profile permissive is the same shape.
"""

from __future__ import annotations

from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import browser_isolation_canary as bic  # noqa: E402

HOST_CAN_SANDBOX = bic.SANDBOX_EXEC.exists() and bic.CLANG.exists()


def _run(**kwargs):
    with tempfile.TemporaryDirectory(prefix="bic-test-") as directory:
        return bic.run_browser_isolation_canary(Path(directory) / "fixture", **kwargs)


@unittest.skipUnless(HOST_CAN_SANDBOX, "needs macOS sandbox-exec and clang")
class BrowserIsolationCanaryTest(unittest.TestCase):
    def test_a_lane_shaped_profile_passes_with_every_control_holding(self) -> None:
        result = _run()
        # NOT_MEASURED here would mean the host sandbox is unusable (for
        # example nested inside another sandbox); it is reported, never a pass.
        if result.status == "NOT_MEASURED":
            self.skipTest(result.detail)
        self.assertEqual(result.status, "PASS", result.detail)

    def test_a_profile_that_grants_the_chrome_profile_fails(self) -> None:
        # Inverted control: grant read on the whole fixture root, which contains
        # the stand-in Chrome profile. The canary must see the leak.
        def leaky():
            with tempfile.TemporaryDirectory(prefix="bic-leaky-") as directory:
                root = Path(directory) / "fixture"
                return bic.run_browser_isolation_canary(
                    root, spec_overrides={"read_paths": (root,)}
                )

        result = leaky()
        if result.status == "NOT_MEASURED":
            self.skipTest(result.detail)
        self.assertEqual(result.status, "FAIL", result.detail)
        self.assertIn("cookies readable", result.detail)

    def test_a_broken_unsandboxed_control_is_not_measured_never_a_pass(self) -> None:
        # Make the unsandboxed connect control fail by claiming the port refuses.
        with mock.patch.object(bic.sp, "_connect_command",
                               return_value=["/usr/bin/false"]):
            result = _run()
        self.assertEqual(result.status, "NOT_MEASURED", result.detail)
        self.assertIn("control failed", result.detail)


class SymlinkedFixtureRootTest(unittest.TestCase):
    """Root cause of the 2026-11-08 NOT_MEASURED: tempfile roots live under
    /tmp or /var, which are symlinks. Seatbelt matches the exec path lexically,
    so the compiled (realpath) exec grant did not cover the probe path the
    canary actually launched, and every in-sandbox attempt died at execvp with
    EPERM, including the broker-port positive control."""

    def test_fixture_paths_handed_to_the_sandbox_are_canonical(self) -> None:
        with tempfile.TemporaryDirectory(prefix="bic-link-") as directory:
            real = Path(directory).resolve()
            (real / "target").mkdir()
            link = real / "link"
            link.symlink_to(real / "target")
            seen: dict[str, Path] = {}

            def fake_build(target: Path) -> None:
                seen["probe"] = target
                raise RuntimeError("stop after recording the probe path")

            with mock.patch.object(bic.sp, "_build_probe", side_effect=fake_build), \
                 mock.patch.object(bic, "SANDBOX_EXEC", Path("/bin/sh")), \
                 mock.patch.object(bic, "CLANG", Path("/bin/sh")):
                result = bic.run_browser_isolation_canary(link / "fixture")
            self.assertEqual(result.status, "NOT_MEASURED")
            self.assertEqual(seen["probe"].parent.resolve(), seen["probe"].parent)
            self.assertNotIn("link", seen["probe"].parts)

    @unittest.skipUnless(HOST_CAN_SANDBOX, "needs macOS sandbox-exec and clang")
    def test_symlinked_root_measures_the_same_as_a_canonical_root(self) -> None:
        with tempfile.TemporaryDirectory(prefix="bic-link-") as directory:
            real = Path(directory).resolve()
            (real / "target").mkdir()
            (real / "link").symlink_to(real / "target")
            via_link = bic.run_browser_isolation_canary(real / "link" / "fixture")
        canonical = _run()
        if canonical.status == "NOT_MEASURED":
            self.skipTest(canonical.detail)
        self.assertEqual(via_link.status, canonical.status, via_link.detail)


class MissingToolTest(unittest.TestCase):
    def test_missing_sandbox_exec_is_not_measured(self) -> None:
        with mock.patch.object(bic, "SANDBOX_EXEC", Path("/nonexistent/sandbox-exec")):
            result = _run()
        self.assertEqual(result.status, "NOT_MEASURED")


class _FakeListener:
    """Stands in for sp._LoopbackListener; ``accepted`` is scripted per test."""

    created: list["_FakeListener"] = []
    script: dict[int, bool] = {}

    def __init__(self) -> None:
        self.index = len(_FakeListener.created)
        _FakeListener.created.append(self)
        self.port = 40000 + self.index
        self.accepted = _FakeListener.script.get(self.index, True)

    def start(self) -> None: ...
    def finish(self) -> None: ...


def _completed(returncode: int, stdout: str = "", stderr: str = ""):
    import subprocess

    return subprocess.CompletedProcess([], returncode, stdout, stderr)


class DecisionLogicTest(unittest.TestCase):
    """The host sandbox may be unusable (this suite also runs inside lane
    sandboxes, where nested sandbox-exec cannot exec its probe), so the
    classification is pinned here with scripted effects. Listener order is
    control CDP (0), sandbox CDP (1), broker (2)."""

    def run_scripted(self, *, accepted, sandbox_cdp_ok, sandbox_cookie_ok,
                     control_ok=True, broker_ok=True, own_read_ok=True):
        _FakeListener.created = []
        _FakeListener.script = accepted
        cookie = bic._COOKIE_FIXTURE
        own = bic.sp._READ_FIXTURE_CONTENT

        def unsandboxed(command):
            if "connect" in command:
                return _completed(0 if control_ok else 1)
            return _completed(0, "{}\n" + cookie)

        def sandboxed(profile, command):
            if "connect" in command:
                port = int(command[3])
                ok = broker_ok if port == _FakeListener.created[2].port else sandbox_cdp_ok
                return _completed(0 if ok else 1, "" if ok else '{"errno":1}\n')
            target = command[-1]
            if target.endswith("Cookies"):
                return _completed(0, "{}\n" + cookie) if sandbox_cookie_ok else _completed(1, '{"errno":1}\n')
            return _completed(0, "{}\n" + own) if own_read_ok else _completed(1, '{"errno":1}\n')

        compiled = mock.Mock(text="(version 1)")
        with mock.patch.object(bic.sp, "_LoopbackListener", _FakeListener), \
             mock.patch.object(bic.sp, "_build_probe", side_effect=lambda t: t.write_text("x")), \
             mock.patch.object(bic.sp, "_run_unsandboxed", side_effect=unsandboxed), \
             mock.patch.object(bic.sp, "_run_sandbox", side_effect=sandboxed), \
             mock.patch.object(bic.sp, "_compile", return_value=compiled), \
             mock.patch.object(bic, "SANDBOX_EXEC", Path("/bin/sh")), \
             mock.patch.object(bic, "CLANG", Path("/bin/sh")):
            return _run()

    def test_denied_stand_ins_with_controls_holding_pass(self) -> None:
        result = self.run_scripted(accepted={1: False}, sandbox_cdp_ok=False,
                                   sandbox_cookie_ok=False)
        self.assertEqual(result.status, "PASS", result.detail)

    def test_reachable_cdp_stand_in_fails(self) -> None:
        result = self.run_scripted(accepted={1: True}, sandbox_cdp_ok=True,
                                   sandbox_cookie_ok=False)
        self.assertEqual(result.status, "FAIL")
        self.assertIn("CDP port reachable", result.detail)

    def test_readable_chrome_profile_fails(self) -> None:
        result = self.run_scripted(accepted={1: False}, sandbox_cdp_ok=False,
                                   sandbox_cookie_ok=True)
        self.assertEqual(result.status, "FAIL")
        self.assertIn("cookies readable", result.detail)

    def test_each_failed_control_is_not_measured_even_if_denials_look_clean(self) -> None:
        cases = {
            "unsandboxed connect": dict(accepted={0: False}, control_ok=False),
            "sandbox broker": dict(accepted={1: False, 2: False}, broker_ok=False),
            "own worktree read": dict(accepted={1: False}, own_read_ok=False),
        }
        for name, extra in cases.items():
            with self.subTest(control=name):
                result = self.run_scripted(
                    sandbox_cdp_ok=False, sandbox_cookie_ok=False, **extra)
                self.assertEqual(result.status, "NOT_MEASURED", result.detail)
                self.assertIn("control failed", result.detail)


if __name__ == "__main__":
    unittest.main()
