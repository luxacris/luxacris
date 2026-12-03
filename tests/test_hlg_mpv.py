# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""HLG video in the local player against a real mpv (vo=gpu-next). Run with
LUXACRIS_INTEGRATION=1 on Windows.

Off-screen the window renders with Direct3D 11 (conftest.hdr_swapchain: Vulkan gives an
off-screen window no HDR swapchain). On the hidden desktop (tests/test_hdr_hidden_desktop.py)
it runs on Vulkan, the default, on the real monitor: HLG on a real Vulkan
screen, on an HDR desktop whenever Windows HDR is on. The lines are
checked against what mpv outputs, whichever it is. The clip is generated here (HEVC Main 10 tagged
ARIB STD-B67 / BT.2020, no mastering metadata), never a film.

Windows stay off-screen and never take focus (conftest); mpv runs with --ao=null.
What mpv and libplacebo reported is pinned per API.
"""
import os
import subprocess

import pytest

from conftest import styled_app
from luxacris import dither, picture_status as ps
from luxacris.config import executable
from luxacris.display_output import output_summary
from test_display_output_mpv import make_clip
from test_local_integration import Player

pytestmark = [pytest.mark.integration, pytest.mark.skipif(os.name != 'nt', reason='Requires Windows GPU desktop and mpv')]

HLG_INPUT = 'HLG · BT.2020 · limited · nominal 1000 nits'


@pytest.fixture(scope='module')
def hlg(tmp_path_factory):
    """Twelve seconds of 10-bit HEVC tagged HLG (ARIB STD-B67) in BT.2020, limited range, with no
    mastering or content-light metadata (as broadcast HLG and the BT.2111 patterns), encoded by
    mpv without a window (long enough that the file never ends before the test loops it). Skips
    when libx265 is unavailable."""
    folder = tmp_path_factory.mktemp('hlg')
    source = folder / 'ramp.y4m'
    make_clip(source, seconds=12)
    path = folder / 'hlg.mkv'
    x265 = 'colorprim=bt2020:transfer=arib-std-b67:colormatrix=bt2020nc:range=limited:log-level=error'
    result = subprocess.run([executable('mpv'), '--no-config', '--really-quiet', str(source),
                             '--vf=format=fmt=yuv420p10:colormatrix=bt.2020-ncl:colorlevels=limited:'
                             'primaries=bt.2020:gamma=hlg',
                             '--ovc=libx265', f'--ovcopts=preset=ultrafast,x265-params=%{len(x265)}%{x265}',
                             f'--o={path}'],
                            capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW, timeout=120)
    source.unlink()
    if result.returncode or not path.is_file() or not path.stat().st_size:
        pytest.skip(f'libx265 could not encode the HLG clip: {result.stderr[-300:]!r}')
    return path


def lines(window):
    return [line.strip() for line in window.info_lines()]


def test_hlg_video_is_named_and_output_as_mpv_reports_it(hdr_swapchain, hlg, tmp_path):
    """mpv reads the clip as HLG BT.2020 with HLG's nominal 1000 nits; the Input line says
    so. Each output mode's Output line names what mpv outputs (video-target-params: its
    transfer, primaries, peak and the depth), and an HDR output never claims HLG unless
    mpv outputs HLG."""
    app = styled_app()
    player = Player(app, tmp_path, hlg)
    window = player.window
    try:
        player.loaded()
        window.backend.set('loop-file', 'inf')
        window.set_info(True)       # the I overlay reads libplacebo's passes while it shows
        # Vulkan decoding first sends video-params with only w and h; the colours follow.
        try:
            player.wait(lambda: 'gamma' in (window.video_params or {}), 20)
        except AssertionError as error:
            raise AssertionError(f'video-params never carried gamma: {window.video_params!r}; {error}') from None
        params = window.video_params
        assert params.get('gamma') == 'hlg' and params.get('primaries') == 'bt.2020', params
        assert window.display.input_lines()[1].strip() == HLG_INPUT
        report = {'api': player.query('current-gpu-context'), 'video-params': {
            k: params.get(k) for k in ('pixelformat', 'gamma', 'primaries', 'colorlevels', 'max-luma', 'max-cll')}}
        for mode, tone in (('auto', 'player'), ('hdr10', 'player'), ('auto', 'display'), ('sdr', 'player')):
            window.set_display_setup(mode=mode, tone_mapper=tone)
            player.wait(lambda: bool(window.display.target) and not window.display.pending(), 20)
            target = player.query('video-target-params') or {}
            player.wait(lambda: window.display.passes is not None, 20)
            # One snapshot, no events in between: a refresh may drop the passes again.
            passes = list(window.display.passes)
            assert target.get('gamma') == window.display.target.get('gamma'), (target, window.display.target)
            short = output_summary(target, window.display.setup, window.display.info, params)[0]
            output = window.display.output_lines()[0]
            tone_line = window.display.tone_line()
            assert output.startswith(f'Output: {short}'), (output, short)
            assert ps.TRANSFER_NAMES[target['gamma']] in output, output
            assert ps.depth_label(target.get('pixelformat'), window.output_depth) in output, output
            assert ('HLG' in short) == (target['gamma'] == 'hlg'), (short, target)
            report[f'{mode}/{tone}'] = {
                'target': {k: target.get(k) for k in ('pixelformat', 'gamma', 'primaries', 'max-luma', 'min-luma')},
                'passes': sorted(set(p for p in passes if not p.startswith(('RCA', 'PMP', 'DBL', 'luxacris sharpen', 'luxacris dither', 'luxacris downscale')))),
                'output': output, 'tone': tone_line}
            print(ascii({f'{mode}/{tone}': report[f'{mode}/{tone}']}))
            # The tone line follows libplacebo's own pass: its peaks when it maps, else HLG's
            # nominal 1000 nits fitting the output (or the display's own mapping).
            running = ps.tone_pass(passes)
            if tone_line.startswith('Tone mapping: display'):
                assert target['gamma'] in ps.OUTPUT_HDR, (tone_line, target)
            elif running is not None and running.source > running.target + 0.5:
                # the output's peak where the Output line gives it: 'the output' (said once)
                maps = (f'{running.source:.0f} nits → output' if ps.output_names(target, running.target)
                        else f'{running.source:.0f} → {running.target:.0f} nits')
                assert maps in tone_line, (tone_line, running)
            elif running is not None:       # a measured scene peak within the output
                fits = 'the output' if ps.output_names(target, running.target) else f'{running.target:.0f} nits'
                assert fits in tone_line, (tone_line, running)
            else:
                assert '1000 nits' in tone_line, tone_line
        print(ascii(report))
        assert dither.format_depth(report['auto/player']['target']['pixelformat']) in (8, 10)
        assert not player.errors, player.errors
    finally:
        player.close()
