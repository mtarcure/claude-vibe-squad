"""send-task.sh tells the sender about low disk using the squad's own numbers.

Runs the REAL warn_low_disk function out of bin/send-task.sh with a stub `df`.
Under 40 GB cleaning runs and under 25 GB new work pauses; the old notice only
spoke up below 2 GB, when toolchains were already failing.
"""
import subprocess
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[3] / "bin" / "send-task.sh"


def function_source() -> str:
    text = SCRIPT.read_text(encoding="utf-8")
    start = text.index("warn_low_disk() {")
    return text[start:text.index("\n}\n", start) + 3]


class LowDiskNoticeTests(unittest.TestCase):
    def run_with_free_mb(self, free_mb: int) -> str:
        with tempfile.TemporaryDirectory() as directory:
            stub = Path(directory) / "df"
            stub.write_text(f"#!/bin/sh\nprintf 'Filesystem 1M-blocks Used Available Capacity Mounted\\n/dev/x 1 1 {free_mb} 1%% /\\n'\n")
            stub.chmod(0o755)
            script = f"VAULT_ROOT=/vault\n{function_source()}\nwarn_low_disk\n"
            result = subprocess.run(["/bin/bash", "-c", script], capture_output=True, text=True,
                                    env={"PATH": f"{directory}:/usr/bin:/bin"}, timeout=20)
            self.assertEqual(result.returncode, 0, result.stderr)
            return result.stdout

    def test_notice_below_forty_gb_names_both_thresholds(self) -> None:
        out = self.run_with_free_mb(30 * 1024)
        self.assertIn("predispatch notice", out)
        self.assertIn("40 GB", out)
        self.assertIn("25 GB", out)

    def test_no_notice_at_or_above_forty_gb(self) -> None:
        self.assertEqual(self.run_with_free_mb(40 * 1024), "")

    def test_unreadable_df_never_blocks(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            stub = Path(directory) / "df"
            stub.write_text("#!/bin/sh\necho garbage\n")
            stub.chmod(0o755)
            script = f"VAULT_ROOT=/vault\n{function_source()}\nwarn_low_disk\n"
            result = subprocess.run(["/bin/bash", "-c", script], capture_output=True, text=True,
                                    env={"PATH": f"{directory}:/usr/bin:/bin"}, timeout=20)
            self.assertEqual((result.returncode, result.stdout), (0, ""))


if __name__ == "__main__":
    unittest.main()
