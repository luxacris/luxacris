# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Preparing this GPU on first launch (design 11.22): what triggers it, what it prepares, and its
progress. Both players run it through luxacris.prepare_screen.Preparation.

- **What triggers the screen** (fingerprint, Record.reason): mpv's shader cache serves a program
  only to a byte-identical request, and what makes a request differ besides the shader text and
  the output target was measured: the GPU API
  (Vulkan keeps SPIR-V and the driver's pipeline cache, Direct3D 11 the HLSL compiler's bytecode),
  the GPU and its driver (each Vulkan pipeline object carries the driver's own pipeline-cache
  header: vendor, device and pipeline-cache UUID), the mpv build (libplacebo is built into it
  and keys its cache objects by its version) and, on Direct3D 11, the version of Windows' shader compiler
  (libplacebo keys each program by it; a Windows update may replace it). The record lives inside the shader cache folder
  (config.GPU_SHADER_CACHE), so a cache that was cleared with TEMP prepares again too.
- **What is prepared** (plan): background warm-up jobs (luxacris.shader_warmup), each one shader of
  one plugin for one kind of source and size, compiled for this GPU and this display in a warm-up
  mpv beneath the player's picture; on screen the ones a first play would otherwise wait or
  stutter for, then the rest in the background (Item.screen). The list and why each entry is
  there or left out are in design 11.22, with the measured time per item and cache size.
- **Progress** (Progress): the share of the expected time done (Item.weight, measured per API),
  and the current step in plain words.
