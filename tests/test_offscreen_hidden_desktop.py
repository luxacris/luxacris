# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""luxacris.offscreen.Keeper with real activation, on a hidden Win32 desktop (LUXACRIS_HIDDEN_DESKTOP_TESTS=1):
a window nobody parked, shown while the keeper is installed (a widget's or a bare QWindow), is already off-screen
when Windows shows it and is not activated there; without the keeper the same window comes up on the screen,
activated. A window made through Win32 is found by the keeper's sweep and put off-screen.
The package check (luxacris.package_check) relies on it for any window it does not park itself."""
import json
import os
from pathlib import Path
import sys

import pytest

HIDDEN_DESKTOP = os.environ.get('LUXACRIS_HIDDEN_DESKTOP_TESTS') == '1'
ROOT = Path(__file__).resolve().parents[1]

# Runs on the hidden desktop: shows a window with the keeper installed or not, and prints where Windows
# showed it (WM_WINDOWPOSCHANGED with SWP_SHOWWINDOW) and whether it became its thread's active window
# (GetForegroundWindow reads the input desktop's, not this one's).
CHILD = r'''
import ctypes, json, sys
from ctypes import wintypes
sys.path.insert(0, 'tests')
from hidden_desktop import off_the_input_desktop
if not off_the_input_desktop():
    print(json.dumps({'error': 'not on a hidden desktop'}))
    sys.exit(3)
from PySide6.QtCore import QAbstractNativeEventFilter, QCoreApplication, QElapsedTimer
from PySide6.QtGui import QWindow
from PySide6.QtWidgets import QApplication, QWidget
from luxacris import offscreen


class WINDOWPOS(ctypes.Structure):
    _fields_ = [('hwnd', wintypes.HWND), ('after', wintypes.HWND), ('x', ctypes.c_int), ('y', ctypes.c_int),
                ('cx', ctypes.c_int), ('cy', ctypes.c_int), ('flags', wintypes.UINT)]


class Shown(QAbstractNativeEventFilter):
    def __init__(self):
        super().__init__()
        self.at = {}

    def nativeEventFilter(self, kind, message):
        msg = wintypes.MSG.from_address(int(message))
        if msg.message == 0x0047:                    # WM_WINDOWPOSCHANGED
            pos = WINDOWPOS.from_address(msg.lParam)
            if pos.flags & 0x0040:                   # SWP_SHOWWINDOW
                self.at.setdefault(int(msg.hWnd or 0), []).append((pos.x, pos.y))
        return False, 0


app = QApplication([])
shown = Shown()
app.installNativeEventFilter(shown)
mode = sys.argv[1]
keeper = offscreen.Keeper(app, sweep_ms=offscreen.SWEEP_MS) if mode != 'plain' else None
user32 = ctypes.WinDLL('user32')
user32.GetActiveWindow.restype = wintypes.HWND
user32.CreateWindowExW.restype = wintypes.HWND
user32.CreateWindowExW.argtypes = [wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD, ctypes.c_int,
                                   ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.HWND, wintypes.HMENU,
                                   wintypes.HINSTANCE, wintypes.LPVOID]
user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
made_at = None
if mode == 'win32':
    # WS_OVERLAPPEDWINDOW, made outside Qt (Qt sends no event for it) and shown without activation
    # (SW_SHOWNOACTIVATE): the sweep must not activate it either.
    hwnd = int(user32.CreateWindowExW(0, 'STATIC', 'Made outside Qt', 0x00CF0000, 100, 100, 320, 180,
                                      None, None, None, None))
    user32.ShowWindow(hwnd, 4)
    window = None
    rect = wintypes.RECT()
    user32.GetWindowRect(hwnd, ctypes.byref(rect))
    made_at = [rect.left, rect.top]
elif mode == 'qwindow':
    window = QWindow()
    window.resize(320, 180)
    window.setPosition(100, 100)
    window.show()
else:
    window = QWidget()
    window.resize(320, 180)
    window.move(100, 100)
    window.show()
timer = QElapsedTimer()
timer.start()
while timer.elapsed() < 1000:
    app.processEvents()
if window is not None:
    hwnd = int(window.winId())
rect = wintypes.RECT()
user32.GetWindowRect(hwnd, ctypes.byref(rect))
print(json.dumps({'shown_at': shown.at.get(hwnd), 'made_at': made_at, 'rect': [rect.left, rect.top],
                  'on_screen': offscreen.on_screen(window) if window is not None else None,
                  'active': int(user32.GetActiveWindow() or 0) == hwnd,
                  'moved': keeper.moved if keeper else None, 'strays': keeper.strays if keeper else None}))
'''


def show_on_hidden_desktop(mode):
    from hidden_desktop import run
    status, output = run([sys.executable, '-c', CHILD, mode], env=dict(os.environ, PYTHONIOENCODING='utf-8'),
                         cwd=ROOT, timeout=120)
    assert status == 0, output[-3000:]
    return json.loads(output.strip().splitlines()[-1])


@pytest.mark.skipif(not HIDDEN_DESKTOP or os.name != 'nt', reason='Opt-in: LUXACRIS_HIDDEN_DESKTOP_TESTS=1 (Windows)')
def test_the_keeper_keeps_an_unparked_window_off_the_screen_and_not_activated():
    sys.path.insert(0, str(Path(__file__).parent))
    plain = show_on_hidden_desktop('plain')
    assert plain['on_screen'] and plain['active'], ('without the keeper: on screen, activated', plain)
    kept = show_on_hidden_desktop('keeper')
    assert kept['shown_at'], ('Windows showed it at', kept)
    assert all(x <= -9000 and y <= -9000 for x, y in kept['shown_at']) and not kept['on_screen'], kept
    assert not kept['active'] and kept['moved'] >= 1 and kept['strays'] == [], kept


@pytest.mark.skipif(not HIDDEN_DESKTOP or os.name != 'nt', reason='Opt-in: LUXACRIS_HIDDEN_DESKTOP_TESTS=1 (Windows)')
def test_the_keeper_keeps_a_bare_qt_window_off_the_screen_and_not_activated():
    sys.path.insert(0, str(Path(__file__).parent))
    kept = show_on_hidden_desktop('qwindow')
    assert kept['shown_at'], ('Windows showed it at', kept)
    assert all(x <= -9000 and y <= -9000 for x, y in kept['shown_at']) and not kept['on_screen'], kept
    assert not kept['active'] and kept['moved'] >= 1 and kept['strays'] == [], kept


@pytest.mark.skipif(not HIDDEN_DESKTOP or os.name != 'nt', reason='Opt-in: LUXACRIS_HIDDEN_DESKTOP_TESTS=1 (Windows)')
def test_the_keepers_sweep_puts_a_win32_window_off_the_screen_and_records_it():
    sys.path.insert(0, str(Path(__file__).parent))
    swept = show_on_hidden_desktop('win32')
    assert swept['made_at'] == [100, 100], ('made outside Qt, it shows where it was made', swept)
    assert swept['rect'][0] <= -9000 and swept['rect'][1] <= -9000 and not swept['active'], swept
    assert {'class': 'Static', 'title': 'Made outside Qt', 'process': 'this'} in swept['strays'], swept
    assert all(stray['process'] == 'this' for stray in swept['strays']), swept
