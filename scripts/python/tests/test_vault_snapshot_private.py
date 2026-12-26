"""The nightly snapshot must also carry Chrono's private notes, decisions and
open-work list, and must leave out the search index and the audit files.

These drive the REAL bin/vault-snapshot.sh against a fixture vault. Nothing of
the live squad is read: the vault, the private-notes folder, the state folder
and the destination are all fixture paths passed through the script's own
environment overrides.
"""

from __future__ import annotations

import os
from concurrent.futures import ThreadPoolExecutor
import subprocess
import tarfile
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[3]
SCRIPT = ROOT / "bin" / "vault-snapshot.sh"


class Fixture:
    def __init__(self, tmp: Path) -> None:
        self.vault = tmp / "Obsidian-Chrono"
        self.notes_dir = tmp / "private-notes"
        self.state = tmp / "state-chrono"
        self.dest = tmp / "snapshots"
        (self.vault / "notes" / "learning").mkdir(parents=True)
        (self.vault / "notes" / "learning" / "a.md").write_text("note a\n")
        (self.vault / "Chrono" / "reading-index").mkdir(parents=True)
        (self.vault / "Chrono" / "reading-index" / "keep.md").write_text("keep\n")
        (self.vault / ".chrono-vault").write_text("{}\n")
        (self.vault / "index").mkdir()
        (self.vault / "index" / "kg.db").write_text("search index\n")
        (self.vault / "audit" / "recall").mkdir(parents=True)
        (self.vault / "audit" / "recall" / "x.json").write_text("{}\n")
        (self.notes_dir / "_retired").mkdir(parents=True)
        (self.notes_dir / "MEMORY.md").write_text("- index\n")
        (self.notes_dir / "feedback_x.md").write_text("rule x\n")
        (self.notes_dir / "_retired" / "old.md").write_text("old\n")
        self.state.mkdir()
        (self.state / "decisions.jsonl").write_text('{"d": 1}\n{"d": 2}\n')
        (self.state / "OPEN-WORK.md").write_text("# open work\n")
        (self.state / "resume.md").write_text("not backed up\n")
        (self.state / "awaiting-operator.md").write_text("one question\n")
        (self.state / "wallets.md").write_text("addresses\n")
        (self.state / "thread-charters" / "active").mkdir(parents=True)
        (self.state / "thread-charters" / "active" / "release.md").write_text("the thread\n")

    def run(self, *args: str, **override: str) -> subprocess.CompletedProcess:
        env = {
            "PATH": "/usr/bin:/bin:/usr/sbin:/sbin",
            "HOME": str(self.dest.parent),
            "CHRONO_VAULT_ROOT": str(self.vault),
            "CHRONO_PRIVATE_NOTES_DIR": str(self.notes_dir),
            "CHRONO_STATE_DIR": str(self.state),
            "VAULT_SNAPSHOT_DEST": str(self.dest),
        }
        env.update(override)
        return subprocess.run(
            ["/bin/bash", str(SCRIPT), *args],
            capture_output=True, text=True, env=env, timeout=60,
        )

    def archive(self) -> Path:
        found = sorted(self.dest.glob("chrono-vault-*.tar.gz"))
        assert len(found) == 1, found  # ONE archive: retention keeps 3 files
        return found[0]


def names(archive: Path) -> set[str]:
    with tarfile.open(archive) as handle:
        return {m.name for m in handle.getmembers() if m.isfile()}


class VaultSnapshotPrivateTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = TemporaryDirectory(prefix="vault-snap-")
        self.addCleanup(self._tmp.cleanup)
        self.fx = Fixture(Path(self._tmp.name))

    def test_private_notes_decisions_and_open_work_are_in_the_archive(self) -> None:
        result = self.fx.run()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        got = names(self.fx.archive())
        for want in (
            "chrono-private/memory/MEMORY.md",
            "chrono-private/memory/feedback_x.md",
            "chrono-private/memory/_retired/old.md",
            "chrono-private/decisions.jsonl",
            "chrono-private/OPEN-WORK.md",
            "chrono-private/awaiting-operator.md",
            "chrono-private/wallets.md",
            "chrono-private/thread-charters/active/release.md",
            "Obsidian-Chrono/notes/learning/a.md",
            "Obsidian-Chrono/Chrono/reading-index/keep.md",
        ):
            self.assertIn(want, got)
        self.assertNotIn("chrono-private/resume.md", got)

    def test_search_index_and_audit_files_are_left_out(self) -> None:
        self.assertEqual(self.fx.run().returncode, 0)
        got = names(self.fx.archive())
        self.assertFalse([n for n in got if n.startswith("Obsidian-Chrono/index")], got)
        self.assertFalse([n for n in got if n.startswith("Obsidian-Chrono/audit")], got)
        # an unrelated folder that merely contains the word "index" stays
        self.assertIn("Obsidian-Chrono/Chrono/reading-index/keep.md", got)

    def test_restore_gives_back_the_same_bytes(self) -> None:
        self.assertEqual(self.fx.run().returncode, 0)
        out = Path(self._tmp.name) / "restored"
        out.mkdir()
        with tarfile.open(self.fx.archive()) as handle:
            handle.extractall(out, filter="data")
        pairs = {
            out / "chrono-private/decisions.jsonl": self.fx.state / "decisions.jsonl",
            out / "chrono-private/OPEN-WORK.md": self.fx.state / "OPEN-WORK.md",
            out / "chrono-private/memory/feedback_x.md": self.fx.notes_dir / "feedback_x.md",
            out / "chrono-private/memory/_retired/old.md": self.fx.notes_dir / "_retired/old.md",
            out / "Obsidian-Chrono/notes/learning/a.md": self.fx.vault / "notes/learning/a.md",
        }
        for restored, original in pairs.items():
            self.assertEqual(restored.read_bytes(), original.read_bytes(), restored)

    def test_verify_mode_still_accepts_the_new_archive(self) -> None:
        self.assertEqual(self.fx.run().returncode, 0)
        result = self.fx.run("--verify", str(self.fx.archive()))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_a_missing_private_part_is_said_out_loud_but_does_not_block_the_vault(self) -> None:
        (self.fx.state / "decisions.jsonl").unlink()
        result = self.fx.run()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("WARNING", result.stdout + result.stderr)
        self.assertIn("decisions.jsonl", result.stdout + result.stderr)
        got = names(self.fx.archive())
        self.assertNotIn("chrono-private/decisions.jsonl", got)
        self.assertIn("chrono-private/OPEN-WORK.md", got)

    def test_a_squad_without_wallets_or_open_questions_gets_no_warning(self) -> None:
        for name in ("awaiting-operator.md", "wallets.md"):
            (self.fx.state / name).unlink()
        result = self.fx.run()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertNotIn("WARNING", result.stdout + result.stderr)

    def test_a_link_among_the_notes_does_not_fail_the_backup(self) -> None:
        (self.fx.notes_dir / "link.md").symlink_to("feedback_x.md")
        (self.fx.notes_dir / "broken.md").symlink_to("gone.md")
        result = self.fx.run()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("chrono-private/memory/feedback_x.md", names(self.fx.archive()))

    def test_backups_started_in_the_same_second_both_succeed(self) -> None:
        with ThreadPoolExecutor(3) as pool:
            results = list(pool.map(lambda _: self.fx.run(), range(3)))
        for result in results:
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(len(list(self.fx.dest.glob("chrono-vault-*.tar.gz"))), 3)

    def test_the_copy_is_private_to_the_owner(self) -> None:
        self.assertEqual(self.fx.run().returncode, 0)
        mode = self.fx.archive().stat().st_mode & 0o777
        self.assertEqual(mode, 0o600)


if __name__ == "__main__":
    unittest.main()
