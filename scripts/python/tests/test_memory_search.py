#!/usr/bin/env python3
"""bin/memory-search: one ranked keyword search over private notes, decisions and vault notes.

Hermetic: every root is a temp folder and HOME points inside it. The command is
driven as a process, because the output text is the contract Chrono reads. All
notes and decisions here are made up; real ones never belong in this file.
"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import sqlite3
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[3]
COMMAND = ROOT / "bin" / "memory-search"
sys.path.insert(0, str(ROOT / "scripts" / "python"))

import memory_search  # noqa: E402

NOTE_FERNS = """---
name: feedback_water_ferns_with_slow_pour_can
description: water the ferns with the slow-pour-can, never with the hose
type: feedback
---
Use the slow-pour-can for the ferns. The hose washed the soil out once.
"""
NOTE_OVEN = """---
name: feedback_oven_door_sticks
description: lift the oven door before pulling it
type: feedback
---
Lift the handle a little, then pull. Grease the hinge every spring.
"""
VAULT_NOTE = """---
schema_version: 1
id: "mem-aaaaaaaaaaaa"
title: "The blue kettle whistles before the water boils"
type: "learning"
status: "candidate"
sensitivity: "restricted"
---
The whistle of the blue kettle can sound a minute early on a small flame.
"""


def decision(did: str, statement: str, supersedes: list[str] | None = None) -> str:
    return json.dumps({
        "decision_id": did, "status": "confirmed", "home": "product",
        "statement": statement, "scope": ["bakery"], "source_turn_ids": ["t"],
        "supersedes": supersedes or [], "timestamp": "2026-12-01T00:00:00Z",
    })


class MemorySearchFixture(unittest.TestCase):
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory(prefix="memory-search-")
        self.addCleanup(temporary.cleanup)
        self.tmp = Path(temporary.name)
        self.notes = self.tmp / "notes"
        self.notes.mkdir()
        (self.notes / "feedback_water_ferns_with_slow_pour_can.md").write_text(NOTE_FERNS)
        (self.notes / "feedback_oven_door_sticks.md").write_text(NOTE_OVEN)
        (self.notes / "MEMORY.md").write_text(
            "- [Ferns](feedback_water_ferns_with_slow_pour_can.md) - use the slow-pour-can\n"
        )
        (self.notes / "index-older.md").write_text("- [Older](feedback_oven_door_sticks.md) - oven\n")
        self.repo = self.tmp / "repo"
        (self.repo / "_state" / "chrono").mkdir(parents=True)
        (self.repo / "_state" / "chrono" / "decisions.jsonl").write_text(
            "\n".join([
                decision("DEC-old", "Bakery stall opens at seven"),
                decision("DEC-new", "Bakery stall opens at nine", ["DEC-old"]),
                decision("DEC-other", "Flour is ordered on Tuesdays"),
            ]) + "\n"
        )
        self.vault = self.tmp / "vault"
        (self.vault / "notes" / "learning").mkdir(parents=True)
        (self.vault / "notes" / "learning" / "mem-aaaaaaaaaaaa.md").write_text(VAULT_NOTE)

    def run_cmd(self, *argv: str, clearance: str | None = "restricted"):
        environment = {
            "PATH": os.environ["PATH"],
            "HOME": str(self.tmp),
            "VAULT_ROOT": str(self.repo),
            "CHRONO_VAULT_ROOT": str(self.vault),
            "MEMORY_NOTES_DIR": str(self.notes),
            "PYTHONDONTWRITEBYTECODE": "1",
        }
        if clearance is not None:
            environment["CHRONO_VAULT_CLEARANCE"] = clearance
        return subprocess.run(
            ["/bin/bash", str(COMMAND), *argv],
            capture_output=True, text=True, env=environment, cwd=self.tmp, timeout=60,
        )


class SearchTests(MemorySearchFixture):
    def test_finds_each_source_and_names_it(self) -> None:
        result = self.run_cmd("--json", "how do I water the ferns")
        self.assertEqual(result.returncode, 0, result.stderr)
        rows = json.loads(result.stdout)
        top = {row["source"]: row for row in rows}
        self.assertEqual(top["private"]["id"], "feedback_water_ferns_with_slow_pour_can.md")
        result = self.run_cmd("--json", "kettle whistle early flame")
        rows = json.loads(result.stdout)
        self.assertEqual(rows[0]["source"], "vault")
        self.assertEqual(rows[0]["id"], "mem-aaaaaaaaaaaa")

    def test_a_replaced_decision_is_marked_and_the_new_one_names_what_it_replaces(self) -> None:
        rows = json.loads(self.run_cmd("--json", "bakery stall").stdout)
        by_id = {row["id"]: row for row in rows}
        self.assertEqual(by_id["DEC-old"]["replaced_by"], "DEC-new")
        self.assertEqual(by_id["DEC-new"]["replaces"], ["DEC-old"])
        text = self.run_cmd("bakery stall").stdout
        self.assertIn("REPLACED by DEC-new", text)

    def test_a_decision_marked_later_is_listed_once(self) -> None:
        """Marking an older decision writes the newer one down again under the same id."""
        journal = self.repo / "_state" / "chrono" / "decisions.jsonl"
        with journal.open("a", encoding="utf-8") as lines:
            lines.write(decision("DEC-late", "Bakery stall sells rye on Fridays") + "\n")
            lines.write(decision("DEC-late", "Bakery stall sells rye on Fridays", ["DEC-new"]) + "\n")
        rows = json.loads(self.run_cmd("--json", "--source", "decisions", "bakery stall").stdout)
        ids = [row["id"] for row in rows]
        self.assertEqual(sorted(ids), sorted(set(ids)))
        by_id = {row["id"]: row for row in rows}
        self.assertEqual(by_id["DEC-late"]["replaces"], ["DEC-new"])
        self.assertEqual(by_id["DEC-new"]["replaced_by"], "DEC-late")

    def test_a_restricted_note_says_so_in_both_outputs(self) -> None:
        (self.vault / "notes" / "open.md").write_text(
            '---\nid: "mem-bbbbbbbbbbbb"\ntitle: "Kettle shelf"\nsensitivity: "internal"\n---\nThe kettle shelf.\n')
        rows = {row["id"]: row for row in json.loads(self.run_cmd("--json", "kettle").stdout)}
        self.assertIs(rows["mem-aaaaaaaaaaaa"]["restricted"], True)
        self.assertIs(rows["mem-bbbbbbbbbbbb"]["restricted"], False)
        heads = [line for line in self.run_cmd("kettle").stdout.splitlines() if "  [RESTRICTED]" in line]
        self.assertEqual(len(heads), 1, heads)
        self.assertIn("mem-aaaaaaaaaaaa", heads[0])

    def test_a_search_file_from_before_the_restricted_mark_is_built_again(self) -> None:
        self.run_cmd("kettle")
        path = self.repo / "_state" / "chrono" / "memory-search.db"
        digest = hashlib.sha256()  # the stamp as it was made before: the source files and nothing else
        for file in (*sorted(self.notes.glob("feedback_*.md")), *sorted((self.vault / "notes").rglob("*.md")),
                     self.repo / "_state" / "chrono" / "decisions.jsonl"):
            info = file.resolve().stat()
            digest.update(f"{file.parent.resolve() / file.name if file.suffix == '.jsonl' else file}:"
                          f"{info.st_mtime_ns}:{info.st_size}\n".encode())
        with sqlite3.connect(path) as connection:
            connection.execute("update t set extra = '{}' where source = 'vault'")
            connection.execute("update meta set v = ? where k = 'signature'", (digest.hexdigest(),))
        connection.close()
        self.assertIn("[RESTRICTED]", self.run_cmd("kettle").stdout)

    def test_text_output_shape(self) -> None:
        result = self.run_cmd("--source", "private", "slow-pour-can")
        lines = result.stdout.splitlines()
        self.assertEqual(lines[0], "== private: 1 shown of 1 matched ==")
        self.assertTrue(lines[1].startswith("1. feedback_water_ferns_with_slow_pour_can.md"))
        self.assertIn("[slow-pour-can]", result.stdout)
        self.assertEqual(result.returncode, 0)

    def test_no_match_says_so_and_exits_1(self) -> None:
        result = self.run_cmd("zzzzqqqq")
        self.assertEqual(result.returncode, 1)
        self.assertIn("no match", result.stdout)

    def test_limit_applies_per_source(self) -> None:
        rows = json.loads(self.run_cmd("--json", "--limit", "1", "bakery stall").stdout)
        self.assertEqual([row["source"] for row in rows].count("decisions"), 1)

    def test_refuses_without_restricted_clearance(self) -> None:
        result = self.run_cmd("oven", clearance=None)
        self.assertEqual(result.returncode, 2)
        self.assertIn("CHRONO_VAULT_CLEARANCE", result.stderr)

    def test_index_rebuilds_when_a_file_changes(self) -> None:
        self.assertEqual(self.run_cmd("kerosene").returncode, 1)
        (self.notes / "feedback_new.md").write_text("---\nname: n\ndescription: d\n---\nkerosene tank\n")
        self.assertEqual(self.run_cmd("kerosene").returncode, 0)

    def test_the_vault_source_includes_taste_tools_and_guides(self) -> None:
        texts = {
            "taste/owner.md": "Curtains are always marigold.",
            "tools/scanner.md": "The scanner needs a tangerine cable.",
            "guides/shipping.md": "Parcels leave by zeppelin.",
            "guides/drafts/garden.md": "Prune the wisteria twice.",
            "diary/monday.md": "A walrus came by.",
        }
        for name, text in texts.items():
            path = self.vault / "Chrono" / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text + "\n")
        for word, name in (("marigold", "taste/owner.md"), ("tangerine", "tools/scanner.md"),
                           ("zeppelin", "guides/shipping.md"), ("wisteria", "guides/drafts/garden.md")):
            with self.subTest(name):
                result = self.run_cmd("--json", word)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                rows = json.loads(result.stdout)
                self.assertEqual([(row["source"], row["path"]) for row in rows],
                                 [("vault", str(self.vault / "Chrono" / name))])
        # The other folders next to them are not notes for Chrono to search.
        self.assertEqual(self.run_cmd("walrus").returncode, 1)


class AwkwardFilesTests(MemorySearchFixture):
    def test_a_link_that_points_nowhere_does_not_stop_the_search(self) -> None:
        (self.notes / "feedback_gone.md").symlink_to(self.tmp / "nowhere.md")
        result = self.run_cmd("ferns")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("ferns", result.stdout.lower())

    def test_a_note_that_vanishes_while_reading_is_skipped(self) -> None:
        real = Path.read_text

        def read_text(path, *args, **kwargs):
            if path.name == "feedback_oven_door_sticks.md":
                raise FileNotFoundError(path)
            return real(path, *args, **kwargs)

        env = {"VAULT_ROOT": str(self.repo), "CHRONO_VAULT_ROOT": str(self.vault),
               "MEMORY_NOTES_DIR": str(self.notes)}
        with mock.patch.object(Path, "read_text", read_text):
            ids = [item[1] for item in memory_search.collect(env)]
        self.assertIn("feedback_water_ferns_with_slow_pour_can.md", ids)
        self.assertNotIn("feedback_oven_door_sticks.md", ids)

    def test_no_half_built_copy_stays_behind(self) -> None:
        folder = self.repo / "_state" / "chrono"
        killed = folder / "memory-search.db.tmp1"
        killed.write_text("from a search that was stopped")
        os.utime(killed, (0, 0))
        env = {"VAULT_ROOT": str(self.repo), "CHRONO_VAULT_ROOT": str(self.vault),
               "MEMORY_NOTES_DIR": str(self.notes)}
        with mock.patch.object(memory_search, "collect", side_effect=RuntimeError("stopped")):
            with self.assertRaises(RuntimeError):
                memory_search.build(folder / "memory-search.db", env)
        self.assertEqual([p.name for p in folder.glob("memory-search.db.tmp*")], [])


class SearchFileRightsTests(MemorySearchFixture):
    """The search file repeats private notes, so only its owner may read it."""

    def setUp(self) -> None:
        super().setUp()
        self.folder = self.repo / "_state" / "chrono"
        self.db = self.folder / "memory-search.db"
        # The widest umask, so nothing here is private by luck.
        self.addCleanup(os.umask, os.umask(0))

    def rights(self, path: Path) -> int:
        return stat.S_IMODE(path.stat().st_mode)

    def test_a_new_search_file_and_folder_are_owner_only(self) -> None:
        (self.folder / "decisions.jsonl").unlink()
        self.folder.rmdir()
        self.assertEqual(self.run_cmd("ferns").returncode, 0)
        self.assertEqual(self.rights(self.folder), 0o700)
        self.assertEqual(self.rights(self.db), 0o600)

    def test_an_existing_wider_file_and_folder_are_tightened_without_a_rebuild(self) -> None:
        self.assertEqual(self.run_cmd("ferns").returncode, 0)
        before = self.db.stat().st_ino
        self.folder.chmod(0o755)
        self.db.chmod(0o644)
        self.assertEqual(self.run_cmd("ferns").returncode, 0)
        self.assertEqual(self.db.stat().st_ino, before)
        self.assertEqual(self.rights(self.folder), 0o700)
        self.assertEqual(self.rights(self.db), 0o600)

    def test_the_file_is_owner_only_before_anything_is_written(self) -> None:
        seen = []
        real = sqlite3.connect

        def connect(path, *args, **kwargs):
            seen.append((self.rights(self.folder), self.rights(Path(path)), Path(path).stat().st_size))
            return real(path, *args, **kwargs)

        self.folder.chmod(0o755)
        env = {"VAULT_ROOT": str(self.repo), "CHRONO_VAULT_ROOT": str(self.vault),
               "MEMORY_NOTES_DIR": str(self.notes)}
        with mock.patch.object(memory_search.sqlite3, "connect", connect):
            memory_search.build(self.db, env)
        self.assertEqual(seen, [(0o700, 0o600, 0)])


class IndexCheckTests(MemorySearchFixture):
    def test_every_note_listed_passes(self) -> None:
        result = self.run_cmd("--check-index")
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertIn("index complete: 2 notes listed", result.stdout)

    def test_an_unlisted_note_and_a_dangling_link_are_reported(self) -> None:
        (self.notes / "feedback_orphan.md").write_text("---\nname: o\n---\nx\n")
        with open(self.notes / "index-older.md", "a") as handle:
            handle.write("- [Gone](feedback_missing.md) - gone\n")
        result = self.run_cmd("--check-index")
        self.assertEqual(result.returncode, 1)
        self.assertIn("unlisted: feedback_orphan.md", result.stdout)
        self.assertIn("dangling: feedback_missing.md", result.stdout)


if __name__ == "__main__":
    unittest.main()
