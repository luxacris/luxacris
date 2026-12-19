# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""The window: the speed, folder and menu keys, the wheel over the picture,
Always on top, the window size presets, keeping the display awake and dark title bars.
win_window.SYSTEM is the conftest's recorder: nothing here puts a window on top, keeps
the display awake or moves a window onto the screen."""
import pytest
from PySide6.QtCore import QEvent, QPoint, QPointF, QRect, Qt
from PySide6.QtGui import QScreen, QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMenu, QPushButton, QWidget

from conftest import background_window
from luxacris import backend, local_app, local_features, local_speed, win_window
from test_local_player import load, make_window, media, no_display_probe, qapp  # noqa: F401
from test_player_layout import AnySize
from test_seek_target import ends

K, M = Qt.Key, Qt.KeyboardModifier


def osd(fake):
    return [c[1] for c in fake.calls if c[0] == 'show-text']


def press(window, key, modifiers=M.NoModifier):
    action = window.key_action(key, modifiers)
    assert action is not None, (key, modifiers)
    action()


def test_speed_keys_walk_the_inline_steps(tmp_path, monkeypatch, media):
    folder, files = media
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        load(window, fake, files['Ep 1.mkv'])
        press(window, K.Key_BracketRight)
        assert window.speed.value() == pytest.approx(1.1) and osd(fake)[-1] == 'Speed 1.1×'
        press(window, K.Key_BracketLeft)
        press(window, K.Key_BracketLeft)
        assert window.speed.value() == pytest.approx(0.9)
        window.speed.setValue(1.234)                     # a typed value: the next step up or down
        press(window, K.Key_BracketRight)
        assert window.speed.value() == pytest.approx(1.3)
        for _ in range(30):
            press(window, K.Key_BracketRight)
        assert window.speed.value() == pytest.approx(local_speed.STEPS[-1])
        press(window, K.Key_Backspace)
        assert window.speed.value() == 1.0 and osd(fake)[-1] == 'Speed 1×'
        assert ('set_property', 'speed', 1.0) in fake.calls
        for _ in range(30):
            press(window, K.Key_BracketLeft)
        assert window.speed.value() == pytest.approx(0.25)
        # German and Swiss layouts type [ and ] with AltGr, which Qt reports as Ctrl+Alt; a
        # stub layout here, and a US one after it, where Ctrl+Alt+[ stays its own key.
        altgr = M.ControlModifier | M.AltModifier
        monkeypatch.setattr(local_features, 'altgr', '[]'.__contains__)
        press(window, K.Key_BracketRight, altgr)
        assert window.speed.value() == pytest.approx(0.3)
        press(window, K.Key_BracketLeft, altgr | M.KeypadModifier)
        assert window.speed.value() == pytest.approx(0.25)
        assert window.key_action(K.Key_1, altgr) is None                      # never 10 %
        monkeypatch.setattr(local_features, 'altgr', lambda char: False)
        assert window.key_action(K.Key_BracketRight, altgr) is None
        # Ctrl or Alt alone with a symbol stays its own key (Ctrl+- is the audio delay).
        assert window.key_action(K.Key_BracketRight, M.ControlModifier) is None
        assert window.key_action(K.Key_Minus, M.ControlModifier) is not None
    finally:
        window.close()


def test_open_folder_and_the_menu_keys(tmp_path, monkeypatch, media):
    folder, files = media
    asked = []
    monkeypatch.setattr(local_app.QFileDialog, 'getExistingDirectory', lambda *a: asked.append(a) or '')
    window, fake = make_window(tmp_path, monkeypatch)
    menu = window.settings_menu
    try:
        press(window, K.Key_F, M.ControlModifier)        # on the home page too
        assert len(asked) == 1
        load(window, fake, files['Ep 1.mkv'])
        for digit, page in zip(range(1, 7), ('audio', 'subtitles', 'queue', 'video', 'display', 'post')):
            press(window, Qt.Key(K.Key_0.value + digit), M.ControlModifier)
            assert menu.isVisible() and menu.page == page, page
        press(window, K.Key_6, M.ControlModifier)        # the open block's key closes it
        assert not menu.isVisible()
        context = QMenu(window)
        window.context_actions(context)
        settings = next(a for a in context.actions() if a.text() == 'Settings').menu()
        assert [a.text() for a in settings.actions()][:3] == ['Audio\tCtrl+1', 'Subtitles\tCtrl+2', 'Playlist\tCtrl+3']
        context.deleteLater()
    finally:
        window.close()


def test_the_wheel_over_the_picture_sets_the_volume_and_seeks(tmp_path, monkeypatch, media):
    folder, files = media
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        load(window, fake, files['Ep 1.mkv'])
        window.volume.setValue(50)
        start = window.volume.value()
        event = QWheelEvent(QPointF(10, 10), QPointF(-9990, -9990), QPoint(), QPoint(0, 120), Qt.MouseButton.NoButton,
                            M.NoModifier, Qt.ScrollPhase.NoScrollPhase, False)
        QApplication.sendEvent(window.video, event)
        assert window.volume.value() == start + window.WHEEL_VOLUME and osd(fake)[-1].startswith('Volume')
        window.wheel_turned(60, 0)                       # half a notch (a smooth wheel): nothing yet
        assert window.volume.value() == start + 5
        window.wheel_turned(60, 0)
        window.wheel_turned(-240, 0)
        assert window.volume.value() == start
        window._event({'event': 'property-change', 'name': 'time-pos', 'data': 100.0})
        fake.clear()
        window.wheel_turned(0, -120)                     # tilted right: forward 10 s
        ends(window, fake)
        window.wheel_turned(0, 120)
        assert fake.named('seek') == [('seek', 110.0, 'absolute+exact'), ('seek', 100.0, 'absolute+exact')]
    finally:
        window.close()


def test_the_jump_buttons_seek_to_the_time_asked(tmp_path, monkeypatch, media):
    """The -10 s and +10 s buttons seek as the keys do: exactly, not to a key frame."""
    folder, files = media
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        load(window, fake, files['Ep 1.mkv'])
        jumps = {b.text(): b for b in window.findChildren(QPushButton) if b.text() in ('\u221210 s', '+10 s')}
        window._event({'event': 'property-change', 'name': 'time-pos', 'data': 100.0})
        fake.clear()
        jumps['+10 s'].click()
        ends(window, fake)
        jumps['\u221210 s'].click()
        assert fake.named('seek') == [('seek', 110.0, 'absolute+exact'), ('seek', 100.0, 'absolute+exact')]
    finally:
        window.close()


def test_the_wheel_over_the_volume_and_the_seek_bar(tmp_path, monkeypatch, media):
    """Over the volume slider the wheel does what it does over the picture (5 a notch, not
    QSlider's 3; a tilt seeks); over the seek bar up and down seek 10 s, up forward."""
    folder, files = media
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        load(window, fake, files['Ep 1.mkv'])
        window._event({'event': 'property-change', 'name': 'time-pos', 'data': 100.0})
        window.seek.setEnabled(True)              # as once the duration is known

        def wheel(widget, dy, dx=0):
            QApplication.sendEvent(widget, QWheelEvent(QPointF(5, 5), QPointF(-9995, -9995), QPoint(), QPoint(dx, dy),
                                                       Qt.MouseButton.NoButton, M.NoModifier,
                                                       Qt.ScrollPhase.NoScrollPhase, False))
        window.volume.setValue(50)
        wheel(window.volume, 120)
        assert window.volume.value() == 55 and osd(fake)[-1] == 'Volume 55 %'
        wheel(window.volume, -240)
        assert window.volume.value() == 45
        fake.clear()
        wheel(window.volume, 0, -120)             # tilted right: 10 s on, as over the picture
        assert fake.named('seek') == [('seek', 110.0, 'absolute+exact')] and window.volume.value() == 45
        ends(window, fake)
        fake.clear()
        wheel(window.seek, 120)
        ends(window, fake)
        wheel(window.seek, -240)
        ends(window, fake)
        wheel(window.seek, 0, 120)                # tilted left: 10 s back
        assert fake.named('seek') == [('seek', 120.0, 'absolute+exact'), ('seek', 100.0, 'absolute+exact'),
                                      ('seek', 90.0, 'absolute+exact')]
        ends(window, fake)
        assert window.volume.value() == 45
        # A smooth wheel's half notch over the picture and another over the seek bar: neither acts.
        fake.clear()
        window.wheel_turned(60, 0)
        wheel(window.seek, 60)
        assert fake.named('seek') == [] and window.volume.value() == 45
        wheel(window.seek, 60)                    # the seek bar's second half: its notch
        assert fake.named('seek') == [('seek', 100.0, 'absolute+exact')] and window.volume.value() == 45
        # Nothing loaded (the bar still enabled): no seek is sent to an idle mpv.
        fake.clear()
        window.loaded = False
        wheel(window.seek, 120)
        assert fake.named('seek') == []
    finally:
        window.close()


def test_always_on_top_is_remembered_and_never_real(tmp_path, monkeypatch, keep_window_calls_contained):
    calls = keep_window_calls_contained
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        hwnd = int(window.winId())
        press(window, K.Key_T, M.ShiftModifier)
        assert window.on_top and calls.named('topmost')[-1] == ('topmost', hwnd, True)
        assert window.settings.value('window/on_top', False, bool) is True
        home = window.home.context_menu()
        window.home_menu(home)
        entry = next(a for a in home.actions() if a.text().startswith('Always on top'))
        assert entry.isChecked() and entry.text() == 'Always on top\tShift+T'
        entry.trigger()
        assert not window.on_top and calls.named('topmost')[-1] == ('topmost', hwnd, False)
        home.deleteLater()
        window.set_on_top(True)
    finally:
        window.close()
    calls.calls.clear()
    window, fake = make_window(tmp_path, monkeypatch, settings={'window/on_top': True})
    try:
        assert window.on_top and calls.named('topmost') == [('topmost', int(window.winId()), True)]
        # a state change (as maximizing sends; the window is never shown): applied again
        QApplication.sendEvent(window, QEvent(QEvent.Type.WindowStateChange))
        assert len(calls.named('topmost')) >= 2
    finally:
        window.close()


def test_window_size_presets_size_the_picture_and_stay_off_screen(tmp_path, monkeypatch, media):
    """On a stand-in screen whose work area is 1000 × 500, wider than 16:9 so that its height caps a 16:9
    picture, and with Windows' own limit at the desktop's size lifted (AnySize): the same on every desktop."""
    folder, files = media
    area = QRect(0, 0, 1000, 500)
    monkeypatch.setattr(QScreen, 'availableGeometry', lambda screen: area)
    window, fake = make_window(tmp_path, monkeypatch)
    lift = AnySize()
    qapp().installNativeEventFilter(lift)
    try:
        window.show()
        QTest.qWait(20)
        assert window.key_action(K.Key_1, M.AltModifier) is None      # not on the home page
        load(window, fake, files['Ep 1.mkv'])
        window.video_params = None
        press(window, K.Key_1, M.AltModifier)
        assert osd(fake)[-1] == 'Window size: open a video first'
        ratio = window.devicePixelRatioF()
        width, height = round(704 * ratio), round(396 * ratio)     # 704 × 396 at any scaling
        window.video_params = {'w': width, 'h': height, 'dw': width, 'dh': height}
        press(window, K.Key_1, M.AltModifier)
        QTest.qWait(20)
        assert abs(window.video.width() - 704) <= 1 and abs(window.video.height() - 396) <= 1
        assert window.frameGeometry().right() < 0       # an off-screen window stays off the screen
        assert osd(fake)[-1] == 'Window size 100 %'
        window.size_window(0.5)            # 352 × 198: below the window's minimum, which is said
        QTest.qWait(20)
        assert window.video.width() < 704 and window.minimumHeight() <= window.height() <= window.minimumHeight() + 1
        assert osd(fake)[-1].endswith('(the window is not made smaller than this)')
        # Larger than the screen: as large as the work area allows, said; its height caps the picture.
        window.video_params = {'w': 3840, 'h': 2160, 'dw': 3840, 'dh': 2160}
        window.size_window(2.0)
        QTest.qWait(20)
        frame = window.frameGeometry()
        assert frame.width() < area.width() and abs(frame.height() - area.height()) <= 1, frame
        assert 'is larger than the screen' in osd(fake)[-1]
        window.size_window(None)
        assert osd(fake)[-1].startswith('Window size: fits the screen (')
        assert window.frameGeometry().size() == frame.size()
        assert abs(window.video.width() / window.video.height() - 16 / 9) < 0.01
        assert window.frameGeometry().right() < 0
    finally:
        qapp().removeNativeEventFilter(lift)
        window.close()


def test_window_size_keeps_an_on_screen_window_inside_its_screen(tmp_path, monkeypatch, media):
    """Pure placement check on a never-shown window: geometry only, nothing is drawn."""
    folder, files = media
    window, fake = make_window(tmp_path, monkeypatch)
    moves = []
    monkeypatch.setattr(window, 'move', lambda point: moves.append(point))
    try:
        load(window, fake, files['Ep 1.mkv'])
        window.video_params = {'dw': 1920, 'dh': 1080}
        available = window.screen().availableGeometry()
        monkeypatch.setattr(window, 'frameGeometry', lambda: available.adjusted(available.width() - 200,
                                                                               available.height() - 200, 0, 0))
        window.size_window(1.0)
        point = moves[-1]
        assert available.left() <= point.x() and available.top() <= point.y()
    finally:
        window.close()


def test_the_display_stays_awake_only_while_a_video_plays(tmp_path, monkeypatch, media,
                                                          keep_window_calls_contained):
    calls = keep_window_calls_contained
    folder, files = media
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        load(window, fake, files['Ep 1.mkv'])
        assert calls.named('awake') == [('awake', None, True)]
        window._event({'event': 'property-change', 'name': 'pause', 'data': True})
        window._event({'event': 'property-change', 'name': 'pause', 'data': True})   # no change: no call
        assert calls.named('awake')[1:] == [('awake', None, False)]
        window._event({'event': 'property-change', 'name': 'pause', 'data': False})
        assert calls.named('awake')[-1] == ('awake', None, True)
        window.close_file()
        assert calls.named('awake')[-1] == ('awake', None, False)
        load(window, fake, files['Ep 2.mkv'])
        window._event({'event': 'end-file', 'reason': 'error', 'file_error': 'x'})
        assert calls.named('awake')[-1] == ('awake', None, False)
        load(window, fake, files['Ep 2.mkv'])
        assert calls.named('awake')[-1] == ('awake', None, True)
    finally:
        window.close()
    assert calls.named('awake')[-1] == ('awake', None, False)


def test_mpv_leaves_the_screensaver_to_the_player(monkeypatch):
    qapp()
    monkeypatch.setattr(backend, 'executable', lambda name: 'mpv.exe')
    monkeypatch.setattr(backend, 'renderer_arguments', lambda *a, **k: ['--vo=gpu-next'])
    for web in (True, False):
        mpv = backend.MpvBackend()
        started = []
        monkeypatch.setattr(mpv.process, 'start', lambda program, args: started.append(args))
        monkeypatch.setattr(mpv.retry, 'start', lambda *a: None)
        mpv.start(1, web=web)
        assert '--stop-screensaver=no' in started[0]


def test_every_player_window_gets_a_dark_title_bar(tmp_path, monkeypatch, keep_window_calls_contained):
    calls = keep_window_calls_contained
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        window.show()
        QTest.qWait(20)
        dark = {hwnd for _, hwnd, _ in calls.named('dark')}
        assert int(window.winId()) in dark
        assert int(window.controls.winId()) not in dark          # a tool window without a title bar
        window.show_log()
        QTest.qWait(20)
        assert int(window.log_window.winId()) in {hwnd for _, hwnd, _ in calls.named('dark')}
        count = len(calls.named('dark'))
        window.log_window.hide()
        window.show_log()
        assert len(calls.named('dark')) == count                   # once per window
    finally:
        window.close()


def test_a_window_without_a_title_of_its_own_carries_the_players_name(tmp_path, monkeypatch,
                                                                        keep_window_calls_contained):
    """Windows lists top-level windows by their titles (Alt+Tab, the taskbar, a screen reader): the
    control bar, Up next, the tour's card and the seek preview are named after the player, never
    after the program file; a window's own title stays, popups get none. The Show event is sent, as
    Qt sends it on show: nothing is shown."""
    from PySide6.QtGui import QShowEvent
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        name = window.WINDOW_TITLE
        assert name == local_app.LOCAL_PLAYER_NAME
        window.setWindowTitle('film.mkv · ' + name)          # a file plays: the others keep the player's name
        tool = QWidget(window, Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint)
        titled = QWidget(window, Qt.WindowType.Dialog)
        titled.setWindowTitle('Playback log')
        popup = QWidget(window, Qt.WindowType.Popup)
        child = QWidget(window)
        for widget in (window.controls, window.up_next_card, tool, titled, popup, child):
            QApplication.sendEvent(widget, QShowEvent())
        assert window.controls.windowTitle() == name and window.up_next_card.windowTitle() == name
        assert tool.windowTitle() == name and titled.windowTitle() == 'Playback log'
        assert window.windowTitle() == 'film.mkv · ' + name
        assert popup.windowTitle() == '' and child.windowTitle() == ''
    finally:
        window.close()


def test_a_shown_window_keeps_its_title_bar_on_the_screen(tmp_path, monkeypatch, keep_window_calls_contained):
    """Shown in its normal state, the window asks for its title bar on the screen (once the show is
    done); maximized, full screen, minimized or hidden it does not. The call is recorded, never made;
    the states are read through a stand-in (a real full-screen window would take the foreground)."""
    calls = keep_window_calls_contained
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        window.show()
        QTest.qWait(20)
        assert calls.named('on screen') == [('on screen', int(window.winId()), True)]   # its own Show only
        for state in (Qt.WindowState.WindowMaximized, Qt.WindowState.WindowFullScreen,
                      Qt.WindowState.WindowMinimized):
            calls.calls.clear()
            monkeypatch.setattr(window, 'windowState', lambda state=state: state)
            window._title_bar_on_screen()
            assert calls.named('on screen') == []
        monkeypatch.setattr(window, 'windowState', lambda: Qt.WindowState.WindowNoState)
        window._title_bar_on_screen()
        assert calls.named('on screen') == [('on screen', int(window.winId()), True)]
        from types import SimpleNamespace
        window.browser_bridge = SimpleNamespace(overlay=SimpleNamespace(mode='attached'))
        calls.calls.clear()
        window._title_bar_on_screen()
        assert calls.named('on screen') == []                 # the surface on the page: the page places it
        window.browser_bridge.overlay.mode = 'detached'
        window._title_bar_on_screen()
        assert calls.named('on screen') == [('on screen', int(window.winId()), True)]
        del window.browser_bridge
        window.hide()
        calls.calls.clear()
        window._title_bar_on_screen()
        assert calls.named('on screen') == []
    finally:
        window.close()


def test_a_window_deleted_before_its_title_bar_check_is_left_alone(tmp_path, monkeypatch,
                                                                     keep_window_calls_contained):
    """The check waits for the show to finish; a window closed and deleted first is not asked."""
    window, fake = make_window(tmp_path, monkeypatch)
    window.show()
    window.close()
    window.deleteLater()
    QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    QTest.qWait(20)
    assert keep_window_calls_contained.named('on screen') == []


def test_a_title_bar_above_the_work_area_moves_down_by_its_overhang():
    work = (0, 0, 3840, 2100)
    assert win_window.overhang((100, -4, 1380, 800), work) == 4
    assert win_window.overhang((100, 0, 1380, 800), work) == 0
    assert win_window.overhang((100, 300, 1380, 800), work) == 0
    assert win_window.overhang((-3740, -40, -2460, 700), (-3840, 0, 0, 2100)) == 40     # a monitor on the left
    assert win_window.overhang((100, 2140, 1380, 2900), (0, 2160, 3840, 4300)) == 20    # one below, its taskbar on top


def test_a_title_bar_moves_only_when_its_top_is_on_no_work_area(monkeypatch):
    """The window's monitor says how far; a monitor above that holds the top edge keeps it where it is.
    Windows is asked nothing here: the frame, the work areas and the move are stand-ins."""
    import sys
    if sys.platform != 'win32':
        pytest.skip('Windows only')
    real, moved, asked = win_window.Win32(), [], []
    monkeypatch.setattr(real, 'move_down', lambda hwnd, pixels: moved.append((hwnd, pixels)) or True)
    monkeypatch.setattr(real, 'placement',
                        lambda hwnd: ((100, -4, 1380, 800), (0, 0, 3840, 2160), (0, 0, 3840, 2100)))
    monkeypatch.setattr(real, 'on_a_work_area', lambda x, y: asked.append((x, y)) or False)
    assert real.title_bar_on_screen(7) == 4 and moved == [(7, 4)] and asked == [(740, -4)]
    moved.clear()
    monkeypatch.setattr(real, 'on_a_work_area', lambda x, y: True)
    assert real.title_bar_on_screen(7) == 0 and moved == []
    monkeypatch.setattr(real, 'on_a_work_area', lambda x, y: False)
    monkeypatch.setattr(real, 'placement',
                        lambda hwnd: ((100, 0, 1380, 800), (0, 0, 3840, 2160), (0, 0, 3840, 2100)))
    assert real.title_bar_on_screen(7) == 0 and moved == []
    monkeypatch.setattr(real, 'placement', lambda hwnd: None)
    assert real.title_bar_on_screen(7) == 0 and moved == []


class StandInWindows:
    """user32 and dwmapi as Win32 calls them, for one window whose frame, state and monitors a test
    sets; the structs are filled through the pointers, as Windows fills them. Nothing is asked of
    Windows and nothing moves: SetWindowPos is recorded."""

    def __init__(self, frame, monitors, window_on=1, minimized=False):
        self.frame, self.monitors, self.window_on, self.minimized = frame, monitors, window_on, minimized
        self.moves = []

    @staticmethod
    def fill(rect, values):
        rect.left, rect.top, rect.right, rect.bottom = values

    def IsIconic(self, hwnd):
        return self.minimized

    def MonitorFromWindow(self, hwnd, flags):
        assert flags == win_window.MONITOR_DEFAULTTONULL
        return self.window_on

    def MonitorFromPoint(self, point, flags):
        assert flags == win_window.MONITOR_DEFAULTTONULL
        return next((handle for handle, (screen, _) in self.monitors.items()
                     if screen[0] <= point.x < screen[2] and screen[1] <= point.y < screen[3]), 0)

    def GetMonitorInfoW(self, handle, info):
        screen, work = self.monitors[handle]
        self.fill(info._obj.rcMonitor, screen)
        self.fill(info._obj.rcWork, work)
        return 1

    def DwmGetWindowAttribute(self, hwnd, attribute, value, size):
        assert attribute == win_window.DWMWA_EXTENDED_FRAME_BOUNDS
        self.fill(value._obj, self.frame)
        return 0

    def GetWindowRect(self, hwnd, rect):
        left, top, right, bottom = self.frame
        self.fill(rect._obj, (left - 7, top, right + 7, bottom + 7))      # the invisible resize borders
        return 1

    def SetWindowPos(self, hwnd, after, x, y, cx, cy, flags):
        self.moves.append((hwnd, after, x, y, cx, cy, flags))
        return 1


def test_the_title_bar_check_reads_windows_own_frame_monitors_and_state():
    """Win32's own path, with user32 and dwmapi stood in: the work area (not the monitor) decides, the
    move goes down from the window's own rectangle, keeps its left and size and activates nothing;
    a minimized or full-screen window, a maximized one (its frame is the work area), one whose top
    edge a monitor above holds and one on no monitor stay."""
    import sys
    if sys.platform != 'win32':
        pytest.skip('Windows only')

    def check(windows):
        real = win_window.Win32()
        real.user32 = real._dwm = windows
        return real.title_bar_on_screen(7), windows.moves
    flags = (win_window.SWP_NOSIZE | win_window.SWP_NOZORDER | win_window.SWP_NOACTIVATE
             | win_window.SWP_NOOWNERZORDER)
    screen, work = (0, 0, 3840, 2160), (0, 48, 3840, 2160)                 # its taskbar on top
    one = {1: (screen, work)}
    assert check(StandInWindows((100, 20, 1380, 800), one)) == (28, [(7, None, 93, 48, 0, 0, flags)])
    assert check(StandInWindows((-32000, -32000, -31840, -31972), one, minimized=True)) == (0, [])
    assert check(StandInWindows(screen, one)) == (0, [])                       # full screen
    assert check(StandInWindows((0, -4, 3840, 800), one)) == (52, [(7, None, -7, 48, 0, 0, flags)])   # its width only
    assert check(StandInWindows(work, one)) == (0, [])                         # maximized
    assert check(StandInWindows((100, 20, 1380, 800), one, window_on=0)) == (0, [])
    above = (0, -1440, 2560, 0)
    two = {1: ((0, 0, 3840, 2160), (0, 0, 3840, 2100)), 2: (above, above)}
    assert check(StandInWindows((100, -4, 1380, 800), two)) == (0, [])         # on the monitor above
    two[2] = (above, (0, -1440, 2560, -40))                                    # on its taskbar
    assert check(StandInWindows((100, -4, 1380, 800), two)) == (4, [(7, None, 93, 0, 0, 0, flags)])


def test_the_real_move_takes_a_parked_window_down_by_the_pixels_asked():
    """The real GetWindowRect and SetWindowPos on a test window parked off-screen: 4 pixels down, the
    same left and size, still far off every screen (the foreground is the suite's own check)."""
    import ctypes
    import sys
    from ctypes import wintypes
    if sys.platform != 'win32':
        pytest.skip('Windows only')
    qapp()
    widget = QWidget()
    background_window(widget)
    widget.resize(200, 100)
    try:
        widget.show()
        QApplication.processEvents()
        real, hwnd = win_window.Win32(), int(widget.winId())

        def rect():
            r = wintypes.RECT()
            assert real.user32.GetWindowRect(hwnd, ctypes.byref(r))
            return r.left, r.top, r.right, r.bottom
        before = rect()
        assert real.move_down(hwnd, 4)
        assert rect() == (before[0], before[1] + 4, before[2], before[3] + 4) and rect()[1] < -5000
    finally:
        widget.close()
        widget.deleteLater()


def test_the_real_work_area_question_answers_for_points_on_and_off_the_screen():
    """Asks Windows only: the primary monitor's work area (SPI_GETWORKAREA) holds its own top-left
    corner, and a point far off every monitor is on none."""
    import ctypes
    import sys
    from ctypes import wintypes
    if sys.platform != 'win32':
        pytest.skip('Windows only')
    qapp()                              # per-monitor DPI awareness: physical pixels, as the player sees them
    work = wintypes.RECT()
    assert ctypes.windll.user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(work), 0)
    real = win_window.Win32()
    assert real.on_a_work_area(work.left, work.top) and real.on_a_work_area(work.right - 1, work.bottom - 1)
    assert not real.on_a_work_area(work.left, work.bottom) and not real.on_a_work_area(-30000, -30000)


