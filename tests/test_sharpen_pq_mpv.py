# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Sharpen's HDR amount in the real local player (LUXACRIS_INTEGRATION=1): a PQ HEVC file shown on an HDR10
output makes the player itself choose the HDR amount (PlayerWindow._sharpen_setting reads mpv's own
video-params and video-target-params), its pass runs, and the status says it. Switching the output to SDR
mid-play loads today's SDR shader and back to HDR10 the HDR amount again; Compare loads no shader at all.

Both APIs: off-screen the window renders with Direct3D 11 (conftest.hdr_swapchain: Vulkan gives an
off-screen window no HDR swapchain); on the hidden desktop (tests/test_hdr_hidden_desktop.py) the same test
runs on Vulkan, the default, on the real monitor. The clip is generated here (HEVC Main 10 tagged SMPTE
ST 2084 / BT.2020), never a film. Windows stay off-screen and never take focus (conftest); mpv runs with
--ao=null. (Wiring, status and settings without mpv: tests/test_sharpen.py.)"""
import os
import subprocess
import time

import pytest

from conftest import FOREGROUND, styled_app
from luxacris import picture_status
from luxacris.config import executable
from test_display_output_mpv import make_clip
from test_local_integration import Player

pytestmark = [pytest.mark.integration, pytest.mark.skipif(os.name != 'nt', reason='Requires Windows GPU desktop and mpv')]

HDR, SDR = 'luxacris sharpen (medium hdr)', 'luxacris sharpen (medium)'


@pytest.fixture(scope='module')
def pq(tmp_path_factory):
    """Twelve seconds of 10-bit HEVC tagged PQ (SMPTE ST 2084) in BT.2020, limited range, encoded by mpv
    without a window (long enough that the file never ends before the test loops it). Skips when libx265
    is unavailable."""
    folder = tmp_path_factory.mktemp('pq')
    source = folder / 'ramp.y4m'
    make_clip(source, seconds=12)
    path = folder / 'pq.mkv'
    x265 = 'colorprim=bt2020:transfer=smpte2084:colormatrix=bt2020nc:range=limited:log-level=error'
    result = subprocess.run([executable('mpv'), '--no-config', '--really-quiet', str(source),
                             '--vf=format=fmt=yuv420p10:colormatrix=bt.2020-ncl:colorlevels=limited:'
                             'primaries=bt.2020:gamma=pq',
                             '--ovc=libx265', f'--ovcopts=preset=ultrafast,x265-params=%{len(x265)}%{x265}',
                             f'--o={path}'],
                            capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW, timeout=120)
    source.unlink()
    if result.returncode or not path.is_file() or not path.stat().st_size:
        pytest.skip(f'libx265 could not encode the PQ clip: {result.stderr[-300:]!r}')
    return path


def sharpen_shaders(player):
    return [os.path.basename(s) for s in (player.query('glsl-shaders') or []) if 'sharpen-' in s]


def running(player, name, timeout=20):
    """Wait until a fresh frame's passes include `name` (the clip loops); the passes seen."""
    deadline, seen = time.monotonic() + timeout, []
    while time.monotonic() < deadline:
        player.app.processEvents()
        seen = [p.get('desc', '') for p in (player.query('vo-passes') or {}).get('fresh', [])]
        if name in seen:
            return seen
        time.sleep(0.2)
    raise AssertionError(f'{name}: not in {seen}')


def test_the_player_chooses_the_hdr_amount_for_a_pq_file_on_an_hdr10_output(hdr_swapchain, pq, tmp_path):
    app = styled_app()
    player = Player(app, tmp_path, pq)
    window = player.window
    try:
        player.loaded()
        window.backend.set('loop-file', 'inf')
        assert player.query('current-gpu-context') == ('winvk' if FOREGROUND else 'd3d11')
        player.wait(lambda: (window.video_params or {}).get('gamma') == 'pq', 20)
        window.set_picture({'sharpen': True, 'sharpener': 'Medium'})
        window.set_display_setup(mode='hdr10', tone_mapper='player')

        def hdr_amount():
            shaders = sharpen_shaders(player)
            return (window.sharpen_trc == 'pq' and window.sharpen_hdr and len(shaders) == 1
                    and '-medium-pq-hdr-' in shaders[0])
        player.wait(hdr_amount, 30)
        assert (player.query('video-target-params') or {}).get('gamma') == 'pq'
        seen = running(player, HDR)
        assert SDR not in seen, seen
        assert window.sharpen_status.startswith(f'Medium · {picture_status.SHARPEN_HDR} · '), window.sharpen_status
        assert window.sharpen_status.endswith('PQ output'), window.sharpen_status
        assert picture_status.SHARPEN_HDR in window.picture_stages()['sharpen'].value

        # The output switched to SDR mid-play: today's SDR shader, and nothing says HDR amount.
        window.set_display_setup(mode='sdr', tone_mapper='player')
        player.wait(lambda: window.sharpen_trc == 'sdr' and any('-medium-sdr-' in s for s in sharpen_shaders(player)), 30)
        assert not window.sharpen_hdr and len(sharpen_shaders(player)) == 1, sharpen_shaders(player)
        assert picture_status.SHARPEN_HDR not in window.sharpen_status, window.sharpen_status
        assert picture_status.SHARPEN_HDR not in window.picture_stages()['sharpen'].value
        running(player, SDR)

        # Back to HDR10: the HDR amount again.
        window.set_display_setup(mode='hdr10', tone_mapper='player')
        player.wait(hdr_amount, 30)
        running(player, HDR)

        # Compare (B): no sharpener at all; released, the HDR amount comes back.
        window.compare.click()
        player.wait(lambda: sharpen_shaders(player) == [], 20)
        assert not window.sharpen_hdr
        window.compare.click()
        player.wait(hdr_amount, 30)
        running(player, HDR)
        assert not player.errors, player.errors
    finally:
        player.close()
