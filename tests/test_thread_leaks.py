# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""conftest.leaked_threads: the autouse check that a test stops the threads it starts."""
import sys
import threading
import time

import pytest

from conftest import leaked_threads


def _start(target, daemon=True):
    t = threading.Thread(target=target, name='probe', daemon=daemon)
    t.start()
    return t


def _polling(pause):
    """A daemon thread that polls with `pause` until stopped; -> (thread, stop)."""
    stop = threading.Event()

    def loop():
        while not stop.is_set():
            pause()
    return _start(loop), stop


def _kernel32_sleep():
    import ctypes
    ctypes.windll.kernel32.Sleep(10)


@pytest.mark.parametrize('pause', [
    pytest.param(lambda: time.sleep(0.01), id='time.sleep'),
    pytest.param(lambda: threading.Event().wait(0.01), id='Event.wait(timeout)'),
    pytest.param(_kernel32_sleep, id='kernel32.Sleep',
                 marks=pytest.mark.skipif(sys.platform != 'win32', reason='Win32 Sleep')),
])
def test_a_daemon_thread_that_polls_is_named(pause):
    before = set(threading.enumerate())
    t, stop = _polling(pause)
    try:
        left = leaked_threads(before, grace=0.1)
        assert len(left) == 1 and left[0].startswith('probe (daemon, polling at ')
    finally:
        stop.set()
        t.join()
    assert leaked_threads(before, grace=0.1) == []


def test_an_idle_worker_in_an_untimed_wait_may_stay():
    before = set(threading.enumerate())
    work = threading.Event()
    t = _start(work.wait)
    try:
        assert leaked_threads(before, grace=0.1) == []
    finally:
        work.set()
        t.join()


def test_a_non_daemon_thread_is_named():
    before = set(threading.enumerate())
    release = threading.Event()
    t = _start(release.wait, daemon=False)
    try:
        left = leaked_threads(before, grace=0.1)
        assert len(left) == 1 and left[0].startswith('probe (not a daemon at ')
    finally:
        release.set()
        t.join()


def test_a_thread_that_ends_within_the_grace_is_not_named():
    before = set(threading.enumerate())
    release = threading.Event()
    timer = threading.Timer(0.2, release.set)
    t = _start(release.wait, daemon=False)
    t0 = time.perf_counter()
    timer.start()
    try:
        assert leaked_threads(before, grace=5.0) == []
        elapsed = time.perf_counter() - t0
        # it waited for the timer (time.monotonic ticks in 15.6 ms steps on Windows: 0.187 s was
        # read for 0.2 s), and returned once the thread had ended, long before the grace ran out
        assert release.is_set() and not t.is_alive() and 0.15 < elapsed < 2.0
    finally:
        timer.cancel()
        release.set()
        t.join()
        timer.join()
