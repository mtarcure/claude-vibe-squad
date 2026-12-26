"""reload_size.py measures what Chrono loads again after a summary. Made-up session files only."""
from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts" / "python"))

import reload_size  # noqa: E402


def boundary(uuid: str, at: str, kept: list[str] | None = None) -> dict:
    return {"type": "system", "subtype": "compact_boundary", "uuid": uuid, "timestamp": at,
            "compactMetadata": {"preservedMessages": {"uuids": kept or []}}}


def answer(tokens: int, *, uuid: str = "a", side: bool = False) -> dict:
    return {"type": "assistant", "uuid": uuid, "isSidechain": side, "message": {"usage": {
        "input_tokens": 10, "cache_read_input_tokens": tokens - 30, "cache_creation_input_tokens": 20,
        "output_tokens": 999}}}


def attachment(kind: str, **fields: object) -> dict:
    return {"type": "attachment", "attachment": {"type": kind, **fields}}


class ReloadSizeTests(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)

    def write(self, name: str, *rows: dict | str) -> None:
        self.folder.joinpath(name).write_text("".join(
            (row if isinstance(row, str) else json.dumps(row)) + "\n" for row in rows), encoding="utf-8")

    def test_the_first_request_after_each_summary_is_measured(self) -> None:
        self.write(
            "one.jsonl",
            answer(900_000),
            boundary("b1", "2026-01-02T10:00:00Z", kept=["old"]),
            attachment("instructions", files=[{"content": "x" * 4000}]),
            attachment("skill_listing", content="y" * 800, names=["not sent twice"] * 50),
            {"type": "user", "isCompactSummary": True, "message": {"content": "z" * 2000}},
            "a line that is not JSON",
            answer(5, uuid="old"),               # kept from before the summary
            answer(7_000, side=True),            # a helper's answer
            answer(0),                           # an error message carries no usage
            answer(120_000),
            answer(130_000),
            boundary("b2", "2026-01-03T10:00:00Z"),
            answer(80_000),
            boundary("b3", "2026-01-04T10:00:00Z"),  # no answer yet: nothing to measure
        )
        self.write("two.jsonl", boundary("b1", "2026-01-02T10:00:00Z"), answer(1))  # a resumed copy
        found = reload_size.reloads(self.folder)
        self.assertEqual([(r.at, r.tokens) for r in found],
                         [("2026-01-02T10:00:00Z", 120_000), ("2026-01-03T10:00:00Z", 80_000)])
        self.assertAlmostEqual(found[0].parts["instruction files"], 1000, delta=20)
        self.assertAlmostEqual(found[0].parts["skill list"], 200, delta=20)
        self.assertAlmostEqual(found[0].parts["the summary"], 500, delta=20)

    def test_the_report_gives_sizes_and_never_the_text(self) -> None:
        self.write("one.jsonl", boundary("b1", "2026-01-02T10:00:00Z"),
                   attachment("instructions", files=["a private sentence " * 400]), answer(120_000))
        result = subprocess.run(
            [sys.executable, "-B", str(ROOT / "scripts/python/reload_size.py"), str(self.folder)],
            capture_output=True, text=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("2026-01-02 10:00", result.stdout)
        self.assertIn("120,000", result.stdout)
        self.assertIn("instruction files", result.stdout)
        self.assertNotIn("private", result.stdout)

    def test_nothing_found_is_said_and_is_not_a_success(self) -> None:
        result = subprocess.run(
            [sys.executable, "-B", str(ROOT / "scripts/python/reload_size.py"), str(self.folder)],
            capture_output=True, text=True, timeout=20)
        self.assertEqual(result.returncode, 1)
        self.assertIn("No summary found", result.stdout)


if __name__ == "__main__":
    unittest.main()
