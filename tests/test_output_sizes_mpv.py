# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""The whole picture chain at the output sizes of wide, ultrawide and odd screens: 2560x1080,
3440x1440, 5120x1440, 1365x767 and 1919x1081, on Vulkan and Direct3D 11 (real mpv,
vo=gpu-next). Run with LUXACRIS_INTEGRATION=1 on Windows.

Two tiers: the integration tier runs one source at the two sizes that differ most (5120x1440:
Double then Downscale, pillarboxed; 1919x1081: Downscale at 0.9995, one row of letterbox) on
both APIs. The full matrix (three sources x five sizes x both APIs) is marked `release` and runs
before a release (LUXACRIS_RELEASE_TESTS=1, scripts/test_tiers.py --release).

Each source plays in a native child window sized in device pixels with SetWindowPos: a
top-level window cannot be larger than the desktop (Windows clamps it to about 3844x2108 on
this 4K screen), a child window can, and mpv renders at its size. The top-level window is
off-screen and never activates; the foreground window is sampled throughout.

The chain is the player's (config.PIPELINE): Restore, Deband, Double, Downscale, Sharpen
and Dither (error diffusion at the
swapchain's depth), each from the generator the player calls. The player's rows predict from
the window whether Double and Downscale run (picture_status.Scaling.doubles and .downscale_range),
and here libplacebo must agree at every size. The picture is compared with mpv's own scalers on the same frame (no shaders): along
the edge rows and columns of the picture and through its middle it stays within a few codes,
and the soft bars in the clip sit at the same place, so no stage leaves an edge unwritten or
moves the picture.
"""
import ctypes
from ctypes import wintypes
import os
from pathlib import Path
import time

import pytest

from conftest import background_window
from luxacris import dither, doubler, downscale, picture_status as ps, pmp_deband, rca, sharpen, upscale
from luxacris.config import (DOUBLER, picture_properties, with_debander, with_dither, with_doubler,
                          with_downscaler, with_restorer, with_sharpener, with_upscaler)
from test_display_output_mpv import Foreground

pytestmark = [pytest.mark.integration, pytest.mark.skipif(os.name != 'nt', reason='Requires Windows GPU desktop and mpv'),
              pytest.mark.skipif(not doubler.shipped('clean'), reason='Double Movie weights are not in this build')]

SIZES = ((2560, 1080), (3440, 1440), (5120, 1440), (1365, 767), (1919, 1081))
QUICK = ('hd', ((5120, 1440), (1919, 1081)))      # the integration tier's source and sizes
# name -> (width, height, bits): HD 16:9 (shown 1:1, doubled, downscaled), a 2.39:1 UHD scope
# picture (downscaled at every size, at ratios from 0.355 to 0.9) and a small scope picture
# (doubled at every ultrawide size, doubled 2x exactly at 2560x1080).
SOURCES = {'hd': (1920, 1080, 8), 'scope-uhd': (3840, 1608, 10), 'scope-small': (1280, 536, 8)}
# Edge and middle lines of the picture against mpv's scalers (green channel, 8-bit codes, after a
# 9-pixel running mean, which leaves the dithers' noise out). Measured: the 15
# cases of each API in two runs: largest 3.3 (the left edge of the doubled 1280x536 picture).
# An edge row or column left black would differ by the picture's level there, 45 codes or more.
LINE_LIMIT = 6.0
SHIFTS = range(-3, 4)
# Waits. A step that makes libplacebo compile (the first frame, a new size, a new chain) holds
# mpv's core until the compile ends: on Direct3D 11 FXC takes minutes for Restore and Double
# with an empty shader cache (its log: "translating HLSL to DXBC (slow!)"); Vulkan takes
# seconds. Plain queries answer at once.
COMPILE_S = {'d3d11': 420, 'vulkan': 60}
QUERY_S = 30


def bar(t):
    """A soft bar's depth at distance t (in half-widths) from its centre: flat to 0.5, then a
    smooth fall to 0 at 1, so no scaler rings on it."""
    import math
    t = abs(t)
    return 1.0 if t <= 0.5 else 0.0 if t >= 1 else 0.5 + 0.5 * math.cos(math.pi * (t - 0.5) / 0.5)


def make_clip(path, w, h, bits, frames=4, fps=4):
    """A Y4M clip: a horizontal ramp with two soft vertical and two soft horizontal dark bars
    (at 30/70 % and 35/65 %), gentle chroma ramps; `bits` 8 or 10."""
    scale, size = (1, 1) if bits == 8 else (4, 2)
    vbars = [(0.3 * w, w / 48), (0.7 * w, w / 48)]
    hbars = [(0.35 * h, h / 54), (0.65 * h, h / 54)]
    base = [60 + 120 * x / w - 40 * sum(bar((x - c) / r) for c, r in vbars) for x in range(w)]

    def samples(values):
        return b''.join(int(round(v * scale)).to_bytes(size, 'little') for v in values)
    rows = {}
    luma = []
    for y in range(h):
        d = round(40 * sum(bar((y - c) / r) for c, r in hbars), 1)
        if d not in rows:
            rows[d] = samples(v - d for v in base)
        luma.append(rows[d])
    cw, ch = w // 2, h // 2
    u = samples(128 + 16 * (x / cw - 0.5) for x in range(cw)) * ch
    v = b''.join(samples([128 + 16 * (y / ch - 0.5)] * cw) for y in range(ch))
    frame = b'FRAME\n' + b''.join(luma) + u + v
    with path.open('wb') as out:
        out.write(f'YUV4MPEG2 W{w} H{h} F{fps}:1 Ip A1:1 {"C420jpeg" if bits == 8 else "C420p10"}\n'.encode())
        for _ in range(frames):
            out.write(frame)
    return path


@pytest.fixture(scope='module')
def clips(tmp_path_factory):
    """name -> the clip, made on first use."""
    folder = tmp_path_factory.mktemp('output-sizes')
    made = {}

    def clip(name):
        if name not in made:
            made[name] = make_clip(folder / f'{name}.y4m', *SOURCES[name])
        return made[name]
    return clip


class Image:
    """A screenshot's green channel, read row by row (no numpy in the product's Python)."""

    def __init__(self, path):
        from PySide6.QtGui import QImage
        image = QImage(str(path)).convertToFormat(QImage.Format.Format_RGB888)
        self.width, self.height, self.stride = image.width(), image.height(), image.bytesPerLine()
        self.data = bytes(image.constBits())

    def row(self, y, x0=0, x1=None):
        start = y * self.stride
        return list(self.data[start + 3 * x0 + 1:start + 3 * (self.width if x1 is None else x1):3])

    def column(self, x, y0=0, y1=None):
        return [self.data[y * self.stride + 3 * x + 1] for y in range(y0, self.height if y1 is None else y1)]


def smooth(values, n=9):
    sums = [0]
    for v in values:
        sums.append(sums[-1] + v)
    return [(sums[i + n] - sums[i]) / n for i in range(len(values) - n + 1)]


def line_error(a, b):
    """Largest difference of the 9-pixel running means of two lines."""
    return max(abs(p - q) for p, q in zip(smooth(a), smooth(b)))


def best_shift(a, b):
    """The shift of line a against line b (in pixels) that matches them best."""
    n = len(a)
    def cost(s):
        return sum(abs(a[i + s] - b[i]) for i in range(8, n - 8)) / (n - 16)
    return min(SHIFTS, key=cost)


class Session:
    """mpv in a native child window of an off-screen, never-activated top-level window."""

    def __init__(self, tmp_path, api):
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QApplication, QWidget
        from luxacris.backend import MpvBackend
        self.app = QApplication.instance() or QApplication([])
        self.foreground = Foreground()
        self.foreground.sample()
        self.top = QWidget()
        self.top.resize(200, 120)
        background_window(self.top)
        self.child = QWidget(self.top)
        self.child.setAttribute(Qt.WidgetAttribute.WA_NativeWindow)
        self.child.setGeometry(0, 0, 160, 90)
        self.top.show()
        self.backend = MpvBackend()
        self.responses, self.errors = {}, []
        self.restarts = 0         # playback-restart events: a loaded file's first frame
        self.backend.event.connect(self._event)
        self.backend.error.connect(self.errors.append)
        self.log = tmp_path / f'mpv-{api}.log'
        self.slow = COMPILE_S[api]
        self.log_seen = 0
        self.props = {}           # what was last set: only changes are sent
        self.backend.start(int(self.child.winId()), web=False,
                           extra=['--ao=null', '--loop-file=inf', '--hwdec=no', '--osd-level=0',
                                  # 8-bit screenshots, lightly compressed: the comparison reads 8-bit
                                  # codes, and a 16-bit PNG of 5120x1440 took about a second to write.
                                  '--screenshot-high-bit-depth=no', '--screenshot-png-compression=1',
                                  f'--log-file={self.log}'])
        self.wait(lambda: self.backend.connected or self.errors)
        assert not self.errors, self.errors

    def _event(self, message):
        if 'request_id' in message:
            self.responses[message['request_id']] = message
        elif message.get('event') == 'playback-restart':
            self.restarts += 1

    def wait(self, condition, timeout=30, what='mpv'):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            self.app.processEvents()
            self.foreground.sample()
            if condition():
                return True
            time.sleep(0.02)
        raise AssertionError(f'Timed out waiting for {what}')

    def reply(self, *command, timeout=QUERY_S):
        request = self.backend.command(*command)
        self.wait(lambda: request in self.responses, timeout, f'mpv to answer {command[:2]}')
        return self.responses.pop(request)

    def query(self, prop, timeout=QUERY_S):
        return self.reply('get_property', prop, timeout=timeout).get('data')

    def set(self, props):
        """Set the picture properties that differ from the last set (each set re-renders the
        picture); libplacebo compiles what is new (a compile-bearing step)."""
        for key, value in props.items():
            value = list(value) if isinstance(value, (list, tuple)) else value
            if self.props.get(key, object()) == value:
                continue
            response = self.reply('set_property', key, value, timeout=self.slow)
            assert response.get('error') == 'success', (key, value, response)
            self.props[key] = value

    def resize(self, w, h):
        """The window's client area in device pixels (SetWindowPos: no DPI rounding)."""
        flags = 0x0002 | 0x0004 | 0x0010          # SWP_NOMOVE | SWP_NOZORDER | SWP_NOACTIVATE
        user32 = ctypes.windll.user32
        user32.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                        ctypes.c_int, wintypes.UINT]
        assert user32.SetWindowPos(int(self.child.winId()), None, 0, 0, w, h, flags)
        # A new size re-renders the picture: a compile-bearing step.
        self.wait(lambda: (lambda o: (o or {}).get('w') == w and (o or {}).get('h') == h)(
            self.query('osd-dimensions', self.slow)), self.slow, f'mpv to render at {w}x{h}')
        return self.query('osd-dimensions')

    def passes(self, timeout=QUERY_S):
        """Pass names of the last fresh frame and the last redraw (OUTPUT hooks run in both)."""
        passes = self.query('vo-passes', timeout) or {}
        return {p.get('desc', '') for kind in ('fresh', 'redraw') for p in passes.get(kind) or []}

    def screenshot(self, path):
        response = self.reply('screenshot-to-file', str(path), 'window', timeout=self.slow)
        assert response.get('error') == 'success', response
        return Image(path)

    def failures(self):
        """Warnings and errors of the renderer in mpv's log ([w] and [e] lines) since the last call."""
        lines = (self.log.read_text(encoding='utf-8', errors='replace') if self.log.is_file() else '').splitlines()
        new, self.log_seen = lines[self.log_seen:], len(lines)
        return [line for line in new if ('][e][' in line or '][w][' in line) and '[vo/' in line
                and "swap chain's output information" not in line and '(slow!)' not in line]

    def close(self):
        pid = self.backend.process.processId()
        self.backend.close()
        self.top.close()
        self.app.processEvents()
        self.foreground.check(pid)


