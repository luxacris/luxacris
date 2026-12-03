# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""What the renderer runs, in a real mpv (vo=gpu-next). Run with LUXACRIS_INTEGRATION=1 on Windows.

Pins the facts picture_status relies on (design 10, UX-B): osd-dimensions is
the rendered video rectangle in a --wid window, libplacebo runs no scaling pass
at 1:1, Downscale runs only while both axes shrink, one axis
shrinking makes dscale scale both, sharpening (OUTPUT, after every scaler) and chroma
upsampling run at every size, and a manual peak under display mapping still tone-maps. The pass
list is mpv's vo-passes.

Dolby Vision is not pinned here: the repository has no DV sample and none can
be encoded locally (no RPU writer), so the DV wording is covered by the routine
tests only.

mpv renders into an off-screen, non-activating Qt widget (--force-render and
--mute via conftest, --ao=null here); the foreground window is sampled
throughout, as in test_display_output_mpv.
"""
import time
from pathlib import Path

import pytest

from conftest import TEST_SHADERS, background_window
from luxacris import downscale, picture_status
from luxacris import sharpen as sharpener
from luxacris.config import SHADER_FAILURE
from luxacris.user_shaders import descriptions
from test_display_output_mpv import Foreground, pytestmark  # noqa: F401

# The shader files these bare-mpv tests make: the tests' folder (conftest), kept between runs, never the player's.
SHADER_CACHE = Path(TEST_SHADERS)

W, H = 1280, 720


def make_clip(path, frames=6):
    """A 1280×720 4:2:0 ramp (Y4M; mpv loops it)."""
    luma = bytes(16 + (x * 219) // W for x in range(W)) * H
    with path.open('wb') as output:
        output.write(f'YUV4MPEG2 W{W} H{H} F24:1 Ip A1:1 C420jpeg\n'.encode())
        for _ in range(frames):
            output.write(b'FRAME\n' + luma + bytes([128]) * (W * H // 2))


@pytest.fixture
def mpv(tmp_path):
    from PySide6.QtWidgets import QApplication, QWidget
    from luxacris.backend import MpvBackend
    app = QApplication.instance() or QApplication([])
    foreground = Foreground()
    foreground.sample()
    widget = QWidget()
    widget.resize(640, 360)
    background_window(widget)
    widget.show()
    backend = MpvBackend()
    responses, changes, errors, events = {}, [], [], []
    backend.event.connect(lambda m: responses.update({m['request_id']: m}) if 'request_id' in m
                          else changes.append(m) if m.get('event') == 'property-change'
                          else events.append(m.get('event')))
    backend.error.connect(errors.append)

    # how long a wait gives mpv (seconds): 20, longer while a shader compiles cold for many seconds
    # (Double at 2x on Direct3D 11: ns.patience)
    limit = {'wait': 20}

    def wait(condition, timeout=None):
        deadline = time.monotonic() + (limit['wait'] if timeout is None else timeout)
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

    def settle(seconds=0.8):
        deadline = time.monotonic() + seconds
        wait(lambda: time.monotonic() > deadline)

    def load(path, at_most=1.2):
        """loadfile, then wait for its first frame: mpv's playback-restart (paused or not), plus a few
        vsyncs; never longer than the fixed `at_most` the tests used to wait."""
        events.clear()
        backend.command('loadfile', str(path))
        start = time.monotonic()

        def first_frame():          # a looping file's own restarts come before its successor's file-loaded
            return 'file-loaded' in events and 'playback-restart' in events[events.index('file-loaded'):]
        wait(lambda: first_frame() or time.monotonic() - start > at_most)
        settle(min(0.2, max(0.0, at_most - (time.monotonic() - start))))

    def resize(width, height):
        """Size the window to `width`×`height` physical pixels (osd-dimensions'
        unit), as close as the device pixel ratio allows; returns osd-dimensions.
        A window already at that size is not resized (nor waited for)."""
        ratio = widget.devicePixelRatio()
        if (widget.width(), widget.height()) == (round(width / ratio), round(height / ratio)):
            dims = query('osd-dimensions')
            if dims and (dims['w'], dims['h']) == (width, height):
                return dims
        best = None
        for dx in (0, -1, 1):
            for dy in (0, -1, 1):
                widget.resize(round(width / ratio) + dx, round(height / ratio) + dy)
                settle(0.5)
                dims = query('osd-dimensions')
                if (dims['w'], dims['h']) == (width, height):
                    return dims
                best = best or dims
        return best

    def state():
        """(Scaling, fresh pass descriptions) after the picture settled."""
        settle()
        params = query('video-params')
        crop = [query('video-out-params/crop-w'), query('video-out-params/crop-h')]
        scale = picture_status.scaling(params, crop, query('osd-dimensions'))
        return scale, [p.get('desc', '') for p in (query('vo-passes') or {}).get('fresh', [])]

    shrink = downscale.shader_file('bt.1886', SHADER_CACHE)
    sharp = sharpener.shader_file('medium', 'sdr', SHADER_CACHE)
    clip = tmp_path / 'ramp.y4m'
    make_clip(clip)
    backend.start(int(widget.winId()), web=False, extra=['--ao=null', '--loop-file=inf', '--hwdec=no'])
    wait(lambda: backend.connected or errors)
    assert not errors, errors
    for key, value in (('scale', 'ewa_lanczossharp'), ('cscale', 'ewa_lanczossharp'), ('dscale', 'mitchell'),
                       ('glsl-shaders', [str(shrink), str(sharp)])):
        backend.set(key, value)
    backend.command('loadfile', str(clip))
    wait(lambda: query('video-params'))
    ns = type('Mpv', (), {})()
    ns.backend, ns.query, ns.reply, ns.resize, ns.state, ns.settle, ns.changes, ns.load = (
        backend, query, reply, resize, state, settle, changes, load)

    def patience(seconds=20):
        limit['wait'] = seconds
    ns.patience = patience
    yield ns
    pid = backend.process.processId()
    backend.close()
    widget.close()
    app.processEvents()
    foreground.check(pid)


def scaling_passes(passes):
    """libplacebo's main scaling passes (the chroma pass says 'color decoding')."""
    return [p for p in passes if 'scaling (' in p and 'color decoding' not in p]


