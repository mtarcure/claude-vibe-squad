"""A local fnm installation must leave the worker's trusted PATH in order."""
from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[3]
SOURCE = (ROOT / "bin" / "board-supervisor.sh").read_text()


def _namespace() -> dict:
    start = SOURCE.index("def _validated_trusted_host_path(")
    end = SOURCE.index("\ndef trusted_worker_environment(", start)

    def deny(reason: str) -> None:
        raise ValueError(reason)

    namespace = {"os": os, "Path": Path, "deny": deny,
                 "DEFAULT_LANE_PATH": "/usr/bin:/bin:/usr/sbin:/sbin"}
    exec(compile(SOURCE[start:end], "board-supervisor.sh:node-path", "exec"), namespace)
    return namespace


class WorkerNodePathTests(unittest.TestCase):
    def test_installed_node_is_neither_added_nor_promoted(self) -> None:
        validate = _namespace()["_validated_trusted_host_path"]
        with tempfile.TemporaryDirectory() as home:
            fnm = Path(home) / ".local/share/fnm"
            node = fnm / "node-versions/v22.24.0/installation/bin"
            node.mkdir(parents=True)
            for trusted in ("/usr/bin:/bin", f"/usr/bin:{node}:/bin", f"{node}:/usr/bin:/bin"):
                env = {"HOME": home, "FNM_DIR": str(fnm), "TRUSTED_HOST_PATH": trusted}
                with self.subTest(trusted=trusted), mock.patch.dict(os.environ, env):
                    self.assertEqual(validate(), trusted)

    def test_unset_path_uses_lane_default(self) -> None:
        namespace = _namespace()
        with mock.patch.dict(os.environ, clear=True):
            self.assertEqual(namespace["_validated_trusted_host_path"](), namespace["DEFAULT_LANE_PATH"])

    def test_the_path_checks_still_apply(self) -> None:
        validate = _namespace()["_validated_trusted_host_path"]
        for invalid in ("", "/usr/bin::/bin", "/usr/bin:relative", "/usr/bin:.", "/bin:/bad\npath"):
            with self.subTest(path=invalid), mock.patch.dict(os.environ, {"TRUSTED_HOST_PATH": invalid}):
                with self.assertRaisesRegex(ValueError, "absolute"):
                    validate()


if __name__ == "__main__":
    unittest.main()
