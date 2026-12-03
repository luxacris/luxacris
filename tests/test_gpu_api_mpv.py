# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""The default GPU API in the real player (native mpv). Run with LUXACRIS_INTEGRATION=1 on Windows.

Vulkan by default; with the Vulkan drivers hidden from the loader
(VK_LOADER_DRIVERS_DISABLE, as on a PC without a Vulkan driver) mpv renders
with Direct3D 11 and the player says so. The window is shown off-screen
without activation (conftest), so the desktop is not disturbed.
"""
import os
import subprocess
from pathlib import Path
import time

import pytest
from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication

from luxacris import gpu_api
from luxacris.app import PlayerWindow
from test_player import make_clip
from test_rca_player import encode_h264

pytestmark = [pytest.mark.integration,
              pytest.mark.skipif(os.name != 'nt', reason='Requires a Windows GPU desktop and mpv')]


def test_the_vulkan_probe_creates_its_instance_under_the_lower_case_id():
    """gpu_api's probe makes a real Vulkan instance named luxacris (VULKAN_NAME) and finds the GPU."""
    assert gpu_api.VULKAN_NAME == b'luxacris'
    problem, summary = gpu_api._probe_vulkan()
    assert problem == '' and summary.startswith('Vulkan '), (problem, summary)


# Direct3D 11 with a cold shader cache (a new LUXACRIS_TEST_GPU_CACHE): FXC translates 18-28 programs at 1.4-3.1 s
# each before the first frame, mpv answering nothing meanwhile; 30 s failed 5 of 7 cold runs.
# Warm, the wait returns within seconds.
COLD_D3D11_S = 120


@pytest.mark.parametrize('vulkan,hwdec', [(True, ''), (False, ''), (True, 'd3d11va'), (False, 'd3d11va')],
                         ids=['vulkan', 'no-vulkan-driver', 'd3d11va-under-vulkan', 'd3d11va-on-the-fallback'])
def test_the_default_renders_with_vulkan_or_says_why_not(tmp_path, monkeypatch, vulkan, hwdec):
    """And the decoder: Vulkan Video on Vulkan, d3d11va when Direct3D 11 stands in, and
    LUXACRIS_HWDEC=d3d11va under Vulkan (software decoding in mpv) as d3d11va-copy, said so."""
    monkeypatch.delenv('LUXACRIS_GPU_API', raising=False)
    monkeypatch.delenv('LUXACRIS_HWDEC', raising=False)
    if hwdec:
        monkeypatch.setenv('LUXACRIS_HWDEC', hwdec)
    if not vulkan:
        monkeypatch.setenv('VK_LOADER_DRIVERS_DISABLE', '*')     # inherited by mpv (and by the probe)
    monkeypatch.setattr(gpu_api, '_probed', None)
    app = QApplication.instance() or QApplication([])
    raw, clip = tmp_path / 'gradient.y4m', tmp_path / 'gradient.mkv'
    make_clip(raw)
    encode_h264(raw, clip, 20)
    window = PlayerWindow(str(clip), settings=QSettings(str(tmp_path / 'gpu.ini'), QSettings.Format.IniFormat))
    errors, responses = [], {}
    window.backend.error.connect(errors.append)
    window.backend.event.connect(lambda m: responses.update({m['request_id']: m}) if 'request_id' in m else None)
    window.show()

    def wait(condition, timeout=30 if vulkan else COLD_D3D11_S):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            app.processEvents()
            if condition():
                return
            time.sleep(0.02)
        raise AssertionError(errors or window.backend.last_log)

    def query(prop):
        request = window.backend.command('get_property', prop)
        wait(lambda: request in responses)
        return responses[request].get('data')

    try:
        wait(lambda: window.loaded and window.gpu_context and window.video_params and window.hwdec)
        assert query('current-vo') == 'gpu-next'
        assert query('current-gpu-context') == window.gpu_context
        if vulkan:
            assert window.gpu_context == 'winvk' and window.gpu_fallback == ''
            assert window.renderer_line().startswith('Renderer: Vulkan')
            assert window.stats.text().startswith('Vulkan · 320 × 180')
            if hwdec:
                note = 'LUXACRIS_HWDEC d3d11va needs Direct3D 11: d3d11va-copy instead'
                assert window.hwdec == 'd3d11va-copy'
                assert window.renderer_line() == f'Renderer: Vulkan · decoder d3d11va-copy (copy-back) · {note}'
                assert f'Player: {note}' in window.backend.last_log
            else:
                assert window.renderer_line() == 'Renderer: Vulkan · decoder vulkan (zero-copy)'
        else:
            assert window.gpu_context == 'd3d11'
            assert window.gpu_fallback == 'Vulkan could not start: no Vulkan driver for this GPU'
            assert window.renderer_line().startswith(
                'Renderer: Direct3D 11 · Vulkan could not start: no Vulkan driver for this GPU')
            assert window.stats.text().startswith('Direct3D 11 · Vulkan could not start')
            assert 'Player: rendering with Direct3D 11 · Vulkan could not start' in window.backend.last_log
            # Vulkan Video cannot start either: auto-safe's pick. LUXACRIS_HWDEC=d3d11va, sent as
            # d3d11va-copy for Vulkan, is re-sent as d3d11va for Direct3D 11, with no note.
            wait(lambda: window.hwdec == 'd3d11va')
            assert 'LUXACRIS_HWDEC' not in window.renderer_line() and 'Player: LUXACRIS_HWDEC' not in window.backend.last_log
        assert not errors, errors
    finally:
        window.close()
        app.processEvents()


