# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Double Stream (model B, opt-in only) in real mpv, Vulkan (matrix cores) and Direct3D 11: chosen in the
Rescale pipeline, it doubles a compressed H.264 file at the strength of the preset Restore's Auto picks;
its passes run, Restore's luma net steps aside where it doubles (its chroma net and guide still run),
and the rows say so. Not chosen, Auto doubles the same file with Double Movie, and Restore restores
luma itself (docs/plugins/double.md). Chroma, the default, runs its variant for Double
beside each model, Double Max included. Run with LUXACRIS_INTEGRATION=1; windows stay off-screen and never take
focus (conftest; check with fgwatch), mpv renders off-screen and is muted.
"""
import json
import os
from pathlib import Path
import subprocess
import time

import pytest
from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication

from luxacris import chroma, doubler, shader_warmup
from luxacris.app import PlayerWindow
from luxacris.config import DOUBLER_MAX, DOUBLER_STREAM
from luxacris.local_app import LocalPlayerWindow
from luxacris.local_library import Library

pytestmark = [pytest.mark.integration, pytest.mark.serial,     # warm-ups compile beside the picture
              pytest.mark.skipif(not doubler.shipped('streamed'), reason='Double Stream weights (b.json) are not in this build')]


def mpv():
    return os.environ.get('LUXACRIS_MPV') or str(Path(__file__).parents[1] / '.tools' / 'mpv-patched' / 'mpv.exe')


@pytest.fixture(scope='module')
def film(tmp_path_factory):
    """20 s of 1080p24 H.264 at 1.5 Mb/s (a starved stream: Restore's Auto restores it, deciding on the
    file's own average rate). The rate is capped in every second too, so the stream is starved from its
    first key-frame interval on."""
    path = tmp_path_factory.mktemp('stream') / 'stream.mkv'
    subprocess.run([mpv(), '--no-config', '--really-quiet', 'av://lavfi:testsrc2=size=1920x1080:rate=24:duration=20',
                    f'--o={path}', '--ovc=libx264', '--of=matroska',
                    '--ovcopts=preset=ultrafast,b=1500k,maxrate=1500k,bufsize=1500k,g=24'],
                   check=True, capture_output=True, stdin=subprocess.DEVNULL, timeout=120,
                   creationflags=subprocess.CREATE_NO_WINDOW)
    return path


def wait(app, condition, seconds):
    end = time.monotonic() + seconds
    while not condition() and time.monotonic() < end:
        app.processEvents()
        time.sleep(0.01)
    return condition()


@pytest.mark.parametrize('chosen', [True, False], ids=['double-stream', 'auto'])
@pytest.mark.parametrize('api', ['vulkan', 'd3d11'])
def test_double_stream_chosen_doubles_a_compressed_file_and_auto_does_not_take_it(film, tmp_path, monkeypatch,
                                                                                    api, chosen):
    monkeypatch.setenv('LUXACRIS_GPU_API', api)
    monkeypatch.setattr(PlayerWindow, 'SHADER_WORKER', True)
    app = QApplication.instance() or QApplication([])
    settings = QSettings(str(tmp_path / 'local.ini'), QSettings.Format.IniFormat)
    settings.setValue('deband', False)              # nothing else compiling beside Restore and Double
    if chosen:
        settings.setValue('rescalePolicy', json.dumps({'double': DOUBLER_STREAM}))
    window = LocalPlayerWindow(str(film), settings=settings, library=Library(tmp_path / 'library.json'))
    backend = window.backend
    errors, responses = [], {}
    backend.error.connect(errors.append)
    backend.event.connect(lambda m: responses.update({m['request_id']: m}) if 'request_id' in m else None)
    window.resize(3840, 2160)                       # off-screen; about 2x the 1080p source
    window.show()

    def passes():
        r = backend.command('get_property', 'vo-passes')
        wait(app, lambda: r in responses, 5)
        fresh = (responses.get(r, {}).get('data') or {}).get('fresh', [])
        return {p['desc'] for p in fresh}

    try:
        assert wait(app, lambda: window.loaded or errors, 30), backend.last_log[-800:]
        backend.set('loop-file', 'inf')
        assert wait(app, lambda: window.rca_choice.preset, 30), window.rca_choice
        preset = window.rca_choice.preset
        # Restore and Double Stream compile in the background first on an empty cache (FXC on D3D11)
        assert wait(app, lambda: 'double' in window.active_shaders and 'rca' in window.active_shaders,
                    3 * shader_warmup.TIMEOUT), (window.doubler_off, window.artifact_status)
        assert not errors, errors
        model = 'streamed' if chosen else 'clean'
        assert window.doubler_model == model and window.doubler_mma == (api == 'vulkan')
        if chosen:
            assert window._doubler_choice().sigma == doubler.SIGMA[preset]['sdr']
        assert wait(app, lambda: any(d.startswith('DBL') for d in passes()), 20)
        assert wait(app, lambda: any(d.startswith('RCA C') for d in passes()), 20)
        seen = set()
        for _ in range(5):                          # a few frames' passes
            seen |= passes()
            wait(app, lambda: False, 0.2)
        luma = {d for d in seen if d.startswith('RCA Y') and 'guide' not in d}
        # Restore's luma net stepped aside where Double Stream restores luma; with Double Movie it runs
        assert bool(luma) != chosen, luma
        assert any(d.startswith('RCA Y guide') for d in seen), seen
        # Chroma, the default, writes the chroma at the doubled size beside either model
        assert 'chroma' in window.active_shaders and set(chroma.passes(True)) <= seen, seen
        line = next(line for line in window.processing_lines() if line.startswith('Upscaling: 1920×1080 → '))
        name = 'Double Stream 2× · restores luma' if chosen else 'Double Movie 2×'
        assert name in line and ('matrix cores' in line) == (api == 'vulkan'), line
        assert window.artifact_status.endswith('luma restored while doubling') == chosen, window.artifact_status
        assert window.picture_values()['rescale'].startswith('On · Double'), window.picture_values()['rescale']
    finally:
        window.close()
        app.processEvents()


@pytest.mark.skipif(not doubler.shipped('max'), reason='Double Max weights (a60.json) are not in this build')
def test_chroma_runs_its_variant_for_double_beside_double_max(film, tmp_path, monkeypatch):
    """Double Max (Vulkan matrix cores only) with Chroma, the default: both run at 2x, Chroma's
    variant for Double writing the chroma at the doubled size, and nothing fails."""
    monkeypatch.setenv('LUXACRIS_GPU_API', 'vulkan')
    monkeypatch.setattr(PlayerWindow, 'SHADER_WORKER', True)
    app = QApplication.instance() or QApplication([])
    settings = QSettings(str(tmp_path / 'local.ini'), QSettings.Format.IniFormat)
    for key in ('deband', 'artifacts'):
        settings.setValue(key, False)               # nothing else compiling beside Double Max and Chroma
    settings.setValue('rescalePolicy', json.dumps({'double': DOUBLER_MAX}))
    window = LocalPlayerWindow(str(film), settings=settings, library=Library(tmp_path / 'library.json'))
    backend = window.backend
    errors, responses = [], {}
    backend.error.connect(errors.append)
    backend.event.connect(lambda m: responses.update({m['request_id']: m}) if 'request_id' in m else None)
    window.resize(3840, 2160)                       # off-screen; about 2x the 1080p source
    window.show()

    def passes():
        r = backend.command('get_property', 'vo-passes')
        wait(app, lambda: r in responses, 5)
        fresh = (responses.get(r, {}).get('data') or {}).get('fresh', [])
        return {p['desc'] for p in fresh}

    try:
        assert wait(app, lambda: window.loaded or errors, 30), backend.last_log[-800:]
        backend.set('loop-file', 'inf')
        ready = wait(app, lambda: {'double', 'chroma'} <= window.active_shaders
                     or 'needs matrix cores' in window.doubler_off, 3 * shader_warmup.TIMEOUT)
        if 'needs matrix cores' in window.doubler_off:
            pytest.skip(f'Double Max does not run here: {window.doubler_off}')
        assert ready, (window.doubler_off, window.chroma_off)
        assert window.doubler_model == 'max' and window.chroma_off == '' and not errors, errors
        seen = set()
        assert wait(app, lambda: any(d.startswith('DBL') for d in passes()), 20)
        for _ in range(5):
            seen |= passes()
            wait(app, lambda: False, 0.2)
        assert set(chroma.passes(True)) <= seen, seen
        assert 'Chroma upscaling: 4:2:0 → 4:4:4 · Chroma' in window.processing_lines(), window.processing_lines()
        assert not window.chroma_failed and not window.doubler_failed and not errors, errors
    finally:
        window.close()
        app.processEvents()
