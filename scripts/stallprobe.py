# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""What the GUI thread did during a stall test's longest gaps: a pytest plugin.

    set PYTHONPATH=C:\\...\\scripts
    python -m pytest -p stallprobe tests/test_seek_responsiveness.py -k warm_up

A thread samples every thread's Python stack every 2 ms. A test module's `Heartbeat` class (its
`ticks`, read in `stop()`) is wrapped; other tests call `stallprobe.report(ticks, label)` with their
own tick list. For each of the two longest gaps of at least STALLPROBE_MIN seconds (default 0.05),
the main thread's stack changes inside it are appended to STALLPROBE_OUT (default: stallprobe.out in
the temporary folder), with the other threads' stacks, and every stretch of 20 ms or more with no sample
(the process had no CPU, or a thread held the GIL in one long C call). A thread blocked in C code
shows the Python frame that called it. Sampling costs CPU and the GIL: use it to find a cause, not
in a timing gate (docs/dev/testing.md, Threads, sleeps and clocks).
"""
import collections
import os
import sys
import tempfile
import threading
import time
import traceback

SAMPLES = collections.deque(maxlen=300000)      # (perf_counter, main stack, other threads' stacks)
MAIN = threading.main_thread().ident
OUT = os.environ.get('STALLPROBE_OUT', os.path.join(tempfile.gettempdir(), 'stallprobe.out'))
MIN_GAP = float(os.environ.get('STALLPROBE_MIN', '0.05'))


def _stack(frame):
    return ' <- '.join(f'{os.path.basename(f.filename)}:{f.name}:{f.lineno}'
                       for f in reversed(traceback.extract_stack(frame)[-7:]))


def _sample():
    me = threading.get_ident()
    while True:
        names = {t.ident: t.name for t in threading.enumerate()}
        frames = sys._current_frames()
        main = _stack(frames[MAIN]) if MAIN in frames else ''
        others = tuple(f'{names.get(i, i)}: {_stack(f)}' for i, f in frames.items() if i not in (MAIN, me))
        SAMPLES.append((time.perf_counter(), main, others))
        time.sleep(0.002)


def pytest_configure(config):
    threading.Thread(target=_sample, daemon=True, name='stallprobe').start()


def report(ticks, label=''):
    """Append what happened in the two longest gaps between `ticks` (perf_counter values) to OUT."""
    gaps = sorted(((b - a, a, b) for a, b in zip(ticks, ticks[1:])), reverse=True)[:2]
    out = [f'== {label} {time.strftime("%H:%M:%S")} gaps ' + ' '.join(f'{g * 1000:.0f}' for g, _, _ in gaps)]
    for gap, a, b in gaps:
        if gap < MIN_GAP:
            continue
        out.append(f'[gap {gap * 1000:.0f} ms]')
        last, before = None, a
        for t, main, others in list(SAMPLES):
            if not a - 0.004 <= t <= b + 0.004:
                continue
            if t - before > 0.02:
                out.append(f'   +{(t - a) * 1000:7.1f} ms  (no sample for {(t - before) * 1000:.0f} ms: no CPU, or the GIL held)')
            if main != last:
                out.append(f'   +{(t - a) * 1000:7.1f} ms  MAIN {main}')
                out += [f'              {o}' for o in others if not o.startswith(('pytest_timeout', 'Dummy'))]
                last = main
            before = t
    with open(OUT, 'a', encoding='utf-8') as f:
        f.write('\n'.join(out) + '\n')


CURRENT = ['']     # the node id of the test running now: a module's Heartbeat is wrapped once, for all its tests


def pytest_runtest_setup(item):
    CURRENT[0] = item.nodeid


def pytest_collection_modifyitems(session, config, items):
    for item in items:
        heartbeat = getattr(getattr(item, 'module', None), 'Heartbeat', None)
        if heartbeat is None or getattr(heartbeat, '_stallprobe', False):
            continue
        stop = heartbeat.stop

        def wrapped(self, stop=stop):
            result = stop(self)
            report(self.ticks, CURRENT[0])
            return result
        heartbeat.stop = wrapped
        heartbeat._stallprobe = True