def test_the_real_title_bar_call_leaves_a_window_on_no_monitor_where_it_is():
    """The real calls on a test window parked off-screen: it is on no monitor, so nothing moves."""
    import sys
    if sys.platform != 'win32':
        pytest.skip('Windows only')
    qapp()
    widget = QWidget()
    background_window(widget)
    widget.resize(200, 100)
    try:
        widget.show()
        QApplication.processEvents()
        place = widget.frameGeometry()
        real = win_window.Win32()
        assert real.placement(int(widget.winId())) is None
        assert real.title_bar_on_screen(int(widget.winId())) == 0
        QApplication.processEvents()
        assert widget.frameGeometry() == place and widget.x() < -5000
    finally:
        widget.close()
        widget.deleteLater()


def test_the_real_dark_title_bar_call_on_an_off_screen_window():
    """The real DwmSetWindowAttribute on a test window that never comes on screen, read back."""
    import sys
    if sys.platform != 'win32':
        pytest.skip('Windows only')
    qapp()
    widget = QWidget()
    background_window(widget)
    widget.resize(200, 100)
    try:
        real = win_window.Win32()
        hwnd = int(widget.winId())
        assert real.dark_title_bar(hwnd)
        assert real.title_bar_dark(hwnd) is True
    finally:
        widget.close()
        widget.deleteLater()


