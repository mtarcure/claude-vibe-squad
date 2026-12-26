from pathlib import Path
import tempfile
import unittest

from scripts.python.tests.public_checkout import is_withheld

CHECKER_WITHHELD = is_withheld("bench/practice/prompt_names.py")
if not CHECKER_WITHHELD:
    from bench.practice.prompt_names import missing_names


@unittest.skipIf(CHECKER_WITHHELD, "the public export omits the practice prompt checker")
class PromptNames(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.prompt = self.root / "chrono/CLAUDE.md"
        self.prompt.parent.mkdir()

    def test_commands_and_paths(self):
        self.prompt.write_text("Read `../bin/allowance`, `bash ../bin/allowance --help`. "
                               "Also `taste/<field>.md` and `board/<task>`.")
        self.assertEqual(missing_names(self.prompt, self.root), ["../bin/allowance"])
        (self.root / "bin").mkdir()
        (self.root / "bin/allowance").touch()
        self.assertEqual(missing_names(self.prompt, self.root), [])

    def test_relative_root_and_missing_script_arguments(self):
        (self.root / "guides").mkdir()
        (self.root / "guides/code.md").touch()
        self.prompt.write_text("`guides/code.md` `guides/*.md` `python3 scripts/gone.py --check` "
                               "`bash ../bin/no-longer-here` `./absent.sh` `complete`")
        self.assertCountEqual(missing_names(self.prompt, self.root),
                              ["scripts/gone.py", "../bin/no-longer-here", "./absent.sh"])

    def test_bare_repository_commands_and_quoted_placeholder(self):
        self.prompt.write_text("`missing-command --list` `python3 scripts/absent.py` "
                               "`<source task/artifact, only if relevant>` `bash ../bin/check`")
        self.assertEqual(missing_names(self.prompt, self.root),
                         ["missing-command", "scripts/absent.py", "../bin/check"])
