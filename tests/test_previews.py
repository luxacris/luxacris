# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Seek-bar hover previews (design 9.2 WP-F): bucket math, the cache, the helper
mpv (faked here), the popup and the Local Player feature. The real helper runs
in test_previews_mpv.py (LUXACRIS_INTEGRATION=1)."""
import ctypes
import os
from pathlib import Path
import threading
import time

import pytest
from PySide6.QtCore import QObject, QPoint, QRect, QSettings, Qt, Signal
from PySide6.QtGui import QColor, QFont, QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QPushButton, QWidget

from luxacris import local_previews, previews
from luxacris.preview_popup import PreviewPopup, popup_position, popup_width
from test_local_player import (CHAPTERS, assert_steady_width, load, make_window, media, no_display_probe,
                               qapp)  # noqa: F401


# ---------------------------------------------------------------- pure helpers
def test_buckets_are_ten_seconds_or_a_two_hundredth():
    assert previews.bucket_seconds(60) == 10 and previews.bucket_count(60) == 6
    assert previews.bucket_seconds(7200) == 36 and previews.bucket_count(7200) == 200
    assert previews.bucket_of(7199.9, 7200) == 199 and previews.bucket_of(-3, 7200) == 0
    assert previews.bucket_of(1e9, 7200) == 199
    assert previews.bucket_time(0, 7200) == 18 and previews.bucket_time(199, 7200) == 7182
    assert previews.bucket_time(0, 5) == 4.5          # inside a short file
    assert previews.bucket_count(0) == 0 and previews.bucket_of(3, 0) is None
    assert previews.bucket_count(61) == 7


def test_neighbours_come_nearest_first_inside_the_file():
    assert previews.around(5, 200) == [5, 6, 4, 7, 3]
    assert previews.around(0, 3) == [0, 1, 2]
    assert previews.around(199, 200) == [199, 198, 197]


def test_chapter_at_a_moment():
    chapters = [{'start': 0.0, 'title': 'Opening'}, {'start': 300.0, 'title': 'Middle'}]
    assert previews.chapter_at(chapters, 10) == 'Opening'
    assert previews.chapter_at(chapters, 300) == 'Middle'
    assert previews.chapter_at([], 10) == '' and previews.chapter_at(None, 10) == ''


def test_the_cache_key_follows_the_file_and_what_shapes_the_picture(tmp_path):
    video = tmp_path / 'Film.mkv'
    video.write_bytes(b'x' * 10)
    key = previews.cache_key(video, 7200, 480)
    assert key == previews.cache_key(str(video).upper(), 7200, 480)      # Windows paths ignore case
    assert key != previews.cache_key(video, 7200, 192)
    assert key != previews.cache_key(video, 3600, 480)
    assert key != previews.cache_key(video, 7200, 480, '@luxacris-display:format:colorlevels=full')
    os.utime(video, ns=(1, 1))
    assert key != previews.cache_key(video, 7200, 480)
    assert previews.cache_key(tmp_path / 'gone.mkv', 7200, 480) is None


def test_only_fixed_drives_are_prepared():
    kinds = {'C:\\': previews.DRIVE_FIXED, 'E:\\': 2, 'Z:\\': 4}
    assert previews.is_fixed_drive(r'C:\Videos\Film.mkv', kinds.get, lambda _: 17)
    assert not previews.is_fixed_drive(r'E:\Film.mkv', kinds.get)          # removable
    assert not previews.is_fixed_drive(r'Z:\Film.mkv', kinds.get)          # network drive
    assert not previews.is_fixed_drive(r'\\nas\share\Film.mkv', lambda _: previews.DRIVE_FIXED)
    if os.name == 'nt':
        system = os.environ.get('SystemDrive', 'C:') + '\\Windows\\notepad.exe'
        assert previews.is_fixed_drive(system)


def test_the_cache_drops_the_least_recently_used_files_first(tmp_path):
    now = time.time()
    for age, name in ((300, 'old'), (200, 'older-but-open'), (100, 'recent')):
        folder = tmp_path / name
        folder.mkdir()
        (folder / '0.jpg').write_bytes(b'x' * 1000)
        os.utime(folder, (now - age, now - age))
    # 'older-but-open' is older than 'recent' but kept: the player shows it
    os.utime(tmp_path / 'older-but-open', (now - 400, now - 400))
    stale = tmp_path / 'recent' / '3.tmp.jpg'
    stale.write_bytes(b'x' * 50)
    os.utime(stale, (now - 3600, now - 3600))
    assert previews.prune(tmp_path, limit=2000, keep={'older-but-open'}) == 2000
    assert sorted(p.name for p in tmp_path.iterdir()) == ['older-but-open', 'recent']
    assert not stale.exists()
    assert previews.prune(tmp_path / 'missing', limit=0) == 0


def test_pruning_runs_off_the_ui_thread(tmp_path, monkeypatch):
    seen = []
    monkeypatch.setattr(previews, 'prune', lambda *a: seen.append(threading.current_thread()))
    thread = previews.prune_async(tmp_path, keep={'x'})
    thread.join(5)
    assert seen and seen[0] is not threading.main_thread()


def test_thumbnails_render_at_the_popups_size_in_pixels():
    assert previews.thumbnail_size(16 / 9, 1.0) == (192, 108)
    assert previews.thumbnail_size(16 / 9, 2.5) == (480, 270)
    assert previews.thumbnail_size(2.39, 1.25) == (240, 100)
    assert previews.thumbnail_size(None, 4.0) == (480, 270)          # capped; unknown aspect is 16:9


def test_the_popup_is_clamped_to_the_player():
    player = QRect(1000, 500, 800, 450)
    assert popup_width(800) == 192 and popup_width(150) == 126 and popup_width(50) == 80
    assert popup_position(player, 900, 1400, 192, 130) == QPoint(1304, 758)   # centred, 12 px above the bar
    assert popup_position(player, 900, 1001, 192, 130).x() == 1008           # left edge + 8
    assert popup_position(player, 900, 1799, 192, 130).x() == 1800 - 192 - 8


# ---------------------------------------------------------------- the helper (fake mpv)
class FakeProcess(QObject):
    started = Signal()

    def processId(self):
        return 0


class FakeMpv(QObject):
    ready = Signal()
    event = Signal(dict)
    error = Signal(str)
    diagnostic = Signal(str)
    instances = []

    def __init__(self, parent=None):
        super().__init__(parent)
        self.process, self.commands, self.args = FakeProcess(self), [], None
        self.asynchronous, self.closed = set(), False
        FakeMpv.instances.append(self)

    def start(self, window_id, extra=(), web=True, observe=()):
        self.window_id, self.args, self.web = window_id, list(extra), web

    def command(self, *args):
        self.commands.append(args)
        return len(self.commands)

    def command_async(self, *args):
        self.asynchronous.add(len(self.commands) + 1)
        return self.command(*args)

    def close(self):
        self.closed = True

    def named(self, name):
        return [c for c in self.commands if c[0] == name]

    def shoot(self, error='success'):
        """Answer the last screenshot as mpv would (writing the file on success)."""
        request = max(self.asynchronous)
        command = self.commands[request - 1]
        if error == 'success':
            Path(command[1]).write_bytes(_jpeg())
        self.event.emit({'request_id': request, 'error': error})


def _jpeg(color='#3080c0'):
    image = QImage(480, 270, QImage.Format.Format_RGB32)
    image.fill(QColor(color))
    path = Path(os.environ.get('TEMP', '.')) / f'luxacris-preview-test-{os.getpid()}.jpg'
    image.save(str(path), 'JPG')
    data = path.read_bytes()
    path.unlink()
    return data


@pytest.fixture
def fake_mpv(monkeypatch):
    qapp()
    FakeMpv.instances = []
    monkeypatch.setattr(previews.mpv_backend, 'MpvBackend', FakeMpv)
    return FakeMpv.instances


def jobs(tmp_path, *buckets, path='Film.mkv'):
    return [previews.Job(tmp_path / path, b * 10 + 5, tmp_path / 'cache' / f'{b}.jpg', b) for b in buckets]


def collect(helper):
    helper.results = []
    helper.ready.connect(lambda job: helper.results.append(('ready', job.bucket)))
    helper.missed.connect(lambda job: helper.results.append(('missed', job.bucket)))
    helper.failed.connect(lambda message: helper.results.append(('failed', message)))
    return helper


def test_the_helper_renders_beneath_the_picture_and_never_plays(fake_mpv, tmp_path):
    from conftest import background_window
    host = QWidget()
    background_window(host)
    host.resize(640, 360)
    host.show()
    try:
        helper = collect(previews.ThumbnailHelper(host, arguments=lambda: ['--extra=1']))
        helper.resize((480, 270))
        helper.request(jobs(tmp_path, 3, 4))
        mpv = fake_mpv[0]
        assert helper.widget.parentWidget() is host and not helper.widget.isWindow()
        ratio = helper.widget.devicePixelRatioF()
        assert abs(helper.widget.width() * ratio - 480) <= 2 and abs(helper.widget.height() * ratio - 270) <= 2
        assert mpv.web is False and mpv.args[-1] == '--extra=1'
        for arg in ('--pause=yes', '--audio=no', '--hr-seek=no', '--target-trc=srgb', '--target-prim=bt.709',
                    '--target-colorspace-hint=no', '--screenshot-format=jpg'):
            assert arg in mpv.args
        assert not any(a.startswith(('--vf', '--hwdec=')) for a in mpv.args)    # the player's decoder choice
        helper.stop()
        assert helper.widget is None and mpv.closed
    finally:
        host.close()


def test_the_helper_seeks_to_keyframes_and_saves_window_screenshots(fake_mpv, tmp_path):
    helper = collect(previews.ThumbnailHelper(None))
    helper.request(jobs(tmp_path, 3, 4))
    mpv = fake_mpv[0]
    mpv.ready.emit()
    load = mpv.named('loadfile')[-1]
    assert load[1] == str(tmp_path / 'Film.mkv') and load[4] == {'start': '35.000'}
    mpv.event.emit({'event': 'playback-restart'})          # the previous file's: ignored
    assert not mpv.asynchronous
    mpv.event.emit({'event': 'file-loaded'})
    mpv.event.emit({'event': 'playback-restart'})
    shot = mpv.commands[max(mpv.asynchronous) - 1]
    assert shot[0] == 'screenshot-to-file' and shot[2] == 'window' and shot[1].endswith('3.tmp.jpg')
    mpv.shoot()
    QApplication.processEvents()
    assert helper.results == [('ready', 3)]
    assert (tmp_path / 'cache' / '3.jpg').is_file() and not (tmp_path / 'cache' / '3.tmp.jpg').exists()
    assert mpv.commands[-1] == ('seek', 45.0, 'absolute+keyframes')      # same file: no reload
    mpv.event.emit({'event': 'playback-restart'})
    mpv.shoot(error='error running command')
    QApplication.processEvents()
    assert helper.results[-1] == ('missed', 4) and not helper.busy
    # Another file: loaded first, paused at the job's moment
    helper.request(jobs(tmp_path, 1, path='Other.mkv'))
    assert mpv.named('loadfile')[-1][1] == str(tmp_path / 'Other.mkv') and len(fake_mpv) == 1
    helper.stop()


def test_new_hovers_replace_what_waits(fake_mpv, tmp_path):
    helper = collect(previews.ThumbnailHelper(None))
    first = jobs(tmp_path, 1, 2, 3)
    helper.request(first)
    assert helper.current == first[0] and helper.queue == first[1:]
    helper.request(jobs(tmp_path, 1, 8, 9))         # the job in flight is not repeated
    assert helper.current == first[0] and [j.bucket for j in helper.queue] == [8, 9]
    helper.clear()
    assert helper.queue == [] and helper.busy
    helper.stop()
    assert not helper.busy and fake_mpv[0].closed


def test_a_file_that_keeps_failing_is_given_up(fake_mpv, tmp_path):
    helper = collect(previews.ThumbnailHelper(None))
    gave_up = []
    helper.gave_up.connect(gave_up.append)
    helper.request(jobs(tmp_path, 1, 2, 3, 4, 5))
    mpv = fake_mpv[0]
    mpv.ready.emit()
    mpv.event.emit({'event': 'file-loaded'})
    mpv.event.emit({'event': 'playback-restart'})
    for _ in range(previews.MAX_MISSES):
        mpv.shoot(error='error')
        QApplication.processEvents()
        mpv.event.emit({'event': 'playback-restart'})
    assert [r for r, _ in helper.results] == ['missed'] * previews.MAX_MISSES
    assert gave_up == [str(tmp_path / 'Film.mkv')]
    assert mpv.closed and not helper.busy and not helper.dead     # other files may still work
    helper.request(jobs(tmp_path, 1, path='Other.mkv'))
    assert len(fake_mpv) == 2
    helper.stop()


def test_an_unreadable_file_drops_its_jobs(fake_mpv, tmp_path):
    helper = collect(previews.ThumbnailHelper(None))
    helper.request(jobs(tmp_path, 1, 2) + jobs(tmp_path, 7, path='Other.mkv'))
    mpv = fake_mpv[0]
    mpv.ready.emit()
    gave_up = []
    helper.gave_up.connect(gave_up.append)
    mpv.event.emit({'event': 'end-file', 'reason': 'error'})
    QApplication.processEvents()
    assert helper.results == [('missed', 1)] and gave_up == [str(tmp_path / 'Film.mkv')]
    # The same (healthy) mpv goes on with the other file; nothing is relaunched
    assert helper.current.bucket == 7 and len(fake_mpv) == 1 and not mpv.closed
    assert mpv.named('loadfile')[-1][1] == str(tmp_path / 'Other.mkv')
    helper.stop()


def test_a_helper_that_cannot_start_stops_the_session(fake_mpv, tmp_path):
    helper = collect(previews.ThumbnailHelper(None))
    helper.request(jobs(tmp_path, 1, 2))
    fake_mpv[0].error.emit('mpv could not start')
    assert helper.results == [('missed', 1), ('failed', 'mpv could not start')] and helper.dead
    helper.request(jobs(tmp_path, 3))
    assert len(fake_mpv) == 1 and not helper.busy


def test_a_stuck_seek_times_out(fake_mpv, tmp_path, monkeypatch):
    helper = collect(previews.ThumbnailHelper(None))
    helper.request(jobs(tmp_path, 1, 2))
    mpv = fake_mpv[0]
    mpv.ready.emit()
    mpv.event.emit({'event': 'file-loaded'})
    mpv.event.emit({'event': 'playback-restart'})
    mpv.shoot()
    QApplication.processEvents()
    assert helper.state == 'seeking'
    helper._timeout()
    QApplication.processEvents()
    assert helper.results == [('ready', 1), ('missed', 2)]
    # The abandoned seek's late restart takes no picture for the next job: it loads the file again.
    helper.request(jobs(tmp_path, 3))
    QApplication.processEvents()
    assert helper.state == 'loading' and mpv.named('loadfile')[-1][4]['start'] == '35.000'
    mpv.event.emit({'event': 'playback-restart'})
    QApplication.processEvents()
    assert helper.state == 'loading' and not helper._shot
    helper.stop()


# ---------------------------------------------------------------- the popup
def test_the_popup_never_takes_focus_or_input():
    qapp()
    popup = PreviewPopup()
    flags = popup.windowFlags()
    for flag in (Qt.WindowType.Tool, Qt.WindowType.WindowDoesNotAcceptFocus,
                 Qt.WindowType.WindowTransparentForInput, Qt.WindowType.FramelessWindowHint):
        assert flags & flag
    assert popup.testAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
    popup.deleteLater()


# ---------------------------------------------------------------- the feature
class Foreground:
    """Samples the foreground window. Only this process's windows count: the user may switch windows
    while the test runs. A child process's windows are left to fgwatch (this test starts none)."""
    def __init__(self):
        self.user32 = ctypes.windll.user32
        self.first = self.user32.GetForegroundWindow()
        self.seen = set()

    def sample(self):
        hwnd = self.user32.GetForegroundWindow()
        pid = ctypes.c_ulong(0)
        self.user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        self.seen.add((hwnd, pid.value))

    def unchanged(self):
        self.sample()
        return all(hwnd == self.first or pid != os.getpid() for hwnd, pid in self.seen)


