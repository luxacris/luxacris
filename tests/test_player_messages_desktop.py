# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""The error banner's Show log brings the Playback log to the front for real, and its buttons
take clicks without taking the keyboard from the player (local-player-design
11.25). Real activation is checked on a hidden Win32 desktop with LUXACRIS_HIDDEN_DESKTOP_TESTS=1
(opt-in): the user's foreground never changes. The clipboard (shared by every desktop of the
window station) and Explorer stay stubbed there too (conftest.keep_playback_log_contained)."""
import os
from pathlib import Path
import sys

import pytest
from PySide6.QtCore import QSettings, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

import conftest
from conftest import FOREGROUND
from luxacris.backend import MpvBackend
from luxacris.local_app import LocalPlayerWindow
from luxacris.local_library import Library
from test_gear_toggle import HIDDEN_DESKTOP, ON_HIDDEN_DESKTOP, pump, qapp

if os.name == 'nt':
    import ctypes
    from ctypes import wintypes
    from test_gear_toggle import MK_LBUTTON, WM_LBUTTONDOWN, WM_LBUTTONUP, native
    _user32 = ctypes.WinDLL('user32')
    _user32.ClientToScreen.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.POINT)]


def click(widget):
    """A real click on `widget`, posted where Windows routes it. In a framed window the point comes
    from the client area of the nearest native window (the banner is one: it is a sibling of the
    video's native surface), not from the frame's corner."""
    from PySide6.QtCore import Qt
    host = widget
    while not host.isWindow() and not host.testAttribute(Qt.WidgetAttribute.WA_NativeWindow):
        host = host.parentWidget()
    local = widget.mapTo(host, widget.rect().center()) if host is not widget else widget.rect().center()
    scale = host.devicePixelRatioF()
    point = wintypes.POINT(round(local.x() * scale), round(local.y() * scale))
    _user32.ClientToScreen(wintypes.HWND(int(host.winId())), ctypes.byref(point))
    native(WM_LBUTTONDOWN, (point.x, point.y), MK_LBUTTON)
    pump(60)
    native(WM_LBUTTONUP, (point.x, point.y), 0)
    pump(150)


@pytest.mark.skipif(not HIDDEN_DESKTOP or os.name != 'nt', reason='Opt-in: LUXACRIS_HIDDEN_DESKTOP_TESTS=1 (Windows)')
def test_show_log_comes_forward_on_hidden_desktop():
    from hidden_desktop import run
    root = Path(__file__).resolve().parents[1]
    env = dict(os.environ, LUXACRIS_FOREGROUND_TESTS='1', LUXACRIS_ON_HIDDEN_DESKTOP='1', PYTHONIOENCODING='utf-8')
    status, output = run([sys.executable, '-m', 'pytest', '-q', '-p', 'no:cacheprovider', '-rs',
                          f'{Path(__file__).resolve()}::test_show_log_comes_forward'], env=env, cwd=root, timeout=300)
    assert status == 0, output[-6000:]
    assert ' passed' in output and 'skipped' not in output, output[-3000:]


@pytest.mark.skipif(not ON_HIDDEN_DESKTOP or not FOREGROUND,
                    reason='Runs only on the hidden desktop (test_show_log_comes_forward_on_hidden_desktop)')
def test_show_log_comes_forward(tmp_path, monkeypatch):
    import ctypes
    user32 = ctypes.WinDLL('user32')
    user32.GetActiveWindow.restype = ctypes.c_void_p
    qapp()
    monkeypatch.setattr(MpvBackend, 'start', lambda *a, **k: None)
    settings = QSettings(str(tmp_path / 'local.ini'), QSettings.Format.IniFormat)
    window = LocalPlayerWindow(settings=settings, library=Library(tmp_path / 'library.json'))
    monkeypatch.setattr(window.backend, 'command', lambda *args: None)
    try:
        window.move(100, 100)
        window.show()
        window.activateWindow()
        pump(400)
        assert QApplication.activeWindow() is window
        window._error('Could not open the video: unrecognized file format. See Playback log for details.')
        pump(200)
        focus = QApplication.focusWidget()
        banner, log = window.error_banner, window.log_window
        click(banner.log_button)
        pump(400)
        assert log.isVisible() and QApplication.activeWindow() is log
        # Windows' own active window (GetForegroundWindow is NULL on a desktop that is not the input one)
        assert user32.GetActiveWindow() == int(log.winId()), 'Windows activated the Playback log'
        assert 'Could not open the video' in log.view.toPlainText()
        click(log.copy_button)
        assert conftest.PLAYBACK_LOG[-1][0] == 'clipboard' and log.status.text().startswith('Copied ')
        # back in the player: Close takes the click, the keyboard stays where it was
        window.activateWindow()
        pump(300)
        assert QApplication.activeWindow() is window
        click(banner.close_button)
        assert banner.isHidden() and QApplication.focusWidget() is focus
        # Close from the keyboard: Tab reaches it, Space presses it, the keyboard goes back to the page
        window._error('Could not open the video: again')
        pump(200)
        banner.close_button.setFocus(Qt.FocusReason.TabFocusReason)
        pump(50)
        assert QApplication.focusWidget() is banner.close_button
        QTest.keyClick(banner.close_button, Qt.Key.Key_Space)
        pump(200)
        assert banner.isHidden() and QApplication.focusWidget() in (window.home.list, window.home.open_button)
    finally:
        window.close()
        pump(100)
