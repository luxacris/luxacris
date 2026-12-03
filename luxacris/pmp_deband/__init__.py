# SPDX-License-Identifier: GPL-3.0-only
# Copyright 2026 The Lux Acris authors
"""Lux Acris Deband: the debanding shader for mpv/libplacebo.

Integration for a player that controls mpv:

    fmt = video_format(video_params)                         # mpv property
    choice = choose(fmt, source(track_list, file_size, duration, container_fps))
    if choice.preset:                                          # or a preset the user picked
        path = shader_file(fmt, choice.preset, cache_dir)
        # prepend path to glsl-shaders and set deband=no (never both debanders)
    # choice.preset None: debanding off (show choice.reason); never substitute another debander

The shader is generated for the video's size and bit depth (about 20 ms, pure
Python) and cached by content hash. Its passes read the picture size at run time, so
every size of a compile class (`compile_class`) runs the same GPU programs. Players
that cannot generate per video can ship multi-size bundles from
`python -m luxacris.pmp_deband --release DIR`.
What ships: docs/plugins/deband.md.
"""
from dataclasses import dataclass
import hashlib
from pathlib import Path

from .auto import Choice, Source, choose, source
from .shader import BUNDLE_SIZES, PASS_PREFIX, PRESETS, bundle, class_size, generate
from ..pixel_formats import (EL_AFTER, FIRST_FRAME, HW_FORMATS, LAYOUTS, PLANAR, after_layer_siting,  # noqa: F401
                             decoded, layer_reason, layout as _layout)   # (FIRST_FRAME, HW_FORMATS, LAYOUTS, PLANAR re-exported)
from ..shader_write import write_once

__all__ = ['BUNDLE_SIZES', 'PASS_PREFIX', 'PRESETS', 'Choice', 'Source', 'VideoFormat', 'bundle', 'choose',
           'compile_class', 'generate', 'shader_file', 'shader_path', 'source', 'video_format']

# The pixel formats it runs on: luxacris/pixel_formats.py (shared with the other plane-hook plugins)


@dataclass(frozen=True)
class VideoFormat:
    width: int = 0
    height: int = 0
    bits: int = 0
    sub: tuple = (2, 2)
    reason: str = ''    # why the debander is bypassed; empty when supported
    after: str = ''     # the siting of its form after a Dolby Vision full enhancement layer, or ''

    @property
    def supported(self):
        return not self.reason

    def describe(self):
        if not self.supported:
            return self.reason
        chroma = {(2, 2): '4:2:0', (2, 1): '4:2:2'}[self.sub]
        after = f' · {EL_AFTER}' if self.after else ''
        return f'{self.width}×{self.height} {self.bits}-bit {chroma}{after}'


def video_format(params, layer=None, after_layer=False):
    """VideoFormat from mpv's video-params (a dict) and the Dolby Vision enhancement layer as the
    player renders it (`layer`: one of pixel_formats' EL_ states, None without one). It debands
    the base layer's planes, before the RPU's reshaping: off where mpv adds a full enhancement
    layer after it (FEL) and for a profile 7 layer that was not identified; it runs with a minimal
    layer (MEL), the layer off or the RPU off, and on profiles 5 and 8
    (docs/plugins/deband.md). With FEL and `after_layer` (the player's mpv has the stage after the layer
    and runs it) it runs there instead (VideoFormat.after). Whether Auto debands a profile 7 video at all is
    choose()'s call."""
    params = params or {}
    w, h = int(params.get('w') or 0), int(params.get('h') or 0)
    if not w or not h:
        return VideoFormat(reason='no video')
    why = layer_reason(layer)
    after = after_layer_siting(params, layer, after_layer)
    if why and not after:
        return VideoFormat(w, h, reason=why)
    fmt = decoded(params)
    if fmt is None:
        return VideoFormat(w, h, reason=FIRST_FRAME)
    layout = _layout(fmt)
    if layout is None:
        return VideoFormat(w, h, reason=f'pixel format {fmt or "unknown"} is not supported by Deband')
    bits, sub = layout
    if after and tuple(sub) != (2, 2):
        return VideoFormat(w, h, reason=why)
    return VideoFormat(w, h, bits, sub, after=after)


def compile_class(fmt):
    """The format whose shader compiles to the same GPU programs as fmt's, or None for an unsupported
    format. The pass text follows the bit depth, the chroma layout, the preset and the size of the working
    buffers; the picture size is a pair of parameters read at run time (pmp_w, pmp_h: uniforms, each file's
    own size), and every size up to 4096x2304 has buffers of one size (shader.BUCKETS), so 1920x1080 stands
    for them all; a larger video is its own class. Compiling the class once (mpv's shader cache keeps it)
    serves every video in it with the same preset, upload format and colours on the same display
    (luxacris/shader_warmup.py)."""
    if not fmt.supported:
        return None
    w, h = class_size(fmt.width, fmt.height, tuple(fmt.sub))
    return VideoFormat(w, h, fmt.bits, tuple(fmt.sub))


# The digest of each shader's text by its inputs (and generator), once generated in this process: a
# later name needs no new text (about 20 ms of Python, which the player and the warm-up spent on the
# GUI thread for every look; measured).
_DIGESTS = {}
# The names kept across launches (get(directory, inputs), put(directory, inputs, digest)), which the
# player hands in (luxacris.shader_names). None: each process generates a text once to name it.
KEPT = None


def _file_name(fmt, preset, digest):
    return f'pmp-{fmt.width}x{fmt.height}-{fmt.bits}bit-{fmt.sub[0]}{fmt.sub[1]}-{preset}-{digest}.glsl'


def _named(fmt, preset, directory):
    if not fmt.supported:
        raise ValueError(fmt.reason)
    text = generate(fmt.width, fmt.height, fmt.bits, sub=fmt.sub, preset=preset)
    digest = _DIGESTS[(generate, fmt, preset)] = hashlib.sha256(text.encode()).hexdigest()[:12]
    if KEPT is not None:
        KEPT.put(directory, (fmt, preset), digest)
    return Path(directory) / _file_name(fmt, preset, digest), text


def _kept(fmt, preset, directory):
    """The digest an earlier launch of this build gave this format and preset (KEPT), or None."""
    kept = KEPT
    known = kept.get(directory, (fmt, preset)) if kept is not None else None
    if known is not None:
        _DIGESTS[(generate, fmt, preset)] = known
    return known


def shader_path(fmt, preset, directory):
    """The file shader_file writes for this format and preset, without writing it (the name
    carries the text's hash: the text is generated once per process, about 20 ms of Python)."""
    if not fmt.supported:
        raise ValueError(fmt.reason)
    known = _DIGESTS.get((generate, fmt, preset)) or _kept(fmt, preset, directory)
    if known is not None:
        return Path(directory) / _file_name(fmt, preset, known)
    return _named(fmt, preset, directory)[0]


def shader_file(fmt, preset, directory):
    """Write (once) and return the shader for this format and preset. The file name
    carries a content hash, so generator changes never reuse a stale file."""
    if not fmt.supported:
        raise ValueError(fmt.reason)
    known = _DIGESTS.get((generate, fmt, preset)) or _kept(fmt, preset, directory)
    if known is not None and (Path(directory) / _file_name(fmt, preset, known)).is_file():
        return Path(directory) / _file_name(fmt, preset, known)
    path, text = _named(fmt, preset, directory)
    if not path.is_file():
        path.parent.mkdir(parents=True, exist_ok=True)
        write_once(path, text)
    return path