def feature(window):
    return next(f for f in window.features if isinstance(f, local_previews.PreviewsFeature))


@pytest.fixture
def player(tmp_path, monkeypatch, media, fake_mpv):
    from conftest import styled_app
    styled_app()
    folder, files = media
    window, fake = make_window(tmp_path, monkeypatch)
    window.show()
    QApplication.processEvents()
    load_video(window, fake, files['Ep 1.mkv'], chapters=CHAPTERS)
    yield window, fake, feature(window)
    window.close()
    QApplication.processEvents()


def load_video(window, fake, path, aspect=(1920, 1080), **options):
    load(window, fake, path, duration=1000.0, **options)
    window._event({'event': 'property-change', 'name': 'video-params', 'data': {'dw': aspect[0], 'dh': aspect[1]}})


def hover(window, fraction):
    window.seek.hoverMoved.emit(fraction, QPoint(0, 0))


def enable(monkeypatch, delay=0):
    monkeypatch.setattr(local_previews, 'ENABLED', True)
    monkeypatch.setattr(local_previews, 'HOVER_DELAY_MS', delay)


def settle():
    for _ in range(3):
        QApplication.processEvents()
        time.sleep(0.01)


def test_hovered_time_keeps_its_clock_font(player):
    from luxacris import design_tokens as T
    window, _, previews = player
    hover(window, 11 / window.duration)
    popup = previews.popup
    assert popup.stamp.isVisible() and popup.stamp.text() == '0:11'
    shown = popup.stamp.font()
    popup.frame.setStyleSheet(popup.frame.styleSheet())
    for font in (shown, popup.stamp.font()):
        assert font.families() == [T.FONT_FAMILY, T.FONT_FALLBACK]
        assert font.pixelSize() == 13 and font.weight() == QFont.Weight.DemiBold
        assert not font.italic() and font.letterSpacing() == 0
        assert QFont.Tag('tnum') in font.featureTags() and font.featureValue(QFont.Tag('tnum')) == 1