# Pass names (//!DESC) by stage: what vo-passes lists when the stage runs.
STAGES = {'restore': 'RCA ', 'deband': 'PMP ', 'double': 'DBL ', 'upscale': 'luxacris upscale ',
          'downscale': 'luxacris downscale ',
          'sharpen': 'luxacris sharpen ',
          'dither': 'luxacris dither (error diffusion'}


def ran(passes):
    return {stage for stage, prefix in STAGES.items() if any(p.startswith(prefix) for p in passes)}


def chain(params, rect, target, depth, mma, folder):
    """The player's properties with every stage on (Rescale: Double, Upscale, Downscale), for this
    source, picture size and output (as PlayerWindow.apply_picture builds them)."""
    props = picture_properties(scaler=DOUBLER)
    props = with_debander(props, pmp_deband.shader_file(pmp_deband.video_format(params), 'compressed', folder))
    props = with_doubler(props, doubler.shader_file(doubler.video_format(params), 'clean', folder, mma=mma))
    props = with_upscaler(props, upscale.shader_file(folder))
    props = with_downscaler(props, downscale.shader_file(downscale.transfer(params), folder))
    trc = sharpen.transfer(target)
    props = with_sharpener(props, sharpen.shader_file('medium', trc, folder))
    props = with_restorer(props, rca.shader_file(rca.video_format(params), 'compressed', folder, mma=mma))
    return with_dither(props, 'ed', depth, dither.shader_file(depth, folder))


