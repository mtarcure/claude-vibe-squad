"""Guard against reviving the unused daemon summarizer."""
from pathlib import Path
import unittest

DAEMON = Path(__file__).resolve().parents[3] / "daemon"


class DaemonRoutesTests(unittest.TestCase):
    def test_no_summarizer(self):
        for path in ("flash_summarizer.py", "routes/summarize.py", "tests/test_summarize.py"):
            with self.subTest(path=path):
                self.assertFalse((DAEMON / path).exists())
        self.assertNotIn("summarize", (DAEMON / "main.py").read_text())