"""
from __future__ import annotations

import json
import os
import struct
import time
from pathlib import Path
from typing import NamedTuple

from . import atomic_file

# 2: programs compiled with the hook outputs at their components on Direct3D 11 too (config.hook_formats_on), so a
# record of 1 was made for other programs there; 3: peak detection at display_output.PEAK_PERCENTILE (its histogram
# and the smoothing's percentile are other programs than at the brightest pixel)
VERSION = 3
RECORD_NAME = 'luxacris-prepared.json'        # next to the cache it describes (as shader_warmup's record)

# Why the screen shows (Record.reason): the first launch, or what changed since the last preparation.
FIRST = 'first'
REASONS = {FIRST: 'first launch', 'gpu': 'a new GPU', 'driver': 'a new graphics driver',
           'mpv': 'a new mpv build', 'api': 'another renderer', 'compiler': 'another Direct3D shader compiler',
           'unrecorded': 'the Direct3D shader compiler was not recorded', 'cache': 'the shader cache was cleared'}
# The record's states: what the last preparation for its fingerprint did.
DONE = 'done'               # the screen ran to its end (written then; again when the background part ends):
                            # no screen again. Record.done says which items are prepared, Record.failed
                            # which of them did not compile.
BACKGROUND = 'background'   # the screen was skipped (the button, Esc, a file opened): no screen again


def fingerprint(api, adapter, mpv_build, compiler=''):
    """What every compiled program in mpv's shader cache depends on apart from its shader and the
    output target: the GPU API, the rendering GPU (name, vendor and device id) and its driver
    version, the mpv build (quality_tiers.binary) and, on Direct3D 11, the shader compiler's version
    (`compiler`, gpu_api.shader_compiler: a Windows update may replace it; a record without it was
    made by an unknown one: changed() says 'unrecorded'). None while any of the rest is unknown (the screen waits for mpv to name
    its renderer and, on Vulkan, for the device probe)."""
    if not api or not adapter or not mpv_build:
        return None
    name, vendor, device, driver = (list(adapter) + ['', 0, 0, ''])[:4]
    out = {'api': str(api), 'gpu': [str(name), int(vendor or 0), int(device or 0)], 'driver': str(driver or ''),
           'mpv': str(mpv_build)}
    if api == 'd3d11':
        out['compiler'] = str(compiler or '')
    return out


def changed(old, new):
    """What differs between two fingerprints, as a REASONS key ('' when nothing does)."""
    if not old:
        return FIRST
    for key in ('gpu', 'driver', 'mpv', 'api', 'compiler'):
        if old.get(key) != new.get(key):
            # A Direct3D 11 record from before the fingerprint named the compiler: made by an unknown one
            return 'unrecorded' if key == 'compiler' and key not in old else key
    return ''


class Record:
    """What was prepared, for which fingerprint, in `folder` (mpv's shader cache folder)."""

    def __init__(self, folder):
        self.path = Path(folder) / RECORD_NAME
        self.data = self._read()

    def _read(self):
        try:
            data = json.loads(self.path.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            return {}
        if not isinstance(data, dict) or data.get('version') != VERSION or not isinstance(data.get('fingerprint'), dict):
            return {}
        return data

    def reason(self, current, cache_objects=None):
        """Why the screen shows now (a REASONS key), or '' when this fingerprint was prepared
        (done, or continued in the background). cache_objects: how many compiled objects the cache
        folder holds; none at all after a preparation means it was cleared."""
        why = changed(self.data.get('fingerprint'), current)
        if why:
            return why
        if cache_objects is not None and cache_objects == 0 and self.data.get('objects', 0) > 0:
            return 'cache'
        if self.data.get('state') not in (DONE, BACKGROUND):
            return FIRST
        return ''

    @property
    def done(self):
        """Keys of the items prepared for this fingerprint (or tried: failed ones are in `failed`)."""
        return set(self.data.get('items') or ())

    @property
    def failed(self):
        """{signature(): why} of the shaders that did not compile on this GPU (PlayerWindow._prepared_culprit
        compares the signatures)."""
        failed = self.data.get('failed')
        return dict(failed) if isinstance(failed, dict) else {}

    def start(self, current, fresh=False):
        """A new preparation for `current`: what an earlier fingerprint recorded is dropped; with
        `fresh` (the cache was cleared), what this one prepared, but not what did not compile here."""
        if changed(self.data.get('fingerprint'), current):
            self.data = {}
        elif fresh:
            self.data = {key: self.data[key] for key in ('state', 'failed') if key in self.data}
        self.data.update({'version': VERSION, 'fingerprint': current})
        self.data.setdefault('items', [])
        self.data.setdefault('failed', {})
        self.save()

    def item(self, key, failed_shader=None, why=''):
        """Item `key` is prepared (compiled, or `failed_shader`, its signature, did not compile here)."""
        items = self.data.setdefault('items', [])
        if key not in items:
            items.append(key)
        if failed_shader:
            self.data.setdefault('failed', {})[failed_shader] = why
        self.save()

    def finish(self, state, objects=None, seconds=None):
        if state is not None:       # only a local screen can finish or skip its calibration
            self.data['state'] = state
        self.data['when'] = time.strftime('%Y-%m-%d %H:%M:%S')
        if objects is not None:
            self.data['objects'] = int(objects)
        if seconds is not None:
            self.data['seconds'] = round(float(seconds), 1)
        self.save()

    def save(self):
        """Best effort, through a temporary file of this process: a cache folder that cannot be
        written only means preparing again next time."""
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            atomic_file.write_text(self.path, json.dumps(self.data, indent=1, sort_keys=True))
        except OSError:
            return False
        return True


def cache_objects(folder):
    """How many compiled objects mpv's shader cache folder holds (its `shader_*` files)."""
    try:
        return sum(1 for entry in os.scandir(folder) if entry.name.startswith('shader_'))
    except OSError:
        return 0


class Item(NamedTuple):
    key: str            # stable name: recorded as done (Record.item); with its shader's name (named)
    step: str           # what the screen says while it runs ("Restore · 4K HDR10")
    job: tuple          # the warm-up job: (class, source) for shader_warmup.RcaWarmup
    group: str          # the plugin (or 'picture' for libplacebo's own passes)
    screen: bool        # prepared on screen (True) or after it, in the background
    weight: float       # its expected seconds on this API (measured), for the progress bar
    kind: str = 'sdr8'  # the source kind (SOURCES): the warm-up mpv gets that kind's output options
    name: str = ''      # the warm-up job's name (RcaWarmup.stem: a digest of its shader's generator
                        # and weights), '' until named


# The source kinds prepared, as the hooked planes' upload format and colours (shader_warmup.source):
# what each compiles to was measured to follow the bit depth and the transfer, not the mastering
# metadata nor the chroma siting (measured). A Dolby
# Vision video's hooks see its base layer (shader_warmup.WARM_MATRIX): HDR10's programs.
_BT2020 = (('colormatrix', 'bt.2020-ncl'), ('colorlevels', 'limited'), ('primaries', 'bt.2020'))
_SDR = (('colormatrix', 'bt.709'), ('colorlevels', 'limited'), ('primaries', 'bt.709'),
        ('gamma', 'bt.1886'), ('light', 'display'), ('chroma-location', 'mpeg2/4/h264'))
SOURCES = {
    'sdr8': (('fmt', 'nv12'),) + _SDR,
    'sdr10': (('fmt', 'p010'),) + _SDR,
    'hdr10': (('fmt', 'p010'),) + _BT2020 + (('gamma', 'pq'), ('light', 'display'), ('chroma-location', 'uhd'),
                                            ('min-luma', 0.005), ('max-luma', 1000.0), ('max-cll', 1000),
                                            ('max-fall', 400)),
    'hlg': (('fmt', 'p010'),) + _BT2020 + (('gamma', 'hlg'), ('light', 'hlg'), ('chroma-location', 'uhd'),
                                          ('max-luma', 1000.0)),
}
# An HDR10 video's scene above a PQ output's peak: libplacebo's own output pass then maps its tones, a scene
# at or below the peak passes untouched (the player's build, libplacebo-0002), and each form is its own
# program (measured: an unprepared first such scene compiled 78 ms on Direct3D 11, 60 ms on Vulkan). So
# on an HDR desktop HDR10's libplacebo passes are prepared twice, the second time from a clip at 10 000 nits
# mastered for 10 000 (shader_warmup.ABOVE_PEAK).
ABOVE_PEAK_SOURCE = tuple((k, {'max-luma': 10000.0, 'max-cll': 10000}.get(k, v)) for k, v in SOURCES['hdr10'])
BITS = {'sdr8': 8, 'sdr10': 10, 'hdr10': 10, 'hlg': 10}
GAMMA = {'sdr8': 'bt.1886', 'sdr10': 'bt.1886', 'hdr10': 'pq', 'hlg': 'hlg'}
KIND_NAMES = {'sdr8': 'SDR', 'sdr10': '10-bit SDR', 'hdr10': 'HDR10', 'hlg': 'HLG'}
# On screen: the kinds of most films (Blu-ray and web SDR, UHD HDR10); HLG (broadcast) after it.
SCREEN_KINDS = ('sdr8', 'sdr10', 'hdr10')
SIZES = {'1080p': (1920, 1080), '4K': (3840, 2160)}
# Denoise compiles anew for each frame size, so a film encoded without its
# black bars compiles its own at its first play (measured at 3840x1600: Vulkan froze the
# picture 0.89 s for Deband and Denoise picked by hand, Direct3D 11 kept them off 10.3 s; Deband's
# programs have since served every size, pmp_deband.compile_class). These are
# common cropped sizes of UHD and HD films, each in the kind it is common in (3840x1600 10-bit SDR,
# 3840x1920 HDR10, 1920x800 8-bit SDR); in the background, for the Denoise strength in use only.
CROPPED_SIZES = {'4K 2.40:1': ((3840, 1600), ('sdr10',)), '4K 2:1': ((3840, 1920), ('hdr10',)),
                 '1080p 2.40:1': ((1920, 800), ('sdr8',))}
# Downscale's warm-up windows, a 64 px clip shown in each (each window size prepares programs of
# its own: measured)
DOWNSCALE_WINDOWS = ((40, 40), (20, 20), (12, 12))

# Expected seconds per item and lane (wall time: the warm-up mpv's start, the clip, the compile),
# measured per API.
# The progress bar's weights; the time left is re-estimated from the time so far.
WEIGHTS = {
    'vulkan': {'picture': 0.6, 'restore': 0.9, 'double': 1.9, 'deband': 1.5, 'denoise': 1.1, 'chroma': 0.6,
               'sharpen': 0.6, 'levels': 0.6, 'dither': 0.6, 'downscale': 0.7, 'upscale': 0.6, 'motion': 0.8},
    'd3d11': {'picture': 0.4, 'restore': 13.4, 'double': 24.7, 'deband': 6.0, 'denoise': 3.5, 'chroma': 0.4,
              'sharpen': 0.4, 'levels': 0.3, 'dither': 0.8, 'downscale': 0.5, 'upscale': 0.4, 'motion': 1.1},
}


def transfer(source):
    """'pq', 'hlg' or 'sdr': the transfer of a warm-up source (pairs) or of mpv's video-params (a dict)."""
    gamma = str((dict(source) if not isinstance(source, dict) else source).get('gamma') or '').lower()
    return gamma if gamma in ('pq', 'hlg') else 'sdr'


def signature(group, cls, source, name):
    """What a shader that failed to compile in the preparation stands for, as the player compares it
    with what it runs (PlayerWindow._prepared_culprit): the plugin, its compile class (the programs
    are the same for any preset and size of the class) with the warm-up job's name (`name`:
    RcaWarmup.stem, a digest of the shader's generator and weights) or its shader file's name (the
    later stages: the same generator and options write the same file, named by a digest of its
    text), and the source's transfer. Another build of the shader is another signature: what did
    not compile in one build does not keep the next one off. None for libplacebo's own passes
    (nothing to turn off) or without a name."""
    if not name:
        return None
    trc = transfer(source)
    if group in ('restore', 'double', 'denoise'):
        return f'{group}:{cls!r}:{trc}@{name}'
    if group == 'deband':
        return f'deband:{cls.width}x{cls.height}:{cls.bits}:{tuple(cls.sub)}:{cls.preset}:{trc}@{name}'
    if group == 'chroma':
        return f'chroma:{cls.siting}:{cls.bits}:{bool(cls.double)}:{trc}@{name}'
    if group in ('sharpen', 'levels', 'dither', 'downscale', 'upscale', 'motion'):
        return f'{group}:{name}:{trc}'
    return None


class Context(NamedTuple):
    """What the plan depends on: the player's renderer, display and the options switched on now."""
    api: str                            # 'vulkan' or 'd3d11'
    display: tuple                      # the full screen in device pixels (w, h)
    hdr_display: bool = False           # Windows HDR is on: outputs may be PQ
    mma: bool = False                   # the matrix-core variants run here (Vulkan with matrix cores)
    double_models: tuple = ('clean',)   # the Double models this build ships and this GPU runs
    restore: bool = True                # switched on now (they go on screen)
    double: str = ''                    # the chosen Double model, '' without Double bands
    deband: tuple = ()                  # the Deband presets in use (() for off or mpv's own)
    denoise: str = ''                   # the Denoise strength, '' for off
    chroma: bool = True                 # Chroma · detail chosen (the default)
    sharpen: str = ''                   # the Sharpen strength chosen, '' for off or Auto (its strength depends on the file)
    motion: bool = False
    rescale: bool = True                # Rescale on: Upscale and Downscale may run
    converted: bool = False             # the build has the CONVERTED stage: Sharpen runs there (beside Motion at film rates too)
    plain: tuple = ()                   # with `mma`: the plugins ('restore', 'double') whose plain variants run all the same


def outputs(context):
    """The output transfers a video may get on this display (sharpen.transfer's values): SDR on an
    SDR desktop; on an HDR desktop PQ too (which one a video gets follows its kind and the HDR
    mode chosen, for HDR and SDR sources alike: both are prepared)."""
    return ('sdr', 'pq') if context.hdr_display else ('sdr',)


def picture(width, height, video=(1920, 1080)):
    """The size mpv shows `video` at in a width x height window, keeping its shape (mpv's video/out/aspect.c
    aspect_calc_panscan, with its single-precision arithmetic): Motion's shader is written at the picture's size
    (picture_status.video_rect), which on a screen that is not 16:9 is not the screen's. A 1080p video: the size
    its job plays."""
    def single(x):
        return struct.unpack('f', struct.pack('f', x))[0]
    vw, vh = video
    w, h = width, int(single(single(single(width) / vw) * vh))
    if h > height or h < vh:
        wide = int(single(single(single(height) / vh) * vw))
        if wide <= width:
            w, h = wide, height
    return w, h


def plan(context):
    """The items to prepare for `context`, on screen first (Item.screen), most common first."""
    from . import chroma, doubler, motion, pmp_deband, rca, sharpen   # noqa: F401 (shader_warmup imports Qt)
    from . import denoise as dnz
    from . import shader_warmup as sw
    from .config import DENOISERS
    weights = WEIGHTS.get(context.api, WEIGHTS['d3d11'])
    out = []

    def add(key, step, cls, kind, group, screen, source=None):
        if cls is not None:
            out.append(Item(key, step, (cls, source or SOURCES[kind]), group, bool(screen), weights[group], kind))

    width, height = context.display
    # libplacebo's own passes: each size and kind at the full screen's size, and 4K in a window of half
    # the screen (its programs follow whether the picture is enlarged, kept or reduced, and how much
    # it is reduced, not by how much it is enlarged: measured); on an HDR desktop HDR10's also for a scene
    # above the display's peak (ABOVE_PEAK_SOURCE)
    for kind in SOURCES:
        variants = [((), '', None)]
        if kind == 'hdr10' and 'pq' in outputs(context):
            variants.append((sw.ABOVE_PEAK, ', bright scenes', ABOVE_PEAK_SOURCE))
        for variant, words, source in variants:
            tag = ''.join(f'-{part}' for part in variant)
            for size, (w, h) in SIZES.items():
                add(f'picture-{kind}-{size}{tag}', f'Picture · {size} {KIND_NAMES[kind]}{words}',
                    sw.PluginClass('', variant, w, h, BITS[kind], (width, height)), kind, 'picture',
                    kind in SCREEN_KINDS, source)
            add(f'picture-{kind}-4K-window{tag}', f'Picture · 4K {KIND_NAMES[kind]} in a window{words}',
                sw.PluginClass('', variant, 3840, 2160, BITS[kind], (width // 2, height // 2)), kind, 'picture',
                False, source)
    # Restore: its compile classes cover every size up to theirs; luma only is Fit to this GPU's step
    for kind in SOURCES:
        for size, (w, h) in SIZES.items():
            mma = context.mma and 'restore' not in context.plain
            cls = rca.compile_class(rca.VideoFormat(w, h, BITS[kind]), mma=mma)
            add(f'restore-{kind}-{size}{"-mma" if mma else ""}', f'Restore · {size} {KIND_NAMES[kind]}', cls,
                kind, 'restore', context.restore and kind in SCREEN_KINDS)
    # Double: every bucket of each model it may run, 8 and 10 bit, SDR and HDR
    for model in context.double_models:
        mma = (context.mma and 'double' not in context.plain) or model in doubler.MATRIX_ONLY
        name = {'clean': 'Double Movie', 'max': 'Double Max', 'streamed': 'Double Stream'}.get(model, 'Double')
        for kind in ('sdr8', 'sdr10', 'hdr10', 'hlg'):
            for w, h in ((1920, 1088), (1280, 720), (2560, 1440)):
                cls = doubler.compile_class(doubler.VideoFormat(w, h, BITS[kind], kind in ('hdr10', 'hlg')), model, mma,
                                            context.api)
                label = {1088: '1080p', 720: '720p', 1440: '1440p'}[h]
                screen = model == context.double and h == 1088 and kind in SCREEN_KINDS and height > 1088
                # the plain variant's Vulkan layout; a class the doubler does not make (None) is left out by add
                variant = '' if cls is None else '-mma' if mma else '-vk' if cls.api else ''
                add(f'double-{model}-{kind}-{label}{variant}', f'{name} · {label} {KIND_NAMES[kind]}',
                    cls, kind, 'double', screen)
    # Deband: one item per kind and preset (its compile class covers every size up to 4096x2304)
    for kind in SOURCES:
        for preset in pmp_deband.PRESETS:
            cls = sw.deband_class(pmp_deband.VideoFormat(*SIZES['1080p'], BITS[kind], (2, 2)), preset)
            add(f'deband-{preset}-{kind}', f'Deband · {KIND_NAMES[kind]}', cls, kind, 'deband',
                preset in context.deband and kind in SCREEN_KINDS)
    # Denoise: one item per frame size, 1080p and 4K (the warm-up's classes)
    layouts = {strength: sw.denoise_layout(context.api, strength=strength) for strength in dnz.STRENGTHS}
    for kind in SOURCES:
        for size, (w, h) in SIZES.items():
            for strength in dnz.STRENGTHS:
                cls = sw.denoise_class(dnz.VideoFormat(w, h, BITS[kind], (2, 2)), strength, *layouts[strength])
                add(f'denoise-{strength}-{kind}-{size}', f'Denoise · {size} {KIND_NAMES[kind]}', cls, kind, 'denoise',
                    strength == context.denoise and kind in SCREEN_KINDS)
    # The cropped sizes (CROPPED_SIZES), for what is in use: in the background
    for size, ((w, h), kinds) in CROPPED_SIZES.items():
        for kind in kinds:
            if context.denoise:
                cls = sw.denoise_class(dnz.VideoFormat(w, h, BITS[kind], (2, 2)), context.denoise, *layouts[context.denoise])
                add(f'denoise-{context.denoise}-{kind}-{w}x{h}', f'Denoise · {size} {KIND_NAMES[kind]}', cls, kind,
                    'denoise', False)
    # Denoise's form after a Dolby Vision full enhancement layer (FEL): UHD Blu-ray's 4K 10-bit top-left video, on
    # the HDR10 clip, whose programs serve a FEL title's but for 1-2 objects (measured: Direct3D 11 4.2 s of
    # compiling at first use without it, 0.1 s with it, measured), in the background; each level without Temporal,
    # which does not run after the layer
    for strength in DENOISERS.values():
        cls = sw.denoise_class(dnz.VideoFormat(3840, 2160, 10, (2, 2), after=dnz.SITES['uhd']), strength, *layouts[strength])
        add(f'denoise-el-{strength}-hdr10-4K', 'Denoise · 4K Dolby Vision', cls, 'hdr10', 'denoise', False)
    # Chroma · detail: each siting, alone and with Double (10-bit SDR compiles as 8-bit: measured)
    for kind in ('sdr8', 'hdr10', 'hlg'):
        for siting in chroma.SITINGS:
            for double in (False, True):
                cls = sw.chroma_class(siting, 1920, 1080, BITS[kind], double, context.api)
                usual = siting == ('left' if kind == 'sdr8' else 'top-left')
                add(f'chroma-{siting}{"-double" if double else ""}-{kind}', f'Chroma · {KIND_NAMES[kind]}',
                    cls, kind, 'chroma', context.chroma and usual and kind in SCREEN_KINDS and
                    (not double or bool(context.double)))
    # The later stages are prepared per source transfer and output, at one size (Motion at the picture a 16:9
    # 1080p video takes on the full screen, `picture`); 10-bit SDR shares 8-bit SDR's (measured).
    pw, ph = picture(width, height)
    for kind in ('sdr8', 'hdr10', 'hlg'):
        for trc in outputs(context):
            hdr = sharpen.hdr_amount(trc, GAMMA[kind])
            # at CONVERTED where the build has it (on screen, Motion at film rates too), and at OUTPUT (beside
            # Motion's forms for frames faster than the refreshes)
            stages = ('CONVERTED', 'OUTPUT') if context.converted else ('OUTPUT',)
            for strength in sharpen.STRENGTHS:
                for stage in stages:
                    screen = (strength == context.sharpen and kind in SCREEN_KINDS
                              and (stage == 'CONVERTED') == context.converted)
                    add(f'sharpen-{strength}-{trc}{"-hdr" if hdr else ""}{"-converted" if stage == "CONVERTED" else ""}'
                        f'-{kind}', f'Sharpen · {KIND_NAMES[kind]}',
                        sw.PluginClass('sharpen', (strength, trc, hdr, stage), bits=BITS[kind]), kind, 'sharpen',
                        screen)
            # Brightness, Contrast and Saturation (luxacris.levels): off by default, in the background; SDR video on
            # an SDR output in its own colours (the direct form), else the form that transforms
            form = 'direct' if trc == 'sdr' and GAMMA[kind] == 'bt.1886' else trc
            add(f'levels-{form}-{kind}', f'Brightness and colour · {KIND_NAMES[kind]}',
                sw.PluginClass('levels', (form,), bits=BITS[kind]), kind, 'levels', False)
            add(f'motion-{pw}x{ph}-{trc}-{kind}', f'Motion · {KIND_NAMES[kind]}',
                sw.PluginClass('motion', (pw, ph, trc), 1920, 1080, BITS[kind], (width, height)),
                kind, 'motion', context.motion and kind in SCREEN_KINDS)
            # Partial and Smooth below the display's rate run their own shader (Pictures per second)
            add(f'motion-{pw}x{ph}-{trc}-fewer-{kind}',
                f'Motion · {KIND_NAMES[kind]}, fewer pictures a second',
                sw.PluginClass('motion', (pw, ph, trc, True), 1920, 1080, BITS[kind], (width, height)),
                kind, 'motion', context.motion and kind in SCREEN_KINDS)
            # Its forms for frames faster than the refreshes (a faster video or speed): after the screen, in the
            # background (a 24p film at its own speed never runs them); each where it runs at the picture's size
            for form, name in ((motion.FULL, 'full'), (motion.LIGHTER, 'lighter'), (motion.OVER2, 'over2'),
                               (motion.OVER3, 'over3')):
                if motion.has_form(pw, ph, form):
                    add(f'motion-{pw}x{ph}-{trc}-{name}-{kind}',
                        f'Motion · {KIND_NAMES[kind]}, frames faster than the refreshes',
                        sw.PluginClass('motion', (pw, ph, trc, False, form), 1920, 1080, BITS[kind],
                                       (width, height)), kind, 'motion', False)
        for bits in (8, 10):
            add(f'dither-{bits}-{kind}', f'Dither · {KIND_NAMES[kind]}', sw.PluginClass('dither', (bits,), bits=BITS[kind]),
                kind, 'dither', False)
        # The default small window follows desktop DPI. Use exact device sizes for Vulkan.
        sizes = (32, 24, 20) if context.api == 'vulkan' else (16,)
        side = 16 if context.api == 'vulkan' else 8
        for size in sizes:
            suffix = '' if size == 2 * side else f'-{size}px'
            add(f'upscale-{kind}{suffix}', f'Upscale · {KIND_NAMES[kind]}',
                sw.PluginClass('upscale', (context.api,), side, side, BITS[kind], (size, size)),
                kind, 'upscale', context.rescale and kind in SCREEN_KINDS)
        trc = {'sdr8': 'bt.1886', 'hdr10': 'pq', 'hlg': 'hlg'}[kind]
        for window in DOWNSCALE_WINDOWS:
            add(f'downscale-{trc}-{window[0]}px-{kind}', f'Downscale · {KIND_NAMES[kind]}',
                sw.PluginClass('downscale', (trc,), 64, 64, BITS[kind], window), kind, 'downscale',
                context.rescale and kind in SCREEN_KINDS)
    # On screen first (in the order above: what a first play would wait or stutter for), then the rest
    return [item for item in out if item.screen] + [item for item in out if not item.screen]


def named(items, name):
    """`items` with their warm-up job's name (`name`: RcaWarmup.name, run on the player's shader
    worker: 0.3-0.5 s of shader text for a whole plan) in Item.name and in the key: a new build of
    a shader (an app update with new weights or a new generator) is a new key, prepared again,
    while the shaders that did not change keep theirs (Record.done). An item that cannot be named
    keeps its plain key."""
    out = []
    for item in items:
        try:
            stem = name(item.job[0])
        except (OSError, ValueError):
            stem = ''
        out.append(item._replace(key=f'{item.key}@{stem}', name=stem) if stem else item)
    return out


class Lock:
    """One preparation per shader cache: a second player window (--new-window) at the first
    launch neither shows the screen nor writes the record while the first one prepares. A byte
    range lock on a file in the cache folder, held until release() or the process ends (Windows
    frees it then, even after a crash)."""
    NAME = 'luxacris-prepared.lock'

    def __init__(self, folder):
        self.path = Path(folder) / self.NAME
        self.file = None

    def acquire(self):
        """True when this process holds the lock (now or already)."""
        if self.file is not None:
            return True
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            handle = open(self.path, 'a+b')
        except OSError:
            return True             # GPU activity is excluded independently of the checkpoint file
        try:
            if os.name == 'nt':
                import msvcrt
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            handle.close()
            return False
        self.file = handle
        return True

    def release(self):
        handle, self.file = self.file, None
        if handle is None:
            return
        try:
            if os.name == 'nt':
                import msvcrt
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
        except OSError:
            pass
        handle.close()


def _lease(path, *, shared=False):
    """A byte held by readers together or by one writer. Closing the handle releases it, also on exit."""
    path.parent.mkdir(parents=True, exist_ok=True)
    handle = path.open('a+b')
    try:
        if os.name == 'nt':
            import ctypes
            import msvcrt
            flags = (0 if shared else 2) | 1  # LOCKFILE_EXCLUSIVE_LOCK / FAIL_IMMEDIATELY
            overlapped = ctypes.create_string_buffer(32)     # zero offset, synchronous file handle
            if not ctypes.windll.kernel32.LockFileEx(ctypes.c_void_p(msvcrt.get_osfhandle(handle.fileno())),
                                                    flags, 0, 1, 0, ctypes.byref(overlapped)):
                raise ctypes.WinError()
        else:
            import fcntl
            mode = fcntl.LOCK_SH if shared else fcntl.LOCK_EX
            fcntl.flock(handle, mode | fcntl.LOCK_NB)
    except OSError as error:
        handle.close()
        if isinstance(error, BlockingIOError) or getattr(error, 'winerror', None) == 33:
            return None
        raise
    return handle


class Playback:
    """A viewer announces playback before waiting for a GPU worker to finish. New work yields to
    the announcement. The empty files carry no source, window identifier or playback history."""

    def __init__(self, folder):
        self.folder = Path(folder)
        self.intent = self.folder / 'luxacris-playing.lock'
        self.render = self.folder / 'luxacris-preparation-renderer.lock'
        self.playing = self.rendering = None
        self.error = ''

    def _open(self, path, **mode):
        self.error = ''
        try:
            return _lease(path, **mode)
        except OSError as error:
            self.error = f"{path.name} ({error.strerror})"
            return None

    def announce(self):
        if self.playing is None:
            self.playing = self._open(self.intent, shared=True)
            return self.playing is not None
        return False

    def renderer_busy(self):
        probe = self._open(self.render, shared=True)
        if probe is None:
            return not self.error       # only a held lock can delay the viewer
        probe.close()
        return False

    def idle(self):
        probe = self._open(self.intent)
        if probe is None:
            return False
        probe.close()
        return True

    def start_renderer(self):
        if self.rendering is not None:
            return self.idle()
        self.rendering = self._open(self.render)
        if self.rendering is not None and self.idle():
            return True
        self.end()
        return False

    def end(self):
        if self.rendering is not None:
            self.rendering.close()
            self.rendering = None

    def paused(self):
        if self.playing is not None:
            self.playing.close()
            self.playing = None


class Progress:
    """The screen's progress through its items: the share of their expected time done, and the
    step in plain words."""

    def __init__(self, items):
        self.items = list(items)
        self.total = sum(max(item.weight, 0.01) for item in self.items) or 1.0
        self.finished = []      # (item, ok, why)
        self.current = []       # the items running now (one per warm-up lane)

    def started(self, item):
        if item not in self.current:
            self.current.append(item)

    def ended(self, item, ok=True, why=''):
        if item in self.current:
            self.current.remove(item)
        self.finished.append((item, ok, why))

    @property
    def done(self):
        return len(self.finished)

    @property
    def fraction(self):
        done = sum(max(item.weight, 0.01) for item, _, _ in self.finished)
        return min(1.0, done / self.total)

    @property
    def failures(self):
        return [(item, why) for item, ok, why in self.finished if not ok]

    def step(self):
        """'Restore · 4K HDR10 (12 of 40)': the running step (the first of several), or ''."""
        if not self.current:
            return ''
        count = len(self.items)
        number = min(count, self.done + 1)
        return f'{self.current[0].step} ({number} of {count})'
