# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""A tour on the real player (local_tour, docs/dev/control.md) on a hidden Win32 desktop: real mpv, real
activation and keys as Windows sends them. Opt-in: LUXACRIS_HIDDEN_DESKTOP_TESTS=1 (Windows). The user's
foreground never changes (docs/dev/testing.md)."""
import os
from pathlib import Path
import sys
import time

import pytest
from PySide6.QtWidgets import QApplication

from conftest import FOREGROUND, ON_HIDDEN_DESKTOP  # set by the outer test only
from luxacris import local_tour
from test_local_tour import LONG_LOOK, LONG_TITLE, results, write_tour

HIDDEN_DESKTOP = os.environ.get('LUXACRIS_HIDDEN_DESKTOP_TESTS') == '1'


@pytest.mark.skipif(not HIDDEN_DESKTOP or os.name != 'nt', reason='Opt-in: LUXACRIS_HIDDEN_DESKTOP_TESTS=1 (Windows)')
def test_a_real_tour_on_a_hidden_desktop():
    """Runs test_a_real_tour (real mpv, activation and keys from Windows) on a separate, never-shown
    desktop: the user's foreground never changes."""
    sys.path.insert(0, str(Path(__file__).parent))
    from hidden_desktop import run
    root = Path(__file__).resolve().parents[1]
    env = dict(os.environ, LUXACRIS_FOREGROUND_TESTS='1', LUXACRIS_ON_HIDDEN_DESKTOP='1', PYTHONIOENCODING='utf-8')
    status, output = run([sys.executable, '-m', 'pytest', '-q', '-p', 'no:cacheprovider', '-rs',
                          f'{Path(__file__).resolve()}::test_a_real_tour'], env=env, cwd=root, timeout=300)
    assert status == 0, output[-6000:]
    assert ' passed' in output and 'skipped' not in output, output[-3000:]


def pump(ms):
    end = time.monotonic() + ms / 1000
    while time.monotonic() < end:
        QApplication.processEvents()
        time.sleep(0.005)


def windows_key(vk):
    """A key pressed as Windows sends it: to the window with the keyboard focus (this thread's), the
    character made from it by the event loop (TranslateMessage)."""
    import ctypes
    from ctypes import wintypes
    user32 = ctypes.WinDLL('user32')
    user32.GetFocus.restype = wintypes.HWND
    user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    focus = user32.GetFocus()
    assert focus, 'no window of this thread has the keyboard'
    user32.PostMessageW(focus, 0x0100, vk, 1)                               # WM_KEYDOWN
    pump(30)
    user32.PostMessageW(focus, 0x0101, vk, 1 | (1 << 30) | (1 << 31))       # WM_KEYUP
    pump(40)


def ctrl_key(vk):
    """Ctrl+<vk> as Windows sends it: Ctrl held in the thread's key state (as Qt reads it), then the key."""
    import ctypes
    user32 = ctypes.WinDLL('user32')
    keys = (ctypes.c_ubyte * 256)()
    user32.GetKeyboardState(keys)
    keys[0x11] = keys[0xA2] = 0x80                                          # VK_CONTROL, VK_LCONTROL held
    user32.SetKeyboardState(keys)
    try:
        windows_key(vk)
    finally:
        keys[0x11] = keys[0xA2] = 0
        user32.SetKeyboardState(keys)
    pump(100)


def visible_windows():
    """The visible top-level windows of this process: {hwnd: (width, height)} in device pixels."""
    import ctypes
    from ctypes import wintypes
    user32 = ctypes.WinDLL('user32')
    found = {}
    proc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def each(hwnd, _):
        owner = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
        name = ctypes.create_unicode_buffer(64)
        user32.GetClassNameW(hwnd, name, 64)
        if owner.value == os.getpid() and user32.IsWindowVisible(hwnd) and name.value.startswith('Qt'):
            rect = wintypes.RECT()
            user32.GetWindowRect(hwnd, ctypes.byref(rect))
            found[int(hwnd)] = (rect.right - rect.left, rect.bottom - rect.top)
        return True
    user32.EnumWindows(proc(each), 0)
    return found