# 2x2 tiles; YouTube's AV1 has 32 at 4K. One tile decodes correctly on Vulkan Video.
TILED_AV1 = 'cpu-used=8,crf=30,tile-columns=1,tile-rows=1'


def encode(raw, clip, ovc, opts, vf=()):
    mpv = os.environ.get('LUXACRIS_MPV') or str(Path(__file__).parents[1] / '.tools' / 'mpv-patched' / 'mpv.exe')
    subprocess.run([mpv, '--no-config', str(raw), f'--o={clip}', f'--ovc={ovc}', f'--ovcopts={opts}',
                    '--of=matroska', *vf], check=True, capture_output=True, stdin=subprocess.DEVNULL,
                   timeout=120, creationflags=subprocess.CREATE_NO_WINDOW)


@pytest.mark.parametrize('case', ['interlaced-h264', 'hevc-422-10', 'tiled-av1'])
def test_what_vulkan_video_cannot_do_is_done_another_way_and_said(tmp_path, monkeypatch, case):
    """Interlaced H.264: this mpv cannot deinterlace Vulkan Video's frames (no
    bwdif_vulkan), so the player decodes that video with vulkan-copy and mpv
    deinterlaces on the CPU. HEVC 4:2:2 10-bit (no Vulkan Video decoder on the test
    machine's RX 9070 XT): the decoder further down the list runs and the renderer line says why.
    Tiled AV1 (Vulkan Video decodes it wrong, a green picture): the guard
    script keeps Vulkan Video off for AV1 from the first frame, and the line says why."""
    from test_rca_player import make_clip as blocks
    monkeypatch.delenv('LUXACRIS_GPU_API', raising=False)
    monkeypatch.delenv('LUXACRIS_HWDEC', raising=False)
    app = QApplication.instance() or QApplication([])
    raw, clip = tmp_path / 'raw.y4m', tmp_path / f'{case}.mkv'
    blocks(raw, 640, 360, 8, frames=48)
    if case == 'interlaced-h264':
        encode(raw, clip, 'libx264', 'preset=veryfast,flags=+ilme+ildct,x264-params=interlaced=1:tff=1',
               ['--vf=setfield=tff'])
    elif case == 'tiled-av1':
        encode(raw, clip, 'libaom-av1', TILED_AV1)
    else:
        encode(raw, clip, 'libx265', 'preset=ultrafast', ['--vf=format=yuv422p10'])
    window = PlayerWindow(str(clip), settings=QSettings(str(tmp_path / 'gpu.ini'), QSettings.Format.IniFormat))
    errors = []
    window.backend.error.connect(errors.append)
    decoders = []       # every hwdec-current mpv reported
    window.backend.event.connect(lambda m: decoders.append(m.get('data'))
                                 if m.get('name') == 'hwdec-current' and m.get('data') else None)
    window.show()

    def wait(condition, timeout=30):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            app.processEvents()
            if condition():
                return
            time.sleep(0.02)
        state = (f"hwdec={window.hwdec!r} copy={window.deint_copy!r} pending={window._deint_pending} "
                 f"failed={window.deint_failed} active={window.deinterlace_active}")
        raise AssertionError(f"{errors or window.backend.last_log} | {state}")

    try:
        wait(lambda: window.loaded and window.gpu_context and window.hwdec and window.position > 0.3)
        window.backend.set('loop-file', 'inf')
        if window.gpu_context != 'winvk':
            pytest.skip('not rendering with Vulkan here')
        if case == 'interlaced-h264':
            wait(lambda: window.deinterlace_active and (window.hwdec == 'vulkan-copy' or window.hwdec == 'd3d11va'))
            if window.hwdec == 'vulkan-copy':
                assert window.deint_copy == 'vulkan-copy'
                start = window.position
                wait(lambda: abs(window.position - start) > 1)
                assert not window.deint_failed, window.backend.last_log
                assert window.picture_values()['deinterlace'] == 'Auto · active (CPU)'
                assert 'no deinterlacer for vulkan frames in this mpv' in window.backend.last_log
        elif case == 'tiled-av1':
            assert window.hwdec not in gpu_api.VULKAN_VIDEO, window.backend.last_log
            assert decoders and not set(decoders) & gpu_api.VULKAN_VIDEO, decoders   # not even for a frame
            off = gpu_api.VULKAN_VIDEO_OFF['av1']
            assert window.renderer_line().endswith(off) and off in window.stats.text()
        else:
            if window.hwdec == 'vulkan':
                pytest.skip('Vulkan Video decodes HEVC 4:2:2 10-bit on this GPU')
            assert window.renderer_line().endswith('Vulkan Video cannot decode hevc yuv422p10 on this GPU')
            assert 'Vulkan Video cannot decode hevc yuv422p10' in window.stats.text()
        assert not errors, errors
    finally:
        window.close()
        app.processEvents()
