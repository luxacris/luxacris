# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""SDR video on an HDR output in a real mpv (vo=gpu-next). Run with LUXACRIS_INTEGRATION=1 on Windows.

Same off-screen, non-activating player as test_display_output_mpv (its fixture
samples the foreground window throughout). libplacebo names the SDR white it
maps from in its tone-map pass ('spline tone map (300 -> 50)'), so a target peak
below the white reveals the white the live render uses, and inverse tone mapping
shows the white and the peak it expands between.

Runs on either mpv: the player's own build (installer/mpv-patches) and a stock one. Only the player's build
has sub-ass-color-space (styled subtitles, not what this file checks); a stock mpv never gets it sent, as
DisplayIntegration leaves it out there (the Playback log says why).
"""
import re

from luxacris.display_output import (ASS_COLOUR_SPACE, SDR_EXACT_GAMUT, DisplaySetup, display_arguments, display_properties, sdr_plan,
                                  sdr_status)
from luxacris.display_probe import DisplayInfo
from test_display_output_mpv import make_clip, player, pytestmark  # noqa: F401
from test_sdr_to_hdr import BT709, outside, target_primaries

TONE = re.compile(r'([\w.-]+) tone map \((\d+) -> (\d+)\)')
BT709_TAG = '--vf=@sdrtag:format:colormatrix=bt.709:primaries=bt.709:gamma=bt.1886:colorlevels=limited'
GAMUT = re.compile(r'gamut map \((\w+)\)')


def passes(player):
    for _ in range(60):
        fresh = (player.query('vo-passes') or {}).get('fresh') or []
        if fresh:
            return [p.get('desc', '') for p in fresh]
        player.settle(0.1)
    return []


def tone(player):
    for name in passes(player):
        match = TONE.search(name)
        if match:
            return match[1], int(match[2]), int(match[3])
    return None


def gamut(player):
    """The gamut mapping libplacebo runs ('gamut map (perceptual)'), or None."""
    for name in passes(player):
        match = GAMUT.search(name)
        if match:
            return match[1]
    return None


def apply(player, setup, info, source='sdr'):
    # As DisplayIntegration: sub-ass-color-space only to an mpv that has it (the player's own build)
    ass_srgb = isinstance(player.query(ASS_COLOUR_SPACE), str)
    for key, value in display_properties(setup, info, source, ass_srgb=ass_srgb).items():
        if key == ASS_COLOUR_SPACE and not ass_srgb:
            continue
        response = player.reply('set_property', key, value)
        assert response.get('error') == 'success', (key, value, response)
    player.settle(0.8)
    return player.query('video-target-params') or {}


def reveal_white(player, expected):
    """The SDR white the frame is rendered with: a target peak below it makes
    libplacebo tone-map from it, and its pass names it. The number in the pass
    can sit a little off the white when the target is far below it (300 named
    as 297 at a 50-nit target, exact at 100), so a 100-nit target is used above
    100 nits and the caller allows 2 %."""
    peak = 100 if expected > 120 else 50
    assert player.reply('set_property', 'target-peak', peak).get('error') == 'success'
    player.settle(0.8)
    found = tone(player)
    assert player.reply('set_property', 'target-peak', 'auto').get('error') == 'success'
    return found[1] if found else None


def test_sdr_choices_reach_libplacebo_live(hdr_swapchain, player, tmp_path):
    clip = tmp_path / 'ramp.y4m'
    make_clip(clip)
    real = player.info
    # On the hidden desktop: the real monitor and its Windows SDR white. Off-screen:
    # an HDR desktop with a 160-nit white (the HDR10 output is forced either way).
    info = real if real is not None and real.hdr_enabled and real.sdr_white_nits else DisplayInfo(
        hdr_enabled=True, hdr_supported=True, max_nits=1000.0, sdr_white_nits=160.0)
    white = round(info.sdr_white_nits)
    base = DisplaySetup(mode='hdr10')
    arguments = display_arguments(base, info)
    assert f'--hdr-reference-white={white}' in arguments
    # Tagged as the probe's clip is: BT.709 primaries (an untagged small y4m gets
    # guessed ones, and libplacebo then may find no gamut to map).
    player.start(clip, [*arguments, BT709_TAG])
    assert player.query('video-params')['gamma'] not in ('pq', 'hlg')         # an SDR video

    # As SDR: the Windows white, no expansion, BT.709 only converted into BT.2020.
    target = apply(player, base, info)
    assert target['gamma'] == 'pq'
    assert player.query('hdr-reference-white') == white and player.query('inverse-tone-mapping') is False
    names = passes(player)
    assert not any(' tone map ' in name for name in names), names
    # mpv's auto would be perceptual (stretches BT.709 toward the display gamut).
    assert player.query('gamut-mapping-mode') == SDR_EXACT_GAMUT
    assert gamut(player) is None, names      # clip: 'colorspace conversion', no gamut-map pass
    assert abs(reveal_white(player, white) - white) <= 0.02 * white

    # Wider colours: libplacebo maps the gamut only when a BT.709 primary lies
    # outside the target's gamut. That gamut is the display's own primaries when the
    # swapchain's HDR hint carries them (on a display whose blue lies inside BT.709's, BT.709 blue is outside), else
    # BT.2020 (off-screen, or Windows HDR off), which holds BT.709: no pass.
    # Either way the status names what runs (measured).
    wide = DisplaySetup(mode='hdr10', sdr_wide=True)
    target = apply(player, wide, info)
    assert player.query('gamut-mapping-mode') == 'perceptual'
    expected = 'perceptual' if any(outside(p, target_primaries(target)) for p in BT709) else None
    assert gamut(player) == expected, (target, passes(player))
    line = sdr_status(sdr_plan(wide, info, 'sdr'), target, white, False, False, gamut(player) or '')
    if expected:
        assert 'BT.709 widened (perceptual)' in line and 'not applied' not in line, line
    else:
        assert 'wider colours not applied: libplacebo ran no gamut mapping' in line, line

    # Brighter SDR: live, same target.
    target = apply(player, DisplaySetup(mode='hdr10', sdr_mode='brighter', sdr_white=300), info)
    assert player.query('hdr-reference-white') == 300 and target['gamma'] == 'pq'
    peak = target.get('max-luma') or 10000
    if peak >= 300:
        assert not any(' tone map ' in name for name in passes(player))
    else:
        # The output peaks below the white (e.g. forced HDR10 while Windows HDR is
        # off): libplacebo compresses the white into it, and the status says so.
        mapped = tone(player)
        assert mapped and abs(mapped[1] - 300) <= 6 and abs(mapped[2] - peak) <= 2, (mapped, peak)
        line = sdr_status(sdr_plan(DisplaySetup(mode='hdr10', sdr_mode='brighter', sdr_white=300), info, 'sdr'),
                          target, 300, False, mapped, '')
        assert f'above the {round(mapped[2])} nits peak: compressed' in line, line
    assert abs(reveal_white(player, 300) - 300) <= 6

    # Expand to HDR: libplacebo expands from the Windows white to the chosen peak.
    target = apply(player, DisplaySetup(mode='hdr10', sdr_mode='expand', sdr_peak=1000), info)
    assert player.query('inverse-tone-mapping') is True and target['max-luma'] == 1000
    assert tone(player) == ('spline', white, 1000)
    apply(player, DisplaySetup(mode='hdr10', sdr_mode='expand', sdr_peak=1000, tone_curve='bt.2446a'), info)
    assert tone(player) == ('bt2446a', white, 1000)

    # A curve without an inverse: expansion stays off (off means off).
    apply(player, DisplaySetup(mode='hdr10', sdr_mode='expand', sdr_peak=1000, tone_curve='hable'), info)
    assert player.query('inverse-tone-mapping') is False and player.query('target-peak') == 'auto'
    assert tone(player) is None

    # Back to As SDR: nothing left behind.
    apply(player, base, info)
    assert (player.query('hdr-reference-white'), player.query('inverse-tone-mapping'),
            player.query('target-peak'), player.query('gamut-mapping-mode')) == (white, False, 'auto',
                                                                                SDR_EXACT_GAMUT)
    assert tone(player) is None