def reference():
    """mpv's own scalers and its default dither, nothing of ours."""
    props = {**picture_properties(scaler=DOUBLER), 'deband': False}
    return with_dither(props, 'static')


def expected(scale):
    """The stages that run for a Scaling: Double, Upscale and Downscale by the player's own rules
    (Rescale's policy: Upscale and Downscale take what is left after the doubler)."""
    double = scale.doubles
    after = ps.doubled(scale) if double else scale
    return ({'restore', 'deband', 'sharpen', 'dither'} | ({'double'} if double else set())
            | ({'upscale'} if after.upscales else set()) | ({'downscale'} if after.downscale_range else set()))


@pytest.fixture(scope='module')
def sessions(tmp_path_factory):
    """api -> one mpv for every source and size of that API in this module (a source is a
    loadfile, not a new process); a case that fails closes its mpv, so the next one starts afresh."""
    opened = {}

    def session(api):
        if api not in opened:
            start = time.monotonic()
            with pytest.MonkeyPatch.context() as patch:
                patch.setenv('LUXACRIS_GPU_API', api)
                opened[api] = Session(tmp_path_factory.mktemp(f'mpv-{api}'), api)
            print(f'{api}: mpv open in {time.monotonic() - start:.1f} s')
        return opened[api]
    session.opened = opened
    yield session
    for api, item in opened.items():
        start = time.monotonic()
        item.close()
        print(f'{api}: mpv closed in {time.monotonic() - start:.1f} s')


