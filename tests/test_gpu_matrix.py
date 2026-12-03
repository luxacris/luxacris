# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Opt-in real driver tests. These validate this GPU, never emulate other vendors."""
import os
from pathlib import Path

import pytest
from PySide6.QtCore import QSettings

from conftest import effects, styled_app
from luxacris.app import PlayerWindow
from test_player import make_clip, wait_until

pytestmark = pytest.mark.skipif(os.environ.get('LUXACRIS_GPU_MATRIX') != '1', reason='Opt-in driver matrix')


@pytest.mark.parametrize('api', ['d3d11', 'vulkan', 'opengl'])
def test_real_gpu_api_and_shader(api, monkeypatch, tmp_path):
    monkeypatch.setenv('LUXACRIS_GPU_API', api)
    monkeypatch.setenv('LUXACRIS_HWDEC', 'no')
    app = styled_app(fusion=False)
    clip = tmp_path / 'gradient.y4m'
    make_clip(clip)
    settings = QSettings(str(tmp_path / 'gpu.ini'), QSettings.Format.IniFormat)
    window = PlayerWindow(str(clip), settings=settings)
    errors, responses = [], {}
    window.backend.error.connect(errors.append)
    window.backend.event.connect(lambda m: responses.update({m['request_id']: m}) if 'request_id' in m else None)
    window.show()
    def query(prop):
        request = window.backend.command('get_property', prop)
        wait_until(app, lambda: request in responses)
        return responses[request].get('data')
    try:
        wait_until(app, lambda: window.loaded or bool(errors), 20)
        assert window.loaded, errors or window.backend.last_log
        wait_until(app, lambda: window.position > .5)
        window.backend.set('pause', True)
        assert query('current-vo') == 'gpu-next'
        assert query('hwdec-current') == 'no'
        # Auto sharpening leaves local files alone (since Sharpen): pick a strength.
        # The sharpener hooks OUTPUT, so it follows Rescale's plugins (the downscaler last).
        window.set_picture({'debander': 'mpv built-in', 'sharpen': True, 'sharpener': 'Medium'})
        assert query('deband') is True
        shaders = effects(query('glsl-shaders'))
        assert 'downscale' in shaders[-2] and 'sharpen-medium-' in shaders[-1], shaders
        assert query('scale') == 'ewa_lanczossharp' and query('cscale') == 'spline36'
        window.set_picture({'rescale': False})
        assert query('scale') == query('cscale') == 'bilinear'
        assert [s for s in effects(query('glsl-shaders')) if 'sharpen-medium-' not in s] == []
        path = tmp_path / f'gpu-{api}.png'                  # the test's own folder, never the checkout
        path.parent.mkdir(exist_ok=True)
        request = window.backend.command('screenshot-to-file', str(path.resolve()), 'window')
        wait_until(app, lambda: request in responses)
        assert responses[request]['error'] == 'success'
        assert path.stat().st_size > 100
        assert not errors, errors
        # Off-screen (docs/dev/testing.md) Direct3D 11 finds no output for its swap chain and warns so.
        log = [line for line in window.backend.last_log.lower().splitlines()
               if "swap chain's output information" not in line]
        assert not any('failed' in line for line in log), window.backend.last_log
        print(f'{api}: gpu-next, CPU decode, debanding, sharpening and 3 scalers passed')
    finally:
        window.close()
        app.processEvents()
