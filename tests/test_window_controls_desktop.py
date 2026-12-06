# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Always on top for real, read back from Windows on a hidden Win32 desktop (LUXACRIS_HIDDEN_DESKTOP_TESTS=1,
opt-in): the YouTube player's window above the others in its own window, never while its picture is in the
browser's page (the page's surface, attached), and above them again once back in its own window. No window on
the user's desktop is made topmost: the routine tests record the call instead (conftest.FakeWindowCalls)."""
import os
from pathlib import Path
import sys

import pytest
from PySide6.QtCore import QEvent, QSettings
from PySide6.QtWidgets import QApplication

from conftest import FOREGROUND, ON_HIDDEN_DESKTOP
from test_gear_toggle import HIDDEN_DESKTOP, pump, qapp


@pytest.mark.skipif(not HIDDEN_DESKTOP or os.name != 'nt', reason='Opt-in: LUXACRIS_HIDDEN_DESKTOP_TESTS=1 (Windows)')
def test_always_on_top_on_hidden_desktop():
    from hidden_desktop import run
    root = Path(__file__).resolve().parents[1]
    env = dict(os.environ, LUXACRIS_FOREGROUND_TESTS='1', LUXACRIS_ON_HIDDEN_DESKTOP='1', PYTHONIOENCODING='utf-8')
    status, output = run([sys.executable, '-m', 'pytest', '-q', '-p', 'no:cacheprovider', '-rs',
                          f'{Path(__file__).resolve()}::test_always_on_top_for_real'], env=env, cwd=root, timeout=300)
    assert status == 0, output[-6000:]
    assert ' passed' in output and 'skipped' not in output, output[-3000:]


@pytest.mark.skipif(not ON_HIDDEN_DESKTOP or not FOREGROUND,
                    reason='Runs only on the hidden desktop (test_always_on_top_on_hidden_desktop)')
def test_always_on_top_for_real(tmp_path, monkeypatch):
    import ctypes
    from luxacris import win_window
    from luxacris.app import PlayerWindow
    from luxacris.attached_overlay import AttachedOverlay, WindowsSurface
    from luxacris.backend import MpvBackend
    user32 = ctypes.WinDLL('user32')
    user32.GetWindowLongPtrW.restype = ctypes.c_ssize_t
    user32.GetWindowLongPtrW.argtypes = [ctypes.c_void_p, ctypes.c_int]

    def topmost(window):
        return bool(user32.GetWindowLongPtrW(int(window.winId()), -20) & 0x8)      # GWL_EXSTYLE, WS_EX_TOPMOST
    monkeypatch.setattr(win_window, 'SYSTEM', win_window.Win32())      # the real calls: this desktop is no one's
    qapp()
    monkeypatch.setattr(MpvBackend, 'start', lambda *a, **k: None)
    window = PlayerWindow(settings=QSettings(str(tmp_path / 'youtube.ini'), QSettings.Format.IniFormat))
    overlay = AttachedOverlay(window, WindowsSurface())
    window.attached_overlay = overlay
    try:
        window.move(100, 100)
        window.show()
        pump(300)
        assert not topmost(window)
        window.set_on_top(True)
        pump(100)
        assert window.on_top and topmost(window)
        overlay.attach()
        pump(200)
        assert not topmost(window), "the page's surface is never above the other windows"
        window.set_on_top(True)                 # chosen again while in the page
        pump(100)
        assert not topmost(window)
        QApplication.sendEvent(window, QEvent(QEvent.Type.WindowStateChange))
        assert not topmost(window)
        overlay.detach()
        pump(300)
        assert window.isVisible() and topmost(window), 'on top again in its own window'
        window.showMaximized()
        pump(300)
        window.showNormal()
        pump(300)
        assert topmost(window)
        window.set_on_top(False)
        pump(100)
        assert not topmost(window)
    finally:
        overlay.close()
        window.close()
        pump(100)