def test_hovered_time_stays_the_same_width_as_its_digits_change(player):
    window, _, previews = player
    hover(window, 11 / window.duration)
    stamp = previews.popup.stamp
    first = stamp.text()
    hover(window, 0)
    assert stamp.isVisible() and (first, stamp.text()) == ('0:11', '0:00')
    assert_steady_width(stamp.font(), first, stamp.text())


def test_hovering_shows_time_and_chapter_off_screen_without_focus(player):
    window, _, f = player
    foreground = Foreground()
    hover(window, 0.5)
    settle()
    popup = f.popup
    assert popup.isVisible() and popup.stamp.text() == '8:20' and popup.chapter.text() == 'Middle'
    assert not popup.picture.isVisible()                # tests: no helper (ENABLED False)
    assert f.helper is None
    video = QRect(window.video.mapToGlobal(QPoint(0, 0)), window.video.size())
    assert popup.width() <= 192 and video.left() + 8 <= popup.x() <= video.right() - popup.width() - 7
    assert popup.geometry().bottom() < window.seek.mapToGlobal(QPoint(0, 0)).y()
    assert popup.x() < -5000            # where the (off-screen) player is
    hover(window, 0.05)
    settle()
    assert popup.stamp.text() == '0:50' and popup.chapter.text() == 'Opening'
    window.seek.hoverLeft.emit()
    assert not popup.isVisible()
    assert foreground.unchanged()
    assert QApplication.focusWindow() is not popup.windowHandle()


