"""Host memory tripwire: runtime enforcement that runs from launchd.

Why this exists: host_admission.py budgets memory only at dispatch time. On
2026-10-30 a worker launched 13 parallel renders (~35 GB of demand on a 16 GB
host) and nothing enforced memory at runtime. This module samples swap and free
memory every minute and acts on board worker process trees only:

  warn       written to the log, nothing else
  emergency  ends the largest tree (SIGTERM, 8 s later SIGKILL) and tells Chrono
             which step of which job that was; the next one only when it got worse

There was a step between the two that froze the trees. It is gone since
2026-12-24: nothing ever woke them, so jobs sat still until their time limit,
and a frozen program holds its memory all the same.

Signals always go to explicit PID lists. Never pkill or pgrep -f.
Model programs, Chrome, Terminal, tmux and MCP servers are never selected.
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass
import json
import math
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import time

from host_admission import parse_memory_pressure, parse_vm_stat

GIB = 1024 ** 3
MIB = 1024 ** 2
RANK = {'ok': 0, 'warn': 1, 'emergency': 2}
MODEL_NAME = re.compile(r'(claude|codex|gemini|agy|grok)(?![a-z])')
SHELLS = frozenset({'sh', 'bash', 'zsh'})
# @playwright/mcp@latest, mcp_server.py, @playwright/mcp/cli.js, but not a compiler in packages/mcp/node_modules
TOOL_SERVER = re.compile(r'(?:^|[\s/@_-])mcp(?:[-_.@][^\s/]*)?(?=\s|$|/(?!\S*node_modules))'
                         r'|modelcontextprotocol|--stdio\b', re.I)
# tests/test_mcp_server.py or mcp.test.ts: named after a tool server, but a test run
TEST_FILE = re.compile(r'(?:^|/)tests?[/_]|\.(?:test|spec)\.')
NEVER_NAMES = frozenset({'terminal', 'tmux'})
WORKER_PREFIXES = ('/private/tmp/vs/',)
# Real climbs in the guard's log were 2.4 to 5 GB a minute, so one that goes on crosses this in one round.
# Its 79 emergency minutes come to 9 rounds with 2 GB; with 1 GB to 16, with any growth at all to 53.
WORSE_BYTES = 2 * GIB


# ---------------------------------------------------------------- config

def _env(name, default, minimum, maximum):
    raw = os.environ.get('MEMORY_TRIPWIRE_' + name)
    value = float(default if raw is None else raw)
    if not math.isfinite(value) or not minimum <= value <= maximum:
        raise ValueError(f'invalid MEMORY_TRIPWIRE_{name}: {value}')
    return value


@dataclass(frozen=True)
class TripwireConfig:
    warn_swap_gib: float = 6
    warn_free_pct: float = 10
    emergency_swap_gib: float = 20
    emergency_free_pct: float = 3
    confirm_samples: int = 2
    recovery_samples: int = 3
    min_footprint_mib: float = 256
    term_grace_seconds: float = 8

    def __post_init__(self):
        floats = (self.warn_swap_gib, self.warn_free_pct, self.emergency_swap_gib,
                  self.emergency_free_pct, self.min_footprint_mib,
                  self.term_grace_seconds)
        if (not all(math.isfinite(v) for v in floats)
                or not 0 < self.warn_swap_gib < self.emergency_swap_gib
                or not 0 < self.emergency_free_pct < self.warn_free_pct <= 100
                or self.min_footprint_mib <= 0 or self.term_grace_seconds < 0
                or type(self.confirm_samples) is not int or self.confirm_samples < 1
                or type(self.recovery_samples) is not int or self.recovery_samples < 1):
            raise ValueError('invalid memory tripwire thresholds')

    @classmethod
    def from_env(cls):
        confirm = _env('CONFIRM_SAMPLES', 2, 1, 20)
        recover = _env('RECOVERY_SAMPLES', 3, 1, 50)
        if not (confirm.is_integer() and recover.is_integer()):
            raise ValueError('sample counts must be integers')
        return cls(_env('WARN_SWAP_GIB', 6, 0.1, 1000), _env('WARN_FREE_PCT', 10, 0.1, 100),
                   _env('EMERGENCY_SWAP_GIB', 20, 0.1, 1000), _env('EMERGENCY_FREE_PCT', 3, 0.1, 100),
                   int(confirm), int(recover), _env('MIN_FOOTPRINT_MIB', 256, 1, 100000),
                   _env('TERM_GRACE_SECONDS', 8, 0, 120))


# ---------------------------------------------------------------- sampling

def _run(cmd, timeout=50):  # 20 seconds were too short once, in the very moment the guard was needed
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, check=False).stdout


def parse_swapusage(output):
    """Parse `sysctl vm.swapusage` ("... used = 3584.00M ...") into bytes."""
    match = re.search(r'used\s*=\s*([\d.]+)([KMGT]?)', output)
    if not match:
        raise ValueError('swapusage used missing')
    scale = {'': 1, 'K': 1024, 'M': MIB, 'G': GIB, 'T': GIB * 1024}[match.group(2)]
    return int(float(match.group(1)) * scale)


def sample():
    """Read swap used bytes, free percent and compressor bytes; None on failure."""
    errors = {}
    swap = free = comp = None
    try:
        swap = parse_swapusage(_run(['/usr/sbin/sysctl', 'vm.swapusage']))
    except (ValueError, OSError, subprocess.SubprocessError) as exc:
        errors['swap'] = str(exc)[:120]
    try:
        free = parse_memory_pressure(_run(['/usr/bin/memory_pressure']))[1]
    except (ValueError, OSError, subprocess.SubprocessError) as exc:
        errors['free'] = str(exc)[:120]
    try:
        vm = parse_vm_stat(_run(['/usr/bin/vm_stat']))
        comp = vm.get('compressed', 0) * vm['page_size']
    except (ValueError, KeyError, OSError, subprocess.SubprocessError) as exc:
        errors['compressor'] = str(exc)[:120]
    return {'ts': time.time(), 'swap_used_bytes': swap, 'free_pct': free,
            'compressor_bytes': comp, 'errors': errors}


# ---------------------------------------------------------------- decision

def raw_level(s, config):
    """Instantaneous level of one sample; unavailable metrics count as calm."""
    swap = s.get('swap_used_bytes')
    free = s.get('free_pct')
    swap_gib = None if swap is None else swap / GIB
    for name in ('emergency', 'warn'):
        if ((swap_gib is not None and swap_gib >= getattr(config, name + '_swap_gib'))
                or (free is not None and free < getattr(config, name + '_free_pct'))):
            return name
    return 'ok'


def got_worse(s, low, config):
    """Swap grew clearly since its lowest point after the last look for a step to end."""
    swap, free = s['swap_used_bytes'], s['free_pct']
    return ((free is not None and free < config.emergency_free_pct)
            or (swap is not None and swap >= low + WORSE_BYTES))


def decide(s, history, config):
    """Return ok|warn|emergency.

    history: prior records, oldest first, each {'raw': ..., 'level': ...}.
    warn is immediate. An emergency needs `confirm_samples` consecutive
    emergency samples (this one included).
    Recovery to ok needs `recovery_samples` consecutive calm samples; until
    then a decayed level is held at warn so no new action fires.
    """
    now = raw_level(s, config)
    raws = [h['raw'] for h in history] + [now]
    candidate = 'ok'
    for name in ('warn', 'emergency'):
        need = 1 if name == 'warn' else config.confirm_samples
        tail = raws[-need:]
        if len(tail) == need and all(RANK[r] >= RANK[name] for r in tail):
            candidate = name
    prev = history[-1]['level'] if history else 'ok'
    if RANK[candidate] >= RANK[prev] or candidate != 'ok':
        return candidate
    calm = raws[-config.recovery_samples:]
    if len(calm) == config.recovery_samples and all(r == 'ok' for r in calm):
        return 'ok'
    return 'warn' if RANK[prev] >= RANK['warn'] else 'ok'


# ---------------------------------------------------------------- processes

@dataclass(frozen=True)
class Proc:
    pid: int
    ppid: int
    uid: int
    comm: str
    footprint: int = 0

    @property
    def name(self):
        return os.path.basename(self.comm)


def parse_ps(output):
    """Parse `ps -axo pid=,ppid=,uid=,rss=,comm=` (comm last: may hold spaces)."""
    rows = {}
    for line in output.splitlines():
        parts = line.split(None, 4)
        if len(parts) < 5 or not parts[0].isdigit():
            continue
        pid, ppid, uid, rss, comm = parts
        rows[int(pid)] = Proc(int(pid), int(ppid), int(uid), comm, int(rss) * 1024)
    return rows


_TOP = re.compile(r'^\s*(\d+)\s+([\d.]+)([KMGB]?)[+-]?\s')


def parse_top(output):
    """Parse `top -l 1 -stats pid,mem,command` into {pid: bytes}.

    MEM already holds the compressed part: with CMPRS added, a 5 GB program counted as 9.8 GB.
    """
    scale = {'': 1, 'B': 1, 'K': 1024, 'M': MIB, 'G': GIB}
    out = {}
    for line in output.splitlines():
        m = _TOP.match(line)
        if m:
            out[int(m.group(1))] = int(float(m.group(2)) * scale[m.group(3)])
    return out


def read_procs():
    table = parse_ps(_run(['/bin/ps', '-axo', 'pid=,ppid=,uid=,rss=,comm=']))
    try:
        top = parse_top(_run(['/usr/bin/top', '-l', '1', '-o', 'mem', '-n', '200',
                              '-stats', 'pid,mem,command']))
    except (OSError, subprocess.SubprocessError):
        top = {}
    return {pid: Proc(p.pid, p.ppid, p.uid, p.comm, top.get(pid, p.footprint))
            for pid, p in table.items()}


def probe_cwd(pid):
    """Cheap single-pid cwd probe; None when unreadable."""
    try:
        out = _run(['/usr/sbin/lsof', '-a', '-p', str(pid), '-d', 'cwd', '-Fn'], timeout=10)
    except (OSError, subprocess.SubprocessError):
        return None
    for line in out.splitlines():
        if line.startswith('n'):
            return line[1:]
    return None


def worker_prefixes(root):
    base = Path(root)
    prefixes = {str(base / '_state' / 'board-worktrees') + '/',
                str(base.resolve() / '_state' / 'board-worktrees') + '/'}
    return tuple(sorted(prefixes)) + WORKER_PREFIXES


def is_worker_cwd(cwd, prefixes):
    return bool(cwd) and (cwd.rstrip('/') + '/').startswith(prefixes)


def is_model(p):
    # Claude Code may start itself again under its version number.
    return bool(MODEL_NAME.match(p.name.lower())) or '/claude/versions/' in p.comm


def above(p, procs):
    """The programs from p up to the nearest model program, and the model programs above it."""
    chain, models, seen = [], [], set()
    while p is not None and p.pid not in seen:
        seen.add(p.pid)
        if is_model(p):
            models.append(p)
        elif not models:
            chain.append(p)
        p = procs.get(p.ppid)
    return chain, models


def never_select(p, procs, args):
    """Model programs, Chrome, Terminal, tmux, and tool servers with all they started."""
    name = p.name.lower()
    if is_model(p) or name in NEVER_NAMES or 'google chrome' in p.comm.lower():
        return True
    if name == 'node' and any(q.ppid == p.pid and is_model(q) for q in procs.values()):
        return True  # Codex is started by a small node program
    chain, models = above(p, procs)
    # What the model program started first tells a tool server from a command. A shell's
    # line is the model's own text and may name anything; a line nobody can read is left alone.
    first = next((q for q in reversed(chain) if q.name.lstrip('-') not in SHELLS), None)
    if not (models and first):
        return False
    words = args.get(first.pid, '').split()
    return not words or bool(TOOL_SERVER.search(' '.join(w for w in words if not TEST_FILE.search(w))))


def select_targets(procs, cwd_of, root, uid, config=None, self_pid=None, args_of=None):
    """Return worker process trees, heaviest first: [{'root', 'pids', 'footprint', 'folder', 'heaviest'}].

    A worker is owned by `uid` and has a cwd under the board worktrees or
    /private/tmp/vs/, or runs in any folder below a model program that has.
    cwd is probed only for processes at or above the footprint floor (and
    for their ancestors, to find the tree root).
    """
    config = config or TripwireConfig()
    floor = config.min_footprint_mib * MIB
    prefixes = worker_prefixes(root)
    self_pid = os.getpid() if self_pid is None else self_pid
    args = (args_of or read_args)([p.pid for p in procs.values() if p.uid == uid])
    cache = {}

    def worker(p):
        """The worker folder p belongs to, or None."""
        if p.pid not in cache:
            cache[p.pid] = None
            if p.uid == uid and p.pid != self_pid and not never_select(p, procs, args):
                folders = (cwd_of(q.pid) for q in (p, *above(p, procs)[1]))
                cache[p.pid] = next((f for f in folders if is_worker_cwd(f, prefixes)), None)
        return cache[p.pid]

    children = {}
    for p in procs.values():
        children.setdefault(p.ppid, []).append(p.pid)

    roots = {}
    for p in procs.values():
        if p.footprint < floor or p.uid != uid or p.pid == self_pid or not worker(p):
            continue
        top = p
        seen = {p.pid}
        while True:
            parent = procs.get(top.ppid)
            if parent is None or parent.pid in seen or parent.pid <= 1 or not worker(parent):
                break
            seen.add(parent.pid)
            top = parent
        roots[top.pid] = top

    trees = []
    claimed = set()
    for rpid in sorted(roots):
        if rpid in claimed:
            continue
        pids, stack = [], [rpid]
        while stack:
            cur = stack.pop()
            q = procs[cur]
            if cur in claimed or q.uid != uid or cur == self_pid or never_select(q, procs, args):
                continue  # excluded process: skip it and everything below it
            claimed.add(cur)
            pids.append(cur)
            stack.extend(children.get(cur, ()))
        if pids:
            trees.append({'root': rpid, 'pids': sorted(pids),
                          'footprint': sum(procs[x].footprint for x in pids),
                          'folder': worker(procs[rpid]),
                          'heaviest': max(pids, key=lambda x: procs[x].footprint)})
    return sorted(trees, key=lambda t: (-t['footprint'], t['root']))


# ---------------------------------------------------------------- acting

def _pidlist(pids):
    return ' '.join(str(p) for p in pids)


def read_args(pids):
    if not pids:
        return {}
    out = _run(['/bin/ps', '-o', 'pid=,args=', '-p', ','.join(map(str, pids))])
    result = {}
    for line in out.splitlines():
        parts = line.strip().split(None, 1)
        if parts and parts[0].isdigit():
            result[int(parts[0])] = parts[1] if len(parts) > 1 else ''
    return result


def read_starts(pids):
    """pid -> lstart, used to avoid SIGKILL on a recycled PID."""
    if not pids:
        return {}
    out = _run(['/bin/ps', '-o', 'pid=,lstart=', '-p', ','.join(map(str, pids))])
    result = {}
    for line in out.splitlines():
        parts = line.strip().split(None, 1)
        if len(parts) == 2 and parts[0].isdigit():
            result[int(parts[0])] = parts[1]
    return result


def send(pid, sig):
    try:
        os.kill(pid, sig)
        return True
    except (ProcessLookupError, PermissionError):
        return False


def act(tree, note, kill=send, sleep=time.sleep, args_of=read_args, starts_of=read_starts,
        grace=8.0):
    """End this tree. note(step) comes before the first signal: afterwards nobody is left to ask."""
    heaviest = tree['heaviest']  # the root is often only a shell
    before = starts_of(tree['pids'])
    note(f"{args_of([heaviest]).get(heaviest, '?')[:100]} ({tree['footprint'] / GIB:.1f} GB)")
    termed = [p for p in tree['pids'] if kill(p, signal.SIGTERM)]
    sleep(grace)
    try:
        now = starts_of(termed)
    except (OSError, subprocess.SubprocessError):
        now = before  # in these few seconds no number goes to another program
    for p in termed:
        if p in now and now[p] == before.get(p):
            kill(p, signal.SIGKILL)


# ---------------------------------------------------------------- state / notices

def root_dir():
    return Path(os.environ.get('VAULT_ROOT') or Path(__file__).resolve().parents[2])


def load_state(path):
    try:
        data = json.loads(Path(path).read_text())
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def log_line(path, record):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    with open(path, 'a') as handle:
        handle.write(json.dumps(record, sort_keys=True) + '\n')


def job_of(root, folder):
    """The job as Chrono knows it, or else the folder."""
    attempt = re.search(r'/(?:board-worktrees|vs)/([^/]+)', folder)
    end = f'.{attempt[1]}.dispatch.json' if attempt else ''
    found = next((root / '_state/board-dispatch').glob('*' + end), None) if attempt else None
    return found.name.removesuffix(end) if found else f'in {folder}'


def tell_chrono(root, event, message):
    """Type the message into Chrono's window, the way the disk warning goes there."""
    cmd = ['bash', str(Path(root) / 'bin/outbox-watcher.sh'), '--notify-once', event, message]
    # launchd passes no language, and the watcher needs one to read Chrono's window.
    env = {**os.environ, 'LC_ALL': 'en_US.UTF-8'}
    try:
        return subprocess.run(cmd, capture_output=True, timeout=40, env=env).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def run_once(dry_run=False, root=None, config=None):
    root = Path(root or root_dir())
    config = config or TripwireConfig.from_env()
    state_path = root / '_state' / 'memory-tripwire-state.json'
    state = load_state(state_path)
    # An older guard knew other words.
    history = [h for h in state.get('history', []) if h.get('raw') in RANK and h.get('level') in RANK]
    s = sample()
    level = decide(s, history, config)
    raw = raw_level(s, config)
    low, swap = state.get('low_swap', 0), s['swap_used_bytes']
    worse = level == 'emergency' and got_worse(s, low, config)
    targets = []
    if worse or (dry_run and level != 'ok'):
        targets = select_targets(read_procs(), probe_cwd, root, os.getuid(), config)[:1]
    result = {'level': level, 'raw': raw, 'sample': s, 'targets': targets, 'dry_run': dry_run}
    if dry_run:
        return result
    history = (history + [{'raw': raw, 'level': level}])[-max(config.recovery_samples, 5):]
    if swap is not None:
        low = swap if worse else min(low, swap)
    notices = state.get('notices', [])  # what Chrono's busy window has not heard yet

    def save():
        state_path.parent.mkdir(parents=True, exist_ok=True)
        state_path.write_text(json.dumps({'history': history, 'level': level, 'low_swap': low, 'notices': notices}))

    def note(step=''):
        ended = f"{step}, a step of job {job_of(root, targets[0]['folder'])}" if step else ''
        if ended:
            notices.append(['memory:' + time.strftime('%Y%m%dT%H%M%SZ', time.gmtime()),
                            f"[vibesquad] MEMORY: {(swap or 0) / GIB:.1f} GB swap in use, {s['free_pct']}% free. "
                            f"Ended to save the Mac: {ended}. The job goes on. Nothing to do unless it fails."])
        try:
            if level != 'ok':
                log_line(root / '_state' / 'memory-tripwire.log', {
                    'ts': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()), 'level': level,
                    'raw': raw, 'swap_used_bytes': swap, 'free_pct': s['free_pct'],
                    'compressor_bytes': s['compressor_bytes'], 'errors': s['errors'], 'ended': ended,
                    'action': 'sigterm-sigkill' if ended else 'none', 'pids': targets[0]['pids'] if ended else []})
            save()
        except OSError:
            pass  # swap fills the same disk: a full one must not keep the step from being ended

    if targets:
        act(targets[0], note, grace=config.term_grace_seconds)
    else:
        note()
    while notices and tell_chrono(root, *notices[0]):
        notices.pop(0)
    save()
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    parser.add_argument('--once', action='store_true', help='single sample (default behaviour)')
    parser.add_argument('--dry-run', action='store_true',
                        help='print decision and would-be targets; no signals, state, log or notices')
    args = parser.parse_args(argv)
    try:
        result = run_once(dry_run=args.dry_run)
    except ValueError as exc:
        print(f'memory-tripwire: {exc}', file=sys.stderr)
        return 2
    s = result['sample']
    swap = s['swap_used_bytes']
    print(f"decision={result['level']} raw={result['raw']} "
          f"swap_used_gib={'n/a' if swap is None else f'{swap / GIB:.2f}'} "
          f"free_pct={s['free_pct']} "
          f"compressor_gib={'n/a' if s['compressor_bytes'] is None else f'{s['compressor_bytes'] / GIB:.2f}'}"
          f"{' dry_run' if args.dry_run else ''}")
    if s['errors']:
        print(f"sample_errors={json.dumps(s['errors'])}")
    for t in result['targets']:
        print(f"target root={t['root']} footprint_mib={t['footprint'] // MIB} pids={_pidlist(t['pids'])}")
    return 0


if __name__ == '__main__':
    sys.exit(main())
