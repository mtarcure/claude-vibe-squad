#!/usr/bin/env python3
"""bin/charter.sh starts, parks, resumes, closes and lists Chrono's promises."""

from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[3]
PYTHON_DIR = ROOT / "scripts" / "python"
if str(PYTHON_DIR) not in sys.path:
    sys.path.insert(0, str(PYTHON_DIR))

from chrono_state import thread_charters  # noqa: E402

CHARTER = ROOT / "bin" / "charter.sh"


class CharterCommandTests(unittest.TestCase):
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory(prefix="charter-command-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.active = self.root / thread_charters.CHARTERS_REL
        self.parked = self.active.parent / "parked"
        self.complete = self.active.parent / "complete"

    def run_it(self, *argv: str, code: int = 0) -> subprocess.CompletedProcess[str]:
        environment = {**os.environ, "VAULT_ROOT": str(self.root), "PYTHONDONTWRITEBYTECODE": "1"}
        environment.pop("PYTHONPATH", None)
        result = subprocess.run(
            ["/bin/bash", str(CHARTER), *argv],
            capture_output=True, text=True, cwd=self.root, env=environment, timeout=30,
        )
        self.assertEqual(result.returncode, code, result.stdout + result.stderr)
        return result

    def files(self) -> dict[str, str]:
        rail = self.active.parent
        return {str(p.relative_to(rail)): p.read_text(encoding="utf-8") for p in rail.rglob("*.md")}

    def tick(self, name: str) -> None:
        path = self.active / f"{name}.md"
        path.write_text(path.read_text(encoding="utf-8").replace("- [ ]", "- [x]"), encoding="utf-8")

    def test_start_writes_a_charter_the_parser_accepts(self) -> None:
        self.run_it("start", "atlas", "Ship Atlas\nthis week.", "the page is live", "the owner saw it")
        self.assertEqual(
            (self.active / "atlas.md").read_text(encoding="utf-8"),
            "## THE ASK\nShip Atlas this week.\n\n## OPEN LOOPS\n- (none)\n\n"
            "## DONE-WHEN\n- [ ] the page is live\n- [ ] the owner saw it\n",
        )
        charter = thread_charters.parse_charter(self.active / "atlas.md")
        self.assertEqual(charter.issues, ())
        self.assertEqual(len(charter.done_when), 2)
        self.assertFalse(charter.done_when_met)
        # The other charter command takes it from here.
        thread_charters.record_action("active", "sent", ["TASK-1"], why="w", resume="r", root=self.root)

    def test_start_with_one_active_is_refused_and_names_it(self) -> None:
        self.run_it("start", "atlas", "Ship Atlas.", "done")
        before = self.files()
        refused = self.run_it("start", "borealis", "Ship Borealis.", "done", code=3)
        self.assertIn("atlas", refused.stderr)
        self.assertIn("--park-current", refused.stderr)
        self.assertEqual(self.files(), before)

    def test_park_current_parks_that_one_first(self) -> None:
        self.run_it("start", "atlas", "Ship Atlas.", "done")
        self.run_it("start", "--park-current", "borealis", "Ship Borealis.", "done")
        self.assertEqual(sorted(self.files()), ["active/borealis.md", "parked/atlas.md"])

    def test_a_start_that_cannot_work_parks_nothing(self) -> None:
        self.run_it("start", "atlas", "Ship Atlas.", "done")
        before = self.files()
        cases = {
            "empty ask": ("borealis", "  ", "done"),
            "empty done-when": ("borealis", "Ship it.", " "),
            "a heading as the ask": ("borealis", "## DONE-WHEN", "done"),
            "a path as the name": ("../borealis", "Ship it.", "done"),
            "a dot in the name": ("v1.2", "Ship it.", "done"),
            "the word that means the active one": ("active", "Ship it.", "done"),
            "the name of the current one": ("atlas", "Ship it.", "done"),
        }
        for label, argv in cases.items():
            with self.subTest(case=label):
                self.run_it("start", "--park-current", *argv, code=3)
                self.assertEqual(self.files(), before)

    def test_a_used_name_is_never_overwritten(self) -> None:
        self.run_it("start", "atlas", "First.", "done")
        self.run_it("park", "atlas")
        self.assertIn("parked", self.run_it("start", "atlas", "Second.", "done", code=3).stderr)
        self.run_it("resume", "atlas")
        self.tick("atlas")
        self.run_it("close", "atlas")
        self.assertIn("complete", self.run_it("start", "atlas", "Third.", "done", code=3).stderr)
        # A file made by hand with the same name does not replace the kept one either.
        self.active.joinpath("atlas.md").write_text(
            "## THE ASK\nFourth.\n\n## OPEN LOOPS\n- (none)\n\n## DONE-WHEN\n- [x] done\n", encoding="utf-8"
        )
        before = self.files()
        self.run_it("close", "atlas", code=3)
        self.assertEqual(self.files(), before)

    def test_close_with_an_open_item_is_refused_and_lists_it(self) -> None:
        self.run_it("start", "atlas", "Ship Atlas.", "the page is live", "the owner saw it")
        path = self.active / "atlas.md"
        path.write_text(
            path.read_text(encoding="utf-8").replace("- [ ] the page", "- [x] the page"), encoding="utf-8"
        )
        thread_charters.append_receipt(path, "QUEUE Q-007", "later — why: w; resume: r")
        refused = self.run_it("close", "atlas", code=3)
        self.assertIn("- [ ] the owner saw it", refused.stderr)
        self.assertNotIn("the page is live", refused.stderr)
        self.assertIn("Q-007", refused.stderr)
        self.assertTrue(path.exists())
        thread_charters.append_receipt(path, "DROP resolves Q-007", "later — why: w; resume: r")
        self.tick("atlas")
        self.run_it("close", "atlas")
        self.assertEqual(list(self.files()), ["complete/atlas.md"])

    def test_resume_brings_a_parked_one_back_unless_another_is_active(self) -> None:
        self.run_it("start", "atlas", "Ship Atlas.", "done")
        text = (self.active / "atlas.md").read_text(encoding="utf-8")
        self.run_it("start", "--park-current", "borealis", "Ship Borealis.", "done")
        refused = self.run_it("resume", "atlas", code=3)
        self.assertIn("borealis", refused.stderr)
        self.run_it("park", "borealis")
        self.run_it("resume", "atlas")
        self.assertEqual((self.active / "atlas.md").read_text(encoding="utf-8"), text)
        self.assertEqual(sorted(self.files()), ["active/atlas.md", "parked/borealis.md"])

    def test_an_unknown_name_is_refused(self) -> None:
        for command in ("park", "resume", "close"):
            with self.subTest(command=command):
                self.assertIn("nope", self.run_it(command, "nope", code=3).stderr)
        self.run_it("start", "atlas", "Ship Atlas.", "done")
        self.run_it("park", "../active/atlas", code=3)

    def test_list_prints_active_and_parked_ones(self) -> None:
        self.assertIn("no active or parked", self.run_it("list").stdout)
        self.run_it("start", "atlas", "Ship Atlas.", "done")
        self.run_it("start", "--park-current", "borealis", "Ship Borealis.", "one", "two")
        lines = self.run_it("list").stdout.splitlines()
        self.assertEqual(lines, [
            "active  borealis  done 0/2  Ship Borealis.",
            "parked  atlas  done 0/1  Ship Atlas.",
        ])

    def during(self, name: str, other) -> mock._patch:
        """Run ``other`` in the middle of a write, at the call to ``name``.

        A writer that waits its turn is still waiting when the join gives up;
        one that does not has finished by then.
        """
        owner, attribute = (os, name) if hasattr(os, name) else (thread_charters, name)
        real = getattr(owner, attribute)
        thread = threading.Thread(target=other)
        self.addCleanup(lambda: thread.ident and thread.join())

        def call(*args, **kwargs):
            result = real(*args, **kwargs)
            if thread.ident is None:
                thread.start()
                thread.join(timeout=1)
            return result

        self.other = thread
        return mock.patch.object(owner, attribute, call)

    def test_parallel_receipts_all_land(self) -> None:
        self.run_it("start", "atlas", "Ship Atlas.", "done")
        path = self.active / "atlas.md"
        gate = threading.Barrier(12)

        def write(number: int) -> None:
            gate.wait()
            if number % 2:
                thread_charters.append_receipt(path, f"QUEUE Q-{number}", "idea — why: w; resume: r")
            else:
                thread_charters.record_action(
                    "atlas", "sent", [f"TASK-{number}"], why="w", resume="r", root=self.root
                )

        threads = [threading.Thread(target=write, args=(number,)) for number in range(12)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        charter = thread_charters.parse_charter(path)
        self.assertEqual(charter.issues, ())
        self.assertEqual(len(charter.open_loops), 12)

    def test_a_park_during_a_receipt_leaves_one_file(self) -> None:
        self.run_it("start", "atlas", "Ship Atlas.", "done")
        # chmod is the last step before the new text replaces the old file.
        with self.during("chmod", lambda: self.run_it("park", "atlas")):
            thread_charters.record_action("atlas", "sent", ["TASK-1"], why="w", resume="r", root=self.root)
        self.other.join()
        self.assertEqual(list(self.files()), ["parked/atlas.md"])
        self.assertIn("sent TASK-1", self.files()["parked/atlas.md"])

    def test_a_receipt_during_a_park_is_refused(self) -> None:
        self.run_it("start", "atlas", "Ship Atlas.", "done")
        path = self.active / "atlas.md"
        refused: list[str] = []

        def write() -> None:
            try:
                thread_charters.append_receipt(path, "QUEUE Q-1", "idea — why: w; resume: r")
            except thread_charters.CharterAppendRefused as exc:
                refused.append(str(exc))

        with self.during("_refuse_used", write), mock.patch("builtins.print"):
            code = thread_charters.main(["park", "--root", str(self.root), "atlas"])
        self.other.join()
        self.assertEqual(code, 0)
        self.assertEqual(list(self.files()), ["parked/atlas.md"])
        self.assertEqual(len(refused), 1)

    def test_a_new_step_during_an_automatic_line_stays_the_step(self) -> None:
        self.run_it("start", "atlas", "Ship Atlas.", "done")
        path = self.active / "atlas.md"
        thread_charters.append_receipt(path, "FOLD", "a — why: w; resume: old step")
        with self.during("last_resume_point", lambda: thread_charters.append_receipt(
            path, "FOLD", "b — why: w; resume: new step"
        )):
            thread_charters.record_action("atlas", "sent", ["TASK-1"], why="w", resume="r", root=self.root)
        self.other.join()
        step = thread_charters.last_resume_point(thread_charters.parse_charter(path))
        self.assertEqual(step.resume, "new step")

    def test_no_or_unknown_command_prints_usage(self) -> None:
        for argv in ((), ("-h",), ("append", "atlas", "FOLD", "x")):
            with self.subTest(argv=argv):
                self.assertIn("charter.sh start", self.run_it(*argv, code=2).stderr)


if __name__ == "__main__":
    unittest.main()
