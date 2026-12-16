# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Compile the RCA artifact remover, Double, Deband, Denoise and Chroma for this GPU in the background.

libplacebo compiles a user shader's passes the first time they run; the RCA
passes take about 1.4 s on Vulkan (the default) and 13-42 s through FXC on
Direct3D 11 (a quiet to a loaded CPU), and the picture stops meanwhile. mpv's shader cache
(GPU_SHADER_CACHE) keeps the compiled programs as files that every mpv reads on demand, so a running player picks up programs
another mpv compiled, provided they are the same programs. They are when
these match:

* the RCA pass text: the compile class (rca.compile_class: bit depth, chroma
  layout, feature-buffer bucket);
* the hooked planes: their upload format (nv12 and yuv420p differ, and so do
  p010 and yuv420p10, whose sample scale is compiled in) and colour space;
* the output target: libplacebo compiles into a hook the part of the target
  that the video's own conversion needs (its linearize helpers;
  display_output.hdr_ahead), and the target follows the monitor and its HDR
  mode;
* the GPU API (Vulkan's SPIR-V and Direct3D 11's DXBC programs are different
  cache entries): the target names the API mpv reports (current-gpu-context),
  so a job warmed on one API is warmed again on the other;
* on Direct3D 11, the shader compiler: libplacebo keys each program by the
  version of Windows' own d3dcompiler_47.dll (gpu_api.shader_compiler), so a
  Windows update that replaces it leaves every cached program unused; the record
  names it with a Direct3D 11 job's target (compiled_for).