def test_the_popup_is_above_the_controls(player):
    window, _, f = player
    window.controls.setVisible(True)
    hover(window, 0.3)
    settle()
    user32 = ctypes.windll.user32
    user32.GetWindow.restype = ctypes.c_void_p
    user32.GetWindow.argtypes = (ctypes.c_void_p, ctypes.c_uint)
    controls, above = int(window.controls.winId()), int(f.popup.winId())
    hwnd = above
    while hwnd:
        hwnd = user32.GetWindow(hwnd, 3)        # GW_HWNDPREV: towards the top
        assert hwnd != controls, 'the popup is beneath the controls'
    hwnd, below = above, []
    while hwnd:
        hwnd = user32.GetWindow(hwnd, 2)        # GW_HWNDNEXT: towards the bottom
        below.append(hwnd)
    assert controls in below, 'the controls are not in the popup\'s z-order'


def test_hovers_ask_the_helper_for_the_bucket_and_its_neighbours(player, monkeypatch):
    window, _, f = player
    enable(monkeypatch)
    hover(window, 0.5)          # 500 s: bucket 50 of 100
    settle()
    helper = f.helper
    assert [j.bucket for j in [helper.current, *helper.queue]] == [50, 51, 49, 52, 48]
    assert helper.current.seconds == 505 and helper.current.target.parent.parent == local_previews.CACHE
    assert helper.widget.parentWidget() is window.video        # beneath the picture
    mpv = FakeMpv.instances[-1]
    mpv.ready.emit()
    mpv.event.emit({'event': 'file-loaded'})
    mpv.event.emit({'event': 'playback-restart'})
    mpv.shoot()
    settle()
    assert f.popup.picture.isVisible() and f.popup.picture.width() == f.popup.width()
    assert 50 in f.known
    # Moving on: cached buckets are shown at once and not asked again
    hover(window, 0.505)
    settle()
    assert f.popup.picture.isVisible()
    assert 50 not in [j.bucket for j in helper.queue]