def downscale_passes(passes):
    return [p for p in passes if p.startswith('luxacris downscale')]


def loaded_downscale_ran(passes):
    """Downscale ran, and only passes of the file the player loads."""
    found = set(downscale_passes(passes))
    return bool(found) and found <= set(descriptions(downscale.shader_file('bt.1886', SHADER_CACHE)))


def test_rendered_rectangle_decides_which_scaler_runs(mpv):
    seen = {}
    for name, size in (('1:1', (W, H)), ('up', (W * 3 // 2, H * 3 // 2)), ('down', (W // 2, H // 2)),
                       ('pillarbox', (W * 2, H)), ('1:1 again', (W, H))):
        dims = mpv.resize(*size)
        scale, passes = mpv.state()
        seen[name] = scale
        # osd-dimensions is in physical pixels; the picture fills one axis of the window.
        assert scale.shown[0] + dims['ml'] + dims['mr'] == dims['w']
        assert scale.shown[1] + dims['mt'] + dims['mb'] == dims['h']
        # Sharpening and 4:2:0 chroma upsampling run at every size, 1:1 included.
        sharpen = [i for i, p in enumerate(passes) if 'luxacris sharpen' in p.lower()]
        assert sharpen, passes
        # Sharpening hooks OUTPUT: after the scaler's and Downscale's passes.
        later = [i for i, p in enumerate(passes) if p in scaling_passes(passes) + downscale_passes(passes)]
        assert all(i < sharpen[0] for i in later), (name, passes)
        assert any('color decoding' in p and 'upscaling (ewa_lanczossharp)' in p for p in passes), passes
        if scale.none:
            # libplacebo runs no scaling pass at 1:1 whatever scale/dscale say, and Downscale stays out.
            assert not scaling_passes(passes) and not downscale_passes(passes), (name, passes)
        elif scale.up:
            assert any('upscaling (ewa_lanczossharp)' in p for p in scaling_passes(passes)), (name, passes)
            assert not downscale_passes(passes), (name, passes)
        else:
            assert scale.down and scale.downscale_range
            # Downscale runs in mpv's dscale's place: no libplacebo scaling pass.
            assert loaded_downscale_ran(passes) and not scaling_passes(passes), (name, passes)
    assert seen['1:1'].none and seen['up'].up and seen['down'].down, seen
    assert seen['pillarbox'].none and seen['pillarbox'].shown == (W, H)    # the window's extra width is bars
    # osd-dimensions is observed by every player and arrives on resizes.
    assert any(change['name'] == 'osd-dimensions' for change in mpv.changes)


def test_crop_zoom_and_one_axis(mpv):
    mpv.resize(W // 2, H // 2)
    # video-crop: video-params keeps the coded size, video-out-params crop-w/h the shown rectangle,
    # and libplacebo (Downscale included) scales by the cropped rectangle: half the frame at half size is 1:1.
    mpv.backend.set('video-crop', f'{W // 2}x{H // 2}+{W // 4}+{H // 4}')
    scale, passes = mpv.state()
    assert mpv.query('video-params')['w'] == W and mpv.query('video-out-params/crop-w') == W // 2
    assert scale.source == (W // 2, H // 2) and scale.none
    assert not scaling_passes(passes) and not downscale_passes(passes), passes
    assert any(c['name'] == 'video-out-params/crop-w' and c.get('data') == W // 2 for c in mpv.changes)
    mpv.backend.set('video-crop', '')
    # Zoom pushes the margins below zero: the rendered size is still w - ml - mr.
    mpv.resize(W, H)
    mpv.backend.set('video-zoom', 1)
    scale, passes = mpv.state()
    assert mpv.query('osd-dimensions')['ml'] < 0 and scale.up and scale.shown[0] > mpv.query('osd-dimensions')['w']
    assert scaling_passes(passes) and not downscale_passes(passes), passes
    mpv.backend.set('video-zoom', 0)
    # A 4:3 override at full height shrinks one axis only: mpv's dscale, not Downscale.
    mpv.resize(W, H)
    mpv.backend.set('video-aspect-override', '4:3')
    scale, passes = mpv.state()
    assert scale.down and not scale.downscale_range
    assert any('downscaling (mitchell)' in p for p in scaling_passes(passes)) and not downscale_passes(passes), passes
    assert picture_status.rescale(scale, True).value == 'On · Mitchell (stretched one way)'
    # The same override in a taller window: narrower but taller than the source. libplacebo then
    # uses dscale (mitchell) for both axes, the growing one included: no ewa upscaling, no Downscale.
    mpv.resize(W * 15 // 16, H * 5 // 4)          # 1200×900 for a 960×720 (4:3) picture
    scale, passes = mpv.state()
    assert scale.mixed and scale.down and not scale.up, scale
    scalers = scaling_passes(passes)
    assert any('upscaling (mitchell)' in p for p in scalers), passes
    assert any('downscaling (mitchell)' in p for p in scalers), passes
    assert not any('ewa_lanczossharp' in p for p in scalers) and not downscale_passes(passes), passes
    assert picture_status.upscaling(scale, True).value == 'Mitchell · stretched one way'
    assert picture_status.rescale(scale, True).value == 'On · Mitchell (stretched one way)'
    mpv.backend.set('video-aspect-override', 'no')
    # Upscaling off and Compare scale with bilinear: plain sampling, no pass of its own.
    for key in ('scale', 'cscale'):
        mpv.backend.set(key, 'bilinear')
    mpv.resize(W * 3 // 2, H * 3 // 2)
    scale, passes = mpv.state()
    assert scale.up and not scaling_passes(passes) and not any('color decoding' in p and 'scaling' in p
                                                                for p in passes), passes


def test_tone_map_pass_names_curve_and_peaks(hdr_swapchain, mpv):
    """The I overlay's tone-mapping line reads libplacebo's pass: an HDR source on
    an SDR target is mapped (curve, source → target nits); on a PQ target above
    the source's peak there is no tone-map pass at all. Under display mapping
    (hint mode source) a manual peak below the source's still makes libplacebo
    map first; with the peak on auto it does not."""
    mpv.backend.command('vf', 'add', '@hdrtag:format:gamma=pq:primaries=bt.2020')
    # An SDR target wherever the window is (on an HDR monitor hint auto would give PQ).
    for key, value in (('tone-mapping', 'bt.2390'), ('hdr-compute-peak', 'no'), ('target-colorspace-hint', 'no')):
        mpv.backend.set(key, value)
    _, passes = mpv.state()
    target = mpv.query('video-target-params')
    running = picture_status.tone_pass(passes)
    assert target['gamma'] not in picture_status.OUTPUT_HDR and running is not None, passes
    assert running.curve == 'bt2390' and not running.dynamic and running.target == target['max-luma']
    assert running.source > running.target
    # Sharpening hooks OUTPUT: the displayed signal, after tone mapping.
    sharpen = next(i for i, p in enumerate(passes) if 'luxacris sharpen' in p.lower())
    assert sharpen > next(i for i, p in enumerate(passes) if picture_status._TONE_PASS.search(p)), passes
    mpv.backend.set('hdr-compute-peak', 'yes')
    _, passes = mpv.state()
    assert picture_status.tone_pass(passes).dynamic, passes
    for key, value in (('target-colorspace-hint', 'yes'), ('target-trc', 'pq'), ('target-prim', 'bt.2020'),
                       ('target-peak', 10000)):
        mpv.backend.set(key, value)
    _, passes = mpv.state()
    target, source = mpv.query('video-target-params'), mpv.query('video-out-params')
    keys = ('gamma', 'primaries', 'max-luma', 'min-luma', 'max-cll')
    seen = f"target {({k: target.get(k) for k in keys})} source {({k: source.get(k) for k in keys})} {passes}"
    running = picture_status.tone_pass(passes)
    line = picture_status.tone_line(source, target, 'player', 'BT.2390', passes=passes)
    # (the tag filter's output says mastered at 10000 nits) Nothing above the target's peak, so
    # nothing is compressed. On a real screen (Vulkan on the hidden desktop) the target can carry
    # the display's black level (0.01 nits against PQ's 1e-6): libplacebo then runs a pass that
    # keeps the peak and only moves the black point, and the status says exactly that.
    assert target['gamma'] == 'pq', seen
    if running is None:
        assert line == 'Tone mapping: not needed · 10000 nits fit the output', seen
    else:
        assert running.source == running.target == 10000 and target['min-luma'] > source['min-luma'], seen
        black = f"black level only ({picture_status._black(target['min-luma'])} nits)"
        if running.dynamic:     # a measured scene peak is this scene's, not the film's
            assert line == f'Tone mapping: player · BT.2390 · {black}', seen
        else:
            assert line == f'Tone mapping: player · {black} · 10000 nits fit the output', seen
    # Display mapping: the target carries the source's metadata ...
    mpv.backend.set('target-colorspace-hint-mode', 'source')
    mpv.backend.set('target-peak', 400)
    _, passes = mpv.state()
    running = picture_status.tone_pass(passes)
    assert running is not None and running.target == 400, passes
    target = mpv.query('video-target-params')
    line = picture_status.tone_line(mpv.query('video-out-params'), target, 'display', '', passes=passes)
    # the Output line gives the target's peak where it is the pass's: then 'the output' here (said once)
    end = 'nits → output' if picture_status.output_names(target, 400) else '→ 400 nits'
    assert line.startswith('Tone mapping: display · HDR10 metadata · player also maps ') and line.endswith(end), line
    mpv.backend.set('target-peak', 'auto')
    _, passes = mpv.state()
    target, source = mpv.query('video-target-params'), mpv.query('video-out-params')
    running = picture_status.tone_pass(passes)
    line = picture_status.tone_line(source, target, 'display', '', passes=passes)
    if running is None:
        assert line == 'Tone mapping: display · HDR10 metadata · source 10000 nits', (line, passes)
    else:   # the peak passes through; only the black point moves (as above)
        assert running.source <= running.target and target['min-luma'] > source['min-luma'], (target, passes)
        assert line.startswith('Tone mapping: display · HDR10 metadata · player adapts the black level only'), line


def test_osd_keeps_leading_spaces(mpv, tmp_path):
    """The I overlay indents its section lines with picture_status.INDENT."""
    from PySide6.QtGui import QImage
    mpv.resize(W, H)
    mpv.backend.set('brightness', -100)      # a black picture: the OSD text is the only light

    def left(text, name):
        mpv.backend.command('show-text', text, 10000)
        path = tmp_path / f'osd-{name}.png'
        mpv.settle(0.5)
        assert mpv.reply('screenshot-to-file', str(path), 'window').get('error') == 'success'
        image = QImage(str(path))
        return min(x for y in range(0, image.height() // 3, 2) for x in range(0, image.width() // 2)
                   if image.pixelColor(x, y).lightness() > 200)

    plain = left('Input: MKV', 'plain')
    assert left(picture_status.INDENT + 'Input: MKV', 'indent') > plain + 10


def checker_clip(path, interlaced=False, frames=4):
    """A 1280×720 3-pixel checkerboard (hard edges, where the light of scaling shows);
    `interlaced` tags its frames top field first."""
    row = lambda y: bytes((235 if ((x // 3) + (y // 3)) % 2 else 16) for x in range(W))
    luma = b''.join(row(y) for y in range(H))
    with path.open('wb') as output:
        output.write(f"YUV4MPEG2 W{W} H{H} F24:1 {'It' if interlaced else 'Ip'} A1:1 C420jpeg\n".encode())
        for _ in range(frames):
            output.write(b'FRAME\n' + luma + bytes([128]) * (W * H // 2))


def test_scaling_light_is_what_picture_status_says(mpv, tmp_path):
    """picture_status.scaling_light, pinned by pixels: turning mpv's option off changes
    the rendered picture exactly where the I overlay says it applies. SDR: linear-light
    downscaling, sigmoid upscaling (bilinear too, here: a Lanczos chroma pass). PQ: linear-light
    downscaling (the float intermediate), no sigmoid. mpv applies a change of
    these options at the next file, so every picture is a fresh load."""
    from PySide6.QtGui import QImage
    clip = tmp_path / 'checker.y4m'
    checker_clip(clip)
    mpv.backend.set('glsl-shaders', [])             # libplacebo's own scalers
    count = iter(range(100))

    def picture(hdr, size, scaler, option, value):
        for key, setting in (('scale', scaler), ('linear-downscaling', 'yes'), ('sigmoid-upscaling', 'yes'),
                             (option, value)):
            mpv.backend.set(key, setting)
        mpv.backend.command('vf', 'clr', '')
        if hdr:
            mpv.backend.command('vf', 'add', '@hdrtag:format:gamma=pq:primaries=bt.2020')
        mpv.load(clip)
        assert mpv.resize(*size)['w'] == size[0]
        scale, _ = mpv.state()
        assert (mpv.query('video-out-params')['gamma'] == 'pq') is hdr
        path = tmp_path / f'{next(count)}.png'
        assert mpv.reply('screenshot-to-file', str(path), 'window').get('error') == 'success'
        image = QImage(str(path))
        assert (image.width(), image.height()) == size
        return scale, bytes(image.constBits())

    for hdr, scaler in ((False, 'ewa_lanczossharp'), (False, 'bilinear'), (True, 'ewa_lanczossharp')):
        for size, option in (((640, 360), 'linear-downscaling'), ((1920, 1080), 'sigmoid-upscaling')):
            scale, on = picture(hdr, size, scaler, option, 'yes')
            off = picture(hdr, size, scaler, option, 'no')[1]
            # the fixture's Lanczos chroma with no shader forces a main-scaler pass, so
            # sigmoid runs with bilinear too (sigmoid_rule; test_overlay_audit_mpv has the rest)
            sigmoid = picture_status.sigmoid_rule(scaler, mpv.query('cscale'), True, set())
            light = picture_status.scaling_light(scale, hdr, sigmoid)
            expected = light == ('linear light' if option == 'linear-downscaling' else 'sigmoid')
            assert (on != off) is expected, (hdr, scaler, option, light)
    mpv.backend.command('vf', 'clr', '')


def test_auto_deinterlacing_runs_for_interlaced_frames_only(mpv, tmp_path):
    """deinterlace=auto (the default choice) deinterlaces a clip whose frames are
    marked interlaced and leaves a progressive one alone; deinterlace-active says which."""
    for interlaced in (True, False):
        clip = tmp_path / f'checker-{interlaced}.y4m'
        checker_clip(clip, interlaced)
        mpv.backend.set('deinterlace', 'auto')
        mpv.load(clip, at_most=1.5)
        assert mpv.query('deinterlace-active') is interlaced
    mpv.backend.set('deinterlace', 'no')
    mpv.settle(0.8)
    assert mpv.query('deinterlace-active') is False


def test_the_doubler_runs_where_picture_status_says(mpv):
    """Rescale's chain as the player stacks it: Double (LUMA, Double Movie), Upscale and
    the downscaler. The doubler runs only while both axes grow by more than its ACTIVATE
    (1.6). It doubles the luma plane; above 2× Upscale enlarges the doubled picture on, below
    2× the downscaler takes it down, and at exactly 2× nothing scales after it. At or below
    1.6× Upscale enlarges the source alone. This is what
    picture_status.doubled(), after_doubler() and Scaling.doubles say."""
    from luxacris import doubler, upscale
    if not doubler.shipped('clean'):
        pytest.skip('Double Movie weights are not in this build')
    shader = doubler.shader_file(doubler.VideoFormat(W, H, 8), 'clean', SHADER_CACHE)
    enlarger = upscale.shader_file(SHADER_CACHE)
    shrink = downscale.shader_file('bt.1886', SHADER_CACHE)
    mpv.backend.set('glsl-shaders', [str(shader), str(enlarger), str(shrink)])

    def dbl(passes):
        return [p for p in passes if p.startswith('DBL ')]

    def ups(passes):
        return [p for p in passes if p.startswith('luxacris upscale')]
    mpv.resize(W * 2, H * 2)
    deadline = time.monotonic() + 300            # the first use compiles (FXC on Direct3D 11; slower beside CPU jobs)
    while time.monotonic() < deadline:
        try:
            if dbl(mpv.state()[1]):
                break
        except AssertionError:      # mpv answers after the compile
            pass
    else:
        raise AssertionError('Double never ran at 2x in 300 s')
    for name, size in (('3x', (W * 3, H * 3)), ('2x', (W * 2, H * 2)), ('1.7x', (W * 17 // 10, H * 17 // 10)),
                       ('1.5x', (W * 3 // 2, H * 3 // 2)), ('1.1x', (W * 11 // 10, H * 11 // 10)), ('1:1', (W, H))):
        mpv.resize(*size)
        scale, passes = mpv.state()
        assert scale.doubles == bool(dbl(passes)), (name, scale, passes)
        if not scale.doubles:
            assert bool(ups(passes)) == scale.up and not downscale_passes(passes), (name, passes)
            assert picture_status.rescale(scale, True).value == ('On · Upscale' if scale.up
                                                                 else 'On · Not needed (1:1)'), name
            continue
        after = picture_status.doubled(scale)
        # the doubler's passes come before every scaler, Upscale and the downscaler
        first = min(i for i, p in enumerate(passes) if p.startswith('DBL '))
        later = [i for i, p in enumerate(passes) if p in scaling_passes(passes) + downscale_passes(passes) + ups(passes)]
        assert all(i > first for i in later), (name, passes)
        if after.none:
            assert not scaling_passes(passes) and not downscale_passes(passes) and not ups(passes), (name, passes)
        elif after.up:      # picture_status.after_doubler: Upscale enlarges the doubled picture on
            assert picture_status.after_doubler(after, '').endswith('· Upscale'), name
            assert ups(passes) and not downscale_passes(passes), (name, passes)
        else:
            assert after.down and after.downscale_range and loaded_downscale_ran(passes), (name, after, passes)
            assert not ups(passes), (name, passes)


def test_rca_chroma_is_guided_by_source_luma_beside_the_doubler(mpv):
    """Artifact removal and Double together. libplacebo hooks the planes in order,
    so the doubler (LUMA) runs before RCA's chroma net (CHROMA), and LUMA is doubled by then.
    The chroma net therefore reads its guide from RCA_GUIDE, a copy of the restored luma
    saved by the 'RCA Y guide' pass before the doubler runs."""
    from luxacris import doubler, rca
    if not doubler.shipped('clean'):
        pytest.skip('Double Movie weights are not in this build')
    fmt = rca.video_format({'w': W, 'h': H, 'pixelformat': 'yuv420p', 'gamma': 'bt.1886'})
    restorer = rca.shader_file(fmt, 'detail', SHADER_CACHE)
    shader = doubler.shader_file(doubler.VideoFormat(W, H, 8), 'clean', SHADER_CACHE)
    mpv.backend.set('glsl-shaders', [str(restorer), str(shader)])
    mpv.resize(W * 2, H * 2)
    deadline = time.monotonic() + 300            # first use compiles (FXC on Direct3D 11)
    passes = []
    while time.monotonic() < deadline:
        try:
            passes = mpv.state()[1]
            if any(p.startswith('DBL ') for p in passes) and any(p.startswith('RCA C') for p in passes):
                break
        except AssertionError:
            pass
    else:
        raise AssertionError(f'Double and Restore did not both run in 300 s: {passes}')
    first_dbl = min(i for i, p in enumerate(passes) if p.startswith('DBL '))
    luma = [i for i, p in enumerate(passes) if p.startswith('RCA Y')]
    chroma = [i for i, p in enumerate(passes) if p.startswith('RCA C')]
    assert passes[max(luma)].startswith('RCA Y guide') and max(luma) < first_dbl < min(chroma), passes
    assert len(chroma) == len(rca.shader.load_weights(rca.shader.CHROMA_NET)['W']), passes


def test_rca_luma_steps_aside_only_where_the_streaming_doubler_runs(mpv, tmp_path):
    """Model B restores and doubles luma in one network. Where it runs (both axes grow by
    more than 1.6x), RCA's luma net is off by its //!WHEN (the negated doubler condition);
    below that, RCA restores luma as usual. The guide copy and the chroma net always run.
    A stand-in network (tests/doubler_nets/streamed.json) plays model B."""
    import json
    from pathlib import Path
    from luxacris import doubler, rca
    from luxacris.doubler import shader as dshader
    fmt = rca.video_format({'w': W, 'h': H, 'pixelformat': 'yuv420p', 'gamma': 'bt.1886'})
    restorer = rca.shader_file(fmt, 'compressed', SHADER_CACHE, doubler.runs_when())
    d = json.loads((Path(__file__).parent / 'doubler_nets' / 'streamed.json').read_text())
    shader = tmp_path / 'double-streamed-test.glsl'
    shader.write_text(dshader.generate_net(d, W, H, 8, sigma=3.0), encoding='utf-8')
    mpv.backend.set('glsl-shaders', [str(restorer), str(shader)])

    def runs(size, want_dbl):
        mpv.resize(*size)
        deadline = time.monotonic() + 300              # first use compiles (FXC on Direct3D 11)
        passes = []
        while time.monotonic() < deadline:
            try:
                passes = mpv.state()[1]
                if any(p.startswith('RCA C') for p in passes) and want_dbl == any(p.startswith('DBL ') for p in passes):
                    break
            except AssertionError:
                pass
        return passes
    passes = runs((W * 2, H * 2), True)
    assert any(p.startswith('DBL ') for p in passes), passes
    assert [p for p in passes if p.startswith('RCA Y')] == ['RCA Y guide'], passes
    assert any(p.startswith('RCA C') for p in passes), passes
    passes = runs((W * 11 // 10, H * 11 // 10), False)
    assert not any(p.startswith('DBL ') for p in passes), passes
    luma = [p for p in passes if p.startswith('RCA Y')]
    assert len(luma) == len(rca.shader.load_weights(rca.shader.LUMA_NET)['W']) + 1, passes
