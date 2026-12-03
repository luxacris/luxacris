# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""The I/O guard (scripts/io_guard.py): it pauses disk jobs while a video player is in front, and runs them at low priority."""
import importlib.util
import os
import subprocess
import sys
from pathlib import Path

import pytest

from job_children import orphan_job, pid_text

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / 'scripts'
pytestmark = pytest.mark.skipif(sys.platform != 'win32', reason='Windows only')


def load(name, path):
    sys.path.insert(0, str(Path(path).parent))
    try:
        spec = importlib.util.spec_from_file_location(name, path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module
    finally:
        sys.path.remove(str(Path(path).parent))


@pytest.fixture(scope='module')
def guard():
    return load('io_guard_under_test', SCRIPTS / 'io_guard.py')


def _counter(tmp_path):
    out = tmp_path / 'count.txt'
    code = ('import time, sys\nn = 0\nwhile n < 160:\n    n += 1\n'
            f'    open({str(out)!r}, "w").write(str(n))\n    time.sleep(0.01)\n')
    return [sys.executable, '-c', code], out


def test_the_job_is_suspended_while_a_player_is_in_front_and_resumes_after(guard, tmp_path, monkeypatch):
    monkeypatch.setattr(guard, 'POLL', 0.1)
    monkeypatch.setattr(guard, 'RESUME_AFTER', 0.3)
    cmd, out = _counter(tmp_path)
    seen, playing = {}, []

    def count():
        try:
            return int(out.read_text() or 0)
        except (OSError, ValueError):            # not written yet, or being written
            return None

    def front():
        """A player comes to the front once the child is counting, stays for 7 polls and leaves:
        steered by the child's progress and the guard's polls, not the clock (windows of wall-clock
        time missed the child at full CPU load)."""
        if 'b' in seen:
            return False                         # the player has left
        if not playing and (count() or 0) < 20:
            return False                         # the child is not counting yet
        playing.append(1)                        # the guard pauses the tree after the first True
        if len(playing) == 2:
            seen['a'] = count()
        elif len(playing) == 7:
            seen['b'] = count()                  # 5 polls later: about 50 counts if it still ran
        return True

    assert guard.run(cmd, 'test', front=front) == 0
    assert seen['a'] is not None and seen['a'] < 160 and seen['a'] == seen['b'], 'the child kept running while a player was in front'
    assert int(out.read_text()) == 160, 'the child did not finish after the player left'


def test_children_get_below_normal_priority_and_very_low_io_on_their_cpus(guard):
    import psutil
    p = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(5)'])
    try:
        proc = psutil.Process(p.pid)
        proc.cpu_affinity(list(range(psutil.cpu_count())))      # whatever CPUs this test runs on
        guard.calm([proc])
        assert proc.nice() == psutil.BELOW_NORMAL_PRIORITY_CLASS
        assert proc.cpu_affinity() == list(range(psutil.cpu_count()))   # every CPU it had, no cap
        assert proc.ionice() == psutil.IOPRIO_VERYLOW
        n = psutil.cpu_count()
        if n >= 4:
            guard.calm([proc], guard.parse_cpus(f'{n - 3}-{n - 1}'))
            assert proc.cpu_affinity() == [n - 3, n - 2, n - 1]
            guard.calm([proc], guard.parse_cpus('0-1'))
            assert proc.cpu_affinity() == [0, 1]
    finally:
        p.kill()
        p.wait()


def test_a_narrower_cpu_set_is_kept_never_widened(guard):
    """A process on fewer CPUs (inherited, or set by itself) keeps them: with no --cpus, and within --cpus; a
    process with a CPU outside --cpus is put on --cpus."""
    import psutil
    n = psutil.cpu_count()
    if n < 4:
        pytest.skip('fewer than 4 CPUs')
    p = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(5)'])
    try:
        proc = psutil.Process(p.pid)
        proc.cpu_affinity([0, 1])
        guard.calm([proc])
        assert proc.cpu_affinity() == [0, 1]
        guard.calm([proc], guard.parse_cpus('0-3'))
        assert proc.cpu_affinity() == [0, 1]
        guard.calm([proc], guard.parse_cpus('1-3'))
        assert proc.cpu_affinity() == [1, 2, 3]
        assert proc.nice() == psutil.BELOW_NORMAL_PRIORITY_CLASS and proc.ionice() == psutil.IOPRIO_VERYLOW
    finally:
        p.kill()
        p.wait()


def _guarded_cpus(tmp_path, caller, opts, then='narrow'):
    """The CPUs of a job io_guard.py's main runs (no player check, POLL 0.1 s), started from a process on `caller`:
    after a few polls, then after the job put itself on its first CPU (`then` 'narrow') and 0.6 s more, or on every
    CPU ('widen') until the guard put it back (30 s at most: its poll may come late under load)."""
    import json
    out = tmp_path / f'cpus-{then}.json'
    job = tmp_path / f'job-{then}.py'
    step, wait = ('first[:1]', 0.6) if then == 'narrow' else ('list(range(psutil.cpu_count()))', 30)
    job.write_text('import json, sys, time, psutil\n'
                   'me = psutil.Process()\ntime.sleep(0.6)\nfirst = me.cpu_affinity()\n'
                   f'me.cpu_affinity({step})\nend = time.monotonic() + {wait}\n'
                   f'while me.cpu_affinity() == {step} and time.monotonic() < end:\n    time.sleep(0.01)\n'
                   f'open({str(out)!r}, "w").write(json.dumps([first, me.cpu_affinity()]))\n')
    code = (f'import functools, sys, psutil; sys.path.insert(0, {str(SCRIPTS)!r}); import io_guard; '
            f'io_guard.POLL = 0.1; psutil.Process().cpu_affinity({caller!r}); '
            f'io_guard.run = functools.partial(io_guard.run, front=lambda: False); '
            f'sys.argv = ["io_guard.py", "t", *{opts!r}, "--", sys.executable, {str(job)!r}]; '
            f'sys.exit(io_guard.main())')
    p = subprocess.Popen([sys.executable, '-c', code], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, creationflags=0x08000000)
    try:
        assert p.wait(timeout=60) == 0
    finally:
        if p.poll() is None:
            p.kill()
    return json.loads(out.read_text())


def test_a_guard_started_on_fewer_cpus_keeps_them_for_its_job(guard, tmp_path):
    """With no --cpus the job runs on the CPUs its caller had (a narrowed caller): a narrower set the job gives
    itself stays through the polls, and a job that takes every CPU is put back on the caller's."""
    import psutil
    if psutil.cpu_count() < 4:
        pytest.skip('fewer than 4 CPUs')
    assert _guarded_cpus(tmp_path, [2, 3], []) == [[2, 3], [2]]
    assert _guarded_cpus(tmp_path, [2, 3], [], then='widen') == [[2, 3], [2, 3]]


def test_cpus_given_to_the_guard_are_its_jobs_even_beyond_its_callers(guard, tmp_path):
    """--cpus is taken as given, a set wider than the caller's too; the job's own narrower set still stays, and a
    job that takes every CPU is put back on --cpus."""
    import psutil
    if psutil.cpu_count() < 4:
        pytest.skip('fewer than 4 CPUs')
    assert _guarded_cpus(tmp_path, [3], ['--cpus', '1-3']) == [[1, 2, 3], [1]]
    assert _guarded_cpus(tmp_path, [3], ['--cpus', '1-3'], then='widen') == [[1, 2, 3], [1, 2, 3]]


def test_a_cpu_set_may_be_any_of_the_machines_cpus(guard):
    import psutil
    n = psutil.cpu_count()
    assert guard.parse_cpus('0-1') == [0, 1]
    assert guard.parse_cpus(f'{n - 1},0') == [0, n - 1]
    for bad in (f'0-{n}', f'{n}'):
        with pytest.raises(SystemExit):
            guard.parse_cpus(bad)


def test_the_guarded_job_never_gets_a_console_window(guard, monkeypatch):
    """A console child of a windowless parent would get a new, visible console (DETACHED_PROCESS did)."""
    seen = {}

    class Stop(Exception):
        pass

    def popen(cmd, creationflags=0, **kw):
        seen['flags'] = creationflags
        raise Stop

    monkeypatch.setattr(guard.subprocess, 'Popen', popen)
    with pytest.raises(Stop):
        guard.run(['x'], 'test')
    assert seen['flags'] & 0x08000000, 'CREATE_NO_WINDOW missing'
    assert not seen['flags'] & 0x00000008, 'DETACHED_PROCESS gives console children a window'


def test_the_guarded_jobs_output_reaches_the_guards_output(tmp_path):
    """CREATE_NO_WINDOW gives the job its own (hidden) console: its output must still reach a log. The
    guard runs in its own process (as io_guard.py does) with no player check, so a video player in front
    cannot suspend the job and hang the test; on a timeout the whole tree is killed."""
    import psutil
    log = tmp_path / 'log.txt'
    job = tmp_path / 'job.py'
    job.write_text('print("hello from the job")\n')
    code = (f'import sys; sys.path.insert(0, {str(SCRIPTS)!r}); import io_guard; io_guard.POLL = 0.1; '
            f'sys.exit(io_guard.run([sys.executable, {str(job)!r}], "t", front=lambda: False))')
    with open(log, 'w') as out:
        p = subprocess.Popen([sys.executable, '-c', code], stdout=out, stderr=subprocess.STDOUT,
                             stdin=subprocess.DEVNULL, creationflags=0x08000000)
        try:
            assert p.wait(timeout=60) == 0
        finally:
            if p.poll() is None:
                procs = psutil.Process(p.pid).children(recursive=True) + [psutil.Process(p.pid)]
                for q in procs:
                    try:
                        q.resume()
                        q.kill()
                    except psutil.Error:
                        pass
    assert 'hello from the job' in log.read_text()


def _gone(pid, wait=10.0):
    import time
    import psutil
    deadline = time.monotonic() + wait
    while time.monotonic() < deadline:
        try:
            if psutil.Process(pid).status() == psutil.STATUS_ZOMBIE:
                return True
        except psutil.NoSuchProcess:
            return True
        time.sleep(0.05)
    return False


def test_ctrl_c_ends_the_job_it_never_reaches(guard, tmp_path, monkeypatch):
    """The job has its own hidden console, so the user's Ctrl+C reaches only the guard: the guard ends the job's
    tree, instead of waiting for it and leaving it running unguarded on a second Ctrl+C."""
    import time
    monkeypatch.setattr(guard, 'POLL', 0.05)
    pid_file = tmp_path / 'pid'
    cmd = [sys.executable, '-c', f'import os, time; open({str(pid_file)!r}, "w").write(str(os.getpid())); '
                                 'time.sleep(60)']

    def front():
        if (pid_text(pid_file) or '').isdigit() or time.monotonic() - t0 >= 20:
            raise KeyboardInterrupt
        return False
    t0 = time.monotonic()
    with pytest.raises(KeyboardInterrupt):
        guard.run(cmd, 'test', front=front)
        pytest.fail(f'job exited before Ctrl+C: {pid_file} held {pid_text(pid_file)!r}')
    pid = pid_text(pid_file)
    assert pid and pid.isdigit(), f'{pid_file} did not contain a PID: {pid!r}'
    assert time.monotonic() - t0 < 30, 'the guard waited for the job'
    assert _gone(int(pid)), 'the job runs on'


def test_a_worker_whose_parent_exited_ends_with_the_job(guard, tmp_path, monkeypatch, capsys):
    """A launcher that starts a worker and exits leaves it without a parent: the worker is the job's (its Job
    object, or seen in its tree), and the guard ends it when the job's command has exited (it would run on,
    unpaused)."""
    monkeypatch.setattr(guard, 'POLL', 0.05)
    pid_file = tmp_path / 'worker.pid'
    code = guard.run(orphan_job(pid_file), 'test', front=lambda: False)
    assert code == 0, f'orphan launcher exited {code}: {pid_file} held {pid_text(pid_file)!r}'
    assert _gone(int(pid_file.read_text())), 'the worker runs on'
    assert 'processes the job left running' in capsys.readouterr().err


def test_the_guards_job_is_its_own_for_the_player_checks(guard, monkeypatch):
    """The player checks it shares with locked_run never count the job's own windows: while the job runs, its
    tree is the one they read (locked_run._own_pids), and none once it has ended."""
    monkeypatch.setattr(guard, 'POLL', 0.05)
    seen = []

    def front():
        tree = guard._TREE[0]
        seen.append({p.pid for p in tree.procs()} if tree is not None else None)
        return False
    child_pid = []
    real_start = guard._winjob().start

    def start(cmd, **kw):
        child, job, why = real_start(cmd, **kw)
        child_pid.append(child.pid)
        return child, job, why
    monkeypatch.setattr(guard._winjob(), 'start', start)
    assert guard.run([sys.executable, '-c', 'import time; time.sleep(0.5)'], 'test', front=front) == 0
    assert seen and None not in seen and any(child_pid[0] in s for s in seen)   # the last look may come as it exits
    assert guard._TREE[0] is None


def _guard_process(launcher):
    """The guard in its own process (as io_guard.py runs) over `launcher`, with no player check: a film in front
    of the user would suspend the job before it wrote its pid."""
    import subprocess
    code = (f'import sys; sys.path.insert(0, {str(SCRIPTS)!r}); import io_guard; '
            f'sys.exit(io_guard.run([sys.executable, {str(launcher)!r}], "test", front=lambda: False))')
    return subprocess.Popen([sys.executable, '-c', code], creationflags=0x08000000, stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL)


def test_killing_the_guard_ends_a_worker_its_job_started(guard, tmp_path):
    """The guard's command runs in a kill-on-close Job object, and the worker a Store interpreter starts outside
    it is put into it: when the guard itself is killed, the job ends with it, worker included."""
    import subprocess
    import time
    import psutil
    pid_file, worker, launcher = tmp_path / 'worker.pid', tmp_path / 'worker.py', tmp_path / 'launcher.py'
    worker.write_text(f"import os, time\nopen({str(pid_file)!r}, 'w').write(str(os.getpid()))\ntime.sleep(60)\n")
    launcher.write_text('import subprocess, sys, time\n'
                        f'subprocess.Popen([sys.executable, {str(worker)!r}], creationflags=0x08000000)\n'
                        'time.sleep(60)\n')
    poll = guard.POLL
    guard = _guard_process(launcher)
    deadline = time.monotonic() + 30
    while not (pid_file.exists() and pid_file.read_text().strip()) and time.monotonic() < deadline:   # written
        time.sleep(0.05)
    pid = int(pid_file.read_text())
    held = psutil.Process(pid)                              # killed by identity at the end, never a reused pid
    try:
        time.sleep(2 * poll + 1.5)                          # two sweeps' time: one sees the worker, late under load
        top = psutil.Process(guard.pid)
        for p in [top] + [c for c in top.children() if c.name().lower().startswith('python')]:
            p.kill()                                        # the guard: its launcher and its interpreter
        guard.wait(10)
        assert _gone(pid), 'the worker outlived the guard'
    finally:
        try:
            held.kill()
        except psutil.Error:
            pass


def test_killing_the_guard_ends_a_console_the_interpreter_started_before_any_sweep(guard, tmp_path):
    """The Store interpreter, outside the job, starts cmd, and cmd starts PING before a sweep has put cmd into the
    job: PING starts outside it too. Each is put into the job (only packaged processes are left out), so killing
    the guard ends both."""
    import subprocess
    import time
    import psutil
    pid_file, launcher = tmp_path / 'cmd.pid', tmp_path / 'launcher.py'
    launcher.write_text('import subprocess, time\n'
                        "c = subprocess.Popen(['cmd', '/c', 'ping -n 60 127.0.0.1 >nul'], creationflags=0x08000000)\n"
                        f'open({str(pid_file)!r}, "w").write(str(c.pid))\n'
                        'time.sleep(60)\n')
    poll = guard.POLL
    wrapper = _guard_process(launcher)
    deadline = time.monotonic() + 30
    while not (pid_file.exists() and pid_file.read_text().strip()) and time.monotonic() < deadline:   # written
        time.sleep(0.05)
    console = int(pid_file.read_text())
    held, pings = [psutil.Process(console)], []           # held: killed by identity at the end, never a reused pid
    while not pings and time.monotonic() < deadline:
        pings = [p.pid for p in held[0].children() if p.name().lower() == 'ping.exe']
        time.sleep(0.05)
    held += [psutil.Process(pid) for pid in pings]
    try:
        assert pings, 'cmd started no PING'
        time.sleep(2 * poll + 1.5)                          # two sweeps' time: one sees them, late under load
        top = psutil.Process(wrapper.pid)
        for p in [top] + [c for c in top.children() if c.name().lower().startswith('python')]:
            p.kill()                                        # the guard: its launcher and its interpreter
        wrapper.wait(10)
        assert _gone(console) and _gone(pings[0]), 'the console outlived the guard'
    finally:
        for p in held:
            try:
                p.kill()
            except psutil.Error:
                pass
