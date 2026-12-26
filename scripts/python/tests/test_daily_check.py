"""The daily check: problems only, worst first, at most eight lines.

Every source is a fixture: a fake HOME with the model caches, a fake repo root
with nightly logs and registries, and a stub `run` standing in for agy, gh, brew
and npm. Nothing here talks to a model, signs in, or reads the real home folder.
"""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import daily_check as dc  # noqa: E402

NOW = datetime(2026, 12, 23, 11, 0, tzinfo=timezone.utc).timestamp()
DAY = 86400
AGY_OUTPUT = "Fetching\ngemini-helium-high\ngemini-4-neon-high\nclaude-opus-5-5-high\n"


def completed(stdout="", returncode=0):
    return subprocess.CompletedProcess([], returncode, stdout, "")


class Fixture:
    def __init__(self, tmp: Path):
        self.root = tmp / "repo"
        self.home = tmp / "home"
        (self.root / "shared/registries").mkdir(parents=True)
        (self.root / "_state/nightly-failures").mkdir(parents=True)
        (self.root / "model-lanes/claude").mkdir(parents=True)
        (self.root / "chrono").mkdir()
        self.home.mkdir()
        self.profiles([("claude.a", "claude", "claude-opus-5-5"), ("codex.a", "codex", "gpt-6.3-astra"),
                       ("grok.a", "grok", "grok-4.7"), ("gem.a", "gemini", "gemini-helium-high")])
        self.caches(codex=["gpt-6.3-astra"], grok=["grok-4.7"], claude=["claude-opus-5-5"])
        self.state = tmp / "daily-check-state.json"

    def profiles(self, rows):
        text = "profile_id\tlane\tmodel_id\teffort\tflags\tusage\n" + "".join(
            f"{p}\t{lane}\t{model}\thigh\tnone\tprimary\n" for p, lane, model in rows)
        (self.root / "shared/registries/profiles.tsv").write_text(text)

    def caches(self, codex, grok, claude):
        (self.home / ".codex").mkdir(exist_ok=True)
        (self.home / ".codex/models_cache.json").write_text(json.dumps({"models": [{"slug": s} for s in codex]}))
        (self.home / ".grok").mkdir(exist_ok=True)
        (self.home / ".grok/models_cache.json").write_text(json.dumps({"models": {m: {} for m in grok}}))
        catalog = self.home / ".claude/cache/model-catalog"
        catalog.mkdir(parents=True, exist_ok=True)
        (catalog / "abc-cc.json").write_text(json.dumps(
            {"catalog": {"config": {"models": [{"id": m} for m in claude]}}}))

    def night(self, day: str, phases: dict[str, bool]):
        lines = [f"[{day}T11:00:00Z] === Claude-Vibe-Squad nightly start: {day} ==="]
        for name, ok in phases.items():
            lines.append(f"[{day}T11:00:01Z] === START phase: {name} ===")
            lines.append(f"[{day}T11:00:02Z] === {'OK   ' if ok else 'FAIL '} phase: {name}{'' if ok else ' (continuing)'} ===")
        (self.root / "_state/nightly-failures" / f"{day}.log").write_text("\n".join(lines) + "\n")


class DailyCheckTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.fx = Fixture(Path(tmp.name))
        self.responses = {"agy": completed(AGY_OUTPUT)}

    def run_check(self, **kw):
        def runner(command, **_):
            return self.responses.get(command[0], completed("", 127))
        defaults = dict(root=self.fx.root, home=self.fx.home, now=NOW, run=runner, state_path=self.fx.state)
        defaults.update(kw)
        return dc.daily_check(**defaults)

    # --- model names -------------------------------------------------------
    def test_all_model_names_present_is_silent(self) -> None:
        self.assertEqual([p for p in self.run_check_problems() if p.kind == "models"], [])

    def run_check_problems(self, **kw):
        def runner(command, **_):
            return self.responses.get(command[0], completed("", 127))
        defaults = dict(root=self.fx.root, home=self.fx.home, now=NOW, run=runner, state_path=self.fx.state)
        defaults.update(kw)
        return dc.collect(**defaults)

    def test_a_model_name_no_lane_lists_any_more_is_reported_per_lane(self) -> None:
        self.fx.profiles([("claude.a", "claude", "claude-opus-5-5"), ("codex.a", "codex", "gpt-gone"),
                          ("grok.a", "grok", "grok-4.7"), ("gem.a", "gemini", "gemini-gone-low"),
                          ("gem.b", "gemini", "gemini-gone-high")])
        found = [p for p in self.run_check_problems() if p.kind == "models"]
        text = " | ".join(p.text for p in found)
        self.assertIn("gemini-gone-low", text)
        self.assertIn("gemini-gone-high", text)
        self.assertIn("gpt-gone", text)
        self.assertTrue(all(p.rank == 1 for p in found))

    def test_an_unreadable_model_list_is_a_low_rank_note_not_a_false_alarm(self) -> None:
        self.responses["agy"] = completed("", 1)
        (self.fx.home / ".grok/models_cache.json").unlink()
        found = [p for p in self.run_check_problems() if p.kind == "models"]
        self.assertEqual(sorted(p.rank for p in found), [3, 3])
        self.assertTrue(all("could not be read" in p.text for p in found))

    # --- background jobs ---------------------------------------------------
    def test_nightly_step_failing_several_nights_in_a_row_names_the_streak_and_last_pass(self) -> None:
        for n, ok in ((6, True), (5, False), (4, False), (3, False), (2, False), (1, False)):
            day = (datetime.fromtimestamp(NOW, timezone.utc) - timedelta(days=n)).strftime("%Y-%m-%d")
            self.fx.night(day, {"vault-snapshot": True, "prune-board-scratch": ok})
        self.fx.night("2026-12-23", {"vault-snapshot": True, "prune-board-scratch": False})
        found = [p for p in self.run_check_problems() if p.kind == "nightly"]
        self.assertEqual(len(found), 1, found)
        self.assertIn("prune-board-scratch", found[0].text)
        self.assertIn("6 nights in a row", found[0].text)
        self.assertIn("2026-12-17", found[0].text)  # last night it passed
        self.assertEqual(found[0].rank, 1)

    def test_doctor_sees_last_nights_failure_before_that_phase_runs(self):
        self.fx.night("2026-12-22", {"vault-snapshot": True, "prune-board-scratch": False})
        self.fx.night("2026-12-23", {"vault-snapshot": True})
        found = [p for p in self.run_check_problems() if p.kind == "nightly"]
        self.assertEqual(len(found), 1)
        self.assertIn("prune-board-scratch", found[0].text)
        self.assertEqual(found[0].rank, 2)

    def test_a_single_failed_night_is_lower_rank_and_a_healthy_night_is_silent(self) -> None:
        self.fx.night("2026-12-22", {"a": True, "b": True})
        self.fx.night("2026-12-23", {"a": True, "b": False})
        found = [p for p in self.run_check_problems() if p.kind == "nightly"]
        self.assertEqual([(p.rank, "b" in p.text) for p in found], [(2, True)])

    def test_the_nightly_not_having_run_for_days_is_reported(self) -> None:
        self.fx.night("2026-12-19", {"a": True})
        found = [p for p in self.run_check_problems() if p.kind == "nightly"]
        self.assertIn("has not run since 2026-12-19", found[0].text)

    def test_the_cleaner_and_the_backup_and_the_watcher_report_their_age(self) -> None:
        self.fx.night("2026-12-23", {"a": True})
        stamp = self.fx.root / "_state/disk-hygiene.json"
        stamp.write_text(json.dumps({"last_success": NOW - 45 * DAY}))
        beat = self.fx.root / "_state/runtime/watcher-fleet/squad/outbox-watcher.heartbeat"
        beat.parent.mkdir(parents=True)
        beat.touch()
        import os
        os.utime(beat, (NOW - 5 * 3600, NOW - 5 * 3600))
        snap = self.fx.home / "vault-snapshots"
        snap.mkdir()
        old = snap / "chrono-vault-20261219-110000Z.tar.gz"
        old.write_bytes(b"x")
        os.utime(old, (NOW - 4 * DAY, NOW - 4 * DAY))
        texts = {p.kind: p.text for p in self.run_check_problems() if p.kind in ("cleaner", "backup", "watcher")}
        self.assertIn("45 days", texts["cleaner"])
        self.assertIn("4 days", texts["backup"])
        self.assertIn("5 hours", texts["watcher"])

    def test_fresh_cleaner_backup_and_watcher_are_silent(self) -> None:
        import os
        self.fx.night("2026-12-23", {"a": True})
        (self.fx.root / "_state/disk-hygiene.json").write_text(json.dumps({"last_success": NOW - 600}))
        beat = self.fx.root / "_state/runtime/watcher-fleet/squad/outbox-watcher.heartbeat"
        beat.parent.mkdir(parents=True)
        beat.touch()
        os.utime(beat, (NOW - 300, NOW - 300))
        snap = self.fx.home / "vault-snapshots"
        snap.mkdir()
        fresh = snap / "chrono-vault-20261223-030000Z.tar.gz"
        fresh.write_bytes(b"x")
        os.utime(fresh, (NOW - 3600, NOW - 3600))
        self.assertEqual([p for p in self.run_check_problems() if p.kind in ("cleaner", "backup", "watcher")], [])

    # --- GitHub checks -----------------------------------------------------
    def github_runs(self, rows):
        self.responses["git"] = completed("origin\thttps://github.com/acme/private.git (fetch)\n"
                                          "origin\thttps://github.com/acme/private.git (push)\n")
        self.responses["gh"] = completed(json.dumps(rows))

    def iso(self, days_ago):
        return datetime.fromtimestamp(NOW - days_ago * DAY, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    def test_a_recently_failing_github_check_says_when_it_last_passed(self) -> None:
        self.github_runs([
            {"workflowName": "Squad Validate", "conclusion": "failure", "createdAt": self.iso(1)},
            {"workflowName": "Squad Validate", "conclusion": "failure", "createdAt": self.iso(2)},
            {"workflowName": "Squad Validate", "conclusion": "success", "createdAt": self.iso(56)},
            {"workflowName": "Public Validate", "conclusion": "success", "createdAt": self.iso(1)},
        ])
        found = [p for p in self.run_check_problems() if p.kind == "github"]
        self.assertEqual(len(found), 1, found)
        self.assertIn("Squad Validate", found[0].text)
        self.assertIn("56 days", found[0].text)

    def test_a_check_nobody_has_run_for_a_week_is_not_news(self) -> None:
        self.github_runs([{"workflowName": "Squad Validate", "conclusion": "failure", "createdAt": self.iso(9)}])
        self.assertEqual([p for p in self.run_check_problems() if p.kind == "github"], [])

    def test_cancelled_and_unfinished_runs_do_not_count(self) -> None:
        self.github_runs([{"workflowName": "X", "conclusion": "cancelled", "createdAt": self.iso(1)},
                          {"workflowName": "X", "conclusion": "", "createdAt": self.iso(0)},
                          {"workflowName": "X", "conclusion": "success", "createdAt": self.iso(2)}])
        self.assertEqual([p for p in self.run_check_problems() if p.kind == "github"], [])

    def test_gh_not_answering_is_one_low_rank_line(self) -> None:
        self.responses["git"] = completed("origin\thttps://github.com/acme/private.git (fetch)\n")
        self.responses["gh"] = completed("", 1)
        found = [p for p in self.run_check_problems() if p.kind == "github"]
        self.assertEqual([(p.rank, "could not be read" in p.text) for p in found], [(3, True)])

    # --- connections and tools ---------------------------------------------
    def test_connections_that_do_not_answer_come_from_doctors_own_audit(self) -> None:
        found = self.run_check_problems(unusable_required="chrono-vault ", unusable_optional="chrono-recon firebase ",
                                        browser="false")
        lines = [p for p in found if p.kind == "connections"]
        self.assertEqual(sorted(p.rank for p in lines), [1, 1, 2])
        text = " ".join(p.text for p in lines)
        for name in ("chrono-vault", "chrono-recon", "firebase", "browser"):
            self.assertIn(name, text)

    def test_tools_behind_lists_only_the_watched_ones_and_flags_a_major_version(self) -> None:
        brew = {"formulae": [{"name": "gh", "installed_versions": ["2.89.0"], "current_version": "2.108.0"},
                             {"name": "node", "installed_versions": ["25.9.0_2"], "current_version": "26.15.1_2"},
                             {"name": "abseil", "installed_versions": ["1"], "current_version": "2"}], "casks": []}
        self.responses["brew"] = completed(json.dumps(brew))
        self.responses["npm"] = completed(json.dumps({"@openai/codex": {"current": "0.177.1", "latest": "0.180.0"},
                                                      "markdownlint-cli2": {"current": "0.22.0", "latest": "0.25.0"}}))
        found = [p for p in self.run_check_problems() if p.kind == "tools"]
        self.assertEqual(len(found), 1)
        for name in ("gh 2.89.0", "node 25.9.0", "@openai/codex 0.177.1"):
            self.assertIn(name, found[0].text)
        self.assertNotIn("abseil", found[0].text)
        self.assertNotIn("markdownlint", found[0].text)
        self.assertEqual(found[0].rank, 2)  # node is a major version behind

    # --- instruction size --------------------------------------------------
    def test_instruction_size_per_lane_flags_a_lane_over_its_limit_and_growth(self) -> None:
        (self.fx.root / "CLAUDE.md").write_text("word " * 100)
        (self.fx.root / "chrono/CLAUDE.md").write_text("word " * 3500)
        (self.fx.root / "model-lanes/claude/CLAUDE.md").write_text("word " * 50)
        found = [p for p in self.run_check_problems() if p.kind == "instructions"]
        self.assertEqual(len(found), 1, found)
        self.assertIn("Chrono", found[0].text)
        self.assertIn("3,600 words", found[0].text)
        self.assertEqual(found[0].rank, 3)
        # second run: the same size is no longer news about growth, still over the limit
        self.assertEqual(len([p for p in self.run_check_problems() if p.kind == "instructions"]), 1)
        # growth of a lane that is under its limit is reported on the day it happens
        (self.fx.root / "model-lanes/claude/CLAUDE.md").write_text("word " * 400)
        grown = [p for p in self.run_check_problems() if p.kind == "instructions" and "Claude workers" in p.text]
        self.assertEqual(len(grown), 1)
        self.assertIn("grew", grown[0].text)

    def test_files_an_adapter_names_are_counted_in_that_lanes_size(self) -> None:
        (self.fx.root / "AGENTS.md").write_text("Read `CLAUDE.md` and `docs/big.md` and `missing.md` first.\n")
        (self.fx.root / "CLAUDE.md").write_text("word " * 100)
        (self.fx.root / "docs").mkdir()
        (self.fx.root / "docs/big.md").write_text("word " * 1500)
        sizes = dc.lane_word_counts(self.fx.root)
        self.assertEqual(sizes["Codex"], 7 + 100 + 1500)

    # --- the cap and the order ---------------------------------------------
    def test_output_is_worst_first_and_capped_at_eight_lines(self) -> None:
        profiles = [("c", "claude", "claude-opus-5-5")] + [(f"g{i}", "gemini", f"gone-{i}") for i in range(3)]
        self.fx.profiles(profiles)
        for n in range(12):
            day = (datetime.fromtimestamp(NOW, timezone.utc) - timedelta(days=n)).strftime("%Y-%m-%d")
            self.fx.night(day, {f"step-{i}": False for i in range(6)})
        full = self.fx.root / "daily-check-2026-12-23.txt"
        lines = self.run_check(more_in=full)
        self.assertEqual(len(lines), 8)
        self.assertRegex(lines[-1], r"^\(\+\d+ more in daily-check-2026-12-23\.txt\)$")
        self.assertEqual(len(full.read_text().splitlines()), 7 + int(lines[-1].split("+")[1].split(" ")[0]))
        self.assertIn("gone-0", lines[0] + lines[1] + lines[2] + lines[3] + lines[4] + lines[5] + lines[6])

    def guide(self, name, updated="2026-12-20"):
        folder = self.fx.root / "guides"
        folder.mkdir(exist_ok=True)
        (folder / f"{name}.md").write_text(f"# {name}\n\nUpdated: {updated}\n\nOne line.\n")

    def test_a_guide_older_than_sixty_days_is_one_low_rank_line(self) -> None:
        self.guide("code", updated="2026-10-01")
        self.guide("video")
        found = [p for p in self.run_check_problems() if p.kind == "guides"]
        self.assertEqual([(p.rank, p.text) for p in found],
                         [(3, "Guides to look at: code.md: updated 2026-10-01, 83 days ago (limit 60).")])

    def test_many_old_guides_are_still_one_line(self) -> None:
        for name in ("code", "video", "security", "models"):
            self.guide(name, updated="2026-10-01")
        found = [p.text for p in self.run_check_problems() if p.kind == "guides"]
        self.assertEqual(len(found), 1)
        self.assertIn("code.md: updated 2026-10-01", found[0])
        self.assertTrue(found[0].endswith("(+2 more: python3 -m guides_check)."), found[0])

    def make_healthy(self) -> None:
        import os
        self.guide("video")
        self.fx.night("2026-12-23", {"a": True})
        (self.fx.root / "_state/disk-hygiene.json").write_text(json.dumps({"last_success": NOW - 600}))
        beat = self.fx.root / "_state/runtime/watcher-fleet/squad/outbox-watcher.heartbeat"
        beat.parent.mkdir(parents=True)
        beat.touch()
        os.utime(beat, (NOW - 300, NOW - 300))
        snap = self.fx.home / "vault-snapshots"
        snap.mkdir()
        fresh = snap / "chrono-vault-20261223-030000Z.tar.gz"
        fresh.write_bytes(b"x")
        os.utime(fresh, (NOW - 3600, NOW - 3600))

    def test_nothing_wrong_prints_nothing(self) -> None:
        self.make_healthy()
        self.assertEqual(self.run_check(), [])

    def test_a_check_that_crashes_is_reported_as_a_line_and_does_not_stop_the_rest(self) -> None:
        self.fx.night("2026-12-23", {"a": False})
        self.fx.night("2026-12-22", {"a": True})
        (self.fx.root / "shared/registries/profiles.tsv").unlink()
        found = self.run_check_problems()
        kinds = {p.kind for p in found}
        self.assertIn("nightly", kinds)
        self.assertTrue(any(p.kind == "models" and "could not be read" in p.text for p in found))


if __name__ == "__main__":
    unittest.main()
