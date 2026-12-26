#!/usr/bin/env python3
"""Hermetic gates for the host memory tripwire: no real signals, no real lsof."""

from __future__ import annotations

import json
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

PYTHON_DIR = Path(__file__).resolve().parents[1]
if str(PYTHON_DIR) not in sys.path:
    sys.path.insert(0, str(PYTHON_DIR))

import memory_tripwire as mt  # noqa: E402

GIB = 1024**3
MIB = 1024**2
ROOT = Path('/repo')
WT = '/repo/_state/board-worktrees/d-1'
UID = 501
CFG = mt.TripwireConfig()


def smp(swap_gib=1.0, free=80.0):
    return {'swap_used_bytes': int(swap_gib * GIB), 'free_pct': free,
            'compressor_bytes': 0, 'errors': {}}


def run(seq, cfg=CFG):
    """Feed samples through decide() the way run_once does; return levels."""
    history, levels = [], []
    for swap, free in seq:
        s = smp(swap, free)
        level = mt.decide(s, history, cfg)
        history.append({'raw': mt.raw_level(s, cfg), 'level': level})
        levels.append(level)
    return levels


class DecideTests(unittest.TestCase):
    def test_calm_is_ok(self):
        self.assertEqual(run([(1, 80)]), ['ok'])

    def test_warn_is_immediate_on_swap_or_free(self):
        self.assertEqual(run([(6, 80)]), ['warn'])
        self.assertEqual(run([(1, 9.9)]), ['warn'])
        self.assertEqual(run([(5.9, 10)]), ['ok'])

    def test_below_an_emergency_nothing_is_done(self):
        self.assertEqual(run([(12, 80), (12, 80), (19.9, 80)]), ['warn'] * 3)
        self.assertEqual(run([(1, 4.9), (1, 4.9)]), ['warn', 'warn'])

    def test_the_real_spells_that_froze_jobs(self):
        """2026-12-24: two jobs sat frozen for 18 minutes at 43 percent free memory."""
        self.assertNotIn('emergency', run([(12.4, 43), (12.4, 43), (11.6, 43), (12.1, 49), (11.9, 63)]))
        self.assertNotIn('emergency', run([(14.4, 70), (14.4, 70), (1.9, 77)]))
        self.assertEqual(run([(18.7, 16), (21.7, 13), (21.7, 13)])[-1], 'emergency')

    def test_emergency_needs_two_consecutive(self):
        self.assertEqual(run([(20, 80), (20, 80)]), ['warn', 'emergency'])
        self.assertEqual(run([(20, 80)])[0], 'warn')
        self.assertEqual(run([(1, 2.9), (1, 2.9)])[1], 'emergency')

    def test_one_emergency_sample_alone_does_nothing(self):
        self.assertEqual(run([(20, 80), (12, 80)])[1], 'warn')

    def test_recovery_needs_three_calm_samples(self):
        levels = run([(13, 80), (13, 80), (1, 80), (1, 80), (1, 80)])
        self.assertEqual(levels, ['warn', 'warn', 'warn', 'warn', 'ok'])

    def test_calm_streak_resets_on_relapse(self):
        levels = run([(7, 80), (1, 80), (1, 80), (7, 80), (1, 80), (1, 80), (1, 80)])
        self.assertEqual(levels[-1], 'ok')
        self.assertEqual(levels[:6].count('ok'), 0)

    def test_missing_metrics_count_as_calm(self):
        s = {'swap_used_bytes': None, 'free_pct': None, 'compressor_bytes': None, 'errors': {}}
        self.assertEqual(mt.decide(s, [], CFG), 'ok')

    def test_config_validation(self):
        with self.assertRaises(ValueError):
            mt.TripwireConfig(recovery_samples=0)
        with self.assertRaises(ValueError):
            mt.TripwireConfig(warn_free_pct=float('nan'))


class ParseTests(unittest.TestCase):
    def test_swapusage(self):
        out = 'vm.swapusage: total = 6144.00M  used = 3584.00M  free = 2560.00M  (encrypted)'
        self.assertEqual(mt.parse_swapusage(out), 3584 * MIB)

    def test_top(self):
        out = 'PID    MEM    COMMAND\n10  1G  python\n11  30M+  x y\n12  5063M-  node\n'
        self.assertEqual(mt.parse_top(out), {10: GIB, 11: 30 * MIB, 12: 5063 * MIB})

    def test_ps(self):
        rows = mt.parse_ps('   10     1   501  2048 /opt/some dir/node\nPID PPID\n')
        self.assertEqual(rows, {10: mt.Proc(10, 1, 501, '/opt/some dir/node', 2 * MIB)})


