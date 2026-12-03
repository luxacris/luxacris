# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""The I overlay's claims that only a real mpv can check.
Run with LUXACRIS_INTEGRATION=1 on Windows.

mpv renders into an off-screen, non-activating Qt widget (--force-render and
--mute via conftest, --ao=null); the foreground window is sampled throughout
(the fixture of test_picture_status_mpv).
"""
import os
import subprocess
from pathlib import Path

from PySide6.QtGui import QImage

from luxacris import downscale, picture_status
from mpv_marks import carries
from test_picture_status_mpv import SHADER_CACHE, checker_clip, mpv  # noqa: F401  (fixture; the tests' folder)
from test_display_output_mpv import pytestmark  # noqa: F401


def checker_444(path, frames=4):
    """checker_clip with full-resolution chroma (4:4:4): no chroma pass at all."""
    from test_picture_status_mpv import H, W
    row = lambda y: bytes((235 if ((x // 3) + (y // 3)) % 2 else 16) for x in range(W))
    luma = b''.join(row(y) for y in range(H))
    with path.open('wb') as output:
        output.write(f"YUV4MPEG2 W{W} H{H} F24:1 Ip A1:1 C444\n".encode())
        for _ in range(frames):
            output.write(b'FRAME\n' + luma + bytes([128]) * (W * H * 2))


FFMPEG = Path(os.environ.get('LUXACRIS_FFMPEG')
              or Path(__file__).resolve().parents[1] / '.tools' / 'ffmpeg' / 'bin' / 'ffmpeg.exe')


def av1_clips(source, folder):
    """Four AV1 frames of `source`, with libaom's film grain test vector 1 and without
    grain; {} without ffmpeg. Encoded at below-normal priority on two threads."""
    if not FFMPEG.exists():
        return {}
    clips = {'av1grain': folder / 'grain.mkv', 'av1': folder / 'clean.mkv'}
    for key, extra in (('av1grain', ['-aom-params', 'film-grain-test=1']), ('av1', [])):
        subprocess.run([str(FFMPEG), '-hide_banner', '-loglevel', 'error', '-y', '-i', str(source), '-frames:v', '4',
                        '-c:v', 'libaom-av1', '-cpu-used', '8', '-threads', '2', '-crf', '20', *extra, str(clips[key])],
                       check=True, creationflags=getattr(subprocess, 'BELOW_NORMAL_PRIORITY_CLASS', 0))
    return clips


def test_sigmoid_runs_where_the_rule_says(mpv, tmp_path):
    """libplacebo skips sigmoid when the main scaler is bilinear and nothing forces a
    main-scaler pass (picture_status.sigmoid_rule). Checked by pixels, sigmoid-upscaling
    on against off, on a paused first frame with deband-grain 0 (nothing random differs
    between renders), with the shaders the player actually loads: the downscaler (loaded
    while it does not downscale), and a plain LUMA hook; with mpv's own deband, and AV1 film
    grain applied on the GPU. The key case is the second row: Upscaling off with
    the downscaler loaded is a direct bilinear sample.
    picture_status.sigmoid_upscaling, from the passes and the rule, agrees everywhere."""
    clips = {'420': tmp_path / 'checker.y4m', '444': tmp_path / 'checker444.y4m'}
    checker_clip(clips['420'])
    checker_444(clips['444'])
    clips.update(av1_clips(clips['420'], tmp_path))
    down = str(downscale.shader_file('bt.1886', SHADER_CACHE))
    luma = tmp_path / 'luma.glsl'
    luma.write_text('//!HOOK LUMA\n//!BIND HOOKED\n//!DESC plane hook\nvec4 hook() { return HOOKED_tex(HOOKED_pos); }\n')
    count = iter(range(200))

    def picture(clip, scale, cscale, shaders, deband, sigmoid):
        for key, value in (('scale', scale), ('cscale', cscale), ('sigmoid-upscaling', sigmoid),
                           ('glsl-shaders', shaders), ('deband', deband), ('deband-grain', 0), ('pause', True)):
            mpv.backend.set(key, value)
        mpv.load(clips[clip])                                 # these options apply at the next file
        assert mpv.resize(1920, 1080)['w'] == 1920
        state, passes = mpv.state()
        assert state.up
        path = tmp_path / f'{next(count)}.png'
        assert mpv.reply('screenshot-to-file', str(path), 'window').get('error') == 'success'
        image = QImage(str(path))      # kept: constBits() points into it
        return passes, bytes(image.constBits())

    hooks_of = lambda shaders: set().union(*(picture_status.shader_hooks(open(p).read()) for p in shaders))
    rows = [('420', 'bilinear', 'bilinear', [], False, False),                     # Compare
            ('420', 'bilinear', 'bilinear', [down], False, False),                 # Upscaling off (default chain)
            ('420', 'bilinear', 'ewa_lanczossharp', [down], False, False),         # … with a Lanczos chroma
            ('420', 'bilinear', 'ewa_lanczossharp', [], False, True),              # nothing writes the chroma out
            ('420', 'bilinear', 'ewa_lanczossharp', [str(luma)], False, True),     # a plane hook does not either
            ('420', 'ewa_lanczossharp', 'ewa_lanczossharp', [down], False, True),  # the default
            ('444', 'bilinear', 'bilinear', [down], False, False),
            ('444', 'ewa_lanczossharp', 'bilinear', [down], False, True),
            ('420', 'bilinear', 'bilinear', [], True, True),                       # mpv's deband: the luma pass
            ('420', 'bilinear', 'bilinear', [down], True, False),                  # … not with the downscaler
            ('420', 'bilinear', 'bilinear', [str(luma)], True, False),             # … or by the LUMA hook
            ('444', 'bilinear', 'bilinear', [str(luma)], True, True)]              # 4:4:4: chroma still pending
    if 'av1' in clips:
        rows += [('av1grain', 'bilinear', 'bilinear', [], False, True),            # GPU film grain
                 ('av1grain', 'bilinear', 'bilinear', [down], False, False),
                 ('av1', 'bilinear', 'bilinear', [], False, False)]                # AV1 without grain
    if carries('libplacebo-0018-'):
        # a hook before the film grain writes the luma out, unless the grain follows it
        pregrain = tmp_path / 'pregrain.glsl'
        pregrain.write_text(luma.read_text().replace('//!HOOK LUMA', '//!HOOK LUMA_PREGRAIN'))
        rows += [('420', 'bilinear', 'bilinear', [str(pregrain)], True, False)]
        if 'av1' in clips:
            rows += [('av1grain', 'bilinear', 'bilinear', [str(pregrain)], False, True),
                     ('av1', 'bilinear', 'bilinear', [str(pregrain)], False, False)]
    for clip, scale, cscale, shaders, deband, applies in rows:
        passes, on = picture(clip, scale, cscale, shaders, deband, 'yes')
        assert picture(clip, scale, cscale, shaders, deband, 'yes')[1] == on, 'renders differ by themselves'
        off = picture(clip, scale, cscale, shaders, deband, 'no')[1]
        case = (clip, scale, cscale, shaders, deband, passes)
        assert (on != off) is applies, case
        hooks, subsampled, av1 = hooks_of(shaders), clip != '444', clip.startswith('av1')
        grain = any('film grain' in name for name in passes) if av1 else False
        assert picture_status.sigmoid_rule(scale, cscale, subsampled, hooks, deband, grain) is applies, case
        assert picture_status.sigmoid_in_passes(passes) in (None, applies), case
        sigmoid = picture_status.sigmoid_upscaling(passes, scale, cscale, subsampled, hooks, deband, av1)
        light = picture_status.scaling_light(picture_status.Scaling((1280, 720), (1920, 1080)), False, sigmoid)
        assert (light == 'sigmoid') is applies, case
    mpv.backend.set('pause', False)


def test_the_osd_pass_is_not_the_videos(mpv, tmp_path):
    """While the I overlay shows, libplacebo draws the OSD in a pass of its own that
    decodes and encodes colour ('overlay, color decoding, color encoding'). It says
    nothing about how the video was sampled: with Lanczos the picture has an
    intermediate and sigmoid applies (test above), so sigmoid_in_passes must not take
    the OSD pass for a direct one (measured)."""
    clip = tmp_path / 'checker.y4m'
    checker_clip(clip)
    mpv.backend.set('glsl-shaders', [])
    for key, value in (('scale', 'ewa_lanczossharp'), ('cscale', 'ewa_lanczossharp')):
        mpv.backend.set(key, value)
    mpv.load(clip)
    assert mpv.resize(1920, 1080)['w'] == 1920
    mpv.backend.command('show-text', 'Input: overlay text\nProcessing:', 20000)
    _, passes = mpv.state()
    assert any(p.startswith('overlay') and 'color decoding' in p and 'color encoding' in p for p in passes), passes
    assert picture_status.sigmoid_in_passes(passes) is not False, passes
    assert picture_status.sigmoid_upscaling(passes, 'ewa_lanczossharp', 'ewa_lanczossharp', True, set()), passes


def test_gamut_line_is_libplaceboes_gamut_step(mpv, tmp_path):
    """picture_status.gamut_line against the pass libplacebo runs when the source's
    primaries differ from the output's: SDR BT.2020 into BT.709 with gamut-mapping-mode
    clip (what the player sets for SDR, display_output.SDR_EXACT_GAMUT) is the plain
    matrix ('colorspace conversion'); perceptual names its mapping; PQ BT.2020 tone
    mapped to SDR names it in the tone-map pass. The same primaries: no gamut step."""
    clip = tmp_path / 'checker.y4m'
    checker_clip(clip)
    mpv.backend.set('glsl-shaders', [])
    for key, value in (('target-prim', 'bt.709'), ('target-trc', 'bt.1886'), ('target-colorspace-hint', 'no')):
        mpv.backend.set(key, value)

    def run(tag, mode):
        mpv.backend.set('gamut-mapping-mode', mode)
        mpv.backend.command('vf', 'clr', '')
        if tag:
            mpv.backend.command('vf', 'add', f'@tag:format:{tag}')
        mpv.load(clip)
        _, passes = mpv.state()
        source, target = mpv.query('video-out-params'), mpv.query('video-target-params')
        return picture_status.gamut_line(source, target, passes), passes, target

    line, passes, target = run('primaries=bt.2020', 'clip')
    assert target['primaries'] == 'bt.709', target
    assert any('colorspace conversion' in p for p in passes), passes
    assert line == 'Gamut: BT.2020 → BT.709 · matrix only · colours outside BT.709 clip', passes
    # a DVD's BT.601 NTSC primaries fit inside BT.709: the same plain matrix clips nothing
    line, passes, _ = run('primaries=bt.601-525', 'clip')
    assert any('colorspace conversion' in p for p in passes), passes
    assert line == 'Gamut: BT.601 → BT.709 · matrix only', passes
    line, passes, _ = run('primaries=bt.2020', 'perceptual')
    assert any('gamut map (perceptual)' in p for p in passes), passes
    assert line == 'Gamut: BT.2020 → BT.709 · perceptual mapping', passes
    line, passes, _ = run('gamma=pq:primaries=bt.2020', 'perceptual')
    assert picture_status.tone_pass(passes) is not None, passes
    assert line == 'Gamut: BT.2020 → BT.709 · perceptual mapping', passes
    line, passes, _ = run('', 'perceptual')
    assert line == '' and not any('gamut map' in p for p in passes), passes
