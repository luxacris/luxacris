# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Run a disk-heavy job (extraction, big copies) at low priority, paused while a video player is in front.

The job's whole process tree runs at
below-normal priority with very low I/O priority (psutil IOPRIO_VERYLOW, set again on every poll so
ffmpeg children started later get it too), on the CPUs the guard was started with or those --cpus picks:
a process of the job keeps a narrower set it inherited or gave itself, and one that takes a CPU outside them
is put back on them. It is suspended while a video player is in front (`player_in_front` from
locked_run.py: PotPlayer, mpv, VLC, MPC, Kodi, a window titled after a video or as one of our players, a
browser playing media or with our player playing over it, another app playing a media session of its own).
It resumes once the player has been away for RESUME_AFTER seconds. No GPU lock is taken: this is for CPU and
disk work only. The job runs in a kill-on-close Job object: Ctrl+C, or the guard being killed, ends its whole
tree.
usage: io_guard.py <name> [--cpus 12-14] -- <command...>
       (--cpus picks logical CPUs, any of the machine's, e.g. so parallel jobs split them by affinity; the
       default is the CPUs the guard was started with, all of them unless its caller had fewer: the pause is
       what keeps playback smooth)
"""
import subprocess
import sys
import time
from pathlib import Path

import psutil

sys.path.insert(0, str(Path(__file__).resolve().parent))
from locked_run import _TREE, _winjob, player_in_front  # noqa: E402

POLL, RESUME_AFTER = 3.0, 5.0
CPUS = list(range(psutil.cpu_count() or 1))     # all logical CPUs
BELOW_NORMAL = 0x00004000
NO_WINDOW = 0x08000000      # CREATE_NO_WINDOW: a console child gets a hidden console, never a window


def tree(root):
    try:
        return [root] + _winjob().descendants(psutil, root)
    except psutil.Error:
        return []


def parse_cpus(spec):
    """'12-14' or '12,13,16' -> list of logical CPUs; refuses CPUs this machine does not have."""
    out = []
    for part in spec.split(','):
        a, _, b = part.partition('-')
        out += range(int(a), int(b or a) + 1)
    if not out or not set(out) <= set(CPUS):
        raise SystemExit(f'io_guard: cpus {spec} must lie within 0-{CPUS[-1]}')
    return sorted(set(out))


def calm(procs, cpus=None):
    """Below-normal CPU and very low I/O for every process of the tree, on its own CPUs where they lie within
    `cpus` (all logical CPUs when None): a narrower set a process inherited or gave itself is kept, never widened;
    a process with a CPU outside them is put on `cpus`."""
    allowed = set(cpus or CPUS)
    for p in procs:
        try:
            p.nice(psutil.BELOW_NORMAL_PRIORITY_CLASS)
            if not set(p.cpu_affinity()) <= allowed:
                p.cpu_affinity(sorted(allowed))
            p.ionice(psutil.IOPRIO_VERYLOW)
        except psutil.Error:
            pass


def suspend(procs, on):
    for p in procs:
        try:
            p.suspend() if on else p.resume()
        except psutil.Error:
            pass


def log(name, msg):
    print(f'[io_guard {name}] {time.strftime("%H:%M:%S")} {msg}', file=sys.stderr, flush=True)


def std(f):
    """A standard stream to hand to the job, or DEVNULL when there is none (pythonw, a test capture)."""
    try:
        f.fileno()
        return f
    except (AttributeError, OSError, ValueError):
        return subprocess.DEVNULL


def run(cmd, name, front=player_in_front, cpus=None):
    # never a console window; CREATE_NO_WINDOW gives the child its own hidden console, so its
    # standard handles are passed explicitly or its output would go to that console, unseen. That console
    # also keeps Ctrl+C from the job: on an interrupt the guard ends the job's tree itself. The job runs in a
    # kill-on-close Job object, so a guard that is killed takes the job with it (jobs/winjob.py).
    child, job, why = _winjob().start(cmd, creationflags=BELOW_NORMAL | NO_WINDOW, stdin=std(sys.stdin),
                                      stdout=std(sys.stdout), stderr=std(sys.stderr))
    if why:
        log(name, f'{why}: its processes are found by parent links only')
    job_tree = _winjob().Tree(child.pid, job)
    _TREE[0] = job_tree               # the job's own windows never pause it (locked_run._own_pids)
    paused, away_since, paused_s, t0 = False, None, 0.0, time.monotonic()
    pause_t, frozen = None, []        # NtSuspendProcess counts: suspend each process once only
    try:
        while child.poll() is None:
            job_tree.sweep()
            procs = job_tree.procs()
            calm(procs, cpus)
            playing = front()
            if playing and not paused:
                frozen = procs
                suspend(frozen, True)
                paused, away_since, pause_t = True, None, time.monotonic()
                log(name, f'video player in front: paused {len(frozen)} processes')
            elif paused and not playing:
                away_since = away_since or time.monotonic()
                if time.monotonic() - away_since >= RESUME_AFTER:
                    suspend(frozen, False)
                    paused, frozen = False, []
                    paused_s += time.monotonic() - pause_t
                    log(name, 'resumed')
            elif paused:
                away_since = None
                new = [p for p in procs if p not in frozen]   # children started meanwhile
                suspend(new, True)
                frozen += new
            time.sleep(POLL)
        return child.returncode
    except KeyboardInterrupt:
        log(name, 'interrupted: ending the job')
        paused = False                  # what end() suspends it kills: nothing to resume
        job_tree.end()
        raise
    finally:
        _TREE[0] = None
        if paused:
            suspend(frozen, False)
            paused_s += time.monotonic() - pause_t
        if child.poll() is None:
            child.wait()
        left = job_tree.left()
        if left:
            job_tree.end(left)
            log(name, f'ended {len(left)} processes the job left running')
        if job is not None:
            job.close()
        log(name, f'exit {child.returncode} after {time.monotonic() - t0:.0f} s ({paused_s:.0f} s paused)')


def main():
    usage = 'usage:' + __doc__.split('usage:', 1)[-1].rstrip()
    if len(sys.argv) < 4 or sys.argv[1].startswith('-') or '--' not in sys.argv[2:]:
        sys.exit(usage)
    name = sys.argv[1]
    sep = sys.argv.index('--', 2)
    cmd, opts = sys.argv[sep + 1:], sys.argv[2:sep]
    if not cmd or (opts and opts[0] != '--cpus') or ('--cpus' in opts and len(opts) < 2):
        sys.exit(usage)
    cpus = parse_cpus(opts[opts.index('--cpus') + 1]) if '--cpus' in opts else None
    p = psutil.Process()
    if cpus:
        p.cpu_affinity(cpus)        # --cpus as given, a set wider than the caller's too: the job starts on them
    else:
        cpus = sorted(p.cpu_affinity())     # the caller's (all, unless it had fewer): the job is kept on them
    calm([p], cpus)
    return run(cmd, name, cpus=cpus)


if __name__ == '__main__':
    sys.exit(main())