def P(pid, ppid, comm, mib=500, uid=UID):
    return mt.Proc(pid, ppid, uid, comm, mib * MIB)


class SelectTests(unittest.TestCase):
    def select(self, procs, cwds, **kw):
        table = {p.pid: p for p in procs}
        probed = []

        def cwd_of(pid):
            probed.append(pid)
            return cwds.get(pid)
        args = {p.pid: p.comm for p in procs} | kw.get('args', {})
        trees = mt.select_targets(table, cwd_of, ROOT, UID, CFG, self_pid=kw.get('self_pid', 1),
                                  args_of=lambda pids: args)
        return trees, probed

    def test_tree_grouped_under_topmost_worker_ancestor(self):
        procs = [P(10, 1, '/usr/bin/claude', 50), P(20, 10, '/bin/zsh', 5),
                 P(30, 20, '/usr/bin/python3', 1500), P(31, 30, '/usr/bin/python3', 1400),
                 P(32, 30, '/opt/ffmpeg', 100)]
        cwds = {20: WT, 30: WT, 31: WT, 32: WT, 10: WT}
        trees, _ = self.select(procs, cwds)
        self.assertEqual(len(trees), 1)
        self.assertEqual(trees[0]['root'], 20)
        self.assertEqual(trees[0]['pids'], [20, 30, 31, 32])
        self.assertNotIn(10, trees[0]['pids'])

    def test_orders_by_total_footprint_desc(self):
        procs = [P(30, 1, 'python3', 600), P(40, 1, 'python3', 2000)]
        trees, _ = self.select(procs, {30: WT, 40: '/private/tmp/vs/x'})
        self.assertEqual([t['root'] for t in trees], [40, 30])

    def test_never_selects_protected_or_foreign(self):
        procs = [P(2, 1, '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome', 3000),
                 P(3, 1, '/Applications/Google Chrome Helper', 3000),
                 P(4, 1, '/usr/bin/codex', 3000), P(5, 1, '/usr/bin/gemini', 3000),
                 P(6, 1, '/opt/agy', 3000), P(7, 1, '/usr/bin/tmux', 3000),
                 P(8, 1, '/System/Applications/Utilities/Terminal.app/Contents/MacOS/Terminal', 3000),
                 P(9, 4, '/opt/homebrew/bin/node', 3000), P(10, 1, '/x/bin/grok', 3000),
                 P(13, 1, '/x/downloads/grok-1.0.104-macos-aarch64', 3000),
                 P(14, 1, '/x/.local/share/claude/versions/2.1.358', 3000),
                 P(15, 4, '/x/bin/codex-code-mode-host', 3000),
                 P(16, 1, 'node', 3000), P(17, 16, '/x/bin/codex', 100),  # what starts Codex
                 P(11, 1, 'python3', 3000, uid=0),
                 P(12, 1, 'python3', 3000, uid=999)]
        trees, _ = self.select(procs, {p.pid: WT for p in procs},
                               args={9: 'node /x/bin/playwright-mcp'})
        self.assertEqual(trees, [])

    def test_a_heavy_run_in_a_copy_anywhere_is_found_below_its_model_program(self):
        """2026-12-24: the heavy runs lay in /private/tmp/<project>-*, and the guard saw none of them."""
        copy = '/private/tmp/kit-064-suite'
        procs = [P(10, 1, '/x/bin/codex'), P(20, 10, '/bin/zsh', 5), P(21, 20, 'node', 80),
                 P(22, 21, 'sh', 3), P(23, 22, 'node', 5000),
                 # A shell gives its place to its only command: this one hangs right below the model.
                 P(30, 10, 'node', 900), P(40, 10, 'node', 800)]
        trees, _ = self.select(procs, {10: WT + '/model-lanes/gemini', 20: copy, 23: copy, 30: copy},
                               args={20: 'zsh -lc cd packages/mcp && pnpm typecheck',
                                     21: 'pnpm typecheck', 23: f'node {copy}/packages/mcp/node_modules/.bin/tsc',
                                     30: 'node scripts/test.js',
                                     40: f'node {copy}/packages/mcp/node_modules/.bin/tsc'})
        self.assertEqual([t['pids'] for t in trees], [[20, 21, 22, 23], [30], [40]])
        self.assertEqual((trees[0]['folder'], trees[0]['heaviest']), (WT + '/model-lanes/gemini', 23))

    def test_a_run_below_chronos_own_session_is_left_alone(self):
        procs = [P(10, 1, '/x/bin/claude'), P(20, 10, '/bin/zsh', 5), P(21, 20, 'node', 5000)]
        trees, _ = self.select(procs, {10: '/repo/chrono', 20: '/private/tmp/x', 21: '/private/tmp/x'})
        self.assertEqual(trees, [])

    def test_tool_servers_are_left_alone_however_they_were_started(self):
        servers = ('npm exec @playwright/mcp@latest --cdp-endpoint http://127.0.0.1:9222',
                   'npm exec chrome-devtools-mcp@1.11.0', 'node /x/bin/kit mcp',
                   'node /x/node_modules/@playwright/mcp/cli.js',
                   'npm exec @modelcontextprotocol/server-sequential-thinking',
                   '/repo/.venv/bin/python /repo/plugins/chrono-vault/mcp_server.py --namespace kg',
                   '/x/bin/python /x/bin/elevenlabs-mcp', 'node typescript-language-server --stdio',
                   'npx -y files-mcp@latest /x/tests/data')
        for line in servers:
            for shell in ('', '/bin/sh'):
                with self.subTest(line=line, shell=shell):
                    procs = [P(10, 1, '/x/bin/codex'), P(20, 10, shell or 'node', 600),
                             P(21, 20, 'node', 600), P(22, 21, 'node', 5000)]
                    trees, _ = self.select(procs, {p.pid: WT for p in procs},
                                           args={21 if shell else 20: line, 22: 'node cli.js'})
                    self.assertFalse({21, 22} & {n for t in trees for n in t['pids']}, trees)

    def test_a_test_run_is_no_tool_server_because_a_test_file_is_named_after_one(self):
        for line in ('python3 -m pytest scripts/python/tests/test_mcp_server.py',
                     'node node_modules/vitest/vitest.mjs run test/mcp-efficiency.test.ts',
                     'pnpm vitest run src/mcp.spec.ts'):
            with self.subTest(line):
                procs = [P(10, 1, '/x/bin/codex'), P(20, 10, '/bin/zsh', 5), P(21, 20, 'node', 5000)]
                trees, _ = self.select(procs, {p.pid: WT for p in procs}, args={21: line})
                self.assertEqual([t['pids'] for t in trees], [[20, 21]])

    def test_a_program_that_cannot_be_named_is_left_alone(self):
        procs = [P(10, 1, '/x/bin/codex'), P(20, 10, 'node', 5000)]
        self.assertEqual(self.select(procs, {10: WT, 20: WT}, args={20: ''})[0], [])

    def test_node_not_under_lane_cli_is_selectable(self):
        procs = [P(50, 1, '/opt/homebrew/bin/node', 900)]
        trees, _ = self.select(procs, {50: WT})
        self.assertEqual(trees[0]['pids'], [50])

    def test_excluded_child_subtree_is_skipped(self):
        procs = [P(20, 1, '/bin/zsh', 300), P(21, 20, '/usr/bin/claude', 400),
                 P(22, 21, 'python3', 400), P(23, 20, 'python3', 400)]
        trees, _ = self.select(procs, {20: WT, 21: WT, 22: WT, 23: WT})
        self.assertEqual(trees[0]['pids'], [20, 23])

    def test_cwd_outside_worktrees_ignored_and_small_not_probed(self):
        procs = [P(60, 1, 'python3', 900), P(61, 1, 'python3', 100)]
        # HOME can itself be under the board's /private/tmp/vs/ scratch root.
        trees, probed = self.select(procs, {60: '/elsewhere/other', 61: WT})
        self.assertEqual(trees, [])
        self.assertNotIn(61, probed)

    def test_own_pid_excluded(self):
        procs = [P(70, 1, 'python3', 900)]
        trees, _ = self.select(procs, {70: WT}, self_pid=70)
        self.assertEqual(trees, [])

    def test_prefix_is_not_a_substring_match(self):
        procs = [P(80, 1, 'python3', 900)]
        trees, _ = self.select(procs, {80: '/repo/_state/board-worktrees-evil/x'})
        self.assertEqual(trees, [])


