# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Styled subtitles (ASS) over SDR video, in the local player with a real mpv (design
11.13): a file without a `YCbCr Matrix` header keeps its colours as written
(BT.709 primaries, as over HDR video) on an HDR and on an SDR output, over HD and SD video; one whose header names
BT.601 keeps mpv's VSFilter colour compatibility, as HDR video tone-mapped to an SDR output does (where it moves
nothing). With the player's own mpv build (`sub-ass-color-space`, installer/mpv-patches)
their greys over SDR video on an HDR output follow the sRGB curve, as over HDR video; that test skips with a
stock mpv. Run with LUXACRIS_INTEGRATION=1 on Windows.

The window stays off-screen and never takes focus (conftest); the HDR10 output is the player's forced
PQ BT.2020 target (no display switch); window screenshots are the frame rendered for it (16-bit PNG).
"""
import os
import subprocess

import pytest

from luxacris.config import executable
from luxacris.display_output import ASS_COLOUR_COMPAT, ASS_COLOUR_SPACE
from test_local_display_options_mpv import pq_nits, read_png
import test_local_integration
from test_local_integration import Player, app  # noqa: F401

pytestmark = [pytest.mark.integration, pytest.mark.skipif(os.name != 'nt', reason='Requires Windows GPU desktop and mpv')]

W, H = 640, 360
ASS = """[Script Info]
ScriptType: v4.00+
PlayResX: 640
PlayResY: 360
{matrix}
[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Box,Arial,20,&H00FFFFFF,&H00FFFFFF,&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,0,0,7,0,0,0,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
Dialogue: 0,0:00:00.00,9:00:00.00,Box,,0,0,0,,{{\\pos(40,40)\\1c&H00FFFF&\\p1}}m 0 0 l 120 0 120 80 0 80
Dialogue: 0,0:00:00.00,9:00:00.00,Box,,0,0,0,,{{\\pos(240,40)\\1c&H0000FF&\\p1}}m 0 0 l 120 0 120 80 0 80
Dialogue: 0,0:00:00.00,9:00:00.00,Box,,0,0,0,,{{\\pos(40,200)\\1c&HFFFFFF&\\p1}}m 0 0 l 120 0 120 80 0 80
Dialogue: 0,0:00:00.00,9:00:00.00,Box,,0,0,0,,{{\\pos(240,200)\\1c&H808080&\\p1}}m 0 0 l 120 0 120 80 0 80
"""
BT709_YELLOW, BT709_RED = (0.4193, 0.5052), (0.6400, 0.3300)
# Grey 128/255 relative to the white box on the HDR10 output (measured): the sRGB
# curve, as over HDR video and for SRT; stock mpv over SDR video: the video's 2.4 power
SRGB_GREY, VIDEO_GREY = 0.2159, 0.1913
# A wait that can meet a cold compile (an empty LUXACRIS_TEST_GPU_CACHE: Direct3D 11 translates each new program
# from HLSL to DXBC, about 2 s each): the harness's own bound where it has one
WAIT_S = getattr(test_local_integration, 'WAIT_S', 60)
RGB2020_TO_XYZ = ((0.636958, 0.144617, 0.168881), (0.262700, 0.677998, 0.059302), (0.0, 0.028073, 1.060985))
RGB709_TO_XYZ = ((0.412391, 0.357584, 0.180481), (0.212639, 0.715169, 0.072192), (0.019331, 0.119195, 0.950532))


# A clip's tags: mpv's format filter (pixel format, matrix, primaries, transfer), then FFmpeg's names in the container
CLIPS = {'sdr': ('yuv420p', 'bt.709', 'bt.709', 'bt.1886', 'bt709', 'bt709', 'bt709'),
         'sd': ('yuv420p', 'bt.601', 'bt.601-525', 'bt.1886', 'smpte170m', 'smpte170m', 'smpte170m'),
         'pq': ('yuv420p10', 'bt.2020-ncl', 'bt.2020', 'pq', 'smpte2084', 'bt2020', 'bt2020nc')}


def sdr_clip(folder, kind='sdr'):
    """A black 640x360 clip of 10 s tagged (matrix, primaries, transfer) in the container (FFV1 by mpv): HD SDR
    video (BT.709), SD video (`sd`: BT.601, SMPTE 170M primaries) or HDR10 video (`pq`: PQ BT.2020)."""
    fmt, matrix, prim, trc, ff_trc, ff_prim, ff_space = CLIPS[kind]
    clip = folder / f'{kind}.mkv'
    subprocess.run([executable('mpv'), '--no-config', '--msg-level=all=error',
                    f'av://lavfi:color=black:s={W}x{H}:r=24:d=10',
                    f'--vf=format={fmt}:colormatrix={matrix}:primaries={prim}:gamma={trc}', f'--o={clip}',
                    '--ovc=ffv1', '--of=matroska',
                    f'--ovcopts=color_trc={ff_trc},color_primaries={ff_prim},colorspace={ff_space}'],
                   check=True, capture_output=True, stdin=subprocess.DEVNULL, timeout=120,
                   creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    return clip


def ask(player, prop):
    """get_property, answered within WAIT_S (mpv may be compiling the output's programs)."""
    request = player.window.backend.command('get_property', prop)
    player.wait(lambda: request in player.responses, WAIT_S)
    return player.responses.pop(request).get('data')


def box_light(path, x, y, pq=True):
    """XYZ of the box at (x, y) of the 640x360 script: its centre pixel, decoded from PQ BT.2020 (pq, nits),
    else from an SDR BT.709 frame as a 2.4 power (only the primaries are read there)."""
    width, _, pixel = read_png(path)
    s = width / W
    code = pixel(int((x + 60) * s), int((y + 40) * s))
    if pq:
        rgb, matrix = [pq_nits(c) for c in code], RGB2020_TO_XYZ
    else:
        rgb, matrix = [max(c, 0.0) ** 2.4 for c in code], RGB709_TO_XYZ
    return [sum(m * c for m, c in zip(row, rgb)) for row in matrix]


def box_xy(path, x, y, pq=True):
    X, Y, Z = box_light(path, x, y, pq)
    return X / (X + Y + Z), Y / (X + Y + Z)


def grey_ratio(path):
    """The grey 128 box's light relative to the white box's (Y), on the PQ output."""
    return box_light(path, 240, 200)[1] / box_light(path, 40, 200)[1]


def shoot(player, shot):
    """A window screenshot of the frame rendered for the output, as written by mpv."""
    window = player.window
    player.app.processEvents()
    response = window.backend.command('screenshot-to-file', str(shot), 'window')
    player.wait(lambda: response in player.responses and shot.is_file(), WAIT_S)
    return shot.read_bytes()


def tagged_screenshots(window):
    for key, value in (('screenshot-format', 'png'), ('screenshot-high-bit-depth', True),
                       ('screenshot-tag-colorspace', True), ('screenshot-png-filter', 0)):
        window.backend.set(key, value)


def hdr10_output(player):
    window = player.window
    player.wait(lambda: window.loaded and bool(window.media_tracks) or player.errors, WAIT_S)
    assert not player.errors, player.errors
    window.backend.set('loop-file', 'inf')
    window.set_display_setup(osd=False, mode='hdr10', peak=1000)
    # The forced PQ target (on Vulkan off-screen the swapchain, video-target-params, stays SDR while
    # the window render follows the target; the PNG's cICP says which)
    player.wait(lambda: ask(player, 'target-trc') == 'pq', WAIT_S)
    window.backend.set('pause', True)
    tagged_screenshots(window)


def test_styled_subtitles_over_sdr_video_keep_their_colours_on_hdr_and_sdr_outputs(app, tmp_path):  # noqa: F811
    clip = sdr_clip(tmp_path)
    plain, bt601 = tmp_path / 'plain.ass', tmp_path / 'bt601.ass'
    plain.write_text(ASS.format(matrix=''), encoding='utf-8')
    bt601.write_text(ASS.format(matrix='YCbCr Matrix: TV.601\n'), encoding='utf-8')
    player = Player(app, tmp_path, clip)
    window = player.window
    try:
        hdr10_output(player)
        found = {}
        # mpv reads the choice `no` back as False
        for name, file, compat in (('plain', plain, False), ('bt601', bt601, 'basic')):
            window.add_subtitle(str(file))
            player.wait(lambda: ask(player, ASS_COLOUR_COMPAT) == compat, WAIT_S)
            player.wait(lambda: ask(player, 'sub-ass-extradata') is not None, WAIT_S)
            assert ask(player, ASS_COLOUR_COMPAT) == compat
            shot = tmp_path / f'{name}.png'
            data = shoot(player, shot)
            assert data[data.find(b'cICP') + 4:][:2] == bytes([9, 16]), 'not a PQ BT.2020 screenshot'
            found[name] = box_xy(shot, 40, 40), box_xy(shot, 240, 40)
        print('yellow, red xy:', found)
        (yellow, red), (yellow601, _) = found['plain'], found['bt601']
        assert yellow == pytest.approx(BT709_YELLOW, abs=0.002) and red == pytest.approx(BT709_RED, abs=0.002)
        # TV.601 asked for: mpv's compatibility moves the colours as VSFilter would (0.4308/0.4961 measured)
        assert abs(yellow601[0] - BT709_YELLOW[0]) > 0.005
        # An SDR output: the same, the colours as written; TV.601 still moved. The SDR target is
        # the display's own gamut (display_properties' target-gamut), so the reference is a file whose header
        # names BT.709, which mpv never moves: the file without the header must come out as that one
        tv709 = tmp_path / 'tv709.ass'
        tv709.write_text(ASS.format(matrix='YCbCr Matrix: TV.709\n'), encoding='utf-8')
        window.set_display_setup(osd=False, mode='sdr')
        player.wait(lambda: ask(player, 'target-trc') != 'pq', WAIT_S)
        sdr = {}
        for name, file, compat in (('plain', plain, False), ('tv709', tv709, 'basic'), ('bt601', bt601, 'basic')):
            window.add_subtitle(str(file))
            player.wait(lambda: ask(player, ASS_COLOUR_COMPAT) == compat, WAIT_S)
            shot = tmp_path / f'{name}-sdr.png'
            data = shoot(player, shot)
            assert data[data.find(b'cICP') + 4:][:2] != bytes([9, 16]), 'a PQ screenshot on the SDR output'
            sdr[name] = box_xy(shot, 40, 40, pq=False), box_xy(shot, 240, 40, pq=False)
            if name == 'plain':
                # mpv's own `basic` set by hand: what this output showed before the player turned it off here
                sdr['basic'] = sdr_shot_with(player, tmp_path / 'plain-sdr-basic.png', 'basic')
        print('SDR output yellow, red xy:', sdr)
        (yellow, red), (yellow709, red709), (yellow601, _) = sdr['plain'], sdr['tv709'], sdr['bt601']
        assert yellow == pytest.approx(yellow709, abs=0.001) and red == pytest.approx(red709, abs=0.001)
        assert abs(yellow601[0] - yellow[0]) > 0.005
        # `basic` moves the file without the header as it moves a TV.601 one (0.4277/0.4977 measured)
        assert sdr['basic'][0] == pytest.approx(yellow601, abs=0.001) and abs(sdr['basic'][0][0] - yellow[0]) > 0.005
    finally:
        player.close()


def sdr_shot_with(player, shot, compat, pq=False):
    """The yellow and red boxes' xy with the compatibility set by hand to `compat` (mpv reads `no` back as
    False), then the player's own value put back; the shot is taken on the output in force."""
    window = player.window
    sent = window.display.sent[ASS_COLOUR_COMPAT]
    window.backend.set(ASS_COLOUR_COMPAT, compat)
    player.wait(lambda: ask(player, ASS_COLOUR_COMPAT) == (False if compat == 'no' else compat), WAIT_S)
    shoot(player, shot)
    window.backend.set(ASS_COLOUR_COMPAT, sent)
    player.wait(lambda: ask(player, ASS_COLOUR_COMPAT) == (False if sent == 'no' else sent), WAIT_S)
    return box_xy(shot, 40, 40, pq), box_xy(shot, 240, 40, pq)


SMPTE_170M_RED = (0.630, 0.340)


@pytest.mark.parametrize('kind', ['sd', 'pq'])
def test_styled_subtitles_over_sd_and_hdr_video_on_an_sdr_output(app, tmp_path, kind):  # noqa: F811
    """A file without the header over SD video (BT.601) and over HDR video tone-mapped to an SDR output (SD video
    also on the HDR10 output): mpv's compatibility moves nothing there (BT.601 is what it takes the file to be
    typeset on; BT.2020 it never moves), so the player's choice (`no` over SD video, `basic` over HDR video) and the
    other value give the same colours. Over HDR video they sit at the BT.709 primaries; over SD video they come out
    near them too on the SDR output (measured: red at BT.709's, not SMPTE 170M's 0.630/0.340), and with the player's
    own mpv exactly at them on the HDR10 output (drawn as over HDR video); a stock mpv draws them there in the video's
    colour space, at SMPTE 170M's primaries."""
    clip = sdr_clip(tmp_path, kind)
    plain = tmp_path / 'plain.ass'
    plain.write_text(ASS.format(matrix=''), encoding='utf-8')
    player = Player(app, tmp_path, clip)
    window = player.window
    try:
        hdr10_output(player)
        params = ask(player, 'video-params')
        assert params.get('primaries') == CLIPS[kind][2] and params.get('gamma') == CLIPS[kind][3]
        found = {}
        outputs = (('hdr10', True), ('sdr', False)) if kind == 'sd' else (('sdr', False),)
        compat = 'no' if kind == 'sd' else 'basic'
        for out, pq in outputs:
            if out == 'sdr':
                window.set_display_setup(osd=False, mode='sdr')
                player.wait(lambda: ask(player, 'target-trc') != 'pq', WAIT_S)
            if not found:
                window.add_subtitle(str(plain))
                player.wait(lambda: ask(player, 'sub-ass-extradata') is not None, WAIT_S)
            player.wait(lambda: ask(player, ASS_COLOUR_COMPAT) == (False if compat == 'no' else compat), WAIT_S)
            shot = tmp_path / f'{out}.png'
            data = shoot(player, shot)
            assert (data[data.find(b'cICP') + 4:][:2] == bytes([9, 16])) == pq, 'the screenshot is not the output'
            found[out] = box_xy(shot, 40, 40, pq), box_xy(shot, 240, 40, pq)
            found[out + ' other'] = sdr_shot_with(player, tmp_path / f'{out}-other.png',
                                                  'basic' if compat == 'no' else 'no', pq)
        print(kind, 'video, yellow, red xy (the player; the other value):', found)
        for out, _ in outputs:
            (yellow, red), (other_yellow, other_red) = found[out], found[out + ' other']
            assert yellow == pytest.approx(other_yellow, abs=0.0005) and red == pytest.approx(other_red, abs=0.0005)
        yellow, red = found['sdr']
        if kind == 'sd':
            # on the SDR output yellow comes out a little off BT.709's, as over HD video (0.4175/0.5053 measured;
            # HD video 0.4168/0.5059, a TV.709 file's, test above)
            assert yellow == pytest.approx(BT709_YELLOW, abs=0.004) and red == pytest.approx(BT709_RED, abs=0.002)
            assert abs(red[0] - SMPTE_170M_RED[0]) > 0.005
            if window.display.ass_srgb:
                assert found['hdr10'][0] == pytest.approx(BT709_YELLOW, abs=0.002)
                assert found['hdr10'][1] == pytest.approx(BT709_RED, abs=0.002)
            else:
                # a stock mpv draws them in the video's colour space: SMPTE 170M's red (0.6300/0.3400 measured)
                assert found['hdr10'][1] == pytest.approx(SMPTE_170M_RED, abs=0.002)
        else:
            assert yellow == pytest.approx(BT709_YELLOW, abs=0.002) and red == pytest.approx(BT709_RED, abs=0.002)
    finally:
        player.close()


def test_styled_subtitle_greys_over_sdr_video_follow_srgb_on_an_hdr_output(app, tmp_path):  # noqa: F811
    clip = sdr_clip(tmp_path)
    plain = tmp_path / 'plain.ass'
    plain.write_text(ASS.format(matrix=''), encoding='utf-8')
    player = Player(app, tmp_path, clip)
    window = player.window
    try:
        hdr10_output(player)
        if not window.display.ass_srgb:
            pytest.skip("a stock mpv: no sub-ass-color-space (the player's own build: installer/mpv-patches)")
        window.add_subtitle(str(plain))
        player.wait(lambda: ask(player, ASS_COLOUR_SPACE) == 'srgb', WAIT_S)
        shoot(player, tmp_path / 'srgb.png')
        srgb = grey_ratio(tmp_path / 'srgb.png')
        # mpv's own way, set by hand: the video's colour space
        window.backend.set(ASS_COLOUR_SPACE, 'video')
        player.wait(lambda: ask(player, ASS_COLOUR_SPACE) == 'video', WAIT_S)
        shoot(player, tmp_path / 'video.png')
        video = grey_ratio(tmp_path / 'video.png')
        print('grey 128 / white: srgb', round(srgb, 4), 'video', round(video, 4))
        assert srgb == pytest.approx(SRGB_GREY, abs=0.002) and video == pytest.approx(VIDEO_GREY, abs=0.002)
        # An SDR output: the video's colour space (the codes as written reach the screen)
        window.backend.set(ASS_COLOUR_SPACE, 'srgb')
        window.display.sent[ASS_COLOUR_SPACE] = 'srgb'      # as if the player had sent it
        window.set_display_setup(osd=False, mode='sdr')
        player.wait(lambda: ask(player, ASS_COLOUR_SPACE) == 'video', WAIT_S)
    finally:
        player.close()
