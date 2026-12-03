# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""The shared GPU lock for scripts that take it in-process (docs/dev/testing.md, "The locks").

Prefer running the whole job under scripts/locked_run.py: it takes this same lock in queue order and
suspends the job's process tree while a video player is in front. Inside such a job, gpu_lock() finds
the lock held by an ancestor and does nothing.

The lock is the directory locked_run.LOCK (where: locked_run.lock_path, the one owner; mkdir is atomic)
holding owner.txt, 'name pid N since <local time> epoch <seconds>',
the format locked_run.py writes (older writers omit the epoch). Rules:
* never taken from a live owner, however long it holds the lock (a paused job keeps it);
* gpu_lock does not nest: inside a gpu_lock of the same lock, in the same thread, it raises RuntimeError
  (it would wait for itself). A second thread of the process waits for the first one's release;
* a release Windows does not complete (a file of the lock held open) is said and tried again in the
  background, and the next gpu_lock of this process clears the lock it left at once;
* an owner whose process has exited (or whose pid now belongs to a process started after the lock
  was taken) is dead: its lock is cleared once it is DEAD_AFTER seconds old. A lock without a
  readable owner is cleared after UNKNOWN_AFTER seconds. Clearing is a claim (locked_run.claim_stale:
  a claim file created exclusively in the lock, then a second look), so of two waiters only one
  clears and neither removes a lock taken meanwhile;
* a lock is released only by its owner;
* a link, or a folder holding anything but owner.txt and the claim (locked_run.foreign: a lock switch naming a
  data folder by mistake), is no lock: nothing in it is removed, and gpu_lock and busy() raise
  locked_run.NotALock (a RuntimeError; gpulock.NotALock), so a poller stops too instead of waiting for ever;
* nothing pauses the body: a display-driver timeout while it held the lock raises GpuTimeout once the
  body has ended (reset_fails), so its result is a failure, not a measurement;
* by default the taker waits while a video player is in front, within 10 min of a display-driver timeout
  (locked_run.gpu_reset_hold; wait_reset, apart from wait_player) and while a waiter ahead of it in the
  queue waits (locked_run.player_in_front and _older_waiter: one owner for both rules). The queue:
  class cls (locked_run.CLASSES: 'gate' or 'probe', the default), then first come, first served from the
  time this call began to wait; the waiter's ticket (<lock>.queue/<pid>.json) lets locked_run.py waiters
  see it too.

usage:
    sys.path.insert(0, '<checkout>/scripts')
    from jobs.gpulock import gpu_lock, busy
    with gpu_lock('a timing'):
        ...                       # timed GPU work
    while busy(): time.sleep(2)   # a GPU job without the lock pausing while someone holds it
"""
import os
import sys
import threading
import time
from contextlib import contextmanager
from pathlib import Path

import psutil

DEAD_AFTER, UNKNOWN_AFTER = 60.0, 1800.0
SCRIPTS = Path(__file__).resolve().parents[1]


_LOCKED_RUN = []


def _locked_run():
    """scripts/locked_run.py, the owner of the lock format, of player detection and of the
    first-come order. Loaded by path (import-safe: its main() runs only as a script), so the
    caller's sys.path is left alone; one copy per process (locked_run.SHARED)."""
    if not _LOCKED_RUN:
        module = sys.modules.get('luxacris_locked_run')
        if module is None:
            import importlib.util
            spec = importlib.util.spec_from_file_location('luxacris_locked_run', SCRIPTS / 'locked_run.py')
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            module = sys.modules.setdefault('luxacris_locked_run', module)
        _LOCKED_RUN.append(module)
    return _LOCKED_RUN[0]


LOCK = _locked_run().LOCK       # where: locked_run.lock_path (docs/dev/testing.md, "The locks")

# What this process's gpu_lock calls hold and take, kept on the shared locked_run module: two copies of this
# file in one process (loaded by path and by name) see each other's holds.
#   held:   str(lock): how a gpu_lock of this process took it, while it holds it
#   taking: str(lock): gpu_lock calls of this process taking or holding it now
#   guard:  taking, and a background release's look-then-remove
_STATE = vars(_locked_run()).setdefault('gpulock_state', {'held': {}, 'taking': {}, 'guard': threading.Lock()})
_HELD, _TAKING, _GUARD = _STATE['held'], _STATE['taking'], _STATE['guard']


