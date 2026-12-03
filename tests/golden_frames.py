# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Golden frames: reference pictures of each plugin's shader on each GPU API, with a tolerance each.

Used by tests/test_golden_frames.py (LUXACRIS_INTEGRATION=1) and scripts/golden_frames.py, which
regenerates the references deliberately (docs/dev/testing.md, "Golden frames").

Each case renders one paused frame of a generated or stored input through one shader, or through a
chain of them in the player's order (`Case.chain`), in a window that is never shown
(luxacris/mpv_probe.py), with software decoding and plain scalers around the shaders so that only the
shaders are under test. Cases with `Case.steps` step that many frames forward before the reference
is taken. Two crops of the window's picture are kept (`Case.crops`, side by
side in one PNG under <set>/<api>/<case>.png). The tolerance of each reference is the
largest difference measured between repeat runs (`references.json`, with the number of runs, the
adapter, its driver and the mpv build they were measured with); its "effect" is the difference
the shader makes (the same crops without it), so a test can tell a shader that stopped running.

There is a reference set per mpv build and GPU driver (`references_for`): `references.json` with the pictures
above, and for each other build or driver `references-<set tag>.json` with its pictures under
<sets>/<set tag>/ (`set_tag`: the build's version line, then the driver and the build's files digest
as far as needed to tell it from the stored sets). A build is its version line and the digest of its files
(`mpv_version`, `files_digest`). A render is compared with the set of the build that rendered it and of the
GPU and driver it rendered on (its log's 'device'); a new build's or driver's set is made beside the others,
never over them.

The sets are this machine's: each holds the pictures of one GPU and driver, so they are kept in DATA (the
checkout's .cache/golden, or the folder LUXACRIS_GOLDEN names), never in the repository, which holds only the
stored inputs (INPUTS). A machine without a set for its build skips the cases until scripts/golden_frames.py
makes one.
"""
from dataclasses import dataclass
import hashlib
import json
import math
import os
from pathlib import Path
import re
import subprocess

ROOT = Path(__file__).resolve().parents[1]
DATA = Path(os.environ.get('LUXACRIS_GOLDEN') or ROOT / '.cache' / 'golden')
INPUTS = ROOT / 'tests' / 'data' / 'golden' / 'inputs'
REFERENCES = DATA / 'references.json'
APIS = ('vulkan', 'd3d11')
CROP = 96
# Dither's pattern turns with every render of the frame (luxacris/dither.py), and how often mpv renders a paused
# frame before its screenshot varies from start to start (a redraw more or less). So its cases fix the pattern at
# one orientation: the one the stored references were taken at (their screenshot was the frame's third render).
DITHER_PHASE = 6


def mpv_exe():
    """The mpv to render with, its Vulkan loader chosen as the player chooses it (luxacris.vulkan_loader.prepare:
    the build's own on the PATH it inherits where Windows has none)."""
    path = os.environ.get('LUXACRIS_MPV') or str(ROOT / '.tools' / 'mpv-patched' / 'mpv.exe')
    from luxacris.vulkan_loader import prepare
    prepare(path)
    return path


# ------------------------------------------------------------------ inputs (deterministic y4m)

def _clip(v, lo, hi):
    return lo if v < lo else hi if v > hi else v


def scene(w, h, top):
    """Luma code values (0..top) of the test scene: a smooth ramp (top), rings of rising frequency
    (middle) and a checker of sharp edges with one-pixel lines (bottom right)."""
    rows = []
    for y in range(h):
        row = []
        for x in range(w):
            if y < h // 3:
                v = 0.08 + 0.84 * x / (w - 1)                                    # ramp
            elif x < w // 2:
                cx, cy = w / 4, h * 2 / 3
                r2 = ((x - cx) ** 2 + (y - cy) ** 2) / (h * h)
                v = 0.5 + 0.38 * math.cos(2 * math.pi * 40 * r2)                 # rings (zone plate)
            else:
                v = 0.2 if ((x // 24) + (y // 24)) % 2 else 0.8                  # checker
                if x % 24 == 12 or y % 24 == 12:
                    v = 1.0 - v                                                  # one-pixel lines
            row.append(_clip(round(v * top), 0, top))
        rows.append(row)
    return rows


def banded(w, h, top, step):
    """A slow diagonal ramp quantised to `step` codes: visible bands (Deband's input)."""
    return [[_clip(round((0.25 + 0.5 * (x + 0.6 * y) / (w + 0.6 * h)) * top / step) * step, 0, top)
             for x in range(w)] for y in range(h)]


class Noise:
    """Deterministic noise of about `sigma` codes RMS (a fixed LCG and the sum of four uniforms), so
    the noisy input never depends on a library's random generator."""
    def __init__(self, sigma, seed=1):
        self.sigma, self.state = sigma, seed

    def __call__(self):
        total = 0.0
        for _ in range(4):
            self.state = (1103515245 * self.state + 12345) % (1 << 31)
            total += self.state / (1 << 31)
        return (total - 2.0) * self.sigma * 3 ** 0.5       # four uniforms: variance 1/3


def noisy(rows, top, noise):
    """rows with noise() added to every code."""
    return [[_clip(round(c + noise()), 0, top) for c in row] for row in rows]


def write_y4m(path, luma, bits=8, frames=3, chroma_noise=None, tint=1.0, chroma=None):
    """A 4:2:0 y4m of `frames` identical frames; chroma is a gentle horizontal tint, `tint` times
    its usual size (with chroma_noise(), a Noise, added when given), or `chroma`: its (u, v) rows.
    An odd width or height has its chroma rounded up, as in decoded video."""
    h, w = len(luma), len(luma[0])
    top = (1 << bits) - 1
    if chroma is None:
        u, v = tint_planes(w, h, bits, tint)
    else:
        u, v = chroma
    if chroma_noise is not None:
        u, v = noisy(u, top, chroma_noise), noisy(v, top, chroma_noise)
    return write_frames(path, [(luma, u, v)] * frames, bits)


def tint_planes(w, h, bits, tint=1.0):
    """The gentle chroma tint of write_y4m: (u, v) rows at the 4:2:0 chroma size."""
    top, mid = (1 << bits) - 1, 1 << (bits - 1)
    cw, ch = (w + 1) // 2, (h + 1) // 2
    u = [[_clip(mid + round((x / cw - 0.5) * 0.25 * tint * top), 0, top) for x in range(cw)] for _ in range(ch)]
    v = [[_clip(mid - round((y / ch - 0.5) * 0.2 * tint * top), 0, top) for _ in range(cw)] for y in range(ch)]
    return u, v


def colour_planes(w, h, bits):
    """Chroma with detail of its own (Chroma's and the chains' input): the scene at the chroma size
    in both planes, opposite ways round, within a third of the code range around neutral."""
    top, mid = (1 << bits) - 1, 1 << (bits - 1)
    rows = scene((w + 1) // 2, (h + 1) // 2, 1000)
    u = [[_clip(mid + round((c / 1000 - 0.5) * 0.33 * top), 0, top) for c in row] for row in rows]
    v = [[_clip(mid - round((c / 1000 - 0.5) * 0.33 * top), 0, top) for c in row] for row in rows]
    return u, v


def write_frames(path, frames, bits=8):
    """A 4:2:0 y4m of `frames`, each (luma, u, v) rows."""
    h, w = len(frames[0][0]), len(frames[0][0][0])

    def plane(rows):
        if bits == 8:
            return bytes(c for row in rows for c in row)
        return b''.join(c.to_bytes(2, 'little') for row in rows for c in row)
    colour = 'C420jpeg' if bits == 8 else f'C420p{bits}'
    with open(path, 'wb') as out:
        out.write(f'YUV4MPEG2 W{w} H{h} F24:1 Ip A1:1 {colour}\n'.encode())
        for y, u, v in frames:
            out.write(b'FRAME\n' + plane(y) + plane(u) + plane(v))
    return Path(path)


def hdr_levels(rows):
    """10-bit limited-range codes of a scene made with top 1023, at everyday HDR levels (signal 0.05..0.6:
    in PQ about 0.1..250 nits). The full range reaches thousands of nits and clips in the 8-bit picture,
    where a change of one code flips a channel between 0 and 255 and the APIs differ by whole codes."""
    return [[64 + round(c * 0.6 * 876 / 1023) for c in row] for row in rows]


def encode(source, path, ovc, ovcopts):
    """Encode the y4m `source` into `path` (Matroska) with the bundled mpv, in no window, and delete
    `source`: the stored inputs (scripts/golden_frames.py --inputs remakes them)."""
    subprocess.run([mpv_exe(), '--no-config', '--really-quiet', str(source), f'--o={path}', f'--ovc={ovc}',
                    f'--ovcopts={ovcopts}', '--of=matroska'],
                   check=True, capture_output=True, stdin=subprocess.DEVNULL, timeout=300,
                   creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    Path(source).unlink()
    return Path(path)


def restore_input(path):
    """Restore's input: the scene as low-bitrate H.264 (blocks and ringing), stored in tests/data
    so a different libx264 cannot change it (scripts/golden_frames.py --inputs remakes it)."""
    source = Path(path).with_suffix('.y4m')
    write_y4m(source, scene(640, 360, 255), frames=6)
    return encode(source, path, 'libx264', 'preset=medium,crf=36,threads=1')


def restore10_input(path):
    """Restore's 10-bit HDR input: the scene at everyday HDR levels (hdr_levels) as low-bitrate 10-bit
    HEVC, the codec of HDR films, stored like restore.mkv. It is untagged: the case tags it PQ."""
    source = Path(path).with_suffix('.y4m')
    write_y4m(source, hdr_levels(scene(640, 360, 1023)), bits=10, frames=6, tint=0.25)
    return encode(source, path, 'libx265', 'preset=medium,crf=34,x265-params=pools=1:frame-threads=1:log-level=error:info=0')


STORED = {'restore.mkv': restore_input, 'restore10.mkv': restore10_input}


# ------------------------------------------------------------------ cases

@dataclass(frozen=True)
class Stage:
    """One shader of a case: a plugin, its preset and form (plugin_shaders.shader_file's keywords)."""
    plugin: str             # luxacris.plugin_shaders.PLUGINS
    preset: str = None
    mma: bool = False       # the matrix-core variant (Vulkan on a GPU with VK_KHR_cooperative_matrix)
    luma_only: bool = False
    after: str = ''
    doubled: bool = False


# Tags and outputs of the HDR cases: the source tagged PQ or HLG BT.2020, a PQ BT.2020 output with nothing
# to tone-map (the target's peak is PQ's).
TAG_PQ = '--vf=format=gamma=pq:primaries=bt.2020:colormatrix=bt.2020-ncl'
TAG_HLG = '--vf=format=gamma=hlg:primaries=bt.2020:colormatrix=bt.2020-ncl'
PQ_OUT = ('--target-trc=pq', '--target-prim=bt.2020', '--target-peak=10000', '--tone-mapping=clip',
          '--hdr-compute-peak=no')
PAN = 6                 # pixels Motion's input moves per frame
PAN_FRAMES = 5


def motion_args():
    """Motion's options: the Smooth level for 24 fps on 120 Hz with the shown phase forced halfway between
    two frames (motion.shader_opts), so the picture never depends on the display's timing."""
    from luxacris import motion
    opts = motion.shader_opts('smooth', 120.0, 24.0, phase=0.5)
    return ('--glsl-shader-opts=' + ','.join(f'{k}={v}' for k, v in opts.items()), '--video-sync=display-resample')


@dataclass(frozen=True)
class Case:
    name: str
    plugin: str             # luxacris.plugin_shaders.PLUGINS, or 'chain' for a chain of `chain`'s stages
    source: tuple           # (w, h) of the input
    window: tuple           # (w, h) of the window it is shown in
    crops: tuple            # ((x, y), (x, y)): top-left corners of the two CROP x CROP crops
    bits: int = 8           # the input's depth (and the depth the plane shaders are made for, at most 10)
    args: tuple = ()        # mpv options of the case
    apis: tuple = APIS      # the APIs it runs on
    mma: bool = False       # the matrix-core variant (Vulkan on a GPU with VK_KHR_cooperative_matrix)
    preset: str = None      # the plugin's preset (plugin_shaders.shader_file)
    luma_only: bool = False  # Restore's luma-only form
    after: str = ''         # Denoise after the Dolby Vision enhancement layer, for this chroma siting
    trc: str = 'sdr'        # the source's transfer, as its args tag it
    output: str = 'sdr'     # the output's transfer, as its args set it
    input: str = None       # what make_input writes (None: the plugin's usual input)
    steps: int = 0          # frames stepped forward before the picture is taken
    depth: int = 8          # bits per channel of the picture taken (8, or 16 for a 10-bit output)
    chain: tuple = ()       # a chain: its Stages, in config.PIPELINE order
    cores: bool = False     # a chain on Vulkan runs Restore's and Double's matrix-core variants, as the player does
    float32: bool = False   # the output stages in 32-bit float where the build has them, as the player runs Dither at 10 bits
    since: str = ''         # the day the case was added (YYYY-MM-DD): a set made before it holds none of it (keys_of)

    def stages(self, api=''):
        """The shaders it renders, in order (one Stage, or the chain's)."""
        if not self.chain:
            return (Stage(self.plugin, self.preset, self.mma, self.luma_only, self.after),)
        cores = self.cores and api == 'vulkan'
        return tuple(Stage(s.plugin, s.preset, s.mma or (cores and s.plugin in ('restore', 'double')), s.luma_only,
                           s.after, s.doubled) for s in self.chain)

    @property
    def plugins(self):
        return tuple(s.plugin for s in self.stages())

    def unavailable(self):
        """Why a plugin of the case cannot run in this build ('' when every one can): the case is skipped,
        never rendered with something else in its place."""
        from luxacris import plugin_shaders
        from luxacris.picture_status import DOUBLER_NAMES
        for s in self.stages():
            if not plugin_shaders.available(s.plugin, s.preset):
                name = (DOUBLER_NAMES.get(plugin_shaders.double_preset(s.preset)[0], 'Double') if s.plugin == 'double'
                        else plugin_shaders.LABELS[s.plugin])
                return f'{name} is not shipped in this build'
        return ''

    def make_input(self, folder):
        folder = Path(folder)
        w, h = self.source
        kind = self.input
        if kind is None and self.plugin == 'restore':
            return INPUTS / 'restore.mkv'
        if kind in STORED:
            return INPUTS / kind
        path = folder / f'{self.name}.y4m'
        if kind == 'colour':        # chroma with detail of its own
            return write_y4m(path, scene(w, h, 255), chroma=colour_planes(w, h, 8))
        if kind == 'colour10':
            return write_y4m(path, hdr_levels(scene(w, h, 1023)), bits=10, chroma=colour_planes(w, h, 10))
        if kind == 'scene10':
            return write_y4m(path, hdr_levels(scene(w, h, 1023)), bits=10, tint=0.25)
        if kind == 'banded10':      # bands of 8 codes: 2 of the 8-bit case's 3
            return write_y4m(path, banded(w, h, 1023, 8), bits=10)
        if kind == 'ramp16':        # finer than the 10-bit output, for Dither at 10 bits
            return write_y4m(path, banded(w, h, 65535, 1), bits=16)
        if kind == 'pan':           # the scene moving PAN pixels to the left every frame
            wide = scene(w + PAN * PAN_FRAMES, h, 255)
            chroma = tint_planes(w, h, 8)
            return write_frames(path, [([row[PAN * k:PAN * k + w] for row in wide], *chroma)
                                       for k in range(PAN_FRAMES)])
        if kind in ('noisy-frames', 'noisy10'):     # a new draw of the noise on every frame, as in video
            bits = 10 if kind == 'noisy10' else 8
            top = (1 << bits) - 1
            clean = hdr_levels(scene(w, h, 1023)) if bits == 10 else scene(w, h, 255)
            frames = []
            for k in range(6):
                noise = Noise(4.0 * (1 << (bits - 8)), seed=k + 1)
                luma = noisy(clean, top, noise)
                u, v = tint_planes(w, h, bits, 0.25 if bits == 10 else 1.0)
                frames.append((luma, noisy(u, top, noise), noisy(v, top, noise)))
            return write_frames(path, frames, bits)
        if kind is not None:
            raise ValueError(f'{self.name}: no input {kind!r}')
        if self.plugin == 'deband':
            return write_y4m(folder / 'deband.y4m', banded(*self.source, 255, 3))
        if self.plugin == 'dither':
            return write_y4m(folder / 'dither.y4m', banded(*self.source, 1023, 1), bits=10)
        if self.plugin == 'denoise':
            # On the clean scene Denoise is nearly a no-op: noise of 4 codes on every plane
            noise = Noise(4.0)
            return write_y4m(folder / f'{self.name}.y4m', noisy(scene(*self.source, 255), 255, noise), chroma_noise=noise)
        if self.bits != 8:
            # Sharpen's PQ case (tagged PQ by its args): a 10-bit limited-range scene at everyday HDR
            # levels with a faint tint (hdr_levels)
            return write_y4m(folder / f'{self.name}.y4m', hdr_levels(scene(*self.source, 1023)), bits=self.bits,
                             tint=0.25)
        return write_y4m(folder / f'{self.name}.y4m', scene(*self.source, 255))

    def shaders(self, folder, api='', phase=DITHER_PHASE):
        """Its shaders (luxacris.plugin_shaders, the one place that names the generators), in order. The plane
        shaders are made for the input's size and depth (as the player makes them for that video on `api`),
        Motion's for the window's size; Dither's pattern at `phase` (None: turning with every render, as shipped)."""
        from luxacris import plugin_shaders
        out = []
        for s in self.stages(api):
            size = self.window if s.plugin == 'motion' else self.source
            source = plugin_shaders.Source(*size, min(self.bits, 10), self.trc)
            out.append(plugin_shaders.shader_file(s.plugin, source, folder, preset=s.preset, mma=s.mma, api=api,
                                                  luma_only=s.luma_only, after=s.after, doubled=s.doubled,
                                                  output=self.output, phase=phase))
        return out

    def shader(self, folder, api=''):
        """The shader of a one-plugin case."""
        shader, = self.shaders(folder, api)
        return shader


def wanted_passes(shader):
    """What the render waits for: the longest start every pass name of the shader file shares
    (read from the file, so a renamed pass needs no change here)."""
    from luxacris.user_shaders import descriptions

    names = descriptions(shader)
    prefix = os.path.commonprefix(names).strip() if names else ''
    if not prefix:
        raise ValueError(f'{Path(shader).name}: its passes share no name ({names[:3]})')
    return (prefix,)


# Plain scalers and no dithering around the shader, so that only the shader is under test (Dither's
# cases set the depth its shader expects, as dither.properties('ed', bits) does).
PLAIN = ('--scale=bilinear', '--cscale=bilinear', '--dscale=bilinear', '--dither=no', '--deband=no',
         '--linear-downscaling=no', '--sigmoid-upscaling=no', '--correct-downscaling=no')
RINGS_CHECKER = ((60, 160), (400, 200))     # the rings and the checker of a 640x360 window
NOISY = ((60, 10), (400, 200))
RESTORED = ((40, 140), (420, 200))
BANDS = ((60, 40), (300, 220))
CASES = {c.name: c for c in (
    # The two levels: denoise keeps grain (Medium's strength, the default; Light is the same level),
    # denoise-strong removes it
    Case('denoise', 'denoise', (640, 360), (640, 360), NOISY),
    Case('denoise-strong', 'denoise', (640, 360), (640, 360), NOISY, preset='strong'),
    # Temporal: the picture three frames after the first of a clip whose noise is new on every frame
    Case('denoise-medium-temporal', 'denoise', (640, 360), (640, 360), NOISY, preset='medium-temporal',
         input='noisy-frames', steps=3),
    Case('denoise-strong-temporal', 'denoise', (640, 360), (640, 360), NOISY, preset='strong-temporal',
         input='noisy-frames', steps=3),
    # The form after the Dolby Vision enhancement layer (on the picture, not the planes), on 10-bit PQ as
    # those films are; an untagged siting reads as left
    Case('denoise-after', 'denoise', (640, 360), (640, 360), NOISY, bits=10, after='left', trc='pq',
         output='pq', input='noisy10', args=(TAG_PQ, *PQ_OUT)),
    Case('denoise-strong-after', 'denoise', (640, 360), (640, 360), NOISY, bits=10, preset='strong', after='left',
         trc='pq', output='pq', input='noisy10', args=(TAG_PQ, *PQ_OUT)),
    Case('restore', 'restore', (640, 360), (640, 360), RESTORED, preset='compressed'),
    # Fit to this GPU's step: the luma net alone on 4:2:0 video
    Case('restore-luma', 'restore', (640, 360), (640, 360), RESTORED, preset='compressed', luma_only=True),
    # 10-bit HEVC tagged PQ, on a PQ output: Restore's HDR strength
    Case('restore-pq', 'restore', (640, 360), (640, 360), RESTORED, bits=10, preset='compressed', trc='pq',
         output='pq', input='restore10.mkv', args=(TAG_PQ, *PQ_OUT)),
    Case('deband', 'deband', (640, 360), (640, 360), BANDS),
    Case('deband-compressed', 'deband', (640, 360), (640, 360), BANDS, preset='compressed'),
    Case('deband-10bit', 'deband', (640, 360), (640, 360), BANDS, bits=10, input='banded10'),
    # Chroma · detail on the chroma of a 4:2:0 picture shown at its size (the y4m's chroma is centred)
    Case('chroma', 'chroma', (640, 360), (640, 360), RINGS_CHECKER, preset='centre', input='colour'),
    Case('double', 'double', (320, 180), (640, 360), RINGS_CHECKER),
    Case('double-stream', 'double', (320, 180), (640, 360), RINGS_CHECKER, preset='streamed'),
    # Double Stream at the strengths the player gives it (doubler.choose): Restore's Compressed on SDR, and
    # detail's on HDR10 shown on a PQ output
    Case('double-stream-compressed', 'double', (320, 180), (640, 360), RINGS_CHECKER, preset='streamed:compressed',
         since='2026-11-07'),
    Case('double-stream-pq', 'double', (320, 180), (640, 360), RINGS_CHECKER, bits=10, trc='pq', output='pq',
         input='scene10', preset='streamed:detail', args=(TAG_PQ, *PQ_OUT), since='2026-11-07'),
    Case('downscale', 'downscale', (1280, 720), (640, 360), RINGS_CHECKER),
    Case('downscale-pq', 'downscale', (1280, 720), (640, 360), RINGS_CHECKER, bits=10, trc='pq', output='pq',
         input='scene10', args=(TAG_PQ, *PQ_OUT)),
    Case('downscale-hlg', 'downscale', (1280, 720), (640, 360), RINGS_CHECKER, bits=10, trc='hlg', output='pq',
         input='scene10', args=(TAG_HLG, *PQ_OUT)),
    Case('upscale', 'upscale', (480, 270), (640, 360), RINGS_CHECKER),
    # Motion halfway between two frames of a pan, two frames after the first; Remove judder and Partial have no
    # case of their own
    Case('motion', 'motion', (640, 360), (640, 360), RINGS_CHECKER, input='pan', steps=2, args=motion_args()),
    Case('sharpen', 'sharpen', (640, 360), (640, 360), RINGS_CHECKER),
    # Sharpen's HDR amount: a 10-bit scene tagged PQ BT.2020, shown on a PQ BT.2020 output, with the HDR
    # amount's shader by preset: its pixels. That the player chooses it is tests/test_sharpen_pq_mpv.py's.
    Case('sharpen-pq', 'sharpen', (640, 360), (640, 360), RINGS_CHECKER, bits=10, preset='medium-hdr',
         args=(TAG_PQ, *PQ_OUT)),
    # SDR video on a PQ output: the preset's amount, on the PQ signal
    Case('sharpen-sdr-pq', 'sharpen', (640, 360), (640, 360), RINGS_CHECKER, output='pq', args=PQ_OUT),
    Case('dither', 'dither', (640, 360), (640, 360), ((40, 20), (300, 220)), bits=10, args=('--dither-depth=8',)),
    # A 10-bit output, taken as a 16-bit picture so that its codes survive
    Case('dither-10bit', 'dither', (640, 360), (640, 360), ((40, 20), (300, 220)), bits=16, preset='10',
         input='ramp16', depth=16, float32=True, args=('--dither-depth=10', '--screenshot-high-bit-depth=yes')),
    # The variants the player runs on matrix cores (Vulkan on an allow-listed GPU, luxacris/matrix_cores.py).
    Case('restore-mma', 'restore', (640, 360), (640, 360), RESTORED, apis=('vulkan',), mma=True, preset='compressed'),
    Case('restore-luma-mma', 'restore', (640, 360), (640, 360), RESTORED, apis=('vulkan',), mma=True,
         preset='compressed', luma_only=True),
    Case('restore-pq-mma', 'restore', (640, 360), (640, 360), RESTORED, apis=('vulkan',), mma=True, bits=10,
         preset='compressed', trc='pq', output='pq', input='restore10.mkv', args=(TAG_PQ, *PQ_OUT)),
    Case('double-mma', 'double', (320, 180), (640, 360), RINGS_CHECKER, apis=('vulkan',), mma=True),
    Case('double-stream-mma', 'double', (320, 180), (640, 360), RINGS_CHECKER, apis=('vulkan',), mma=True,
         preset='streamed'),
    # Double Max runs only on matrix cores (doubler.choose)
    Case('double-max-mma', 'double', (320, 180), (640, 360), RINGS_CHECKER, apis=('vulkan',), mma=True,
         preset='max'),
    # Chains: the plugins together in the player's order, on Vulkan with the matrix-core variants.
    # HDR10 enlarged 2x: Restore, Deband, Chroma · detail where Double runs, Double (the output dithers itself)
    Case('chain-pq', 'chain', (480, 270), (960, 540), ((90, 240), (600, 300)), bits=10, trc='pq', output='pq',
         input='colour10', cores=True, args=(TAG_PQ, *PQ_OUT),
         chain=(Stage('restore', 'detail'), Stage('deband'), Stage('chroma', 'left', doubled=True), Stage('double'))),
    # The same with Dither to the 10-bit PQ output last, as the player runs it there, taken as a 16-bit picture
    Case('chain-pq-dither', 'chain', (480, 270), (960, 540), ((90, 240), (600, 300)), bits=10, trc='pq',
         output='pq', input='colour10', cores=True, depth=16, float32=True,
         args=(TAG_PQ, *PQ_OUT, '--dither-depth=10', '--screenshot-high-bit-depth=yes'),
         chain=(Stage('restore', 'detail'), Stage('deband'), Stage('chroma', 'left', doubled=True), Stage('double'),
                Stage('dither', '10')), since='2026-11-07'),
    # HLG made smaller: Restore, Deband, Chroma · detail, Downscale
    Case('chain-hlg', 'chain', (1280, 720), (640, 360), RINGS_CHECKER, bits=10, trc='hlg', output='pq',
         input='colour10', cores=True, args=(TAG_HLG, *PQ_OUT),
         chain=(Stage('restore', 'detail'), Stage('deband'), Stage('chroma', 'left'), Stage('downscale'))),
    # An odd width and height through every stage that runs together: Denoise, Restore, Deband, Chroma · detail,
    # Double and Upscale (2.7x), Sharpen and Dither
    Case('chain-odd', 'chain', (479, 269), (1280, 720), ((120, 320), (800, 400)), input='colour', cores=True,
         args=('--dither-depth=8',),
         chain=(Stage('denoise'), Stage('restore', 'detail'), Stage('deband'), Stage('chroma', 'centre', doubled=True),
                Stage('double'), Stage('upscale'), Stage('sharpen'), Stage('dither'))),
)}
KEYS = [(api, name) for api in APIS for name, case in CASES.items() if api in case.apis]


def render(case, api, folder, shader=True, tag='', shots=1, phase=DITHER_PHASE):
    """Render the case once: (path of the window's PNG, mpv's result, with 'device': the GPU mpv
    rendered on, from its log). shader=False: the same frame without its shaders (the effect). `shots`: that
    many pictures, each rendered again (mpv_probe.shot_paths); `phase`: Case.shaders'."""
    from luxacris import mpv_probe
    folder = Path(folder)
    source = case.make_input(folder)
    shot = folder / f'{api}-{case.name}{"" if shader else "-plain"}{tag}.png'
    args = ['--vo=gpu-next', f'--gpu-api={api}', '--hwdec=no', '--ytdl=no', '--start=0.04', *PLAIN, *case.args]
    # the hook formats and the peak detection on the GPU as the player sets them (on a build that carries the
    # patches; the hook formats on Vulkan only): the references hold for them, at the cases' tolerance
    from luxacris import mpv_build
    from luxacris.config import (COMPACT_HOOKS_PATCH, OUTPUT_FLOAT32_PATCH, PEAK_ON_GPU_PATCH,
                                 with_hook_formats_arguments, with_output_float32_arguments, with_peak_on_gpu_arguments)
    args = with_hook_formats_arguments(args, mpv_build.carries(mpv_exe(), COMPACT_HOOKS_PATCH))
    args = with_peak_on_gpu_arguments(args, mpv_build.carries(mpv_exe(), PEAK_ON_GPU_PATCH))
    # Dither at 10 bits on the output stages in 32-bit float, as the player runs it where the build has them
    args = with_output_float32_arguments(args, case.float32 and mpv_build.carries(mpv_exe(), OUTPUT_FLOAT32_PATCH))
    passes = ()
    if shader:
        paths = case.shaders(folder / 'shaders', api, phase)
        args.append('--glsl-shaders=' + os.pathsep.join(str(p) for p in paths))
        passes = tuple(prefix for path in paths for prefix in wanted_passes(path))
    for path in mpv_probe.shot_paths(shot, shots):
        path.unlink(missing_ok=True)
    log = shot.with_suffix('.log')
    # without a cache (--no-config) every shader compiles here: Double's first frame on Direct3D 11 took over 60 s on a loaded
    # machine, so the limit is generous (more so for a chain)
    timeout = 180 + (60 * len(case.chain) if case.chain else 0)
    result = mpv_probe.run(mpv_exe(), source, args, size=case.window, passes=passes, shot=shot, paused=True,
                           timeout=timeout, log_file=log, steps=case.steps, shots=shots)
    try:
        result['device'] = mpv_probe.rendering_device(log.read_text(encoding='utf-8', errors='replace'))
        log.unlink()
    except OSError:
        result['device'] = None
    return shot, result


def mpv_version():
    """The bundled mpv's build ('mpv v0.41.0-1088-g3608701ec'), as the references record it."""
    try:
        out = subprocess.run([mpv_exe(), '--no-config', '--version'], capture_output=True, text=True,
                             encoding='utf-8', errors='replace', timeout=30, stdin=subprocess.DEVNULL,
                             creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0)).stdout.splitlines()
    except (OSError, subprocess.TimeoutExpired):
        return 'unknown'
    return out[0].split(' Copyright')[0] if out else 'unknown'


def mpv_versions():
    """The bundled mpv's build as its --version names it: {'mpv': the build line, 'ffmpeg': ..., 'libplacebo':
    ...} (what it names of them), and 'files': the SHA-256 of its mpv.exe and of every DLL beside it, one
    digest of the sorted names and contents (the build itself, which the version lines do not tell apart)."""
    exe = Path(mpv_exe())
    try:
        out = subprocess.run([str(exe), '--no-config', '--version'], capture_output=True, text=True,
                             encoding='utf-8', errors='replace', timeout=30, stdin=subprocess.DEVNULL,
                             creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0)).stdout.splitlines()
    except (OSError, subprocess.TimeoutExpired):
        out = []
    versions = {'mpv': out[0].split(' Copyright')[0] if out else 'unknown'}
    for line in out[1:]:
        found = re.match(r'\s*(FFmpeg|libplacebo) version:\s*(\S+)', line)
        if found:
            versions[found[1].lower()] = found[2]
    versions['files'] = files_digest(exe)
    return versions


def files_digest(exe=None):
    """The SHA-256 of an mpv build (the bundled one by default): of its mpv.exe and of every DLL beside it, one
    digest of the sorted names and contents. Two builds with the same version lines but other libraries differ
    here. It reads the files only: mpv is not run."""
    exe = Path(exe or mpv_exe())
    files = hashlib.sha256()
    for path in sorted([exe, *exe.parent.glob('*.dll')], key=lambda path: path.name.lower()):
        files.update(path.name.lower().encode('utf-8') + b'\0' + hashlib.sha256(path.read_bytes()).digest())
    return files.hexdigest()


def same_build(references, mpv, files):
    """'' when the mpv build ``mpv`` (its version line) with the files digest ``files`` (files_digest) is the one
    the references were made with, else why not. The version line alone does not tell a rebuild with other
    libraries apart, and at a tolerance of 0 such a build would fail as if a shader had changed. A set that
    records no digest matches no build."""
    if mpv != references.get('mpv'):
        return f"the references were made with {references.get('mpv')}, this is {mpv}"
    stored = (references.get('versions') or {}).get('files')
    if files != stored:
        return (f'another build: the references were made with a build of {mpv} whose files digest is '
                f"{stored or 'not recorded'}, this one's is {files}")
    return ''


def same_setup(references, api, device, mpv, files):
    """'' when this render's GPU, driver and mpv build (its version line and files digest: same_build) are the
    references', else why not (the tolerance is the spread measured with them: another driver or build may
    round differently)."""
    want = (references.get('devices') or {}).get(api)
    why = same_build(references, mpv, files)
    if why:
        return why
    if device is None:
        return 'mpv did not say which GPU it rendered on'
    if want != device:
        return f'the references were made on {want}, this rendered on {device}'
    return ''


def crops(case, png):
    """The two crops as bytes (CROP x CROP each, left then right): RGB, one byte a channel, or two
    (little-endian) for a case taken at 16 bits (case.depth); or None."""
    from PySide6.QtGui import QImage
    image = QImage(str(png))
    if image.isNull():
        return None
    deep = case.depth == 16
    image = image.convertToFormat(QImage.Format.Format_RGBX64 if deep else QImage.Format.Format_RGB888)
    if (image.width(), image.height()) != tuple(case.window):
        raise AssertionError(f'{png.name}: {image.width()}×{image.height()}, expected {case.window}')
    out = bytearray()
    for (x, y) in case.crops:
        part = image.copy(x, y, CROP, CROP)
        stride, bits = part.bytesPerLine(), bytes(part.constBits())
        for r in range(CROP):
            row = bits[r * stride:r * stride + CROP * (8 if deep else 3)]
            out += b''.join(row[8 * c:8 * c + 6] for c in range(CROP)) if deep else row
    return bytes(out)


def _image(data, depth=8):
    """Crops (crops()) as one 2*CROP x CROP QImage."""
    from PySide6.QtGui import QImage
    deep = depth == 16
    size = 6 if deep else 3
    image = QImage(2 * CROP, CROP, QImage.Format.Format_RGBX64 if deep else QImage.Format.Format_RGB888)
    stride = image.bytesPerLine()
    rows = bytearray(stride * CROP)
    for i in range(2):
        for r in range(CROP):
            start = (i * CROP + r) * CROP * size
            row = data[start:start + CROP * size]
            at = r * stride + i * CROP * (8 if deep else 3)
            if deep:
                rows[at:at + CROP * 8] = b''.join(row[6 * c:6 * c + 6] + b'\xff\xff' for c in range(CROP))
            else:
                rows[at:at + CROP * 3] = row
    buffer = bytes(rows)            # kept until the copy: the image reads it in place
    return QImage(buffer, 2 * CROP, CROP, stride, image.format()).copy()


def to_png(case, data, path):
    """Store crops (crops()) as one 2*CROP x CROP PNG (16 bits a channel for a 16-bit case)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    assert _image(data, case.depth).save(str(path), 'PNG'), path
    return path


def from_png(path, depth=8):
    """crops() bytes of a stored reference PNG."""
    from PySide6.QtGui import QImage
    deep = depth == 16
    image = QImage(str(path)).convertToFormat(QImage.Format.Format_RGBX64 if deep else QImage.Format.Format_RGB888)
    out = bytearray()
    for i in range(2):
        for r in range(CROP):
            part = image.copy(i * CROP, r, CROP, 1)        # kept: constBits() is its memory
            line = bytes(part.constBits())
            out +=b''.join(line[8 * c:8 * c + 6] for c in range(CROP)) if deep else line[:CROP * 3]
    return bytes(out)


def values(data, depth=8):
    """The channel values of crops() bytes, in 8-bit codes (a 16-bit value v is v / 257)."""
    if depth == 16:
        import array
        words = array.array('H', data)
        if words.itemsize != 2:
            raise AssertionError('no 16-bit array type')
        return [w / 257 for w in words]
    return list(data)


def difference(a, b, depth=8):
    """{'max': largest absolute difference of a channel, 'mean': mean absolute difference,
    'pixels': channels that differ} between two crops() byte strings, in 8-bit codes."""
    first, second = values(a, depth), values(b, depth)
    if not first or len(first) != len(second):
        raise ValueError(f'the crops differ in size: {len(first)} and {len(second)} channel values')
    diffs = [abs(x - y) for x, y in zip(first, second)]
    top = max(diffs)
    return {'max': round(top, 4) if depth == 16 else top, 'mean': round(sum(diffs) / len(diffs), 4),
            'pixels': sum(1 for d in diffs if d)}


def reference_path(api, case, folder=DATA):
    """The reference picture of ``case`` on ``api`` in the set whose pictures are in ``folder``."""
    return folder / api / f'{case}.png'


def load_references(path=REFERENCES):
    return json.loads(Path(path).read_text(encoding='utf-8'))


def build_tag(build):
    """An mpv build as a file name: 'mpv v0.41.0-1088-g3608701ec' -> 'v0.41.0-1088-g3608701ec'."""
    return re.sub(r'[^0-9A-Za-z.-]+', '-', build.removeprefix('mpv ').strip()).strip('-') or 'unknown'


def driver_tag(devices):
    """The GPU driver of ``devices`` ({api: {'name', 'driver'}}) as a file name: Direct3D 11's driver version
    (Windows' driver package, '1.2.3.4'), else the first API's ('abc · 1.2.3 (X)' -> 'abc-1.2.3-X')."""
    device = devices.get('d3d11') or next((devices[api] for api in APIS if devices.get(api)), None)
    return re.sub(r'[^0-9A-Za-z.-]+', '-', (device or {}).get('driver') or '').strip('-') or 'unknown'


def gpu_tag(devices):
    """The GPU of ``devices`` as a file name: Direct3D 11's name, else the first API's."""
    device = devices.get('d3d11') or next((devices[api] for api in APIS if devices.get(api)), None)
    return re.sub(r'[^0-9A-Za-z.-]+', '-', (device or {}).get('name') or '').strip('-') or 'unknown'


def keys_of(references):
    """The (api, case) a set holds when whole: KEYS, less the cases added after the day it was made (Case.since)
    that it does not hold. A set of a build no longer in use keeps the cases of its day; a run that adds every
    case of its own day dates it anew, one that adds some keeps the set's day and those cases (set_day)."""
    made, held = references.get('made') or '', references.get('cases') or {}
    return [(api, name) for api, name in KEYS if CASES[name].since <= made or f'{api}/{name}' in held]


def set_day(references, today):
    """The day a run writes into a set: today when the set now holds every case of today (or has no day yet),
    else the set's own day, so it still asks only for the cases of that day and the ones it holds."""
    lacking = [key for key in keys_of({'made': today}) if f'{key[0]}/{key[1]}' not in references['cases']]
    return references['made'] if lacking and references.get('made') else today


def set_problems(references):
    """(lacking, unexpected) of a stored set against this code: the cases of its day it does not hold (keys_of),
    and the ones it holds that this code knows but does not expect. A set may be shared by several checkouts
    (LUXACRIS_GOLDEN), so cases of newer code, unknown here, are left alone."""
    whole = {f'{api}/{case}' for api, case in keys_of(references)}
    held = set(references.get('cases') or {})
    return sorted(whole - held), sorted(key for key in held - whole if key.split('/', 1)[1] in CASES)


def checked_keys(references, keys):
    """(compared, left out, missing) of ``keys`` against a set: compared the ones it holds; left out the cases
    added after the set was made (keys_of); missing the ones it should hold and does not (a set made in parts)."""
    whole = set(keys_of(references))
    left_out = [key for key in keys if key not in whole]
    missing = [key for key in keys if key in whole and f'{key[0]}/{key[1]}' not in references['cases']]
    return [key for key in keys if key in whole and key not in missing], left_out, missing


def reference_sets():
    """Every stored reference set, as (its json, its pictures' folder): references.json with DATA,
    then each references-<set tag>.json with DATA/<set tag>, by name; only those stored."""
    return [*([(REFERENCES, DATA)] if REFERENCES.is_file() else []), *((path, DATA / path.stem.removeprefix('references-'))
                                  for path in sorted(DATA.glob('references-*.json')))]


def same_gpu(references, devices):
    """Whether the set ``references`` was made on ``devices`` ({api: {'name', 'driver'}}, one API or more): the
    same GPU and driver on each API given."""
    stored = references.get('devices') or {}
    return bool(devices) and all(stored.get(api) == device for api, device in devices.items())


def build_sets(build, files=None):
    """[(json, pictures' folder, references)] of every stored set of mpv build ``build`` (its version line), one
    per GPU driver and build; with ``files`` (files_digest), only those of the build with that digest."""
    return [(path, folder, references) for path, folder in reference_sets() if path.is_file()
            for references in [load_references(path)]
            if references.get('mpv') == build and (files is None or same_build(references, build, files) == '')]


def set_tag(build, devices, files, taken=(), gpus=()):
    """The tag of a new set of ``build`` (files digest ``files``) made on ``devices`` (its json
    references-<tag>.json, its pictures DATA/<tag>): the first of these not in ``taken`` (the tags
    in use): the build's tag; the build's and the driver's (driver_tag); those and the first 8 digits of the
    files digest (another build with the same version line); then -2, -3, ... after that. The driver's part
    names the GPU too (gpu_tag) when ``gpus``, the GPU names of the stored sets of the version line, are
    others: a second GPU on one driver version is not taken for another build."""
    base, driver = build_tag(build), driver_tag(devices)
    names = {device.get('name') for device in devices.values() if device}
    if gpus and not names & set(gpus):
        driver = f'{gpu_tag(devices)}-{driver}'
    tags = (base, f'{base}-{driver}', f'{base}-{driver}-{(files or "unknown")[:8]}')
    for tag in tags:
        if tag not in taken:
            return tag
    stem, n = tags[-1], 2
    while (tag := f'{stem}-{n}') in taken:
        n += 1
    return tag


def references_for(build, devices, files):
    """(json, pictures' folder) of the reference set of mpv build ``build`` (its version line) with the files
    digest ``files`` (files_digest), made on ``devices`` ({api: {'name', 'driver'}}: this machine's GPU and driver
    on one API or more, from a render's log): the stored set of that build and digest whose devices are those
    (same_gpu), else a new set's (set_tag), which is not made yet. A set of another build (also one with the same
    version line) or another driver is never the one returned: a new build's or driver's set goes beside it."""
    for path, folder, references in build_sets(build, files):
        if same_gpu(references, devices):
            return path, folder
    taken = {folder.name for path, folder in reference_sets() if path.is_file()} | {
        path.stem.removeprefix('references-') for path in DATA.glob('references-*')}
    if REFERENCES.is_file():
        taken.add(build_tag(load_references(REFERENCES).get('mpv') or ''))
    gpus = {device.get('name') for _, _, references in build_sets(build)
            for device in (references.get('devices') or {}).values() if device}
    tag = set_tag(build, devices, files, taken, gpus)
    return DATA / f'references-{tag}.json', DATA / tag


def digest(data):
    return hashlib.sha256(data).hexdigest()[:16]