So the warm-up mpv renders into a small native child of the player's own video
surface, beneath mpv's picture: the same monitor gives the same target, and
nothing appears on screen or takes focus. It only runs while that surface is
shown (a hidden window may get no monitor, hence another target), and it gets
the player's own output options (PlayerWindow.warmup_arguments: HDR mode,
target peak...). It runs at below-normal priority (CPU and, once its mpv has a
GPU device, the GPU's scheduling class: GPU_CLASS) and
plays a two-frame clip of the class, converted (vf format) to the player's
upload format and colour space. Auto artifact removal plays without RCA while
its job is warmed (PlayerWindow._rca_waiting), so the picture never stops for
the compile.

Jobs are recorded next to the cache with the target they were rendered for, so
clearing TEMP, another mpv build (libplacebo keys its cache by version) or
another display warms again. Both apps share the record, as they share the
cache it describes.

Double (luxacris.doubler) is warmed the same way: its jobs carry a
doubler.WarmClass (model, matrix-core variant, bit depth, feature-buffer bucket)
instead of an RCA class. Its warm-up shader runs at any size (activate=0), so it
renders in the tiny warm-up window; //!WHEN is evaluated by libplacebo and not
compiled, so the programs are the player's own. FXC takes 24-97 s for it.

Deband (luxacris.pmp_deband) is warmed the same way too: its jobs carry a DebandClass,
the compile class (pmp_deband.compile_class: its passes read the picture size at run time, so
one job serves every size up to 4096x2304), bit depth, chroma layout and preset, and its clip
has the class's size. So is Denoise (luxacris.denoise), at the size of the file the player
loads. DenoiseClass includes the size, bit depth, chroma layout, strength, enhancement layer
and workgroup layout. Chroma (luxacris.chroma) too, only while it is the chosen chroma
upscaler (the default): a ChromaClass is its siting, bit depth and size, and whether it is the
variant for the doubler (warmed at any size, activate=0); the job waits for the passes
chroma.passes names.
"""
import ctypes
from dataclasses import dataclass, field, replace
import json
import os
from pathlib import Path
import threading
import time

from PySide6.QtCore import QEvent, QObject, QProcess, Qt, QTimer, Signal
from PySide6.QtWidgets import QWidget

from . import backend as mpv_backend
from . import denoise as dnz
from . import (atomic_file, chroma, dither, doubler, gpu_api, levels, matrix_cores, motion, downscale, pmp_deband,
               rca, sharpen, upscale)
from .config import GRAIN_AFTER_PATCH, SHADER_CACHE, SHADER_FAILURE, executable
from .shader_forms import before_grain_file, before_grain_path

# The player's version of the options its warm jobs compile with, part of the warm record's identity: raised when
# they change for the same mpv (2: hook outputs at their components on Direct3D 11 too, config.hook_formats_on;
# 3: the HDR output's jobs warmed ahead with them too, PlayerWindow._hdr_ahead_jobs).
PROGRAMS = 3

# What mpv reports (video-params) for the hooked planes of most videos: 8-bit
# BT.709 decoded by the GPU as nv12 (the hw-pixelformat of Vulkan Video on
# Vulkan and of d3d11va on Direct3D 11), and its 10-bit form (p010). A warm-up
# with these software frames leaves no artifact-removal pass for the player to
# compile, with Vulkan Video's padded planes too (measured: the player then
# translates only its own output passes, as with d3d11va-copy).
SDR = (('colormatrix', 'bt.709'), ('colorlevels', 'limited'), ('primaries', 'bt.709'),
       ('gamma', 'bt.1886'), ('light', 'display'), ('chroma-location', 'mpeg2/4/h264'))
# Warmed after launch, most common first: SDR up to 1920x1088, then up to 4096x2304.
PREWARM = tuple((rca.VideoFormat(w, h, bits), (('fmt', 'nv12' if bits == 8 else 'p010'),) + SDR)
                for w, h in rca.CLASS_SIZES for bits in (8, 10))
SOURCE_FIELDS = ('colormatrix', 'colorlevels', 'primaries', 'gamma', 'light', 'chroma-location')
HDR_FIELDS = ('min-luma', 'max-luma', 'max-cll', 'max-fall')       # mastering metadata, HDR only
# A source's fields its jobs' programs do not follow (measured: gpu_prepare.SOURCES): the warm record
# leaves them out of its key (record_source), so one prepared HDR10 job serves every HDR10 film. The
# warm-up clip still carries them (its --vf=format).
UNCOMPILED = HDR_FIELDS + ('chroma-location',)
TARGET_FIELDS = ('gamma', 'primaries', 'light', 'min-luma', 'max-luma')
VF_NAMES = {'max-cll': 'max_cll', 'max-fall': 'max_fall'}
# A Dolby Vision video's hooked planes are its base layer's (libplacebo reshapes after the hooks),
# so a warm-up as BT.2020 non-constant luminance compiles its programs. Measured on a profile 8.1
# UHD: that warm-up serves all 23 of the player's RCA programs. A warm-up with
# colormatrix=dolbyvision crashed mpv (a null read): its clip has no RPU.
WARM_MATRIX = {'dolbyvision': 'bt.2020-ncl'}
# Warm-up mpvs that crash in a row before the session stops warming (_mpv_failed)
CRASHES = 2
TIMEOUT = 240           # seconds for one job: FXC (Direct3D 11) takes about 30 s on a slow CPU
BELOW_NORMAL_PRIORITY_CLASS = 0x4000
IDLE_PRIORITY_CLASS = 0x0040
# Its GPU work behind the player's too (D3DKMT_SCHEDULINGPRIORITYCLASS; None: Windows' default, normal). Only
# lowered: a raised class can be refused. Windows refused it right after mpv started (STATUS_INVALID_PARAMETER)
# and took it once mpv answered on IPC (measured), so it is set then (_load) and tried again at each poll until
# taken. Beside 4K playback on an RX 9070 XT it slowed the player's renders alike at either class (Direct3D 11:
# p95 about 4 ms; no frame dropped): kept for slower GPUs, where it is not measured.
GPU_IDLE, GPU_BELOW_NORMAL = 0, 1
GPU_CLASS = GPU_BELOW_NORMAL


def rca_prewarm(mma=False):
    """RCA's PREWARM jobs, or on Vulkan those of its matrix-core variant (the one the
    player runs there)."""
    if not mma:
        return PREWARM
    return tuple((rca.compile_class(cls, mma=True), src) for cls, src in PREWARM)


def doubler_prewarm(model, mma=False, api=''):
    """Doubler jobs worth warming once the doubler is chosen: SDR 8 and 10 bit up to
    1920x1088 (the sources it doubles most), as PREWARM does for RCA; api: the player's GPU API
    (doubler.layout)."""
    return tuple((doubler.compile_class(doubler.VideoFormat(1920, 1080, bits), model, mma, api),
                  (('fmt', 'nv12' if bits == 8 else 'p010'),) + SDR) for bits in (8, 10))


@dataclass(frozen=True)
class DebandClass:
    """A Deband job: the shader of one compile class (pmp_deband.compile_class: its size stands for
    every size with the same programs), bit depth, chroma layout and preset, and
    restore: the rca compile class of the Restore shader that runs before it (its output is
    what Deband's programs read, so they are other programs), or None."""
    width: int
    height: int
    bits: int
    sub: tuple = (2, 2)
    preset: str = 'quality'
    restore: object = None

    @property
    def format(self):
        return pmp_deband.VideoFormat(self.width, self.height, self.bits, tuple(self.sub))


def deband_class(fmt, preset, restore=None):
    """The DebandClass of a pmp_deband.VideoFormat and preset (after Restore's compile class
    restore), or None (unsupported, off): at the size of the format's compile class, so every size with
    the same programs is one job. restore: any size's class of that Restore; the job carries the one of
    its own size (_before runs Restore at the job's size), so the pair is one job too."""
    if not fmt.supported or not preset:
        return None
    cls = pmp_deband.compile_class(fmt)
    if restore is not None:
        restore = rca.compile_class(rca.VideoFormat(cls.width, cls.height, restore.bits, tuple(restore.sub)),
                                    mma=restore.mma)
    return DebandClass(cls.width, cls.height, cls.bits, tuple(cls.sub), preset, restore)


# Deband jobs worth warming after launch, SDR: 8 and 10 bit. Their programs serve every size of their
# compile class (every size up to 4096x2304, and shapes that need no larger buffers); a video outside it is
# warmed when it plays.
DEBAND_SIZES = ((1920, 1080, 8), (1920, 1080, 10))


def deband_prewarm(presets=tuple(pmp_deband.PRESETS), restore_mma=None):
    """Deband jobs for presets (Auto's two, or the one the user chose), most common first.
    restore_mma: None for Deband alone; else each job is Deband after Restore (its compile
    class, the matrix-core variant if True), the pair the player runs while Restore is on."""
    def restore(w, h, bits):
        return None if restore_mma is None else rca.compile_class(rca.VideoFormat(w, h, bits), mma=restore_mma)
    jobs = ((deband_class(pmp_deband.VideoFormat(w, h, bits, (2, 2)), preset, restore(w, h, bits)),
             (('fmt', 'nv12' if bits == 8 else 'p010'),) + SDR)
            for w, h, bits in DEBAND_SIZES for preset in presets)
    return tuple(dict.fromkeys(jobs))       # two sizes of one class are one job


@dataclass(frozen=True)
class DenoiseClass:
    """One Denoise program for the video format, strength and workgroup layout."""
    width: int
    height: int
    bits: int
    sub: tuple = (2, 2)
    strength: str = dnz.DEFAULT
    after: str = ''         # the form after a Dolby Vision enhancement layer (denoise.VideoFormat.after)
    # The file hash already identifies the program in gpu_prepare.signature's persisted name.
    small: bool = field(default=False, repr=False)
    large: bool = field(default=False, repr=False)
    vulkan: bool = field(default=False, repr=False)

    @property
    def format(self):
        return dnz.VideoFormat(self.width, self.height, self.bits, tuple(self.sub), after=self.after)

    def shader_file(self, cache_dir):
        return dnz.shader_file(self.format, self.strength, cache_dir, small=self.small, large=self.large,
                               vulkan=self.vulkan)


def denoise_layout(api, keep_small=False, *, pending=True, strength=dnz.DEFAULT):
    """Select the program using the existing device answer. A video already using the smaller
    program keeps it when the answer arrives. Speculative warm-up may defer with pending=None."""
    if api in ('d3d11', 'opengl'):
        return False, api == 'd3d11', False
    if keep_small:
        return True, False, False
    device = matrix_cores.answered()
    if device is matrix_cores.PENDING:
        return pending, False, False
    if device is None or device.shared_memory < 32768:
        return True, False, False
    size = device.workgroup_size
    full_vulkan = (api == 'vulkan' and device.source == 'vulkan' and device.workgroup_invocations >= 512
                   and len(size) == 3 and size[0] >= 16 and size[1] >= 32 and size[2] >= 1)
    return False, full_vulkan and not strength.endswith('-temporal'), full_vulkan


def denoise_class(fmt, strength, small=False, large=False, full_vulkan=False):
    """The DenoiseClass of a denoise.VideoFormat and strength, or None (unsupported, off)."""
    if not fmt.supported or not strength:
        return None
    return DenoiseClass(fmt.width, fmt.height, fmt.bits, tuple(fmt.sub), strength, fmt.after, small, large,
                        full_vulkan and not small and dnz.wide_chroma(fmt))


# Denoise jobs worth warming after launch while it is on, SDR: 1080p 8 and 10 bit. Only these
# exact sizes: any other size is warmed when a video needs it.
DENOISE_SIZES = ((1920, 1080, 8), (1920, 1080, 10))


def denoise_prewarm(strength=dnz.DEFAULT, small=False, large=False, full_vulkan=False):
    """Denoise jobs for strength, most common first."""
    return tuple((denoise_class(dnz.VideoFormat(w, h, bits), strength, small, large, full_vulkan),
                  (('fmt', 'nv12' if bits == 8 else 'p010'),) + SDR)
                 for w, h, bits in DENOISE_SIZES)


@dataclass(frozen=True)
class ChromaClass:
    """A Chroma job: its shader for one siting (chroma.SITINGS), with `double` the
    variant for the doubler of a width x height source (its passes where Double runs); the clip
    has the job's size and bit depth."""
    siting: str
    width: int
    height: int
    bits: int
    double: bool = False
    api: str = 'vulkan'
    sub = (2, 2)

    def run(self):
        """The chroma.Double of the warm-up shader: its passes for the doubler at any size."""
        return chroma.Double(self.width, self.height, 0) if self.double else None


def chroma_class(where, width, height, bits, double=False, api='vulkan'):
    """The ChromaClass of a siting and a 4:2:0 source, or None (no siting, no size)."""
    if where not in chroma.SITINGS or not width or not height or not bits:
        return None
    return ChromaClass(where, width, height, bits, bool(double), api)


def chroma_prewarm(api='vulkan'):
    """Chroma jobs worth warming after launch while it is chosen: 1080p 8 and 10 bit, left siting."""
    return tuple((ChromaClass('left', 1920, 1080, bits, api=api), (('fmt', 'nv12' if bits == 8 else 'p010'),) + SDR)
                 for bits in (8, 10))


# The later stages' prefixes in vo-passes (docs/dev/names.md, "Shader pass names"); '' is no shader
# at all: libplacebo's own passes, which every frame runs.
PLUGIN_PASSES = {'sharpen': 'luxacris sharpen', 'levels': 'luxacris levels', 'dither': 'luxacris dither',
                 'downscale': 'luxacris downscale',
                 'upscale': upscale.PREFIX, 'motion': motion.PREFIX, '': ''}
SMALL = (16, 16)        # the warm-up window, in device pixels
# libplacebo's own passes for a PQ video's scene above a PQ output's peak (PluginClass('', ABOVE_PEAK)): on the
# player's mpv build its output pass maps such a scene's tones and passes one at or below the peak untouched
# (libplacebo-0002), two forms of the pass. This job's clip is at the top of the video range (its luma code
# ABOVE_PEAK_LUMA, 8-bit scale: 10 000 nits in PQ), so its first frame and the ones after it compress on any
# display below 10 000 nits, with peak detection on or off.
ABOVE_PEAK = ('above-peak',)
ABOVE_PEAK_LUMA = 235


@dataclass(frozen=True)
class PluginClass:
    """A job for a shader of the later stages (Sharpen, the levels, Dither, Downscale, Upscale, Motion), or for
    no shader at all (plugin ''): libplacebo's own passes for a source kind. `variant` is the
    generator's arguments (sharpen: strength, transfer, HDR amount and, where present, the hook stage; levels:
    the output's form;
    dither: bits; downscale:
    transfer; upscale: GPU API; motion: output width, height, transfer and, where present, whether it is
    the shader for fewer pictures a second and the form for frames faster than the refreshes, motion.FULL,
    LIGHTER, OVER2 or OVER3, whose passes run only at its frames a refresh: `shader_opts`). Some of them run only at
    some picture sizes, so a job carries both sizes: `window`
    in device pixels and the clip's width x height (both small where only the ratio matters; what
    those passes compile to was measured to follow the source's colours and the output target, not
    the sizes: measured)."""
    plugin: str
    variant: tuple = ()
    width: int = 16
    height: int = 16
    bits: int = 8
    window: tuple = SMALL
    sub = (2, 2)

    @property
    def clip_luma(self):
        """The clip's luma code (8-bit scale, write_clip): mid grey, or the top of the video range for
        libplacebo's own passes above the output's peak (ABOVE_PEAK)."""
        return ABOVE_PEAK_LUMA if self.plugin == '' and self.variant == ABOVE_PEAK else 128

    def shader(self, folder):
        """Write (once) and return the plugin's shader, or None for libplacebo's own passes."""
        v = self.variant
        if self.plugin == 'sharpen':
            return sharpen.shader_file(v[0], v[1], folder, hdr=bool(v[2]) if len(v) > 2 else False,
                                       stage=v[3] if len(v) > 3 else 'OUTPUT')
        if self.plugin == 'levels':
            return levels.shader_file(v[0], folder)
        if self.plugin == 'dither':
            return dither.shader_file(int(v[0]), folder)
        if self.plugin == 'downscale':
            return downscale.shader_file(v[0], folder)
        if self.plugin == 'upscale':
            return upscale.shader_file(folder, api=v[0] if v else 'vulkan')
        if self.plugin == 'motion':
            return motion.shader_file(int(v[0]), int(v[1]), v[2], folder, stepped=len(v) > 3 and bool(v[3]),
                                      faster=int(v[4]) if len(v) > 4 else 0)
        if self.plugin == '':
            return None
        raise ValueError(self.plugin)

    @property
    def shader_opts(self):
        """The job's glsl-shader-opts: for Motion's form for frames faster than the refreshes the middle of its
        frames a refresh (motion_f; its passes run only in that range), else none."""
        v = self.variant
        if self.plugin == 'motion' and len(v) > 4 and v[4]:
            low, high = motion.OVER.get(int(v[4]), motion.FASTER)
            return {'motion_f': f'{(low + high) / 2:g}'}
        return {}

    def stem(self, folder):
        """The job's name in the record: the shader's file name (a digest of its text), the clip and
        the window (another ratio runs other passes)."""
        path = self.shader(folder)
        clip = f'{self.width}x{self.height}x{self.bits}'
        name = path.stem if path is not None else '-'.join(('picture', *self.variant))
        return f'{name}@{clip}@{self.window[0]}x{self.window[1]}'


@dataclass(frozen=True)
class AheadClass:
    """A job's class warmed for an output the player does not have yet: on Direct3D 11, the HDR output
    Windows HDR would give a display that supports it while it is off (PlayerWindow._hdr_ahead). `job`
    is the class as the player's own job has it (its shaders, clip and record are that job's);
    `arguments` the warm-up mpv's options that give it that output's target (instead of the player's
    own, PlayerWindow.warmup_arguments); `target` the target (target()) they give, as the player reports
    it once the display is in that state. The programs are recorded as the job's own for the target the
    warm-up mpv reported, so after the switch the player finds them warm (is_warm) and its mpv loads
    them from the cache."""
    job: object
    arguments: tuple = ()
    target: tuple = ()


def base(cls):
    """The class whose shaders and clip a job runs: an AheadClass's own job's."""
    return cls.job if isinstance(cls, AheadClass) else cls


def source(video_params):
    """The hooked planes' upload format and colour space (from mpv's video-params),
    as a warm-up job's source; None while unknown. A Dolby Vision matrix is warmed as
    its base layer's (WARM_MATRIX)."""
    p = video_params or {}
    fmt = p.get('hw-pixelformat') or p.get('pixelformat')
    if not fmt:
        return None
    fields = SOURCE_FIELDS + (HDR_FIELDS if p.get('gamma') in ('pq', 'hlg') else ())
    return (('fmt', fmt),) + tuple((k, WARM_MATRIX.get(p[k], p[k]) if k == 'colormatrix' else p[k])
                                   for k in fields if p.get(k) not in (None, '', 'auto', 'unknown'))


# libplacebo's HDR black (PL_COLOR_HDR_BLACK): a PQ or HLG target's black at or below it compiles the same
# hooks (target-contrast=inf, black 0, against Windows HDR's 1e-06: no program compiled, measured)
HDR_BLACK = 1e-06


def target(target_params, api=None):
    """The output target's part that is compiled into hooks (video-target-params),
    and the GPU API it is compiled for (gpu_api.context_api of mpv's
    current-gpu-context; 'unknown' matches no warm-up). A PQ or HLG target's black
    up to HDR_BLACK is HDR_BLACK; the luminances are kept to 6 significant digits
    (mpv computes them in single precision: a black of peak / target-contrast)."""
    p = dict(target_params or {})
    for key in ('min-luma', 'max-luma'):
        if isinstance(p.get(key), float):
            p[key] = float(f'{p[key]:.6g}')
    black = p.get('min-luma')
    if (p.get('gamma') in ('pq', 'hlg') and isinstance(black, (int, float)) and not isinstance(black, bool)
            and 0 <= black <= HDR_BLACK):
        p['min-luma'] = HDR_BLACK
    fields = tuple((k, p[k]) for k in TARGET_FIELDS if p.get(k) is not None)
    return fields + (('api', api or 'unknown'),) if fields else None


# A target field in the Playback log's words; the luminances are 'a <name> of <n> nits'
TARGET_WORDS = {'gamma': 'transfer', 'primaries': 'primaries', 'light': 'light', 'min-luma': 'black',
                'max-luma': 'peak', 'white': 'SDR white', 'api': 'GPU API'}
NITS = ('min-luma', 'max-luma', 'white')


def target_difference(got, wanted):
    """What a warm-up mpv rendered for against the target its job was for, in words, only the fields that
    differ: 'a black of 0.01 nits, not 1e-06'; '' when none differ."""
    got, wanted = dict(got or ()), dict(wanted or ())

    def value(v):
        return f'{v:g}' if isinstance(v, float) else str(v)
    parts = []
    for key in [*wanted, *(k for k in got if k not in wanted)]:
        if got.get(key) == wanted.get(key):
            continue
        name = TARGET_WORDS.get(key, key)
        if key not in got:
            have = f'no {name}'
        elif key in NITS:
            have = f"{'an' if name[0] in 'AEIOSaeio' else 'a'} {name} of {value(got[key])} nits"
        else:
            have = f'{name} {value(got[key])}'
        parts.append(f"{have}, not {value(wanted[key]) if key in wanted else 'none'}")
    return '; '.join(parts)


def white_of(arguments):
    """The SDR white (nits) mpv options send as hdr-reference-white, or None (not sent, or auto)."""
    white = None
    for arg in arguments or ():
        if isinstance(arg, str) and arg.startswith('--hdr-reference-white='):
            try:
                white = float(arg.split('=', 1)[1])
            except ValueError:
                white = None
    return white


def with_white(fields, src, white):
    """A target (target()) as an SDR job's hooks are compiled for it: on a PQ output libplacebo
    compiles the SDR white (hdr-reference-white) into an SDR video's hooks (measured on Direct3D 11:
    an SDR clip's Restore and Deband programs at 80 and 160 nits differ; a PQ or HLG clip's do not),
    and mpv's video-target-params does not report it. So an SDR job's target on a PQ output carries
    ('white', nits) before the API; any other job's, any other output's, none. A record written
    without it never counts for a white (the job is warmed again once)."""
    if fields is None:
        return None
    fields = tuple(pair for pair in fields if pair[0] != 'white')
    if white and ('gamma', 'pq') in fields and dict(src or ()).get('gamma') not in ('pq', 'hlg'):
        at = next((i for i, pair in enumerate(fields) if pair[0] == 'api'), len(fields))
        fields = fields[:at] + (('white', float(white)),) + fields[at:]
    return fields


def record_source(src):
    """A job's source as the warm record keys it: without the fields its programs do not follow
    (UNCOMPILED)."""
    return tuple(pair for pair in src or () if pair[0] not in UNCOMPILED)


def _text(pairs):
    return ','.join(f'{k}={v:g}' if isinstance(v, float) else f'{k}={v}' for k, v in pairs)


def compiled_for(target, compiler):
    """A target (target()) as the warm record keys a job's programs: a Direct3D 11 one with the version of the
    shader compiler that compiled them (gpu_api.shader_compiler: libplacebo keys each program by it, so after a
    Windows update that replaces it every Direct3D 11 job is warmed again; a record written without it never
    counts), any other as it is. The keys of another compiler stay in the record unused (one set per compiler,
    dropped with the record at the next mpv build)."""
    if target is None or ('api', 'd3d11') not in target:
        return target
    return tuple(target) + (('compiler', compiler or 'unknown'),)


def device_size(widget, width, height):
    """Size a native widget in device pixels (SetWindowPos: no DPI rounding): a pass that runs only
    at an exact output size (Motion's) or ratio needs exactly that. Elsewhere, Qt's own resize."""
    if os.name != 'nt':
        widget.resize(width, height)
        return
    from ctypes import wintypes
    user32 = ctypes.windll.user32
    user32.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                    ctypes.c_int, wintypes.UINT]
    # SWP_NOMOVE | SWP_NOZORDER | SWP_NOACTIVATE: it stays beneath mpv's picture
    user32.SetWindowPos(int(widget.winId()), None, 0, 0, int(width), int(height), 0x0002 | 0x0004 | 0x0010)


