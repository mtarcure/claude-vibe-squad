"""Distinguish deliberately withheld test inputs from broken checkouts."""

from pathlib import Path
import subprocess

from scripts.python.validate_capabilities import registry_publication_state
from tools.export.path_policy import load_policy


ROOT = Path(__file__).resolve().parents[3]


def is_withheld(relative: str | Path) -> bool:
    """Only skip a missing, explicitly private file in a public checkout."""
    path = ROOT / relative
    if path.exists() or path.is_symlink():
        return False
    name = path.relative_to(ROOT).as_posix()
    policy = load_policy(ROOT / "tools/export/policy/path-policy.json")
    if policy.classify(name) != "private" or registry_publication_state(ROOT) != "not-published":
        return False
    if not (ROOT / ".git").exists():
        return True  # Extracted public archive.

    # A tracked file must still be tested, including after a staged deletion.
    if subprocess.check_output(["git", "ls-files", "--", name], cwd=ROOT):
        return False
    head = subprocess.run(["git", "rev-parse", "--verify", "--quiet", "HEAD"],
                          cwd=ROOT, stdout=subprocess.DEVNULL)
    if head.returncode == 1:
        return True  # Unborn branch, only the index exists.
    head.check_returncode()
    return not subprocess.check_output(["git", "ls-tree", "--name-only", "HEAD", "--", name], cwd=ROOT)