class StandInProcesses:
    """user32 and kernel32 as Win32.program calls them: ``windows`` {hwnd: process id}, ``paths`` {process
    id: its program's path, None where Windows will not say}; a process not in ``paths`` cannot be opened.
    The values are written through the pointers, as Windows writes them."""

    def __init__(self, windows, paths):
        self.windows, self.paths, self.opened, self.closed = windows, paths, [], []

    def GetWindowThreadProcessId(self, hwnd, pid):
        pid._obj.value = self.windows.get(hwnd, 0)
        return 1 if hwnd in self.windows else 0

    def OpenProcess(self, access, inherit, pid):
        self.opened.append((access, bool(inherit), pid))
        return 500 + pid if pid in self.paths else None

    def QueryFullProcessImageNameW(self, handle, flags, path, size):
        assert flags == 0 and size._obj.value == win_window.PATH_CHARS == 32768
        if self.paths[handle - 500] is None:
            return 0
        path.value = self.paths[handle - 500]
        size._obj.value = len(path.value)
        return 1

    def CloseHandle(self, handle):
        self.closed.append(handle)
        return 1


def test_a_window_s_program_is_this_process_or_another_program_s_file_name():
    import os
    import sys
    if sys.platform != 'win32':
        pytest.skip('Windows only')
    windows = StandInProcesses({7: 41, 8: os.getpid(), 9: 42, 10: 43},
                               {41: 'C:\\Program Files\\Mouse and Keyboard Center\\IPoint.EXE', 43: None})
    real = win_window.Win32()
    real.user32 = real.kernel32 = windows
    assert real.program(7) == (False, 'IPoint.EXE')         # the file's name as Windows gives it
    assert windows.opened == [(win_window.PROCESS_QUERY_LIMITED_INFORMATION, False, 41)] and windows.closed == [541]
    assert win_window.PROCESS_QUERY_LIMITED_INFORMATION == 0x1000
    assert real.program(8) == (True, '') and len(windows.opened) == 1       # this process: nothing is opened
    assert real.program(9) == (False, '') and windows.closed == [541]      # a process that cannot be opened
    assert real.program(10) == (False, '') and windows.closed == [541, 543]    # its path not given: closed all the same
    assert real.program(11) == (False, '') and len(windows.opened) == 3     # a window of no process: none opened
    # Windows itself, for a window of this process (made, never shown)
    qapp()
    widget = QWidget()
    try:
        assert win_window.Win32().program(int(widget.winId())) == (True, '')
    finally:
        widget.deleteLater()


