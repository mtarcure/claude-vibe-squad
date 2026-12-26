import json
from pathlib import Path
import tempfile
import unittest

from scripts.python.tests.public_checkout import is_withheld

TRIAL_WITHHELD = is_withheld("bench/trial/compare.py")
if not TRIAL_WITHHELD:
    from bench.trial import compare


@unittest.skipIf(TRIAL_WITHHELD, "the public export omits trial comparison")
class TrialTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.state = self.root / "_state"
        self.state.mkdir()
        self.projects = self.root / "projects"
        self.chrono = self.projects / str(self.root / "chrono").replace("/", "-")
        self.chrono.mkdir(parents=True)
        self.when = "2026-10-01T12:00:00Z"

    def measure(self):
        return compare.measure(self.root, self.projects, "2026-10-01", "2026-10-02")

    def test_registry_archive_and_sessions(self):
        row = dict(to_model="gpt-codex", worker_reported_status="complete", status="closed",
                   dispatched_at=self.when, completed_at="2026-10-01T12:10:00Z", speed="normal")
        archive = {"A": dict(row, status="superseded", worker_reported_status="needs_human"),
                   "B": dict(row, status="cancelled"), "old": dict(row, dispatched_at="2025-10-01")}
        live = {"B": dict(row, completed_at="2026-10-01T12:20:00Z"),
                "C": dict(row, to_model="claude", speed="fast", worker_reported_status="cancelled")}
        for suffix, tasks in (("-archive", archive), ("", live)):
            (self.state / f"active-tasks{suffix}.json").write_text(json.dumps({"tasks": tasks}))

        def assistant(ident, output):
            return dict(type="assistant", requestId=ident, timestamp=self.when, message=dict(usage=dict(
                input_tokens=10, cache_creation_input_tokens=30, cache_read_input_tokens=40,
                output_tokens=output)))

        def user(text):
            return dict(type="user", timestamp=self.when, message=dict(content=text))

        boundary = dict(type="system", subtype="compact_boundary", timestamp=self.when,
                        compactMetadata=dict(trigger="auto"))
        rows = [boundary, dict(user("already told you"), isCompactSummary=True),
                assistant("one", 1), assistant("one", 20), dict(user("no"), isMeta=True),
                user([dict(type="tool_result", content="wrong")]), user("I already told you this")]
        rows += [user("continue")] * 19 + [user("That's wrong"), user("ok")]
        rows += [boundary, dict(assistant("two", 20), timestamp="2026-10-02T12:00:00Z")]
        rows += [dict(user(f"[vibesquad] {free} free"), timestamp=at)
                 for free, at in [("DISK WARNING: 7.5 GiB", self.when), ("Disk: 5.0 GB", self.when),
                                  ("Disk: 1.0 GB", "2026-10-03T12:00:00Z")]]
        rows += [user([dict(type="tool_result", content="[vibesquad] DISK WARNING: 2 GiB free")])]
        # Claude Code saves what is typed while Chrono works as an attachment.
        rows += [dict(type="attachment", timestamp=self.when, attachment=dict(type=kind, prompt=text))
                 for kind, text in [("queued_command", "[vibesquad] Disk: 4.5 GB free. The cleaner"),
                                    ("queued_command", "That's wrong"),
                                    ("other", "[vibesquad] DISK WARNING: 3 GiB free")]]
        (self.chrono / "first.jsonl").write_text("\n".join(map(json.dumps, rows)))
        other = self.projects / "elsewhere"
        other.mkdir()
        (other / "other.jsonl").write_text(json.dumps(assistant("three", 120)))
        results = self.measure()
        self.assertEqual(results["codex_needs_human_pct"], 50)
        self.assertEqual(results["redone_or_cancelled"], 2)
        self.assertEqual(results["median_minutes"], {"fast": 10, "normal": 15})
        self.assertEqual(results["chrono_tokens_per_day"], 100)
        self.assertEqual(results["chrono_share_pct"], 50)
        self.assertEqual(results["reload_tokens"], [80, 80])
        self.assertEqual(results["corrections_near_pct"], 5)
        self.assertEqual(results["corrections_far_pct"], 50)
        self.assertEqual(results["lowest_free_gib"], 4.5)
        for line in compare.render(results).splitlines():
            self.assertIn("source", line)
            self.assertNotIn("not measured", line)

    def test_no_input_is_not_zero(self):
        (self.chrono / "broken.jsonl").write_text('{\n{"type":"assistant"}')
        lines = compare.render(self.measure()).splitlines()
        self.assertGreaterEqual(len(lines), 9)
        for line in lines:
            self.assertIn("not measured", line)
            self.assertIn("source", line)

    def test_no_speed_and_no_worker_report(self):
        row = dict(to_model="gpt-codex", status="closed", dispatched_at=self.when,
                   completed_at="2026-10-01T12:09:00Z")
        (self.state / "active-tasks.json").write_text(json.dumps({"A": row}))
        results = self.measure()
        self.assertIsNone(results["codex_needs_human_pct"])
        self.assertEqual(results["median_minutes"], {"unrecorded": 9})
        self.assertEqual(results["redone_or_cancelled"], 0)
        with self.assertRaises(ValueError):
            compare.measure(self.root, self.projects, "2026-10-02", "2026-10-01")
