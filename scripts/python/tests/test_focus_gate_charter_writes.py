"""Active charters change only through the sanctioned paths, whatever the focus state.

Between 2026-10-25 and 2026-10-27, 233 of the 270 receipts on the active charter
were written by python read-modify-write heredocs instead of bin/charter-append.sh.
They carried invented round timestamps, which defeats the stale-anchor check that
reads the newest receipt's stamp, and one was malformed. chrono/CLAUDE.md already
forbids this in words; the gate makes it a refusal with the alternative named.
"""

from __future__ import annotations

from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[3]
PYTHON_DIR = ROOT / "scripts" / "python"
if str(PYTHON_DIR) not in sys.path:
    sys.path.insert(0, str(PYTHON_DIR))

from chrono_state import focus_gate, thread_charters, workboard  # noqa: E402

CHARTER_TEXT = (
    "## THE ASK\nShip it\n\n## OPEN LOOPS\n\n## DONE-WHEN\n- [ ] shipped\n"
)
RECEIPT = "- 2026-10-26T13:40:00Z | FOLD | pasted by hand — why: no; resume: never"


class CharterWriteGateTests(unittest.TestCase):
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.tempdir = Path(temporary.name)
        self.ledger = self.tempdir / workboard.WORKBOARD_REL
        self.ledger.parent.mkdir(parents=True)
        # Focus is VALID throughout: the rule must hold regardless of focus.
        workboard.append_event(
            "start",
            path=self.ledger,
            event_id="EV-CHARTER-01",
            at="2026-10-28T17:00:01Z",
            item_id="FOCUS-A",
            summary="ship the charter write gate",
            why="receipts must carry real stamps",
            next_action="run this test",
        )
        self.charters = self.tempdir / thread_charters.CHARTERS_REL
        self.charters.mkdir(parents=True)
        self.existing = self.charters / "atlas.md"
        self.existing.write_text(CHARTER_TEXT, encoding="utf-8")

    def shell(self, command: str) -> focus_gate.GateDecision:
        return focus_gate.decide(
            focus_gate.PRE_TOOL_USE,
            ledger_path=self.ledger,
            tool_name="Bash",
            tool_input={"command": command},
        )

    def edit(self, tool: str, **tool_input: object) -> focus_gate.GateDecision:
        return focus_gate.decide(
            focus_gate.PRE_TOOL_USE,
            ledger_path=self.ledger,
            tool_name=tool,
            tool_input=tool_input,
        )

    def test_python_read_modify_write_of_a_charter_is_refused(self) -> None:
        # The exact live shape: cd into the rail, rewrite the file in a heredoc.
        command = (
            f"cd {self.charters} && ts=$(date -u +%FT%TZ) && python3 - \"$ts\" <<'EOF'\n"
            "import sys\np='atlas.md'; s=open(p).read()\n"
            "open(p,'w').write(s + '- ' + sys.argv[1] + ' | FOLD | x — why: y; resume: z\\n')\n"
            "EOF"
        )
        decision = self.shell(command)
        self.assertFalse(decision.allow)
        self.assertIn("charter-append.sh", decision.message)
        self.assertIn("bin/charter.sh", decision.message)
        rendered = focus_gate.render_hook_output(focus_gate.PRE_TOOL_USE, decision)
        self.assertEqual(rendered["hookSpecificOutput"]["permissionDecision"], "deny")

    def test_overwriting_an_existing_charter_is_refused(self) -> None:
        self.assertFalse(self.shell(f"cat > {self.existing} <<'EOF'\n{CHARTER_TEXT}EOF").allow)
        self.assertFalse(self.shell(f"printf '%s\\n' '{RECEIPT}' >> {self.existing}").allow)
        self.assertFalse(self.shell(f"sed -i '' 's/\\[ \\]/[x]/' {self.existing}").allow)
        self.assertFalse(self.shell(f"sed -n '/FOLD/w {self.charters}/atlas.md' {self.ledger}").allow)

    def test_sanctioned_paths_stay_allowed(self) -> None:
        allowed = (
            f"bash bin/charter-append.sh atlas FOLD 'x — why: y; resume: z'",
            f"bash {ROOT}/bin/charter-append.sh {self.existing} FOLD 'x — why: y; resume: z'",
            # Starting, parking and closing a promise, whatever its text mentions.
            f"bash bin/charter.sh start --park-current next 'Tidy {self.existing}' 'it is tidy'",
            f"cat {self.existing} && {ROOT}/bin/charter.sh close atlas",
            f"sed -n '1,40p' {self.existing}",
            f"grep -c 'QUEUE Q-' {self.existing}",
            f"cat {self.existing}",
            # Creating a charter that does not exist yet is how threads start.
            f"cat > {self.charters / 'new-thread.md'} <<'EOF'\n{CHARTER_TEXT}EOF",
            # Archiving goes through the module, which guards the transition.
            "PYTHONPATH=scripts/python python3 -B - <<'EOF'\n"
            "from chrono_state import thread_charters\n"
            f"thread_charters.archive_charter('{self.charters}/atlas.md', 'complete')\n"
            "EOF",
        )
        for command in allowed:
            with self.subTest(command=command.splitlines()[0]):
                self.assertTrue(self.shell(command).allow)

    def test_edit_tools_refuse_pasted_receipts_but_allow_ticks_and_creation(self) -> None:
        pasted = self.edit(
            "Edit", file_path=str(self.existing), old_string="## OPEN LOOPS\n",
            new_string=f"## OPEN LOOPS\n{RECEIPT}\n",
        )
        self.assertFalse(pasted.allow)
        self.assertIn("charter-append.sh", pasted.message)
        tick = self.edit(
            "Edit", file_path=str(self.existing), old_string="- [ ] shipped",
            new_string="- [x] shipped",
        )
        self.assertTrue(tick.allow)
        created = self.edit(
            "Write", file_path=str(self.charters / "fresh.md"), content=CHARTER_TEXT
        )
        self.assertTrue(created.allow)
        pasted_on_create = self.edit(
            "Write", file_path=str(self.charters / "fresh.md"),
            content=CHARTER_TEXT.replace("## OPEN LOOPS\n", f"## OPEN LOOPS\n{RECEIPT}\n"),
        )
        self.assertFalse(pasted_on_create.allow)

    def test_unrelated_writes_are_not_affected(self) -> None:
        self.assertTrue(self.shell(f"printf 'x\\n' >> {self.tempdir}/notes.md").allow)
        self.assertTrue(self.edit("Write", file_path=str(self.tempdir / "a.md"), content=RECEIPT).allow)


if __name__ == "__main__":
    unittest.main()