def test_nothing_is_asked_while_the_player_buffers_or_previews_are_off(player, monkeypatch):
    window, _, f = player
    enable(monkeypatch)
    window._event({'event': 'property-change', 'name': 'paused-for-cache', 'data': True})
    hover(window, 0.5)
    settle()
    assert f.helper is None and f.popup.isVisible()        # time and chapter still show
    window._event({'event': 'property-change', 'name': 'paused-for-cache', 'data': False})
    hover(window, 0.5)
    settle()
    assert f.helper.busy
    window._event({'event': 'property-change', 'name': 'paused-for-cache', 'data': True})
    assert f.helper.queue == []                             # waiting jobs dropped at once
    f.set_mode('off')
    assert not f.helper.running and window.settings.value('previews/mode') == 'off'
    window._event({'event': 'property-change', 'name': 'paused-for-cache', 'data': False})
    hover(window, 0.7)
    settle()
    assert not f.helper.busy and f.popup.isVisible() and not f.popup.picture.isVisible()


def test_cached_thumbnails_show_immediately(player, monkeypatch):
    window, _, f = player
    enable(monkeypatch, delay=10000)
    hover(window, 0.0)
    folder = f.media['folder']
    assert not folder.exists()              # made with the first thumbnail
    folder.mkdir(parents=True)
    (folder / '20.jpg').write_bytes(_jpeg())
    f.media, f.known = None, set()          # re-read the folder, as when the file opens
    hover(window, 0.205)
    settle()
    assert f.popup.picture.isVisible() and 20 in f.known
    assert f.helper is None                 # nothing to make


