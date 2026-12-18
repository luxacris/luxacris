# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Motion in a real mpv (vo=gpu-next) on Direct3D 11 and Vulkan. Run with LUXACRIS_INTEGRATION=1 on Windows.

A panning texture plays paused in an off-screen, non-activating Qt widget and is stepped frame by
frame with the shown phase forced (motion_t): Motion's shader compiles and runs on both APIs, its
picture halfway between two frames is close to the true halfway picture (far closer than a blend of
the two), and at phase 1 it is the frame itself; across a camera cut every phase shows the old shot's
last frame, and a dissolve keeps its pictures between frames. HDR video on the SDR output: on the
screen (PrintWindow) the pictures between frames are as bright as the frames, and mpv's screenshot, a
render for another target, shows the frame itself; rendered for the screen's own target (the player's PNG as
shown) it shows what the screen does. Held frames (stepped, the phase forced): grainy film
moving unevenly and film after a still start keep their pictures between frames; animation drawn on
twos is held. Then, playing on the display's real refreshes (a clip
whose frames alternate between two greys, read with PrintWindow from the off-screen window): Off shows
only the frames; Smooth a picture between two frames on all but about one refresh in each frame's;
Partial pictures between frames too, some of them ones Smooth never shows; Remove judder, where the
display is not a whole multiple of the video, a picture between frames on few refreshes (the film
look stays); with fewer pictures a second (2 or 3 refreshes per picture) each picture stays that long, and
30 fps on 120 Hz at 60 a second shows its pictures at the same places in every frame; those pictures reach the
screen later than at the display's rate by half their hold (what the player adds to the sound's delay). Frames
faster than the refreshes (1.25 a refresh, both APIs): a pan moves unevenly with mpv's skipping and evenly with
both forms of Smooth using every frame, with no more late, mistimed or dropped frames; the player takes the form
the rule says (the full one at 1920x1080, the lighter one above), presents at 1920x1080 with no late or mistimed
frame and no drops beyond mpv's skips, and Fit to this GPU's readings step the full form to the lighter one; the
frames mpv skips reach Motion from hardware decoding (NV12, P010) in their colours and places, also behind a stage
that changes the planes' sizes. The foreground window is sampled throughout.
"""
import ctypes
import math
import random
import time
from ctypes import wintypes

import pytest

import kept_clips
from conftest import background_window
from luxacris import motion
from luxacris.config import SHADER_FAILURE
from test_display_output_mpv import Foreground, pytestmark  # noqa: F401

W, H = 640, 360
STEP = 6            # pixels the texture moves per frame; the truth halfway moves half of it
FRAMES = 5
CUT_FRAMES, CUT_AT = 8, 4    # the cut clip: frames, and the first frame of its second shot
EDGE = 24           # pixels left out at the borders (the texture enters there)


def texture(width, height, seed=7):
    """Smooth value noise, 8-bit, row-major."""
    rng = random.Random(seed)
    cell = 8
    gw, gh = width // cell + 2, height // cell + 2
    grid = [[rng.randint(30, 225) for _ in range(gw)] for _ in range(gh)]
    out = bytearray(width * height)
    for y in range(height):
        gy, fy = divmod(y / cell, 1)
        gy = int(gy)
        sy = fy * fy * (3 - 2 * fy)
        r0, r1 = grid[gy], grid[gy + 1]
        for x in range(width):
            gx, fx = divmod(x / cell, 1)
            gx = int(gx)
            sx = fx * fx * (3 - 2 * fx)
            top = r0[gx] + (r0[gx + 1] - r0[gx]) * sx
            bottom = r1[gx] + (r1[gx + 1] - r1[gx]) * sx
            out[y * width + x] = int(top + (bottom - top) * sy + 0.5)
    return bytes(out)


def crop(base, width, x0):
    return b''.join(base[y * width + x0:y * width + x0 + W] for y in range(H))


def make_clip():
    """The clip of FRAMES input frames (every STEP pixels), the frames, and the truth halfway between each pair."""
    width = W + STEP * FRAMES
    base = texture(width, H)
    frames = [crop(base, width, STEP * k) for k in range(FRAMES)]
    halves = [crop(base, width, STEP * k + STEP // 2) for k in range(FRAMES - 1)]
    return write_y4m('pan', frames), frames, halves


def psnr(a, b):
    total = n = 0
    for y in range(EDGE, H - EDGE):
        row = y * W
        for x in range(EDGE, W - EDGE):
            d = a[row + x] - b[row + x]
            total += d * d
            n += 1
    return 99.0 if total == 0 else 10 * math.log10(255 ** 2 * n / total)


def stepped_y4m(frames, fps):
    """`frames` (W x H, 8-bit) at `fps`, 4:4:4 with neutral chroma, full range: a recipe of kept_clips.y4m."""
    chroma = bytes([128]) * (W * H)
    return (f'YUV4MPEG2 W{W} H{H} F{fps}:1 Ip A1:1 C444 XCOLORRANGE=FULL\n', len(frames),
            lambda k: frames[k] + chroma + chroma)


def write_y4m(name, frames, fps=24):
    """The kept clip of `frames` at `fps` (stepped_y4m)."""
    return kept_clips.y4m(name, stepped_y4m, frames, fps)


def make_cut_clip():
    """A pan of one texture, then a cut to a pan of a second texture of the same kind: frames
    0 .. CUT_AT - 1 of the first shot, then the second up to CUT_FRAMES. -> (clip, frames, halves)"""
    width = W + STEP * CUT_FRAMES
    shots = texture(width, H, seed=7), texture(width, H, seed=11)
    frames = [crop(shots[k >= CUT_AT], width, STEP * k) for k in range(CUT_FRAMES)]
    halves = [crop(shots[k >= CUT_AT], width, STEP * (k - 1) + STEP // 2) for k in range(1, CUT_FRAMES)]
    return write_y4m('cut', frames), frames, halves


def make_dissolve_clip(steps=12):
    """A still picture dissolving into another over `steps` frames (half a second at 24 fps). -> (clip, frames,
    halves)"""
    a, b = texture(W, H, seed=7), texture(W, H, seed=11)
    frames = [bytes(round(x + (y - x) * k / steps) for x, y in zip(a, b)) for k in range(steps + 1)]
    halves = [bytes(round(x + (y - x) * (k - 0.5) / steps) for x, y in zip(a, b)) for k in range(1, steps + 1)]
    return write_y4m('dissolve', frames), frames, halves


def stepped_pictures(api, tmp_path, clip, phases, frames, extra=(), screens=None, stepped_shader=False, step=1,
                     faster=0, fps=24.0, shot_options=None, size=(W, H)):
    """The pictures Motion shows at each forced phase, frame by frame from the first, with no
    foreground change: {phase: [picture per frame]}, from mpv's window screenshots (each a render of the
    frame shown, after the screen's). `extra`: more mpv options; `screens`, a dict: filled the same way
    with the window's own pictures (PrintWindow), what the screen shows. `stepped_shader`: the shader for
    fewer pictures a second (`stepped`), at `step`. `faster`: the form for frames faster than the
    refreshes, for a clip at `fps` on 120 Hz. `shot_options`: {option: value} each screenshot renders with, of
    its own (mpv 0023), as the player's shots carry them. `size`: output dimensions."""
    from PySide6.QtGui import QImage
    from PySide6.QtWidgets import QApplication, QWidget
    from luxacris.backend import MpvBackend
    app = QApplication.instance() or QApplication([])
    width, height = size
    foreground = Foreground()
    foreground.sample()
    host = QWidget()
    background_window(host)
    ratio = host.devicePixelRatio()
    host.resize(round(W / ratio), round(H / ratio))
    # Windows limits a top-level window to the work area. A video child can have the full output size.
    widget = host if size == (W, H) else QWidget(host)
    host.show()
    backend = MpvBackend()
    responses, events, errors, log = {}, [], [], []
    backend.event.connect(lambda m: responses.update({m['request_id']: m}) if 'request_id' in m
                          else events.append(m.get('event')))
    backend.error.connect(errors.append)
    backend.diagnostic.connect(log.append)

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

    def settle(seconds):
        deadline = time.monotonic() + seconds
        wait(lambda: time.monotonic() > deadline)

    def shot(name):
        path = tmp_path / name
        answer = reply('screenshot-to-file', str(path), 'window', *((shot_options,) if shot_options else ()))
        assert answer.get('error') == 'success', answer
        image = QImage(str(path)).convertToFormat(QImage.Format.Format_Grayscale8)
        assert (image.width(), image.height()) == (width, height)
        line = image.bytesPerLine()
        data = bytes(image.constBits())
        return b''.join(data[y * line:y * line + width] for y in range(height))

    hwnd = int(widget.winId())
    if widget is not host:
        size_video_child(hwnd, width, height)
    backend.start(hwnd, web=False,
                  extra=['--ao=null', '--hwdec=no', '--pause', '--dither-depth=no', f'--gpu-api={api}', *extra])
    try:
        wait(lambda: backend.connected or errors)
        assert not errors, errors
        dims = None
        for _ in range(50):
            dims = query('osd-dimensions')
            if dims and (dims['w'], dims['h']) == (width, height):
                break
            settle(0.1)
        assert (dims['w'], dims['h']) == (width, height), dims
        shader = motion.shader_file(width, height, 'sdr', tmp_path, stepped=stepped_shader, faster=faster)
        results = {}
        for n, phase in enumerate(phases):
            opts = dict(motion.shader_opts('smooth', 120.0, fps, step=step, faster=bool(faster)),
                        motion_t=repr(phase))
            reply('set_property', 'glsl-shader-opts', opts)
            reply('set_property', 'glsl-shaders', [str(shader)])
            reply('set_property', 'video-sync', 'display-resample')
            events.clear()
            backend.command('loadfile', str(clip))
            wait(lambda: 'playback-restart' in events)
            settle(0.4)
            if screens is not None:
                screens[phase] = [window_picture(hwnd, size)]
            pictures = [shot(f'{clip.stem}-{phase}-0.png')]
            for k in range(1, frames):
                before = query('estimated-frame-number')
                reply('frame-step')
                wait(lambda: query('estimated-frame-number') != before)
                settle(0.3)
                if screens is not None:
                    screens[phase].append(window_picture(hwnd, size))
                pictures.append(shot(f'{clip.stem}-{phase}-{k}.png'))
            results[phase] = pictures
            if faster or n == len(phases) - 1:
                live = query('vo-passes') or {}
                active = [p.get('desc', '') for kind in ('fresh', 'redraw') for p in live.get(kind, [])]
                seen = [d for d in active if d.startswith('luxacris motion')]
                assert seen, active
                if faster:
                    expected = [s.removeprefix('//!DESC ') for s in shader.read_text(encoding='utf-8').splitlines()
                                if s.startswith('//!DESC luxacris motion')]
                    assert seen in (expected, expected * 2), seen
        failures = [line for line in log if any(marker in line.lower() for marker in
                                                (*SHADER_FAILURE, 'validation failed:'))]
        assert not failures, failures
        return results
    finally:
        pid = backend.process.processId() if backend.process else 0
        backend.close()
        host.close()
        app.processEvents()
        foreground.check(pid)


