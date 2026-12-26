"""Private tmux fixtures and the test package's inherited-environment guard.

No tmux is executed on import. Package/pytest startup scrubs the operator's
socket and moves the implicit default into a fresh directory. Real integration
fixtures additionally pin every call, including shell descendants, to -S.
"""
from __future__ import annotations

import atexit
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import tempfile

_suite_root = None


def scrub_tmux_env(env=None) -> dict[str, str]:
    result = dict(os.environ if env is None else env)
    result.pop("TMUX", None)
    result.pop("TMUX_PANE", None)
    return result


def install_suite_guard() -> None:
    """Idempotent for repeated calls from package and pytest startup."""
    global _suite_root
    os.environ.pop("TMUX", None)
    os.environ.pop("TMUX_PANE", None)
    if _suite_root is None:
        # Short AF_UNIX paths are required on macOS. Never inherit TMPDIR.
        _suite_root = tempfile.TemporaryDirectory(prefix="vs-suite-tmux-", dir="/tmp")
        atexit.register(_suite_root.cleanup)
    os.environ["TMUX_TMPDIR"] = _suite_root.name


class PrivateTmux:
    """One fixture owns one socket, including cleanup and bare shell calls."""

    def __init__(self) -> None:
        self._root = tempfile.TemporaryDirectory(prefix="vs-tmux-", dir="/tmp")
        self.root = Path(self._root.name)
        self.socket = self.root / "server.sock"
        self.binary = shutil.which("tmux") or "tmux"
        bindir = self.root / "bin"
        bindir.mkdir()
        self.wrapper = bindir / "tmux"
        self.wrapper.write_text(
            "#!/bin/sh\nunset TMUX TMUX_PANE\nexec "
            + shlex.quote(self.binary) + " -S " + shlex.quote(str(self.socket))
            + ' -f /dev/null "$@"\n', encoding="utf-8",
        )
        self.wrapper.chmod(0o755)

    def env(self, env=None) -> dict[str, str]:
        result = scrub_tmux_env(env)
        result["TMUX_TMPDIR"] = str(self.root)
        result["PATH"] = str(self.wrapper.parent) + os.pathsep + result.get("PATH", os.defpath)
        return result

    def run(self, *args: str, **kwargs) -> subprocess.CompletedProcess:
        kwargs.setdefault("capture_output", True)
        kwargs.setdefault("text", True)
        kwargs.setdefault("timeout", 10)
        kwargs["env"] = self.env(kwargs.get("env"))
        return subprocess.run(
            [self.binary, "-S", str(self.socket), "-f", "/dev/null", *args], **kwargs,
        )

    def close(self) -> None:
        try:
            # Avoid executing a binary at all when no server was ever created.
            if self.socket.exists():
                self.run("kill-server")
        finally:
            self._root.cleanup()


# Top-level unittest discovery/direct-file imports bypass package __init__.
install_suite_guard()