def test_closing_the_file_stops_the_helper(player, monkeypatch):
    window, _, f = player
    enable(monkeypatch)
    hover(window, 0.5)
    settle()
    assert f.helper.running
    window.close_file()
    assert not f.helper.running and not f.popup.isVisible() and f.media is None


def test_a_new_file_starts_fresh_and_releases_the_old_one(player, monkeypatch, media):
    window, fake, f = player
    enable(monkeypatch)
    hover(window, 0.5)
    settle()
    key = f.media['key']
    mpv = FakeMpv.instances[-1]
    mpv.ready.emit()                        # the helper opens Ep 1
    assert f.helper.loaded[0].endswith('Ep 1.mkv')
    window._event({'event': 'start-file'})  # a reload of the same file keeps the helper
    assert f.media is None and not f.helper.queue and not f.known and f.helper.running
    load_video(window, fake, media[1]['Ep 2.mkv'])
    # Switched: the helper must not keep Ep 1 open (Explorer could not move it)
    assert mpv.closed and not f.helper.running
    hover(window, 0.5)
    assert f.media['path'].endswith('Ep 2.mkv') and f.media['key'] != key


def test_a_file_the_helper_gives_up_starts_no_more_helpers(player, monkeypatch, media):
    window, fake, f = player
    enable(monkeypatch)
    monkeypatch.setattr(local_previews, 'PREPARE_DELAY_MS', 0)
    monkeypatch.setattr(previews, 'drive_type', lambda root: previews.DRIVE_FIXED)
    monkeypatch.setattr(previews, 'bus_type', lambda root: 17)
    hover(window, 0.5)
    settle()
    mpv = FakeMpv.instances[-1]
    mpv.ready.emit()
    mpv.event.emit({'event': 'end-file', 'reason': 'error'})
    settle()
    assert f.unusable and f.media is None and not f.helper.busy
    window.seek.hoverLeft.emit()
    for fraction in (0.1, 0.3, 0.9):        # new buckets ask nothing
        hover(window, fraction)
        settle()
    assert f.popup.isVisible() and f.popup.stamp.text() == '15:00'     # time and chapter stay
    window.seek.hoverLeft.emit()
    f.set_mode('prepare')
    f._prepare_tick()
    assert not f.helper.busy and not f.prepare_timer.isActive() and len(FakeMpv.instances) == 1
    # Opened again: tried again
    load_video(window, fake, media[1]['Ep 1.mkv'])
    hover(window, 0.5)
    settle()
    assert f.helper.busy


