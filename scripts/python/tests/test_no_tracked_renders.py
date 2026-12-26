from __future__ import annotations

from dataclasses import replace
from pathlib import Path
import runpy
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[3]
# One home for the render ceiling: the commit-time gate in scripts/hooks/pre-commit.
_HOOK = runpy.run_path(str(ROOT / 'scripts/hooks/pre-commit'))
RENDER_EXTENSIONS = set(_HOOK['RENDER_EXTENSIONS'])
MAX_RENDER_BYTES = _HOOK['MAX_RENDER_BYTES']


def oversized_tracked_renders(root):
    listing = subprocess.run(['git', '-C', str(root), 'ls-files', '-s', '-z'],
                             check=True, capture_output=True).stdout
    entries = [entry.split(b'\t', 1) for entry in listing.split(b'\0') if entry]
    candidates = [(metadata.split()[1], path.decode('utf-8', 'surrogateescape'))
                  for metadata, path in entries
                  if Path(path.decode('utf-8', 'surrogateescape')).suffix.lower() in RENDER_EXTENSIONS]
    if not candidates:
        return []
    sizes = subprocess.run(['git', '-C', str(root), 'cat-file', '--batch-check=%(objectsize)'],
                           input=b''.join(oid + b'\n' for oid, _ in candidates),
                           check=True, capture_output=True).stdout.splitlines()
    assert len(sizes) == len(candidates), 'git did not inspect every tracked render'
    return [(path, int(size)) for (_, path), size in zip(candidates, sizes)
            if int(size) > MAX_RENDER_BYTES]


def test_no_tracked_renders_over_five_mb():
    violations = oversized_tracked_renders(ROOT)
    assert not violations, ('Tracked renders over 5 MB must leave git; run the approved purge plan. '
                            + repr(violations))


def test_size_guard_reads_index_and_handles_spaces_and_case(tmp_path):
    subprocess.run(['git', 'init', '-q', str(tmp_path)], check=True)
    for name, size in [('large final.PNG', 5_000_001), ('boundary.jpg', 5_000_000),
                       ('sound.WAV', 5_000_001), ('large.txt', 5_000_001)]:
        (tmp_path / name).write_bytes(b'x' * size)
    subprocess.run(['git', '-C', str(tmp_path), 'add', '.'], check=True)
    # Worktree truncation cannot hide a large staged blob.
    (tmp_path / 'large final.PNG').write_bytes(b'small')
    assert oversized_tracked_renders(tmp_path) == [('large final.PNG', 5_000_001), ('sound.WAV', 5_000_001)]


def test_gitignore_blocks_video_and_audio_but_allows_small_images():
    for suffix in ['mp4', 'mov', 'wav', 'mp3', 'm4a']:
        result = subprocess.run(['git', '-C', str(ROOT), 'check-ignore', '--no-index', '--stdin'],
                                input=f'media/site-audit/new.{suffix}\n'.encode(), capture_output=True)
        assert result.returncode == 0, suffix
    result = subprocess.run(['git', '-C', str(ROOT), 'check-ignore', '--no-index', '--stdin'],
                            input=b'assets/small-icon.png\n', capture_output=True)
    assert result.returncode == 1


def test_export_denies_renders_even_under_public_namespaces():
    sys.path.insert(0, str(ROOT / 'tools/export'))
    from path_policy import load_policy, _glob_regex
    policy = load_policy(ROOT / 'tools/export/policy/path-policy.json')
    for suffix in ['mp4', 'mov', 'wav', 'mp3', 'm4a']:
        assert policy.classify(f'assets/new/render.{suffix}') == 'private'
    assert policy.classify('media/site-audit/screenshot.png') == 'private'
    # The render deny still wins if media later receives a public permit.
    broadened = replace(policy, public=(*policy.public, 'media/**'),
                        _public_regexes=(*policy._public_regexes, _glob_regex('media/**')))
    assert broadened.classify('media/site-audit/render.mp4') == 'private'
    assert policy.classify('assets/small-icon.png') == 'public'
