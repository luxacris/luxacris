# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""GUI-thread costs that the stall tests leave out: the
shader worker's first submit, and the window at close. Restore's naming and a warm-up
job's start: tests/test_shader_warmup.py; kept shader names: tests/test_shader_names.py."""
import os
import time

import pytest
from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication

from luxacris.app import PlayerWindow
from luxacris.backend import MpvBackend
from isolation import require_isolated


@pytest.fixture
def make(tmp_path, monkeypatch):
    require_isolated('test_gui_thread_costs.make')
    QApplication.instance() or QApplication([])
    monkeypatch.setattr(MpvBackend, 'start', lambda *_, **__: None)
    made = []

    def window():
        w = PlayerWindow(settings=QSettings(str(tmp_path / f'p{len(made)}.ini'), QSettings.Format.IniFormat))
        made.append(w)
        return w
    yield window
    for w in made:
        w.close()
    QApplication.processEvents()


def test_the_shader_worker_runs_before_the_window_shows(make, monkeypatch):
    """The worker's thread starts as the player is made: a pool's first submit waits until Windows
    runs the new thread (up to 136 ms with 32 busy processes), and it came at the first
    video or the warm-up's first names, where the GUI thread stalled. A later submit starts no
    thread. Timed too: 0.02-0.05 ms on a fast PC; the limit is for a loaded machine."""
    import threading
    monkeypatch.setattr(PlayerWindow, 'SHADER_WORKER', True)
    window = make()
    pool = window._shader_pool
    assert pool is not None and len(pool._threads) == 1
    started = threading.Thread.start
    monkeypatch.setattr(threading.Thread, 'start', lambda self: pytest.fail('a submit started a thread'))
    try:
        start = time.perf_counter()
        future = pool.submit(lambda: threading.current_thread().name)
        spent = time.perf_counter() - start
    finally:
        monkeypatch.setattr(threading.Thread, 'start', started)
    assert future.result(5).startswith('luxacris-shaders')
    assert spent < 0.01, f'{spent * 1000:.1f} ms'


def test_without_the_worker_no_thread_is_made(make):
    """Tests write shaders inline (conftest: SHADER_WORKER off): no pool, no thread."""
    assert make()._shader_pool is None


@pytest.mark.skipif(os.name != 'nt', reason='Win32 window placement')
def test_the_window_leaves_the_screen_before_mpv_quits(make, monkeypatch):
    """Closing waits for mpv to quit (0.2-0.3 s; the warm-up's and preparation's mpvs too, up to
    1.5 s), and the window showed meanwhile, answering nothing. It now leaves every display first,
    moved, not hidden (mpv's surface stays as it was), never activated; its place is saved before.
    It goes before anything waits: the shader worker's last generation too."""
    import ctypes
    from ctypes import wintypes
    monkeypatch.setattr(PlayerWindow, 'SHADER_WORKER', True)
    window = make()
    window.resize(640, 360)
    window.show()
    QApplication.processEvents()
    placed = window.saveGeometry()
    user32 = ctypes.WinDLL('user32')
    user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    user32.GetForegroundWindow.restype = wintypes.HWND
    foreground = user32.GetForegroundWindow()
    seen = []

    def place(*_, **__):
        rect = wintypes.RECT()
        user32.GetWindowRect(int(window.winId()), ctypes.byref(rect))
        seen.append((rect.left, rect.top))
    pool, shutdown = window._shader_pool, window._shader_pool.shutdown
    monkeypatch.setattr(pool, 'shutdown', lambda *a, **k: (place(), shutdown(*a, **k)))
    monkeypatch.setattr(window.backend, 'close', place)
    window.close()
    assert seen == [(PlayerWindow.VANISH_AT, PlayerWindow.VANISH_AT)] * 2
    assert user32.GetForegroundWindow() == foreground
    # The saved place is where the window was, not where it went
    assert bytes(window.settings.value('windowGeometry')) == bytes(placed)


def test_the_playback_log_says_what_a_warm_up_job_could_not_write(make, monkeypatch):
    """A job whose shader or clip failed on the clip thread ends NO_FILE, and the Playback log says
    what failed (shader_warmup.RcaWarmup.failure)."""
    from types import SimpleNamespace
    from luxacris import shader_warmup
    window = make()
    said = []
    monkeypatch.setattr(window, '_diagnostic', said.append)
    window.rca_warmup = SimpleNamespace(failure='RuntimeError: generator broke')
    window._rca_warmed(('a job', ()), False, shader_warmup.NO_FILE)
    assert [line for line in said if 'RuntimeError: generator broke' in line and 'not warmed' in line]
    window.rca_warmup = None