def test_thumbnails_wait_for_the_aspect_and_follow_it(player, monkeypatch, media):
    window, fake, f = player
    enable(monkeypatch)
    load(window, fake, media[1]['Ep 2.mkv'], duration=1000.0)      # file-loaded before video-params
    hover(window, 0.5)
    settle()
    assert f.media is None and f.helper is None and f.popup.isVisible()
    window._event({'event': 'property-change', 'name': 'video-params', 'data': {'dw': 1920, 'dh': 803}})
    settle()                                # the waiting hover asks by itself
    ratio = window.video.devicePixelRatioF()
    width, height = f.media['size']
    assert abs(width / height - 1920 / 803) < 0.05 and f.helper.size == (width, height)
    key = f.media['key']
    window._event({'event': 'property-change', 'name': 'video-params', 'data': {'dw': 1920, 'dh': 1080}})
    hover(window, 0.5)
    assert f.media['key'] != key and f.media['size'] == previews.thumbnail_size(16 / 9, ratio)


def test_thumbnails_follow_the_players_input_filter(player, monkeypatch):
    window, _, f = player
    enable(monkeypatch)
    hover(window, 0.5)
    settle()
    key = f.media['key']
    assert f.helper.current.options == {}
    # The Dolby Vision profile (or an input-range override) changes the filter
    window.display.filter = '@luxacris-display:format:colorlevels=full'
    window.seek.hoverLeft.emit()
    hover(window, 0.6)
    settle()
    assert f.media['key'] != key and f.media['vf'] == window.display.filter
    assert f.helper.queue[-1].options == {'vf': '@luxacris-display:format:colorlevels=full'}


def test_thumbnails_follow_the_edition_playing(player, monkeypatch):
    """Another edition is another timeline: its thumbnails are its own, from that edition."""
    from luxacris import local_disc
    window, _, f = player
    enable(monkeypatch)
    hover(window, 0.5)
    settle()
    key = f.media['key']
    local_disc.feature_of(window).variant = 1
    window.seek.hoverLeft.emit()
    hover(window, 0.6)
    settle()
    assert f.media['key'] != key and f.media['edition'] == 1
    assert f.helper.queue[-1].options == {'edition': '1'}


def test_only_the_plain_file_mpv_plays_gets_thumbnails(player, monkeypatch, tmp_path):
    window, _, f = player
    enable(monkeypatch)
    window.source = 'bd://mpls/800'         # e.g. an ISO or Blu-ray folder opened for local_path
    hover(window, 0.5)
    settle()
    assert f.media is None and f.unusable and f.helper is None
    iso = tmp_path / 'Disc.iso'
    iso.write_bytes(b'x')
    f.unusable = False
    window.local_path = window.source = str(iso)
    hover(window, 0.5)
    settle()
    assert f.media is None and f.helper is None


def test_the_idle_stop_waits_for_a_busy_helper(player, monkeypatch):
    window, _, f = player
    enable(monkeypatch)
    hover(window, 0.5)
    settle()
    assert f.helper.busy
    f._idle()
    assert f.helper.running and f.idle_timer.isActive()     # looked again later
    f.helper.clear()
    f.helper.current = None
    f._idle()
    assert not f.helper.running