@pytest.mark.parametrize('api', ['d3d11', 'vulkan'])
def test_motion_runs_and_shows_the_picture_between_frames(api, tmp_path):
    clip, frames, halves = make_clip()
    results = stepped_pictures(api, tmp_path, clip, (1.0, 0.5), FRAMES)
    for k in range(FRAMES):
        assert psnr(results[1.0][k], frames[k]) > 45, k            # phase 1: the frame itself
    for k in range(1, FRAMES):
        blend = bytes((a + b + 1) // 2 for a, b in zip(frames[k - 1], frames[k]))
        ours, mixed = psnr(results[0.5][k], halves[k - 1]), psnr(blend, halves[k - 1])
        assert ours > 35 and ours > mixed + 6, (k, ours, mixed)


@pytest.mark.parametrize('api', ['d3d11', 'vulkan'])
@pytest.mark.parametrize('stepped', [False, True])
def test_the_halfway_picture_of_a_pan_at_4k(api, stepped, tmp_path):
    """At 4K, check the same pan against the known motion of the texture on both renderers."""
    scale = 6
    width, height = W * scale, H * scale
    clip, frames, halves = make_clip()
    pictures = stepped_pictures(api, tmp_path, clip, (1.0, 0.5), FRAMES, stepped_shader=stepped,
                                size=(width, height))

    def centres(picture):
        # The four pixels around each source pixel's centre. Together they sample even and odd rows and columns.
        assert len(picture) == width * height
        for dy in (2, 3):
            for dx in (2, 3):
                yield b''.join(picture[y * width + dx:(y + 1) * width:scale] for y in range(dy, height, scale))

    for k in range(FRAMES):
        for shown in centres(pictures[1.0][k]):
            assert psnr(shown, frames[k]) > 35, k
        if k:
            blend = bytes((a + b + 1) // 2 for a, b in zip(frames[k - 1], frames[k]))
            mixed = psnr(blend, halves[k - 1])
            for shown in centres(pictures[0.5][k]):
                ours = psnr(shown, halves[k - 1])
                assert ours > 35 and ours > mixed + 6, (k, ours, mixed)


@pytest.mark.parametrize('api', ['d3d11', 'vulkan'])
def test_the_stepped_shader_at_one_refresh_a_picture_shows_what_the_other_does(api, tmp_path):
    """The shader for fewer pictures a second compiles and runs on both renderers, and at one refresh per picture
    shows the same pictures as the shader for the display's own rate."""
    clip = make_clip()[0]
    plain = stepped_pictures(api, tmp_path, clip, (1.0, 0.5), FRAMES)
    stepped = stepped_pictures(api, tmp_path, clip, (1.0, 0.5), FRAMES, stepped_shader=True)
    for phase in (1.0, 0.5):
        for k in range(FRAMES):
            assert psnr(stepped[phase][k], plain[phase][k]) > 60, (phase, k)


GREYS = 12                  # the grey clip's frames: a picture's grey says which frame it is


def grey_clip(fps):
    """The clip of frames of one grey each, 16 levels apart: frame k is 24 + 16 k."""
    return write_y4m('greys', [bytes([24 + 16 * k]) * (W * H) for k in range(GREYS)], fps=fps)


def frame_of(picture):
    return round((sum(picture) / len(picture) - 24) / 16)


@pytest.mark.parametrize('api', ['d3d11', 'vulkan'])
@pytest.mark.parametrize('fps, form', [(300, motion.OVER2), (420, motion.OVER3)])
def test_rendering_again_through_the_last_frame_shows_no_frame_ahead(api, tmp_path, fps, form):
    """A repeated render at phase 0 shows the frame before or the frame itself, including when
    there are no more frames ahead. At phase 1 each picture must show the frame itself."""
    clip = grey_clip(fps)
    results = stepped_pictures(api, tmp_path, clip, (0.0, 1.0), GREYS, faster=form, fps=float(fps))
    assert [frame_of(picture) for picture in results[1.0]] == list(range(GREYS))
    shown = [frame_of(picture) for picture in results[0.0]]
    assert all(k - 1 <= f <= k for k, f in enumerate(shown)), shown


@pytest.mark.parametrize('api', ['d3d11', 'vulkan'])
def test_a_cut_shows_the_old_shot_until_the_new_one_and_nothing_made_up(api, tmp_path):
    """Across the cut every phase shows the old shot's last frame (as a player without Motion does
    until the new shot's first frame is due); inside both shots the pictures between frames stay."""
    clip, frames, halves = make_cut_clip()
    phases = (1.0, 0.2, 0.5, 0.8)
    results = stepped_pictures(api, tmp_path, clip, phases, CUT_FRAMES)
    for k in range(CUT_FRAMES):
        assert psnr(results[1.0][k], frames[k]) > 45, k
    for phase in phases[1:]:
        old, new = psnr(results[phase][CUT_AT], frames[CUT_AT - 1]), psnr(results[phase][CUT_AT], frames[CUT_AT])
        assert old > 45, (phase, old, new)
    for k in range(1, CUT_FRAMES):
        if k == CUT_AT:
            continue
        blend = bytes((a + b + 1) // 2 for a, b in zip(frames[k - 1], frames[k]))
        ours, mixed = psnr(results[0.5][k], halves[k - 1]), psnr(blend, halves[k - 1])
        assert ours > 35 and ours > mixed + 6, (k, ours, mixed)


@pytest.mark.parametrize('api', ['d3d11', 'vulkan'])
def test_hdr_video_on_an_sdr_output(api, tmp_path):
    """HDR (PQ) video tone-mapped to an SDR output. On the screen (the window's own picture) the
    picture between two frames is made, and its mean level is the mean of its two frames'. mpv's
    screenshot is a render for a target other than the screen's: there Motion shows the frame itself
    (on the screen nothing changes)."""
    clip, frames, _ = make_clip()
    screens = {}
    shots = stepped_pictures(api, tmp_path, clip, (1.0, 0.5), FRAMES,
                             extra=('--vf=format=gamma=pq:primaries=bt.2020',), screens=screens)
    level = lambda picture: sum(picture) / len(picture)
    for k in range(FRAMES):
        # the precondition: the screenshot's target is not the screen's
        assert psnr(shots[1.0][k], screens[1.0][k]) < 45, k
    for k in range(1, FRAMES):
        before, after, ours = screens[1.0][k - 1], screens[1.0][k], screens[0.5][k]
        assert psnr(ours, before) < 40 and psnr(ours, after) < 40, k
        assert abs(level(ours) - 0.5 * (level(before) + level(after))) < 0.25, k
        assert psnr(shots[0.5][k], shots[1.0][k]) > 45, k


@pytest.mark.parametrize('api', ['d3d11', 'vulkan'])
def test_hdr_video_shot_for_the_screens_own_target(api, tmp_path):
    """HDR (PQ) video on the SDR output, its screenshot rendered for the screen's own target (mpv's SDR target on
    a Windows SDR desktop, gamma 2.2 and BT.709, the shot's own options as the player's PNG as shown carries them):
    the shot is the screen's picture, the picture between frames included."""
    clip = make_clip()[0]
    screens = {}
    shots = stepped_pictures(api, tmp_path, clip, (1.0, 0.5), FRAMES,
                             extra=('--vf=format=gamma=pq:primaries=bt.2020',), screens=screens,
                             shot_options={'target-trc': 'gamma2.2', 'target-prim': 'bt.709'})
    for phase in (1.0, 0.5):
        for k in range(FRAMES):
            assert psnr(shots[phase][k], screens[phase][k]) > 50, (phase, k)
    for k in range(1, FRAMES):
        assert psnr(shots[0.5][k], shots[1.0][k]) < 40, k          # not the frame itself


@pytest.mark.parametrize('api', ['d3d11', 'vulkan'])
def test_a_shot_with_options_of_its_own_is_the_screens_picture(api, tmp_path):
    """A screenshot with options of its own whose shader list is the window's (mpv 0023, as the player's shots
    carry their list) shows what the screen shows, the picture between frames included, frame by frame."""
    clip = make_clip()[0]
    screens = {}
    shader = motion.shader_file(W, H, 'sdr', tmp_path)
    shots = stepped_pictures(api, tmp_path, clip, (1.0, 0.5), FRAMES, screens=screens,
                             shot_options={'glsl-shaders': [str(shader)]})
    for phase in (1.0, 0.5):
        for k in range(FRAMES):
            assert psnr(shots[phase][k], screens[phase][k]) > 50, (phase, k)
    for k in range(1, FRAMES):
        assert psnr(shots[0.5][k], shots[1.0][k]) < 40, k          # not the frame itself


@pytest.mark.parametrize('api', ['vulkan'])
def test_a_dissolve_is_not_a_cut(api, tmp_path):
    """A half-second dissolve keeps its pictures between frames: halfway between two of its frames
    Motion shows the dissolve's own halfway picture, neither neighbour."""
    clip, frames, halves = make_dissolve_clip()
    results = stepped_pictures(api, tmp_path, clip, (0.5,), len(frames))
    for k in range(1, len(frames)):
        ours = psnr(results[0.5][k], halves[k - 1])
        near = max(psnr(frames[k - 1], halves[k - 1]), psnr(frames[k], halves[k - 1]))
        assert ours > near + 6, (k, ours, near)


# ---------------------------------------------------------------- held frames
SIDE = 96           # a bright square moving over a still, darker texture


def make_square_clip(name, steps, grain=0, seed=3):
    """A bright square moving right by steps[k - 1] pixels into frame k (0: the frame repeats) over a still
    darker texture; `grain`: every frame gets its own uniform noise of up to that many codes. -> (clip, frames)"""
    frames = square_frames(steps, grain, seed)
    return write_y4m(name, frames), frames


def make_square_cut_clip(name, before, after):
    """make_square_clip's square over its texture for the steps `before`, then a cut to the square back at its
    start over another texture for the steps `after`. -> (clip, frames)"""
    frames = square_frames(before) + square_frames(after, texture_seed=9)
    return write_y4m(name, frames), frames


def square_frames(steps, grain=0, seed=3, texture_seed=5):
    rng = random.Random(seed)
    base = bytes(30 + v * 90 // 255 for v in texture(W, H, seed=texture_seed))
    frames, x = [], EDGE + 8
    for k in range(len(steps) + 1):
        if k:
            x += steps[k - 1]
        rows = bytearray(base)
        for y in range(H // 2 - SIDE // 2, H // 2 + SIDE // 2):
            rows[y * W + x:y * W + x + SIDE] = bytes([200]) * SIDE
        if grain:
            rows = bytearray(min(255, max(0, v + rng.randint(-grain, grain))) for v in rows)
        frames.append(bytes(rows))
    return frames


def held(results, frames):
    """Per frame k >= 1: Smooth shows frame k - 1 itself halfway to frame k (a held frame)."""
    return [psnr(results[0.5][k], frames[k - 1]) > 45 for k in range(1, len(frames))]


@pytest.mark.parametrize('api', ['vulkan'])
def test_grainy_film_moving_unevenly_is_never_shown_as_held_frames(api, tmp_path):
    """Grainy film whose motion is slow and uneven (a step of 10 pixels, then of 2, and so on), 2.5 s of it:
    every picture halfway between two of its frames is a new one, never the earlier frame held."""
    steps = [10, 2] * 30
    clip, frames = make_square_clip('grainy', steps, grain=6)
    results = stepped_pictures(api, tmp_path, clip, (0.5,), len(frames))
    assert not any(held(results, frames)), held(results, frames)


@pytest.mark.parametrize('api', ['vulkan'])
def test_after_a_still_start_moving_film_is_not_shown_as_held_frames(api, tmp_path):
    """A clip that starts on 20 repeats of its first frame, then pans with one repeated frame early on:
    once it moves, every picture halfway between two different frames is a new one."""
    steps = [0] * 20 + [6, 6, 6, 0] + [6] * 12
    clip, frames = make_square_clip('still-start', steps)
    results = stepped_pictures(api, tmp_path, clip, (0.5,), len(frames))
    shown = held(results, frames)
    moving = [k for k in range(1, len(frames)) if steps[k - 1]]
    assert not any(shown[k - 1] for k in moving), [k for k in moving if shown[k - 1]]


@pytest.mark.parametrize('api', ['vulkan'])
def test_drawn_animation_on_twos_is_still_held(api, tmp_path):
    """Animation drawn on twos (each drawing shown for two frames, exact repeats), 2.5 s of it: from 2 s
    after the start Smooth holds every drawing instead of making pictures between them."""
    steps = [12, 0] * 30
    clip, frames = make_square_clip('twos', steps)
    results = stepped_pictures(api, tmp_path, clip, (0.5,), len(frames))
    shown = held(results, frames)
    assert all(shown[48:]), shown


@pytest.mark.parametrize('api', ['vulkan'])
def test_after_a_cut_into_a_shot_that_starts_still_moving_film_is_not_shown_as_held_frames(api, tmp_path):
    """2 s of a still shot, a cut, then a shot whose first frame repeats twice before it moves: once it moves,
    every picture halfway between two of its frames is a new one."""
    before, after = [0] * 48, [0, 0] + [8] * 16
    clip, frames = make_square_cut_clip('cut-still', before, after)
    results = stepped_pictures(api, tmp_path, clip, (0.5,), len(frames))
    shown = held(results, frames)
    steps = before + [None] + after         # per frame pair; None: the cut
    moving = [k for k in range(1, len(frames)) if steps[k - 1]]
    assert len(moving) == 16 and not any(shown[k - 1] for k in moving), [k for k in moving if shown[k - 1]]


@pytest.mark.parametrize('api', ['vulkan'])
def test_drawn_animation_on_twos_is_still_held_across_a_cut(api, tmp_path):
    """Animation on twos, a cut to another shot on twos: from 2 s after the start Smooth holds every drawing,
    through the cut and after it."""
    before, after = [12, 0] * 30, [0, 12] * 10
    clip, frames = make_square_cut_clip('twos-cut', before, after)
    results = stepped_pictures(api, tmp_path, clip, (0.5,), len(frames))
    shown = held(results, frames)
    assert len(shown) == 81 and all(shown[48:]), shown


# ---------------------------------------------------------------- timing on the real refreshes
LO, HI = 60, 190      # a flat clip whose frames alternate between two grey levels
TW, TH = 320, 180
user32, gdi32 = ctypes.WinDLL('user32'), ctypes.WinDLL('gdi32')
HND = wintypes.HANDLE
user32.GetDC.restype = HND
user32.GetDC.argtypes = [wintypes.HWND]
user32.ReleaseDC.argtypes = [wintypes.HWND, HND]
user32.PrintWindow.argtypes = [wintypes.HWND, HND, wintypes.UINT]
user32.GetClientRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
gdi32.CreateCompatibleDC.restype = HND
gdi32.CreateCompatibleDC.argtypes = [HND]
gdi32.CreateDIBSection.restype = HND
gdi32.CreateDIBSection.argtypes = [HND, ctypes.c_void_p, wintypes.UINT, ctypes.POINTER(ctypes.c_void_p), HND,
                                   wintypes.DWORD]
gdi32.SelectObject.restype = HND
gdi32.SelectObject.argtypes = [HND, HND]
gdi32.DeleteObject.argtypes = [HND]
gdi32.DeleteDC.argtypes = [HND]


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [('biSize', wintypes.DWORD), ('biWidth', wintypes.LONG), ('biHeight', wintypes.LONG),
                ('biPlanes', wintypes.WORD), ('biBitCount', wintypes.WORD), ('biCompression', wintypes.DWORD),
                ('biSizeImage', wintypes.DWORD), ('biXPelsPerMeter', wintypes.LONG),
                ('biYPelsPerMeter', wintypes.LONG), ('biClrUsed', wintypes.DWORD), ('biClrImportant', wintypes.DWORD)]


def flat_clip(fps, frames=96):
    """Frames alternating between the greys LO and HI at `fps`: a recipe of kept_clips.y4m."""
    lo, hi = (bytes([v]) * (TW * TH) for v in (LO, HI))
    chroma = bytes([128]) * (TW * TH)
    return (f'YUV4MPEG2 W{TW} H{TH} F{fps}:1 Ip A1:1 C444 XCOLORRANGE=FULL\n', frames,
            lambda k: (hi if k % 2 else lo) + chroma + chroma)


def window_grey(hwnd):
    """The green value at the window's centre, read with PrintWindow (no extra render, no screen grab)."""
    rect = wintypes.RECT()
    user32.GetClientRect(hwnd, ctypes.byref(rect))
    w, h = rect.right, rect.bottom
    if w <= 0 or h <= 0:
        return None
    hdc = user32.GetDC(hwnd)
    mem = gdi32.CreateCompatibleDC(hdc)
    bmi = BITMAPINFOHEADER(ctypes.sizeof(BITMAPINFOHEADER), w, -h, 1, 32, 0, 0, 0, 0, 0, 0)
    bits = ctypes.c_void_p()
    dib = gdi32.CreateDIBSection(mem, ctypes.byref(bmi), 0, ctypes.byref(bits), None, 0)
    old = gdi32.SelectObject(mem, dib)
    ok = user32.PrintWindow(hwnd, mem, 3)    # PW_CLIENTONLY | PW_RENDERFULLCONTENT
    value = ctypes.string_at(bits.value + ((h // 2) * w + w // 2) * 4 + 1, 1)[0] if ok else None
    gdi32.SelectObject(mem, old)
    gdi32.DeleteObject(dib)
    gdi32.DeleteDC(mem)
    user32.ReleaseDC(hwnd, hdc)
    return value


def size_video_child(hwnd, w, h):
    """Set the embedded player's size in physical pixels, without moving or activating the window."""
    user32.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                    ctypes.c_int, wintypes.UINT]
    assert user32.SetWindowPos(hwnd, None, 0, 0, w, h, 0x0002 | 0x0004 | 0x0010)


def window_picture(hwnd, size):
    """The window's green channel, row-major, read with PrintWindow (what the screen shows; no extra render)."""
    rect = wintypes.RECT()
    user32.GetClientRect(hwnd, ctypes.byref(rect))
    w, h = rect.right, rect.bottom
    assert (w, h) == size, (w, h)
    hdc = user32.GetDC(hwnd)
    mem = gdi32.CreateCompatibleDC(hdc)
    bmi = BITMAPINFOHEADER(ctypes.sizeof(BITMAPINFOHEADER), w, -h, 1, 32, 0, 0, 0, 0, 0, 0)
    bits = ctypes.c_void_p()
    dib = gdi32.CreateDIBSection(mem, ctypes.byref(bmi), 0, ctypes.byref(bits), None, 0)
    old = gdi32.SelectObject(mem, dib)
    ok = user32.PrintWindow(hwnd, mem, 3)    # PW_CLIENTONLY | PW_RENDERFULLCONTENT
    data = ctypes.string_at(bits.value, w * h * 4)[1::4] if ok else None
    gdi32.SelectObject(mem, old)
    gdi32.DeleteObject(dib)
    gdi32.DeleteDC(mem)
    user32.ReleaseDC(hwnd, hdc)
    assert data is not None
    return data


def between(values, lo, hi):
    """Each picture's place between the two greys (0: the dark frame, 1: the bright one)."""
    return [(v - lo) / (hi - lo) for v in values]


SAMPLES = 50       # a read of the window has more samples than this


class RealRefreshes:
    """Vulkan, display-resample, a flat clip looping in an off-screen, non-activating window: what the
    display's refreshes show, read with PrintWindow; the foreground is sampled throughout."""

    def __init__(self, api='vulkan', extra=(), size=(TW, TH)):
        from PySide6.QtWidgets import QApplication, QWidget
        from luxacris.backend import MpvBackend
        self.api, self.extra, self.size = api, list(extra), tuple(size)
        self.app = QApplication.instance() or QApplication([])
        self.foreground = Foreground()
        self.foreground.sample()
        self.widget = QWidget()
        background_window(self.widget)
        ratio = self.widget.devicePixelRatio()
        self.widget.resize(round(self.size[0] / ratio), round(self.size[1] / ratio))
        self.widget.show()
        self.backend = MpvBackend()
        self.responses, self.events, self.errors, self.log = {}, [], [], []
        self.backend.event.connect(lambda m: self.responses.update({m['request_id']: m}) if 'request_id' in m
                                   else self.events.append(m.get('event')))
        self.backend.error.connect(self.errors.append)
        self.backend.diagnostic.connect(self.log.append)
        self.hwnd = int(self.widget.winId())
        self.hz = None

    def wait(self, condition, timeout=20):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            self.app.processEvents()
            self.foreground.sample()
            if condition():
                return True
            time.sleep(0.01)
        raise AssertionError('Timed out waiting for mpv')

    def reply(self, *command):
        request = self.backend.command(*command)
        self.wait(lambda: request in self.responses)
        return self.responses.pop(request)

    def query(self, prop):
        return self.reply('get_property', prop).get('data')

    def __enter__(self):
        self.backend.start(self.hwnd, web=False, extra=['--ao=null', '--hwdec=no', '--loop-file=inf',
                                                        '--dither-depth=no', f'--gpu-api={self.api}',
                                                        '--video-sync=display-resample', *self.extra])
        try:
            self.wait(lambda: self.backend.connected or self.errors)
            assert not self.errors, self.errors
            for _ in range(50):
                dims = self.query('osd-dimensions')
                if dims and (dims['w'], dims['h']) == self.size:
                    break
                time.sleep(0.1)
            assert (dims['w'], dims['h']) == self.size, dims
            self.hz = self.query('display-fps')
        except BaseException:
            self.__exit__(None, None, None)
            raise
        return self

    COUNTERS = ('frame-drop-count', 'vo-delayed-frame-count', 'mistimed-frame-count')

    def sample(self, opts, shaders, fps, seconds=2.5, clip=None, read=window_grey, load=True, fewest=SAMPLES):
        """(value, time) pairs at the window's centre (or what `read` reads of the window) while the flat clip at
        `fps` (or `clip`) plays with these Motion options and shaders (none: Off, as the player runs it); mpv's
        dropped, late and mistimed frames meanwhile in `self.counted`. `load` False: the options change while the
        clip already loaded plays on. More than `fewest` pairs, or the test fails (0: its caller judges them)."""
        if clip is None:
            clip = kept_clips.y4m(f'flat-{fps}', flat_clip, fps)
        self.reply('set_property', 'glsl-shader-opts', opts)
        self.reply('set_property', 'glsl-shaders', [str(s) for s in shaders])
        if load:
            self.events.clear()
            self.backend.command('loadfile', str(clip))
            self.wait(lambda: 'playback-restart' in self.events)
            self.wait(lambda: self.query('display-sync-active') is True, 10)
        start = time.monotonic() + 1.0
        self.wait(lambda: time.monotonic() > start)
        samples = []
        before = [self.query(name) or 0 for name in self.COUNTERS]
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            self.app.processEvents()
            self.foreground.sample()
            value = read(self.hwnd)
            if value is not None:
                samples.append((value, time.perf_counter()))
            time.sleep(0.002)
        self.counted = dict(zip(self.COUNTERS, ((self.query(name) or 0) - b for name, b in zip(self.COUNTERS, before))))
        assert len(samples) > fewest, len(samples)
        return samples

    def __exit__(self, *exc):
        failures = [line for line in self.log if any(marker in line.lower() for marker in SHADER_FAILURE)]
        pid = self.backend.process.processId() if self.backend.process else 0
        self.backend.close()
        self.widget.close()
        self.app.processEvents()
        self.foreground.check(pid)
        if exc[0] is None:
            assert not failures, failures
        return False


def test_each_level_on_the_real_refreshes(tmp_path):
    """Vulkan, display-resample, the flat clip playing: what each level shows on the display's refreshes."""
    with RealRefreshes() as run:
        hz = run.hz
        if not hz or hz < 48:
            pytest.skip(f'the display runs at {hz} Hz: Motion needs one at least twice the video rate')
        # Remove judder where the display is not a whole multiple of the video (24 on 120 Hz is: Not needed)
        uneven = next(f for f in (25, 24, 30) if motion.has_new_pictures('even', hz, f))
        shader = motion.shader_file(TW, TH, 'sdr', tmp_path)
        # Off is what the player runs for it: no Motion shader and no level options (player_motion)
        raw = {level: [v for v, _ in run.sample({} if level == 'off' else motion.shader_opts(level, hz, fps),
                                                [] if level == 'off' else [shader], fps)]
               for level, fps in (('off', 24), ('smooth', 24), ('partial', 24), ('even', uneven))}
        lo, hi = min(raw['off']), max(raw['off'])
        assert hi - lo > 100, (lo, hi)
        assert all(min(abs(v - lo), abs(v - hi)) <= 1 for v in raw['off'])     # Off: only the frames
        shares = {level: between(values, lo, hi) for level, values in raw.items() if level != 'off'}
        part = {level: sum(0.02 < s < 0.98 for s in values) / len(values) for level, values in shares.items()}
        print('display', hz, 'Hz; pictures between frames:', {k: round(v, 3) for k, v in part.items()})
        # Smooth: a new picture on every refresh; only about one in each frame's hz / 24 refreshes is the frame
        assert part['smooth'] > 1 - 24 / hz - 0.1, part
        # Partial: pictures between frames too, and some that Smooth never shows at this rate
        smooth = {round(s, 2) for s in shares['smooth']}
        own = {round(s, 2) for s in shares['partial'] if 0.02 < s < 0.98
               and all(abs(s - t) > 0.03 for t in smooth)}
        assert part['partial'] > 0.5 and len(own) >= 2, (part, sorted(own), sorted(smooth))
        # Remove judder: a picture between frames on some refreshes, the frames themselves on most
        assert 0.02 < part['even'] < 0.5, part


def held_ms(samples):
    """How long each picture stays (ms), from the times its value changed (the first and last left out)."""
    changes = [t for (a, _), (b, t) in zip(samples, samples[1:]) if a != b]
    return [1000 * (b - a) for a, b in zip(changes, changes[1:])]


def test_fewer_pictures_a_second_on_the_real_refreshes(tmp_path):
    """Pictures per second (motion_rate): with a step of 2 or 3 each picture stays 2 or 3 refreshes, and
    where every frame takes a whole number of refreshes that the step divides (30 fps on 120 Hz at 60
    pictures a second) the pictures fall at the same places in every frame."""
    with RealRefreshes() as run:
        hz = run.hz
        if not hz or hz < 96:
            pytest.skip(f'the display runs at {hz} Hz: the steps are measured at 96 Hz or more')
        plain = motion.shader_file(TW, TH, 'sdr', tmp_path)
        stepped = motion.shader_file(TW, TH, 'sdr', tmp_path, stepped=True)
        refresh = 1000.0 / hz
        lasts = {}
        for step in (1, 2, 3):
            samples = run.sample(motion.shader_opts('smooth', hz, 24, step=step), [plain if step == 1 else stepped], 24)
            spans = sorted(held_ms(samples))
            lasts[step] = spans[len(spans) // 2]
            gap = (samples[-1][1] - samples[0][1]) / len(samples) * 1000
            print(f'step {step}: median picture {lasts[step]:.2f} ms ({len(spans)} pictures, '
                  f'a sample every {gap:.2f} ms, refresh {refresh:.2f} ms)')
        for step in (2, 3):
            assert step * refresh * 0.75 < lasts[step] < step * refresh * 1.25, (step, lasts)
        assert lasts[1] < 1.5 * refresh, lasts
        # the grid: 30 fps on 120 Hz (4 refreshes a frame) at 60 pictures a second
        fps = round(hz / 4)
        off = [v for v, _ in run.sample({}, [], fps)]
        lo, hi = min(off), max(off)
        near = {}
        for step in (1, 2):
            values = [v for v, _ in run.sample(motion.shader_opts('smooth', hz, fps, step=step),
                                               [plain if step == 1 else stepped], fps)]
            shares = [min(s, 1 - s) for s in between(values, lo, hi)]      # 0: a frame, 0.5: halfway
            near[step] = sum(abs(s - 0.25) < 0.06 for s in shares) / len(shares)
        print('at the same places:', {k: round(v, 3) for k, v in near.items()})
        assert near[2] > 0.9, near            # at the same places in every frame
        assert near[1] < 0.75, near           # the display's own rate shows others too


# ---------------------------------------------------------------- frames faster than the refreshes
PERIOD, PAN = 64, 4     # a pan of vertical bars (a sine across x, PERIOD pixels) moving PAN pixels a frame


def pan_clip(fps, frames):
    """The pan at `fps` (8-bit full range, 4:2:0), every frame PAN pixels on: a recipe of kept_clips.y4m."""
    chroma = bytes([128]) * (TW * TH // 2)

    def frame(k):
        row = bytes(round(128 + 90 * math.sin(2 * math.pi * (x - PAN * k) / PERIOD)) for x in range(TW))
        return row * TH + chroma
    return f'YUV4MPEG2 W{TW} H{TH} F{fps}:1 Ip A1:1 C420jpeg XCOLORRANGE=FULL\n', frames, frame


def window_pan(hwnd):
    """Where the pan is on the window's middle row (pixels, modulo PERIOD), read with PrintWindow."""
    rect = wintypes.RECT()
    user32.GetClientRect(hwnd, ctypes.byref(rect))
    w, h = rect.right, rect.bottom
    if w < PERIOD or h <= 0:
        return None
    hdc = user32.GetDC(hwnd)
    mem = gdi32.CreateCompatibleDC(hdc)
    bmi = BITMAPINFOHEADER(ctypes.sizeof(BITMAPINFOHEADER), w, -h, 1, 32, 0, 0, 0, 0, 0, 0)
    bits = ctypes.c_void_p()
    dib = gdi32.CreateDIBSection(mem, ctypes.byref(bmi), 0, ctypes.byref(bits), None, 0)
    old = gdi32.SelectObject(mem, dib)
    ok = user32.PrintWindow(hwnd, mem, 3)    # PW_CLIENTONLY | PW_RENDERFULLCONTENT
    x0 = (w // 2) // PERIOD * PERIOD
    row = ctypes.string_at(bits.value + ((h // 2) * w + x0) * 4, PERIOD * 4)[1::4] if ok else None
    gdi32.SelectObject(mem, old)
    gdi32.DeleteObject(dib)
    gdi32.DeleteDC(mem)
    user32.ReleaseDC(hwnd, hdc)
    if row is None:
        return None
    a = sum((v - 128) * math.sin(2 * math.pi * x / PERIOD) for x, v in enumerate(row))
    b = sum((v - 128) * math.cos(2 * math.pi * x / PERIOD) for x, v in enumerate(row))
    return (math.atan2(-b, a) * PERIOD / (2 * math.pi)) % PERIOD


def timed(read):
    """`read` that also gives the time it started: (value, start). RealRefreshes.sample adds the time it ended, and the
    picture read is one the window showed somewhere between the two."""
    def reading(hwnd):
        start = time.perf_counter()
        value = read(hwnd)
        return None if value is None else (value, start)
    return reading


TIMING_MS = 0.5    # how far a refresh may be from a strict grid of refreshes as the reads' clock times them (one grid
                   # fits every read of the real runs with 1.7 ms or more to spare)
PAN_PX = 0.5       # how far a read place may be from the pan's own (pixels)


def refreshes_between(samples, i, j, refresh):
    """The least and the most refreshes between the pictures of reads i and j > i (`samples` as `timed` reads them in
    RealRefreshes.sample: ((value, start), end), in seconds): each picture is one the window showed on a refresh
    between its read's start and its end, and each read's on a refresh after the read before it's (PrintWindow
    waits for a refresh; two reads of one refresh would count as a refresh apart, the picture as held)."""
    ((_, start), end), ((_, later_start), later_end) = samples[i], samples[j]
    least = max(j - i, math.ceil(((later_start - end) * 1000 - TIMING_MS) / refresh))
    return least, max(least, math.floor(((later_end - start) * 1000 + TIMING_MS) / refresh))


def refresh_pairs(samples, refresh):
    """The pairs of consecutive reads whose pictures were shown on consecutive refreshes by their reads' times alone,
    as (value, value); two reads of one refresh, which PrintWindow's wait for a refresh rules out, would pass as such
    a pair, its picture as held. A read's end alone does not tell it: a read held up after its picture (its process
    off the CPU) and the next one, which then misses a refresh, end about one refresh apart."""
    return [(samples[k][0][0], samples[k + 1][0][0]) for k in range(len(samples) - 1)
            if refreshes_between(samples, k, k + 1, refresh) == (1, 1)]


def moved(a, b):
    """How far the pan is from place `a` to place `b` (pixels, the shorter way round its period)."""
    return abs((b - a + PERIOD / 2) % PERIOD - PERIOD / 2)


def pan_steps(samples, refresh):
    """How far the pan moved from each picture to the next (pixels), where the next was shown one refresh later; a
    picture shown on both refreshes is left out."""
    return [(b - a) % PERIOD for a, b in refresh_pairs(samples, refresh) if moved(a, b) > PAN_PX]


def even_refreshes(samples, i, j, refresh, step):
    """The numbers of refreshes between the pictures of reads i and j > i after which a pan moving `step` pixels every
    refresh is where read j has it, from read i's place."""
    least, most = refreshes_between(samples, i, j, refresh)
    a, b = samples[i][0][0], samples[j][0][0]
    return [n for n in range(least, min(most, least + 2 * PERIOD) + 1) if moved(a + n * step, b) <= PAN_PX]


def frozen_fits(samples, k, refresh, step):
    """Whether reads k and k+1 may be so many refreshes apart that a pan moving `step` pixels every refresh could be
    back at read k's place by read k+1's (a whole turn of its period): a picture frozen between them would fit."""
    least, most = refreshes_between(samples, k, k + 1, refresh)
    return any(moved(0, n * step) <= PAN_PX for n in range(least, most + 1))


FAULT_GAPS = 4     # the most gaps between consecutive reads (up to five reads) a fault is looked for over


def pan_faults(samples, refresh, step):
    """How reads of a pan meant to move `step` pixels every refresh (Motion's) show it: (faults, known).
    - A fault: a run of consecutive reads, up to FAULT_GAPS gaps long, whose places no number of refreshes between
      its first and last read allows, where no shorter run inside it is one: a picture held, frozen, skipped or
      shown again. Runs that share a pair of consecutive reads are one fault (a skip two runs hold counts once).
      Faults is the sum of their weights: a picture two consecutive reads both show (held or frozen) weighs the most
      refreshes between them, as long as it may have lasted; any other fault weighs one (fault_runs).
    - Known: the pairs of consecutive reads whose pictures were on consecutive refreshes (by their places), or that
      are a fault: a picture held there shows (known_refreshes).
    A picture frozen where two reads in a row show it is a fault there, however long they take, unless the pan could
    be back at its place by then (frozen_fits: pan_verdict's reads cannot judge). What does not show: a picture held or
    frozen on refreshes no read showed, where the places of the reads around them fit the refreshes those allow (a
    read held up through it), and a skipped picture where no reads around it tell how many refreshes passed."""
    return (sum(weight for _, _, weight, _ in fault_runs(samples, refresh, step)),
            known_refreshes(samples, refresh, step))


def fault_runs(samples, refresh, step):
    """The faults pan_faults counts, as (i, j, weight, held): reads i to j, and whether reads i and j = i + 1 both
    show the picture (held or frozen)."""
    inside, runs = {}, []       # (i, j): reads i to j hold a fault; runs: (j, i) of those that hold no shorter one
    for gap in range(1, FAULT_GAPS + 1):
        for i in range(len(samples) - gap):
            j = i + gap
            shorter = gap > 1 and (inside[i, j - 1] or inside[i + 1, j])
            fault = not shorter and not even_refreshes(samples, i, j, refresh, step)
            if fault:
                runs.append((j, i))
            inside[i, j] = shorter or fault
    counted, last = [], 0
    for j, i in sorted(runs):   # by their last read: the most runs that share no pair, each a fault
        if i >= last:
            held = j == i + 1 and moved(samples[i][0][0], samples[j][0][0]) <= PAN_PX
            counted.append((i, j, refreshes_between(samples, i, j, refresh)[1] if held else 1, held))
            last = j
    return counted


def known_refreshes(samples, refresh, step):
    """The pairs of consecutive reads pan_faults knows."""
    return sum(even_refreshes(samples, k, k + 1, refresh, step) in ([], [1]) for k in range(len(samples) - 1))


def refreshes_read(samples, refresh):
    """How many refreshes the reads span, from the first one's start to the last one's end."""
    return round((samples[-1][1] - samples[0][0][1]) * 1000 / refresh)


JUDGED = 1 / 3     # reads judge a pan where they know at least a third of the refreshes they span
STEPS = 40         # reads measure a pan by more steps than this (pan_steps)
FAULTS = 0.01      # with Motion, faults weigh at most 1 in 100 of the refreshes known (real runs: up to 2 in 341, a
                   # picture held 2 refreshes that mpv counted as a late frame); and pictures two reads in a row show
                   # held at most 1 in 100 of the refreshes read, however few are known
FAULTS_ANY = 0.05  # faults that fail reads however few refreshes they know: over 1 in 20 of those read. Below it, reads
                   # that know too few are read again: reads of a Vulkan window now and then get a picture 3 refreshes
                   # off, a fault there and one back (16 in 360 on one run, 15 of them from six such reads)
CADENCE = 0.5      # Motion off: the longer of mpv's two frame steps within half the rarer one's share of its skipping
                   # either way (real runs: within 3.2 % of the rarer one's share)


def skipping_kept(steps, frames):
    """Whether steps (pixels) of mpv's skipping at `frames` frames a refresh keep its cadence: of its two whole frame
    steps (frames rounded down and up), the longer one's share within CADENCE of its own (the fraction of `frames`).
    A reader held up in step with the skipping reads one phase of it: one step only. Steps of other frames (dropped
    ones) are left out; at a whole number of frames a refresh there is one step."""
    shorter = math.floor(frames)
    share = frames - shorter
    if min(share, 1 - share) < 0.01:
        return True
    counts = [round(s / PAN) for s in steps]
    short, long = counts.count(shorter), counts.count(shorter + 1)
    return bool(short + long) and abs(long / (short + long) - share) <= CADENCE * min(share, 1 - share)


def pan_verdict(samples, refresh, step=None, frames=None):
    """What reads of the pan tell: (problem, faults, known, refreshes). The problem: 'cannot judge' where the reads
    have STEPS steps or fewer (pan_steps). With `step`, the pan's pixels a refresh (Motion's even pan), faults and
    known as pan_faults has them: 'faults' where faults weigh more than FAULTS_ANY of the refreshes read, or where
    pictures two reads in a row show were surely held (the least refreshes between them) more than FAULTS of those
    (what was seen, which no further read could clear); 'cannot judge' also where fewer than JUDGED of the refreshes
    read are known, or where a pair of consecutive reads would fit a frozen picture (frozen_fits); then 'faults' where
    they weigh more than FAULTS of those known; else ''. Without (mpv's skipping, whose steps are measured, not
    judged): known is the refresh_pairs, and no faults; with `frames`, the clip's frames a refresh, 'cannot judge'
    also where the steps do not keep the skipping's cadence (skipping_kept)."""
    refreshes, stepped = refreshes_read(samples, refresh), pan_steps(samples, refresh)
    steps = len(stepped)
    if not step:
        uneven_read = frames is not None and not skipping_kept(stepped, frames)
        return (('cannot judge' if steps <= STEPS or uneven_read else ''), 0, len(refresh_pairs(samples, refresh)),
                refreshes)
    runs = fault_runs(samples, refresh, step)
    faults, known = sum(weight for _, _, weight, _ in runs), known_refreshes(samples, refresh, step)
    seen = sum(refreshes_between(samples, i, j, refresh)[0] for i, j, _, held in runs if held)
    unseen = any(frozen_fits(samples, k, refresh, step) for k in range(len(samples) - 1))
    problem = ('faults' if faults > FAULTS_ANY * refreshes or seen > FAULTS * refreshes else
               'cannot judge' if known < JUDGED * refreshes or steps <= STEPS or unseen else
               'faults' if faults > FAULTS * known else '')
    return problem, faults, known, refreshes


PAN_TRIES = 3      # reads of a pan before one whose reads cannot judge it fails


def read_pan(run, opts, shaders, fps, clip, step=None):
    """The samples and pan_verdict of the first of up to PAN_TRIES reads of the pan (RealRefreshes.sample) that can
    judge it, with Motion off too (its steps and their cadence); a read of SAMPLES samples or fewer judges nothing;
    none can: the test fails with what each read had (a machine so busy that the reads miss most refreshes is no
    pass)."""
    refresh, tried = 1000.0 / run.hz, []
    for _ in range(PAN_TRIES):
        samples = run.sample(opts, shaders, fps, seconds=PAN_SECONDS, clip=clip, read=timed(window_pan), fewest=0)
        verdict = (pan_verdict(samples, refresh, step, fps * refresh / 1000) if len(samples) > SAMPLES else
                   ('cannot judge', 0, 0, refreshes_read(samples, refresh) if samples else 0))
        if verdict[0] != 'cannot judge':
            return samples, verdict
        tried.append(f'{len(samples)} samples, {verdict[2]} of {verdict[3]} refreshes known, '
                     f'{len(pan_steps(samples, refresh))} steps')
        if step:
            fits = sum(frozen_fits(samples, k, refresh, step) for k in range(len(samples) - 1))
            tried[-1] += f', {fits} pairs a frozen picture fits'
    raise AssertionError(f'the reads could not judge the pan: {tried}')


def uneven(steps):
    """The steps' spread over their mean (0: every picture as far on as the last)."""
    mean = sum(steps) / len(steps)
    return math.sqrt(sum((s - mean) ** 2 for s in steps) / len(steps)) / mean


PAN_SECONDS = 3.0           # each form's read of the pan (RealRefreshes.sample)


def steps_ok(form, steps, nominal):
    """Whether the read pan is the pan's. With Motion: its mean step within 0.6 pixels of the pan's. mpv's skipping
    (Motion off): every step a whole number of frames (within 0.15 of a frame), so each read is a real frame. Its mean
    is not checked: with mpv's skipping it reads up to about 1.8 pixels over the pan's step (whole extra frames),
    while Motion's forms read the pan's own step."""
    if form:
        return abs(sum(steps) / len(steps) - nominal) < 0.6
    return all(abs(s / PAN - round(s / PAN)) < 0.15 for s in steps)


def drops_ok(form, counted):
    """No more dropped frames with Motion's form than mpv's skipping over the same time, but for its noise: up to 2
    more, or 1 % of the skipping's count where that is more (the noise between runs)."""
    base = counted[0]['frame-drop-count']
    return counted[form]['frame-drop-count'] <= base + max(2, 0.01 * base)


@pytest.mark.serial                     # reads every refresh in real time
@pytest.mark.parametrize('api', ['d3d11', 'vulkan'])
def test_frames_faster_than_the_refreshes_move_evenly(api, tmp_path):
    """1.25 frames a refresh (150 fps on 120 Hz): mpv's skipping moves the pan unevenly (one or two frames a
    refresh); Smooth with every frame used, in its full and its lighter form, moves it the same way every refresh.
    No more late or mistimed frames than skipping has."""
    with RealRefreshes(api, extra=['--vf=format=nv12']) as run:
        hz = run.hz
        if not hz or hz < 96:
            pytest.skip(f'the display runs at {hz} Hz: measured at 96 Hz or more')
        fps = round(hz * 1.25)
        clip = kept_clips.y4m(f'pan-{fps}', pan_clip, fps, fps * 6)
        refresh = 1000.0 / hz
        found, counted = {}, {}
        for form in (0, motion.LIGHTER, motion.FULL):
            shaders = [motion.shader_file(TW, TH, 'sdr', tmp_path, faster=form)] if form else []
            opts = motion.shader_opts('smooth', hz, fps, faster=True) if form else {}
            samples, verdict = read_pan(run, opts, shaders, fps, clip, PAN * fps / hz if form else None)
            steps = pan_steps(samples, refresh)
            problem, faults, known, refreshes = verdict
            print(f'{api} form {form}: {faults} faults, {known} of {refreshes} refreshes known, {len(steps)} steps, '
                  f'{len(samples)} samples, {dict(run.counted)}')
            assert not problem, (form, verdict, len(steps))       # read_pan's reads judge it: no faults
            found[form], counted[form] = uneven(steps), dict(run.counted)
            mean = sum(steps) / len(steps)
            print(f'{api} form {form}: uneven {found[form]:.3f}, mean step {mean:.2f} px of {PAN * fps / hz:.2f}')
            assert steps_ok(form, steps, PAN * fps / hz), (form, mean, sorted(set(round(s, 1) for s in steps)))
            if form:
                passes = [p.get('desc', '') for kind in ('fresh', 'redraw')
                          for p in (run.query('vo-passes') or {}).get(kind, [])]
                assert any(p.startswith('luxacris motion') for p in passes), passes
        assert found[0] > 0.25, found                               # skipping: steps of one and two frames
        assert found[motion.FULL] < 0.08 and found[motion.LIGHTER] < 0.08, found
        for form in (motion.LIGHTER, motion.FULL):
            assert counted[form]['mistimed-frame-count'] <= counted[0]['mistimed-frame-count'], counted
            assert counted[form]['vo-delayed-frame-count'] <= counted[0]['vo-delayed-frame-count'], counted
            assert drops_ok(form, counted), counted                 # mpv's skips


@pytest.mark.serial                     # reads every refresh in real time
@pytest.mark.parametrize('api', ['d3d11', 'vulkan'])
@pytest.mark.parametrize('ratio, form', [(2.5, motion.OVER2), (3.5, motion.OVER3)])
def test_between_2_and_4_frames_a_refresh_the_pan_moves_evenly(api, ratio, form, tmp_path):
    """2.5 and 3.5 frames a refresh (300 and 420 fps on 120 Hz): mpv's skipping moves the pan by two or three (three
    or four) frames a refresh; Smooth's form for there, with the frames ahead, the same way every refresh. No more
    late or mistimed frames than skipping has."""
    with RealRefreshes(api, extra=['--vf=format=nv12']) as run:
        hz = run.hz
        if not hz or hz < 96:
            pytest.skip(f'the display runs at {hz} Hz: measured at 96 Hz or more')
        fps = round(hz * ratio)
        assert motion.faster_form(hz, fps) == (form,)
        clip = kept_clips.y4m(f'pan-{fps}', pan_clip, fps, fps * 6)
        refresh = 1000.0 / hz
        found, counted = {}, {}
        for f in (0, form):
            shaders = [motion.shader_file(TW, TH, 'sdr', tmp_path, faster=f)] if f else []
            opts = motion.shader_opts('smooth', hz, fps, faster=True) if f else {}
            samples, verdict = read_pan(run, opts, shaders, fps, clip, PAN * fps / hz if f else None)
            steps = pan_steps(samples, refresh)
            problem, faults, known, refreshes = verdict
            print(f'{api} {ratio} form {f}: {faults} faults, {known} of {refreshes} refreshes known, '
                  f'{len(steps)} steps, {len(samples)} samples, {dict(run.counted)}')
            assert not problem, (f, verdict, len(steps))          # read_pan's reads judge it: no faults
            found[f], counted[f] = uneven(steps), dict(run.counted)
            mean = sum(steps) / len(steps)
            print(f'{api} {ratio} form {f}: uneven {found[f]:.3f}, mean step {mean:.2f} px of {PAN * fps / hz:.2f}')
            assert steps_ok(f, steps, PAN * fps / hz), (f, mean, sorted(set(round(s, 1) for s in steps)))
            if f:
                passes = [p.get('desc', '') for kind in ('fresh', 'redraw')
                          for p in (run.query('vo-passes') or {}).get(kind, [])]
                assert any(p.startswith('luxacris motion') for p in passes), passes
        assert found[0] > 0.1, found                                # skipping: steps of two and three frames
        assert found[form] < 0.05, found
        assert counted[form]['mistimed-frame-count'] <= counted[0]['mistimed-frame-count'], counted
        assert counted[form]['vo-delayed-frame-count'] <= counted[0]['vo-delayed-frame-count'], counted
        assert drops_ok(form, counted), counted


def hd_arguments(fps):
    """FFmpeg's arguments for faster_player's clip: 40 s of 1920x1080 H.264 at `fps` (kept_clips.encoded)."""
    return ['-hide_banner', '-loglevel', 'error', '-y', '-f', 'lavfi', '-i',
            f'testsrc2=size=1920x1080:rate={fps},format=yuv420p', '-t', '40', '-c:v', 'libx264',
            '-preset', 'ultrafast', '-g', str(fps), '-b:v', '20M', kept_clips.OUTPUT]


def faster_player(tmp_path, monkeypatch, api, fps):
    """The player on `api` playing a 40 s 1080p clip at `fps` in a loop (H.264, decoded on the GPU as the player
    decodes it), its picture 1920x1080, Smooth on; None where FFmpeg is missing."""
    from test_quality_tiers_mpv import ffmpeg, player_on
    tool = ffmpeg()
    if tool is None:
        pytest.skip('no FFmpeg to make the clip')
    clip = kept_clips.encoded(f'hd{fps}.mkv', tool, hd_arguments(fps))
    app, window, wait, get, errors = player_on(tmp_path, monkeypatch, api, clip)

    def picture(w, h):
        from luxacris.shader_warmup import TIMEOUT
        size_video_child(int(window.video.winId()), w, h)
        # Direct3D 11 compiles the new size's shaders first (about 2 s each without the preparation)
        wait(lambda: window.scale_state is not None and window.scale_state.shown == (w, h), TIMEOUT + 60,
             f'mpv to render at {w}x{h} ({window.scale_state})')
    picture(1920, 1080)
    window.set_picture({'motion': 'Smooth'})
    return app, window, wait, get, errors, picture


def motion_passes(get):
    return [p.get('desc', '') for kind in ('fresh', 'redraw') for p in (get('vo-passes') or {}).get(kind, [])
            if p.get('desc', '').startswith('luxacris motion')]


def motion_cost(get):
    """Motion's passes of a render, ms (their mean over mpv's samples; every render is of a new frame here, listed as
    fresh, or as redraw where mpv shows one again)."""
    passes = get('vo-passes') or {}
    return max(sum(p.get('avg', 0) for p in passes.get(kind, []) if p.get('desc', '').startswith('luxacris motion'))
               for kind in ('fresh', 'redraw')) / 1e6


@pytest.mark.serial                     # counts late frames in real time
@pytest.mark.parametrize('api', ['d3d11', 'vulkan'])
def test_the_player_uses_every_frame_where_the_rule_says_and_presents_in_time(tmp_path, monkeypatch, api):
    """1.25 frames a refresh on 120 Hz, the player's own decoding, a 1080p video: with the player's default stages
    before Motion (Chroma, Deband) a form runs, Motion's passes running; without them the full form runs (no cache
    entry yet) and presents every refresh with no late or mistimed frame and no more dropped ones than mpv's skipping
    (Motion off) over the same time; Fit to this GPU's readings over the line step it to the lighter form (the
    compiles of that step printed), which they never turn off; at another size than the video's a form runs too."""
    from luxacris import player_motion
    from luxacris.player_motion import EVERY_FRAME, FASTER_SLOW, STALL
    from luxacris.shader_warmup import TIMEOUT
    app, window, wait, get, errors, picture = faster_player(tmp_path, monkeypatch, api, 150)
    # libplacebo's compile times: over 1 s a warning in mpv's output, over 10 ms an info line only in the log
    # messages the player asks for; Motion's stall guard gets both (player_failures, player_events)
    guard_lines, guard = [], window._motion_log_line

    def guarded_line(line):
        guard_lines.append(line)
        return guard(line)
    monkeypatch.setattr(window, '_motion_log_line', guarded_line)
    try:
        hz = get('display-fps')
        if not hz or abs(hz - 120) > 1:
            pytest.skip(f'the display runs at {hz} Hz: this is the 120 Hz case')
        wait(lambda: window.motion_running and window.motion_runs.faster in (motion.FULL, motion.LIGHTER),
             TIMEOUT + 60, lambda: f'a form with the default chain ({window.motion_status}, {window.active_shaders})')
        wait(lambda: motion_passes(get), 30, 'Motion\'s passes')
        print(f'\n{api} the default chain {sorted(window.active_shaders)}: {window.motion_status}, '
              f'Motion {motion_cost(get):.2f} ms')
        window.set_picture({'rescale': False, 'deband': False, 'artifacts': False, 'denoise': False})
        wait(lambda: window.motion_running and window.motion_runs.faster == motion.FULL, TIMEOUT + 60,
             lambda: f'the full form ({window.motion_status}, {window.video_params}, hwdec {window.hwdec})')
        assert window.motion_status.startswith(f'Smooth · {EVERY_FRAME} · 150 fps on ')
        assert window.picture_values()['motion'] == f'Smooth · {EVERY_FRAME}'
        wait(lambda: motion_passes(get), 30, 'Motion\'s passes')

        def idle(seconds):
            end = time.monotonic() + seconds
            wait(lambda: time.monotonic() > end, seconds + 5, 'the run')

        def counted(seconds=10.0, tries=3):
            """mpv's counts over `seconds` of play; a run during which mpv said a shader held the render (a
            compile, once per shader: player_motion.STALL), or the clip started again (mpv's counts start at 0 on
            each load), is run again."""
            names = ('frame-drop-count', 'vo-delayed-frame-count', 'mistimed-frame-count')
            for _ in range(tries):
                stall = window._motion_stall_at
                before, start = [get(n) or 0 for n in names], time.monotonic()
                idle(seconds)
                found = dict(zip(names, ((get(n) or 0) - b for n, b in zip(names, before))))
                found['skips'] = round((150 - hz) * (time.monotonic() - start), 1)     # frames no refresh can show
                if window._motion_stall_at == stall and min(found[n] for n in names) >= 0:
                    return found
                stalls.append(found)
            raise AssertionError(f'a shader held the render or the clip started again in every run: {stalls}')
        stalls = []
        idle(5.0)       # display sync settles after the start (measured: the first 10 s after 1.5 s read 17 fewer drops)
        runs = {'Smooth': counted()}
        # mpv's skipping alone under the same sync (the player gives the viewer's sync back with Motion off)
        window.set_picture({'motion': 'Off'})
        wait(lambda: not window.motion_running, 30, 'Motion off')
        window.backend.set('video-sync', 'display-resample')
        idle(5.0)
        runs['skip'] = counted()
        window.set_picture({'motion': 'Smooth'})
        wait(lambda: window.motion_running, 30, 'Motion on')
        idle(5.0)       # as after the start (measured on Direct3D 11 after 1.5 s: 1 late frame, 14 fewer drops)
        runs['Smooth again'] = counted()
        print(f'\n{api} 1920x1080 at 1.25 frames a refresh ({hz} Hz), 10 s each: {runs}, hwdec {window.hwdec}, '
              f'Motion {motion_cost(get):.2f} ms, whole frame {getattr(window.tier_cost, "frame", None)}; '
              f'runs again after a shader compile or the loop: {stalls}')
        for name in ('Smooth', 'Smooth again'):
            run = runs[name]
            assert run['vo-delayed-frame-count'] <= runs['skip']['vo-delayed-frame-count'], runs
            assert run['mistimed-frame-count'] <= runs['skip']['mistimed-frame-count'], runs
            assert run['frame-drop-count'] <= max(runs['skip']['frame-drop-count'], run['skips']) * 1.03 + 2, runs
        # Fit to this GPU's readings over a line set below them: the lighter form, which they never turn off (that
        # is Motion's too-slow rule's); before the other size (measured on Direct3D 11: back from 3840x2160, Fit kept
        # Double here and the whole frame took 8.0 ms, which steps the full form down by itself)
        faster_line = player_motion.FASTER_LINE
        names = ('frame-drop-count', 'vo-delayed-frame-count', 'mistimed-frame-count')
        guarded = len(guard_lines)
        before, start = [get(n) or 0 for n in names], time.monotonic()
        monkeypatch.setattr(player_motion, 'FASTER_LINE', 0.01)
        wait(lambda: window.motion_running and window.motion_runs.faster == motion.LIGHTER, 120,
             lambda: f'the step to the lighter form ({window.motion_status}, cost {window.tier_cost})')
        assert any('the lighter form from now' in line for line in window.backend.last_log.splitlines())
        idle(10.0)
        assert window.motion_running and window.motion_runs.faster == motion.LIGHTER, window.motion_status
        assert FASTER_SLOW not in window.motion_status
        # the step compiles the lighter form while the film plays (not prepared ahead): what the render waited,
        # every compile over 10 ms, from what reached the stall guard (each line once)
        def compiles(lines):
            return [float(STALL.search(line).group(0).split()[1]) for line in lines if STALL.search(line)]
        assert any(s <= 1000 for s in compiles(guard_lines)), \
            'no compile of 10 ms-1 s reached the stall guard in the run: the log messages that carry them did not come'
        spent = compiles(guard_lines[guarded:])
        during = {n: (get(n) or 0) - b for n, b in zip(names, before)}
        print(f'{api} 1920x1080, the lighter form: Motion {motion_cost(get):.2f} ms; the step: {len(spent)} shader '
              f'compiles over 10 ms ({sum(s > 1000 for s in spent)} over 1 s), {sum(spent):.0f} ms in all, the '
              f'longest {max(spent, default=0):.0f} ms; over the {time.monotonic() - start:.0f} s from the line '
              f'change {during} (frames no refresh can show, computed: '
              f'{round((150 - hz) * (time.monotonic() - start))})')
        monkeypatch.setattr(player_motion, 'FASTER_LINE', faster_line)
        # at another size than the video's: a form runs
        picture(3840, 2160)
        wait(lambda: window.motion_running and window.motion_runs.faster in (motion.FULL, motion.LIGHTER),
             TIMEOUT + 60, lambda: f'a form at 3840x2160 ({window.motion_status})')
        wait(lambda: motion_passes(get), 30, 'Motion\'s passes at 3840x2160')
        print(f'{api} 3840x2160: {window.motion_status}, Motion {motion_cost(get):.2f} ms')
        assert not errors
    finally:
        window.close()
        app.processEvents()


@pytest.mark.serial                     # counts late frames in real time
@pytest.mark.parametrize('api', ['d3d11', 'vulkan'])
@pytest.mark.parametrize('ratio, form', [(2.5, motion.OVER2), (3.5, motion.OVER3)])
def test_between_2_and_4_frames_a_refresh_the_player_evens_it_out_in_time(tmp_path, monkeypatch, api, ratio,
                                                                          form):
    """2.5 and 3.5 frames a refresh on 120 Hz, the player's own decoding, a 1080p video, no stage before Motion:
    the form for there runs, Motion's passes running; on a decoder with a fixed pool the pool is made larger once
    (the Playback log says so) and mpv never says it holds more frames than the pool; no late or mistimed frame and
    no more dropped ones than mpv's skipping."""
    from luxacris.player_motion import FORM_AHEAD, OVER_SHOWN, POOL
    from luxacris.shader_warmup import TIMEOUT
    fps = round(120 * ratio)
    app, window, wait, get, errors, picture = faster_player(tmp_path, monkeypatch, api, fps)
    try:
        hz = get('display-fps')
        if not hz or abs(hz - 120) > 1:
            pytest.skip(f'the display runs at {hz} Hz: this is the 120 Hz case')
        window.set_picture({'rescale': False, 'deband': False, 'artifacts': False, 'denoise': False})
        wait(lambda: window.motion_running and window.motion_runs.faster == form, TIMEOUT + 60,
             lambda: f'the form ({window.motion_status}, {window.video_params}, hwdec {window.hwdec})')
        assert window.motion_status.startswith(f'Smooth · {OVER_SHOWN} · {fps} fps on ')
        wait(lambda: motion_passes(get), 30, 'Motion\'s passes')
        native = window.hwdec and not window.hwdec.endswith('-copy') and not window.hwdec.startswith('vulkan')
        names = ('frame-drop-count', 'vo-delayed-frame-count', 'mistimed-frame-count')

        def counted(seconds=10.0):
            end = time.monotonic() + 5.0          # display sync settles (and a pool's new decoder starts)
            wait(lambda: time.monotonic() > end, 10, 'the settling')
            before, start = [get(n) or 0 for n in names], time.monotonic()
            end = start + seconds
            wait(lambda: time.monotonic() > end, seconds + 5, 'the run')
            found = dict(zip(names, ((get(n) or 0) - b for n, b in zip(names, before))))
            found['skips'] = round((fps - hz) * (time.monotonic() - start), 1)
            return found
        runs = {'Smooth': counted()}
        cost = motion_cost(get)
        window.set_picture({'motion': 'Off'})
        wait(lambda: not window.motion_running, 30, 'Motion off')
        window.backend.set('video-sync', 'display-resample')
        runs['skip'] = counted()
        lines = [line for chunk in window.mpv_lines for line in chunk.splitlines()]
        pool = [n for n in window.backend.last_log.splitlines() if 'frames beyond its own' in n]
        print(f'\n{api} 1920x1080 at {ratio} frames a refresh ({hz} Hz), 10 s each: {runs}, hwdec {window.hwdec}, '
              f'Motion {cost:.2f} ms, whole frame {getattr(window.tier_cost, "frame", None)}; {pool}')
        assert not [line for line in lines if 'hardware frame pool' in line], lines
        assert len(pool) == (1 if native else 0), (window.hwdec, pool)
        if native:
            assert get('hwdec-extra-frames') == POOL[FORM_AHEAD[form]]
        run = runs['Smooth']
        assert run['vo-delayed-frame-count'] <= runs['skip']['vo-delayed-frame-count'], runs
        assert run['mistimed-frame-count'] <= runs['skip']['mistimed-frame-count'], runs
        assert run['frame-drop-count'] <= max(runs['skip']['frame-drop-count'], run['skips']) * 1.03 + 2, runs
        assert not errors
    finally:
        window.close()
        app.processEvents()


def screen_delays(segments, v):
    """Each segment's mean screen delay (ms) against the steady pan at `v` pixels a second, up to one constant: the
    positions read at every refresh, unwrapped, with one slope for all (mpv's display sync may run the clock a
    little off) and an intercept per segment."""
    unwrapped, last, offset = [], None, 0.0
    for key, samples in segments:
        points = []
        for value, t in samples:
            if last is not None:
                offset += round((last - value) / PERIOD) * PERIOD if abs(value - last) > PERIOD / 2 else 0
            last = value
            points.append((value + offset, t))
        unwrapped.append((key, points))
    num = den = 0.0
    for _, points in unwrapped:
        tm = sum(t for _, t in points) / len(points)
        pm = sum(p for p, _ in points) / len(points)
        num += sum((t - tm) * (p - pm) for p, t in points)
        den += sum((t - tm) ** 2 for _, t in points)
    slope = num / den
    assert abs(slope - v) < 0.02 * v, (slope, v)
    found, first, span = {}, None, 1000 * PERIOD / slope
    for key, points in unwrapped:
        tm = sum(t for _, t in points) / len(points)
        pm = sum(p for p, _ in points) / len(points)
        delay = 1000 * (tm - pm / slope)
        first = delay if first is None else first
        # the pan is read modulo its period: across the gap between segments the position may have gone on by
        # whole periods more than the reads show (at 150 fps a period is 107 ms of the pan)
        found.setdefault(key, []).append(delay - round((delay - first) / span) * span)
    return {key: sum(d) / len(d) for key, d in found.items()}


@pytest.mark.serial                     # times the pictures on the real refreshes
@pytest.mark.parametrize('api', ['d3d11', 'vulkan'])
def test_held_pictures_are_late_by_half_their_hold_and_the_sound_follows(api, tmp_path):
    """Partial's and Smooth's pictures at 60 and 40 a second on 120 Hz reach the screen later than at 120, by
    half a picture's hold ((n - 1) / 2 refreshes: 4.2 and 8.3 ms), which the player adds to the sound's delay
    (player_motion.motion_lag). Read on the real refreshes, the steps switched live and mirrored (1 2 3 3 2 1)."""
    with RealRefreshes(api) as run:
        hz = run.hz
        if not hz or hz < 96:
            pytest.skip(f'the display runs at {hz} Hz: measured at 96 Hz or more')
        fps = 24
        clip = kept_clips.y4m('pan-24-50s', pan_clip, fps, fps * 50)
        stepped = motion.shader_file(TW, TH, 'sdr', tmp_path, stepped=True)
        # each level from the clip's start (a loop of the clip shifts the pictures' times by refreshes); the first
        # segment: 6 s of warm-up after the load, left out
        order = (1, 1, 2, 3, 3, 2, 1)
        found = {}
        for level in ('smooth', 'partial'):
            segments = []
            for n, step in enumerate(order):
                samples = run.sample(motion.shader_opts(level, hz, fps, step=step), [stepped], fps,
                                     seconds=6.0 if n == 0 else 2.0,
                                     clip=clip, read=window_pan, load=n == 0)
                if n:
                    segments.append((step, samples))
            delays = screen_delays(segments, PAN * fps)
            found[level] = {step: delays[step] - delays[1] for step in (2, 3)}
            print(f'{api} {level}: later than at {hz:g} by ' + ', '.join(
                f'{hz / step:g} a second {found[level][step]:.2f} ms (the sound: {(step - 1) / 2 / hz * 1000:.2f})'
                for step in (2, 3)))
        for level in ('smooth', 'partial'):
            for step in (2, 3):
                assert found[level][step] == pytest.approx((step - 1) / 2 / hz * 1000, abs=1.0), found


@pytest.mark.skip(reason='the measurement is not consistent yet (plugins/motion.md, Limits)')
@pytest.mark.serial                     # times the pictures on the real refreshes
@pytest.mark.parametrize('api', ['d3d11', 'vulkan'])
def test_frames_faster_than_the_refreshes_trail_as_the_sound_does(api, tmp_path):
    """At 1.25 frames a refresh (150 fps on 120 Hz) the full and the lighter form's pictures reach the screen later
    than mpv's skipping shows the frames by one source frame (6.7 ms), the delay the player gives the sound and
    subtitles while they run (motion.lag). Read on the real refreshes, switched live and mirrored (off full lighter
    lighter full off)."""
    with RealRefreshes(api, extra=['--vf=format=nv12']) as run:
        hz = run.hz
        if not hz or abs(hz - 120) > 1:
            pytest.skip(f'the display runs at {hz} Hz: this is the 120 Hz case')
        fps = 150
        clip = kept_clips.y4m(f'pan-{fps}-28s', pan_clip, fps, fps * 28)
        shaders = {form: [motion.shader_file(TW, TH, 'sdr', tmp_path, faster=form)] for form in (motion.FULL,
                                                                                               motion.LIGHTER)}
        order = (0, 0, motion.FULL, motion.LIGHTER, motion.LIGHTER, motion.FULL, 0)    # the first: a warm-up
        segments = []
        for n, form in enumerate(order):
            opts = motion.shader_opts('smooth', hz, fps, faster=True) if form else {}
            samples = run.sample(opts, shaders[form] if form else [], fps, seconds=6.0 if n == 0 else 2.0, clip=clip,
                                 read=window_pan, load=n == 0)
            if n:
                segments.append((form, samples))
        delays = screen_delays(segments, PAN * fps)
        found = {form: delays[form] - delays[0] for form in (motion.FULL, motion.LIGHTER)}
        print(f'{api}: later than skipping by: full {found[motion.FULL]:.2f} ms, lighter {found[motion.LIGHTER]:.2f} '
              f'ms (the sound: {motion.lag(fps) * 1000:.2f})')
        for form in (motion.FULL, motion.LIGHTER):
            assert found[form] == pytest.approx(motion.lag(fps) * 1000, abs=1.5), found


# five colours (RGB), BT.709; frame k shows colour (k + q) % 5 in quadrant q (top left, top right, bottom left,
# bottom right): at 1.25 frames a refresh mpv skips every fifth frame, so one arrangement never shows without Motion
COLOURS = ((200, 40, 40), (40, 180, 60), (50, 60, 200), (220, 200, 60), (128, 128, 128))
QW, QH = 1920, 1080


def ycbcr(rgb, bits):
    """BT.709 limited range codes of an RGB colour."""
    r, g, b = (v / 255 for v in rgb)
    y = 0.2126 * r + 0.7152 * g + 0.0722 * b
    scale = 2 ** (bits - 8)
    return (round((16 + 219 * y) * scale), round((128 + 224 * (b - y) / 1.8556) * scale),
            round((128 + 224 * (r - y) / 1.5748) * scale))


def quadrant_frames(fps, bits):
    """The five arrangements at `fps`, one frame each, 4:2:0 at `bits` (BT.709, limited range): a recipe of
    kept_clips.y4m, quadrant_clip's input."""
    import struct
    size = 2 if bits > 8 else 1
    pack = (lambda values: struct.pack(f'<{len(values)}H', *values)) if size == 2 else bytes

    def frame(k):
        codes = [ycbcr(COLOURS[(k + q) % 5], bits) for q in range(4)]
        planes = []
        for plane, (w, h) in enumerate(((QW, QH), (QW // 2, QH // 2), (QW // 2, QH // 2))):
            top = pack([codes[0][plane]] * (w // 2) + [codes[1][plane]] * (w // 2))
            bottom = pack([codes[2][plane]] * (w // 2) + [codes[3][plane]] * (w // 2))
            planes.append(top * (h // 2) + bottom * (h // 2))
        return b''.join(planes)
    return f'YUV4MPEG2 W{QW} H{QH} F{fps}:1 Ip A1:1 C420{"p10" if bits > 8 else "mpeg2"}\n', 5, frame


def quadrant_arguments(fps, bits, seconds):
    """FFmpeg's arguments for quadrant_clip: `seconds` of quadrant_frames looped, H.264 8-bit or HEVC 10-bit."""
    codec = ['-c:v', 'libx265', '-pix_fmt', 'yuv420p10le', '-x265-params', 'crf=4:log-level=error'] if bits > 8 else \
        ['-c:v', 'libx264', '-pix_fmt', 'yuv420p', '-crf', '4']
    return ['-hide_banner', '-loglevel', 'error', '-y', '-stream_loop', str(fps * seconds // 5),
            '-i', str(kept_clips.y4m(f'quadrant-frames-{bits}', quadrant_frames, fps, bits)),
            '-frames:v', str(fps * seconds), '-preset', 'ultrafast',
            '-g', str(fps), *codec, '-colorspace', 'bt709', '-color_primaries', 'bt709', '-color_trc', 'bt709',
            '-color_range', 'tv', kept_clips.OUTPUT]


def quadrant_clip(fps, bits, seconds=6):
    """The five arrangements at `fps`, H.264 8-bit or HEVC 10-bit (BT.709, limited range), for hardware decoding."""
    from test_quality_tiers_mpv import ffmpeg
    tool = ffmpeg()
    if tool is None:
        pytest.skip('no FFmpeg to make the clip')
    return kept_clips.encoded(f'quadrants-{bits}.mkv', tool, quadrant_arguments(fps, bits, seconds), timeout=600)


def window_points(hwnd, points):
    """The (R, G, B) of the window at `points`, read with PrintWindow."""
    rect = wintypes.RECT()
    user32.GetClientRect(hwnd, ctypes.byref(rect))
    w, h = rect.right, rect.bottom
    if w <= 0 or h <= 0:
        return None
    hdc = user32.GetDC(hwnd)
    mem = gdi32.CreateCompatibleDC(hdc)
    bmi = BITMAPINFOHEADER(ctypes.sizeof(BITMAPINFOHEADER), w, -h, 1, 32, 0, 0, 0, 0, 0, 0)
    bits = ctypes.c_void_p()
    dib = gdi32.CreateDIBSection(mem, ctypes.byref(bmi), 0, ctypes.byref(bits), None, 0)
    old = gdi32.SelectObject(mem, dib)
    ok = user32.PrintWindow(hwnd, mem, 3)    # PW_CLIENTONLY | PW_RENDERFULLCONTENT
    found = None
    if ok:
        found = []
        for x, y in points:
            b, g, r = ctypes.string_at(bits.value + (y * w + x) * 4, 3)
            found.append((r, g, b))
    gdi32.SelectObject(mem, old)
    gdi32.DeleteObject(dib)
    gdi32.DeleteDC(mem)
    user32.ReleaseDC(hwnd, hdc)
    return tuple(found) if found else None


def luma(rgb):
    return 0.2126 * rgb[0] + 0.7152 * rgb[1] + 0.0722 * rgb[2]


# the quadrants' centres (the colours), and 2 pixels inside each from the middle lines (the geometry: the luma there,
# which the chroma's spread across a boundary does not change)
CENTRES = ((QW // 4, QH // 4), (3 * QW // 4, QH // 4), (QW // 4, 3 * QH // 4), (3 * QW // 4, 3 * QH // 4))
EDGES = ((QW // 2 - 3, QH // 2 - 3), (QW // 2 + 2, QH // 2 - 3), (QW // 2 - 3, QH // 2 + 2), (QW // 2 + 2, QH // 2 + 2))


def nearest(rgb):
    """The colour of COLOURS a read is (a desktop may show them a little off, up to about 23 codes), or None."""
    gaps = [max(abs(a - b) for a, b in zip(rgb, colour)) for colour in COLOURS]
    best = min(range(len(COLOURS)), key=gaps.__getitem__)
    return best if gaps[best] <= 40 else None


def arrangement(values, table=None):
    """Which of the five arrangements a read shows, or None: its centres' colours in an arrangement's order (and
    within 6 codes of `table`, mpv's own rendering of each colour), the luma 2 pixels inside each quadrant within 8
    of its centre's."""
    centres, edges = values[:4], values[4:]
    found = [nearest(c) for c in centres]
    k = next((k for k in range(5) if found == [(k + q) % 5 for q in range(4)]), None)
    if k is None:
        return None
    if table is not None and any(max(abs(a - b) for a, b in zip(seen, table[c])) > 6
                                 for seen, c in zip(centres, found)):
        return None
    if any(abs(luma(edge) - luma(centre)) > 8 for edge, centre in zip(edges, centres)):
        return None
    return k


def colour_table(reads):
    """mpv's own rendering of each colour: the mean of the quadrant centres that show it."""
    seen = {}
    for values in reads:
        if arrangement(values) is not None:
            for rgb in values[:4]:
                seen.setdefault(nearest(rgb), []).append(rgb)
    return {c: tuple(sum(v[i] for v in rgbs) / len(rgbs) for i in range(3)) for c, rgbs in seen.items()}


# a stage before Motion that changes the planes' sizes, as a doubler and a chroma upscaler do: luma at twice its
# size, chroma at luma's
PLANES_BEFORE = '''//!HOOK LUMA
//!BIND HOOKED
//!WIDTH HOOKED.w 2 *
//!HEIGHT HOOKED.h 2 *
//!DESC test planes before
vec4 hook() { return HOOKED_tex(HOOKED_pos); }

//!HOOK CHROMA
//!BIND HOOKED
//!BIND LUMA
//!WIDTH LUMA.w
//!HEIGHT LUMA.h
//!OFFSET ALIGN
//!DESC test planes before
vec4 hook() { return HOOKED_tex(HOOKED_pos); }
'''


@pytest.mark.parametrize('api, bits, before', [('d3d11', 8, False), ('vulkan', 8, False), ('d3d11', 10, False),
                                               ('vulkan', 10, False), ('d3d11', 8, True), ('vulkan', 8, True)])
def test_every_frame_reaches_motion_in_its_colours_from_hardware_decoding(api, bits, before, tmp_path):
    """The frames mpv skips reach Motion as the decoder gives them (NV12, P010; BT.709, limited range, 1920x1080, on
    the GPU's own decoder): shown at a forced phase (each refresh the frame before the current one), every picture is
    one of the clip's arrangements in its colours (within 6 codes of mpv's own rendering of each) and at its place,
    the one mpv never shows (it skips it) among them; without Motion mpv shows the others. `before`: also behind a
    stage that changes the planes' sizes before Motion."""
    hwdec = {'d3d11': 'd3d11va', 'vulkan': 'vulkan'}[api]
    with RealRefreshes(api, extra=[f'--hwdec={hwdec}'], size=(QW, QH)) as run:
        hz = run.hz
        if not hz or abs(hz - 120) > 1:
            pytest.skip(f'the display runs at {hz} Hz: this is the 120 Hz case')
        fps = 150
        clip = quadrant_clip(fps, bits)
        jitter = random.Random(bits)

        def read(hwnd):
            # a read at 1920x1080 takes about two refreshes: a random wait keeps it from locking to every other one
            time.sleep(jitter.uniform(0.0, 0.012))
            return window_points(hwnd, CENTRES + EDGES)
        shown = {}
        first = []
        if before:
            first = [tmp_path / 'planes-before.glsl']
            first[0].write_text(PLANES_BEFORE, encoding='utf-8')
        samples = run.sample({}, first, fps, seconds=3.0, clip=clip, read=read)
        assert run.query('hwdec-current') == hwdec, run.query('hwdec-current')
        shown['skip'] = [arrangement(v) for v, _ in samples]
        misses = [v for v, _ in samples if arrangement(v) is None][:2]
        table = colour_table(v for v, _ in samples)
        assert sorted(table) == list(range(5)), table
        # the lighter form at phase 0 shows the frame before the current one as it is
        shader = motion.shader_file(QW, QH, 'sdr', tmp_path, faster=motion.LIGHTER)
        opts = dict(motion.shader_opts('smooth', hz, fps, faster=True), motion_t='0.0')
        samples = run.sample(opts, first + [shader], fps, seconds=3.0, clip=clip, read=read, load=False)
        shown['motion'] = [arrangement(v, table) for v, _ in samples]
        misses += [v for v, _ in samples if arrangement(v, table) is None][:2]
        print(f'{api} {bits}-bit{" behind a stage" if before else ""}: arrangements without Motion '
              f'{sorted(set(shown["skip"]) - {None})}, with Motion {sorted(set(shown["motion"]) - {None})}; reads '
              f'matching none: {[s.count(None) for s in shown.values()]} of {[len(s) for s in shown.values()]}; '
              f'mpv\'s colours {[tuple(round(v) for v in table[c]) for c in range(5)]}')
        assert None not in shown['skip'], misses
        assert len(set(shown['skip'])) == 4, shown['skip'][:20]          # mpv skips one arrangement
        assert shown['motion'].count(None) <= 2, (shown['motion'][:40], misses)     # a read across a change
        assert set(shown['motion']) - {None} == set(range(5)), shown['motion'][:40]