def _lr():
    """The desktop-facing rules (player_in_front, gpu_reset_hold, _older_waiter); tests stand in for these."""
    return _locked_run()


def read(lock=None):
    """owner.txt's text, or None."""
    try:
        return ((lock or LOCK) / 'owner.txt').read_text(errors='replace')
    except OSError:
        return None


def owner(lock=None, text=None):
    """(pid, since as epoch seconds or None, owner text) of the lock (or of owner text `text`),
    or (None, None, '')."""
    text = read(lock) if text is None else text
    if text is None:
        return None, None, ''
    pid, since = _locked_run().parse_owner(text)        # the pid before ' since': the name is free text
    return pid, since, text.strip()


def owner_alive(pid, since=None):
    """The owner process still runs. A pid reused by a process created after the lock was taken
    (since) is not the owner (locked_run.owner_alive: the same rule for both takers)."""
    return _locked_run().owner_alive(pid, since)


def held_by_ancestor(lock=None):
    """The lock belongs to a process this one runs under (locked_run.py running this job)."""
    pid, _, _ = owner(lock)
    if pid is None:
        return False
    try:
        return pid in {q.pid for q in psutil.Process().parents()}
    except psutil.Error:
        return False


def mine(lock=None):
    pid, _, _ = owner(lock)
    return pid == os.getpid()


def __getattr__(name):
    """NotALock: locked_run.NotALock, imported when first asked (as every locked_run name here)."""
    if name == 'NotALock':
        return _locked_run().NotALock
    raise AttributeError(f'module {__name__!r} has no attribute {name!r}')


def held_here(lock=None):
    """A gpu_lock of this thread holds the lock now (gpu_lock does not nest: a caller that may already hold it
    asks this first)."""
    return _HELD.get(str(lock or LOCK), {}).get('thread') == threading.get_ident()


def mtime(path):
    """The lock directory's (or a file's) mtime, or None when it is gone (locked_run._mtime)."""
    return _locked_run()._mtime(path)


def claim_stale(lock, seen, mtime):
    """Clear a lock judged stale while owner.txt read `seen` and the directory's mtime was `mtime`, so
    that of several waiters exactly one clears it and none clears a lock taken meanwhile; True when
    this process cleared it (locked_run.claim_stale)."""
    return _locked_run().claim_stale(lock, seen, mtime)


def stale(lock=None, now=None, text=None, mtime=None, dead_after=None, unknown_after=None, mine_stale=False):
    """Why the lock may be cleared ('' when it may not): a dead owner after dead_after s (DEAD_AFTER),
    no readable owner after unknown_after s (UNKNOWN_AFTER); with mine_stale, a lock owned by this very
    process at once (a release Windows did not complete; only for callers that never nest the lock or
    take it from two threads). text, mtime: owner.txt and the directory's mtime as already read (judge
    that state)."""
    lock = lock or LOCK
    if mtime is None:
        try:
            mtime = lock.stat().st_mtime
        except OSError:
            return ''
    age = (now or time.time()) - mtime
    if _locked_run().foreign(lock):            # a link or someone's folder: never cleared (busy() raises NotALock)
        return ''
    if _locked_run().not_a_lock(lock):         # a file at the lock path is no one's lock (claim_stale removes it)
        return f'a file, not a lock, for {age:.0f} s' if age > _locked_run().NOT_A_LOCK_AFTER else ''
    pid, since, _ = owner(lock, text)
    if pid is None:
        limit = UNKNOWN_AFTER if unknown_after is None else unknown_after
        return f'no owner for {age / 60:.0f} min' if age > limit else ''
    if mine_stale and pid == os.getpid():
        return 'left behind by this process'
    if not owner_alive(pid, since) and age > (DEAD_AFTER if dead_after is None else dead_after):
        return f'owner pid {pid} has exited'
    return ''


def try_take(name, lock=None):
    """Take the lock if it is free; True when this process now owns it (locked_run.try_take: a lock
    being deleted counts as busy; a failed owner.txt write removes the directory and raises)."""
    return _locked_run().try_take(name, lock or LOCK)