def test_preparing_holds_while_the_player_seeks(player, monkeypatch):
    window, _, f = player
    enable(monkeypatch)
    monkeypatch.setattr(local_previews, 'PREPARE_DELAY_MS', 0)
    monkeypatch.setattr(previews, 'drive_type', lambda root: previews.DRIVE_FIXED)
    monkeypatch.setattr(previews, 'bus_type', lambda root: 17)
    f.set_mode('prepare')
    window._event({'event': 'seek'})
    f._prepare_tick()
    assert f.helper is None
    window._event({'event': 'playback-restart'})
    f._prepare_tick()
    assert f.helper is None                 # a few seconds more
    f.seek_hold = time.monotonic() - 1
    f._prepare_tick()
    assert f.helper.busy


def test_external_disks_are_not_prepared():
    fixed = lambda _: previews.DRIVE_FIXED
    assert previews.is_fixed_drive(r'C:\Film.mkv', fixed, lambda _: 17)          # NVMe
    assert not previews.is_fixed_drive(r'F:\Film.mkv', fixed, lambda _: 7)       # USB disk
    assert previews.is_fixed_drive(r'C:\Film.mkv', fixed, lambda _: None)        # unknown bus


def test_preparing_runs_only_on_fixed_drives_while_the_player_is_calm(player, monkeypatch):
    window, _, f = player
    enable(monkeypatch)
    monkeypatch.setattr(local_previews, 'PREPARE_DELAY_MS', 0)
    kinds = {'kind': previews.DRIVE_FIXED}
    monkeypatch.setattr(previews, 'drive_type', lambda root: kinds['kind'])
    monkeypatch.setattr(previews, 'bus_type', lambda root: 17)
    window._event({'event': 'property-change', 'name': 'time-pos', 'data': 300.0})
    f.set_mode('prepare')
    f._prepare_tick()
    assert f.helper.current.bucket == 30          # from the playing position on
    f.helper.stop()
    window._event({'event': 'property-change', 'name': 'paused-for-cache', 'data': True})
    f._prepare_tick()
    assert not f.helper.busy
    window._event({'event': 'property-change', 'name': 'paused-for-cache', 'data': False})
    hover(window, 0.9)
    f._prepare_tick()
    assert not f.helper.busy                       # holds off while the user hovers
    window.seek.hoverLeft.emit()
    f.helper.stop()
    # Not on a network share or a removable drive
    kinds['kind'] = 4
    f.media = None
    f._start_preparing(0)
    f._prepare_tick()
    assert not f.helper.busy and not f.prepare_timer.isActive()


def test_the_setting_lives_on_the_video_page_not_the_main_menu(player, tmp_path, monkeypatch):
    window, _, f = player
    menu = window.settings_menu
    menu.main()
    rows = [b.accessibleName() for b in menu.body.findChildren(QPushButton)]
    assert not any(r.startswith(('Seek', 'Advanced')) for r in rows)    # a set-once preference
    # On the Video page (design 11.1; before, in the Advanced window); Back returns there.
    menu.open_page('video')
    row = next(b for b in menu.body.findChildren(QPushButton) if b.property('title') == 'Seek-bar thumbnails')
    assert row.accessibleName() == 'Seek-bar thumbnails On hover'
    row.click()
    assert menu.page == 'previews' and menu.PARENTS['previews'] == 'video'
    choice = next(b for b in menu.body.findChildren(QPushButton) if b.accessibleName() == 'On hover + prepare')
    choice.click()
    assert f.mode == 'prepare' and window.settings.value('previews/mode') == 'prepare'
    next(b for b in menu.body.findChildren(QPushButton) if b.accessibleName() == 'Off').click()
    assert f.mode == 'off' and menu.page == 'previews'
    QTest.keyClick(menu, Qt.Key.Key_Escape)
    assert menu.page == 'video' and f.row_value() == 'Off'
    menu.hide()
    # Restored by the next window
    again, _ = make_window(tmp_path, monkeypatch)
    try:
        assert feature(again).mode == 'off'
    finally:
        again.close()