CLIP_CHUNK = 1 << 20


def write_clip(fmt, path):
    """Two frames of fmt's size, bit depth and chroma layout (Y4M): gray, or with the luma code of fmt's
    clip_luma (8-bit scale) where it has one (PluginClass)."""
    chroma = {(2, 2): '420', (2, 1): '422'}[tuple(fmt.sub)]
    if fmt.bits == 8:
        tag = f'C{chroma}'

        def sample(code):
            return bytes([code])
    else:
        tag = f'C{chroma}p{fmt.bits} XYSCSS={chroma}P{fmt.bits}'

        def sample(code):
            return (code << (fmt.bits - 8)).to_bytes(2, 'little')
    # Chroma planes round up: a Denoise job, and a Deband job outside its compile class, has the video's own
    # size, which may be odd
    cw, ch = -(-fmt.width // 2), (-(-fmt.height // 2) if chroma == '420' else fmt.height)
    planes = ((sample(getattr(fmt, 'clip_luma', 128)), fmt.width * fmt.height), (sample(128), 2 * cw * ch))
    with open(path, 'wb') as f:
        f.write(f'YUV4MPEG2 W{fmt.width} H{fmt.height} F24:1 Ip A1:1 {tag}\n'.encode())
        for _ in range(2):
            f.write(b'FRAME\n')
            for value, count in planes:
                # In 1 MiB pieces: the writer thread then never holds the GIL (which the
                # player's GUI thread needs) for long, as one 25 MB bytes product would.
                size, chunk = count * len(value), value * (CLIP_CHUNK // len(value))
                for _ in range(size // len(chunk)):
                    f.write(chunk)
                f.write(chunk[:size % len(chunk)])


# In each warm-up clip's name: this process's. Two processes warming the same job (a second window, or tests on
# parallel workers) would otherwise share one clip by name, and one's end would remove or rewrite the clip the
# other's mpv was opening: that mpv would play nothing and its job wait for TIMEOUT. prepare_screen's lanes add a
# tag of their own (clip_tag).
PROCESS_TAG = f'.p{os.getpid()}'
# A clip older than this belongs to no running job (each job writes its own when it starts and ends within
# TIMEOUT; its clip goes when its mpv has exited): one a process left when it crashed. Up to 50 MB each (4K 10-bit).
STALE_CLIP_S = 3600
_SWEPT = set()      # the clip folders this process has cleared of stale clips


def drop_stale_clips(folder):
    """Remove the warm-up clips in ``folder`` older than STALE_CLIP_S, once per process and folder."""
    folder = Path(folder)
    if folder in _SWEPT:
        return
    _SWEPT.add(folder)
    now = time.time()
    for clip in folder.glob('*.y4m'):
        try:
            if now - clip.stat().st_mtime > STALE_CLIP_S:
                clip.unlink()
        except OSError:
            pass        # gone meanwhile, or still open in a process that has not exited


# Why a job was not cached (done's third argument; '' when it was).
SHADER = 'shader'       # mpv reported a shader failure (config.SHADER_FAILURE): the programs do not compile here
TIMED_OUT = 'timeout'   # no frame with every pass within TIMEOUT
NO_MPV = 'mpv'          # mpv could not start, or exited (crashed on this job: _mpv_failed)
NO_FILE = 'file'        # the shader or clip could not be written, or mpv could not open or read the clip
NO_PASSES = 'passes'    # the shader names none of the passes the job waits for (a generator change)
OTHER_TARGET = 'target'  # an AheadClass job's mpv rendered for another target than the one it was for
NO_OUTPUT = 'output'    # mpv's video output could not start or reconfigure for the clip
NOT_PLAYED = 'played'   # mpv ended the clip with another error (a decoder or filter failed: nothing played)
# mpv's end-file errors (its file_error) and the reason each gives a job; any other error is NOT_PLAYED. A missing
# clip gives 'loading failed', an unreadable one 'unrecognized file format' (mpv 0.41).
END_FILE_ERRORS = {'loading failed': NO_FILE, 'unrecognized file format': NO_FILE,
                   'video output initialization failed': NO_OUTPUT}


class RcaWarmup(QObject):
    """Queue of jobs (compile class, source()) to warm; done(job, ok, why) after each.
    ok False means the warm-up could not cache it; why says the cause (SHADER, TIMED_OUT,
    NO_MPV, NO_FILE, NO_OUTPUT, NOT_PLAYED or NO_PASSES), and only SHADER means the programs do not compile on this GPU.
    The player then stops waiting and lets its own mpv compile. `target` is the player's output target (target()), set by the player;
    a job is tried once per target, so a new display or HDR mode warms again.
    `arguments` returns the player's mpv options that shape its target."""
    done = Signal(object, bool, str)
    _written = Signal(object, str)      # (job, error) from the shader worker, queued to the GUI thread
    _named = Signal(object, object)     # (class, its shader file name or None) from the shader worker
    # A job's shaders and clip are ready (job token, clip, _ready's result); from the writer thread
    clip_written = Signal(object, object, object)
    # The clip of a 4K 10-bit class is 50 MB: written on the GUI thread it took
    # 50-120 ms, a stall the player's keys felt. Tests may write it in place.
    WRITE_IN_THREAD = True

    def __init__(self, host=None, cache=None, shaders=None, arguments=tuple, executor=None):
        super().__init__(host)
        self.host = host
        self.arguments = arguments
        # The player's shader worker (concurrent.futures executor): a doubler or Deband shader
        # that is not on disk yet is generated and written there (the doubler's: 25-50 ms of
        # Python), not on the GUI thread; so are the names of the common jobs' shaders (each
        # needs the shader's text: 15-40 ms of Python per class, 1-1.4 s for the launch's
        # common jobs; measured).
        # None: generated inline (tests).
        self.executor = executor
        self._written.connect(self._shader_written)
        self._named.connect(self._name_known)
        self.naming = None      # the class whose name the worker is finding
        self._unnamed = set()   # classes the worker could not name: ready() finds out inline
        self.cache = Path(cache or mpv_backend.GPU_SHADER_CACHE)
        self.shaders = Path(shaders or SHADER_CACHE)     # read now: a folder pointed elsewhere after import counts
        # Restore, Deband and Denoise as the player runs them with this mpv: before the film grain where its build
        # has those stages (player_shaders._grain_after)
        self.before_grain = self._grain_after()
        self.clip_tag = ''      # in the clip's file name: several warm-ups at once (prepare_screen's lanes)
        self.state_file = self.cache / 'luxacris-rca-warm.json'
        self.queue, self.finished, self._stems = [], set(), {}
        self.admit = None           # the player's warm-up shares idle GPU time with its preparation
        self.playback_retry = QTimer(self)
        self.playback_retry.setSingleShot(True)
        self.playback_retry.timeout.connect(self._next)
        self.current = self.backend = self.widget = self.clip = self.shader = None
        self.before = []
        self.retiring = {}      # finished jobs' mpvs still quitting -> (widget, clip)
        self.urgent = {}        # waiter -> the job it waits for (request's job): they go first
        self.token = None       # the running job's launch; a clip written for another is dropped
        self.writer = None      # the thread writing the running job's clip
        self.failure = ''       # what failed in the last job that ended NO_FILE or OTHER_TARGET (the Playback log says it)
        self.clip_written.connect(self._clip_written)
        self.requests, self.expected, self.seen_target, self.started = {}, set(), None, 0.0
        self.seen_api = None    # the warm-up mpv's own GPU API
        self.target = self.launched_for = None
        self.white = None           # the SDR white the player sends (hdr-reference-white, nits; None: none)
        self.launched_white = None  # the one the running job's mpv was given
        self.loaded = False     # the running job's mpv was given its clip (it started)
        self.gpu_class_status = None     # D3DKMT's answer when its mpv's GPU class was lowered (0: done)
        self.crashes = 0        # jobs in a row whose mpv crashed
        if host is not None:
            host.installEventFilter(self)
        self.timer = QTimer(self)
        self.timer.setInterval(250)
        self.timer.timeout.connect(self._poll)
        self.identity = self._identity()
        # Direct3D 11's, in its jobs' records (compiled_for); read once: an update while the player runs is
        # noticed at its next start
        self.compiler = gpu_api.shader_compiler()
        self.warm, self.last_target = set(), None
        try:
            state = json.loads(self.state_file.read_text(encoding='utf-8'))
            if state.get('mpv') == self.identity:
                self.warm = set(state['jobs'])
                self.last_target = tuple(tuple(pair) for pair in state['target']) or None
        except (OSError, ValueError, KeyError, TypeError):
            pass

    @staticmethod
    def _grain_after():
        from . import mpv_build
        try:
            return mpv_build.carries(executable('mpv'), GRAIN_AFTER_PATCH)
        except (OSError, TypeError):
            return False

    @staticmethod
    def _identity():
        """The mpv the warm jobs were compiled for and PROGRAMS, the player's version of their options."""
        try:
            stat = Path(executable('mpv')).stat()     # MissingOverride is an OSError: no identity
            return f'{stat.st_size}-{stat.st_mtime_ns}-p{PROGRAMS}'
        except (OSError, TypeError):
            return ''

    def _shader(self, cls):
        """The warm-up shader of a class: RCA's, the doubler's that runs at any size, or
        Deband's (the player's own file)."""
        if isinstance(cls, doubler.WarmClass):
            return doubler.shader_file(cls.format, cls.model, self.shaders, mma=cls.mma, activate=0, api=cls.api)
        if isinstance(cls, DebandClass):
            return before_grain_file(pmp_deband.shader_file(cls.format, cls.preset, self.shaders), self.before_grain)
        if isinstance(cls, DenoiseClass):
            return before_grain_file(cls.shader_file(self.shaders), self.before_grain)
        if isinstance(cls, ChromaClass):
            return chroma.shader_file(cls.siting, self.shaders, cls.run(), api=cls.api)
        if isinstance(cls, PluginClass):
            return cls.shader(self.shaders)
        return before_grain_file(rca.shader_file(cls, 'detail', self.shaders), self.before_grain)

    def _path(self, cls):
        """The shader file of a doubler, Deband or Denoise class, without writing it; None for RCA."""
        if isinstance(cls, doubler.WarmClass):
            return doubler.shader_path(cls.format, cls.model, self.shaders, mma=cls.mma, activate=0, api=cls.api)
        if isinstance(cls, DebandClass):
            return before_grain_path(pmp_deband.shader_path(cls.format, cls.preset, self.shaders), self.before_grain)
        if isinstance(cls, DenoiseClass):
            path = dnz.shader_path(cls.format, cls.strength, self.shaders, small=cls.small, large=cls.large,
                                   vulkan=cls.vulkan)
            return before_grain_path(path, self.before_grain)
        if isinstance(cls, ChromaClass):
            return chroma.shader_path(cls.siting, self.shaders, cls.run(), api=cls.api)
        return None

    def _before(self, cls):
        """The shaders that run before the class's own in the player: Restore's, for a
        Deband class after Restore. Restore's hooks run only at the size they were made for,
        so its shader is the one for the job's own size, with the class's bit depth, chroma
        layout and matrix-core variant."""
        if isinstance(cls, DebandClass) and cls.restore is not None:
            r = cls.restore
            fmt = rca.VideoFormat(cls.width, cls.height, r.bits, tuple(r.sub), mma=r.mma)
            return [before_grain_file(rca.shader_file(fmt, 'detail', self.shaders), self.before_grain)]
        return []

    def _stem(self, cls):
        """The class's shader file name: it carries a digest of the generator and
        weights (Deband's: of its text), so a new RCA, doubler or Deband build is warmed
        again. The doubler's and Deband's names are known without writing the shader."""
        if cls not in self._stems:
            self._stems[cls] = self._name(cls)
        return self._stems[cls]

    def stem(self, cls):
        """The class's name in the record (_stem): a digest of its shader's generator and weights,
        so a new build of the shader is another name (gpu_prepare's keys and signatures)."""
        return self._stem(cls)

    def name(self, cls):
        """stem()'s work on any thread, without its cache (gpu_prepare.named runs it on the worker)."""
        return self._name(cls)

    def forget(self, job):
        """Forget that job was tried this session (ready() no longer says so): its owner asks for
        it again after a warm-up that could not run (prepare_screen)."""
        self.finished = {(j, t) for j, t in self.finished if j != job}

    def named(self, cls, stem):
        """A name found elsewhere (gpu_prepare.named on the worker): ready() then needs no shader
        text on the GUI thread."""
        if stem:
            self._stems.setdefault(cls, stem)

    def _name(self, cls):
        """_stem's work, on any thread: it reads nothing of the queue's state."""
        if isinstance(cls, PluginClass):
            return cls.stem(self.shaders)
        path = self._path(cls)
        stem = (path or self._shader(cls)).stem
        if isinstance(cls, DebandClass) and cls.restore is not None:
            stem = '+'.join([*(shader.stem for shader in self._before(cls)), stem])
        return stem

    def _unknown(self, job):
        """With a worker, whether a common job's ready() would need its shader's text on the GUI
        thread (its name is not known yet); the worker finds the name before the job's turn
        (_next). A job a player waits for, and a doubler job (named without its text), are named
        on the GUI thread."""
        cls = base(job[0])
        return (self.executor is not None and cls not in self._stems and cls not in self._unnamed
                and not isinstance(cls, doubler.WarmClass) and job not in self.urgent.values()
                and (job, self._for(job)) not in self.finished)

    def _for(self, job):
        """The target `job` is warmed for now: an AheadClass job's own, else the player's with its SDR
        white (with_white)."""
        if isinstance(job[0], AheadClass):
            return job[0].target
        return with_white(self.target, job[1], self.white)

    def _record(self, job, rendered_for):
        cls, src = job
        return (f'{self._stem(base(cls))}|{_text(record_source(src))}|'
                f'{_text(compiled_for(rendered_for, self.compiler))}')

    def is_warm(self, job):
        """job's programs are cached for the player's target (or, before the
        player knows it, the target of the last warm-up); an AheadClass job's for its own target."""
        ahead = isinstance(job[0], AheadClass)
        rendered_for = job[0].target if ahead else with_white(self.target or self.last_target, job[1], self.white)
        try:
            return rendered_for is not None and self._record(job, rendered_for) in self.warm
        except (OSError, ValueError):
            return False

    def ready(self, job):
        """Nothing left to wait for: job is cached, or was tried this session for
        the player's target."""
        return (job, self._for(job)) in self.finished or self.is_warm(job)

    @property
    def busy(self):
        return self.current is not None

    def request(self, job=None, prewarm=None, behind=False, waiter=None):
        """Warm job first (if given), then the common jobs (prewarm; None: RCA's PREWARM)
        not cached yet; behind: those after the jobs already queued instead. job is one a
        player waits for: it and the others waited for go ahead of every common job, and a
        running job nobody waits for gives way to them (_preempt) and runs again after them.
        waiter (default: the job's kind, one per plugin) waits for one job at a time: its new
        job replaces the one it asked for before."""
        prewarm = PREWARM if prewarm is None else prewarm
        if job:
            key = type(job[0]).__name__ if waiter is None else waiter
            if self.ready(job):
                self.urgent.pop(key, None)
            else:
                self.urgent[key] = job
        urgent = set(self.urgent.values())
        first = [j for j in ([job] if job else []) + [j for j in self.queue if j in urgent]
                 if j != self.current and not self.ready(j)]
        # A common job whose name is not known yet is queued as if not ready: _next drops it if it is
        common = [j for j in prewarm if j != self.current and (self._unknown(j) or not self.ready(j)) and j not in first]
        others = [j for j in self.queue if j not in first]
        self.queue = list(dict.fromkeys(first + (others + common if behind else common + others)))
        if first and self.current is not None and self.current not in urgent:
            self._preempt()
        if self.current is None:
            self._next()

    def retarget_renderer(self, api):
        """Update programs queued before the player's renderer was known, including its waiting Denoise job."""
        def updated(job):
            cls, src = job
            if isinstance(cls, ChromaClass) and cls.api != api:
                return replace(cls, api=api), src
            if isinstance(cls, DenoiseClass):
                layout = denoise_layout(api, cls.small and job in self.urgent.values(), strength=cls.strength)
                return denoise_class(cls.format, cls.strength, *layout), src
            return job

        if (self.current and updated(self.current) != self.current
                and (self.backend is None or isinstance(self.current[0], DenoiseClass))):
            self._preempt()
            QTimer.singleShot(0, self._next)
        changed = {job: updated(job) for job in self.queue}
        self.queue = list(dict.fromkeys(changed.values()))
        self.urgent = {key: changed.get(job, job) for key, job in self.urgent.items()}

    def _not_urgent(self, job):
        """Nobody waits for job any more (done, or dropped as cached)."""
        for key in [key for key, waited in self.urgent.items() if waited == job]:
            del self.urgent[key]

    def _preempt(self):
        """The running common job gives way to a job a player waits for: it goes back to the
        queue right after the jobs players wait for, and its mpv quits (as on Hide)."""
        self.timer.stop()
        urgent = set(self.urgent.values())
        position = next((i for i, j in enumerate(self.queue) if j not in urgent), len(self.queue))
        self.queue.insert(position, self.current)
        self.current = None
        self.token = None
        self._shutdown()

    def withdraw(self):
        """Drop the queue and the running job without waiting for its mpv (it quits in the
        background, as on Hide): its owner asks for the job again later (prepare_screen)."""
        self.queue.clear()
        self.urgent.clear()
        self.naming = None
        self.timer.stop()
        self.current = None
        self.token = None
        self._shutdown()

    def yield_to_playback(self):
        """Stop the helper mpvs before handing over the GPU. Keep the queue and its waiting options."""
        if self.current is not None or self.retiring:
            queue = ([self.current] if self.current is not None else []) + self.queue
            urgent = self.urgent.copy()
            self.withdraw()
            self.queue, self.urgent = queue, urgent
        if self.queue:
            self.playback_retry.start(250)
        children = list(self.retiring)
        for backend in children:
            backend.process.kill()
        return children

    def retire(self):
        """withdraw(), then delete this warm-up once its mpv has quit and its clip writer has ended,
        both in the background: nothing waits on the GUI thread (prepare_screen drops its lanes so
        at a skip and when a video opens; stop() would wait up to 1.5 s for each)."""
        self.withdraw()
        self._delete_when_idle()

    def _delete_when_idle(self):
        if self.retiring or (self.writer is not None and self.writer.is_alive()):
            QTimer.singleShot(50, self, self._delete_when_idle)
            return
        self.deleteLater()

    def stop(self):
        """Stop warming (the player closes): no warm-up mpv outlives it."""
        self.playback_retry.stop()
        self.queue.clear()
        self.naming = None
        self.urgent.clear()
        self.timer.stop()
        self.current = None
        self.token = None
        writer, clip = self.writer, self.clip
        if writer is not None and writer.is_alive():
            # At most the job's shader (generated when not on disk: up to about 0.2 s) and its clip's
            # write (~0.1 s); a half-written clip is not left behind
            writer.join()
            if clip is not None:
                try:
                    clip.unlink(missing_ok=True)
                except OSError:
                    pass
        self._shutdown(wait=True)
        for backend in list(self.retiring):
            backend.close()

    def eventFilter(self, watched, event):
        # Warm only while the player's surface is shown: a hidden window may get
        # no monitor (another target), and its programs would go unused. Hiding
        # puts the running job back at the head of the queue.
        if watched is self.host:
            if event.type() == QEvent.Type.Hide and self.current is not None:
                self.timer.stop()
                self.queue.insert(0, self.current)
                self.current = None
                self._shutdown()
            elif event.type() == QEvent.Type.Show and self.current is None and self.queue:
                QTimer.singleShot(0, self._next)
        return False

    def _next(self):
        if self.current is not None or (self.host is not None and not self.host.isVisible()):
            return      # a job runs, or the surface is hidden (Show resumes the queue)
        if self.queue and self.admit is not None and not self.admit():
            self.playback_retry.start(250)
            return
        while self.queue:
            if self._unknown(self.queue[0]):
                if self.naming is None:
                    self._name_later(base(self.queue[0][0]))
                return      # the worker names it (one at a time); _name_known goes on
            if not self.ready(self.queue[0]):
                break
            self._not_urgent(self.queue.pop(0))
        if not self.queue:
            self._shutdown()
            return
        self.current = self.queue.pop(0)
        self.failure = ''       # each job's own: a later job never says an earlier one's failure
        self.launched_for = self._for(self.current)     # a job that ends before it launches ends for this target
        cls = base(self.current[0])
        path = self._path(cls)
        if path is not None and self.executor is not None and not path.is_file():
            job = self.current

            def write():
                try:
                    self._shader(cls)
                    error = ''
                except Exception as failure:      # reported on the GUI thread
                    error = str(failure) or type(failure).__name__
                self._written.emit(job, error)
            try:
                self.executor.submit(write)
            except RuntimeError:        # the player is closing: its worker is shut down
                self.current = None
            return
        self._prepare()

    def _name_later(self, cls):
        """Find cls's shader file name on the worker; _next goes on when it is known."""
        self.naming = cls

        def name():
            try:
                stem = self._name(cls)
            except Exception:       # noqa: BLE001 -- ready() meets the same failure inline (not warm)
                stem = None
            try:
                self._named.emit(cls, stem)
            except RuntimeError:
                pass        # the warm-up is gone (the player closed)
        try:
            self.executor.submit(name)
        except RuntimeError:        # the player is closing: its worker is shut down
            self.naming = None

    def _name_known(self, cls, stem):
        if stem is None:
            self._unnamed.add(cls)
        else:
            self._stems.setdefault(cls, stem)
        if self.naming == cls:
            self.naming = None
            self._next()

    def _shader_written(self, job, error):
        if job != self.current:
            return      # stopped or hidden meanwhile; the queue tries it again
        if error:
            self.failure = error
            self._finish(False, NO_FILE)
        else:
            self._prepare()

    def _prepare(self):
        """Start the running job: its shaders, the passes it waits for and its clip are made on the
        writer thread (_ready), not on the GUI thread: reading a Restore shader's 548 KB for its pass
        names took 8 ms there, and the 4K 10-bit clip 50-120 ms."""
        cls = base(self.current[0])
        # An AheadClass job has a clip of its own: its own job's mpv may still hold that one open
        ahead = '.ahead' if isinstance(self.current[0], AheadClass) else ''
        try:
            clip = self.shaders / 'warmup' / f'{self._stem(cls)}{self.clip_tag}{PROCESS_TAG}{ahead}.y4m'
        except (OSError, ValueError) as error:
            self.failure = f'{type(error).__name__}: {error}'
            self._finish(False, NO_FILE)
            return
        self.shader, self.before, self.clip, self.expected = None, [], clip, set()
        token = self.token = object()
        if not self.WRITE_IN_THREAD:
            self._clip_written(token, clip, self._ready(cls, clip))
            return

        def write():
            ready = self._ready(cls, clip)
            try:
                self.clip_written.emit(token, clip, ready)
            except RuntimeError:
                pass        # the warm-up is gone (the player closed)
        self.writer = threading.Thread(target=write, name='luxacris-warmup-clip', daemon=True)
        self.writer.start()

    def _ready(self, cls, clip):
        """_prepare's work, on any thread (it reads nothing of the queue's state): (shader, the
        shaders before it, the pass names the job waits for, None, '') once the clip is written, or
        (None, [], set(), why, what failed) with NO_FILE or NO_PASSES. Any failure is returned, so
        the writer thread always reports and the job never stays current."""
        try:
            shader, before = self._shader(cls), self._before(cls)
            expected = self._expected(cls, shader, before)
            if not expected:
                # Nothing to wait for would count the job as warm without compiling anything
                return None, [], set(), NO_PASSES, ''
            clip.parent.mkdir(parents=True, exist_ok=True)
            drop_stale_clips(clip.parent)
        except Exception as error:      # noqa: BLE001 -- a generator's failure too: said, not warmed
            return None, [], set(), NO_FILE, f'{type(error).__name__}: {error}'
        error = self._write(cls, clip)
        if error is not None:
            return None, [], set(), NO_FILE, f'{type(error).__name__}: {error}'
        return shader, before, expected, None, ''

    @staticmethod
    def _expected(cls, shader, before):
        """The pass names whose programs the job waits for (from the shaders' //!DESC lines)."""
        marker = '//!DESC ' + ('DBL' if isinstance(cls, doubler.WarmClass) else
                               pmp_deband.PASS_PREFIX if isinstance(cls, DebandClass) else
                               dnz.PASS_PREFIX if isinstance(cls, DenoiseClass) else 'RCA')
        if isinstance(cls, PluginClass):
            # Which of their passes run follows the window's ratio: any of them proves the job ran
            # (libplacebo's own: any pass). The shader must name the prefix all the same.
            prefix = PLUGIN_PASSES[cls.plugin]
            if shader is not None and not any(
                    line.startswith('//!DESC ' + prefix) for line in shader.read_text(encoding='utf-8').splitlines()):
                raise ValueError(f'{shader.name} names no {prefix} pass')
            return {prefix}
        if not isinstance(cls, ChromaClass):
            expected = {line[len('//!DESC '):].strip() for line in shader.read_text(encoding='utf-8').splitlines()
                        if line.startswith(marker)}
        else:
            # the passes chroma.passes names for its variant
            expected = set(chroma.passes(cls.double)) & {
                line[len('//!DESC '):].strip() for line in shader.read_text(encoding='utf-8').splitlines()
                if line.startswith('//!DESC ')}
        if expected:
            # A paired job waits for Restore's passes too: without them it warmed other programs
            expected |= {line[len('//!DESC '):].strip() for path in before
                         for line in path.read_text(encoding='utf-8').splitlines()
                         if line.startswith('//!DESC RCA')}
        return expected

    @staticmethod
    def _write(cls, clip):
        try:
            write_clip(cls, clip)
        except Exception as error:      # noqa: BLE001 -- returned and said (_ready)
            return error
        return None

    def _clip_written(self, token, clip, ready):
        if token is not self.token or self.current is None:
            # The job was dropped meanwhile (the surface hid, the player closed)
            if clip != self.clip:
                try:
                    clip.unlink(missing_ok=True)
                except OSError:
                    pass
            return
        shader, before, expected, why, self.failure = ready
        if why is not None:
            self._finish(False, why)
            return
        self.shader, self.before, self.expected = shader, before, expected
        self._launch()

    def _launch(self):
        # One mpv per job: every class has the same pass names, so vo-passes of
        # a reused mpv could still list the previous clip's passes.
        backend = mpv_backend.MpvBackend(self)
        if self.admit is not None and not self.admit(backend):
            backend.deleteLater()
            self.yield_to_playback()
            return
        ahead, src = self.current
        cls = base(ahead)
        window = tuple(cls.window) if isinstance(cls, PluginClass) else SMALL
        if self.host is not None:
            # Beneath mpv's picture in the player's own surface: same monitor,
            # same output target, and nothing on screen.
            self.widget = QWidget(self.host)
            self.widget.setAttribute(Qt.WidgetAttribute.WA_NativeWindow)
            self.widget.setGeometry(0, 0, *SMALL)
            self.widget.lower()
            self.widget.show()
        else:
            self.widget = QWidget()     # never shown
            self.widget.setAttribute(Qt.WidgetAttribute.WA_NativeWindow)
            self.widget.setWindowFlags(Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint
                                       | Qt.WindowType.WindowDoesNotAcceptFocus)
            self.widget.resize(*SMALL)
        if window != SMALL:
            device_size(self.widget, *window)
        self.launched_for = self._for(self.current)
        self.loaded = False
        self.gpu_class_status = None
        convert = ':'.join(f'{VF_NAMES.get(k, k)}={v:g}' if isinstance(v, float) else f'{VF_NAMES.get(k, k)}={v}'
                           for k, v in src)
        self.backend = backend
        self.backend.ready.connect(self._load)
        self.backend.event.connect(self._event)
        self.backend.diagnostic.connect(self._diagnostic)
        self.backend.error.connect(self._mpv_failed)
        self.backend.process.started.connect(self._lower_priority)
        arguments = tuple(ahead.arguments if isinstance(ahead, AheadClass) else self.arguments())
        if isinstance(cls, PluginClass) and cls.plugin == 'dither' and int(cls.variant[0]) == 10:
            # the player runs Dither at 10 bits on the output stages in 32-bit float where its build has them
            # (PlayerWindow._output_float32_wanted): their formats are part of its programs
            from .config import OUTPUT_FLOAT32_PATCH, MissingOverride, executable, with_output_float32_arguments
            from . import mpv_build
            try:
                carried = mpv_build.carries(executable('mpv'), OUTPUT_FLOAT32_PATCH)
            except MissingOverride:
                carried = False         # the backend's start says so
            # not where the player's mpv found libplacebo refusing them on this GPU: it no longer asks for them
            owner = self.host.window() if self.host is not None else None
            refused = getattr(owner, '_stages_state', None) == 'refused'
            arguments = tuple(with_output_float32_arguments(arguments, carried and not refused))
        self.launched_white = white_of(arguments)
        opts = cls.shader_opts if isinstance(cls, PluginClass) else {}
        if opts:
            arguments += ('--glsl-shader-opts=' + ','.join(f'{k}={v}' for k, v in opts.items()),)
        self.backend.start(int(self.widget.winId()), web=False, extra=(
            '--force-render=yes', '--mute=yes', '--audio=no', '--loop-file=inf', '--hwdec=no',
            *arguments, f'--vf=format={convert}'))

    def _lower_priority(self):
        """FXC compiles on the CPU; stay behind the user's own work. A job for an output the player
        does not have yet (AheadClass) only when the CPU has nothing else to do."""
        if os.name != 'nt' or self.backend is None:
            return
        ahead = self.current is not None and isinstance(self.current[0], AheadClass)
        kernel = ctypes.windll.kernel32
        handle = kernel.OpenProcess(0x0200, False, int(self.backend.process.processId()))  # PROCESS_SET_INFORMATION
        if handle:
            kernel.SetPriorityClass(handle, IDLE_PRIORITY_CLASS if ahead else BELOW_NORMAL_PRIORITY_CLASS)
            kernel.CloseHandle(handle)

    def _lower_gpu_priority(self):
        """Its renders behind the player's on the GPU (GPU_CLASS; an ahead job idle), once its mpv has a device."""
        if os.name != 'nt' or self.backend is None or GPU_CLASS is None:
            return
        ahead = self.current is not None and isinstance(self.current[0], AheadClass)
        kernel = ctypes.windll.kernel32
        handle = kernel.OpenProcess(0x0200, False, int(self.backend.process.processId()))  # PROCESS_SET_INFORMATION
        if handle:
            # NTSTATUS, 0 when lowered (a refusal leaves Windows' default); the HANDLE passed pointer-sized
            self.gpu_class_status = ctypes.windll.gdi32.D3DKMTSetProcessSchedulingPriorityClass(
                ctypes.c_void_p(handle), GPU_IDLE if ahead else GPU_CLASS)
            kernel.CloseHandle(handle)

    def _load(self):
        if self.current is None or self.backend is None:
            return
        self.loaded = True
        self.backend.set('glsl-shaders', [*map(str, self.before), *([str(self.shader)] if self.shader is not None else [])])
        self.backend.command('loadfile', str(self.clip))
        self.started = time.monotonic()
        self.timer.start()
        self._lower_gpu_priority()

    def _poll(self):
        if time.monotonic() - self.started > TIMEOUT:
            self._finish(False, TIMED_OUT)
        elif self.backend is not None and self.backend.connected:
            if self.gpu_class_status:       # refused at _load (its device may not have been made yet)
                self._lower_gpu_priority()
            # The target first: mpv sets both after the first frame and answers in
            # order, so the poll that finds the passes also knows the target.
            for prop in ('current-gpu-context', 'video-target-params', 'vo-passes'):
                self.requests[self.backend.command('get_property', prop)] = prop

    def _event(self, message):
        if message.get('event') == 'end-file' and message.get('reason') == 'error' and self.current is not None:
            # mpv ended the clip with an error: no frame will come, so the job ends now, not after TIMEOUT; not
            # warmed, tried again later. Why (END_FILE_ERRORS): the clip could not be opened or read (NO_FILE),
            # the video output did not start (NO_OUTPUT), or anything else (NOT_PLAYED)
            error = message.get('file_error') or 'error'
            self.failure = f"mpv could not play {self.clip.name if self.clip else 'the clip'}: {error}"
            self._finish(False, END_FILE_ERRORS.get(error, NOT_PLAYED))
            return
        prop = self.requests.pop(message.get('request_id'), None) if 'request_id' in message else None
        if self.current is None or prop is None:
            return
        data = message.get('data') or {}
        if prop == 'current-gpu-context':
            self.seen_api = gpu_api.context_api(data) or self.seen_api
            return
        if prop == 'video-target-params':
            self.seen_target = target(data, self.seen_api) or self.seen_target
            return
        fresh = {p.get('desc', '') for p in data.get('fresh', [])}
        if all(any(desc.startswith(name) for desc in fresh) for name in self.expected):
            self._finish(True)

    def _diagnostic(self, message):
        if self.current is not None and any(marker in message.lower() for marker in SHADER_FAILURE):
            self._finish(False, SHADER)

    def _mpv_failed(self, _message):
        """The job's mpv failed. One that played its clip and then exited crashed on this job (a
        source mpv cannot render this way): that job fails and the queue goes on, until CRASHES
        jobs in a row crash. One that never played its clip could not start: nothing more can be
        warmed this session. An AheadClass job's mpv ends only the ahead jobs (_abort_ahead)."""
        if self.current is not None and isinstance(self.current[0], AheadClass):
            self._abort_ahead()
            return
        if self.current is not None and self.loaded and self.crashes + 1 < CRASHES:
            self.crashes += 1
            self._finish(False, NO_MPV)
        else:
            self._abort()

    def _abort_ahead(self):
        """An AheadClass job's mpv failed: it and the queued ahead jobs end (NO_MPV, tried for their
        targets); the jobs for the player's own output go on, and the failure does not count toward
        CRASHES."""
        rest = [job for job in self.queue if isinstance(job[0], AheadClass)]
        self.queue[:] = [job for job in self.queue if not isinstance(job[0], AheadClass)]
        for job in rest:
            self.finished.add((job, self._for(job)))
            self.done.emit(job, False, NO_MPV)
        self._finish(False, NO_MPV)

    def drop_ahead(self):
        """A new video: the AheadClass jobs leave the queue and a running one quits, in the background
        and not recorded (nothing was tried), so the previous video's ahead work never runs while a film
        starts; the next video's come HDR_AHEAD_MS later (PlayerWindow._hdr_ahead)."""
        self.queue[:] = [job for job in self.queue if not isinstance(job[0], AheadClass)]
        if self.current is not None and isinstance(self.current[0], AheadClass):
            self.timer.stop()
            self.current = None
            self.token = None
            self.seen_target = self.seen_api = None
            self._shutdown()
            QTimer.singleShot(0, self._next)

    def _abort(self):
        """mpv could not start, or crashed CRASHES jobs in a row: nothing more can be warmed this
        session."""
        rest = list(self.queue)
        self.queue.clear()
        self.urgent.clear()
        self._shutdown()
        if self.current is not None:
            self._finish(False, NO_MPV)
        for job in rest:
            self.finished.add((job, self._for(job)))
            self.done.emit(job, False, NO_MPV)

    def _finish(self, ok, why=''):
        self.timer.stop()
        job, self.current = self.current, None
        if job is None:
            return
        self._not_urgent(job)
        # An AheadClass job is never recorded for the player's target: it was rendered for another
        ahead = isinstance(job[0], AheadClass)
        if self.seen_target is not None:     # what its mpv rendered for, with the white it was given
            rendered_for = with_white(self.seen_target, job[1], self.launched_white)
        else:
            rendered_for = job[0].target if ahead else with_white(self.target or self.last_target, job[1], self.white)
        self.seen_target = None
        self.seen_api = None
        if why != NO_MPV:
            self.crashes = 0
        self._shutdown()
        # Tried for the target it started for: after a new display mode or monitor
        # the player's request warms it again.
        self.finished.add((job, self.launched_for))
        if ok and ahead and rendered_for != job[0].target:
            # Its programs are another output's: the switch would compile them all again (e.g. on an SDR
            # desktop mpv reports the monitor's SDR black, 0.01 nits, for a PQ target)
            ok, why = False, OTHER_TARGET
            self.failure = f'its mpv rendered for {target_difference(rendered_for, job[0].target)}'
        if ok and rendered_for is not None:
            self.warm.add(self._record(job, rendered_for))
            if ahead:
                self._save(None)        # the target of the player's last warm-up stays the record's
            else:
                self.last_target = with_white(rendered_for, None, None)     # the player's target alone
                self._save(self.last_target)
        self.done.emit(job, ok, '' if ok else why)
        QTimer.singleShot(0, self._next)

    def _save(self, rendered_for):
        """Write the record. The other app (YouTube / Local Player) may write it at
        the same time: keep what it recorded for this mpv, write through a temp
        file of our own, and give up quietly while the other holds the file.
        rendered_for None (an AheadClass job): the record's target stays as it was."""
        kept = None
        try:
            state = json.loads(self.state_file.read_text(encoding='utf-8'))
            if state.get('mpv') == self.identity:
                self.warm |= {job for job in state['jobs'] if isinstance(job, str)}
                kept = state.get('target')
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            pass
        if rendered_for is None:
            rendered_for = kept or self.last_target or ()
        try:
            self.cache.mkdir(parents=True, exist_ok=True)
            atomic_file.write_text(self.state_file, json.dumps({'mpv': self.identity, 'target': rendered_for,
                                                                'jobs': sorted(self.warm)}))
        except OSError:
            pass

    def _shutdown(self, wait=False):
        """End the running job's mpv. It quits in the background (quit_later):
        close() would block the GUI thread for its renderer's teardown, 0.1-0.2 s
        after every job, just when a user who has opened a film looks for a
        place in it with the arrow keys. Its native child and clip go once it
        has exited (mpv keeps the clip open until then), and nothing it still
        sends reaches the next job. wait: quit before returning (stop())."""
        self.requests.clear()
        backend, widget, clip = self.backend, self.widget, self.clip
        self.backend = self.widget = self.clip = None
        if backend is None:
            self._retire(None, widget, clip)
            return
        for signal in (backend.ready, backend.event, backend.diagnostic, backend.error):
            try:
                signal.disconnect()
            except (RuntimeError, TypeError):
                pass
        self.retiring[backend] = (widget, clip)
        backend.released.connect(lambda: self._retire(backend, *self.retiring.pop(backend, (None, None))))
        if wait:
            backend.close()
        else:
            backend.quit_later()

    def _retire(self, backend, widget, clip):
        if backend is not None:
            backend.deleteLater()
        if widget is not None:
            widget.hide()
            widget.deleteLater()
        # A job relaunched meanwhile (the surface hid and showed) uses the same clip
        if clip is not None and clip != self.clip:
            try:
                clip.unlink(missing_ok=True)
            except OSError:
                pass


def stop_all(warmups, wait_ms=1500):
    """stop() for several warm-ups at once (the player closes with prepare_screen's lanes): every
    mpv is asked to quit first and they are waited for together, so N warm-ups wait once (up to
    wait_ms), not N times; one still running then is killed."""
    warmups = list(warmups)
    for warmup in warmups:
        warmup.withdraw()
    deadline = time.monotonic() + wait_ms / 1000
    for warmup in warmups:
        for backend in list(warmup.retiring):
            process = backend.process
            left = int(max(0.0, deadline - time.monotonic()) * 1000)
            if process.state() != QProcess.ProcessState.NotRunning and not process.waitForFinished(left):
                process.kill()
    for warmup in warmups:
        warmup.stop()
