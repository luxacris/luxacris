# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Focused controls must retain their native keyboard behavior."""
import pytest
from PySide6.QtCore import QPoint, QPointF, QSettings, Qt
from PySide6.QtGui import QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QPushButton

from luxacris.app import PlayerWindow
from luxacris.backend import MpvBackend
from isolation import require_isolated


def make_window(tmp_path, monkeypatch):
    require_isolated('test_keyboard_controls.make_window')
    monkeypatch.setattr(MpvBackend, 'start', lambda *_: None)
    window = PlayerWindow(settings=QSettings(str(tmp_path / 'keyboard.ini'), QSettings.Format.IniFormat))
    calls = []
    monkeypatch.setattr(window.backend, 'command', lambda *args: calls.append(args))
    return window, calls


def test_focused_controls_seek_and_space_stays_play_pause(tmp_path, monkeypatch):
    """A focused slider keeps its keys; Space stays play/pause even with a
    control bar button focused (the bar never takes activation, test_player_input).
    Focus and activation are routed by hand: tests never activate a window."""
    app = QApplication.instance() or QApplication([])
    window, calls = make_window(tmp_path, monkeypatch)
    window.loaded = True
    window.paused = True
    window.duration = 120
    window.seek.setEnabled(True)
    focus = [window.gear]
    monkeypatch.setattr(QApplication, 'activeWindow', staticmethod(lambda: window))
    monkeypatch.setattr(QApplication, 'focusWidget', staticmethod(lambda: focus[0]))
    try:
        QTest.keyClick(window.gear, Qt.Key.Key_Space)
        assert not window.settings_menu.isVisible()
        assert calls == [('cycle', 'pause')]

        focus[0] = window.volume
        window.volume.setValue(50)  # below the maximum (the start volume is 100)
        before = window.volume.value()
        calls.clear()
        QTest.keyClick(window.volume, Qt.Key.Key_Right)
        assert window.volume.value() == before + window.volume.singleStep()
        assert not any(command[0] == 'seek' for command in calls)

        focus[0] = window.seek
        calls.clear()
        window.seek.setValue(5000)  # Playback position updates must not seek back.
        assert calls == []
        sent = []

        def command(*args):         # mpv takes each request from here
            calls.append(args)
            sent.append(args)
            return len(sent)
        monkeypatch.setattr(window.backend, 'command', command)
        for key in (Qt.Key.Key_End, Qt.Key.Key_Home, Qt.Key.Key_Right, Qt.Key.Key_PageUp):
            calls.clear()
            QTest.keyClick(window.seek, key)
            assert calls == [('seek', window.seek.value() / 10000 * 120, 'absolute+exact')]
            window._event({'request_id': len(sent), 'error': 'success'})       # mpv lands it
            window._event({'event': 'seek'})
            window._event({'event': 'property-change', 'name': 'time-pos', 'data': calls[0][1]})
            window._event({'event': 'playback-restart'})
        calls.clear()
        start = window.position
        wheel = QWheelEvent(QPointF(10, 8), QPointF(window.seek.mapToGlobal(QPoint(10, 8))),
                            QPoint(), QPoint(0, 120), Qt.MouseButton.NoButton,
                            Qt.KeyboardModifier.NoModifier, Qt.ScrollPhase.NoScrollPhase, False)
        QApplication.sendEvent(window.seek, wheel)
        assert calls == [('seek', start + 10, 'absolute+exact')]     # the wheel over the seek bar: up is 10 s on

        focus[0] = window.video
        calls.clear()
        QTest.keyClick(window.video, Qt.Key.Key_Space)
        assert calls == [('cycle', 'pause')]
    finally:
        window.close()
        app.processEvents()


def test_settings_menu_keys_navigate_instead_of_seeking(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    window, calls = make_window(tmp_path, monkeypatch)
    window.loaded = True
    window._tracks([{'type': 'video', 'id': 1}, {'type': 'audio', 'id': 1, 'lang': 'en'}])   # no subtitles
    window.duration = 120
    window.account_language = 'en'
    window.show()
    menu = window.settings_menu
    def key(name):
        QTest.keyClick(menu.focusWidget() or menu, name)
        app.processEvents()
    # The menu's own focus child, independent of whether the desktop has
    # activated the popup (it may not when the test runner is in background).
    focused = lambda: menu.focusWidget().accessibleName()
    # Let activation changes queued by earlier real-window tests settle; they
    # would move popup focus independently of the keys under test.
    QTest.qWait(200)
    try:
        menu.toggle()
        app.processEvents()
        assert focused().startswith('Audio')
        key(Qt.Key.Key_Down)
        assert focused().startswith('Subtitles/CC')
        key(Qt.Key.Key_Right)  # enters the submenu instead of seeking +5 s
        assert menu.page == 'subtitles' and focused() == 'Subtitles/CC'
        key(Qt.Key.Key_Down)
        assert focused() == 'Off'
        # "No subtitles for this video" is a disabled row; navigation skips
        # it instead of getting stuck on a row that cannot take focus.
        assert any(not b.isEnabled() for b in menu.body.findChildren(QPushButton))
        for name in ('Second subtitles Off', 'Size and position 100 %', 'Text style White · outline',
                     'Subtitle delay 0 ms', 'Subtitle mode Auto', 'Brightness in HDR', 'Load subtitles…'):
            key(Qt.Key.Key_Down)
            assert focused() == name
        key(Qt.Key.Key_Left)  # back, not seek -5 s
        assert menu.page == 'main' and menu.isVisible()
        key(Qt.Key.Key_Down)
        assert focused().startswith('Subtitles/CC')
        key(Qt.Key.Key_Down)
        assert focused().startswith('Playback speed')
        key(Qt.Key.Key_Return)  # QPushButton ignores Enter outside dialogs
        assert menu.page == 'speed'
        key(Qt.Key.Key_Escape)
        assert menu.page == 'main' and menu.isVisible()
        key(Qt.Key.Key_Escape)
        assert not menu.isVisible()
        assert not any(command[0] == 'seek' for command in calls)
    finally:
        window.close()
        app.processEvents()


def test_controls_reflect_state_at_once_and_idle_while_hidden(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    window, _ = make_window(tmp_path, monkeypatch)
    controls = window.controls
    try:
        assert not controls.timer.isActive()
        window.show()
        app.processEvents()
        assert controls.timer.isActive()
        window.loaded = True
        # app.py labels the legacy play button on every mpv pause change.
        window._event({'event': 'property-change', 'name': 'pause', 'data': False})
        assert window.play.text() == '' and window.play.toolTip() == 'Pause (K)'
        window._event({'event': 'property-change', 'name': 'pause', 'data': True})
        assert window.play.text() == '' and window.play.accessibleName() == 'Play (K)'
        assert window.fullscreen_button.toolTip() == 'Full screen (F)'
        window.hide()
        app.processEvents()
        assert not controls.timer.isActive() and not controls.isVisible()
    finally:
        window.close()
        app.processEvents()
