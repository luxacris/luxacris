# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Tone-mapping choice in a real mpv (vo=gpu-next). Run with LUXACRIS_INTEGRATION=1 on Windows.

Same off-screen, non-activating player as test_display_output_mpv (its
fixture samples the foreground window throughout)."""
import pytest

from luxacris.display_output import PEAK_PERCENTILE, TONE_CURVES, TONE_PROPERTIES, DisplaySetup, display_arguments
from test_display_output_mpv import HDR_TAG, make_clip, player, pytestmark  # noqa: F401


def test_tone_settings_start_and_change_live(player, tmp_path):
    clip = tmp_path / 'ramp.y4m'
    make_clip(clip)
    start = DisplaySetup(mode='sdr', tone_curve='bt.2390', tone_peak_detect=False, tone_contrast=0.3)
    player.start(clip, [f'--vf={HDR_TAG}', *display_arguments(start, player.info)])
    assert (player.query('tone-mapping'), player.query('hdr-compute-peak'),
            player.query('hdr-contrast-recovery')) == ('bt.2390', False, pytest.approx(0.3))
    target = player.query('video-target-params')
    assert target['gamma'] not in ('pq', 'hlg')                     # HDR source, tone-mapped by the player
    for curve in TONE_CURVES:
        player.apply(DisplaySetup(mode='sdr', tone_curve=curve, tone_contrast=0.5), player.info)
        assert player.query('tone-mapping') == curve and player.query('hdr-contrast-recovery') == pytest.approx(0.5)
        # Still rendering, still the same output target (the curve is not part of it).
        assert player.query('video-target-params')['gamma'] == target['gamma']
    back = player.apply(DisplaySetup(mode='sdr'), player.info)
    assert {key: player.query(key) for key in TONE_PROPERTIES} == {
        'tone-mapping': 'auto', 'hdr-compute-peak': 'auto', 'hdr-peak-percentile': pytest.approx(PEAK_PERCENTILE),
        'hdr-contrast-recovery': 0.0}
    assert back['gamma'] == target['gamma']



def shot(player, tmp_path, name):
    path = tmp_path / f'{name}.png'
    player.settle(0.3)
    response = player.reply('screenshot-to-file', str(path), 'window')
    assert response.get('error') == 'success', response
    return path.read_bytes()


def test_display_tone_mapping_with_a_manual_peak_still_uses_the_curve(hdr_swapchain, player, tmp_path):
    """Tone mapping by the display passes the source through, so the curve does
    nothing; with a target peak set mpv tone-maps to it itself, with the curve
    (local_tone.curve_in_use)."""
    from luxacris.local_tone import curve_in_use
    clip = tmp_path / 'ramp.y4m'
    make_clip(clip)
    setup = DisplaySetup(mode='hdr10', tone_mapper='display')
    player.start(clip, [f'--vf={HDR_TAG}', '--pause', '--screenshot-format=png',
                        *display_arguments(setup, player.info)])
    source = player.query('video-out-params')['max-luma']
    looks = {}
    for peak in (None, 400):
        for curve in ('clip', 'hable'):
            target = player.apply(DisplaySetup(mode='hdr10', tone_mapper='display', peak=peak, tone_curve=curve),
                                  player.info)
            assert player.query('target-colorspace-hint-mode') == 'source'
            looks[peak, curve] = (target['max-luma'], shot(player, tmp_path, f'{peak}-{curve}'))
    assert looks[None, 'clip'][0] == source and looks[400, 'clip'][0] == 400 < source
    assert looks[None, 'clip'][1] == looks[None, 'hable'][1]          # passed through: the curve is unused
    assert looks[400, 'clip'][1] != looks[400, 'hable'][1]            # tone-mapped to 400 nits: it is used
    assert curve_in_use(DisplaySetup(mode='hdr10', tone_mapper='display'), player.info) is False
    assert curve_in_use(DisplaySetup(mode='hdr10', tone_mapper='display', peak=400), player.info) is True