def release(lock=None):
    """Remove the lock if this process owns it; True when it did. Never raises (locked_run.remove_lock
    retries while a waiter holds owner.txt open)."""
    lock = lock or LOCK
    try:
        if not mine(lock):
            return False
        return _locked_run().remove_lock(lock)
    except Exception:              # noqa: BLE001 - the body's own result or exception must win
        return False


def busy(lock=None):
    """Someone else holds the lock (a lock held by an ancestor of this process does not count, nor one that may
    be cleared: its owner has exited, or it has had no owner for UNKNOWN_AFTER s, stale()).
    GPU jobs that take no lock poll this and pause while it is True. A link or a folder holding other files at the
    lock path (locked_run.foreign) is no lock: NotALock, so the poller stops and says why (no wait would end)."""
    lock = lock or LOCK
    why = _locked_run().foreign(lock)
    if why:
        raise _locked_run().NotALock(lock, why)
    if _locked_run().not_a_lock(lock):         # a file there, not a lock: busy only until it is removed
        return not _locked_run().clear_not_a_lock(lock)
    return lock.exists() and not held_by_ancestor(lock) and not mine(lock) and not stale(lock)


def _ticket(name, cls, began, lock):
    """This in-process waiter's queue ticket (locked_run.make_ticket), written; None when it cannot be (it then
    waits at its class, unseen by the other waiters; said)."""
    lr = _locked_run()
    try:
        created = psutil.Process().create_time()
    except psutil.Error:
        return None
    t = lr.make_ticket(name, cls, 'in-process', os.getpid(), created, began, began)
    if not lr.write_ticket(t, lock):
        lr.say_once('ticket', f'[gpu_lock {name}] the queue ticket cannot be written in {lr.queue_dir(lock)}: '
                              f'this lock waits at its class ({cls}), unseen by the other waiters')
        return None
    return t


def _acquire(name, lock, poll, log, wait_player, fifo, timeout, began, wait_reset=True, cls=None):
    """Wait until the lock can be taken, and take it (gpu_lock's rules); `cls` its class in the queue."""
    said, deadline = None, None if timeout is None else time.monotonic() + timeout
    while True:
        why = ''
        hold = _lr().gpu_reset_hold() if wait_reset else ''
        if hold:
            why = hold                      # a display-driver timeout (TDR) a few minutes ago
        elif wait_player and _lr().player_in_front():
            why = 'a video player is in front'
        elif fifo and _lr()._older_waiter(since=began, lock=lock, cls=cls):
            why = 'a waiter ahead of this one in the queue'
        elif try_take(name, lock):
            return
        else:
            seen, mt = read(lock), mtime(lock)
            not_one = _locked_run().foreign(lock)
            if not_one:
                raise _locked_run().NotALock(lock, not_one)
            # a lock this process owns while no other gpu_lock of it holds or takes it (another thread may be
            # between taking it and recording the hold) is one whose release did not complete
            alone = str(lock) not in _HELD and _TAKING.get(str(lock), 0) <= 1
            reason = stale(lock, text=seen, mtime=mt, mine_stale=alone) if mt is not None else ''
            if reason and claim_stale(lock, seen, mt):
                log(f'[gpu_lock {name}] cleared the lock: {reason}')
                continue
            why = f'held by {owner(lock)[2][:80] or "?"}'
        if why != said:
            log(f'[gpu_lock {name}] {time.strftime("%H:%M:%S")} waiting: {why}')
            said = why
        if deadline is not None and time.monotonic() > deadline:
            raise TimeoutError(f'GPU lock not taken in {timeout} s: {why}')
        time.sleep(poll)


class GpuTimeout(RuntimeError):
    """A display-driver timeout (GPU reset) came while gpu_lock's body held the lock: what it measured or tested on
    the GPU then is not a result."""


