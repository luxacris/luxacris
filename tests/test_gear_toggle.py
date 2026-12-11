# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""The settings gear toggles the settings menu: a press on it while the menu is
open closes the menu, every time. The local player's seven block buttons do the same
for their own block, and switch the menu to theirs while another block is open
(local-player-menus.md, Control bar).

On Windows the open menu (a Qt.Popup) holds the mouse capture, so a press on
the gear arrives at the popup. Qt closed the popup and then delivered the same
press to the gear, which sits in another window (the control bar), so
WA_NoMouseReplay did not stop it: the gear's click reopened the menu. Only
when the popup had lost the capture did the press reach the control bar
directly, and then the gear worked.

Routine tests run off-screen, where the menu is a non-activating tool window
(conftest), and reproduce that delivery by hand. The real popup is checked on
a hidden Win32 desktop with LUXACRIS_HIDDEN_DESKTOP_TESTS=1 (opt-in): real mouse
capture, activation and mpv, never on the user's desktop.
"""
import ctypes
import os
import sys
import time
from pathlib import Path

import pytest
from PySide6.QtCore import QEvent, QObject, QPoint, QPointF, QSettings, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QPushButton

from conftest import FOREGROUND, ON_HIDDEN_DESKTOP  # set by the outer test only
from luxacris.app import PlayerWindow
from luxacris.backend import MpvBackend
from luxacris.local_app import LocalPlayerWindow
from luxacris.local_library import Library
from isolation import require_isolated

LEFT, NONE = Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier
HIDDEN_DESKTOP = os.environ.get('LUXACRIS_HIDDEN_DESKTOP_TESTS') == '1'


def qapp():
    return QApplication.instance() or QApplication([])


def make_window(kind, tmp_path, monkeypatch):
    require_isolated('test_gear_toggle.make_window')
    qapp()
    monkeypatch.setattr(MpvBackend, 'start', lambda *a, **k: None)
    settings = QSettings(str(tmp_path / f'{kind}.ini'), QSettings.Format.IniFormat)
    if kind == 'local':
        window = LocalPlayerWindow(settings=settings, library=Library(tmp_path / 'library.json'))
        window.stack.setCurrentWidget(window.video)   # the video page: a full-width bar, as with a file open
    else:
        window = PlayerWindow(settings=settings)
    monkeypatch.setattr(window.backend, 'command', lambda *args: None)
    window.show()
    # The control bar shows only while the player is the active window; tests
    # never activate it, so place and show the bar by hand.
    controls = window.controls
    controls.timer.stop()
    controls.setGeometry(controls.bar_rect())
    controls.show()
    qapp().processEvents()
    assert gear_of(window).isVisible()
    return window


def gear_of(window):
    """The YouTube player's gear; the local player's Audio block button."""
    return window.menu_block_buttons['audio'] if isinstance(window, LocalPlayerWindow) else window.gear


def first_page(window):
    """The page the gear opens: the YouTube player's main page; the local player's Audio block."""
    return 'audio' if isinstance(window, LocalPlayerWindow) else 'main'


def open_menu(window):
    """What Space on a focused gear or the right-click menu does: open the menu."""
    menu = window.settings_menu
    menu.open_block('audio') if isinstance(window, LocalPlayerWindow) else menu.toggle()


class Presses(QObject):
    """Counts mouse presses that reach a widget."""

    def __init__(self, widget):
        super().__init__()
        self.count = 0
        widget.installEventFilter(self)

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Type.MouseButtonPress:
            self.count += 1
        return False


def center(widget):
    return widget.mapToGlobal(widget.rect().center())


def send(widget, kind, point):
    event = QMouseEvent(kind, QPointF(widget.mapFromGlobal(point)), QPointF(point), LEFT,
                        Qt.MouseButton.NoButton if kind == QEvent.Type.MouseButtonRelease else LEFT, NONE)
    QApplication.sendEvent(widget, event)


def click_like_windows(window, widget, capture=True, apart=False):
    """A click on `widget` (in the control bar) while the settings menu is open,
    as Windows and Qt deliver it on a real desktop (test_real_popup_gear_toggle).

    With `capture`, the press goes to the popup, which holds the mouse capture.
    If the popup itself gets it, Qt closes the popup and gives the same press to
    the widget under the pointer in the other window; the release follows it.
    Without the capture both go straight to the control bar. With `apart`, the press
    comes a double-click interval after the last one (QTest's clock), not as its second."""
    menu = window.settings_menu
    point = center(widget)
    seen = Presses(menu)
    if getattr(menu, '_opened_at', None) is not None:
        menu._opened_at -= 1      # a later click, not the second press of a double-click
    if capture and menu.isVisible():
        popup = menu.windowHandle()
        QTest.mousePress(popup, LEFT, NONE, popup.mapFromGlobal(point),
                         QApplication.doubleClickInterval() + 1 if apart else -1)
        if seen.count:   # the popup got it: Qt closes it and delivers the press on
            menu.hide()
            send(widget, QEvent.Type.MouseButtonPress, point)
        send(widget, QEvent.Type.MouseButtonRelease, point)
    else:
        bar = widget.window().windowHandle()
        QTest.mousePress(bar, LEFT, NONE, bar.mapFromGlobal(point))
        QTest.mouseRelease(bar, LEFT, NONE, bar.mapFromGlobal(point))
    qapp().processEvents()
    return seen.count


def later(menu):
    """As if the user's next click came a moment later (not the press that closed the menu)."""
    if getattr(menu, '_hidden_at', None) is not None:
        menu._hidden_at -= 1


@pytest.mark.parametrize('kind', ['youtube', 'local'])
@pytest.mark.parametrize('capture', [True, False], ids=['popup-capture', 'capture-lost'])
def test_pressing_the_gear_again_closes_the_menu(kind, capture, tmp_path, monkeypatch):
    window = make_window(kind, tmp_path, monkeypatch)
    menu, gear = window.settings_menu, gear_of(window)
    try:
        for step in ('main', 'sub-page', 'live refresh'):
            later(menu)
            QTest.mouseClick(gear, LEFT)          # closed: the gear opens it
            assert menu.isVisible() and menu.page == first_page(window), step
            if step == 'sub-page':
                menu.open_page('device' if kind == 'local' else 'speed')    # a page of the gear's block
            elif step == 'live refresh':
                # What mpv changing a shown value does: the open page re-renders.
                if kind == 'local':
                    menu.shown = ('stale',)
                    menu.refresh_values()
                menu._picture_shown = ('stale',)
                menu.refresh_picture()
                QTest.qWait(20)
            assert click_like_windows(window, gear, capture) == 0, step   # the menu never sees it
            assert not menu.isVisible(), step
            QTest.qWait(20)
            assert not menu.isVisible(), step
    finally:
        window.close()


@pytest.mark.parametrize('kind', ['youtube', 'local'])
def test_the_press_that_closed_the_menu_never_reopens_it(kind, tmp_path, monkeypatch):
    window = make_window(kind, tmp_path, monkeypatch)
    menu, gear = window.settings_menu, gear_of(window)
    point = center(gear)
    try:
        # A double-click's second event (Qt sends it to the gear after the press closed the menu).
        open_menu(window)
        click_like_windows(window, gear)
        assert not menu.isVisible()
        send(gear, QEvent.Type.MouseButtonDblClick, point)
        send(gear, QEvent.Type.MouseButtonRelease, point)
        assert not menu.isVisible() and not gear.isDown()
        # The popup closed by something else first (Windows activating the
        # control bar), then the same press reaches the gear.
        later(menu)
        open_menu(window)
        menu.hide()
        send(gear, QEvent.Type.MouseButtonPress, point)
        send(gear, QEvent.Type.MouseButtonRelease, point)
        assert not menu.isVisible()
        # A later click opens it again; keyboard and shortcuts never wait.
        later(menu)
        QTest.mouseClick(gear, LEFT)
        assert menu.isVisible()
        click_like_windows(window, gear)
        assert not menu.isVisible()
        open_menu(window)                          # Space on the focused gear, context menu
        assert menu.isVisible()
        click_like_windows(window, gear)
        page = 'device' if kind == 'local' else 'speed'
        menu.open_page(page)                       # a shortcut
        assert menu.isVisible() and menu.page == page
    finally:
        window.close()


@pytest.mark.parametrize('kind', ['youtube', 'local'])
def test_other_clicks_and_keys_still_close_the_menu(kind, tmp_path, monkeypatch):
    window = make_window(kind, tmp_path, monkeypatch)
    menu = window.settings_menu
    local = kind == 'local'
    try:
        # A click on another control closes the menu and still reaches that control.
        open_menu(window)
        muted = window.mute.isChecked()
        assert click_like_windows(window, window.mute) == 1
        assert not menu.isVisible() and window.mute.isChecked() != muted
        # Nor is a click on another control just after the menu closed swallowed.
        open_menu(window)
        menu.hide()
        QTest.mouseClick(window.mute, LEFT)
        assert window.mute.isChecked() == muted
        # Clicks inside the menu work as before.
        later(menu)
        open_menu(window)
        title, page = ('Track', 'audio_track') if local else ('Playback speed', 'speed')
        row = next(b for b in menu.body.findChildren(QPushButton) if b.property('title') == title)
        QTest.mouseClick(row, LEFT)
        assert menu.isVisible() and menu.page == page
        # Keyboard: Escape goes back a page (to the block that owns it), then closes.
        QTest.keyClick(menu.focusWidget() or menu, Qt.Key.Key_Escape)
        assert menu.isVisible() and menu.page == first_page(window)
        QTest.keyClick(menu.focusWidget(), Qt.Key.Key_Down)
        QTest.keyClick(menu.focusWidget(), Qt.Key.Key_Escape)
        assert not menu.isVisible()
    finally:
        window.close()


@pytest.mark.parametrize('capture', [True, False], ids=['popup-capture', 'capture-lost'])
def test_another_block_button_switches_the_open_block(capture, tmp_path, monkeypatch):
    """The local player's block buttons: another block's button switches the open menu to its
    block (from its top page or a sub-page), the open block's button closes it, and the open
    block's button is underlined while it shows."""
    from luxacris.player_ui import ON_STYLE
    window = make_window('local', tmp_path, monkeypatch)
    menu, blocks = window.settings_menu, window.menu_block_buttons
    assert list(blocks) == ['audio', 'subtitles', 'queue', 'video', 'display', 'post', 'copy']
    try:
        QTest.mouseClick(blocks['audio'], LEFT)
        assert menu.isVisible() and menu.page == 'audio'
        for page in ('subtitles', 'queue', 'video', 'display', 'post', 'copy', 'audio'):
            assert click_like_windows(window, blocks[page], capture) == 0, page   # the menu never sees it
            assert menu.isVisible() and menu.page == page, page
            assert [b.styleSheet() == ON_STYLE for b in blocks.values()] == [p == page for p in blocks], page
        menu.open_page('device')                  # a sub-page of Audio: its block is still Audio
        assert click_like_windows(window, blocks['video'], capture) == 0
        assert menu.isVisible() and menu.page == 'video'
        menu.open_page('refresh')
        assert click_like_windows(window, blocks['video'], capture, apart=True) == 0
        assert not menu.isVisible() and not any(b.styleSheet() for b in blocks.values())
        # Just after the menu closed, the closing block's button stays closed, another opens its block.
        later(menu)
        menu.open_block('audio')
        menu.hide()                               # closed by something else first (Windows)
        send(blocks['audio'], QEvent.Type.MouseButtonPress, center(blocks['audio']))
        send(blocks['audio'], QEvent.Type.MouseButtonRelease, center(blocks['audio']))
        assert not menu.isVisible()
        later(menu)
        menu.open_block('audio')
        menu.hide()
        send(blocks['subtitles'], QEvent.Type.MouseButtonPress, center(blocks['subtitles']))
        send(blocks['subtitles'], QEvent.Type.MouseButtonRelease, center(blocks['subtitles']))
        assert menu.isVisible() and menu.page == 'subtitles'
        # A double-click on a closed block's button opens it once (its second press does nothing).
        menu.hide()
        later(menu)
        QTest.mouseClick(blocks['post'], LEFT)
        # Qt delivers the second press as a press, then at once a double-click event.
        send(blocks['post'], QEvent.Type.MouseButtonPress, center(blocks['post']))
        send(blocks['post'], QEvent.Type.MouseButtonDblClick, center(blocks['post']))
        send(blocks['post'], QEvent.Type.MouseButtonRelease, center(blocks['post']))
        qapp().processEvents()
        assert menu.isVisible() and menu.page == 'post'
        # A later press closes it.
        menu._opened_at -= 1
        send(blocks['post'], QEvent.Type.MouseButtonPress, center(blocks['post']))
        send(blocks['post'], QEvent.Type.MouseButtonRelease, center(blocks['post']))
        qapp().processEvents()
        assert not menu.isVisible()
    finally:
        window.close()


def test_block_navigation_back_escape_and_the_overflow_list(tmp_path, monkeypatch):
    """Each block opens directly, its first row focused; Back or Escape on its top page closes
    it, a child page goes back to its owner. The overflow button and Settings lists the
    blocks; a block opened there goes back to the list. The right-click Settings submenu
    opens each block directly."""
    from PySide6.QtWidgets import QMenu
    window = make_window('local', tmp_path, monkeypatch)
    menu = window.settings_menu
    try:
        for page, name, _ in menu.blocks():
            menu.open_block(page)
            assert menu.isVisible() and menu.page == page
            assert menu.focusWidget().property('title') == name      # its back row, named after the block
            QTest.keyClick(menu.focusWidget(), Qt.Key.Key_Escape)
            assert not menu.isVisible(), page
        menu.open_block('audio')
        QTest.mouseClick(menu.focusWidget(), LEFT)                   # the back row closes a top page too
        assert not menu.isVisible()
        menu.open_block('audio')
        menu.open_page('passthrough')
        QTest.keyClick(menu.focusWidget(), Qt.Key.Key_Escape)
        assert menu.isVisible() and menu.page == 'audio'             # a child page: back to its owner
        QTest.keyClick(menu.focusWidget(), Qt.Key.Key_Left)
        assert not menu.isVisible()
        # The overflow button's list (also what the former main page's callers reach).
        later(menu)
        QTest.mouseClick(window.menu_overflow, LEFT)
        assert menu.isVisible() and menu.page == 'blocks'
        rows = [b.property('title') for b in menu.body.findChildren(QPushButton) if b.property('title')]
        assert rows == ['Settings', 'Audio', 'Subtitles', 'Playlist', 'Video', 'HDR', 'Post-processing',
                        'Processed copy']
        row = next(b for b in menu.body.findChildren(QPushButton) if b.property('title') == 'HDR')
        QTest.mouseClick(row, LEFT)
        assert menu.page == 'display'
        QTest.keyClick(menu.focusWidget() or menu, Qt.Key.Key_Escape)
        assert menu.isVisible() and menu.page == 'blocks'            # back to the list that opened it
        QTest.keyClick(menu.focusWidget() or menu, Qt.Key.Key_Escape)
        assert not menu.isVisible()
        # A block opened directly after that closes on Back again.
        menu.open_block('video')
        QTest.keyClick(menu.focusWidget(), Qt.Key.Key_Escape)
        assert not menu.isVisible()
        # The right-click menu: Settings ▸ the blocks.
        context = QMenu()
        window.context_actions(context)
        settings = next(a for a in context.actions() if a.text() == 'Settings').menu()
        assert [a.text() for a in settings.actions()] == ['Audio\tCtrl+1', 'Subtitles\tCtrl+2', 'Playlist\tCtrl+3',
                                                         'Video\tCtrl+4', 'HDR\tCtrl+5', 'Post-processing\tCtrl+6',
                                                         'Processed copy\tCtrl+7']
        next(a for a in settings.actions() if a.text().startswith('Video')).trigger()
        assert menu.isVisible() and menu.page == 'video'
        QTest.keyClick(menu.focusWidget(), Qt.Key.Key_Escape)
        assert not menu.isVisible()
    finally:
        window.close()


# -- the real popup, on a hidden desktop ---------------------------------------

@pytest.mark.skipif(not HIDDEN_DESKTOP or os.name != 'nt', reason='Opt-in: LUXACRIS_HIDDEN_DESKTOP_TESTS=1 (Windows)')
def test_real_popup_gear_toggle_on_hidden_desktop():
    """Runs test_real_popup_gear_toggle with real popups, activation and mpv on a
    separate, never-shown desktop: the user's foreground never changes."""
    sys.path.insert(0, str(Path(__file__).parent))
    from hidden_desktop import run
    root = Path(__file__).resolve().parents[1]
    env = dict(os.environ, LUXACRIS_FOREGROUND_TESTS='1', LUXACRIS_ON_HIDDEN_DESKTOP='1', PYTHONIOENCODING='utf-8')
    status, output = run([sys.executable, '-m', 'pytest', '-q', '-p', 'no:cacheprovider', '-rs',
                          f'{Path(__file__).resolve()}::test_real_popup_gear_toggle'], env=env, cwd=root, timeout=480)
    assert status == 0, output[-6000:]
    assert ' passed' in output and 'skipped' not in output, output[-3000:]


if os.name == 'nt':
    from ctypes import wintypes
    user32 = ctypes.WinDLL('user32', use_last_error=True)
    user32.WindowFromPoint.argtypes = [wintypes.POINT]
    user32.WindowFromPoint.restype = wintypes.HWND
    user32.GetCapture.restype = wintypes.HWND
    user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    user32.ScreenToClient.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.POINT)]
    user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    WM_LBUTTONDOWN, WM_LBUTTONUP, WM_LBUTTONDBLCLK, MK_LBUTTON = 0x0201, 0x0202, 0x0203, 0x0001


