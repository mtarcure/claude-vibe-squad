"""Gemini launches use the subscription and keep the receipt field."""
from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parents[3]


class GeminiOverflowTests(unittest.TestCase):
    def test_retired_routes_absent(self):
        for path in ("bin/board-supervisor.sh", "shared/routing.md"):
            with self.subTest(path=path):
                self.assertEqual(re.findall(
                    r"gemini-3\.8-flash|gemini-4\-argon|gemini\.flash\.|gemini\.argon\.",
                    (ROOT / path).read_text()), [])

    def test_no_paid_retry(self):
        supervisor = (ROOT / "bin/board-supervisor.sh").read_text()
        for name in ("GEMINI_FLASH_OVERFLOW_RUNNER", "gemini_flash_overflow_command",
                     "_gemini_api_overflow_used", "GEMINI_API_OVERFLOW_MARKER",
                     "gemini-api-overflow"):
            with self.subTest(name=name):
                self.assertNotIn(name, supervisor)

    def test_both_receipts_keep_subscription(self):
        supervisor = (ROOT / "bin/board-supervisor.sh").read_text()
        self.assertEqual(supervisor.count(
            '"gemini_auth_route": "subscription" if lane == "gemini" else None,'), 2)
