# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Seek-bar thumbnails with the real mpv (design 9.2 WP-F VERIFY). Run with
LUXACRIS_INTEGRATION=1 on Windows.

Everything stays off-screen and never takes focus: the helper renders into a
native child beneath a playing player's picture (both decode on the GPU when
it offers it), and its window screenshots must still be complete.
A clip tagged PQ/BT.2020 by the format filter must come out tone-mapped to SDR.
"""
import ctypes
import os
from pathlib import Path
import subprocess
import time

import pytest
from PySide6.QtCore import QPoint, QSettings
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication, QWidget

from luxacris import backend as mpv_backend
from luxacris import local_previews, previews
from luxacris.config import executable

pytestmark = pytest.mark.integration

W, H, SECONDS = 640, 360, 20                # 16:9, larger than the 480x270 thumbnails
PQ = {'vf': 'format=gamma=pq:primaries=bt.2020'}


def level(second):
    return 16 + 10 * second


@pytest.fixture(scope='module')
def clip(tmp_path_factory):
    """H.264 (keyframe every second): the top half's grey level tells the
    second, the bottom half is a fixed gradient."""
    folder = tmp_path_factory.mktemp('previews')
    raw, path = folder / 'clip.y4m', folder / 'clip.mkv'
    chroma = bytes([128]) * (W * H // 2)
    bottom = bytes(16 + (x * 219) // (W - 1) for x in range(W)) * (H // 2)
    with raw.open('wb') as output:
        output.write(f'YUV4MPEG2 W{W} H{H} F24:1 Ip A1:1 C420jpeg\n'.encode())
        for frame in range(SECONDS * 24):
            output.write(b'FRAME\n' + bytes([level(frame // 24)]) * (W * H // 2) + bottom + chroma)
    subprocess.run([executable('mpv'), '--no-config', str(raw), f'--o={path}', '--ovc=libx264',
                    '--ovcopts=crf=18,preset=veryfast,g=24,keyint_min=24', '--of=matroska'],
                   check=True, capture_output=True, stdin=subprocess.DEVNULL, timeout=180,
                   creationflags=subprocess.CREATE_NO_WINDOW)
    raw.unlink()
    return path


class Foreground:
    def __init__(self):
        self.user32 = ctypes.windll.user32
        self.first = self.user32.GetForegroundWindow()
        self.changed = []

    def sample(self):
        now = self.user32.GetForegroundWindow()
        if now != self.first:
            self.changed.append(now)


@pytest.fixture
def app():
    return QApplication.instance() or QApplication([])


def waiter(app, foreground):
    def wait(condition, seconds=15):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            app.processEvents()
            foreground.sample()
            if condition():
                return True
            time.sleep(0.005)
        return condition()
    return wait


def query(wait, backend, replies, prop):
    request = backend.command('get_property', prop)
    assert wait(lambda: request in replies, 5), prop
    return replies[request].get('data')


def top_and_bottom(path):
    image = QImage(str(path))
    assert not image.isNull(), path
    return image, image.pixelColor(image.width() // 2, image.height() // 4).red(), \
        image.pixelColor(image.width() // 2, 3 * image.height() // 4).red()


def test_thumbnails_beside_a_playing_player_are_sdr(app, clip, tmp_path):
    from conftest import background_window
    foreground = Foreground()
    wait = waiter(app, foreground)
    host = QWidget()
    background_window(host)
    host.resize(960, 540)
    video = QWidget(host)
    video.setAttribute(previews.Qt.WidgetAttribute.WA_NativeWindow)
    video.setGeometry(0, 0, 960, 540)
    host.show()
    main, main_replies = mpv_backend.MpvBackend(), {}
    main.event.connect(lambda m: main_replies.update({m['request_id']: m}) if 'request_id' in m else None)
    helper = previews.ThumbnailHelper(video)
    made, missed, failed, helper_replies = [], [], [], {}
    helper.ready.connect(made.append)
    helper.missed.connect(missed.append)
    helper.failed.connect(failed.append)
    try:
        main.start(int(video.winId()), web=False, extra=['--ao=null', '--loop-file=inf'])
        assert wait(lambda: main.connected, 20)
        main.command('loadfile', str(clip))
        assert wait(lambda: (query(wait, main, main_replies, 'time-pos') or 0) > 0.3, 20)
        helper.resize((480, 270))
        cache = tmp_path / 'cache'
        seconds = (2.5, 9.5, 15.5)
        sdr = [previews.Job(clip, s, cache / f'sdr{i}.jpg', i) for i, s in enumerate(seconds)]
        started = time.monotonic()
        helper.request(sdr)
        assert wait(lambda: len(made) + len(missed) == 3, 30), (failed, missed)
        assert not missed and not failed and len(made) == 3
        elapsed = time.monotonic() - started
        helper.backend.event.connect(lambda m: helper_replies.update({m['request_id']: m}) if 'request_id' in m else None)
        # Both decode on the GPU side by side, and the player keeps playing.
        main_decoder = query(wait, main, main_replies, 'hwdec-current')
        assert query(wait, helper.backend, helper_replies, 'hwdec-current') == main_decoder
        position = query(wait, main, main_replies, 'time-pos')
        assert wait(lambda: query(wait, main, main_replies, 'time-pos') != position, 5)
        target = query(wait, helper.backend, helper_replies, 'video-target-params')
        assert target['primaries'] == 'bt.709' and target['gamma'] not in ('pq', 'hlg'), target
        tops = []
        for job in sdr:
            image, top, bottom = top_and_bottom(job.target)
            # The window screenshot of an occluded off-screen child is the whole picture
            assert abs(image.width() - 480) <= 3 and abs(image.height() - 270) <= 3, image.size()
            tops.append(top)
            assert 110 <= bottom <= 145, bottom      # mid-grey of the gradient
        # Keyframe seeks land on the bucket's second: 2, 9, 15 -> rising grey levels
        assert tops[0] < tops[1] < tops[2], tops
        # PQ/BT.2020 (tagged by the filter): tone-mapped into the same SDR target
        made.clear()
        pq = [previews.Job(clip, s, cache / f'pq{i}.jpg', i, PQ) for i, s in enumerate(seconds[1:])]
        helper.request(pq)
        assert wait(lambda: len(made) == 2, 30), (failed, missed)
        out = query(wait, helper.backend, helper_replies, 'video-out-params')
        assert out['gamma'] == 'pq' and out['primaries'] == 'bt.2020', out
        target = query(wait, helper.backend, helper_replies, 'video-target-params')
        assert target['primaries'] == 'bt.709' and target['gamma'] not in ('pq', 'hlg'), target
        for job, untagged in zip(pq, sdr[1:]):
            _, top, _ = top_and_bottom(job.target)
            _, plain, _ = top_and_bottom(untagged.target)
            assert top != plain and 0 < top < 255
        print(f'3 thumbnails in {elapsed:.2f} s (cold start), decoder {main_decoder}')
    finally:
        helper.stop()
        main.close()
        host.close()
        app.processEvents()
    assert not foreground.changed, 'a window took the foreground'


def test_hovering_the_local_player_shows_a_thumbnail(app, clip, tmp_path, monkeypatch):
    from luxacris.local_app import LocalPlayerWindow
    from luxacris.local_library import Library
    foreground = Foreground()
    wait = waiter(app, foreground)
    monkeypatch.setattr(local_previews, 'ENABLED', True)
    window = LocalPlayerWindow(settings=QSettings(str(tmp_path / 'local.ini'), QSettings.Format.IniFormat),
                               library=Library(tmp_path / 'library.json'))
    window.show()
    try:
        assert wait(lambda: window.backend.connected, 20)
        window.open_path(str(clip))
        assert wait(lambda: window.loaded and window.duration > 0 and window.video_params, 20)
        feature = next(f for f in window.features if isinstance(f, local_previews.PreviewsFeature))
        window.seek.hoverMoved.emit(0.5, QPoint(0, 0))
        assert wait(lambda: feature.popup is not None and feature.popup.picture.isVisible(), 20), \
            (feature.missing, feature.dead, feature.unusable, window.source, window.local_path, feature.media)
        popup = feature.popup
        assert popup.stamp.text() in ('0:09', '0:10') and popup.width() <= 192 and popup.x() < -5000
        assert feature.helper.widget.parentWidget() is window.video
        assert wait(lambda: feature.known == {0, 1}, 20), feature.known     # 10 s buckets
        window.seek.hoverLeft.emit()
        window.close_file()
        assert not feature.helper.running and not popup.isVisible()
    finally:
        window.close()
        app.processEvents()
    assert not foreground.changed, 'a window took the foreground'
