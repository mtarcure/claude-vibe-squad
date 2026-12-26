from __future__ import annotations

import contextlib
import importlib.util
import io
from pathlib import Path
import tempfile
import unittest
from unittest import mock


ROOT = Path(__file__).resolve().parents[3]
MODULE_PATH = ROOT / "scripts/python/gen_crew_cards.py"
SPEC = importlib.util.spec_from_file_location("gen_crew_cards", MODULE_PATH)
module = importlib.util.module_from_spec(SPEC)
assert SPEC.loader is not None
SPEC.loader.exec_module(module)


class CrewCardFreshnessTests(unittest.TestCase):
    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.cards = self.root / "tools/export/public-cards"
        self.cards.mkdir(parents=True)
        style = module.card_directory(ROOT) / "STYLE.md"
        (self.cards / "STYLE.md").write_bytes(style.read_bytes())
        self.assertTrue(module.update(self.cards, check=False))

    def test_public_set_matches_generator_and_fits_the_dashboard(self) -> None:
        cards = module.card_directory(ROOT)
        self.assertTrue(module.update(cards, check=True))
        self.assertTrue((cards / "STYLE.md").is_file())
        self.assertEqual({p.name for p in cards.glob("*.card")}, {
            "claude.card", "codex.card", "gemini.card", "grok.card", "chrono.card",
        })
        for path in cards.glob("*.card"):
            with self.subTest(card=path.name):
                text = path.read_text(encoding="ascii")
                header, frames = text.split("---idle---\n")
                self.assertTrue(header.startswith(f"name: {path.stem.title()}\nshort: {path.stem.title()}\n"))
                idle, active = frames.split("---active---\n")
                self.assertNotEqual(idle, active)
                for frame in (idle, active):
                    rows = frame.splitlines()
                    self.assertEqual(len(rows), 6)
                    self.assertEqual({len(row) for row in rows}, {13})
                    self.assertEqual((rows[0], rows[-1]), (".-----------.", "'-----------'"))
                    self.assertTrue(all(row.startswith("|") and row.endswith("|") for row in rows[1:-1]))

    def test_check_fails_without_touching_stale_missing_or_unexpected_cards(self) -> None:
        for failure in ("stale", "missing", "unexpected"):
            with self.subTest(failure=failure), contextlib.redirect_stderr(io.StringIO()) as stderr:
                path = self.cards / "claude.card"
                if failure == "stale":
                    path.write_text("stale body\n")
                elif failure == "missing":
                    path.unlink()
                else:
                    (self.cards / "extra.card").write_text("extra\n")
                before = {p: p.read_bytes() for p in self.cards.iterdir()}
                self.assertFalse(module.update(self.cards, check=True))
                self.assertIn(failure, stderr.getvalue())
                self.assertEqual(before, {p: p.read_bytes() for p in self.cards.iterdir()})
                if failure != "unexpected":
                    self.assertTrue(module.update(self.cards, check=False))
                    self.assertEqual(path.read_text(), module.render("claude"))

    def test_both_checkouts_select_the_generated_set(self) -> None:
        installed = self.root / "shared/cards"
        installed.mkdir(parents=True)
        (installed / "claude.card").write_text("hand drawn")
        (installed / "STYLE.md").write_text("custom cards")
        self.assertEqual(module.card_directory(self.root), self.cards)
        public = self.root / "export"
        public_cards = public / "shared/cards"
        public_cards.parent.mkdir(parents=True)
        self.cards.rename(public_cards)
        self.assertEqual(module.card_directory(public), public_cards)
        with mock.patch.object(module, "write_card", side_effect=AssertionError("unexpected write")):
            self.assertTrue(module.update(public_cards, check=True))
            # The source set vanished. Rebuilding must leave the custom drawings alone.
            with contextlib.redirect_stderr(io.StringIO()):
                self.assertFalse(module.update(module.card_directory(self.root), check=False))
        self.assertEqual((installed / "claude.card").read_text(), "hand drawn")


if __name__ == "__main__":
    unittest.main()
