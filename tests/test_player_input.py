# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Keys and the mouse pointer while watching (user reports, full screen on Windows 11).

1. Space showed the playback info overlay. A click on a control activated the
   control bar (a separate tool window) and focused the clicked button; the
   shortcut filter then left Space to that focused button, so after a click on
   the info button Space toggled the overlay instead of play/pause.
2. The pointer never hid over the playing video. mpv disables its embedded
   child window (WS_DISABLED), so the mouse and WM_SETCURSOR reach the Qt
   VideoSurface and mpv's cursor-autohide never sees the pointer.
3. Shortcuts died away from the video. When the activated control bar hid
   after 2.5 s idle, Windows left the activation on the hidden bar, where Qt has
   no focus widget: every key was dropped until a click on the video.

The bar now never takes activation (WindowDoesNotAcceptFocus), Space never goes
to one of its buttons, the player's keys also act while its settings menu is
open, and the bar hides the pointer over the playing video when it hides itself.

Routine tests run off-screen and never activate anything. The real activation
(WM_MOUSEACTIVATE, Windows' active and focus windows, the popup) is checked on a
hidden Win32 desktop with LUXACRIS_HIDDEN_DESKTOP_TESTS=1 (opt-in).
"""
import ctypes
import os
import sys
import time
from pathlib import Path

import pytest
from PySide6.QtCore import QEvent, QPoint, QSettings, Qt
from PySide6.QtGui import QKeyEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

import conftest
from conftest import FOREGROUND, ON_HIDDEN_DESKTOP  # set by the outer test only
from luxacris import player_ui
from luxacris.app import PlayerWindow
from luxacris.backend import MpvBackend
from luxacris.local_app import LocalPlayerWindow
from luxacris.local_library import Library
from isolation import require_isolated

K, M = Qt.Key, Qt.KeyboardModifier
HIDDEN_DESKTOP = os.environ.get('LUXACRIS_HIDDEN_DESKTOP_TESTS') == '1'


def qapp():
    return QApplication.instance() or QApplication([])


def make_window(kind, tmp_path, monkeypatch):
    require_isolated('test_player_input.make_window')
    qapp()
    monkeypatch.setattr(MpvBackend, 'start', lambda *a, **k: None)
    settings = QSettings(str(tmp_path / f'{kind}.ini'), QSettings.Format.IniFormat)
    if kind == 'local':
        window = LocalPlayerWindow(settings=settings, library=Library(tmp_path / 'library.json'))
        window.stack.setCurrentWidget(window.video)   # the video page, as with a file open
    else:
        window = PlayerWindow(settings=settings)
    calls = []
    monkeypatch.setattr(window.backend, 'command', lambda *args: calls.append(args))
    window.loaded, window.paused, window.duration = True, False, 100.0
    pauses = []
    monkeypatch.setattr(window, 'toggle_pause', lambda: pauses.append(True))
    return window, pauses


def press(window, key, watched=None, modifiers=M.NoModifier):
    return window.eventFilter(watched or window.video, QKeyEvent(QEvent.Type.KeyPress, key, modifiers))


@pytest.mark.parametrize('kind', ['local', 'youtube'])
@pytest.mark.parametrize('vk, qt, text, char, key', [
    (0xBB, K.Key_BracketRight, '\x1d', '+', K.Key_Plus),        # the German main "+": Qt says "]"
    (0xBD, K.Key_Underscore, '\x1f', '-', K.Key_Minus),         # "-" on Swiss and Nordic layouts: Qt says "_"
])
def test_ctrl_and_a_symbol_key_is_ctrl_and_its_symbol(kind, vk, qt, text, char, key, tmp_path, monkeypatch):
    """Ctrl + the German layout's main "+" key: Windows types the control character 0x1D, which Qt reports as
    "]" (Ctrl + "-" on Swiss and Nordic layouts: 0x1F, "_"). Both players read the symbol the layout types for
    the key, so Ctrl++ and Ctrl+- act (the Local Player's Audio delay +10 and -10 ms)."""
    from luxacris import local_features
    chars = {(vk, False): char}
    monkeypatch.setattr(local_features, 'layout_char', lambda vk, shift=False: chars.get((vk, shift), ''))
    window, _ = make_window(kind, tmp_path, monkeypatch)
    seen = []
    real = window.key_action
    monkeypatch.setattr(window, 'key_action', lambda key, modifiers: seen.append(key) or real(key, modifiers))
    try:
        routed(monkeypatch, window, window.video)
        event = QKeyEvent(QEvent.Type.KeyPress, qt, M.ControlModifier, 0, vk, 0, text)
        consumed = window.eventFilter(window.video, event)
        assert seen == [key]
        if kind == 'local':
            assert consumed and real(key, M.ControlModifier) is not None
            assert real(qt, M.ControlModifier) is None          # what Qt alone named it
    finally:
        window.close()


@pytest.mark.parametrize('kind', ['local', 'youtube'])
def test_the_digit_row_seeks_on_layouts_that_type_symbols_there(kind, tmp_path, monkeypatch):
    """On AZERTY the digit row types & é " ' ( - è _ ç à without Shift: its keys (VK_1 ... VK_0) jump to 10 % ...
    0 % in both players as the digits do, Ctrl + the 1 key is Ctrl+1 (the Local Player's Audio block) and
    Alt + it Alt+1 (its window at 100 %). A symbol an action takes keeps it: Ctrl + AZERTY's "-" (the 6 key) is
    Ctrl+- (Audio delay -10 ms). Shift types the digit itself there; AltGr (Ctrl+Alt) keeps its symbol."""
    window, _ = make_window(kind, tmp_path, monkeypatch)
    calls, seen = [], []
    monkeypatch.setattr(window.backend, 'command', lambda *args: calls.append(args))
    real = window.key_action
    monkeypatch.setattr(window, 'key_action', lambda key, modifiers: seen.append(key) or real(key, modifiers))

    def press(key, vk, text, modifiers=M.NoModifier):
        calls.clear(), seen.clear()
        return window.eventFilter(window.video, QKeyEvent(QEvent.Type.KeyPress, key, modifiers, 0, vk, 0, text))
    try:
        routed(monkeypatch, window, window.video)
        assert press(K.Key_Ampersand, 0x31, '&') is True
        assert seen == [K.Key_Ampersand, K.Key_1] and calls == [('seek', 10, 'absolute-percent+exact')]
        assert press(K.Key_Agrave, 0x30, '\u00e0') is True and calls == [('seek', 0, 'absolute-percent+exact')]
        assert press(K.Key_Egrave, 0x37, '\u00e8') is True and calls == [('seek', 70, 'absolute-percent+exact')]
        assert press(K.Key_1, 0x31, '1', M.ShiftModifier) is True and seen == [K.Key_1]   # Shift: the digit itself
        assert press(K.Key_At, 0x30, '@', M.ControlModifier | M.AltModifier) is False and calls == []   # AltGr+à
        assert press(K.Key_Ampersand, 0xBA, '&') is False and calls == []      # another key typing "&"
        if kind == 'local':
            blocks = []
            monkeypatch.setattr(window, 'toggle_block', lambda page: blocks.append(page))
            assert press(K.Key_Ampersand, 0x31, '', M.ControlModifier) is True and blocks == ['audio']
            assert seen == [K.Key_Ampersand, K.Key_1]
            delays = []
            monkeypatch.setattr(window, 'nudge_audio_delay', lambda step: delays.append(step), raising=False)
            assert press(K.Key_Minus, 0x36, '', M.ControlModifier) is True
            assert seen == [K.Key_Minus] and blocks == ['audio']             # Audio delay, not the Post block
            sizes = []
            monkeypatch.setattr(window, 'size_window', lambda scale: sizes.append(scale))
            assert press(K.Key_Ampersand, 0x31, '&', M.AltModifier) is True and sizes == [1.0]   # Alt+1: 100 %
            assert seen == [K.Key_Ampersand, K.Key_1]
        else:
            assert press(K.Key_Ampersand, 0x31, '', M.ControlModifier) is False   # no Ctrl+1 here
            assert press(K.Key_Ampersand, 0x31, '&', M.AltModifier) is False and calls == []   # nor Alt+1
    finally:
        window.close()


def routed(monkeypatch, active, focus, popup=None):
    """Where Windows and Qt put activation and focus (tests never activate)."""
    monkeypatch.setattr(QApplication, 'activeWindow', staticmethod(lambda: active))
    monkeypatch.setattr(QApplication, 'focusWidget', staticmethod(lambda: focus))
    monkeypatch.setattr(QApplication, 'activePopupWidget', staticmethod(lambda: popup))


# -- 1 and 3: the control bar never takes activation or Space -----------------

@pytest.mark.parametrize('kind', ['local', 'youtube'])
def test_the_control_bar_never_takes_activation(kind, tmp_path, monkeypatch):
    # conftest gives every test window WindowDoesNotAcceptFocus; this checks the player's own flag.
    monkeypatch.setattr(conftest, 'background_window', lambda window: None)
    window, _ = make_window(kind, tmp_path, monkeypatch)
    try:
        flags = window.controls.windowFlags()
        assert flags & Qt.WindowType.WindowDoesNotAcceptFocus
        assert flags & Qt.WindowType.Tool and window.controls.testAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        assert window.settings_menu.windowType() == Qt.WindowType.Popup   # menus still take the keyboard
    finally:
        window.close()


@pytest.mark.parametrize('kind', ['local', 'youtube'])
def test_a_control_bar_click_brings_the_keys_to_the_player(kind, tmp_path, monkeypatch):
    """A click on the control bar while another application is active (no window of ours is): the player
    window takes the activation, so the keys come to it, not to that application until a click on the
    video. Not while one of ours is active, nor while the player may not activate (attached to the
    browser). Activation is recorded, never done (tests never activate a window)."""
    window, _ = make_window(kind, tmp_path, monkeypatch)
    activated = []
    monkeypatch.setattr(window, 'activateWindow', lambda: activated.append(True))
    monkeypatch.setattr(window, '_may_activate', lambda: True)
    try:
        for active, expected in ((None, [True]), (window, []), (window.settings_menu, [])):
            monkeypatch.setattr(QApplication, 'activeWindow', staticmethod(lambda active=active: active))
            activated.clear()
            QTest.mouseClick(window.mute, Qt.MouseButton.LeftButton)
            assert activated == expected, active
        activated.clear()
        QTest.mouseClick(window.video, Qt.MouseButton.LeftButton)      # the player's own window activates itself
        monkeypatch.setattr(QApplication, 'activeWindow', staticmethod(lambda: None))
        QTest.mouseClick(window.video, Qt.MouseButton.LeftButton)
        assert activated == []
        monkeypatch.setattr(window, '_may_activate', lambda: False)
        QTest.mouseClick(window.mute, Qt.MouseButton.LeftButton)
        assert activated == []
    finally:
        window.close()


@pytest.mark.parametrize('kind', ['local', 'youtube'])
def test_space_pauses_with_a_clicked_control_bar_button_focused(kind, tmp_path, monkeypatch):
    window, pauses = make_window(kind, tmp_path, monkeypatch)
    try:
        bar_buttons = [window.play, window.mute, window.cc, window.theater_button, window.fullscreen_button]
        if kind == 'local':     # the six block buttons and their overflow button in place of the gear
            bar_buttons += [window.info_button, window.previous_button, window.next_button,
                            *window.menu_block_buttons.values(), window.menu_overflow]
        else:
            bar_buttons.append(window.gear)
        for button in bar_buttons:
            for active in (window, window.controls):   # before or after Windows activated the bar
                routed(monkeypatch, active, button)
                pauses.clear()
                info = getattr(window, 'info_visible', None)
                assert press(window, K.Key_Space, button) is True, button.toolTip()
                assert pauses == [True], button.toolTip()
                assert getattr(window, 'info_visible', None) == info
                assert not window.settings_menu.isVisible()
        if kind == 'local':
            # I is still the overlay's key, whatever is focused.
            routed(monkeypatch, window, window.info_button)
            assert press(window, K.Key_I) is True and window.info_visible
            window.toggle_info()
    finally:
        window.close()


def test_space_still_presses_a_focused_button_outside_the_bar(tmp_path, monkeypatch):
    """Keyboard users keep Space on a button they tabbed to (the home page's Open button)."""
    window, pauses = make_window('local', tmp_path, monkeypatch)
    try:
        window._show_home()
        routed(monkeypatch, window, window.home.open_button)
        assert press(window, K.Key_Space, window.home.open_button) is False
        assert pauses == []
        # A focused slider keeps its arrows, as before (also on the bar, if it ever has focus).
        routed(monkeypatch, window, window.volume)
        window._show_video()
        assert press(window, K.Key_Right, window.volume) is False
        assert press(window, K.Key_Space, window.volume) is True and pauses == [True]
    finally:
        window.close()


@pytest.mark.parametrize('kind', ['local', 'youtube'])
def test_player_keys_act_while_the_settings_menu_is_open(kind, tmp_path, monkeypatch):
    window, pauses = make_window(kind, tmp_path, monkeypatch)
    menu = window.settings_menu
    seeks = []
    monkeypatch.setattr(window, 'seek_relative', lambda seconds: seeks.append(seconds))
    try:
        menu.toggle()
        row = menu.focusWidget() or menu
        for active in (window, menu):
            routed(monkeypatch, active, row, popup=menu)
            pauses.clear()
            assert press(window, K.Key_K, row) is True and pauses == [True]
            # The menu's own keys stay with it: rows, pages, Tab between rows.
            for key in (K.Key_Space, K.Key_Return, K.Key_Up, K.Key_Down, K.Key_Left, K.Key_Right,
                        K.Key_Escape, K.Key_Tab, K.Key_Backtab):
                assert press(window, key, row) is False, key
            assert pauses == [True] and seeks == []
        # Another popup (a context menu) keeps every key.
        routed(monkeypatch, window, window.video, popup=object())
        assert press(window, K.Key_K) is False and pauses == [True]
    finally:
        menu.hide()
        window.close()


@pytest.mark.parametrize('kind', ['local', 'youtube'])
def test_keys_act_whatever_the_pointer_and_bar_do(kind, tmp_path, monkeypatch):
    """The bar hidden or shown, the pointer anywhere: the active player gets its keys."""
    window, pauses = make_window(kind, tmp_path, monkeypatch)
    try:
        window.show()
        controls = window.controls
        controls.timer.stop()
        for pointer in (QPoint(-30000, -30000), window.video.mapToGlobal(window.video.rect().center()),
                        controls.mapToGlobal(QPoint(5, 5))):
            monkeypatch.setattr(player_ui.QCursor, 'pos', staticmethod(lambda p=pointer: p))
            for bar in (True, False):
                controls.setVisible(bar)
                routed(monkeypatch, window, window.video)
                pauses.clear()
                assert press(window, K.Key_Space) is True and pauses == [True]
                assert press(window, K.Key_K) is True and pauses == [True, True]
    finally:
        window.close()


# -- 2: the pointer hides over the playing video ------------------------------

class Pointer:
    """QCursor.pos for Controls.update_visibility (never the user's real pointer)."""

    def __init__(self, monkeypatch, point):
        self.point = point
        monkeypatch.setattr(player_ui.QCursor, 'pos', staticmethod(lambda: self.point))


def blank(window):
    video = window.video
    return video.testAttribute(Qt.WidgetAttribute.WA_SetCursor) and video.cursor().shape() == Qt.CursorShape.BlankCursor


@pytest.mark.parametrize('kind', ['local', 'youtube'])
def test_the_pointer_hides_over_the_playing_video_and_returns_on_movement(kind, tmp_path, monkeypatch):
    window, _ = make_window(kind, tmp_path, monkeypatch)
    try:
        window.show()
        qapp().processEvents()
        controls = window.controls
        controls.timer.stop()
        video = window.video
        pointer = Pointer(monkeypatch, video.mapToGlobal(QPoint(video.width() // 3, video.height() // 3)))
        controls.update_visibility()             # the pointer arrived: shown
        assert not blank(window)
        controls.last_move = time.monotonic() - controls.IDLE_HIDE + 0.5
        controls.update_visibility()
        assert not blank(window)                 # not idle long enough
        controls.last_move = time.monotonic() - controls.IDLE_HIDE - 0.1
        controls.update_visibility()
        assert blank(window) and controls.pointer_hidden
        controls.update_visibility()
        assert blank(window)                     # stays hidden while it rests
        pointer.point = pointer.point + QPoint(3, 0)   # any movement shows it again
        controls.update_visibility()
        assert not blank(window) and not video.testAttribute(Qt.WidgetAttribute.WA_SetCursor)

        def idle():
            controls.last_move = time.monotonic() - controls.IDLE_HIDE - 0.1
            controls.update_visibility()
            return blank(window)

        assert idle()
        window.paused = True                     # paused: the pointer stays
        assert not idle()
        window.paused = False
        assert idle()
        menu = window.settings_menu
        menu.toggle()                            # the settings menu open: it stays
        assert not idle()
        menu.hide()
        with monkeypatch.context() as patch:
            patch.setattr(QApplication, 'activePopupWidget', staticmethod(lambda: object()))
            assert not idle()                    # a context menu open
        assert idle()
        pointer = Pointer(monkeypatch, QPoint(-30000, -30000))
        assert not idle()                        # outside the video: nothing to hide
        pointer.point = video.mapToGlobal(QPoint(10, 10))
        assert not idle()                        # moving in is a movement
        assert idle()
        window.loaded = False                    # nothing playing
        assert not idle()
        window.loaded = True
        assert idle()
        if kind == 'local':
            window.stack.setCurrentWidget(window.home)   # the home page
            assert not idle()
            window.stack.setCurrentWidget(window.video)
            assert idle()
        window.hide()                            # hidden or minimized: shown again
        assert not blank(window) and not controls.pointer_hidden
    finally:
        window.close()


def test_the_pointer_shows_the_folder_scan_busy_cursor_again(tmp_path, monkeypatch):
    """Unhiding unsets the video's cursor, so the window's (busy) cursor shows through."""
    window, _ = make_window('local', tmp_path, monkeypatch)
    try:
        window.show()
        controls = window.controls
        controls.timer.stop()
        window.setCursor(Qt.CursorShape.BusyCursor)
        controls.show_pointer(False)
        assert window.video.cursor().shape() == Qt.CursorShape.BlankCursor
        controls.show_pointer(True)
        assert window.video.cursor().shape() == Qt.CursorShape.BusyCursor
    finally:
        window.close()


# -- real activation, focus and popup on a hidden desktop ---------------------

@pytest.mark.skipif(not HIDDEN_DESKTOP or os.name != 'nt', reason='Opt-in: LUXACRIS_HIDDEN_DESKTOP_TESTS=1 (Windows)')
def test_real_input_on_hidden_desktop():
    """Runs test_real_input with real activation, focus, popups and mpv on a
    separate, never-shown desktop: the user's foreground never changes."""
    from hidden_desktop import run
    root = Path(__file__).resolve().parents[1]
    env = dict(os.environ, LUXACRIS_FOREGROUND_TESTS='1', LUXACRIS_ON_HIDDEN_DESKTOP='1', PYTHONIOENCODING='utf-8')
    status, output = run([sys.executable, '-m', 'pytest', '-q', '-p', 'no:cacheprovider', '-rs',
                          f'{Path(__file__).resolve()}::test_real_input'], env=env, cwd=root, timeout=480)
    assert status == 0, output[-6000:]
    assert ' passed' in output and 'skipped' not in output, output[-3000:]


if os.name == 'nt':
    from ctypes import wintypes
    user32 = ctypes.WinDLL('user32', use_last_error=True)
    kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
    user32.WindowFromPoint.argtypes = [wintypes.POINT]
    user32.WindowFromPoint.restype = wintypes.HWND
    user32.GetCapture.restype = wintypes.HWND
    user32.GetForegroundWindow.restype = wintypes.HWND
    user32.SetForegroundWindow.argtypes = [wintypes.HWND]
    user32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
    user32.GetAncestor.restype = wintypes.HWND
    user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    user32.SendMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    user32.SendMessageW.restype = ctypes.c_ssize_t
    user32.ScreenToClient.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.POINT)]
    user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    user32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.GetParent.argtypes = [wintypes.HWND]
    user32.GetParent.restype = wintypes.HWND
    user32.FindWindowExW.argtypes = [wintypes.HWND, wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR]
    user32.FindWindowExW.restype = wintypes.HWND
    user32.MapVirtualKeyW.argtypes = [wintypes.UINT, wintypes.UINT]

    class GUITHREADINFO(ctypes.Structure):
        _fields_ = [('cbSize', wintypes.DWORD), ('flags', wintypes.DWORD), ('hwndActive', wintypes.HWND),
                    ('hwndFocus', wintypes.HWND), ('hwndCapture', wintypes.HWND), ('hwndMenuOwner', wintypes.HWND),
                    ('hwndMoveSize', wintypes.HWND), ('hwndCaret', wintypes.HWND), ('rcCaret', wintypes.RECT)]

    WM_KEYDOWN, WM_KEYUP, WM_MOUSEMOVE, WM_MOUSEACTIVATE = 0x100, 0x101, 0x200, 0x21
    WM_LBUTTONDOWN, WM_LBUTTONUP, MK_LBUTTON, HTCLIENT = 0x201, 0x202, 0x1, 1
    MA_ACTIVATE, MA_ACTIVATEANDEAT, MA_NOACTIVATE = 1, 2, 3
    VK = {'space': 0x20, 'escape': 0x1B, 'i': 0x49, 'k': 0x4B, 'm': 0x4D}


def pump(ms):
    end = time.monotonic() + ms / 1000
    while time.monotonic() < end:
        qapp().processEvents()
        time.sleep(0.005)


def gui_thread():
    info = GUITHREADINFO()
    info.cbSize = ctypes.sizeof(info)
    assert user32.GetGUIThreadInfo(kernel32.GetCurrentThreadId(), ctypes.byref(info))
    return info


def physical(widget, local=None):
    """Screen pixel of `widget`'s centre (or `local`), as Windows sees it."""
    top = widget.window()
    rect = wintypes.RECT()
    user32.GetWindowRect(wintypes.HWND(int(top.winId())), ctypes.byref(rect))
    point = widget.mapTo(top, local if local is not None else widget.rect().center())
    scale = top.devicePixelRatioF()
    return rect.left + round(point.x() * scale), rect.top + round(point.y() * scale)


def post_mouse(message, point, buttons):
    """Where Windows routes a real one: the capture, else the window under the point."""
    x, y = point
    hwnd = user32.GetCapture() or user32.WindowFromPoint(wintypes.POINT(x, y))
    client = wintypes.POINT(x, y)
    user32.ScreenToClient(hwnd, ctypes.byref(client))
    user32.PostMessageW(hwnd, message, buttons, (client.y & 0xFFFF) << 16 | (client.x & 0xFFFF))
    return hwnd


def hardware_click(widget, local=None):
    """A click as Windows handles a hardware one: WM_MOUSEACTIVATE to the window
    under the pointer, which activates its top-level window unless it answers
    MA_NOACTIVATE, then the button messages. Returns the answer."""
    window = widget.window()
    if hasattr(window, 'last_move'):      # the control bar: the pointer moved onto it
        window.last_move = time.monotonic()
        window.update_visibility()
        pump(50)
    point = physical(widget, local)
    hwnd = user32.GetCapture() or user32.WindowFromPoint(wintypes.POINT(*point))
    top = user32.GetAncestor(hwnd, 2)     # GA_ROOT
    answer = user32.SendMessageW(hwnd, WM_MOUSEACTIVATE, top, HTCLIENT | WM_LBUTTONDOWN << 16)
    if answer in (MA_ACTIVATE, MA_ACTIVATEANDEAT) and user32.GetForegroundWindow() != top:
        user32.SetForegroundWindow(top)
        pump(50)
    post_mouse(WM_LBUTTONDOWN, point, MK_LBUTTON)
    pump(60)
    post_mouse(WM_LBUTTONUP, point, 0)
    pump(200)
    return answer


def hardware_key(name):
    """A key press where Windows sends a real one: the GUI thread's focus window
    (the active window when nothing has focus)."""
    info = gui_thread()
    target = info.hwndFocus or info.hwndActive
    assert target, 'no window would receive the key'
    vk = VK[name]
    scan = user32.MapVirtualKeyW(vk, 0)
    user32.PostMessageW(target, WM_KEYDOWN, vk, 1 | scan << 16)
    pump(30)
    user32.PostMessageW(target, WM_KEYUP, vk, 1 | scan << 16 | 0xC0000000)
    pump(200)
    return target


@pytest.mark.skipif(not ON_HIDDEN_DESKTOP or not FOREGROUND,
                    reason='Runs only on the hidden desktop (test_real_input_on_hidden_desktop)')
@pytest.mark.parametrize('full', [False, True], ids=['windowed', 'full-screen'])
def test_real_input(full, tmp_path, monkeypatch):
    from luxacris.config import executable
    if not executable('mpv'):
        pytest.skip('mpv is not installed (run setup.ps1)')
    from local_fixtures import write_y4m
    qapp()
    settings = QSettings(str(tmp_path / 'local.ini'), QSettings.Format.IniFormat)
    window = LocalPlayerWindow(str(write_y4m(tmp_path / 'video.y4m', 60)), settings=settings,
                               library=Library(tmp_path / 'library.json'))
    try:
        window.move(100, 100)
        window.show()
        window.activateWindow()
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline and not window.loaded:
            pump(20)
        assert window.loaded
        if full:
            window.toggle_fullscreen()
        pump(800)
        if window.paused:
            window.toggle_pause()
            pump(200)
        hwnd = int(window.winId())
        controls, video = window.controls, window.video

        # mpv's embedded child window is disabled: the mouse goes to the Qt
        # video surface (why mpv cannot hide the pointer itself).
        mpv = user32.FindWindowExW(int(video.winId()), None, 'mpv', None)
        assert mpv and user32.GetWindowLongW(mpv, -16) & 0x08000000      # WS_DISABLED
        middle = physical(video, QPoint(video.width() // 3, video.height() // 3))
        assert user32.WindowFromPoint(wintypes.POINT(*middle)) == int(video.winId())

        def player_active(step):
            assert gui_thread().hwndActive == hwnd, step
            assert QApplication.activeWindow() is window, step

        def toggles(key, read, step):
            before = read()
            hardware_key(key)
            pump(150)
            assert read() != before, f'{step}: {key} did nothing'

        paused = lambda: window.paused
        player_active('start')
        toggles('space', paused, 'start')
        toggles('space', paused, 'start')

        # 1. A click on the info button: the bar does not activate, Space pauses.
        assert hardware_click(window.info_button) == MA_NOACTIVATE
        assert window.info_visible
        player_active('after a click on the info button')
        toggles('space', paused, 'info button clicked')
        assert window.info_visible, 'Space toggled the info overlay'
        toggles('i', lambda: window.info_visible, 'info button clicked')   # I is the overlay's key
        assert hardware_click(window.play) == MA_NOACTIVATE                 # play again
        assert not window.paused
        player_active('after a click on play')
        toggles('space', paused, 'play clicked')
        toggles('space', paused, 'play clicked')

        # 3. The bar hides after the idle time: keys still reach the player.
        controls.last_move = time.monotonic() - controls.IDLE_HIDE - 0.1
        pump(400)
        assert not controls.isVisible()
        player_active('bar hidden')
        toggles('m', window.mute.isChecked, 'bar hidden')
        toggles('m', window.mute.isChecked, 'bar hidden')
        toggles('space', paused, 'bar hidden')
        toggles('space', paused, 'bar hidden')

        # The settings menu (a real popup): the player's keys act while it is
        # open; Escape closes it and the player has the keyboard again.
        menu = window.settings_menu
        pump(400)                                   # a later click, not a double-click
        hardware_click(window.menu_block_buttons['audio'])   # a block button (in place of the gear)
        assert menu.isVisible() and QApplication.activePopupWidget() is menu
        toggles('k', paused, 'settings menu open')
        toggles('k', paused, 'settings menu open')
        assert menu.isVisible()
        hardware_key('escape')
        pump(200)
        assert not menu.isVisible()
        player_active('after the settings menu')
        toggles('space', paused, 'after the settings menu')
        toggles('space', paused, 'after the settings menu')
        # Closed by a click on the video instead (which also pauses).
        pump(400)
        hardware_click(window.menu_block_buttons['audio'])   # a block button (in place of the gear)
        assert menu.isVisible()
        hardware_click(video, QPoint(video.width() // 3, video.height() // 3))
        pump(200)
        assert not menu.isVisible()
        player_active('menu closed by the video')
        if window.paused:
            window.toggle_pause()
            pump(200)
        controls.last_move = time.monotonic() - controls.IDLE_HIDE - 0.1
        pump(400)
        player_active('menu closed, bar hidden')
        toggles('space', paused, 'menu closed, bar hidden')
        toggles('space', paused, 'menu closed, bar hidden')

        # 2. The pointer: hidden over the playing video when idle, back on movement.
        assert not window.paused
        point = [video.mapToGlobal(QPoint(video.width() // 3, video.height() // 3))]
        monkeypatch.setattr(player_ui.QCursor, 'pos', staticmethod(lambda: point[0]))
        post_mouse(WM_MOUSEMOVE, middle, 0)         # the pointer is over the video surface
        pump(300)
        assert not controls.pointer_hidden
        controls.last_move = time.monotonic() - controls.IDLE_HIDE - 0.1
        pump(300)
        assert controls.pointer_hidden and video.cursor().shape() == Qt.CursorShape.BlankCursor
        point[0] = point[0] + QPoint(4, 2)
        post_mouse(WM_MOUSEMOVE, (middle[0] + 4, middle[1] + 2), 0)
        pump(300)
        assert not controls.pointer_hidden and video.cursor().shape() != Qt.CursorShape.BlankCursor
        controls.last_move = time.monotonic() - controls.IDLE_HIDE - 0.1
        pump(300)
        assert controls.pointer_hidden
        toggles('space', paused, 'pointer hidden')   # paused: the pointer is back
        pump(300)
        assert window.paused and not controls.pointer_hidden
    finally:
        window.close()
        pump(300)
