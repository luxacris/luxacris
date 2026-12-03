# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Double turned on from the real settings menu, on a hidden Win32 desktop.

A real, activated player window there gets a real popup (mouse capture) and a real
mpv. The click on the Rescale row of the Post-processing page turns Rescale on, and
with a picture enlarged more than 1.6x, the doubler. Upscale enlarges while the
doubler's programs compile in the warm-up beneath the picture. The doubler then runs in mpv, and the I overlay says so. Opt-in
(LUXACRIS_HIDDEN_DESKTOP_TESTS=1, Windows): nothing of it reaches the user's desktop.
"""
import os
import sys
import time
from pathlib import Path

import pytest
from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication, QPushButton

from conftest import FOREGROUND
from test_gear_toggle import HIDDEN_DESKTOP, ON_HIDDEN_DESKTOP, pump, qapp, real_click


@pytest.mark.skipif(not HIDDEN_DESKTOP or os.name != 'nt', reason='Opt-in: LUXACRIS_HIDDEN_DESKTOP_TESTS=1 (Windows)')
def test_doubler_from_the_menu_on_hidden_desktop():
    sys.path.insert(0, str(Path(__file__).parent))
    from hidden_desktop import run
    root = Path(__file__).resolve().parents[1]
    env = dict(os.environ, LUXACRIS_FOREGROUND_TESTS='1', LUXACRIS_ON_HIDDEN_DESKTOP='1', PYTHONIOENCODING='utf-8')
    status, output = run([sys.executable, '-m', 'pytest', '-q', '-p', 'no:cacheprovider', '-rs',
                          f'{Path(__file__).resolve()}::test_doubler_from_the_menu'], env=env, cwd=root, timeout=600)
    assert status == 0, output[-6000:]
    assert ' passed' in output and 'skipped' not in output, output[-3000:]


@pytest.mark.skipif(not ON_HIDDEN_DESKTOP or not FOREGROUND,
                    reason='Runs only on the hidden desktop (test_doubler_from_the_menu_on_hidden_desktop)')
def test_doubler_from_the_menu(tmp_path, monkeypatch):
    from luxacris import doubler, shader_warmup
    from luxacris.app import PlayerWindow
    from luxacris.config import executable
    import luxacris.backend
    from test_rca_player import make_clip
    if not executable('mpv'):
        pytest.skip('mpv is not installed (run setup.ps1)')
    if not doubler.shipped('clean'):
        pytest.skip('Double Movie weights are not in this build')
    qapp()
    monkeypatch.setattr(luxacris.backend, 'GPU_SHADER_CACHE', tmp_path / 'gpu')     # a first use: it must warm
    monkeypatch.setattr(shader_warmup, 'PREWARM', ())
    monkeypatch.setattr(shader_warmup, 'doubler_prewarm', lambda *_: ())
    clip = tmp_path / 'blocks.y4m'
    make_clip(clip, 640, 360, 8, frames=48)
    settings = QSettings(str(tmp_path / 'p.ini'), QSettings.Format.IniFormat)
    settings.setValue('rescale', False)         # turned on from the menu below
    window = PlayerWindow(str(clip), settings=settings)
    responses = {}
    window.backend.event.connect(lambda m: responses.update({m['request_id']: m}) if 'request_id' in m else None)

    def wait(condition, seconds):
        end = time.monotonic() + seconds
        while not condition() and time.monotonic() < end:
            pump(20)
        return condition()

    def dbl_passes():
        r = window.backend.command('get_property', 'vo-passes')
        wait(lambda: r in responses, 5)
        fresh = (responses.get(r, {}).get('data') or {}).get('fresh', [])
        return [p['desc'] for p in fresh if p['desc'].startswith('DBL ')]

    try:
        window.move(60, 60)
        window.resize(1500, 950)
        window.show()
        window.activateWindow()
        window.enable_rca_warmup(delay_ms=0)
        assert wait(lambda: window.backend.connected and window.loaded, 30)
        window.backend.set('loop-file', 'inf')
        assert wait(lambda: window.scale_state is not None and window.scale_state.doubles, 10), window.scale_state
        # the first frame decoded: until then video-params holds only the size and Double waits for it
        assert wait(lambda: window.doubler_format.supported, 10), window.doubler_format
        menu = window.settings_menu
        pump(400)
        real_click(window.gear)
        assert menu.isVisible() and QApplication.activePopupWidget() is menu
        menu.options('post')
        pump(200)
        row = next(b for b in menu.body.findChildren(QPushButton) if b.property('title') == 'Rescale')
        real_click(row)
        assert window.rescale.isChecked()
        # first use on this GPU: Upscale while the warm-up compiles beneath the picture
        assert window.doubler_off.startswith('being prepared'), (window.doubler_off, window.video_params)
        assert window.rca_warmup.busy and not dbl_passes()
        assert wait(lambda: 'double' in window.active_shaders, shader_warmup.TIMEOUT), window.doubler_off
        assert wait(lambda: len(dbl_passes()) >= 5, 20)
        assert window.picture_values()['rescale'].startswith('On · Double'), window.picture_values()['rescale']
        assert any('Double Movie 2×' in line for line in window.processing_lines())
    finally:
        window.close()
        pump(300)
