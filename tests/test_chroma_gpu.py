# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Chroma on the GPU (LUXACRIS_INTEGRATION=1): the shader compiles and runs for each chroma siting on
Vulkan and Direct3D 11, and with Double on it runs at the doubled size.

A bare mpv (test_picture_status_mpv's fixture: an off-screen, non-activating window, muted) plays
640×360 4:2:0 ramps tagged with each siting. The passes that ran are mpv's vo-passes; the picture is
compared with Spline36's in the same window. On smooth ramps every good chroma upscaler gives about
the same picture, so a large difference means the chroma landed in the wrong place or at the wrong
size. One case lists Chroma after the doubler: it must differ, which checks the order config.PIPELINE
uses. One plays the golden frames' stored H.264 and HEVC inputs through a GPU decoder and compares
Chroma's picture with software decoding's; another does the same with 12-bit HEVC and AV1 files encoded
for the test, with each decoder asked for.
"""
import json
import os
from array import array
from pathlib import Path

import pytest

import golden_frames as G
from luxacris import chroma as B
from luxacris import doubler, gpu_api
# the tests' shader folder (kept between runs, so no cold compile per run) and the bare-mpv fixture
from test_picture_status_mpv import SHADER_CACHE, mpv  # noqa: F401

pytestmark = [pytest.mark.integration,
              pytest.mark.skipif(os.name != 'nt', reason='Requires Windows GPU desktop and mpv')]

CW, CH = 640, 360
DOUBLED_WAIT = 60      # seconds a wait gives mpv while Double may compile cold (show)
# y4m chroma tags -> mpv's chroma-location -> the shader's siting
TAGS = {'C420mpeg2': 'left', 'C420paldv': 'top-left', 'C420jpeg': 'centre'}


def ramp_clip(path, tag, frames=4, bits=8):
    """Smooth ramps: luma along both axes, Cb across, Cr down. Above 8 bits (tags C420p10, C420p12) each sample
    takes two bytes, little-endian, and the ramps the depth's finer steps (16 and 219 scaled to it)."""
    m = 1 << (bits - 8)

    def plane(values):
        return bytes(values) if bits == 8 else array('H', values).tobytes()
    luma = b''.join(plane([16 * m + 219 * m * (x + y) // (CW + CH) for x in range(CW)]) for y in range(CH))
    cw, ch = CW // 2, CH // 2
    cb = b''.join(plane([16 * m + 224 * m * x // cw for x in range(cw)]) for _ in range(ch))
    cr = b''.join(plane([16 * m + 224 * m * y // ch] * cw) for y in range(ch))
    with path.open('wb') as out:
        out.write(f'YUV4MPEG2 W{CW} H{CH} F24:1 Ip A1:1 {tag}\n'.encode())
        for _ in range(frames):
            out.write(b'FRAME\n' + luma + cb + cr)
    return path


def picture(mpv, path):
    """The window's picture as a QImage (mpv's own screenshot of what it shows)."""
    from PySide6.QtGui import QImage
    mpv.settle(0.6)
    assert mpv.reply('screenshot-to-file', str(path), 'window').get('error') == 'success'
    return QImage(str(path))


def difference(a, b, border=24):
    """Mean and largest absolute difference of the RGB codes inside the border."""
    assert (a.width(), a.height()) == (b.width(), b.height())
    total, worst, n = 0, 0, 0
    for y in range(border, a.height() - border, 3):
        for x in range(border, a.width() - border, 3):
            pa, pb = a.pixelColor(x, y), b.pixelColor(x, y)
            for d in (abs(pa.red() - pb.red()), abs(pa.green() - pb.green()), abs(pa.blue() - pb.blue())):
                total, worst, n = total + d, max(worst, d), n + 1
    return total / n, worst


def passes(mpv):
    return mpv.state()[1]


def show(mpv, clip, shaders, size):
    """Play `clip` with `shaders` (Spline36 under them) in a window of `size`. With Double among them
    mpv may answer nothing for longer than 20 s while it compiles Double cold (Direct3D 11): the waits
    give it DOUBLED_WAIT seconds then."""
    mpv.patience(DOUBLED_WAIT if any(Path(s).name.startswith('double-') for s in shaders) else 20)
    mpv.backend.set('cscale', 'spline36')
    mpv.backend.set('glsl-shaders', [str(s) for s in shaders])
    mpv.resize(*size)
    mpv.load(clip)


@pytest.mark.parametrize('api', ['vulkan', 'd3d11'])
def test_each_siting_runs_at_the_picture_size(api, monkeypatch, tmp_path, request):
    monkeypatch.setenv('LUXACRIS_GPU_API', api)
    mpv = request.getfixturevalue('mpv')
    for tag, where in TAGS.items():
        clip = ramp_clip(tmp_path / f'{where}.y4m', tag)
        show(mpv, clip, [], (CW, CH))
        params = mpv.query('video-params')
        assert gpu_api.context_api(mpv.query('current-gpu-context')) == api
        assert B.siting(params) == (where, ''), (tag, params.get('chroma-location'))
        plain = picture(mpv, tmp_path / f'{where}-plain.png')
        show(mpv, clip, [B.shader_file(where, SHADER_CACHE, api=api)], (CW, CH))
        ran = passes(mpv)
        assert [p for p in ran if p.startswith(B.PREFIX)] == list(B.passes()), (where, ran)
        mean, worst = difference(picture(mpv, tmp_path / f'{where}-best.png'), plain)
        print(api, where, 'vs Spline36', round(mean, 3), worst)
        assert mean < 1.0 and worst < 8, (api, where, mean, worst)


# A GPU decoder per API: its frames as the API maps them (Vulkan's own decoder; Direct3D 11's), and frames copied
# back to memory (two planes: nv12, p010).
HWDECS = {'vulkan': ('vulkan', 'd3d11va-copy'), 'd3d11': ('d3d11va', 'd3d11va-copy')}


@pytest.mark.parametrize('api', ['vulkan', 'd3d11'])
@pytest.mark.parametrize('clip, layout', [('restore.mkv', 'nv12'), ('restore10.mkv', 'p010')])
def test_a_gpu_decoders_output_runs_chroma_as_software_decoding_does(api, clip, layout, monkeypatch, tmp_path,
                                                                      request):
    """H.264 at 8 bits and HEVC at 10 (the golden frames' stored inputs: the detailed scene, 640x360, untagged
    siting, shown as left) decoded by the GPU, nv12 and p010, in the API's own frames and copied back to memory:
    Chroma runs its passes at the picture size, and its picture of the first frame is the one software decoding
    gives, code for code away from the picture's edge. Decoding is exact by the codec's standard, so any
    difference there is Chroma reading the samples differently: these pictures' chroma is nearly flat, and a
    misplaced or missing Chroma moves them by only a code or two."""
    monkeypatch.setenv('LUXACRIS_GPU_API', api)
    mpv = request.getfixturevalue('mpv')
    path, shader = G.INPUTS / clip, B.shader_file('left', SHADER_CACHE, api=api)
    mpv.backend.set('pause', True)
    mpv.backend.set('hwdec', 'no')
    show(mpv, path, [shader], (CW, CH))
    params = mpv.query('video-params')
    assert mpv.query('hwdec-current') == 'no' and not params.get('hw-pixelformat'), params     # decoded in software
    assert params.get('pixelformat') in ('yuv420p', 'yuv420p10') and B.siting(params) == ('left', ''), params
    software = picture(mpv, tmp_path / 'software.png')
    for hwdec in HWDECS[api]:
        mpv.backend.set('hwdec', hwdec)
        show(mpv, path, [shader], (CW, CH))
        params = mpv.query('video-params')
        assert mpv.query('hwdec-current') == hwdec, (api, clip, hwdec)
        assert (params.get('hw-pixelformat') or params.get('pixelformat')) == layout, (api, clip, hwdec, params)
        assert B.siting(params) == ('left', ''), params
        ran = passes(mpv)
        assert [p for p in ran if p.startswith(B.PREFIX)] == list(B.passes()), (api, clip, hwdec, ran)
        mean, worst = difference(picture(mpv, tmp_path / f'{hwdec}.png'), software)
        print(api, clip, hwdec, 'vs software decoding', round(mean, 3), worst)
        assert worst == 0, (api, clip, hwdec, mean, worst)


# 12-bit 4:2:0 files, encoded by the bundled mpv: HEVC Main 12 and AV1 Professional (its only 12-bit 4:2:0 profile)
TWELVE_BIT = {'hevc': ('libx265', 'preset=ultrafast,crf=30,x265-params=pools=1:frame-threads=1:log-level=error:info=0'),
              'av1': ('libaom-av1', 'cpu-used=8,crf=40,b=0,threads=1')}


def twelve_bit_clip(path, codec):
    """The golden frames' scene and colour planes at 12 bits (untagged siting, shown as left) as a short file."""
    source = G.write_y4m(path.with_suffix('.y4m'), G.scene(CW, CH, 4095), bits=12, frames=6,
                         chroma=G.colour_planes(CW, CH, 12))
    return G.encode(source, path, *TWELVE_BIT[codec])


@pytest.mark.parametrize('api', ['vulkan', 'd3d11'])
@pytest.mark.parametrize('codec', ['hevc', 'av1'])
def test_a_12_bit_file_with_a_gpu_decoder_asked_runs_chroma_as_software_decoding_does(api, codec, monkeypatch,
                                                                                      tmp_path, request):
    """12-bit 4:2:0 HEVC and AV1 files with the player's decoders asked for (its own list for the API, then each
    GPU decoder alone): a GPU decoder that takes them hands mpv p012, one that does not leaves the file to mpv's
    software decoder, and the file plays either way. Chroma runs its passes at the picture size, and its picture
    of the first frame is the one software decoding gives, code for code away from the picture's edge.

    Each file is stopped before the next decoders are asked for: the player keeps Vulkan Video off for AV1 as a
    file-local decoder list, which mpv puts back when the file ends, after the stop's reply and after it reports
    idle: the wait is for the file's path to go, which mpv clears after that. Each row checks the list mpv opened
    the file with. A GPU decoder must take the AV1 file on each API (Direct3D 11's does, in its frames and copied
    back), so p012 is checked."""
    monkeypatch.setenv('LUXACRIS_GPU_API', api)
    monkeypatch.delenv('LUXACRIS_HWDEC', raising=False)        # the player's own decoder list, guard included
    mpv = request.getfixturevalue('mpv')
    path, shader = twelve_bit_clip(tmp_path / f'{codec}12.mkv', codec), B.shader_file('left', SHADER_CACHE, api=api)
    mpv.backend.set('pause', True)
    mpv.backend.set('hwdec', 'no')
    show(mpv, path, [shader], (CW, CH))
    params = mpv.query('video-params')
    assert params.get('pixelformat') == 'yuv420p12' and B.siting(params) == ('left', ''), params
    software = picture(mpv, tmp_path / 'software.png')
    layouts = []
    for hwdec in (gpu_api.hwdec_option({}, api), *HWDECS[api]):
        assert mpv.reply('stop').get('error') == 'success'
        for _ in range(100):                    # the path goes once the file's options are put back
            if mpv.query('path') is None:
                break
            mpv.settle(0.05)
        assert mpv.query('path') is None, (api, codec, hwdec)
        assert mpv.reply('set_property', 'hwdec', hwdec).get('error') == 'success'
        show(mpv, path, [shader], (CW, CH))
        kept = [d for d in hwdec.split(',')
                if codec not in gpu_api.VULKAN_VIDEO_OFF or d not in gpu_api.VULKAN_VIDEO] or ['no']
        assert mpv.query('hwdec') == kept, (api, codec, hwdec)
        params, current = mpv.query('video-params'), mpv.query('hwdec-current')
        layout = params.get('hw-pixelformat') or params.get('pixelformat')
        layouts.append(layout)
        print(api, codec, hwdec, 'decoded by', current, layout)
        assert layout == ('yuv420p12' if current == 'no' else 'p012'), (api, codec, hwdec, current, params)
        assert B.siting(params) == ('left', ''), params
        ran = passes(mpv)
        assert [p for p in ran if p.startswith(B.PREFIX)] == list(B.passes()), (api, codec, hwdec, ran)
        mean, worst = difference(picture(mpv, tmp_path / f'{hwdec}.png'), software)
        print(api, codec, hwdec, 'vs software decoding', round(mean, 3), worst)
        assert worst == 0, (api, codec, hwdec, current, mean, worst)
    if codec == 'av1':
        assert 'p012' in layouts, (api, layouts)       # else no row checked a GPU decoder's 12-bit output


@pytest.mark.parametrize('api', ['vulkan', 'd3d11'])
@pytest.mark.parametrize('bits', [10, 12])
def test_10_and_12_bit_video_runs_at_the_picture_size_as_8_bit_does(api, bits, monkeypatch, tmp_path, request):
    """4:2:0 at 10 and 12 bits (yuv420p10, yuv420p12; y4m streams with no siting tag, shown as left). The ramps
    show as the 8-bit ramps do (the samples read at their depth). On a picture with detail (the golden frames'
    scene and colour planes: detail that a smooth ramp lacks) Chroma runs its passes at the picture size and stays
    close to Spline36's picture."""
    monkeypatch.setenv('LUXACRIS_GPU_API', api)
    mpv = request.getfixturevalue('mpv')
    show(mpv, ramp_clip(tmp_path / 'p8.y4m', 'C420mpeg2'), [], (CW, CH))
    eight = picture(mpv, tmp_path / 'p8.png')
    show(mpv, ramp_clip(tmp_path / f'p{bits}.y4m', f'C420p{bits}', bits=bits), [], (CW, CH))
    params = mpv.query('video-params')
    assert params.get('pixelformat') == f'yuv420p{bits}' and B.siting(params) == ('left', ''), params
    mean, worst = difference(picture(mpv, tmp_path / f'p{bits}.png'), eight)
    print(api, bits, 'ramps vs 8-bit', round(mean, 3), worst)
    assert mean < 1.5 and worst < 8, (api, bits, 'ramps vs 8-bit', mean, worst)
    clip = G.write_y4m(tmp_path / f'd{bits}.y4m', G.scene(CW, CH, (1 << bits) - 1), bits=bits,
                       chroma=G.colour_planes(CW, CH, bits))
    show(mpv, clip, [], (CW, CH))
    params = mpv.query('video-params')
    assert params.get('pixelformat') == f'yuv420p{bits}' and B.siting(params) == ('left', ''), params
    plain = picture(mpv, tmp_path / f'd{bits}-plain.png')
    show(mpv, clip, [B.shader_file('left', SHADER_CACHE, api=api)], (CW, CH))
    ran = passes(mpv)
    assert [p for p in ran if p.startswith(B.PREFIX)] == list(B.passes()), (bits, ran)
    mean, worst = difference(picture(mpv, tmp_path / f'd{bits}-best.png'), plain)
    print(api, bits, 'detail vs Spline36', round(mean, 3), worst)
    assert mean < 1.5 and worst < 64, (api, bits, 'detail vs Spline36', mean, worst)


def test_an_untagged_siting_renders_as_left(mpv, tmp_path):
    """mpv shows a stream whose chroma location is unknown as left-sited: it reports it as
    mpeg2/4/h264 (so Chroma runs its left shader) and renders it as the left-tagged stream. LOCATIONS
    maps 'unknown' to left too, should a build report it."""
    left = ramp_clip(tmp_path / 'left.y4m', 'C420mpeg2')
    show(mpv, left, [], (CW, CH))
    tagged = picture(mpv, tmp_path / 'left.png')
    mpv.backend.set('vf', 'format=chroma-location=unknown')
    try:
        show(mpv, left, [], (CW, CH))
        assert mpv.query('video-params').get('chroma-location') == 'mpeg2/4/h264'
        assert B.siting(mpv.query('video-params'))[0] == 'left'
        assert difference(picture(mpv, tmp_path / 'unknown.png'), tagged) == (0, 0)
    finally:
        mpv.backend.set('vf', '')


@pytest.mark.skipif(not doubler.shipped('clean'), reason='Double Movie weights are not in this build')
@pytest.mark.parametrize('api', ['vulkan', 'd3d11'])
def test_with_double_it_writes_the_doubled_size_and_must_come_first(api, monkeypatch, tmp_path, request):
    """At 2x the doubler runs, and Chroma writes the chroma at the doubled size (no scaling after
    it). Listed after the doubler, the picture is wrong."""
    monkeypatch.setenv('LUXACRIS_GPU_API', api)
    mpv = request.getfixturevalue('mpv')
    clip = ramp_clip(tmp_path / 'tl.y4m', 'C420paldv')
    show(mpv, clip, [], (CW, CH))
    fmt = doubler.video_format(mpv.query('video-params'))
    double = doubler.shader_file(fmt, 'clean', SHADER_CACHE, api=api)
    best = B.shader_file('top-left', SHADER_CACHE, B.Double(fmt.width, fmt.height, doubler.ACTIVATE), api=api)
    show(mpv, clip, [double], (2 * CW, 2 * CH))
    assert any(p.startswith('DBL ') for p in passes(mpv))
    plain = picture(mpv, tmp_path / 'double-plain.png')
    show(mpv, clip, [best, double], (2 * CW, 2 * CH))
    ran = passes(mpv)
    assert [p for p in ran if p.startswith(B.PREFIX)] == list(B.passes(True)), ran
    assert not [p for p in ran if 'upscaling' in p], ran        # nothing scales the chroma after it
    mean, most = difference(picture(mpv, tmp_path / 'double-best.png'), plain)
    print('double vs Spline36', round(mean, 3), most)
    assert mean < 1.0 and most < 8, (mean, most)
    # Resize during playback. With Double still loaded the picture must match Chroma alone.
    mpv.resize(CW, CH)
    ran = passes(mpv)
    assert not any(p.startswith('DBL ') for p in ran), ran
    assert [p for p in ran if p.startswith(B.PREFIX)] == list(B.passes()), ran
    resized = picture(mpv, tmp_path / 'resized.png')
    assert not resized.isNull()
    show(mpv, clip, [B.shader_file('top-left', SHADER_CACHE, api=api)], (CW, CH))
    assert [p for p in passes(mpv) if p.startswith(B.PREFIX)] == list(B.passes())
    assert resized == picture(mpv, tmp_path / 'native.png')
    # in the other order the picture is wrong where it changes (sharp edges; a smooth ramp hides it)
    edges = edge_clip(tmp_path / 'tl-edges.y4m', 'C420paldv')
    show(mpv, edges, [best, double], (2 * CW, 2 * CH))
    right = profiles(picture(mpv, tmp_path / 'edges-right.png'), lines(scale=2))
    show(mpv, edges, [double, best], (2 * CW, 2 * CH))
    print('in the other order', [p for p in passes(mpv) if p.startswith(B.PREFIX)])
    wrong = profiles(picture(mpv, tmp_path / 'edges-wrong.png'), lines(scale=2))
    print('edges in the other order', worst(wrong, right))
    assert worst(wrong, right) > 3 * EDGE_TOLERANCE


def test_the_player_runs_chroma_by_default(tmp_path, monkeypatch):
    """The player with nothing saved for the chroma: Chroma, the default, runs on the
    decoded frames, the check that its passes ran finds them, and nothing is blamed on it."""
    import time
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QApplication
    from luxacris.app import PlayerWindow
    monkeypatch.delenv('LUXACRIS_GPU_API', raising=False)
    app = QApplication.instance() or QApplication([])
    clip = ramp_clip(tmp_path / 'ramp.y4m', 'C420mpeg2', frames=72)
    settings = QSettings(str(tmp_path / 's.ini'), QSettings.Format.IniFormat)
    for key in ('deband', 'artifacts', 'denoise'):
        settings.setValue(key, False)
    window = PlayerWindow(str(clip), settings=settings)
    errors = []
    window.backend.error.connect(errors.append)
    window.show()

    def wait(cond, timeout=30):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            app.processEvents()
            if cond():
                return
            time.sleep(0.02)
        raise AssertionError(f'Timed out: {window.loaded} {window.position} {window.active_shaders} '
                             f'{window._hook_paths} {window._hook_seen} {window.hook_idle} {window.chroma_off} '
                             f'{errors or window.backend.last_log[-1500:]}')

    try:
        assert window.rescale_policy.chroma == 'chroma'
        wait(lambda: window.loaded and window.position > 0.3 or bool(errors))
        window.backend.set('loop-file', 'inf')
        wait(lambda: 'chroma' in window.active_shaders)
        path = window._hook_paths['chroma']
        wait(lambda: path in window._hook_seen or 'chroma' in window.hook_idle or window.chroma_failed)
        assert path in window._hook_seen and not window.chroma_failed and not errors
        assert window.pipeline_state().get('chromaOff', '') == ''
        assert 'Chroma upscaling: 4:2:0 → 4:4:4 · Chroma' in window.processing_lines()
    finally:
        window.close()
        app.processEvents()


# Sharp edges: a smooth ramp hides where the chroma lands, an edge does not. The picture across them
# is compared with the stored one (tests/fixtures/chroma_edges.json, written with
# LUXACRIS_UPDATE_FIXTURES=1 on Vulkan from the shader texts test_chroma pins as verified).
EDGES = Path(__file__).parent / 'fixtures' / 'chroma_edges.json'
EDGE_TOLERANCE = 4
# Where the edges are (luma pixels, all even): Cb and the luma step together at x = AT[0]; Cr steps
# alone (flat luma) at x = AT[1] and at y = AT[2], where only the chroma siting places the edge
AT = (320, 160, 180)


def edge_clip(path, tag, size=(CW, CH), at=AT):
    w, h = size
    cw, ch = (w + 1) // 2, (h + 1) // 2
    xa, xb, yb = (a // 2 for a in at)
    luma = b''.join(bytes(100 + 60 * (x >= at[0]) for x in range(w)) for _ in range(h))
    cb = b''.join(bytes(96 + 64 * (x >= xa) for x in range(cw)) for _ in range(ch))
    cr = b''.join(bytes(96 + 64 * (x >= xb) + 64 * (y >= yb) for x in range(cw)) for y in range(ch))
    with path.open('wb') as out:
        out.write(f'YUV4MPEG2 W{w} H{h} F24:1 Ip A1:1 {tag}\n'.encode())
        for _ in range(4):
            out.write(b'FRAME\n' + luma + cb + cr)
    return path


def lines(at=AT, scale=1, shift=(0, 0)):
    """(x, y) along a line across each edge, in a picture `scale` times the clip's size whose
    top-left corner is the clip's `shift` (a crop)."""
    def point(x, y):
        return x - shift[0], y - shift[1]
    span = range(-14 * scale, 15 * scale)
    return {'together': [point(scale * at[0] + d, scale * 40) for d in span],
            'across': [point(scale * at[1] + d, scale * 40) for d in span],
            'down': [point(scale * 100, scale * at[2] + d) for d in span]}


def profiles(image, where):
    """The RGB codes along each line of `where` (lines())."""
    def rgb(x, y):
        c = image.pixelColor(x, y)
        return [c.red(), c.green(), c.blue()]
    return {name: [rgb(x, y) for x, y in points] for name, points in where.items()}


def worst(a, b, names=('together', 'across', 'down')):
    return max(abs(p - q) for line in names for u, v in zip(a[line], b[line]) for p, q in zip(u, v))


def doubled(mpv, clip, where, api):
    """Chroma's variant for the doubler and the doubler at 2x (passes checked); None without Double."""
    if not doubler.shipped('clean'):
        return None
    show(mpv, clip, [], (CW, CH))
    fmt = doubler.video_format(mpv.query('video-params'))
    best = B.shader_file(where, SHADER_CACHE, B.Double(fmt.width, fmt.height, doubler.ACTIVATE), api=api)
    show(mpv, clip, [best, doubler.shader_file(fmt, 'clean', SHADER_CACHE, api=api)], (2 * CW, 2 * CH))
    assert [p for p in passes(mpv) if p.startswith(B.PREFIX)] == list(B.passes(True)), where
    return True


def test_opengl_runs_the_chroma_passes_at_each_size(monkeypatch, tmp_path, request):
    """Use the live pass list. Off-screen OpenGL window screenshots can return a stale or black frame."""
    monkeypatch.setenv('LUXACRIS_GPU_API', 'opengl')
    mpv = request.getfixturevalue('mpv')
    for tag, where in TAGS.items():
        clip = edge_clip(tmp_path / f'{where}.y4m', tag)
        show(mpv, clip, [B.shader_file(where, SHADER_CACHE, api='opengl')], (CW, CH))
        assert gpu_api.context_api(mpv.query('current-gpu-context')) == 'opengl'
        assert [p for p in passes(mpv) if p.startswith(B.PREFIX)] == list(B.passes()), where
        doubled(mpv, clip, where, 'opengl')


@pytest.mark.parametrize('api', ['vulkan', 'd3d11'])
def test_each_siting_places_a_sharp_edge_as_stored(api, monkeypatch, tmp_path, request):
    """At the picture's size, and with Double at 2x (its variant writes the doubled size): the same
    picture on each API, the one stored."""
    monkeypatch.setenv('LUXACRIS_GPU_API', api)
    mpv = request.getfixturevalue('mpv')
    got = {}
    for tag, where in TAGS.items():
        clip = edge_clip(tmp_path / f'{where}.y4m', tag)
        show(mpv, clip, [B.shader_file(where, SHADER_CACHE, api=api)], (CW, CH))
        assert [p for p in passes(mpv) if p.startswith(B.PREFIX)] == list(B.passes()), where
        assert gpu_api.context_api(mpv.query('current-gpu-context')) == api
        got[where] = profiles(picture(mpv, tmp_path / f'{where}-edge.png'), lines())
        if doubled(mpv, clip, where, api):
            got[f'{where} double'] = profiles(picture(mpv, tmp_path / f'{where}-double.png'), lines(scale=2))
    updating = os.environ.get('LUXACRIS_UPDATE_FIXTURES') == '1' and api == 'vulkan'
    if updating:     # the stored picture is this run's: comparing it with itself would prove nothing
        EDGES.write_text(json.dumps(got) + '\n', encoding='utf-8')
    stored = json.loads(EDGES.read_text(encoding='utf-8'))
    for key in got:
        print(api, key, 'worst against the stored picture', worst(got[key], stored[key]))
        assert updating or worst(got[key], stored[key]) <= EDGE_TOLERANCE, (api, key)
    # the check sees a siting error: sitings that differ along a line give far different pictures there
    for suffix in ('', ' double'):
        if f'left{suffix}' not in got:
            continue
        left, centre, top_left = (stored[f'{w}{suffix}'] for w in ('left', 'centre', 'top-left'))
        print(suffix or '1x', 'left vs centre across', worst(left, centre, ['across']),
              'left vs top-left down', worst(left, top_left, ['down']))
        assert worst(left, centre, ['across']) > 3 * EDGE_TOLERANCE
        assert worst(left, top_left, ['down']) > 3 * EDGE_TOLERANCE
        # and sitings that agree along a line give the same picture there
        assert worst(left, top_left, ['across']) <= EDGE_TOLERANCE
        assert worst(left, centre, ['down']) <= EDGE_TOLERANCE


@pytest.mark.parametrize('api', ['vulkan', 'd3d11'])
def test_odd_sizes_and_crops_place_the_edges_as_even_sizes_do(api, monkeypatch, tmp_path, request):
    """A picture one pixel wider and taller (its chroma planes are half a pixel larger than half the
    luma), and a crop at odd offsets: the edges in the right and bottom halves land where they do in
    the even-sized, uncropped picture. Shown unscaled at the window's top-left; mpv's Spline36 alone
    is the control that the comparison itself holds."""
    monkeypatch.setenv('LUXACRIS_GPU_API', api)
    mpv = request.getfixturevalue('mpv')
    at = (500, 440, 300)
    crop = (600, 320, 21, 21)
    for key, value in (('video-unscaled', 'yes'), ('video-align-x', -1), ('video-align-y', -1)):
        mpv.backend.set(key, value)
    try:
        for tag, where in TAGS.items():
            for name, shader in (('Spline36', []), ('Chroma', [B.shader_file(where, SHADER_CACHE, api=api)])):
                even = edge_clip(tmp_path / f'{where}-even.y4m', tag, (CW, CH), at)
                show(mpv, even, shader, (CW + 8, CH + 8))
                want = profiles(picture(mpv, tmp_path / f'{where}-even.png'), lines(at))
                odd = edge_clip(tmp_path / f'{where}-odd.y4m', tag, (CW + 1, CH + 1), at)
                show(mpv, odd, shader, (CW + 8, CH + 8))
                if shader:
                    assert [p for p in passes(mpv) if p.startswith(B.PREFIX)] == list(B.passes()), where
                got = profiles(picture(mpv, tmp_path / f'{where}-odd.png'), lines(at))
                print(api, where, name, 'odd size vs even', worst(got, want))
                assert worst(got, want) <= EDGE_TOLERANCE, (api, where, name, 'odd size')
                mpv.backend.set('video-crop', '{}x{}+{}+{}'.format(*crop))
                try:
                    show(mpv, even, shader, (CW + 8, CH + 8))
                    got = profiles(picture(mpv, tmp_path / f'{where}-crop.png'), lines(at, shift=crop[2:]))
                finally:
                    mpv.backend.set('video-crop', '')
                print(api, where, name, 'crop vs uncropped', worst(got, want))
                assert worst(got, want) <= EDGE_TOLERANCE, (api, where, name, 'crop')
    finally:
        for key, value in (('video-unscaled', 'no'), ('video-align-x', 0), ('video-align-y', 0)):
            mpv.backend.set(key, value)
    if not doubler.shipped('clean'):
        return
    # with Double at 2x (zoomed: the window cannot be exactly twice an odd size): the variant for it,
    # at the odd size too
    for key, value in (('video-unscaled', 'yes'), ('video-align-x', -1), ('video-align-y', -1), ('video-zoom', 1)):
        mpv.backend.set(key, value)
    try:
        for tag, where in TAGS.items():
            got = {}
            for size in ((CW, CH), (CW + 1, CH + 1)):
                clip = edge_clip(tmp_path / f'{where}-{size[0]}.y4m', tag, size, at)
                show(mpv, clip, [], (2 * CW + 8, 2 * CH + 8))
                fmt = doubler.video_format(mpv.query('video-params'))
                best = B.shader_file(where, SHADER_CACHE, B.Double(fmt.width, fmt.height, doubler.ACTIVATE), api=api)
                double = doubler.shader_file(fmt, 'clean', SHADER_CACHE, api=api)
                show(mpv, clip, [best, double], (2 * CW + 8, 2 * CH + 8))
                assert [p for p in passes(mpv) if p.startswith(B.PREFIX)] == list(B.passes(True)), (where, size)
                got[size] = profiles(picture(mpv, tmp_path / f'{where}-{size[0]}-double.png'), lines(at, scale=2))
            print(api, where, 'Double, odd size vs even', worst(got[CW + 1, CH + 1], got[CW, CH]))
            assert worst(got[CW + 1, CH + 1], got[CW, CH]) <= EDGE_TOLERANCE, (api, where, 'Double, odd size')
    finally:
        for key, value in (('video-unscaled', 'no'), ('video-align-x', 0), ('video-align-y', 0), ('video-zoom', 0)):
            mpv.backend.set(key, value)