def _timeouts_since(name, taken, log):
    """Raise GpuTimeout when a display-driver timeout came since `taken` (epoch s): one read of the Application
    log over the whole hold, once the body is over. An unreadable log raises nothing (locked_run.gpu_resets_since
    says so once, with this caller's consequence)."""
    hits = _lr().gpu_resets_since(taken, then='a display-driver timeout while an in-process holder held the GPU '
                                              'lock is not reported as a failure')
    if hits:
        clock = lambda t: time.strftime('%H:%M', time.localtime(t))     # noqa: E731
        text = (f'[gpu_lock {name}] display driver reset (GPU timeout) at {", ".join(map(clock, hits))} while this '
                f'held the GPU lock (since {clock(taken)}): reported as a failure, not a result')
        log(text)
        raise GpuTimeout(text)


@contextmanager
def gpu_lock(name, poll=15.0, log=print, wait_player=True, fifo=True, timeout=None, lock=None, cls='probe',
             wait_reset=True, reset_fails=True):
    """Hold the GPU lock for the body. Waits (logging each new reason once) while a video player is
    in front (wait_player), within 10 min of a display-driver timeout (wait_reset: locked_run.gpu_reset_hold),
    while a waiter ahead of this one in the queue is still waiting (cls: one of locked_run.CLASSES;
    locked_run's order: the classes, then first come, first served), or another live job holds the lock.
    timeout: seconds before TimeoutError (None: wait as long as it takes). Nothing pauses the body (locked_run
    suspends its job; an in-process holder runs on), so with reset_fails a body that ended normally after a display-driver timeout since the lock was taken
    raises GpuTimeout once the lock is released: a failure, not a result."""
    lock = lock or LOCK
    classes = _locked_run().CLASSES
    if cls not in classes:
        raise ValueError(f'cls must be one of {classes}, not {cls!r}')
    if held_by_ancestor(lock):
        yield
        return
    key = str(lock)
    if _HELD.get(key, {}).get('thread') == threading.get_ident():
        raise RuntimeError(f'gpu_lock({name!r}) inside a gpu_lock of the same lock in the same thread: it does not '
                           f'nest (it would wait for itself)')
    began = time.time()
    ticket = _ticket(name, cls, began, lock)
    retry = False
    with _GUARD:
        _TAKING[key] = _TAKING.get(key, 0) + 1      # a background release of this lock stops (_release_later)
    try:
        _acquire(name, lock, poll, log, wait_player, fifo, timeout, began, wait_reset, cls)
        taken = time.time()
        if ticket is not None:
            ticket = _locked_run().ticket_taken(ticket)
            _locked_run().write_ticket(ticket, lock)
        _HELD[key] = {'name': name, 'cls': cls, 'poll': poll, 'log': log, 'wait_player': wait_player,
                      'wait_reset': wait_reset, 'fifo': fifo, 'ticket': ticket, 'thread': threading.get_ident()}
        try:
            yield
        finally:
            _HELD.pop(key, None)
            retry = not release(lock) and mine(lock)
    finally:
        with _GUARD:
            _TAKING[key] -= 1
        _locked_run().remove_ticket(os.getpid(), lock)
        if retry:
            _release_later(name, lock, log)
    if reset_fails:
        _timeouts_since(name, taken, log)


RELEASE_RETRY = 2.0         # s between a background release's tries


def _release_later(name, lock, log, every=None, tries=900):
    """A release Windows did not complete (a reader, an indexer or a scanner kept a file of the lock open past
    remove_lock's retries): said, and tried again in a background thread every RELEASE_RETRY s (for about half
    an hour) until it is removed, while no gpu_lock of this process takes the lock meanwhile (that one clears it
    at once: mine_stale). Other jobs would otherwise wait for this live process to exit."""
    log(f'[gpu_lock {name}] {time.strftime("%H:%M:%S")} the GPU lock could not be removed (a file in it stays open): '
        f'trying again in the background')
    key, every = str(lock), RELEASE_RETRY if every is None else every

    def again():
        for _ in range(tries):
            time.sleep(every)
            with _GUARD:
                if _TAKING.get(key) or not mine(lock):
                    return
                if release(lock):
                    log(f'[gpu_lock {name}] {time.strftime("%H:%M:%S")} the GPU lock is removed')
                    return
    thread = threading.Thread(target=again, name=f'gpu_lock release {name}', daemon=True)
    thread.start()
    return thread
