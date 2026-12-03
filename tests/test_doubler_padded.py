# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""The doubler on Vulkan Video's padded H.264 planes (real mpv, vo=gpu-next, Vulkan). Run with
LUXACRIS_INTEGRATION=1 on Windows.

hwdec=vulkan hands LUMA over at the coded size: an H.264 1080p frame arrives as 1920x1088
(luxacris/hook_gate.py). The doubler must still run there and double only the picture: the
window shows exactly what software decoding shows. Before the fix its exact-size //!WHEN
skipped every padded frame silently.

mpv renders into an off-screen, non-activating Qt widget; the foreground window is sampled
throughout (0 changes caused by the test).
"""
import os
from pathlib import Path
import subprocess
import sys
import time

import pytest
from PySide6.QtGui import QImage

from mpv_log import log_through
from conftest import background_window
from luxacris import doubler
from luxacris.doubler import shader as dshader
from test_display_output_mpv import Foreground

pytestmark = [pytest.mark.integration,
              pytest.mark.skipif(not doubler.shipped('clean'), reason='Double Movie weights are not in this build')]


def mpv_exe():
    return os.environ.get('LUXACRIS_MPV') or str(Path(__file__).parents[1] / '.tools' / 'mpv-patched' / 'mpv.exe')


@pytest.fixture(scope='module')
def film(tmp_path_factory):
    """Two seconds of 1080p24 H.264 (coded as 1920x1088 macroblocks)."""
    path = tmp_path_factory.mktemp('padded') / 'h264-1080.mkv'
    subprocess.run([mpv_exe(), '--no-config', '--really-quiet',
                    'av://lavfi:testsrc2=size=1920x1080:rate=24:duration=2',
                    f'--o={path}', '--ovc=libx264', '--ovcopts=preset=fast,crf=18', '--of=matroska'],
                   check=True, capture_output=True, stdin=subprocess.DEVNULL, timeout=120,
                   creationflags=subprocess.CREATE_NO_WINDOW)
    return path


def doubled(film, shader, hwdec, shot):
    """(decoder line of the log, fresh pass descriptions) of a paused frame at 3840x2160, and
    the window's screenshot in `shot`."""
    from PySide6.QtWidgets import QApplication, QWidget
    from luxacris.backend import MpvBackend
    app = QApplication.instance() or QApplication([])
    foreground = Foreground()
    foreground.sample()
    widget = QWidget()
    ratio = widget.devicePixelRatio()
    widget.resize(round(3840 / ratio), round(2160 / ratio))
    background_window(widget)
    widget.show()
    backend = MpvBackend()
    responses, errors = {}, []
    backend.event.connect(lambda m: responses.update({m['request_id']: m}) if 'request_id' in m else None)
    backend.error.connect(errors.append)

    def wait(condition, timeout=120):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            app.processEvents()
            foreground.sample()
            if condition():
                return True
            time.sleep(0.02)
        raise AssertionError('Timed out waiting for mpv')

    def query(prop):
        request = backend.command('get_property', prop)
        wait(lambda: request in responses)
        return responses.pop(request).get('data')

    log = shot.with_suffix('.log')
    try:
        backend.start(int(widget.winId()), web=False,
                      extra=['--ao=null', '--pause', '--gpu-api=vulkan', f'--hwdec={hwdec}', f'--log-file={log}',
                             '--scale=bilinear', '--cscale=bilinear', f'--glsl-shaders={shader}'])
        wait(lambda: backend.connected or errors)
        assert not errors, errors
        backend.command('loadfile', str(film))
        wait(lambda: query('video-params'))
        passes = []

        def ran():                      # first use compiles the shader
            nonlocal passes
            passes = [p.get('desc', '') for p in (query('vo-passes') or {}).get('fresh', [])]
            return any(p.startswith('DBL ') for p in passes) or time.monotonic() > deadline
        deadline = time.monotonic() + 60
        wait(ran, 90)
        request = backend.command('screenshot-to-file', str(shot), 'window')
        wait(lambda: request in responses)
        backend.command('print-text', 'PADDED frame captured')
        text = log_through(log, 'PADDED frame captured', wait)
        decoder = [ln for ln in text.splitlines() if 'decoding' in ln and 'Using' in ln]
        assert decoder, f'{log}: missing decoder selection before the screenshot'
        return decoder[-1:], passes
    finally:
        pid = backend.process.processId()
        backend.close()
        widget.close()
        app.processEvents()
        failure = sys.exc_info()[1]
        try:
            foreground.check(pid)
        except AssertionError as taken:
            if failure is None:
                raise
            failure.add_note(str(taken))     # the failure above stays the one reported


def test_padded_h264_planes_are_doubled_like_software_decoded_ones(film, tmp_path):
    """The shipped model on the matrix cores, H.264 1080p to a 3840x2160 window: under
    hwdec=vulkan the doubler runs and the window is identical to software decoding (only the
    1920x1080 picture is doubled; the padding never reaches the picture)."""
    shader = tmp_path / 'double-a-1080-mma.glsl'
    shader.write_text(dshader.generate_net(dshader.load_weights(doubler.MODELS['clean']), 1920, 1080, 8, mma=True),
                      encoding='utf-8', newline='\n')
    soft_dec, soft = doubled(film, shader, 'no', tmp_path / 'soft.png')
    hard_dec, hard = doubled(film, shader, 'vulkan', tmp_path / 'vulkan.png')
    assert 'software' in ' '.join(soft_dec), soft_dec
    if 'vulkan' not in ' '.join(hard_dec):
        pytest.skip(f'no Vulkan Video decoding here: {hard_dec}')
    assert any(p.startswith('DBL ') for p in soft), soft
    assert any(p.startswith('DBL ') for p in hard), hard
    a, b = QImage(str(tmp_path / 'soft.png')), QImage(str(tmp_path / 'vulkan.png'))
    # Windows may clamp the off-screen window to the desktop height; it still enlarges >= 1.2x
    assert (a.width(), a.height()) == (b.width(), b.height()) and a.height() >= 1.2 * 1080
    assert a == b, 'the doubled picture differs between software and Vulkan Video decoding'
