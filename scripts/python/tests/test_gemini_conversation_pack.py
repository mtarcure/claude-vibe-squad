"""Offline rehearsal of the unscheduled Gemini archive."""
import io
import os
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from state_archive import _pack_month, pack_gemini_conversations

NOW = 2_000_000_000
OLD = NOW - 15 * 86400


def pair(root, name):
    db = root / "conversations" / (name + ".db")
    result = root / "brain" / name / "note.md"
    for path in (db, result):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(path.name)
        os.utime(path, (OLD, OLD))
    os.utime(result.parent, (OLD, OLD))
    return db, result


class GeminiConversationPackTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def test_only_inactive_old_pairs_are_packed(self):
        tmp_path = self.root
        db, result = pair(tmp_path, "old")
        kept = [pair(tmp_path, name) for name in ("recent", "live", "busy", "writing")]
        os.utime(kept[0][1], (NOW, NOW))
        (tmp_path / "conversations/writing.db-wal").touch()
        with patch("disk_hygiene.process_idle", side_effect=lambda p: "busy" not in p.name):
            kwargs = dict(running_ids=lambda: {"live"}, now=NOW)
            self.assertEqual(pack_gemini_conversations(tmp_path, **kwargs), 1)
            self.assertTrue(db.exists() and result.exists() and not list(tmp_path.glob("*.zst")))
            self.assertEqual(pack_gemini_conversations(tmp_path, apply=True, **kwargs), 1)
        self.assertTrue(not db.exists() and not result.parent.exists())
        self.assertTrue(all(p.exists() for paths in kept for p in paths))
        pack, = tmp_path.glob("*.tar.zst")
        self.assertEqual(pack.stat().st_mode & 0o777, 0o600)
        data = subprocess.check_output(["zstd", "-qdc", str(pack)])
        with tarfile.open(fileobj=io.BytesIO(data)) as archive:
            self.assertEqual({m.name: archive.extractfile(m).read() for m in archive}, {
                "brain/old/note.md": b"note.md", "conversations/old.db": b"old.db"})


    def test_activity_during_packing_keeps_originals(self):
        tmp_path = self.root
        db, result = pair(tmp_path, "resumed")
        active = iter([set(), {"resumed"}])
        with patch("disk_hygiene.process_idle", return_value=True):
            with self.assertRaisesRegex(ValueError, "became active"):
                pack_gemini_conversations(tmp_path, True, running_ids=lambda: next(active), now=NOW)
        self.assertTrue(db.exists() and result.exists())
        self.assertEqual(list(tmp_path.glob("*.zst")), [])

    def test_one_awkward_conversation_does_not_stop_the_rest(self):
        first = pair(self.root, "a-wallet")
        wallet = first[1].parent / "wallet.key"
        wallet.write_text("not a real key")
        os.utime(wallet, (OLD, OLD))
        os.utime(first[1].parent, (OLD, OLD))
        late = pair(self.root, "b-late")
        good = pair(self.root, "c-good")

        def publish_then_write(*args, **kwargs):
            _pack_month(*args, **kwargs)
            if args[2] == "b-late":
                (late[1].parent / "arrived-late.md").write_text("new")

        with patch("disk_hygiene.process_idle", return_value=True), \
                patch("state_archive._pack_month", side_effect=publish_then_write):
            pack_gemini_conversations(self.root, True, running_ids=lambda: set(), now=NOW)
        self.assertTrue(wallet.exists() and first[0].exists(), "a wallet keeps its conversation")
        self.assertTrue((late[1].parent / "arrived-late.md").exists(), "a late file stays")
        self.assertFalse(good[0].exists(), "the conversation after them is still packed")


if __name__ == "__main__":
    unittest.main()
