# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""The GPU lock's queue (scripts/locked_run.py, scripts/jobs/gpulock.py; docs/dev/testing.md, "The locks"):
priority classes gate > probe, first come, first served within a class, the fairness rule (a probe ages into the
gates), a class this copy does not know (the extension point's), and --status.

The order is decided by pure functions (ahead_of, queue_order) on fake clocks; the tickets and the process scan on
fake processes; and a few real locked_runs on temporary locks (LUXACRIS_GPU_LOCK, never the real one)."""
import importlib.util
import json
import os
import random
import subprocess
import sys
import time
from pathlib import Path

import psutil
import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / 'scripts' / 'locked_run.py'
PY = sys.executable
NO_WINDOW = 0x08000000

pytestmark = pytest.mark.skipif(sys.platform != 'win32', reason='locked_run.py drives Win32')


def _load(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def lr():
    module = _load(SCRIPT, 'locked_run_queue_test')
    module.last_gpu_reset = lambda max_age=None: 0         # the machine's real resets never steer a test
    return module


E = None           # set by the fixture below: lr.Entry
T0 = 1_791_000_000.0
MIN = 60.0


@pytest.fixture(autouse=True)
def _entry(lr):
    global E
    E = lr.Entry


def new(pid, cls, since, fifo=None, name='', kind='locked_run'):
    return E(pid, cls, T0 + since, T0 + (since if fifo is None else fifo), name or f'{cls}{pid}', kind)


def first(lr, entries, now):
    """The waiters that wait for nobody (each from its own view)."""
    return [e for e in entries if not lr.ahead_of(e, [o for o in entries if o is not e], T0 + now)]


# ------------------------------------------------------------------ classes and order
def test_a_waiting_gate_goes_before_waiting_probes(lr):
    q = [new(1, 'probe', 0), new(3, 'probe', 2), new(4, 'gate', 3)]
    assert first(lr, q, 4) == [q[2]]
    order = [e.pid for e, _ in lr.queue_order(q, T0 + 4)]
    assert order == [4, 1, 3]                              # the gate; the probes first come, first served


def test_first_come_first_served_within_a_class(lr):
    q = [new(5, 'gate', 2), new(6, 'gate', 1), new(7, 'gate', 1.5)]
    assert [e.pid for e, _ in lr.queue_order(q, T0 + 3)] == [6, 7, 5]


def test_ties_are_broken_by_start_then_pid_so_exactly_one_goes_first(lr):
    rng = random.Random(7)
    for _ in range(300):
        q = [new(100 + k, rng.choice(lr.CLASSES), rng.choice([0, 1, 2]), fifo=rng.choice([0, 1]))
             for k in range(rng.randint(1, 8))]
        assert len(first(lr, q, rng.choice([3, 19 * MIN, 25 * MIN]))) == 1


def test_a_probe_ranks_with_the_gates_after_20_minutes(lr):
    probe, gate = new(1, 'probe', 0), new(3, 'gate', 10 * MIN)
    assert first(lr, [probe, gate], 19 * MIN) == [gate]
    assert first(lr, [probe, gate], 20 * MIN) == [probe]      # it waited longer than the gate


def test_a_class_this_copy_does_not_know_ranks_after_its_own_and_never_ages(lr):
    """A wrapper's class (the extension point, the queue section of locked_run.py): this copy's waiters never wait
    for one of its waiters, however long it has waited."""
    other, probe, gate = new(1, 'night', 0, fifo=-5), new(2, 'probe', 50 * MIN), new(3, 'gate', 55 * MIN)
    now = T0 + 24 * 3600
    assert [e.pid for e, _ in lr.queue_order([other, probe, gate], now)] == [2, 3, 1]
    assert lr.ahead_of(probe, [other], now) == [] and lr.ahead_of(other, [probe], now) == [probe]
    assert lr.CLASSES == ('gate', 'probe') and 'night' not in lr.AGE_LIMIT


def test_the_class_comes_from_the_flag_or_the_command(lr):
    assert lr.infer_class([PY, 'scripts/test_tiers.py', '--integration']) == 'gate'
    assert lr.infer_class([PY, '-m', 'pytest', '-q', 'tests/test_x.py']) == 'gate'
    assert lr.infer_class(['C:/x/.venv/Scripts/pytest.exe', 'tests']) == 'gate'
    assert lr.infer_class([PY, 'scripts/probes/output_perf.py']) == 'probe'
    assert lr.infer_class([PY, 'job.py', '--name', 'pytest']) == 'probe'
    # a change's gate: the foreground watcher around the tiers
    assert lr.infer_class([PY, 'scripts/fgwatch.py', '--', PY, 'C:/w/scripts/test_tiers.py',
                           '--integration', '--impact', 'main..x']) == 'gate'
    assert lr.infer_class([PY, 'fgwatch.py', '--', 'pytest.exe', '-q']) == 'gate'
    assert lr.infer_class(['sh', 'scratch/batch3.sh']) == 'probe'          # a script: say --class gate
    assert lr._split_args(['--class', 'gate', 'n', '--', 'a', '--class', 'b', '--limit', '9']) == (
        {'--class': 'gate'}, ['n'], ['a', '--class', 'b', '--limit', '9'])
    assert lr._split_args(['n', '--class=probe', '--limit', '60', '--', 'a']) == (
        {'--class': 'probe', '--limit': '60'}, ['n'], ['a'])
    assert lr._split_args(['--limit=1.5', 'n', '--', 'a']) == ({'--limit': '1.5'}, ['n'], ['a'])


# ------------------------------------------------------------------ tickets and the process scan
class Proc:
    def __init__(self, table, pid, name, cmdline, created, parent=None, env=None):
        self.table, self.pid, self._name, self._cmdline = table, pid, name, cmdline
        self._created, self._parent, self._env = created, parent, env or {}
        table[pid] = self

    @property
    def info(self):
        return {'pid': self.pid, 'name': self._name, 'cmdline': self._cmdline}

    def name(self):
        return self._name

    def cmdline(self):
        return self._cmdline

    def create_time(self):
        return self._created

    def is_running(self):
        return self.table.get(self.pid) is self      # the walk (winjob.descendants) asks first

    def environ(self):
        return self._env

    def parent(self):
        return self.table.get(self._parent)

    def parents(self):
        out, p = [], self.parent()
        while p is not None:
            out.append(p)
            p = p.parent()
        return out

    def children(self, recursive=False):
        kids = [p for p in self.table.values() if p._parent == self.pid]
        if recursive:
            kids += [g for k in kids for g in k.children(recursive=True)]
        return kids


class FakePsutil:
    def __init__(self, table, me):
        self.table, self.me, self.Error, self.NoSuchProcess = table, me, psutil.Error, psutil.NoSuchProcess

    def Process(self, pid=None):
        pid = self.me if pid is None else pid
        if pid not in self.table:
            raise psutil.NoSuchProcess(pid)
        return self.table[pid]

    def process_iter(self, attrs=None):
        return iter(list(self.table.values()))

    def pid_exists(self, pid):
        return pid in self.table


def chain(table, launcher, real, created, name, args, env):
    """One locked_run as the venv runs it (launcher, interpreter); args: [flags..., command]."""
    *flags, command = args
    cmd = ['scripts/locked_run.py', *[f for group in flags for f in group], name, '--', *command]
    Proc(table, launcher, 'python.exe', ['venv/python.exe'] + cmd, T0 + created, 100, env)
    Proc(table, real, 'python3.12.exe', ['python3.12.exe'] + cmd, T0 + created + 0.03, launcher, env)


@pytest.fixture
def machine(lr, tmp_path, monkeypatch):
    lock = tmp_path / 'gpu-bench.lock'
    monkeypatch.setattr(lr, 'LOCK', lock)
    table = {}
    Proc(table, 100, 'powershell.exe', ['powershell.exe'], T0 - 1000)
    env = {'LUXACRIS_GPU_LOCK': str(lock)}

    def ask(me, since=None, now=None):
        monkeypatch.setattr(lr, 'psutil', FakePsutil(table, me))
        return [e.pid for e in lr.waiters_ahead(since=since, lock=lock, now=T0 + (now or 100))]
    return table, env, lock, ask


def ticket_for(lr, lock, table, top, cls, since=None, state='waiting', kind='locked_run', owner=None):
    created = table[top].create_time()
    t = lr.make_ticket(f'job{top}', cls, kind, top, created, T0 + since if since is not None else created, created,
                       owner_pid=owner or top)
    t['state'] = state
    q = lr.queue_dir(lock)
    q.mkdir(exist_ok=True)
    (q / f'{top}.json').write_text(json.dumps(t))
    return t


def test_tickets_put_a_newer_gate_before_an_older_probe(lr, machine):
    table, env, lock, ask = machine
    chain(table, 10, 11, 0.0, 'probe', [['python', 'probe.py']], env)
    chain(table, 20, 21, 5.0, 'gate', [['python', 'scripts/test_tiers.py']], env)
    # a locked_run without a ticket is no waiter: each decides by its own class, unseen
    assert ask(21) == [] and ask(11) == []
    ticket_for(lr, lock, table, 10, 'probe')
    ticket_for(lr, lock, table, 20, 'gate')
    assert ask(21) == [] and ask(11) == [20]


def test_an_in_process_taker_without_a_ticket_waits_by_its_own_class(lr, machine, monkeypatch):
    """gpu_lock(cls=...) whose ticket cannot be written waits by the class it asked for, not this module's CLASS:
    a gate goes before an older waiting probe, a probe after it."""
    table, env, lock, ask = machine
    chain(table, 10, 11, 0.0, 'probe', [['python', 'probe.py']], env)
    ticket_for(lr, lock, table, 10, 'probe')
    Proc(table, 70, 'python.exe', ['python.exe', 'job.py'], T0 + 30, 100)          # the taker: no ticket of its own
    monkeypatch.setattr(lr, 'psutil', FakePsutil(table, 70))
    monkeypatch.setattr(lr, 'CLASS', 'probe')

    def ahead(cls):
        return [e.pid for e in lr.waiters_ahead(since=T0 + 30, lock=lock, now=T0 + 100, cls=cls)]
    assert ahead('gate') == [] and ahead('probe') == [10] and ahead(None) == [10]


def test_a_ticket_of_an_exited_process_or_a_reused_pid_is_ignored_and_pruned(lr, machine):
    table, env, lock, ask = machine
    chain(table, 20, 21, 5.0, 'probe', [['python', 'x.py']], env)
    ticket_for(lr, lock, table, 20, 'probe')
    dead = dict(lr.make_ticket('gone', 'gate', 'locked_run', 77, T0, T0, T0))
    (lr.queue_dir(lock) / '77.json').write_text(json.dumps(dead))
    reused = dict(lr.make_ticket('reused', 'gate', 'in-process', 100, T0 + 5, T0 + 5, T0 + 5))   # 100 is older
    (lr.queue_dir(lock) / '100.json').write_text(json.dumps(reused))
    ask(21)                                                 # sets the fake processes
    assert set(lr.read_tickets(lock)) == {20}
    assert lr.write_ticket(lr.read_tickets(lock)[20], lock)
    assert sorted(p.name for p in lr.queue_dir(lock).iterdir()) == ['20.json']


def test_a_holding_ticket_is_no_waiter_and_names_the_holders_class(lr, machine):
    table, env, lock, ask = machine
    chain(table, 10, 11, 0.0, 'holder', [['--class', 'probe'], ['python', 'p.py']], env)
    chain(table, 20, 21, 5.0, 'gate', [['python', 'scripts/test_tiers.py']], env)
    lock.mkdir()
    (lock / 'owner.txt').write_text(f'holder pid 11 since 2026-10-07 12:00:00 epoch {T0:.0f}\n')
    ticket_for(lr, lock, table, 10, 'probe', state='holding', owner=11)
    ticket_for(lr, lock, table, 20, 'gate')
    ask(21)
    assert lr.holder_ticket(lock)['cls'] == 'probe'
    assert [e.pid for e in lr.waiters(lock, lr._owner_skip(lock))] == [20]


def test_status_lists_the_holder_and_the_queue_in_order(lr, machine, monkeypatch):
    table, env, lock, ask = machine
    monkeypatch.setattr(lr, 'player_in_front', lambda: False)
    chain(table, 10, 11, 0.0, 'holder', [['python', 'p.py']], env)
    chain(table, 20, 21, 40.0, 'merge-gate', [['python', 'scripts/test_tiers.py']], env)
    chain(table, 30, 31, 10.0, 'unseen', [['python', 'p.py']], env)          # no ticket: not in the queue
    chain(table, 40, 41, 20.0, 'new-probe', [['python', 'q.py']], env)
    chain(table, 60, 61, 1.0, 'other', [['python', 'r.py']], env)            # a class this copy does not know
    Proc(table, 50, 'python.exe', ['python.exe', 'status.py'], T0 + 60, 100)
    lock.mkdir()
    (lock / 'owner.txt').write_text(f'holder pid 11 since 2026-10-07 12:00:00 epoch {T0:.0f}\n')
    held = lr.ticket_taken(ticket_for(lr, lock, table, 10, 'probe', owner=11), T0 + 1)
    (lr.queue_dir(lock) / '10.json').write_text(json.dumps(held))
    ticket_for(lr, lock, table, 20, 'gate')
    ticket_for(lr, lock, table, 40, 'probe')
    ticket_for(lr, lock, table, 60, 'night')
    monkeypatch.setattr(lr, 'psutil', FakePsutil(table, 50))
    lines = lr.status(lock, now=T0 + 5 * MIN)
    text = '\n'.join(lines)
    assert 'holder: holder, pid 11, class probe' in text and 'held 5 min' in text
    queue = [ln for ln in lines if ln[:4].strip().rstrip('.').isdigit()]
    assert [ln.split()[2].rstrip(',') for ln in queue] == ['job20', 'job40', 'job60']
    assert 'waiting 4 min' in queue[0] and queue[2].split()[1] == 'night' and 'races' not in text
    aged = [ln for ln in lr.status(lock, now=T0 + 25 * MIN) if 'job40,' in ln]
    assert 'ranks with the gates' in aged[0]


# ------------------------------------------------------------------ real locked_runs on a temporary lock
def _player_or_hold(lr):
    lr2 = _load(SCRIPT, 'locked_run_real')
    return lr2.player_in_front() or lr2.gpu_reset_hold()


def _spawn(args, env, out=None):
    return subprocess.Popen([PY, str(SCRIPT), *args], env=env, creationflags=NO_WINDOW, stdin=subprocess.DEVNULL,
                            stdout=subprocess.DEVNULL, stderr=out or subprocess.DEVNULL)


def _wait(procs, seconds):
    deadline = time.monotonic() + seconds
    while any(p.poll() is None for p in procs) and time.monotonic() < deadline:
        time.sleep(0.2)
    return [p for p in procs if p.poll() is None]


def _kill(procs):
    for p in procs:
        if p.poll() is None:
            try:
                for q in reversed([psutil.Process(p.pid)] + psutil.Process(p.pid).children(recursive=True)):
                    q.kill()
            except psutil.Error:
                pass


def _mark(path, word):
    return [PY, '-c', f'open(r"{path}", "a").write("{word}\\n")']


def test_real_locked_runs_a_later_gate_goes_before_an_earlier_probe(lr, tmp_path):
    if _player_or_hold(lr):
        pytest.skip('a video player is in front, or a GPU reset hold: locked_run would wait')
    lock, log = tmp_path / 'gpu.lock', tmp_path / 'order.txt'
    env = dict(os.environ, LUXACRIS_GPU_LOCK=str(lock))
    procs, go = [], tmp_path / 'go'
    hold = f'import os, time\nwhile not os.path.exists(r"{go}"): time.sleep(0.05)'

    def until(ok, what, seconds=120):           # a locked_run takes 10-20 s to start on a machine at 100 % CPU
        deadline = time.monotonic() + seconds
        while not ok() and time.monotonic() < deadline:
            time.sleep(0.1)
        assert ok(), what

    def queued(name):
        return lambda: any(t.get('name') == name for t in lr.read_tickets(lock).values())
    try:
        procs.append(_spawn(['holder', '--', PY, '-c', hold], env))
        until(lock.exists, 'the holder took no lock')
        procs.append(_spawn(['probe', '--', *_mark(log, 'probe')], env))
        until(queued('probe'), 'the probe wrote no ticket')
        procs.append(_spawn(['--class', 'gate', 'gate', '--', *_mark(log, 'gate')], env))
        until(queued('gate'), 'the gate wrote no ticket')
        go.touch()                              # the holder ends with both waiting
        assert not _wait(procs, 180), 'locked_runs still waiting'
        if _player_or_hold(lr):
            pytest.skip('a video player came to the front meanwhile')
        assert log.read_text().split() == ['gate', 'probe']
        assert all(p.returncode == 0 for p in procs) and not lock.exists()
        assert not list(lr.queue_dir(lock).glob('*.json'))          # every ticket removed
    finally:
        _kill(procs)


def test_status_runs_from_the_command_line(tmp_path):
    env = dict(os.environ, LUXACRIS_GPU_LOCK=str(tmp_path / 'gpu.lock'))
    out = subprocess.run([PY, str(SCRIPT), '--status'], env=env, capture_output=True, text=True, timeout=60,
                         creationflags=NO_WINDOW)
    assert out.returncode == 0, out.stderr
    assert 'holder: none' in out.stdout and 'queue: empty' in out.stdout


def test_an_unknown_class_is_refused(tmp_path):
    env = dict(os.environ, LUXACRIS_GPU_LOCK=str(tmp_path / 'gpu.lock'))
    out = subprocess.run([PY, str(SCRIPT), '--class', 'urgent', 'x', '--', PY, '-c', 'pass'], env=env,
                         capture_output=True, text=True, timeout=60, creationflags=NO_WINDOW)
    assert out.returncode != 0 and 'one of gate, probe' in out.stderr
    assert not (tmp_path / 'gpu.lock').exists()


def test_a_ticket_whose_process_cannot_be_read_is_kept(lr, tmp_path, monkeypatch):
    """Access denied is no proof of an exit: such a ticket is neither ignored nor pruned."""
    class Denied:
        AccessDenied, Error, NoSuchProcess = psutil.AccessDenied, psutil.Error, psutil.NoSuchProcess

        def Process(self, pid=None):
            raise psutil.AccessDenied(pid)

        def pid_exists(self, pid):
            return True
    lock = tmp_path / 'gpu.lock'
    t = lr.make_ticket('elevated', 'probe', 'locked_run', 4242, T0, T0, T0)
    lr.queue_dir(lock).mkdir()
    (lr.queue_dir(lock) / '4242.json').write_text(json.dumps(t))
    monkeypatch.setattr(lr, 'psutil', Denied())
    assert set(lr.read_tickets(lock)) == {4242}
    lr._prune(lr.queue_dir(lock), keep=1)
    assert (lr.queue_dir(lock) / '4242.json').exists()


def test_one_parent_map_per_look_gives_psutils_answers(lr, tmp_path):
    """_ppid_map (one system call per look) finds the same parents, chain and owner tree as psutil's own
    per-process walk, on real processes: a venv launcher and its interpreter still count as one chain."""
    ppids = lr._ppid_map()
    if ppids is None:
        pytest.skip("this psutil has no process-parent map: the per-process walk is used")
    me = psutil.Process()
    assert lr._ancestors(me, ppids) == lr._ancestors(me) == {q.pid for q in me.parents()}
    lock = tmp_path / 'gpu.lock'
    lock.mkdir()
    (lock / 'owner.txt').write_text(f'held by this test pid {os.getpid()} since now epoch {time.time():.0f}\n')
    env = dict(os.environ, LUXACRIS_GPU_LOCK=str(lock))
    waiter = _spawn(['waiter', '--', PY, '-c', 'pass'], env)
    try:
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline and not lr.read_tickets(lock):
            time.sleep(0.1)

        def live():                       # psutil's own answers, per process
            return (lr._owner_skip(lock), lr._descendants(me), {q.pid for q in me.children(recursive=True)})
        # The waiter's looks start children of its own (wevtutil for the GPU-reset hold, PowerShell for the
        # media sessions while a browser is in front, each with a conhost): one that starts or ends between
        # the map and psutil's walk made the two differ (2 of 10 runs). The map is compared
        # with a look during which the tree did not change: psutil's answers before and after it agree.
        for _ in range(100):
            before = live()
            ppids = lr._ppid_map()
            fast = (lr._owner_skip(lock, ppids), lr._descendants(me, ppids))
            slow = live()
            if slow == before:
                break
            time.sleep(0.05)
        else:
            pytest.fail(f'the process tree changed during each of 100 looks: {before} -> {slow}')
        assert fast[0] == slow[0] and waiter.pid in fast[0]
        assert fast[1] == slow[1] == slow[2]
        ticket = next(iter(lr.read_tickets(lock).values()))      # written by the waiter's real interpreter
        q = psutil.Process(ticket['owner_pid'])
        assert lr._chain_top(q, ppids).pid == lr._chain_top(q).pid == ticket['pid'] == waiter.pid
        # a parent pid now held by a younger process is no parent (psutil's rule)
        assert lr._parent(me, {me.pid: waiter.pid}) is None
    finally:
        _kill([waiter])