def pump(ms):
    end = time.monotonic() + ms / 1000
    while time.monotonic() < end:
        qapp().processEvents()
        time.sleep(0.005)


def physical(widget, local=None):
    """Screen pixel of `widget`'s centre (or `local`), as Windows sees it."""
    top = widget.window()
    rect = wintypes.RECT()
    user32.GetWindowRect(wintypes.HWND(int(top.winId())), ctypes.byref(rect))
    point = widget.mapTo(top, local if local is not None else widget.rect().center())
    scale = top.devicePixelRatioF()
    return rect.left + round(point.x() * scale), rect.top + round(point.y() * scale)


def native(message, point, buttons):
    """Post a mouse message where Windows routes a real one: to the window
    holding the mouse capture, else to the window under the point."""
    x, y = point
    hwnd = user32.GetCapture() or user32.WindowFromPoint(wintypes.POINT(x, y))
    client = wintypes.POINT(x, y)
    user32.ScreenToClient(hwnd, ctypes.byref(client))
    user32.PostMessageW(hwnd, message, buttons, (client.y & 0xFFFF) << 16 | (client.x & 0xFFFF))


def real_click(widget, local=None, double=False):
    window = widget.window()
    if hasattr(window, 'last_move'):     # the control bar: the pointer moved onto it
        window.last_move = time.monotonic()
        window.update_visibility()
        pump(50)
    point = physical(widget, local)
    native(WM_LBUTTONDOWN, point, MK_LBUTTON)
    pump(60)
    native(WM_LBUTTONUP, point, 0)
    if double:
        pump(40)
        native(WM_LBUTTONDBLCLK, point, MK_LBUTTON)
        pump(40)
        native(WM_LBUTTONUP, point, 0)
    pump(150)


