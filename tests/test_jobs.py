# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""scripts/jobs: the in-process GPU lock (gpulock.py) and the Job object (winjob.py). Nothing here takes the real
GPU lock: every lock lives in tmp_path, and player detection and the first-come check are stubbed. Every child runs
without a window (CREATE_NO_WINDOW)."""
import os
import re
import subprocess
import sys
import threading
import time
from types import SimpleNamespace

import psutil
import pytest

pytestmark = pytest.mark.skipif(sys.platform != 'win32', reason='Job objects and Win32 counters')

from scripts.jobs import gpulock as GL  # noqa: E402

PY = sys.executable
NO_WINDOW = 0x08000000


# ------------------------------------------------------------------ gpulock.py
LR = SimpleNamespace()


@pytest.fixture
def lock(tmp_path, monkeypatch):
    """A lock in tmp_path, no player in front, nobody waiting before us (LR's stubs)."""
    LR.player_in_front, LR._older_waiter = (lambda: False), (lambda since=None, lock=None, cls=None: False)
    LR.gpu_reset_hold, LR.gpu_resets_since = (lambda: ''), (lambda t0, then=None: [])
    monkeypatch.setattr(GL, '_lr', lambda: LR)
    return tmp_path / 'gpu-bench.lock'


def _hold(path, pid, since='2026-10-03 12:00:00', age=0.0):
    path.mkdir()
    (path / 'owner.txt').write_text(f'other pid {pid} since {since}\n')
    if age:
        t = time.time() - age
        os.utime(path, (t, t))


def _dead_pid():
    p = subprocess.Popen([PY, '-c', 'pass'], creationflags=NO_WINDOW)
    p.wait()
    return p.pid


def _now():
    return time.strftime('%Y-%m-%d %H:%M:%S')


def test_take_and_release_write_locked_runs_owner_format(lock):
    with GL.gpu_lock('job timing', lock=lock, poll=0.01):
        text = (lock / 'owner.txt').read_text()
        assert text.startswith(f'job timing pid {os.getpid()} since ')
    assert not lock.exists()


def test_the_reset_hold_is_waited_for_without_the_player_pause(lock, monkeypatch):
    """test_tiers' routine passes take their lock with wait_player=False, which skipped the 10-min hold after a
    display-driver timeout too (_acquire): the hold is its own switch now (wait_reset)."""
    holds = iter(['display driver reset (GPU timeout) at 02:27: GPU work waits until 02:38'] * 2 + [''] * 9)
    monkeypatch.setattr(LR, 'gpu_reset_hold', lambda: next(holds))
    monkeypatch.setattr(LR, 'player_in_front', lambda: pytest.fail('wait_player=False asks for no player'))
    said = []
    with GL.gpu_lock('routine', lock=lock, poll=0.01, wait_player=False, log=said.append):
        assert GL.mine(lock)
    assert sum('waiting: display driver reset' in s for s in said) == 1 and next(holds) == ''
    monkeypatch.setattr(LR, 'gpu_reset_hold', lambda: pytest.fail('wait_reset=False reads no hold'))
    with GL.gpu_lock('routine', lock=lock, poll=0.01, wait_player=False, wait_reset=False, log=said.append):
        assert GL.mine(lock)


def test_a_timeout_while_an_in_process_holder_held_the_lock_is_a_failure(lock, monkeypatch):
    """Nothing pauses an in-process holder's body: a display-driver timeout since it took the lock makes
    the body's end raise GpuTimeout, after the lock is released. The resets are read from when it took the lock."""
    asked, said = [], []
    monkeypatch.setattr(LR, 'gpu_resets_since', lambda t0, then=None: asked.append(t0) or [t0 - t0 % 60])
    began = time.time()
    with pytest.raises(GL.GpuTimeout, match='display driver reset'):
        with GL.gpu_lock('display-probe', lock=lock, poll=0.01, log=said.append):
            assert GL.mine(lock)
    assert not lock.exists() and asked[0] >= began and any('reported as a failure' in s for s in said)
    with pytest.raises(GL.GpuTimeout):                                  # whatever its class
        with GL.gpu_lock('gate', lock=lock, poll=0.01, cls='gate', log=said.append):
            pass
    asked.clear()
    with GL.gpu_lock('routine', lock=lock, poll=0.01, reset_fails=False, log=said.append):
        pass
    assert asked == [], 'reset_fails=False reads nothing'
    with pytest.raises(ValueError, match='its own'):                    # the body's own error wins, unread
        with GL.gpu_lock('x', lock=lock, poll=0.01, log=said.append):
            raise ValueError('its own')
    assert asked == [] and not lock.exists()
    for none in ([], None):                                             # none, or an unreadable log: no failure
        monkeypatch.setattr(LR, 'gpu_resets_since', lambda t0, then=None, none=none: none)
        with GL.gpu_lock('x', lock=lock, poll=0.01, log=said.append):
            pass


def test_a_live_owner_keeps_the_lock_however_old(lock):
    owner = subprocess.Popen([PY, '-c', 'import time; time.sleep(30)'], creationflags=NO_WINDOW)
    try:
        _hold(lock, owner.pid, since=_now(), age=7200)
        with pytest.raises(TimeoutError):
            with GL.gpu_lock('x', lock=lock, poll=0.05, timeout=0.3, log=lambda m: None):
                pass
        assert (lock / 'owner.txt').read_text().startswith('other pid')
    finally:
        owner.kill()


def test_a_dead_owners_lock_is_cleared_after_a_minute_only(lock):
    pid = _dead_pid()
    _hold(lock, pid, age=10)
    with pytest.raises(TimeoutError):
        with GL.gpu_lock('x', lock=lock, poll=0.05, timeout=0.2, log=lambda m: None):
            pass
    os.utime(lock, (time.time() - 120, time.time() - 120))
    said = []
    with GL.gpu_lock('x', lock=lock, poll=0.05, timeout=2, log=said.append):
        assert GL.mine(lock)
    assert any('has exited' in s for s in said)


def test_a_reused_pid_is_not_the_owner(lock):
    """The pid in owner.txt now belongs to a process started after the lock was taken."""
    _hold(lock, os.getpid(), since='2020-01-01 00:00:00', age=120)
    with GL.gpu_lock('x', lock=lock, poll=0.05, timeout=2, log=lambda m: None):
        assert 'pid' in (lock / 'owner.txt').read_text() and GL.mine(lock)


def test_a_lock_without_an_owner_is_cleared_after_30_minutes(lock):
    lock.mkdir()
    assert GL.stale(lock) == ''
    assert GL.stale(lock, now=time.time() + 1801).startswith('no owner')


def test_a_lock_held_by_an_ancestor_is_used_and_left_alone(lock):
    _hold(lock, psutil.Process().parent().pid, since=_now())
    with GL.gpu_lock('nested', lock=lock, poll=0.01):
        pass
    assert (lock / 'owner.txt').exists()
    assert not GL.busy(lock)


def test_release_never_removes_another_owners_lock(lock):
    _hold(lock, 4, since=_now())
    assert not GL.release(lock)
    assert lock.exists() and GL.busy(lock)


def test_the_taker_waits_for_the_player_and_for_older_waiters(lock):
    calls = {'player': 0, 'older': 0}

    def player():
        calls['player'] += 1
        return calls['player'] < 3

    def older(since=None, lock=None, cls=None):
        calls['older'] += 1
        calls['since'], calls['cls'] = since, cls
        return calls['older'] < 3
    LR.player_in_front, LR._older_waiter = player, older
    said, began = [], time.time()
    with GL.gpu_lock('x', lock=lock, poll=0.01, log=said.append, cls='gate'):
        pass
    since = calls.pop('since')
    # the taker waits by its own class, also where its ticket could not be written (locked_run.waiters_ahead)
    assert calls.pop('cls') == 'gate'
    assert calls == {'player': 5, 'older': 3}
    assert any('player' in s for s in said) and any('ahead of this one in the queue' in s for s in said)
    # first come, first served against the time this call began to wait, not this process's start
    assert began <= since <= began + 1


def test_a_job_name_that_reads_pid_and_a_number_is_still_owned_by_its_process(lock):
    """owner.txt starts with the free-text name: 'rapid 4k' holds 'pid 4'. The owner is the pid before ' since',
    and the name is written 'rapid-4k', so a reader that takes the line's first 'pid N' finds this process too."""
    with GL.gpu_lock('rapid 4k timing', lock=lock, poll=0.01):
        text = (lock / 'owner.txt').read_text()
        assert GL.owner(lock)[0] == os.getpid() and GL.mine(lock)
        assert int(re.search(r'pid (\d+)', text).group(1)) == os.getpid()
        assert not GL.stale(lock, now=time.time() + 3600)
    assert not lock.exists()                              # released: it was this process's
    line = f'stupid 4 pid {os.getpid()} since 2026-10-03 12:00:00 epoch {time.time():.0f}\n'   # an older writer
    assert GL.owner(text=line)[0] == os.getpid()


def test_a_lock_this_process_left_behind_is_cleared_by_its_next_gpu_lock(lock):
    """A release Windows did not complete leaves a lock owned by this live process: its next gpu_lock clears it
    at once instead of waiting for itself for ever."""
    lock.mkdir()
    (lock / 'owner.txt').write_text(GL._locked_run().owner_line('first'))
    said = []
    with GL.gpu_lock('second', lock=lock, poll=0.01, timeout=2, log=said.append):
        assert (lock / 'owner.txt').read_text().startswith('second pid')
    assert any('left behind by this process' in s for s in said)


def test_gpu_lock_stops_on_a_folder_that_is_no_lock_and_removes_nothing(lock):
    """A lock switch naming a data folder: never stale, and gpu_lock raises NotALock (a RuntimeError) instead of
    clearing it after 30 min without an owner, which deleted its files; a poller (busy()) stops on it too, rather
    than wait for ever."""
    lock.mkdir()
    (lock / 'result.json').write_text('kept')
    old = time.time() - GL.UNKNOWN_AFTER - 60
    os.utime(lock, (old, old))
    assert GL.stale(lock) == ''
    with pytest.raises(GL.NotALock, match=r'is no lock \(a folder holding result\.json\)'):
        GL.busy(lock)
    with pytest.raises(RuntimeError, match='is no lock'):               # not a wait: a TimeoutError after 1 s
        with GL.gpu_lock('t', poll=0.01, lock=lock, timeout=1):
            pass
    assert (lock / 'result.json').read_text() == 'kept' and not (lock / 'claim').exists()


def test_held_here_is_a_hold_of_this_thread(lock):
    """For a caller that may already hold the lock (gpu_lock does not nest): this thread's hold only."""
    assert not GL.held_here(lock)
    with GL.gpu_lock('t', poll=0, lock=lock):
        assert GL.held_here(lock)
        other = []
        t = threading.Thread(target=lambda: other.append(GL.held_here(lock)))
        t.start()
        t.join()
        assert other == [False]
    assert not GL.held_here(lock)


def test_gpu_lock_does_not_nest_in_one_thread(lock):
    with GL.gpu_lock('outer', lock=lock, poll=0.01):
        with pytest.raises(RuntimeError, match='does not nest'):
            with GL.gpu_lock('inner', lock=lock, poll=0.01, timeout=1):
                pass
        assert GL.mine(lock)
    assert not lock.exists()


def test_the_sweep_puts_descendants_outside_the_job_into_it(tmp_path):
    """A Store interpreter's children start outside the Job object: the sweep adopts each new descendant once (with
    its creation time, so a reused pid is not taken), and leaves the ones the job already has."""
    from scripts.jobs import winjob
    pid_file = tmp_path / 'child.pid'
    root = subprocess.Popen([PY, '-c', 'import os, subprocess, sys, time\n'
                             'p = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"], '
                             f'creationflags={NO_WINDOW})\n'
                             f'open({str(pid_file)!r}, "w").write(str(p.pid))\ntime.sleep(30)\n'],
                            creationflags=NO_WINDOW)
    try:
        deadline = time.monotonic() + 20
        while True:
            pid = pid_file.read_text() if pid_file.is_file() else None
            if pid and pid.isdigit():
                break
            if root.poll() is not None or time.monotonic() >= deadline:
                pytest.fail(f'{pid_file} did not contain a child PID: {pid!r}')
            time.sleep(0.05)
        child = int(pid)
        adopted = []
        job = SimpleNamespace(pids=lambda: [root.pid], adopt=lambda pid, t: adopted.append((pid, t)) or True)
        tree = winjob.Tree(root.pid, job)
        tree.sweep()
        tree.sweep()
        assert child in [pid for pid, _ in adopted] and root.pid not in [pid for pid, _ in adopted]
        placed = [q.pid for q in psutil.Process(root.pid).children() if winjob.packaged(q.pid)]   # its interpreter
        assert not set(placed) & {pid for pid, _ in adopted}
        assert len(adopted) == len({pid for pid, _ in adopted})          # once each
        assert dict(adopted)[child] == psutil.Process(child).create_time()
    finally:
        try:
            parent = psutil.Process(root.pid)
            family = parent.children(recursive=True) + [parent]
        except psutil.NoSuchProcess:
            family = []
        for p in family:
            try:
                p.kill()
            except psutil.Error:
                pass
        root.wait(10)


def test_a_process_older_than_its_parents_pid_holder_is_not_the_jobs():
    """A process whose parent has exited keeps that parent's pid; when a process of the job gets the pid, the
    process (and what it started) is not the job's, though it started after the job's root: psutil's
    children(recursive=True) takes it in, winjob.descendants does not."""
    from scripts.jobs import winjob

    class Proc:
        def __init__(self, pid, ppid, born, running=True):
            self.pid, self.ppid, self.born, self.running = pid, ppid, born, running

        def create_time(self):
            return self.born

        def is_running(self):
            return self.running

        def children(self):                 # by parent links alone, as Windows keeps them
            return [p for p in table if p.ppid == self.pid]
    table = [Proc(10, 1, 100.0), Proc(20, 10, 110.0), Proc(40, 20, 120.0),     # the job: root, a child, its child
             Proc(41, 40, 120.0),                            # started in the same tick as its parent
             Proc(30, 20, 105.0), Proc(31, 30, 106.0)]       # a browser whose parent, gone, had pid 20, and its child
    fake = SimpleNamespace(Error=psutil.Error, NoSuchProcess=psutil.NoSuchProcess)
    assert sorted(p.pid for p in winjob.descendants(fake, table[0])) == [20, 40, 41]
    with pytest.raises(psutil.NoSuchProcess):
        winjob.descendants(fake, Proc(10, 1, 100.0, running=False))
    # What cannot be read: a parent's start once it was taken in (its children judged against root's), a child's
    # start or a parent's children (left out), root's children (root gone meanwhile: raised); a child listed twice
    # counts once.
    class Broken(Proc):
        def __init__(self, pid, ppid, born, fails=()):
            super().__init__(pid, ppid, born)
            self.fails = fails

        def create_time(self):
            self.reads = getattr(self, 'reads', 0) + 1
            if 'born' in self.fails or ('born later' in self.fails and self.reads > 1):
                raise psutil.AccessDenied(self.pid)
            return self.born

        def children(self):
            if 'children' in self.fails:
                raise psutil.NoSuchProcess(self.pid)
            found = [p for p in table if p.ppid == self.pid]
            return found + found[:1]
    table = [Broken(10, 1, 100.0), Broken(20, 10, 110.0, fails=('born later',)), Broken(21, 20, 101.0),
             Broken(22, 20, 99.0), Broken(30, 10, 111.0, fails=('children',)), Broken(31, 30, 112.0),
             Broken(40, 10, 113.0), Broken(41, 40, 114.0, fails=('born',))]
    assert sorted(p.pid for p in winjob.descendants(fake, table[0])) == [20, 21, 30, 40]
    table[0].fails = ('children',)
    with pytest.raises(psutil.NoSuchProcess):
        winjob.descendants(fake, table[0])
    # a real tree, from psutil's map: this process's own children
    child = subprocess.Popen([PY, '-c', 'import time; time.sleep(30)'], creationflags=NO_WINDOW)
    try:
        assert child.pid in [p.pid for p in winjob.descendants(psutil, psutil.Process())]
    finally:
        child.kill()
        child.wait(10)


def _kernel(package_error, image, opens=True):
    """A stand-in kernel32 for winjob.packaged: GetPackageFullName returns package_error, the image is image."""
    def open_process(access, inherit, pid):
        return 5 if opens else 0

    def image_name(handle, flags, buf, size):
        buf.value = image
        return 1
    return SimpleNamespace(OpenProcess=open_process, GetPackageFullName=lambda handle, size, buf: package_error,
                           QueryFullProcessImageNameW=image_name, CloseHandle=lambda handle: 1)


def test_a_process_is_packaged_by_its_package_or_by_its_windowsapps_image():
    """Each half alone: GetPackageFullName finding a package (ERROR_INSUFFICIENT_BUFFER, 122), or an image under
    a WindowsApps folder with no package found; neither, or a process that cannot be opened, is not packaged."""
    from scripts.jobs import winjob
    none = winjob.APPMODEL_ERROR_NO_PACKAGE
    store = 'C:\\Program Files\\WindowsApps\\PythonSoftwareFoundation.Python.3.12_x\\python3.12.exe'
    assert winjob.packaged(1, _kernel(122, 'C:\\Tools\\app.exe'))           # the package API alone
    assert winjob.packaged(1, _kernel(none, store))                          # the image path alone
    assert not winjob.packaged(1, _kernel(none, 'C:\\Windows\\System32\\cmd.exe'))
    assert not winjob.packaged(1, _kernel(122, store, opens=False))


def test_sweeping_while_a_venv_python_starts_never_breaks_its_start():
    """A venv's python.exe puts its interpreter in a Job object of its own: moving the interpreter into the
    wrapper's job while it starts made the launcher fail ("Unable to create process", exit 101), most starts when
    swept in a tight loop."""
    from scripts.jobs import winjob
    codes = []
    for _ in range(8):
        child, job, why = winjob.start([PY, '-c', 'import time; time.sleep(0.2)'], creationflags=NO_WINDOW)
        tree = winjob.Tree(child.pid, job)
        while child.poll() is None:
            tree.sweep()
        codes.append(child.returncode)
        if job:
            job.close()
    assert codes == [0] * 8


def _two_holders(lock, first, second, rounds=15):
    """Two threads take the lock in turn through first and second (gpulock modules); how often both were inside."""
    inside, overlaps, said = [0], [0], []

    def worker(module, n):
        for _ in range(rounds):
            with module.gpu_lock(f't{n}', lock=lock, poll=0.002, log=said.append, wait_player=False, fifo=False,
                                 wait_reset=False, reset_fails=False, timeout=30):
                inside[0] += 1
                overlaps[0] += inside[0] > 1
                time.sleep(0.01)
                inside[0] -= 1
    threads = [threading.Thread(target=worker, args=(m, n)) for n, m in enumerate((first, second))]
    for t in threads:
        t.start()
    for t in threads:
        t.join(60)
    return overlaps[0], [s for s in said if 'cleared' in s]


def test_two_threads_of_one_process_never_hold_the_lock_together(lock, monkeypatch):
    """Between taking the lock and recording the hold (and between dropping the record and removing the lock) a
    thread owns a lock no hold of this process names: another thread must wait, not clear it as left behind."""
    real = GL.try_take

    def slow_take(name, lock=None):
        took = real(name, lock)
        if took:
            time.sleep(0.03)                # the moment before the hold is recorded, made long
        return took
    monkeypatch.setattr(GL, 'try_take', slow_take)
    assert _two_holders(lock, GL, GL) == (0, [])
    assert not lock.exists()


def test_two_copies_of_gpulock_in_one_process_see_each_others_holds(lock, monkeypatch):
    """A copy a script loads by path and one imported by name share the holds: the state lives on the
    one shared locked_run module."""
    import importlib.util
    spec = importlib.util.spec_from_file_location('gpulock_second_copy', GL.__file__)
    copy = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(copy)
    assert copy is not GL and copy._HELD is GL._HELD and copy._TAKING is GL._TAKING
    monkeypatch.setattr(copy, '_lr', lambda: LR)
    real = copy.try_take

    def slow_take(name, lock=None):
        took = real(name, lock)
        if took:
            time.sleep(0.03)
        return took
    monkeypatch.setattr(copy, 'try_take', slow_take)
    assert _two_holders(lock, GL, copy) == (0, [])
    assert not lock.exists()


def test_a_release_that_does_not_complete_is_said_and_tried_again(lock, monkeypatch):
    """A scanner holds a file of the lock open past remove_lock's retries: said, and removed in the background
    once it can be, so other jobs do not wait for this process to exit."""
    real, go, removed = GL.release, threading.Event(), threading.Event()
    monkeypatch.setattr(GL, 'release', lambda lock: go.is_set() and real(lock))
    monkeypatch.setattr(GL, 'RELEASE_RETRY', 0.05)
    said = []

    def log(message):
        said.append((message, lock.exists(), threading.current_thread()))
        if 'is removed' in message:
            removed.set()

    try:
        with GL.gpu_lock('x', lock=lock, poll=0.01, log=log):
            pass
        assert lock.exists() and not removed.is_set(), said
        warnings = [(held, thread) for msg, held, thread in said if 'could not be removed' in msg]
        expected = [(True, threading.current_thread())]
        assert warnings == expected, f'expected the release warning on the caller: {said}'
    finally:
        go.set()
    assert removed.wait(5), f'missing removal message: {said}'
    assert not lock.exists(), said
    successes = [(held, thread) for msg, held, thread in said if 'is removed' in msg]
    assert len(successes) == 1, said
    held, thread = successes[0]
    assert not held and thread is not threading.current_thread(), said


def test_a_slow_reset_check_allows_the_background_release_to_finish(lock, monkeypatch):
    checking, removed = threading.Event(), threading.Event()
    real, said = GL.release, []
    monkeypatch.setattr(GL, 'release', lambda lock: checking.is_set() and real(lock))
    monkeypatch.setattr(GL, 'RELEASE_RETRY', 0.01)

    def log(message):
        said.append(message)
        if 'is removed' in message:
            removed.set()

    def read_resets(taken, then):
        checking.set()
        assert removed.wait(5), f'missing removal message during the reset check: {said}'
        return []

    monkeypatch.setattr(LR, 'gpu_resets_since', read_resets)
    with GL.gpu_lock('x', lock=lock, poll=0.01, log=log):
        pass
    assert checking.is_set() and not lock.exists(), said


def test_busy_is_false_for_a_lock_that_may_be_cleared(lock):
    """A GPU job pausing while busy() would otherwise wait for a crashed job's lock until some taker clears it."""
    _hold(lock, _dead_pid(), since=_now(), age=120)
    assert not GL.busy(lock)
    owner = subprocess.Popen([PY, '-c', 'import time; time.sleep(30)'], creationflags=NO_WINDOW)
    try:
        (lock / 'owner.txt').write_text(f'other pid {owner.pid} since {_now()}\n')
        assert GL.busy(lock)
    finally:
        owner.kill()


def test_release_never_raises_while_a_waiter_holds_the_owner_file(lock, monkeypatch):
    _hold(lock, os.getpid(), since=_now())

    def busy(self, *a, **k):
        raise PermissionError(32, 'The process cannot access the file because it is being used by another process')
    monkeypatch.setattr(type(lock), 'unlink', busy)
    remove = GL._locked_run().remove_lock
    monkeypatch.setattr(remove, '__defaults__', (None, 20, 0))     # 20 tries without the 50 ms waits
    assert GL.release(lock) is False                      # retried, then left; no exception