def test_the_shell_s_window_belongs_to_explorer():
    """Windows itself, for a window of another process. Nothing changes: the shell's window is only asked for."""
    import ctypes
    import sys
    if sys.platform != 'win32':
        pytest.skip('Windows only')
    real = win_window.Win32()
    real.user32.GetShellWindow.restype = ctypes.c_void_p
    shell = real.user32.GetShellWindow()
    if not shell:
        pytest.skip('no shell window on this desktop')
    own, name = real.program(shell)
    assert (own, name.lower()) == (False, 'explorer.exe')


def test_the_foreground_watch_notes_each_window_with_its_program_as_it_is_handed_over(monkeypatch):
    import sys
    from types import SimpleNamespace
    if sys.platform != 'win32':
        pytest.skip('Windows only')
    clock = [10.0]
    monkeypatch.setattr(win_window, 'time', SimpleNamespace(monotonic=lambda: clock[0]))
    real, hooks = win_window.Win32(), []
    # SetWinEventHook as watch_front calls it: Windows refuses the first, grants the next
    real.user32 = SimpleNamespace(SetWinEventHook=lambda *asked: hooks.append(asked) or (77 if len(hooks) > 1 else 0))
    programs = {1: (True, '')}
    monkeypatch.setattr(real, 'program', lambda hwnd: programs.get(hwnd, (False, f'{hwnd}.exe')))
    for _ in range(3):
        real.watch_front()
    assert [asked[:3] + asked[4:] for asked in hooks] == [(3, 3, None, 0, 0, 0)] * 2, (
        'the foreground event of every process, out of context; asked again after a refusal, then one hook')
    proc = hooks[-1][3]
    proc(77, 3, 5, 0, 0, 0, 0)                                  # called as Windows calls it
    programs[5] = (False, '')                   # its program has ended since: the note keeps the name it had
    for at, hwnd in ((11.0, None), (12.0, 1)):                  # None: no window
        clock[0] = at
        proc(77, 3, hwnd, 0, 0, 0, 0)
    assert real.front_changes(10.0, 12.0) == [(False, '5.exe'), (True, '')]     # both ends count
    assert real.front_changes(10.1, 12.0) == [(True, '')] and real.front_changes(10.0, 11.9) == [(False, '5.exe')]
    for n in range(win_window.FRONT_KEPT):                      # the latest FRONT_KEPT are kept
        clock[0] = 20.0 + n
        proc(77, 3, 100 + n, 0, 0, 0, 0)
    assert real.front_changes(0, 99) == [(False, f'{100 + n}.exe') for n in range(win_window.FRONT_KEPT)]


def test_the_foreground_watch_never_breaks_the_player(monkeypatch):
    import ctypes

    class Broken:
        def __init__(self, error):
            self.error = error

        def watch_front(self):
            raise self.error('refused')
    for error in (OSError, ValueError, ctypes.ArgumentError):   # Windows' own, and a call ctypes would not make
        monkeypatch.setattr(win_window, 'SYSTEM', Broken(error))
        win_window.watch_front()
    monkeypatch.setattr(win_window, 'SYSTEM', None)                     # not Windows
    win_window.watch_front()
    assert win_window.front_changes(0, 99) == []