def check(api, source, sizes, clips, sessions, tmp_path):
    """Play `source` and, at each size, compare the stages that run and the picture with the
    rows' prediction and with mpv's own scalers. Prints a line per size with each step's seconds."""
    from luxacris import matrix_cores
    session = sessions(api)
    try:
        start = time.monotonic()
        restarts = session.restarts
        session.reply('loadfile', str(clips(source)))
        session.wait(lambda: session.restarts > restarts, session.slow, 'the first frame')
        session.wait(lambda: (session.query('video-params') or {}).get('w') == SOURCES[source][0]
                     and (session.query('video-target-params') or {}).get('pixelformat'), QUERY_S, 'video-params')
        context = session.query('current-gpu-context')
        assert ('vk' in context) == (api == 'vulkan'), context
        params = session.query('video-params')
        swapchain = session.query('video-target-params/pixelformat')
        depth = dither.output_depth(swapchain)
        assert depth in (8, 10), swapchain
        mma = matrix_cores.decide(context)[0]
        print(f'{api} {source}: first frame in {time.monotonic() - start:.1f} s')
        for w, h in sizes:
            steps, clock = {}, [time.monotonic()]

            def lap(name):
                now = time.monotonic()
                steps[name], clock[0] = round(now - clock[0], 1), now
            osd = session.resize(w, h)
            rect = ps.video_rect(osd)
            scale = ps.scaling(params, None, osd)
            assert scale is not None, (osd, params)
            want = expected(scale)
            lap('resize')
            session.set(chain(params, rect, session.query('video-target-params'), depth, mma, tmp_path))
            seen = set()

            def settled():
                nonlocal seen
                seen = ran(session.passes(session.slow))
                return want <= seen
            session.wait(settled, session.slow, f'{sorted(want)} at {w}x{h}: ran {sorted(seen)}')
            lap('chain')
            # ...and nothing else, over several frames (4 fps): fresh frames and redraws.
            end = time.monotonic() + 1.0
            while time.monotonic() < end:
                seen |= ran(session.passes())
                time.sleep(0.1)
            assert seen == want, (w, h, scale, sorted(seen), sorted(want))
            lap('frames')
            shot = session.screenshot(tmp_path / f'{api}-{source}-{w}x{h}-chain.png')
            session.set(reference())
            session.wait(lambda: not ran(session.passes(session.slow)), session.slow, 'the reference picture')
            ref = session.screenshot(tmp_path / f'{api}-{source}-{w}x{h}-ref.png')
            lap('screenshots')
            assert (shot.width, shot.height) == (ref.width, ref.height) == (w, h)
            x0, y0 = osd['ml'], osd['mt']
            x1, y1 = x0 + rect[0], y0 + rect[1]
            lines = {'top': (shot.row(y0, x0, x1), ref.row(y0, x0, x1)),
                     'bottom': (shot.row(y1 - 1, x0, x1), ref.row(y1 - 1, x0, x1)),
                     'left': (shot.column(x0, y0, y1), ref.column(x0, y0, y1)),
                     'right': (shot.column(x1 - 1, y0, y1), ref.column(x1 - 1, y0, y1)),
                     'middle row': (shot.row((y0 + y1) // 2, x0, x1), ref.row((y0 + y1) // 2, x0, x1)),
                     'middle column': (shot.column((x0 + x1) // 2, y0, y1), ref.column((x0 + x1) // 2, y0, y1))}
            errors = {name: round(line_error(a, b), 2) for name, (a, b) in lines.items()}
            shifts = {name: best_shift(*lines[name]) for name in ('middle row', 'middle column')}
            # Outside the picture (pillar- or letterbox) stays black.
            outside = [shot.row(y, 0, w) for y in (range(0, y0) if y0 else ())][:1] + \
                      [shot.column(x, 0, h) for x in (range(0, x0) if x0 else ())][:1]
            lap('compare')
            report = (f'{api} {source} {w}x{h}: picture {rect[0]}x{rect[1]} ran {sorted(seen)} '
                      f'line error {errors} shift {shifts} seconds {steps}')
            print(report)
            assert all(v <= LINE_LIMIT for v in errors.values()), report
            assert set(shifts.values()) == {0}, report
            assert all(max(line) <= 2 for line in outside), report
        assert not session.failures(), session.failures()[:10]
        assert not session.errors, session.errors
    except BaseException:
        sessions.opened.pop(api).close()
        raise


@pytest.mark.parametrize('api', ['vulkan', 'd3d11'])
def test_the_whole_chain_at_the_widest_and_an_odd_output_size(api, clips, sessions, tmp_path):
    """HD at 5120x1440 (Double, then Downscale; pillarboxed) and at 1919x1081 (Downscale; one
    letterbox row): the two sizes of the full matrix that differ most."""
    source, sizes = QUICK
    check(api, source, sizes, clips, sessions, tmp_path)


@pytest.mark.release
@pytest.mark.parametrize('source', list(SOURCES))
@pytest.mark.parametrize('api', ['vulkan', 'd3d11'])
def test_the_whole_chain_at_wide_ultrawide_and_odd_output_sizes(api, source, clips, sessions, tmp_path):
    """Every source at every size: 15 cases per API, 30 in all."""
    check(api, source, SIZES, clips, sessions, tmp_path)