@pytest.mark.skipif(not ON_HIDDEN_DESKTOP or not FOREGROUND,
                    reason='Runs only on the hidden desktop (test_real_popup_gear_toggle_on_hidden_desktop)')
@pytest.mark.parametrize('kind', ['local', 'youtube'])
@pytest.mark.parametrize('full', [False, True], ids=['windowed', 'full-screen'])
def test_real_popup_gear_toggle(kind, full, tmp_path):
    from luxacris.config import executable
    if not executable('mpv'):
        pytest.skip('mpv is not installed (run setup.ps1)')
    qapp()
    settings = QSettings(str(tmp_path / f'{kind}.ini'), QSettings.Format.IniFormat)
    if kind == 'local':
        from local_fixtures import write_y4m
        window = LocalPlayerWindow(str(write_y4m(tmp_path / 'video.y4m', 30)), settings=settings,
                                   library=Library(tmp_path / 'library.json'))
    else:
        window = PlayerWindow('', settings=settings)
    try:
        window.move(100, 100)
        window.show()
        window.activateWindow()
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline and not (window.backend.connected and (kind != 'local' or window.loaded)):
            pump(20)
        assert window.backend.connected and (kind != 'local' or window.loaded)
        if full:
            window.toggle_fullscreen()
            pump(800)
        menu, gear = window.settings_menu, gear_of(window)
        assert menu.windowType() == Qt.WindowType.Popup

        def open_menu():
            later(menu)                     # the user's next click comes a moment later
            pump(100)
            real_click(gear)
            assert menu.isVisible() and QApplication.activePopupWidget() is menu

        def gear_closes(step):
            pump(QApplication.doubleClickInterval())   # not a double-click's second press
            real_click(gear)
            pump(300)
            assert not menu.isVisible(), step

        # One round: every step below is followed by an open_menu() that checks the gear still works.
        open_menu()
        gear_closes('main page')
        open_menu()
        real_click(next(b for b in menu.body.findChildren(QPushButton) if b.property('submenu')))
        assert menu.isVisible() and menu.page != first_page(window)
        gear_closes('sub-page')
        if kind == 'local':
            # Another block's button switches the open menu to its block; its own button closes it.
            blocks = window.menu_block_buttons
            open_menu()
            for page in ('subtitles', 'queue', 'video', 'display', 'post', 'audio'):
                real_click(blocks[page])
                pump(100)
                assert menu.isVisible() and menu.page == page, f'switch to {page}'
                assert QApplication.activePopupWidget() is menu, page
            real_click(next(b for b in menu.body.findChildren(QPushButton) if b.property('submenu')))
            assert menu.isVisible() and menu.block_of(menu.page) == 'audio' and menu.page != 'audio'
            real_click(blocks['video'])
            pump(100)
            assert menu.isVisible() and menu.page == 'video', 'switch from a sub-page'
            pump(QApplication.doubleClickInterval() + 100)   # a later click, not a double-click
            real_click(blocks['video'])
            pump(300)
            assert not menu.isVisible(), 'the open block closes'
            later(menu)
            pump(100)
            real_click(blocks['post'], double=True)
            pump(300)
            assert menu.isVisible() and menu.page == 'post', 'a double-click opens the block once'
            pump(QApplication.doubleClickInterval() + 100)
            real_click(blocks['post'])
            pump(300)
            assert not menu.isVisible(), 'a block opened by a double-click closes'
        open_menu()
        if kind == 'local':
            menu.shown = ('stale',)
            menu.refresh_values()
        menu._picture_shown = ('stale',)
        menu.refresh_picture()
        pump(200)
        gear_closes('live refresh')
        open_menu()
        video = window.video
        real_click(video, QPoint(video.width() // 3, video.height() // 3))   # the mpv child window
        assert not menu.isVisible()
        if window.paused:
            window.toggle_pause()
        open_menu()
        gear_closes('after a click on the video')
        open_menu()
        pump(QApplication.doubleClickInterval())   # a later double-click on the open menu's button
        real_click(gear, double=True)
        pump(300)
        assert not menu.isVisible(), 'double-click'
        # Another control: closes the menu and the click still works.
        open_menu()
        muted = window.mute.isChecked()
        real_click(window.mute)
        assert not menu.isVisible() and window.mute.isChecked() != muted
        real_click(window.mute)
        # Escape.
        open_menu()
        QTest.keyClick(menu.focusWidget(), Qt.Key.Key_Escape)
        assert not menu.isVisible()
        # Qt's own delivery (QWindow events, no Windows capture) agrees.
        later(menu)
        pump(100)
        QTest.mouseClick(gear, LEFT)
        assert menu.isVisible()
        controls = gear.window().windowHandle()
        pump(QApplication.doubleClickInterval())
        QTest.mouseClick(controls, LEFT, NONE, controls.mapFromGlobal(center(gear)))
        pump(200)
        assert not menu.isVisible(), 'QWindow click'
        open_menu()                         # and the gear still works after Qt's own delivery
        gear_closes('after a QWindow click')
    finally:
        window.close()
        pump(300)
