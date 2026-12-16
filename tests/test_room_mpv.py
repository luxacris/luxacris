# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Room's shader in a real mpv (vo=gpu-next) on a PQ BT.2020 output. Run with LUXACRIS_INTEGRATION=1 on Windows.

mpv renders into an off-screen, non-activating Qt widget (test_display_output_mpv's `player`); the screenshots are
16-bit PNG files in the output's colour space, read here."""
import os

import pytest

from luxacris import mpv_build, room
from luxacris.config import CONVERTED_PATCH, OUTPUT_FLOAT32_OPTION, OUTPUT_FLOAT32_PATCH, executable
from luxacris.display_output import DisplaySetup, display_arguments
from luxacris.display_probe import DisplayInfo
from test_display_output_mpv import HDR_TAG, player  # noqa: F401 (the fixture)
from test_local_display_options_mpv import SHOT, read_png

pytestmark = [pytest.mark.integration, pytest.mark.skipif(os.name != 'nt', reason='Requires Windows GPU desktop and mpv')]

HDR_DISPLAY = DisplayInfo(hdr_supported=True, hdr_enabled=True, max_nits=1000, sdr_white_nits=160,
                          advanced_color=True)
PEAK = 1000
CODES = 1023        # differences are given in codes of a 10-bit output
# The screenshot holds the output's 10 bits, rounded (Dither is off): the picture before and the one after are
# each half a code off what the shader saw and made, so the reference, made from the rounded one, is within
# about a code and a quarter (measured: 1.26, mean 0.24, on 32-bit stages; 1.47, mean 0.25, on 16-bit ones,
# where the stored picture itself moves a rounding by up to a code)
LIMIT = {16: 1.75, 32: 1.5}
# A pass at Room's stage that changes nothing: with it mpv renders through the same passes as with Room (a hook
# at a stage makes libplacebo render the picture to a texture first)
SAME = '''//!HOOK @STAGE@
//!BIND HOOKED
//!DESC nothing
vec4 hook() { return HOOKED_texOff(0); }
'''


def make_colours(path, seconds=2):
    """A 320x180 4:2:0 clip: luma rises from left to right, the two chroma planes cross it (one top to bottom,
    one right to left), so the picture holds greys, tints and saturated colours at every brightness."""
    width, height = 320, 180
    cw, ch = width // 2, height // 2
    luma = bytes(16 + (x * 219) // width for y in range(height) for x in range(width))
    u = bytes(64 + (y * 128) // ch for y in range(ch) for x in range(cw))
    v = bytes(192 - (x * 128) // cw for y in range(ch) for x in range(cw))
    with path.open('wb') as output:
        output.write(f'YUV4MPEG2 W{width} H{height} F24:1 Ip A1:1 C420jpeg\n'.encode())
        for _ in range(24 * seconds):
            output.write(b'FRAME\n' + luma + u + v)


def shot(player, path):
    player.settle(0.4)
    response = player.reply('screenshot-to-file', str(path), 'window')
    assert response.get('error') == 'success', response
    return read_png(path)


@pytest.mark.parametrize('stage', room.STAGES)
@pytest.mark.parametrize('stages', [16, 32])
def test_the_shader_renders_the_reference_on_a_pq_output(hdr_swapchain, player, tmp_path, stages, stage):
    """The picture with Room is the picture without it put through room.adapt, pixel by pixel, as closely as a
    10-bit screenshot can show (LIMIT), with the output stages in 16-bit float and in 32-bit float, hooked at
    either of its stages; and it is another picture: brighter, nowhere darker, and no channel raised over the
    peak."""
    clip = tmp_path / 'colours.y4m'
    make_colours(clip)
    setup = DisplaySetup(mode='hdr10', peak=PEAK)
    extra = []
    if stages == 32:
        if not mpv_build.carries(executable('mpv'), OUTPUT_FLOAT32_PATCH):
            pytest.skip('a build without the output stages in 32-bit float')
        extra = [f'--libplacebo-opts={OUTPUT_FLOAT32_OPTION}']
    if stage == 'CONVERTED' and not mpv_build.carries(executable('mpv'), CONVERTED_PATCH):
        pytest.skip('a build without the CONVERTED stage')
    player.start(clip, [f'--vf={HDR_TAG}', '--pause', '--dither=no', '--deband=no', *SHOT, *extra,
                        *display_arguments(setup, HDR_DISPLAY)])
    target = player.query('video-target-params')
    assert (target['gamma'], target['primaries'], round(target['max-luma'])) == ('pq', 'bt.2020', PEAK)
    _, _, bare = shot(player, tmp_path / 'bare.png')
    same = tmp_path / 'same.glsl'
    same.write_text(SAME.replace('@STAGE@', stage), encoding='utf-8')
    assert player.reply('set_property', 'glsl-shaders', [str(same)]).get('error') == 'success'
    width, height, plain = shot(player, tmp_path / 'plain.png')
    points = [(x, y) for y in range(4, height, 9) for x in range(2, width, 5)]
    before = [plain(x, y) for x, y in points]
    passes = [abs(a - b) * CODES for x, y in points for a, b in zip(plain(x, y), bare(x, y))]
    print(f'{stages}-bit stages: a pass that changes nothing moves the picture by up to {max(passes):.3f} codes '
          f'(mean {sum(passes) / len(passes):.4f})')
    assert len({pixel for pixel in before}) > len(points) // 2      # the clip has what it is made to have
    assert any(max(pixel) - min(pixel) > 0.05 for pixel in before)  # colours, not greys only
    lifted = {}
    for name in room.SURROUND:
        path = room.shader_file(name, PEAK, tmp_path, stage=stage)
        assert player.reply('set_property', 'glsl-shaders', [str(path)]).get('error') == 'success'
        _, _, with_room = shot(player, tmp_path / f'{name}.png')
        after = [with_room(x, y) for x, y in points]
        wanted = [room.adapt(pixel, room.exponent(name), PEAK) for pixel in before]
        errors = [abs(a - w) * CODES for got, want in zip(after, wanted) for a, w in zip(got, want)]
        change = [abs(a - b) * CODES for got, was in zip(after, before) for a, b in zip(got, was)]
        bands = {}
        for want, got in zip(wanted, after):
            band = min(int(max(want) * 4), 3)
            bands[band] = max(bands.get(band, 0.0), max(abs(a - w) * CODES for a, w in zip(got, want)))
        print(f'room {name}, {stages}-bit stages, worst by quarter of the signal: '
              + ', '.join(f'{b}: {bands[b]:.3f}' for b in sorted(bands)))
        print(f'room {name}: reference within {max(errors):.3f} codes (mean {sum(errors) / len(errors):.4f}); '
              f'the picture moved by up to {max(change):.1f} codes (mean {sum(change) / len(change):.2f})')
        assert max(errors) < LIMIT[stages], (name, stages, max(errors))
        assert max(change) > 20.0, (name, max(change))               # it is another picture
        light = [sum(w * room.pq_to_nits(v) for w, v in zip(room.LUMA, pixel)) for pixel in after]
        was = [sum(w * room.pq_to_nits(v) for w, v in zip(room.LUMA, pixel)) for pixel in before]
        slack = LIMIT[stages] / CODES
        assert all(room.nits_to_pq(a) >= room.nits_to_pq(b) - slack for a, b in zip(light, was))  # nowhere darker
        top = room.nits_to_pq(PEAK)                     # no channel raised over the peak
        assert all(max(got) <= max(top, max(pixel)) + slack for got, pixel in zip(after, before))
        assert any(abs(max(got) - top) <= slack and max(pixel) < top - 2 * slack     # and some raised up to it
                   for got, pixel in zip(after, before))
        lifted[name] = sum(light) / sum(was)
    assert lifted['bright'] > lifted['dim'] > 1.0
    assert player.reply('set_property', 'glsl-shaders', [str(same)]).get('error') == 'success'
    _, _, again = shot(player, tmp_path / 'again.png')
    assert [again(x, y) for x, y in points] == before                # off again: the picture as it was