class ActTests(unittest.TestCase):
    TREE = {'root': 20, 'pids': [20, 30], 'footprint': 2 * GIB, 'heaviest': 30,
            'folder': '/repo/_state/board-worktrees/d-ab12cd34ef56/app'}

    def test_nothing_is_ever_frozen(self):
        """Nothing woke a frozen program, and a frozen one does not even notice being ended."""
        self.assertNotIn('SIGSTOP', Path(mt.__file__).read_text())

    def test_it_is_written_down_before_any_signal(self):
        """2026-12-24: the program list hung after the first signal, and nothing said what had been ended."""
        order = []

        def kill(p, sig):
            order.append((p, sig))
            return True

        def slow(pids):
            if any(isinstance(step, tuple) for step in order):
                raise subprocess.TimeoutExpired('ps', 50)
            return {20: 'T1', 30: 'T2'}
        mt.act(self.TREE, order.append, kill=kill, sleep=lambda s: None, starts_of=slow,
               args_of=lambda pids: {20: 'zsh -c source snapshot', 30: 'python render.py'})
        self.assertEqual(order, ['python render.py (2.0 GB)', (20, signal.SIGTERM), (30, signal.SIGTERM),
                                 (20, signal.SIGKILL), (30, signal.SIGKILL)])  # one that is deaf still goes

    def test_only_the_same_program_gets_the_second_signal(self):
        sent, starts = [], iter([{20: 'T1', 30: 'T2'}, {20: 'T1', 30: 'T9'}])
        mt.act(self.TREE, lambda step: None, kill=lambda p, sig: sent.append((p, sig)) or True,
               sleep=lambda s: None, args_of=lambda pids: {}, starts_of=lambda pids: next(starts))
        self.assertEqual(sent, [(20, signal.SIGTERM), (30, signal.SIGTERM), (20, signal.SIGKILL)])

    def test_a_step_in_the_scratch_folder_is_named_by_its_job_too(self):
        with tempfile.TemporaryDirectory() as tmp:
            board = Path(tmp) / '_state/board-dispatch'
            board.mkdir(parents=True)
            (board / 'TASK-2026-12-24-0900-abc.d-aaaa1111.dispatch.json').write_text('{}')
            # Keep the two sample paths independent of TMPDIR and its own job ID.
            for folder in ('/repo/_state/board-worktrees/d-aaaa1111/src', '/private/tmp/vs/d-aaaa1111/render'):
                self.assertEqual(mt.job_of(Path(tmp), folder), 'TASK-2026-12-24-0900-abc')


class RunOnceTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix='tripwire-')
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        (self.root / 'bin').mkdir()
        self.watcher = self.root / 'bin/outbox-watcher.sh'
        self.window(open_=True)
        self.log = self.root / '_state/memory-tripwire.log'
        self.state = self.root / '_state/memory-tripwire-state.json'
        self.sizes = {20: 9}
        self.ended = []

    def window(self, open_):
        self.watcher.write_text(
            '#!/bin/bash\nprintf "%s\\n" "$LC_ALL" "$@" >> "$(dirname "$0")/said.txt"\n' if open_
            else '#!/bin/bash\nexit 3\n')

    def said(self):
        path = self.root / 'bin/said.txt'
        return path.read_text().splitlines() if path.exists() else []

    def rows(self):
        return [json.loads(line) for line in self.log.read_text().splitlines()]

    def kill(self, pid, sig):
        self.ended.append(pid)
        return True

    def once(self, swap, free=40.0, kill=None):
        trees = [{'root': n, 'pids': [n], 'footprint': size * GIB, 'heaviest': n,
                  'folder': '/repo/_state/board-worktrees/d-ab12cd34ef56'}
                 for n, size in sorted(self.sizes.items(), key=lambda x: -x[1]) if n not in self.ended]
        real = mt.act
        with mock.patch.object(mt, 'sample', return_value=smp(swap, free)), \
                mock.patch.object(mt, 'read_procs', return_value={}), \
                mock.patch.object(mt, 'select_targets', return_value=trees), \
                mock.patch.object(mt, 'act', lambda tree, note, grace: real(
                    tree, note, kill=kill or self.kill, sleep=lambda s: None,
                    args_of=lambda pids: {n: f'step-{n}' for n in pids}, starts_of=lambda pids: {})):
            return mt.run_once(root=self.root, config=CFG)['level']

    def test_tight_memory_is_only_written_down(self):
        for _ in range(3):
            self.assertEqual(self.once(12.4), 'warn')
        self.assertEqual((self.said(), self.ended), ([], []))
        self.assertEqual(len(self.rows()), 3)

    def test_an_emergency_ends_the_largest_step_and_says_so(self):
        dispatch = self.root / '_state/board-dispatch'
        dispatch.mkdir(parents=True)
        (dispatch / 'TASK-2026-12-24-0001-x.d-ab12cd34ef56.dispatch.json').touch()
        self.sizes = {20: 9, 30: 5}
        self.assertEqual(self.once(20.5), 'warn')
        self.assertEqual(self.once(20.5), 'emergency')
        self.assertEqual(self.ended, [20])
        locale, flag, event, message = self.said()
        self.assertEqual((locale, flag), ('en_US.UTF-8', '--notify-once'))
        self.assertRegex(event, r'^memory:\d{8}T\d{6}Z$')
        self.assertEqual(message, '[vibesquad] MEMORY: 20.5 GB swap in use, 40.0% free. Ended to save the Mac: '
                                  'step-20 (9.0 GB), a step of job TASK-2026-12-24-0001-x. '
                                  'The job goes on. Nothing to do unless it fails.')
        self.assertIn('step-20 (9.0 GB)', self.rows()[-1]['ended'])

    def test_the_next_step_is_ended_only_when_swap_has_grown_since(self):
        """The guard's own log: ending every step every minute for 22 minutes did not bring swap down."""
        self.sizes = {n: 9 - n for n in range(5)}
        for swap in (20.5, 20.5, 21.0, 20.8, 22.4, 20.9):
            self.once(swap)
        self.assertEqual(self.ended, [0])
        self.once(22.5)
        self.assertEqual(self.ended, [0, 1])

    def test_a_step_that_really_grows_is_ended_within_two_rounds(self):
        # The quiet one is larger at first and dies first; that also frees some swap.
        self.sizes = {20: 4, 30: 3}
        self.once(20.5)
        self.once(20.5)
        self.sizes[30] = 5
        self.once(20.1)
        self.sizes[30] = 8
        self.once(22.6)
        self.assertEqual(self.ended, [20, 30])

    def test_hardly_any_free_memory_ends_one_step_each_round(self):
        self.sizes = {20: 4, 30: 3}
        for _ in range(3):
            self.once(2, free=2.0)
        self.assertEqual(self.ended, [20, 30])

    def test_a_busy_window_hears_every_step_later_and_each_once(self):
        self.sizes = {20: 9, 30: 5}
        self.window(open_=False)
        for swap in (20.5, 20.5, 23):
            self.once(swap)
        self.window(open_=True)
        self.once(9)
        self.once(9)
        text = '\n'.join(self.said())
        self.assertEqual((text.count('step-20 '), text.count('step-30 ')), (1, 1))

    def test_a_round_that_dies_after_the_signal_still_leaves_its_trace(self):
        def dies(pid, sig):
            raise subprocess.TimeoutExpired('ps', 50)
        self.once(20.5)
        with self.assertRaises(subprocess.TimeoutExpired):
            self.once(20.5, kill=dies)
        self.assertIn('step-20 (9.0 GB)', self.rows()[-1]['ended'])
        self.once(9)
        self.assertIn('step-20 (9.0 GB)', self.said()[-1])

    def test_a_step_is_ended_and_told_even_when_nothing_can_be_written(self):
        """Swap grows on the same disk, so the disk may be full in the very moment the guard is needed."""
        self.once(20.5)
        full = OSError(28, 'No space left on device')
        with mock.patch.object(mt, 'log_line', side_effect=full), \
                mock.patch.object(Path, 'write_text', side_effect=full), \
                self.assertRaises(OSError):  # the round still fails loudly, but only at its end
            self.once(20.5)
        self.assertEqual(self.ended, [20])
        self.assertIn('step-20 (9.0 GB)', self.said()[-1])

    def test_the_state_of_an_older_guard_does_not_stop_this_one(self):
        self.state.parent.mkdir()
        self.state.write_text(json.dumps({
            'history': [{'raw': 'critical', 'level': 'critical'}, {'raw': 'warn', 'level': 'warn'}],
            'level': 'critical', 'unsaid': ['memory:1', 'an older notice']}))
        self.assertEqual(self.once(13), 'warn')
        self.assertNotIn('critical', self.state.read_text())


class SlowMacTests(unittest.TestCase):
    def test_every_program_list_gets_the_same_time(self):
        waits = []

        def fake(cmd, timeout, **_):
            waits.extend([timeout] if cmd[0] == '/bin/ps' else [])
            return mock.Mock(stdout='')
        with mock.patch.object(mt.subprocess, 'run', fake):
            mt.read_procs()
            mt.read_args([1])
            mt.read_starts([1])
        self.assertEqual(waits, [50, 50, 50])


if __name__ == '__main__':
    unittest.main()
