# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""The console and the settings sheet of both desktop players (design-code 9; local-player-design
11.19): where every control sits and how large it is, at 1x and 2.5x scale, in 1080p and 4K
windows, in 4:3 and 21:9 windows, at the 640 px minimum and at a full-screen size (drawn larger);
the keys their tooltips name; autohide; the clocks; the subtitles' lift while the console shows;
and the top status band, where mpv draws its messages, left clear of all chrome.

1x and 2.5x run in a child pytest with QT_SCALE_FACTOR (a process has one scale); the other cases
run at the monitor's own per-monitor scale (native()). Every window is off-screen and never
activated (conftest.background_window); nothing here needs real focus. Windows keeps a top-level
window to about the desktop's size; this file lifts that limit in its processes (AnySize), so every
window is the size asked for on any screen, a 4K window on a 1080p desktop too (place() checks the
real window against Qt's). The real mpv render of
the subtitles' lift is tests/test_subtitles_console_mpv.py."""
import ctypes
import math
import os
import subprocess
import sys
import time
from ctypes import wintypes
from pathlib import Path

import pytest
from PySide6.QtCore import QAbstractNativeEventFilter, QEvent, QPoint, QPointF, QRect, QSettings, Qt
from PySide6.QtGui import QFont, QMouseEvent
from PySide6.QtWidgets import QApplication, QLabel, QPushButton, QStyle, QStyleFactory

from luxacris import design_tokens as T
from luxacris import player_ui
from luxacris.app import PlayerWindow
from luxacris.backend import MpvBackend
from luxacris.local_app import LocalPlayerWindow
from luxacris.local_library import Library
from luxacris.player_ui import Controls, PlayButton, status_band
from isolation import require_isolated

CHILD = os.environ.get('LUXACRIS_LAYOUT_CHILD') == '1'
SCREENS = {'1080p': (1920, 1080), '4K': (3840, 2160)}     # physical pixels of the window's video area
SCALES = (1.0, 2.5)


WM_GETMINMAXINFO = 0x0024


class MINMAXINFO(ctypes.Structure):
    _fields_ = [('ptReserved', wintypes.POINT), ('ptMaxSize', wintypes.POINT), ('ptMaxPosition', wintypes.POINT),
                ('ptMinTrackSize', wintypes.POINT), ('ptMaxTrackSize', wintypes.POINT)]


class AnySize(QAbstractNativeEventFilter):
    """Windows keeps a top-level window to its largest track size (WM_GETMINMAXINFO), about the desktop's
    size: a 3840x2160 player window on a 1080p desktop becomes about 1924x1084, though its Qt size can
    still read 3840x2160. Raised here to 32000 px each way, so the window really is the size the layout
    is checked at (place() compares the two), whatever screen the tests run on."""
    def nativeEventFilter(self, kind, message):
        msg = wintypes.MSG.from_address(int(message))
        if msg.message == WM_GETMINMAXINFO:
            info = MINMAXINFO.from_address(msg.lParam)
            info.ptMaxTrackSize.x = info.ptMaxTrackSize.y = 32000
        return False, 0


def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture(autouse=True, scope='module')
def any_size():
    """AnySize for this file's tests (and its children's), then the limit is back for the next file's."""
    app, lift = qapp(), AnySize()
    app.installNativeEventFilter(lift)
    yield
    app.removeNativeEventFilter(lift)


def make_window(kind, tmp_path, monkeypatch):
    require_isolated('test_player_layout.make_window')
    qapp()
    monkeypatch.setattr(MpvBackend, 'start', lambda *a, **k: None)
    settings = QSettings(str(tmp_path / f'{kind}.ini'), QSettings.Format.IniFormat)
    if kind == 'local':
        window = LocalPlayerWindow(settings=settings, library=Library(tmp_path / 'library.json'))
        window.stack.setCurrentWidget(window.video)   # the video page, as with a file open
    else:
        window = PlayerWindow(settings=settings)
    monkeypatch.setattr(window.backend, 'command', lambda *args: None)
    return window


def menu_buttons(window):
    """The menu buttons the bar shows: the YouTube player's gear; the local player's seven
    block buttons (six in a bar too narrow for Processed copy's), or in a narrow bar the overflow
    button the six fold into."""
    if not isinstance(window, LocalPlayerWindow):
        return [window.gear]
    blocks = list(window.menu_block_buttons.values())
    return [window.menu_overflow] if blocks[0].isHidden() else [b for b in blocks if not b.isHidden()]


def bar_buttons(window):
    """The console's buttons, left to right as designed (in a narrow local bar without
    Playback info, which gives way first)."""
    local = isinstance(window, LocalPlayerWindow)
    info = [] if local and window.info_button.isHidden() else [window.info_button]
    return [window.mute, *([window.previous_button] if local else []), window.play,
            *([window.next_button] if local else []), *info, window.cc, *menu_buttons(window),
            window.theater_button, window.fullscreen_button]


def rect(widget):
    return QRect(widget.mapToGlobal(QPoint(0, 0)), widget.size())


def native_size(window):
    """The real window's client size in physical px."""
    user32 = ctypes.WinDLL('user32')
    user32.GetClientRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    rect = wintypes.RECT()
    user32.GetClientRect(int(window.winId()), ctypes.byref(rect))
    return rect.right - rect.left, rect.bottom - rect.top


def place(window, width, height):
    """Give the video area width x height logical px (the window's minimum size may stop it; the screen's
    size does not: AnySize)."""
    app = qapp()
    window.show()
    app.processEvents()
    for _ in range(3):
        video = window.video.size()
        window.resize(window.width() + width - video.width(), window.height() + height - video.height())
        app.processEvents()
    if os.name == 'nt':
        real, dpr = native_size(window), window.devicePixelRatioF()
        assert abs(real[0] - window.width() * dpr) <= 1 and abs(real[1] - window.height() * dpr) <= 1, (
            'the real window is not the size Qt reports', real, window.size())
    controls = window.controls
    controls.timer.stop()
    controls.setGeometry(controls.bar_rect())
    controls.show()
    controls.layout().activate()
    app.processEvents()


def check_layout(window, scale, k=1.0):
    """Everything this file promises about one placed window, its chrome drawn at ``k``
    (ui_scale: 1 in a window)."""
    controls, video, menu = window.controls, window.video, window.settings_menu
    assert window.devicePixelRatioF() == pytest.approx(scale)
    assert controls.k == k
    px = controls.px
    bar, picture = rect(controls), rect(video)
    # Docked: the full width of the picture, its bottom HEIGHT px.
    assert bar.height() == px(Controls.HEIGHT) and bar.width() == picture.width()
    assert bar.bottom() == picture.bottom() and bar.left() == picture.left()
    # Two rows: the seek bar between the clocks, then the buttons.
    clocks = (window.time, window.total)
    seek = rect(window.seek)
    assert rect(window.time).right() < seek.left() and seek.right() < rect(window.total).left()
    assert seek.width() >= 0.6 * bar.width() and seek.height() == px(Controls.SEEK_ROW)
    for clock in clocks:
        assert clock.font().pixelSize() == px(T.TYPE_BODY[0]), clock.accessibleName()
        assert clock.font().featureTags() and QFont.Tag('tnum') in clock.font().featureTags()
        assert clock.font().featureValue(QFont.Tag('tnum')) == 1
        assert bar.contains(rect(clock))
    buttons = bar_buttons(window)
    for button in buttons:
        r = rect(button)
        assert button.isVisible() and bar.contains(r), button.accessibleName()
        assert r.top() > seek.bottom() - 1, button.accessibleName()        # below the seek row
        assert min(r.width(), r.height()) >= px(T.ICON_TOUCH_TARGET), button.accessibleName()
        assert button.iconSize().width() == px(T.ICON_SIZES[2]), button.accessibleName()   # 24 px glyphs
    # Left to right, never overlapping; the volume slider sits right of the mute button.
    lefts = [rect(b) for b in buttons]
    assert all(a.right() < b.left() for a, b in zip(lefts, lefts[1:]))
    assert rect(window.mute).right() < rect(window.volume).left() < rect(buttons[1]).left()
    # Play/pause: round, the largest target, in the middle of the console.
    play = rect(window.play)
    assert isinstance(window.play, PlayButton) and play.width() == px(Controls.PLAY)
    assert play.width() >= max(rect(b).width() for b in buttons)
    assert abs(play.center().x() - bar.center().x()) <= 1
    # The settings sheet: docked to the picture's right edge, between the status band and the console.
    menu.main()
    menu.show()
    menu.fit()
    qapp().processEvents()
    assert menu.k == k and menu.width() >= px(menu.WIDTH)
    sheet = rect(menu)
    band = QRect(picture.left(), picture.top(), picture.width(), status_band(picture.height()))
    assert sheet.right() == picture.right() and sheet.bottom() == bar.top() - 1
    assert picture.contains(sheet) and picture.contains(bar)       # nothing leaves the screen
    assert sheet.top() == band.bottom() + 1 and not sheet.intersects(band)
    assert not sheet.intersects(bar) and not bar.intersects(band)
    assert not any(rect(button).intersects(sheet) for button in buttons)   # the menu buttons stay reachable
    menu.hide()


@pytest.mark.parametrize('scale', SCALES)
def test_the_console_and_the_sheet_at_every_scale(scale, tmp_path):
    """Runs test_layout_here in a child pytest at QT_SCALE_FACTOR=scale."""
    if CHILD:
        pytest.skip('the child runs test_layout_here')
    run_child('test_layout_here', scale, tmp_path)


def run_child(test, scale, tmp_path):
    """Run ``test`` of this file in a child pytest at exactly ``scale``, whatever the monitor's
    own: the screen's factor off, Qt's global one set."""
    env = {**os.environ, 'LUXACRIS_LAYOUT_CHILD': '1', 'LUXACRIS_LAYOUT_SCALE': f'{scale:g}',
           'QT_ENABLE_HIGHDPI_SCALING': '0', 'QT_SCALE_FACTOR': f'{scale:g}'}
    env.pop('QT_SCREEN_SCALE_FACTORS', None)
    result = subprocess.run([sys.executable, '-m', 'pytest', '-q', '-p', 'no:cacheprovider',
                             f'{Path(__file__).resolve()}::{test}', '--basetemp', str(tmp_path / 'child')],
                            env=env, cwd=Path(__file__).resolve().parent.parent, capture_output=True, text=True,
                            timeout=300)
    assert result.returncode == 0, result.stdout[-4000:] + result.stderr[-2000:]
    assert '1 passed' in result.stdout


@pytest.mark.skipif(not CHILD, reason='Runs in the child of test_the_console_and_the_sheet_at_every_scale')
def test_layout_here(tmp_path, monkeypatch):
    from conftest import styled_app
    styled_app()     # the application stylesheet is in place before either player builds its console
    wanted = float(os.environ['LUXACRIS_LAYOUT_SCALE'])
    for kind in ('youtube', 'local'):
        window = make_window(kind, tmp_path / kind, monkeypatch)
        try:
            for name, (width, height) in SCREENS.items():
                size = (round(width / wanted), round(height / wanted))
                place(window, *size)
                assert (window.video.width(), window.video.height()) == size, name
                check_layout(window, wanted)
        finally:
            window.close()


# -------------------------------------------------------------------- keys, autohide, status band
@pytest.mark.parametrize('kind', ['youtube', 'local'])
def test_every_console_button_has_a_name_and_names_its_key(kind, tmp_path, monkeypatch):
    window = make_window(kind, tmp_path, monkeypatch)
    try:
        keys = {window.play: 'K', window.mute: 'M', window.cc: 'C', window.theater_button: 'T',
                window.fullscreen_button: 'F', window.info_button: 'I'}
        if kind == 'local':
            keys = {button: window.key_text(action) for button, action in (
                (window.play, 'pause'), (window.mute, 'mute'), (window.cc, 'captions'),
                (window.theater_button, 'theater'), (window.fullscreen_button, 'fullscreen'),
                (window.info_button, 'info'), (window.previous_button, 'previous_file'),
                (window.next_button, 'next_file'))}
        for button in bar_buttons(window):
            assert button.accessibleName() and button.toolTip(), button
        for button, key in keys.items():
            assert key and f'({key})' in button.toolTip(), (button.toolTip(), key)
        if kind == 'local':     # the block name is each block button's tooltip and accessible name
            names = ['Audio', 'Subtitles', 'Playlist', 'Video', 'HDR', 'Post-processing', 'Processed copy']
            assert [b.accessibleName() for b in window.menu_block_buttons.values()] == names
            assert [b.toolTip() for b in window.menu_block_buttons.values()] == names
            assert window.menu_overflow.accessibleName() == window.menu_overflow.toolTip() == 'Settings'
        else:
            assert window.gear.accessibleName() == 'Settings'
        assert window.time.accessibleName() == 'Elapsed time' and window.total.accessibleName() == 'Duration'
        assert window.seek.accessibleName() == 'Seek' and window.volume.accessibleName() == 'Volume'
    finally:
        window.close()


@pytest.mark.parametrize('kind', ['youtube', 'local'])
def test_the_console_hides_when_idle_and_returns_on_movement(kind, tmp_path, monkeypatch):
    window = make_window(kind, tmp_path, monkeypatch)
    try:
        window.loaded, window.paused, window.duration = True, False, 100.0
        window.show()
        qapp().processEvents()
        controls = window.controls
        controls.timer.stop()
        monkeypatch.setattr(QApplication, 'activeWindow', staticmethod(lambda: window))
        video = window.video
        point = [video.mapToGlobal(QPoint(video.width() // 2, video.height() // 3))]
        monkeypatch.setattr(player_ui.QCursor, 'pos', staticmethod(lambda: point[0]))
        controls.update_visibility()
        assert controls.isVisible() and controls.geometry() == controls.bar_rect()
        controls.last_move = time.monotonic() - Controls.IDLE_HIDE - 0.1
        controls.update_visibility()
        assert not controls.isVisible()
        point[0] = point[0] + QPoint(4, 0)        # a new point: QPoint's += changes it in place
        controls.update_visibility()
        assert controls.isVisible()
        window.paused = True                       # paused: the console stays
        controls.last_move = time.monotonic() - Controls.IDLE_HIDE - 0.1
        controls.update_visibility()
        assert controls.isVisible()
    finally:
        window.close()


def test_the_status_band_follows_mpvs_osd_scale():
    """mpv scales its OSD with the window height (720 px reference): the band is a margin and
    two lines at --osd-font-size, the size picture_status wraps the I overlay for."""
    from luxacris import picture_status
    assert picture_status.OSD_FONT_SIZE == 28
    assert status_band(720) == player_ui.STATUS_BAND_720 == 16 + 2 * 28 + 16
    assert status_band(1080) == 132 and status_band(864) == 106 and status_band(2160) == 264
    # The console never reaches into it, even in the smallest window either player allows.
    for minimum in (380, 580):
        assert Controls.HEIGHT + status_band(minimum) < minimum


def test_the_console_fits_a_scope_films_black_bars():
    """At 1280x720 or larger 16:9 windows a 2.39:1 film leaves bars of at least 92 px: the
    console covers no picture there."""
    for width in (1280, 1536, 1920, 3840):
        height = width * 9 // 16
        bars = (height - width / 2.39) / 2
        assert Controls.HEIGHT <= bars


def test_the_clock_shows_elapsed_and_duration_apart(tmp_path, monkeypatch):
    window = make_window('youtube', tmp_path, monkeypatch)
    try:
        window._event({'event': 'property-change', 'name': 'duration', 'data': 3725.0})
        window._event({'event': 'property-change', 'name': 'time-pos', 'data': 61.0})
        assert window.time.text() == '1:01' and window.total.text() == '1:02:05'
        assert isinstance(window.total, QLabel) and window.total.parent() is window.controls
        assert not isinstance(window.time, QPushButton)
    finally:
        window.close()


def test_the_lightest_console_is_the_blend_over_white():
    """design_tokens.CONSOLE_LIGHTEST, against which the console's contrast pairs are measured,
    is SURFACE_BASE at the console's alpha over a white picture."""
    from PySide6.QtGui import QColor
    base, alpha = QColor(T.SURFACE_BASE), Controls.SURFACE_ALPHA / 255
    blend = QColor(*(round(alpha * c + (1 - alpha) * 255) for c in (base.red(), base.green(), base.blue())))
    assert blend.name() == T.CONSOLE_LIGHTEST


def test_a_page_that_scrolls_keeps_its_rows_full_width(tmp_path, monkeypatch):
    """In a 720 px picture the Audio block is longer than the sheet: the sheet grows by the
    scroll bar's width, so the rows keep the width a page that fits has."""
    window = make_window('local', tmp_path, monkeypatch)
    try:
        place(window, 1280, 720)
        menu = window.settings_menu
        menu.show()
        for page in ('main', 'audio'):
            menu.main() if page == 'main' else menu.options(page)
            qapp().processEvents()
            scrolls = menu.scroll.verticalScrollBar().maximum() > 0
            assert scrolls == (page == 'audio'), page
            assert menu.geometry() == menu.sheet_rect()
            assert menu.scroll.viewport().width() == menu.WIDTH - 16, page
            assert rect(menu).right() == rect(window.video).right()
        menu.hide()
    finally:
        window.close()



# -------------------------------------------------------------------- other shapes and sizes
def native(window):
    """This process runs at the monitor's own scale (per-monitor DPI); the 1x and 2.5x cases above set QT_SCALE_FACTOR in a child instead."""
    return window.devicePixelRatioF()


@pytest.mark.parametrize('kind', ['youtube', 'local'])
@pytest.mark.parametrize('size', [(960, 720), (1260, 540)], ids=['4:3', '21:9'])
def test_the_console_and_the_sheet_in_a_4_3_and_a_21_9_window(kind, size, tmp_path, monkeypatch):
    window = make_window(kind, tmp_path, monkeypatch)
    try:
        place(window, *size)
        assert (window.video.width(), window.video.height()) == size
        check_layout(window, native(window))
    finally:
        window.close()


@pytest.mark.parametrize('kind', ['youtube', 'local'])
def test_full_screen_draws_the_console_and_the_sheet_larger(kind, tmp_path, monkeypatch):
    """Full screen on a 4K screen at 250 % (1536x864 logical px): ui_scale 1.2, every size of
    the console and the sheet in proportion, play/pause still centred. The window's state is
    stood in for: a real full screen would cover the user's screen (docs/dev/testing.md)."""
    window = make_window(kind, tmp_path, monkeypatch)
    try:
        place(window, 1536, 864)
        window._event({'event': 'property-change', 'name': 'duration', 'data': 12 * 3600})
        monkeypatch.setattr(window, 'isFullScreen', lambda: True)
        assert player_ui.ui_scale(window) == 1.2
        window.controls.apply_scale(player_ui.ui_scale(window))
        place(window, 1536, 864)
        check_layout(window, native(window), k=1.2)
        check_seek_stays_put(window)
        # Theater stays Theater there (it leaves full screen for the maximised window); Exit full
        # screen is the full-screen button's alone.
        window.controls.state = None
        window.controls.sync()
        assert window.theater_button.toolTip().startswith('Theater mode')
        assert window.theater_button.accessibleName().startswith('Theater mode')
        assert window.theater_button.icon().cacheKey() == player_ui.icon('window-maximize').cacheKey()
        assert window.fullscreen_button.toolTip().startswith('Exit full screen')
        labels = [b.toolTip() for b in bar_buttons(window)]
        assert sum(label.startswith('Exit full screen') for label in labels) == 1, labels
    finally:
        window.close()


@pytest.mark.parametrize('kind', ['youtube', 'local'])
def test_the_volume_handle_is_whole_at_every_scale(kind, tmp_path, monkeypatch):
    """The volume slider is as tall as its handle (the groove and its margins above and below) at
    every scale, in full screen too."""
    window = make_window(kind, tmp_path, monkeypatch)
    try:
        controls = window.controls
        for k in (1.0, 1.2, 1.5, 2.0, 3.0):
            controls.apply_scale(k)
            controls.layout().activate()
            px = controls.px
            assert window.volume.height() >= px(3) + 2 * px(5), k
    finally:
        window.close()


def device_edges(left, width, ratio):
    """A window's left and right edges in device px as Qt places it: position and size rounded
    to device pixels apart (qRound, halves up for these positive values)."""
    native_left = math.floor(left * ratio + 0.5)
    return native_left, native_left + math.floor(width * ratio + 0.5)


def test_a_sheet_is_a_whole_number_of_device_pixels_wide():
    """At 2.5 a 439 px sheet (Post-processing scrolling at 1.2) is 1097.5 device px: on a 1536 px
    full screen its left edge (2742.5) and width rounded up apart end at 3841, one device pixel past
    the screen's edge. Widened to whole device pixels it ends at 3840."""
    assert device_edges(1536 - 439, 439, 2.5) == (2743, 3841)
    for ratio, width, whole in ((2.5, 439, 440), (2.5, 440, 440), (1.25, 431, 432), (1.75, 433, 436),
                                (1.5, 437, 438), (1.0, 439, 439), (2.0, 523, 523), (3.0, 523, 523)):
        assert player_ui.device_width(width, ratio) == whole, (ratio, width)
        screen = 3840 / ratio if (3840 / ratio).is_integer() else 1536
        assert device_edges(screen - whole, whole, ratio)[1] == round(screen * ratio), (ratio, width)


POST_VALUES = {'artifacts': 'Auto · Restore · compressed', 'deband': 'Auto · Deband · detail',
               'denoise': 'Denoise · keeps grain · temporal', 'rescale': 'On · Double → Downscale',
               'sharpen': 'Auto · Medium · HDR amount', 'dither': 'Auto · error diffusion'}


@pytest.mark.parametrize('kind', ['youtube', 'local'])
def test_full_screen_post_processing_keeps_compare_in_view_and_titles_whole(kind, tmp_path, monkeypatch):
    """Full screen at 4K and 250 % (ui_scale 1.2), long values as a playing video has them: the
    Post-processing page scrolls, Compare original stays in view (pinned), every
    title stays whole, and the sheet is a whole
    number of device pixels wide, ending on the picture's right edge. Every other page fits."""
    from luxacris.player_ui import ElideLabel, MenuRow
    window = make_window(kind, tmp_path, monkeypatch)
    try:
        place(window, 1536, 864)
        monkeypatch.setattr(window, 'isFullScreen', lambda: True)
        window.controls.apply_scale(player_ui.ui_scale(window))
        place(window, 1536, 864)
        real = window.picture_values
        monkeypatch.setattr(window, 'picture_values', lambda: {**real(), **POST_VALUES})
        menu = window.settings_menu
        ratio = native(window)
        menu.show()
        for page in player_ui.PICTURE_PAGES:
            menu.open_block('post') if kind == 'local' and page == 'post' else menu.options(page)
            menu.fit()
            qapp().processEvents()
            assert menu.k == 1.2
            sheet, picture = rect(menu), rect(window.video)
            assert (menu.width() * ratio).is_integer(), (page, menu.width())
            assert sheet.right() == picture.right(), page
            # on the real full screen (left edge at 0), in device pixels
            assert device_edges(picture.width() - menu.width(), menu.width(), ratio)[1] == round(picture.width() * ratio)
            titles = [label for row in menu.page_widgets(MenuRow) for label in row.findChildren(ElideLabel)[:1]]
            assert not [label.full_text for label in titles if label.elided()], page
            if page != 'post':
                assert menu.scroll.verticalScrollBar().maximum() == 0, page
            if page == 'post':
                compare = next(row for row in menu.page_widgets(MenuRow) if row.property('title') == 'Compare original')
                assert sheet.contains(rect(compare)), rect(compare)
                assert rect(compare).top() >= rect(menu.scroll).bottom()       # under the scrolling rows
                assert menu.focusWidget() is not compare
                menu.focus_row(-1)                                              # the last stop: Compare
                assert menu.focusWidget() is compare
        menu.hide()
    finally:
        window.close()


# The longest values the Post-processing rows say (picture_status), a playing video's worst cases: each
# set at once (the Rescale row has two kinds of long value).
LONG_VALUES = ({'artifacts': 'Auto · Restore · compressed', 'deband': 'mpv built-in · too slow on this GPU',
                'denoise': 'Denoise · removes grain · temporal',
                'rescale': 'On · Double (Double Movie in place of Double Max)',
                'sharpen': 'Auto · Medium · HDR amount', 'dither': 'Blue noise · too slow on this GPU'},
               {'rescale': 'On · Double → Mitchell (transfer not known)'})
# The local player's longest main-page values while a video plays (local_ui.device_value,
# local_refresh.row_value): added to its main page as rows of their own.
PLAYING_ROWS = (('Output device', 'Default · Digital Audio Interface', 'speaker'),
                ('Refresh rate', '119.88 Hz · 59.94 Hz drops HDR · display sync off', 'sine-wave'))


@pytest.mark.parametrize('scale', (1.0, 1.5))
def test_no_menu_title_or_value_is_cut_off(scale, tmp_path):
    """Runs test_values_fit_here in a child pytest at QT_SCALE_FACTOR=scale (100 % and 150 %)."""
    if CHILD:
        pytest.skip('the child runs test_values_fit_here')
    run_child('test_values_fit_here', scale, tmp_path)


@pytest.mark.skipif(not CHILD, reason='Runs in the child of test_no_menu_title_or_value_is_cut_off')
def test_values_fit_here(tmp_path, monkeypatch):
    """Every page of both players' menus, in a 1280x720 window and full screen on a 1080p screen, with
    the longest values the rows say: no title or value ends in … (one that one line does not hold
    takes two, e.g. 'Auto · off for this video', and 'Tell me about new …' beside a value on two
    lines), and no note or heading is shorter than its wrapped text (the Step-down ladder's note lost
    its last line while the rows were kept at the top by the layout's alignment)."""
    from conftest import styled_app
    from luxacris.player_ui import ElideLabel, MenuRow
    styled_app()       # the players' style sheet, as main() sets it: the fonts a user sees
    wanted = float(os.environ['LUXACRIS_LAYOUT_SCALE'])
    cut = []
    for kind in ('youtube', 'local'):
        window = make_window(kind, tmp_path / kind, monkeypatch)
        try:
            real, menu = window.picture_values, window.settings_menu
            for longest in LONG_VALUES:
                monkeypatch.setattr(window, 'picture_values', lambda longest=longest: {**real(), **longest})
                for full, (width, height) in ((False, (1280, 720)), (True, (1920, 1080))):
                    monkeypatch.setattr(window, 'isFullScreen', lambda full=full: full)
                    place(window, round(width / wanted), round(height / wanted))
                    window.controls.apply_scale(player_ui.ui_scale(window))
                    menu.show()
                    for page in ['main', *menu.TITLES, 'playing']:
                        if page == 'playing' and kind != 'local':
                            continue
                        menu.main() if page in ('main', 'playing') else menu.options(page)
                        if page == 'playing':
                            for title, value, glyph in PLAYING_ROWS:
                                menu.row(title, value, glyph, arrow=True)
                        menu.fit()
                        qapp().processEvents()
                        cut += [(kind, full, page, label.full_text) for row in menu.page_widgets(MenuRow)
                                for label in row.findChildren(ElideLabel) if label.elided()]
                        cut += [(kind, full, page, label.text()[:60], label.height(), label.heightForWidth(label.width()))
                                for label in menu.body.findChildren(QLabel)
                                if label.isVisible() and label.wordWrap() and not isinstance(label, ElideLabel)
                                and label.height() < label.heightForWidth(label.width())]
                    menu.hide()
        finally:
            window.close()
    assert not cut


def test_a_title_or_value_on_two_lines_is_split_evenly():
    """A text one line cannot hold takes the most even two lines that fit, never a break before a
    separator; where no two lines hold it, the longest first line that fits and the rest ended in …."""
    from luxacris.player_ui import WrapLabel
    qapp()
    label = WrapLabel('Blue noise in place of error diffusion')
    metrics = label.fontMetrics()
    one_line = metrics.horizontalAdvance(label.full_text)
    assert label._split(metrics, one_line - 1) == 'Blue noise in place\nof error diffusion'
    label.set_full_text('Auto · Restore · compressed')
    assert label._split(metrics, metrics.horizontalAdvance(label.full_text) - 1) == 'Auto · Restore ·\ncompressed'
    label.set_full_text('Blue noise in place of error diffusion')
    # The case below needs a font where neither two-line split fits that width.
    assert metrics.horizontalAdvance('place of error diffusion') > metrics.horizontalAdvance('Blue noise in place')
    first, rest = label._split(metrics, metrics.horizontalAdvance('Blue noise in place') - 1).split('\n')
    assert first == 'Blue noise in' and rest.endswith('…')


@pytest.mark.parametrize('kind', ['youtube', 'local'])
def test_compare_follows_the_last_row_on_a_page_that_fits(kind, tmp_path, monkeypatch):
    """In a window (scale 1) where the Post-processing page fits, Compare original comes right after
    the last row, not at the sheet's bottom edge. (The YouTube player's Advanced… row is on its main page,
    so the page with the Preset row fits 1536×864, Brightness and colour's row too: its rows are 44 px; every
    other page's are 48.)"""
    from luxacris.player_ui import MenuRow
    window = make_window(kind, tmp_path, monkeypatch)
    try:
        place(window, 1536, 864)
        menu = window.settings_menu
        menu.show()
        menu.open_block('post') if kind == 'local' else menu.options('post')
        qapp().processEvents()
        assert menu.scroll.verticalScrollBar().maximum() == 0
        rows = [row for row in menu.page_widgets(MenuRow) if row.property('title')]
        compare, above = rows[-1], rows[-2]
        assert compare.property('title') == 'Compare original'
        assert rect(compare).top() - rect(above).bottom() <= menu.px(48), (rect(above), rect(compare))
        assert {row.height() for row in rows} == {menu.px(44)}
        for page in ('main', 'levels', 'deband'):
            menu.main() if page == 'main' else menu.options(page)
            qapp().processEvents()
            assert {row.height() for row in menu.page_widgets(MenuRow) if row.property('title')} == {menu.px(48)}, page
        menu.hide()
    finally:
        window.close()


# Full-screen sizes (logical px) and the scale each draws the chrome at: 4K at 100 %, a portrait
# 1080x1920 screen, a 4:3 screen and a 21:9 one.
SCREEN_SHAPES = {'16:9 4K': (3840, 2160, 3.0), 'portrait': (1080, 1920, 1.0), '4:3': (1600, 1200, 1.25),
                 '21:9': (3440, 1440, 2.0)}


def test_ui_scale_follows_the_full_screen_within_bounds(tmp_path, monkeypatch):
    """The screen's height / 720 or width / 1280, whichever is less, from 1 to 3."""
    window = make_window('youtube', tmp_path, monkeypatch)
    try:
        place(window, 1280, 720)
        assert player_ui.ui_scale(window) == 1.0               # a window: Windows' scaling only
        monkeypatch.setattr(window, 'isFullScreen', lambda: True)
        sizes = [(960, 540, 1.0), (1280, 720, 1.0), (1536, 864, 1.2), (1920, 1080, 1.5),
                 (7680, 4320, player_ui.UI_SCALE_MAX), *SCREEN_SHAPES.values()]
        for width, height, k in sizes:
            monkeypatch.setattr(window.video, 'width', lambda width=width: width)
            monkeypatch.setattr(window.video, 'height', lambda height=height: height)
            assert player_ui.ui_scale(window) == k, (width, height)
    finally:
        window.close()


def test_full_screen_on_every_screen_shape(tmp_path):
    """Runs test_full_screen_here in a child at scale 1: a 4K screen's 3840x2160 logical px, whatever
    the screen the tests run on (AnySize)."""
    if CHILD:
        pytest.skip('the child runs test_full_screen_here')
    run_child('test_full_screen_here', 1.0, tmp_path)


@pytest.mark.skipif(not CHILD, reason='Runs in the child of test_full_screen_on_every_screen_shape')
def test_full_screen_here(tmp_path, monkeypatch):
    """Full screen on each of SCREEN_SHAPES, both players: the console and the sheet at that
    scale stay on the screen, every button shows, play/pause stays centred (check_layout)."""
    from conftest import styled_app
    styled_app()
    for kind in ('youtube', 'local'):
        window = make_window(kind, tmp_path / kind, monkeypatch)
        monkeypatch.setattr(window, 'isFullScreen', lambda: True)
        try:
            # The file is already open when the console changes scale.
            window._event({'event': 'property-change', 'name': 'duration', 'data': 12 * 3600})
            for name, (width, height, k) in SCREEN_SHAPES.items():
                place(window, width, height)
                assert (window.video.width(), window.video.height()) == (width, height), name
                assert player_ui.ui_scale(window) == k, name
                window.controls.apply_scale(k)
                place(window, width, height)
                check_layout(window, 1.0, k=k)
                check_seek_stays_put(window)
        finally:
            window.close()


@pytest.mark.parametrize('kind', ['youtube', 'local'])
def test_the_smallest_window_keeps_play_centred(kind, tmp_path, monkeypatch):
    """At the 640x380 minimum the local player's console has no room for both side clusters:
    Playback info gives way (it stays on I and in the right-click menu), so play/pause stays
    on the centre line; a wider window shows it again."""
    from PySide6.QtWidgets import QMenu
    window = make_window(kind, tmp_path, monkeypatch)
    try:
        place(window, 640, 300)
        assert window.video.width() == 640
        controls = window.controls
        bar, play = rect(controls), rect(window.play)
        assert abs(play.center().x() - bar.center().x()) <= 1
        shown = [b for b in bar_buttons(window) if b.isVisible()]
        assert all(bar.contains(rect(b)) for b in shown)
        assert all(rect(a).right() < rect(b).left() for a, b in zip(shown, shown[1:]))
        assert window.info_button.isVisible() == (kind == 'youtube')       # YouTube's centre is play alone
        if kind == 'local':     # the block buttons folded into the overflow button
            assert window.menu_overflow.isVisible()
            assert not any(b.isVisible() for b in window.menu_block_buttons.values())
        menu = QMenu()
        window.context_actions(menu)
        assert any(a.text().startswith('Playback info') for a in menu.actions())
        place(window, 1280, 720)
        assert window.info_button.isVisible()
        assert abs(rect(window.play).center().x() - rect(controls).center().x()) <= 1
        if kind == 'local':     # wide again: the full row
            assert all(b.isVisible() for b in window.menu_block_buttons.values())
            assert not window.menu_overflow.isVisible()
    finally:
        window.close()


def test_the_block_buttons_fold_at_the_measured_widths(tmp_path, monkeypatch):
    """The local player's full bar needs 1072 px to keep play/pause centred (1×, 40 px wide
    right-hand buttons); narrower, Playback info gives way first, then Processed copy's button, so a
    half-screen 960 px window keeps the six playback blocks, and below 912 px they fold into the overflow
    button. Play/pause stays on the centre line at each step, and the row comes back."""
    window = make_window('local', tmp_path, monkeypatch)
    try:
        place(window, 1280, 720)
        controls = window.controls
        assert [controls.fold_threshold(n) for n in range(4)] == [1072, 992, 912, 512]
        assert {b.width() for b in bar_buttons(window) if controls.right.indexOf(b) >= 0} == {40}
        blocks = [b for page, b in window.menu_block_buttons.items() if page != 'copy']
        copy = window.menu_block_buttons['copy']
        for width, full, copied, info in (
                (1280, True, True, True), (1072, True, True, True), (1071, True, True, False),
                (992, True, True, False), (991, True, False, False), (960, True, False, False),
                (912, True, False, False), (911, False, False, False), (640, False, False, False),
                (1200, True, True, True)):
            place(window, width, 600)
            assert window.video.width() == width
            assert all(b.isVisible() == full for b in blocks), width
            assert copy.isVisible() == copied, width
            assert window.menu_overflow.isVisible() != full and window.info_button.isVisible() == info, width
            bar, shown = rect(controls), [b for b in bar_buttons(window) if b.isVisible()]
            assert abs(rect(window.play).center().x() - bar.center().x()) <= 1, width
            assert all(bar.contains(rect(b)) for b in shown), width
            assert all(rect(a).right() < rect(b).left() for a, b in zip(shown, shown[1:])), width
    finally:
        window.close()


def test_the_home_pages_sheet_reaches_the_bottom(tmp_path, monkeypatch):
    """On the home page there is no console: the sheet runs from the status band to the page's
    bottom, flush with its right edge."""
    window = make_window('local', tmp_path, monkeypatch)
    try:
        window.resize(1280, 750)
        window.show()
        window.stack.setCurrentWidget(window.home)
        qapp().processEvents()
        menu = window.settings_menu
        menu.main()
        menu.show()
        menu.fit()
        qapp().processEvents()
        page, sheet = rect(window.home), rect(menu)
        assert sheet.right() == page.right() and sheet.bottom() == page.bottom()
        assert sheet.top() == page.top() + status_band(page.height())
        menu.hide()
    finally:
        window.close()


def test_a_sheet_refitted_every_tick_is_never_resized_again(tmp_path, monkeypatch):
    """The console calls fit() every 100 ms while the sheet is open: once placed, a page that
    scrolls (the Audio block in a 720 px picture) is neither resized nor moved again."""
    from PySide6.QtCore import QEvent, QObject

    class Count(QObject):
        def __init__(self):
            super().__init__()
            self.events = []

        def eventFilter(self, watched, event):
            if event.type() in (QEvent.Type.Resize, QEvent.Type.Move):
                self.events.append(event.type())
            return False

    window = make_window('local', tmp_path, monkeypatch)
    try:
        place(window, 1280, 720)
        menu = window.settings_menu
        menu.show()
        menu.options('audio')
        menu.fit()
        qapp().processEvents()
        assert menu.scroll.verticalScrollBar().maximum() > 0
        placed = menu.geometry()
        count = Count()
        menu.installEventFilter(count)
        for _ in range(10):
            menu.fit()
            qapp().processEvents()
        assert count.events == [] and menu.geometry() == placed
        menu.removeEventFilter(count)
        menu.hide()
    finally:
        window.close()


def check_seek_stays_put(window):
    """A 12-hour file reserves eight characters for each clock at the current scale."""
    for clock in (window.time, window.total):
        assert clock.minimumWidth() >= clock.fontMetrics().horizontalAdvance('00:00:00'), clock.accessibleName()
    seen = set()
    for position, text in ((5.0, '0:05'), (600.0, '10:00'), (3600.0, '1:00:00'), (36000.0, '10:00:00')):
        window._event({'event': 'property-change', 'name': 'time-pos', 'data': position})
        window.controls.layout().activate()
        qapp().processEvents()
        assert window.time.text() == text
        seen.add((rect(window.seek).left(), rect(window.seek).width()))
    assert len(seen) == 1, seen


@pytest.mark.parametrize('kind', ['youtube', 'local'])
def test_the_seek_bar_holds_still_as_the_elapsed_time_grows(kind, tmp_path, monkeypatch):
    """Both clocks are as wide as the duration's text: 0:05 to 10:00:00 of a 12-hour file leave the
    seek bar where it is."""
    window = make_window(kind, tmp_path, monkeypatch)
    try:
        place(window, 1280, 720)
        window._event({'event': 'property-change', 'name': 'duration', 'data': 12 * 3600})
        check_seek_stays_put(window)
    finally:
        window.close()


def test_the_youtube_player_raises_its_captions_while_the_console_shows(tmp_path, monkeypatch):
    """Plain text rises by sub-margin-y (the console's height, in mpv's 720 px units); hidden,
    mpv's default margin is back. Only changes are sent."""
    window = make_window('youtube', tmp_path, monkeypatch)
    sent = []
    try:
        monkeypatch.setattr(MpvBackend, 'connected', property(lambda self: True))
        monkeypatch.setattr(window.backend, 'set', lambda key, value: sent.append((key, value)))
        place(window, 1280, 720)
        window.controls.hide()
        window.media_tracks = [{'type': 'sub', 'id': 1, 'selected': True, 'codec': 'subrip'}]
        window.osd_dimensions = {'w': 3200, 'h': 1800, 'mt': 0, 'mb': 0}
        window.place_subtitles(fresh=True)
        assert dict(sent) == {'sub-scale': 1.0, 'secondary-sub-scale': 1.0, 'sub-pos': 100, 'sub-margin-y': 34,
                              'sub-ass-force-margins': False}
        sent.clear()
        window.console_covers(Controls.HEIGHT)
        assert sent == [('sub-margin-y', 34 + Controls.HEIGHT)]
        sent.clear()
        window.console_covers(Controls.HEIGHT)
        assert sent == []
        window.console_covers(0)
        assert sent == [('sub-margin-y', 34)]
    finally:
        window.close()


def test_the_youtube_player_lifts_styled_subtitles_in_the_black_bars_too(tmp_path, monkeypatch):
    """In black bars in the YouTube window: a styled (ASS) file on a 2.39:1 picture at 1280x720 (bars of 92 px)
    sits in the picture, where the console (88 px) stays within the bar, or in the window with the switch on,
    where the console's height lifts it (the rule: test_lifted_subtitles_clear_the_console_for_every_kind)."""
    window = make_window('youtube', tmp_path, monkeypatch)
    sent = []
    try:
        monkeypatch.setattr(MpvBackend, 'connected', property(lambda self: True))
        monkeypatch.setattr(window.backend, 'set', lambda key, value: sent.append((key, value)))
        place(window, 1280, 720)
        window.controls.hide()
        window.media_tracks = [{'type': 'sub', 'id': 1, 'selected': True, 'codec': 'ass'}]
        window.osd_dimensions = {'w': 1280, 'h': 720, 'mt': 92, 'mb': 92}
        window.place_subtitles(fresh=True)
        window.console_covers(Controls.HEIGHT)
        assert dict(sent)['sub-pos'] == 100 and dict(sent)['sub-ass-force-margins'] is False
        window.set_subtitle_style(osd=False, in_bars=True)
        assert dict(sent)['sub-pos'] == 100 - 14 and dict(sent)['sub-ass-force-margins'] is True
    finally:
        window.close()


# -------------------------------------------------------------------- the rules behind them
def test_lifted_subtitles_clear_the_console_for_every_kind():
    from luxacris.view_math import lifted_subtitles
    # Hidden console: the viewer's position, In black bars' offset for bitmaps, mpv's margin.
    assert lifted_subtitles(100, False, 'text', 0, 720) == {'sub-pos': 100, 'sub-margin-y': 34}
    assert lifted_subtitles(100, True, 'image', 0, 720, 92, 92) == {'sub-pos': 110, 'sub-margin-y': 34}
    # Plain text: the margin grows by the console, in 720 px units.
    assert lifted_subtitles(100, False, 'text', 88, 720)['sub-margin-y'] == 34 + 88
    assert lifted_subtitles(100, False, 'text', 106, 864)['sub-margin-y'] == 34 + 89
    # Styled: by the console's part over its frame (the picture, or the window in bars).
    assert lifted_subtitles(100, False, 'ass', 88, 720)['sub-pos'] == 100 - 14
    assert lifted_subtitles(100, False, 'ass', 88, 720, 92, 92)['sub-pos'] == 100       # in the bar
    assert lifted_subtitles(100, True, 'ass', 88, 720, 92, 92)['sub-pos'] == 100 - 14
    # Bitmaps stay inside the picture: a console within the bar moves nothing, one over the
    # picture raises them from 100 by its part over it.
    assert lifted_subtitles(100, True, 'image', 88, 720, 92, 92)['sub-pos'] == 110
    assert lifted_subtitles(100, True, 'image', 88, 800, 40, 40)['sub-pos'] == 100 - 7
    assert lifted_subtitles(100, False, 'image', 88, 720)['sub-pos'] == 100 - 13
    assert lifted_subtitles(120, False, 'image', 88, 720)['sub-pos'] == 100 - 13
    assert lifted_subtitles(5, False, 'image', 88, 720)['sub-pos'] == 0
    # Text and styled subtitles kept at 120 are placed as at 100, the console shown or not.
    for kind, bars, lift in (('text', False, 0), ('text', False, 88), ('ass', False, 88), ('ass', True, 88),
                             ('ass', True, 0)):
        assert lifted_subtitles(120, bars, kind, lift, 720, 92, 92) == lifted_subtitles(100, bars, kind, lift, 720, 92, 92)
    assert lifted_subtitles(120, False, 'image', 0, 720)['sub-pos'] == 120


@pytest.mark.parametrize('kind', ['youtube', 'local'])
def test_the_mute_button_says_unmute_while_muted(kind, tmp_path, monkeypatch):
    """The button names what a click does: Unmute (its glyph volume-off) while muted, name and
    tooltip, whoever mutes (the button, M, the page); the local player's key editor keeps it."""
    window = make_window(kind, tmp_path, monkeypatch)
    try:
        key = 'M' if kind == 'youtube' else window.key_text('mute')       # as the menus write keys
        assert window.mute.toolTip() == window.mute.accessibleName() == f'Mute ({key})'
        window.mute.click()
        assert window.mute.isChecked()
        assert window.mute.toolTip() == window.mute.accessibleName() == f'Unmute ({key})'
        assert window.mute.icon().cacheKey() == player_ui.icon('volume-off').cacheKey()
        if kind == 'local':
            window.keys_changed()
            assert window.mute.toolTip() == window.mute.accessibleName() == f'Unmute ({key})'
        window.mute.setChecked(False)            # the browser page's own mute
        assert window.mute.toolTip() == window.mute.accessibleName() == f'Mute ({key})'
        assert window.mute.icon().cacheKey() == player_ui.icon('volume-high').cacheKey()
        if kind == 'local':                      # its key taken away in the key editor: none named
            for combo in list(window.keymap.keys('mute')):
                window.keymap.remove('mute', combo)
            window.keys_changed()
            assert window.mute.toolTip() == window.mute.accessibleName() == 'Mute'
            window.mute.click()
            assert window.mute.toolTip() == window.mute.accessibleName() == 'Unmute'
    finally:
        window.close()


def mouse(widget, kind, x, buttons, button=Qt.MouseButton.NoButton):
    point = QPointF(x, widget.height() / 2)
    QApplication.sendEvent(widget, QMouseEvent(kind, point, QPointF(widget.mapToGlobal(point.toPoint())),
                                               button, buttons, Qt.KeyboardModifier.NoModifier))


@pytest.mark.parametrize('kind', ['youtube', 'local'])
def test_a_click_on_the_volume_puts_it_under_the_pointer(kind, tmp_path, monkeypatch):
    """As on the seek bar: a press sets the volume under the pointer and a drag from there follows
    it (QSlider's own press stepped 10 toward the pointer, and a drag off the handle moved nothing);
    mpv gets each value."""
    window = make_window(kind, tmp_path, monkeypatch)
    sent = []
    monkeypatch.setattr(window.backend, 'set', lambda name, value: sent.append((name, value)))
    # The players' style (main() sets Fusion), whose own press steps toward the pointer; tests may run
    # under Windows' style, whose press already puts the handle there.
    fusion = QStyleFactory.create('Fusion')
    try:
        window.volume.setStyle(fusion)
        hint = window.volume.style().styleHint(QStyle.StyleHint.SH_Slider_AbsoluteSetButtons, None, window.volume)
        assert not hint & Qt.MouseButton.LeftButton.value     # Fusion's left press pages
        for k in (1.0, 2.0):
            window.controls.apply_scale(k)
            window.controls.layout().activate()
            volume, left = window.volume, Qt.MouseButton.LeftButton
            volume.setValue(100)
            mouse(volume, QEvent.Type.MouseButtonPress, volume.width() / 2, left, left)
            assert 45 <= volume.value() <= 55 and volume.isSliderDown()
            mouse(volume, QEvent.Type.MouseMove, 0, left)
            assert volume.value() == 0 and sent[-1] == ('volume', 0)
            mouse(volume, QEvent.Type.MouseMove, volume.width() * 3 / 4, left)
            assert 70 <= volume.value() <= 80
            mouse(volume, QEvent.Type.MouseButtonRelease, volume.width() - 1, Qt.MouseButton.NoButton, left)
            assert volume.value() == 100 and not volume.isSliderDown() and sent[-1] == ('volume', 100)
            mouse(volume, QEvent.Type.MouseMove, 0, Qt.MouseButton.NoButton)      # released: no drag
            assert volume.value() == 100
    finally:
        window.close()


@pytest.mark.parametrize('kind', ['youtube', 'local'])
def test_theater_in_full_screen_goes_to_the_maximised_window(kind, tmp_path, monkeypatch):
    """T or the Theater button in full screen leaves it for theater mode (the window maximised);
    Exit full screen and F go back to the window as it was. The window's state is stood in for."""
    window = make_window(kind, tmp_path, monkeypatch)
    try:
        left = []
        monkeypatch.setattr(window, 'isFullScreen', lambda: True)
        monkeypatch.setattr(window, 'exit_fullscreen', lambda: left.append(window._was_maximized))
        window._was_maximized = False
        window.toggle_theater()
        assert left == [True]
        window.theater_button.click()
        assert left == [True, True]
        window._was_maximized = False
        window.toggle_fullscreen()
        assert left == [True, True, False]
        # Its glyph says where it goes: maximise from full screen (a maximised window's too), restore
        # from the maximised window.
        monkeypatch.setattr(window, 'isMaximized', lambda: True)
        glyph = lambda: window.theater_button.icon().cacheKey()
        window.controls.state = None
        window.controls.sync()
        assert glyph() == player_ui.icon('window-maximize').cacheKey()
        monkeypatch.setattr(window, 'isFullScreen', lambda: False)
        window.controls.sync()
        assert glyph() == player_ui.icon('window-restore').cacheKey()
        assert window.theater_button.toolTip().startswith('Theater mode')
    finally:
        window.close()


def test_a_long_post_processing_summary_is_shortened_to_fit():
    from luxacris.player_ui import compact_summary
    fits = lambda text: len(text) <= 26
    assert compact_summary('Deband · Double', fits) == 'Deband · Double'
    assert compact_summary('Deband · Double → Downscale', fits) == 'Deband · Double · +1 more'
    assert compact_summary('Restore · Deband · Double → Sharpen → Dither', fits) == 'Restore · Deband · +3 more'
    assert compact_summary('Downscale', lambda text: False) == 'Downscale'


def test_a_shortened_summary_keeps_the_whole_for_screen_readers(tmp_path, monkeypatch):
    window = make_window('local', tmp_path, monkeypatch)
    try:
        whole = 'Restore · Deband · Double → Downscale → Sharpen'
        monkeypatch.setattr(window, 'picture_summary', lambda: whole)
        menu = window.settings_menu
        menu.show()
        menu.main()
        menu.fit()
        qapp().processEvents()
        row = next(b for b in menu.body.findChildren(QPushButton) if b.property('title') == 'Post-processing')
        shown = [label.text().replace('\n', ' ') for label in row.findChildren(QLabel)
                 if label.text().endswith('more')]
        assert shown and shown[0] != whole and menu.fits_value(shown[0])
        assert row.accessibleName() == f'Post-processing {whole}' and row.toolTip() == whole
    finally:
        window.close()
