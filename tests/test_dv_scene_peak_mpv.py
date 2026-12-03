# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""The I overlay's Dolby Vision scene brightness in a real mpv. Run with
LUXACRIS_INTEGRATION=1 on Windows, under scripts/locked_run.py and fgwatch (0 foreground changes).

The 'dolby-vision-8.1' span (Dolby Vision 8.1, mastered far above 1000 nits, MaxCLL below 1000 nits, scene
peaks below 1000 nits) in the Local Player, off-screen and muted, on a forced HDR10 output
(Direct3D 11: an off-screen window gets an HDR swapchain there) with a 1000-nit target, and
with 400 nits, below the scenes. The display probe is a made-up calibrated HDR display, not this
machine's monitor. Paused playback and a seek while paused are covered: the overlay keeps reading
the rendered frame's passes and the decoded frame's L1."""
import time

import pytest

from conftest import styled_app
from luxacris import display_probe, picture_status as ps
from luxacris.display_probe import Calibration, DisplayInfo
import media
from test_display_output_mpv import pytestmark  # noqa: F401
from test_local_integration import Player

TV = DisplayInfo(name='TV', hdr_enabled=True, hdr_supported=True, max_nits=1100.0, min_nits=0.01,
                 max_full_frame_nits=600.0, sdr_white_nits=80.0, bits_per_color=10, calibrated=True,
                 calibration=Calibration(max_nits=1000.0, min_nits=0.0, max_full_frame_nits=1000.0))
CURVE = 'Tone mapping: player · Auto · ST 2094-10 · dynamic: Dolby Vision (L1)'


@pytest.fixture
def dv81_span(hdr_swapchain, tmp_path, monkeypatch):
    """(player, start(peak, dolby_vision)): the Local Player with the span open and the I overlay shown."""
    monkeypatch.setattr(display_probe, 'display_info', lambda target=None: TV)
    path, _ = media.span('dolby-vision-8.1')
    player = Player(styled_app(), tmp_path, '')
    window = player.window

    def start(peak, dolby_vision=True):
        window.set_display_setup(mode='hdr10', peak=peak, dolby_vision=dolby_vision)
        window.open_path(path)
        player.loaded(path)
        player.wait(lambda: (window.video_params or {}).get('gamma') == 'pq', 20)
        player.wait(lambda: (window.display.target or {}).get('max-luma') == peak, 10)
        window.toggle_info()
        player.wait(lambda: window.display.passes is not None, 10)
        return window
    try:
        yield player, start
    finally:
        player.close()


def wait(player, seconds):
    deadline = time.monotonic() + seconds
    player.wait(lambda: time.monotonic() > deadline, seconds + 5)


def processing(window):
    return window.processing_lines(window.display.tone_line(), window.display.gamut_line(),
                                   window.display.scene_line())


def l1_nits(window):
    return round(ps.pq_nits((window.video_params or {}).get('max-pq-y')))


def trim(window):
    """' · trim (100-nit metadata on the 4000-nit master)': the Dolby Vision trim the frame's passes name, at the
    scene line's end; '' with none."""
    label = ps.trim_label(window.display.passes, window.display.target)
    return f' · {label}' if label else ''


def test_a_scene_below_the_1000_nit_target_fits_playing_paused_and_after_a_seek(dv81_span):
    player, start = dv81_span
    window = start(1000)
    seen = []
    for state in ('playing', 'paused', 'paused after a seek', 'playing after the seek'):
        if state == 'paused':
            window.backend.command('set_property', 'pause', True)
        elif state == 'paused after a seek':
            before = window.video_params.get('max-pq-y')
            window.backend.command('seek', 30, 'absolute')
            player.wait(lambda: window.video_params.get('max-pq-y') != before, 10)
        elif state == 'playing after the seek':
            window.backend.command('set_property', 'pause', False)
        wait(player, 1.5)
        lines = processing(window)
        scene = f'Scene peak: {l1_nits(window)} nits' + trim(window)    # the curve's line names the L1
        seen.append((state, window.display.passes, lines))
        assert CURVE in lines, seen                                # the curve only: nothing is mapped
        assert ps.INDENT + scene in lines and 'tone mapped' not in scene, seen
        assert trim(window).startswith(' · trim ('), seen      # the film's trims, at this target
        assert not any('not needed' in line for line in lines), seen
    assert 400 < l1_nits(window) < 600      # the span's scene peaks lie below 1000 nits
    text = '\n'.join(window.info_lines())
    # the overlay says the file's own MaxCLL, which lies between the scene peaks and the output target
    cll = round(window.video_params['max-cll'])
    assert l1_nits(window) <= cll < 1000, (l1_nits(window), cll)
    assert 'mastered at 4000 nits' in text and f'MaxCLL {cll} nits' in text and 'PQ · 1000 nits' in text
    assert text.count('1000 nits') == 1, text        # the output's peak, said once
    assert not player.errors, player.errors


def test_a_scene_above_a_400_nit_target_says_it_is_tone_mapped(dv81_span):
    player, start = dv81_span
    window = start(400)
    wait(player, 1.5)
    assert window.display.tone_line() == CURVE, window.display.passes
    running = ps.tone_pass(window.display.passes)
    # libplacebo maps from the L1 peak itself (equal on a settled scene; the rendered frame may trail)
    assert running and abs(running.source - l1_nits(window)) <= 100, (window.display.passes,
                                                                      window.video_params.get('max-pq-y'))
    # 'tone mapped to HDR 400 nits', or with libplacebo's own peak while the rendered frame trails
    scene = window.display.scene_line()
    assert scene.startswith(f'Scene peak: {l1_nits(window)} nits · tone mapped '), scene
    assert scene.endswith('HDR 400 nits' + trim(window)), scene
    assert trim(window).startswith(' · trim (100-nit metadata'), window.display.passes   # the span's 100-nit trim
    assert not player.errors, player.errors


def test_with_base_layer_the_decoders_l1_is_not_shown(dv81_span):
    player, start = dv81_span
    window = start(1000, dolby_vision=False)
    wait(player, 1.5)
    assert window.video_params.get('max-pq-y')         # the decoder keeps the L1 with the RPU off
    assert window.display.rpu() == 'off' and window.display.scene_line() == ''
    tone = window.display.tone_line()
    assert tone.startswith('Tone mapping: player') and 'Dolby Vision' not in tone, tone
    assert 'Scene peak' not in '\n'.join(window.info_lines())
    assert not player.errors, player.errors
