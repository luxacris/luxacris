# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""HDR display output in a real mpv (vo=gpu-next). Run with LUXACRIS_INTEGRATION=1 on Windows.

mpv renders into an off-screen, non-activating Qt widget (--force-render,
--mute and --ao=null via conftest/arguments); nothing appears on screen and the
foreground window is sampled throughout.
"""
import ctypes
import os
import subprocess
import time

import pytest

from conftest import FOREGROUND, ON_HIDDEN_DESKTOP, background_window
from luxacris.config import executable
from luxacris.display_output import (ASS_COLOUR_SPACE, DisplaySetup, FILTER_LABEL, display_arguments,
                                  display_properties, filter_commands, input_summary, output_summary)
from luxacris.display_probe import DisplayInfo, display_info

pytestmark = [pytest.mark.integration, pytest.mark.skipif(os.name != 'nt', reason='Requires Windows GPU desktop and mpv')]

# Tags the SDR test clip as HDR10 input; a separate label shows that the
# display filter never clobbers other filters.
HDR_TAG = '@hdrtag:format:gamma=pq:primaries=bt.2020:colorlevels=limited'
P3_RED_X = 0.68


def make_clip(path, seconds=4):
    width, height = 320, 180
    luma = bytes(16 + (x * 219) // width for y in range(height) for x in range(width))
    frame = luma + bytes([128]) * (width * height // 2)
    with path.open('wb') as output:
        output.write(f'YUV4MPEG2 W{width} H{height} F24:1 Ip A1:1 C420jpeg\n'.encode())
        for _ in range(24 * seconds):
            output.write(b'FRAME\n' + frame)


def make_hdr10(source, path):
    """10-bit HEVC with HDR10 static metadata (MaxCLL 1000, P3-D65 mastering),
    encoded by mpv without any window; None when libx265 is unavailable."""
    params = ('colorprim=bt2020:transfer=smpte2084:colormatrix=bt2020nc:range=limited:hdr10=1:'
              'master-display=G(13250,34500)B(7500,3000)R(34000,16000)WP(15635,16450)L(10000000,50):'
              'max-cll=1000,400:log-level=error')
    result = subprocess.run([executable('mpv'), '--no-config', '--really-quiet', str(source), '--length=2',
                             '--vf=format=yuv420p10', '--ovc=libx265',
                             f'--ovcopts=preset=ultrafast,x265-params=%{len(params)}%{params}', f'--o={path}'],
                            capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW, timeout=120)
    return path if result.returncode == 0 and path.is_file() and path.stat().st_size else None


class Foreground:
    """Samples the foreground window; fails if it ever belongs to the test or mpv."""

    def __init__(self):
        self.user32 = ctypes.windll.user32
        self.owners = set()

    def sample(self):
        pid = ctypes.c_ulong()
        self.user32.GetWindowThreadProcessId(self.user32.GetForegroundWindow(), ctypes.byref(pid))
        self.owners.add(pid.value)

    def check(self, *pids):
        if ON_HIDDEN_DESKTOP:
            return      # windows there activate for real; the user's desktop is not touched
        mine = {os.getpid(), *pids} & self.owners
        assert not mine, 'a test window or mpv took the foreground'


@pytest.fixture
def player(tmp_path):
    from PySide6.QtWidgets import QApplication, QWidget
    from luxacris.backend import MpvBackend
    app = QApplication.instance() or QApplication([])
    foreground = Foreground()
    foreground.sample()
    widget = QWidget()
    widget.resize(480, 270)
    background_window(widget)
    widget.show()
    backend = MpvBackend()
    responses, errors, state = {}, [], {}
    backend.event.connect(lambda m: responses.update({m['request_id']: m}) if 'request_id' in m else None)
    backend.error.connect(errors.append)

    def wait(condition, timeout=20):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            app.processEvents()
            foreground.sample()
            if condition():
                return True
            time.sleep(0.02)
        raise AssertionError('Timed out waiting for mpv')

    def reply(*command):
        request = backend.command(*command)
        wait(lambda: request in responses)
        return responses.pop(request)

    def query(prop):
        return reply('get_property', prop).get('data')

    def settle(seconds=0.6):
        deadline = time.monotonic() + seconds
        wait(lambda: time.monotonic() > deadline)

    def apply(setup, info, profile=None):
        # as DisplayIntegration: a stock mpv has no sub-ass-color-space, so it is left out there
        if 'ass_srgb' not in state:
            state['ass_srgb'] = isinstance(query(ASS_COLOUR_SPACE), str)
        for key, value in display_properties(setup, info, ass_srgb=state['ass_srgb']).items():
            if key == ASS_COLOUR_SPACE and not state['ass_srgb']:
                continue
            response = reply('set_property', key, value)
            assert response.get('error') == 'success', (key, value, response)
        for command in filter_commands(setup, profile):
            response = reply(*command)
            assert response.get('error') == 'success', (command, response)
        settle()
        return query('video-target-params') or {}

    def start(clip, arguments):
        backend.start(int(widget.winId()), web=False,
                      extra=['--ao=null', '--loop-file=inf', *arguments])
        wait(lambda: backend.connected or errors)
        assert not errors, errors
        backend.command('loadfile', str(clip))
        wait(lambda: (query('video-target-params') or {}).get('gamma'))
        settle()

    ns = type('Player', (), {})()
    ns.start, ns.apply, ns.query, ns.reply, ns.settle, ns.backend = start, apply, query, reply, settle, backend
    ns.wait, ns.hwnd = wait, int(widget.winId())
    ns.info = display_info(int(widget.winId()))
    yield ns
    pid = backend.process.processId()
    backend.close()
    widget.close()
    app.processEvents()
    foreground.check(pid)


def test_output_modes_apply_at_runtime(hdr_swapchain, player, tmp_path):
    clip = tmp_path / 'ramp.y4m'
    make_clip(clip)
    info = player.info
    player.start(clip, [f'--vf={HDR_TAG}', *display_arguments(DisplaySetup(), info)])
    assert player.query('current-vo') == 'gpu-next'
    assert player.query('video-out-params')['gamma'] == 'pq'
    # Off-screen, mpv's MonitorFromWindow(MONITOR_DEFAULTTONULL) finds no
    # monitor, so hint=auto can't see the display and stays SDR here. On screen
    # (the hidden desktop) Auto follows Windows HDR; forced modes below work either way.
    on_hdr = FOREGROUND and info is not None and info.hdr_enabled
    auto = player.apply(DisplaySetup(), info)
    assert (auto['gamma'] == 'pq') if on_hdr else (auto['gamma'] not in ('pq', 'hlg'))

    hdr10 = player.apply(DisplaySetup(mode='hdr10'), info)
    assert (hdr10['gamma'], hdr10['primaries']) == ('pq', 'bt.2020')
    assert 'prim-red-x' not in hdr10          # full BT.2020 gamut
    short, long = output_summary(hdr10, DisplaySetup(mode='hdr10'), info, player.query('video-out-params'))
    if info is not None and info.hdr_enabled is False:
        assert short == 'HDR requested · display in SDR' and "turn on 'Use HDR'" in long
        if info.calibrated_max_nits:            # we tone-map to the display ourselves
            assert hdr10['max-luma'] == pytest.approx(round(info.calibrated_max_nits), abs=1)
    else:
        assert short == 'HDR10 · PQ BT.2020'

    p3 = player.apply(DisplaySetup(mode='hdr-p3'), info)
    assert (p3['gamma'], p3['primaries']) == ('pq', 'bt.2020')
    assert p3['prim-red-x'] == pytest.approx(P3_RED_X, abs=0.01)
    assert player.query('target-gamut') == 'display-p3'
    peak = player.apply(DisplaySetup(mode='hdr-p3', peak=600), info)
    assert peak['max-luma'] == pytest.approx(600)
    # The P3 limit is lifted again (mpv can't reset target-gamut to '').
    assert 'prim-red-x' not in player.apply(DisplaySetup(mode='hdr10'), info)

    sdr = player.apply(DisplaySetup(mode='sdr'), info)
    assert sdr['gamma'] not in ('pq', 'hlg')
    assert output_summary(sdr, DisplaySetup(mode='sdr'), info, player.query('video-out-params'))[0] == 'SDR · tone-mapped'

    # Back to Auto: every key returns to mpv's default behaviour (the gamut
    # limit is gone, hint/trc/prim/peak are auto again).
    back = player.apply(DisplaySetup(), info)
    assert (back['gamma'] == 'pq') if on_hdr else (back['gamma'] not in ('pq', 'hlg'))
    assert player.query('target-gamut') != 'display-p3'
    assert player.query('target-colorspace-hint') == 'auto'
    assert player.query('target-trc') == 'auto' and player.query('target-peak') == 'auto'

    # Tone mapping by the display: hint=yes + source passes the source through.
    source = player.apply(DisplaySetup(mode='hdr10', tone_mapper='display'), info)
    assert source['gamma'] == 'pq'
    assert player.query('target-colorspace-hint-mode') == 'source'
    dynamic = player.apply(DisplaySetup(mode='hdr10', tone_mapper='display-dynamic'), info)
    assert dynamic['gamma'] == 'pq'
    assert player.query('target-colorspace-hint-mode') == 'source-dynamic'


def test_ranges_and_filter_label(player, tmp_path):
    clip = tmp_path / 'ramp.y4m'
    make_clip(clip)
    info = player.info
    player.start(clip, [f'--vf={HDR_TAG}', *display_arguments(DisplaySetup(input_range='full'), info)])
    labels = [entry.get('label') for entry in player.query('vf')]
    assert labels == ['hdrtag', FILTER_LABEL]            # started with --vf-append
    assert player.query('video-out-params')['colorlevels'] == 'full'
    assert player.query('video-params')['colorlevels'] == 'limited'   # the stream as tagged

    player.apply(DisplaySetup(input_range='limited'), info)
    assert player.query('video-out-params')['colorlevels'] == 'limited'
    assert [entry.get('label') for entry in player.query('vf')] == ['hdrtag', FILTER_LABEL]

    player.apply(DisplaySetup(), info)
    assert [entry.get('label') for entry in player.query('vf')] == ['hdrtag']
    # Removing again (already absent) must not disturb anything.
    player.apply(DisplaySetup(), info)
    assert [entry.get('label') for entry in player.query('vf')] == ['hdrtag']

    limited = player.apply(DisplaySetup(output_range='limited'), info)
    assert limited['colorlevels'] == 'limited'
    full = player.apply(DisplaySetup(), info)
    assert full['colorlevels'] == 'full'


def test_metadata_filter_keeps_the_hardware_decoder(player, tmp_path):
    """The input-range filter keeps mpv's hardware decoder (d3d11va zero-copy on
    Direct3D 11, d3d11va-copy on Vulkan): no software fallback."""
    source = tmp_path / 'ramp.y4m'
    make_clip(source)
    clip = make_hdr10(source, tmp_path / 'hdr10.mkv')
    if clip is None:
        pytest.skip('mpv build has no libx265 encoder')
    info = player.info
    player.start(clip, display_arguments(DisplaySetup(), info))
    hwdec = player.query('hwdec-current')
    if not hwdec or hwdec == 'no':
        pytest.skip('no hardware HEVC decoder')
    params = player.query('video-params')
    assert input_summary(params, {'codec': 'hevc'}) == \
        'HDR10 · PQ · BT.2020 (P3-D65 mastering) · limited · mastered at 1000 nits · MaxCLL 1000 nits'
    player.apply(DisplaySetup(input_range='full', dolby_vision=False, enhancement_layer=False), info)
    assert player.query('hwdec-current') == hwdec             # still the hardware decoder
    assert player.query('video-params')['pixelformat'] == params['pixelformat']
    assert player.query('video-out-params')['colorlevels'] == 'full'
    player.apply(DisplaySetup(), info)
    assert player.query('hwdec-current') == hwdec


def test_probe_reads_primary_display():
    foreground = Foreground()
    info = display_info()
    foreground.sample()
    assert isinstance(info, DisplayInfo)
    assert info.device.startswith('\\\\.\\DISPLAY')
    assert info.hdr_enabled in (True, False)
    for value in (info.max_nits, info.min_nits, info.max_full_frame_nits, info.sdr_white_nits):
        assert value is None or isinstance(value, float) and value >= 0
    assert info.primaries is None or (len(info.primaries) == 8 and all(0 <= v <= 1 for v in info.primaries))
    assert isinstance(info.calibrated, bool)
    assert info.profile_name is None or isinstance(info.profile_name, str)
    assert info.calibrated is (info.calibration is not None)
    assert display_info((0, 0)).device == info.device
    foreground.check()
