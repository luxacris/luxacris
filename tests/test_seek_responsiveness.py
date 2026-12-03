# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Seeking with the arrow keys stays responsive (real mpv, vo=gpu-next).
Run with LUXACRIS_INTEGRATION=1 on Windows.

Windows stay off-screen and never take focus (conftest); mpv renders off-screen
and is muted. The clips are generated with the player's own mpv (encoding mode
opens no window).
"""
import os
from pathlib import Path
import subprocess
import time

import pytest
from PySide6.QtCore import QSettings, Qt, QTimer
from PySide6.QtWidgets import QApplication, QWidget

from luxacris import rca, shader_warmup
from luxacris.local_app import LocalPlayerWindow
from luxacris.local_library import Library

pytestmark = [pytest.mark.integration, pytest.mark.serial]      # seek latency and GUI stalls are timed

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


def test_arrow_key_seeks_show_the_new_place_at_once(film, tmp_path):
    """Left/Right seek 5 s: each shows its first frame quickly, the GUI thread
    never stalls, and a seek changes no shader (no recompiles)."""
    app = QApplication.instance() or QApplication([])
    settings = QSettings(str(tmp_path / 'local.ini'), QSettings.Format.IniFormat)
    settings.setValue('artifacts', False)       # no RCA compile in the background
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
    window.show()
    try:
        assert wait(app, lambda: (window.loaded and restarts) or errors, 30), backend.last_log[-800:]
        assert not errors, errors
        wait(app, lambda: False, 2.0)           # past the first frame and the picture setup
        # One seek first, waited for at length: a shader the picture setup chose
        # may still compile on a cold cache, and the restart waits for it. The
        # measured seeks then find everything compiled.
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
        assert not errors, errors
        assert sum(1 for args in sent if args[:1] == ('seek',)) == len(SEEKS)
        assert max(latencies) < 1.0, latencies
        assert stall < 0.25, f'GUI thread stalled {stall * 1000:.0f} ms'
        assert not [a for a in sent if a[:2] == ('set_property', 'glsl-shaders')], 'a seek changed the shaders'
    finally:
        window.close()
        app.processEvents()
    assert backend.process.state().name == 'NotRunning'


def test_a_warm_up_job_ends_without_blocking_the_player(tmp_path, monkeypatch):
    """The real warm-up in a private shader cache: when its job is done, its
    mpv quits in the background. close() waited on the GUI thread for the
    renderer's teardown (0.1-0.2 s per job), which an arrow-key seek pressed
    then felt as a freeze. Its window and clip go once it has exited. The
    class's 50 MB clip is written beside the GUI thread too: the whole job
    never stalls the player."""
    from conftest import background_window
    app = QApplication.instance() or QApplication([])
    import luxacris.backend
    monkeypatch.setattr(luxacris.backend, 'GPU_SHADER_CACHE', tmp_path / 'gpu')
    monkeypatch.setattr(shader_warmup, 'PREWARM', ())
    host = QWidget()
    background_window(host)
    host.resize(320, 180)
    host.show()
    warm = shader_warmup.RcaWarmup(host, cache=tmp_path / 'gpu', shaders=tmp_path / 'shaders')
    results, spent = [], []
    warm.done.connect(lambda job, ok: results.append((job, ok)))
    finish = warm._finish

    def timed(ok):
        start = time.perf_counter()
        finish(ok)
        spent.append(time.perf_counter() - start)
    monkeypatch.setattr(warm, '_finish', timed)
    job = (rca.VideoFormat(3840, 2160, 10), (('fmt', 'p010'),) + shader_warmup.SDR)
    # The shader's first text is generated before the heartbeat: a job the player waits for is named
    # on the GUI thread when it is requested (shader_warmup's design), which is not the job's end or
    # its clip that this test times. Inside the window it was the longest gap (a stack sampler):
    # 35 ms alone, up to 160 ms with 32 busy processes. Likewise the module the backend
    # imports at its first connect (47 ms alone, 126 ms of a gap there): the player's own mpv
    # connected long before a warm-up starts.
    warm.stem(job[0])
    import luxacris.mpv_updates  # noqa: F401
    beat = Heartbeat()
    try:
        beat.start()
        warm.request(job)
        assert wait(app, lambda: warm.backend is not None, 30), 'the clip was not written'
        backend, clip, exited = warm.backend, warm.clip, []
        assert clip.is_file()
        backend.released.connect(lambda: exited.append(backend.process.state().name))
        log = []
        backend.diagnostic.connect(log.append)
        assert wait(app, lambda: results, shader_warmup.TIMEOUT), 'warm-up did not finish'
        assert results == [(job, True)], log[-20:]
        assert spent[0] < 0.08, f'ending the job blocked the GUI thread {spent[0] * 1000:.0f} ms'
        assert wait(app, lambda: not warm.retiring, 5), 'the warm-up mpv did not quit'
        assert exited == ['NotRunning'] and not clip.exists()
        stall = beat.stop()
        assert stall < 0.15, f'GUI thread stalled {stall * 1000:.0f} ms during the warm-up'
    finally:
        warm.stop()
        host.close()
        app.processEvents()