@pytest.mark.skipif(not ON_HIDDEN_DESKTOP or not FOREGROUND,
                    reason='Runs only on the hidden desktop (test_a_real_tour_on_a_hidden_desktop)')
def test_a_real_tour(tmp_path):
    """A note typed with real keys at the active player (the letters the player binds among them) is the
    note's and is saved; two steps leave one card, its window as large as Qt draws it; P with the settings
    sheet open starts a note, and Ctrl+W while one is typed still closes the file."""
    from PySide6.QtCore import QSettings
    from luxacris.config import executable
    from luxacris.local_app import LocalPlayerWindow
    from luxacris.local_library import Library
    from local_fixtures import write_y4m
    if not executable('mpv'):
        pytest.skip('mpv is not installed (run setup.ps1)')
    QApplication.instance() or QApplication([])
    clip = write_y4m(tmp_path / 'clip.y4m', 20)
    tour = write_tour(tmp_path, [
        {'title': LONG_TITLE, 'look_for': LONG_LOOK,
         'actions': [{'cmd': 'open', 'path': clip.name}, {'cmd': 'set', 'page': 'repeat', 'row': 'This video'}]},
        {'title': 'Two', 'look_for': 'the second step', 'actions': [{'cmd': 'seek', 'time': 2}, {'cmd': 'pause'}]}])
    settings = QSettings(str(tmp_path / 'local.ini'), QSettings.Format.IniFormat)
    window = LocalPlayerWindow(settings=settings, library=Library(tmp_path / 'library.json'))
    try:
        window.resize(1280, 720)
        window.move(100, 100)
        window.show()
        window.activateWindow()                     # the hidden desktop's: the user's foreground is not touched
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline and not window.backend.connected:
            pump(20)
        runner = local_tour.start(window, tour)
        deadline = time.monotonic() + 30
        while runner.running and time.monotonic() < deadline:
            pump(50)
        assert not runner.running and window.loaded, runner.waiting
        pump(300)
        muted, full = window.mute.isChecked(), window.isFullScreen()
        windows_key(0x50)                           # P
        assert runner.note_text == '' and runner.card.note.isVisible()
        for character in 'soft edges':              # S, F and Space are the player's keys otherwise
            windows_key(ord(character.upper()))
        assert runner.card.note.text().replace(local_tour.ZERO_WIDTH, '') == 'Note: soft edges▏'
        windows_key(0x08)                           # Backspace
        windows_key(ord('S'))
        windows_key(0x0D)                           # Enter keeps it
        saved = results(runner)['steps'][0]
        assert (saved['answer'], saved['note']) == ('problem', 'soft edges')
        assert (window.mute.isChecked(), window.isFullScreen(), window.compare.isChecked()) == (muted, full, False)
        windows_key(0x0D)                           # Next
        deadline = time.monotonic() + 15
        while runner.running and time.monotonic() < deadline:
            pump(50)
        pump(300)
        assert runner.index == 1 and not runner.running
        card = runner.card
        cards = [w for w in QApplication.topLevelWidgets() if isinstance(w, local_tour.TourCard) and w.isVisible()]
        assert cards == [card]
        shown = visible_windows()
        controls = window.controls if window.controls.isVisible() else None
        assert set(shown) == {int(w.winId()) for w in (window, card, controls) if w is not None}
        ratio = card.devicePixelRatioF()
        width, height = shown[int(card.winId())]
        assert abs(width - card.width() * ratio) <= 1 and abs(height - card.height() * ratio) <= 1, \
            'the card window is not the size Qt draws: what it showed before stays drawn below'
        # P with the settings sheet open (a real, activated popup, which holds the keys) starts a note.
        window.toggle_block('video')
        pump(300)
        menu = window.settings_menu
        assert menu.isVisible() and QApplication.activePopupWidget() is menu
        windows_key(0x50)
        assert runner.note_text == '' and not menu.isVisible()
        window.activateWindow()
        pump(200)
        windows_key(ord('A'))
        ctrl_key(ord('W'))                          # a chord is not the note's: Ctrl+W closes the file
        deadline = time.monotonic() + 10
        while window.loaded and time.monotonic() < deadline:
            pump(50)
        assert runner.note_text == 'a' and not window.loaded
    finally:
        window.close()
        pump(300)
