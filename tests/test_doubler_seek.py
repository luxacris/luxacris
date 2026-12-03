# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Arrow-key seeks stay responsive with Double running (real mpv, vo=gpu-next,
D3D11 and Vulkan). Run with LUXACRIS_INTEGRATION=1 on Windows.

Two GUI-side costs come with Double: reading vo-passes (27 passes, about 50 KB; each read
holds mpv's core for 26-37 ms) and generating the doubler shader (25-50 ms of Python). The
cost is read only while it matters and never right after a seek, and a missing shader is
written on a worker, off the GUI thread.

Windows stay off-screen and never take focus (conftest; check with fgwatch: 0 foreground
changes); mpv renders off-screen and is muted.
"""
import json
import os
from pathlib import Path
import subprocess
import time

import pytest
from PySide6.QtCore import QSettings, Qt, QTimer
from PySide6.QtWidgets import QApplication

from luxacris import doubler, shader_warmup
from luxacris.app import PlayerWindow
from luxacris.config import DOUBLER, DOUBLER_MAX
from luxacris.local_app import LocalPlayerWindow
from luxacris.local_library import Library

pytestmark = [pytest.mark.integration, pytest.mark.serial,      # seek latency and GUI stalls are timed
              pytest.mark.skipif(not doubler.shipped('clean'), reason='Double Movie weights are not in this build')]

K, M = Qt.Key, Qt.KeyboardModifier
SEEKS = (K.Key_Right, K.Key_Left, K.Key_Right, K.Key_Right, K.Key_Left,
         K.Key_Left, K.Key_Right, K.Key_Right, K.Key_Left, K.Key_Left)   # stays within 7-18 s of the 30 s film


def mpv():
    return os.environ.get('LUXACRIS_MPV') or str(Path(__file__).parents[1] / '.tools' / 'mpv-patched' / 'mpv.exe')


@pytest.fixture(scope='module')
def film(tmp_path_factory):
    """30 s of 1080p24 H.264 with a keyframe every second, and AAC audio."""
    path = tmp_path_factory.mktemp('seek') / 'film.mkv'
    subprocess.run([mpv(), '--no-config', '--really-quiet',
                    'av://lavfi:testsrc2=size=1920x1080:rate=24:duration=30',
                    '--audio-file=av://lavfi:sine=frequency=440:duration=30',
                    f'--o={path}', '--ovc=libx264', '--ovcopts=preset=ultrafast,crf=28,g=24',
                    '--oac=aac', '--of=matroska'],
                   check=True, capture_output=True, stdin=subprocess.DEVNULL, timeout=120,
                   creationflags=subprocess.CREATE_NO_WINDOW)
    return path


def wait(app, condition, seconds):
    end = time.perf_counter() + seconds
    while not condition() and time.perf_counter() < end:
        app.processEvents()
        time.sleep(0.002)
    return condition()


class Heartbeat:
    """Ticks of a 5 ms timer on the GUI thread: a gap is a stall the keys feel."""

    def __init__(self):
        self.ticks = []
        self.timer = QTimer()
        self.timer.setTimerType(Qt.TimerType.PreciseTimer)
        self.timer.setInterval(5)
        self.timer.timeout.connect(lambda: self.ticks.append(time.perf_counter()))

    def start(self):
        self.ticks = [time.perf_counter()]
        self.timer.start()

    def stop(self):
        self.timer.stop()
        return max((b - a for a, b in zip(self.ticks, self.ticks[1:])), default=0.0)


MAX = pytest.param(DOUBLER_MAX, 'vulkan', id='max-vulkan', marks=pytest.mark.skipif(
    not doubler.shipped('max'), reason='Double Max weights (a60.json) are not in this build'))


@pytest.mark.parametrize('scaler, api', [(DOUBLER, 'd3d11'), (DOUBLER, 'vulkan'), MAX])
def test_arrow_seeks_stay_responsive_with_the_doubler(film, tmp_path, monkeypatch, scaler, api):
    """1080p in a 4K-sized window, the doubler running: each 5 s seek shows its first frame
    within 1 s, the GUI thread never stalls over 250 ms, no seek changes a shader, and mpv
    gets no vo-passes read while the seeks go on. Double Max (Vulkan matrix cores only) too:
    its shader is about four times Double Movie's, generated on the worker."""
    monkeypatch.setenv('LUXACRIS_GPU_API', api)
    monkeypatch.setattr(PlayerWindow, 'SHADER_WORKER', True)     # the real worker path
    app = QApplication.instance() or QApplication([])
    settings = QSettings(str(tmp_path / 'local.ini'), QSettings.Format.IniFormat)
    settings.setValue('artifacts', False)       # no RCA compile in the background
    settings.setValue('rescalePolicy', json.dumps({'double': scaler}))   # Rescale's Double model
    window = LocalPlayerWindow(str(film), settings=settings, library=Library(tmp_path / 'library.json'))
    backend = window.backend
    errors, restarts, sent = [], [], []
    backend.error.connect(errors.append)
    backend.event.connect(lambda m: restarts.append(time.perf_counter()) if m.get('event') == 'playback-restart' else None)
    command = backend.command

    def record(*args):
        sent.append(args)
        return command(*args)
    backend.command = record
    beat = Heartbeat()
    window.resize(3840, 2160)                    # off-screen; Windows may clamp it, still >= 1.2x
    window.show()
    try:
        assert wait(app, lambda: (window.loaded and restarts) or errors, 30), backend.last_log[-800:]
        assert not errors, errors
        # The doubler runs (a first use on this GPU warms it in the background first).
        assert wait(app, lambda: 'double' in window.active_shaders, shader_warmup.TIMEOUT), window.doubler_off
        assert window.doubler_mma == (api == 'vulkan'), (window.gpu_context, window.doubler_mma_failed)
        assert window.doubler_model == ('max' if scaler == DOUBLER_MAX else 'clean')
        wait(app, lambda: False, 2.0)            # past the picture setup and the first cost probe
        seen = len(restarts)
        window.key_action(K.Key_Right, M.NoModifier)()
        assert wait(app, lambda: len(restarts) > seen or errors, 60), backend.last_log[-800:]
        wait(app, lambda: False, 0.4)
        sent.clear()
        latencies = []
        beat.start()
        for key in SEEKS:
            seen = len(restarts)
            pressed = time.perf_counter()
            window.key_action(key, M.NoModifier)()
            assert wait(app, lambda: len(restarts) > seen or errors, 5), backend.last_log[-800:]
            latencies.append(restarts[seen] - pressed)
            wait(app, lambda: False, 0.4)
        stall = beat.stop()
        print(f'{api}: longest GUI stall {stall * 1000:.0f} ms, seek latencies '
              f'{min(latencies) * 1000:.0f}-{max(latencies) * 1000:.0f} ms')
        assert not errors, errors
        assert 'double' in window.active_shaders, window.doubler_off
        assert sum(1 for args in sent if args[:1] == ('seek',)) == len(SEEKS)
        assert max(latencies) < 1.0, latencies
        assert stall < 0.25, f'GUI thread stalled {stall * 1000:.0f} ms'
        assert not [a for a in sent if a[:2] == ('set_property', 'glsl-shaders')], 'a seek changed the shaders'
        assert not [a for a in sent if a == ('get_property', 'vo-passes')], 'vo-passes read during the seeks'
    finally:
        window.close()
        app.processEvents()
    assert backend.process.state().name == 'NotRunning'
