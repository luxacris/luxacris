# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""The player's note of which program came to the front (win_window.watch_front), for real: on a hidden
Win32 desktop a window of this process comes to the front, then another process's window takes its
place, and the hook names both. Opt-in (LUXACRIS_HIDDEN_DESKTOP_TESTS=1, Windows): the user's foreground
never changes, and the hook hears only the desktop it was started on."""
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest
from PySide6.QtWidgets import QLabel

from conftest import FOREGROUND
from luxacris import win_window
from test_gear_toggle import HIDDEN_DESKTOP, ON_HIDDEN_DESKTOP, pump, qapp

KEPT = []       # the test's Win32 object: its hook lives as long as the process, and so must its callback

# Another program: a window that takes the foreground and, two seconds later, ends.
OTHER = (
    'import ctypes\n'
    'from PySide6.QtCore import QTimer\n'
    'from PySide6.QtWidgets import QApplication, QLabel\n'
    'app = QApplication([])\n'
    'box = QLabel("another program")\n'
    'box.setGeometry(40, 40, 300, 200)\n'
    'box.show()\n'
    'box.raise_()\n'
    'box.activateWindow()\n'
    'ctypes.WinDLL("user32").SetForegroundWindow(ctypes.c_void_p(int(box.winId())))\n'
    'QTimer.singleShot(2000, app.quit)\n'
    'app.exec()\n')


@pytest.mark.skipif(not HIDDEN_DESKTOP or os.name != 'nt', reason='Opt-in: LUXACRIS_HIDDEN_DESKTOP_TESTS=1 (Windows)')
def test_the_foreground_watch_on_hidden_desktop():
    sys.path.insert(0, str(Path(__file__).parent))
    from hidden_desktop import run
    root = Path(__file__).resolve().parents[1]
    env = dict(os.environ, LUXACRIS_FOREGROUND_TESTS='1', LUXACRIS_ON_HIDDEN_DESKTOP='1', PYTHONIOENCODING='utf-8')
    status, output = run([sys.executable, '-m', 'pytest', '-q', '-p', 'no:cacheprovider', '-rs',
                          f'{Path(__file__).resolve()}::test_the_foreground_watch_names_the_programs'],
                         env=env, cwd=root, timeout=120)
    assert status == 0, output[-6000:]
    assert ' passed' in output and 'skipped' not in output, output[-3000:]


@pytest.mark.skipif(not ON_HIDDEN_DESKTOP or not FOREGROUND,
                    reason='Runs only on the hidden desktop (test_the_foreground_watch_on_hidden_desktop)')
def test_the_foreground_watch_names_the_programs(monkeypatch):
    import ctypes
    qapp()
    real = win_window.Win32()
    KEPT.append(real)
    monkeypatch.setattr(win_window, 'SYSTEM', real)         # the conftest's recorder listens to nothing

    def changes():
        return [(own, name.lower()) for own, name in win_window.front_changes(0.0, time.monotonic() + 60)]
    win_window.watch_front()
    box = QLabel('a window of the player')
    box.setGeometry(400, 40, 300, 200)
    other = None
    try:
        box.show()
        box.raise_()
        box.activateWindow()
        end = time.monotonic() + 10
        while time.monotonic() < end and not changes():
            pump(100)
        ctypes.WinDLL('user32').AllowSetForegroundWindow(-1)        # ASFW_ANY: the other program may take it
        other = subprocess.Popen([sys.executable, '-c', OTHER], creationflags=subprocess.CREATE_NO_WINDOW)
        theirs = (False, Path(sys.executable).name.lower())
        end = time.monotonic() + 30
        while time.monotonic() < end and theirs not in changes():
            pump(100)
        # this process's own window came to the front first, and is no program's name; then the other program's
        noted = changes()
        assert (True, '') in noted and theirs in noted[noted.index((True, '')):], noted
    finally:
        if other is not None and other.poll() is None:
            other.kill()
        box.close()
        box.deleteLater()
