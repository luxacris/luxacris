# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 The Lux Acris authors
"""RCA: realtime GPU compression-artifact remover for mpv/libplacebo.

Two small cell-domain CNNs (luma, then chroma guided by the restored luma) remove
blocking, ringing and mosquito noise of block-transform codecs. Integration:

    fmt = video_format(video_params, layer)   # mpv properties; layer: pixel_formats.EL_* or None
    if fmt.supported:
        path = shader_file(fmt, 'detail', cache_dir)           # or 'compressed'
        # put path in glsl-shaders before the debander (restore first, then deband)

The shader is generated for the exact plane sizes and bit depth (pure Python) and
cached by content hash. What ships: docs/plugins/restore.md.

On Vulkan the player asks for the matrix-core variant (shader_file(..., mma=True):
the same nets on the GPU's cooperative-matrix units); where it
cannot run, the plain shader runs and the player says why.
"""
from dataclasses import dataclass
import hashlib
from pathlib import Path

from ..pixel_formats import FIRST_FRAME, EL_AFTER, after_layer_siting, decoded, layer_reason, layout as _layout
from ..shader_write import write_once
from . import shader as _shader
from .shader import PRESETS, feature_buffer, generate

__all__ = ['PRESETS', 'VideoFormat', 'compile_class', 'generate', 'shader_file', 'video_format']

HDR_TRANSFERS = {'pq', 'hlg'}
# A common frame size per feature-buffer bucket (shader.BUCKETS).
CLASS_SIZES = ((1920, 1080), (3840, 2160))
# The digest of each shader's text by its inputs (generator and weights files too), once generated in
# this process: a later call finds the file without generating the text again (about 20 ms of Python,
# which the player and the warm-up spent on the GUI thread for every look; measured).
# A file that is gone is generated and named afresh; new weights are another key.
_DIGESTS = {}
# The names kept across launches (get(directory, inputs), put(directory, inputs, digest)), which the
# player hands in (luxacris.shader_names): a later launch finds a shader generated before without its
# text. None: each process generates a text once to name it.
KEPT = None


def _weights():
    """The weights files as they are now (path, modification time, size): one stat each."""
    files = [_shader.WEIGHTS / f'{name}.json' for name in (_shader.LUMA_NET, _shader.CHROMA_NET)]
    return tuple((str(f), st.st_mtime_ns, st.st_size) for f, st in ((f, f.stat()) for f in files))


@dataclass(frozen=True)
class VideoFormat:
    width: int = 0
    height: int = 0
    bits: int = 0
    sub: tuple = (2, 2)
    hdr: bool = False
    reason: str = ''    # why the remover is bypassed; empty when supported
    mma: bool = False   # compile classes only: the matrix-core variant (compile_class)
    after: str = ''     # the siting of its form after a Dolby Vision full enhancement layer, or ''

    @property
    def supported(self):
        return not self.reason

    def describe(self):
        if not self.supported:
            return self.reason
        chroma = {(2, 2): '4:2:0', (2, 1): '4:2:2 (luma only)'}[self.sub]
        after = f' · {EL_AFTER}' if self.after else ''
        return f'{self.width}×{self.height} {self.bits}-bit {chroma} {"HDR" if self.hdr else "SDR"}{after}'


def video_format(params, layer=None, after_layer=False):
    """VideoFormat from mpv's video-params (a dict) and the Dolby Vision enhancement layer as the
    player renders it (`layer`: one of pixel_formats' EL_ states, None without one). Off where mpv
    adds a full enhancement layer after the LUMA/CHROMA hooks (FEL: filtering the base layer alone
    moves it away from the picture the layer was coded against) and for a profile 7 layer that was
    not identified; with a minimal layer (MEL), the layer off or the RPU off nothing is added after
    the hooks, so it runs as on profile 8 (docs/plugins/restore.md). With FEL and `after_layer` (the
    player's mpv has the stage after the layer and runs it) it runs there instead (VideoFormat.after)."""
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
        return VideoFormat(w, h, reason=f'pixel format {fmt or "unknown"} is not supported by Restore')
    bits, sub = layout
    if after and tuple(sub) != (2, 2):
        return VideoFormat(w, h, reason=why)
    hdr = str(params.get('gamma') or '').lower() in HDR_TRANSFERS
    return VideoFormat(w, h, bits, sub, hdr, after=after)


def shader_file(fmt, preset, directory, luma_unless='', mma=None):
    """Write (once) and return the shader for this format and preset. The file name
    carries a content hash, so generator or weight changes never reuse a stale file (within a
    process the text's digest is kept per inputs, generator and weights files' path, time and size).
    luma_unless: RPN condition under which the luma net steps aside (Double Stream's
    run condition, luxacris.doubler.runs_when()); its file name ends in '-xdbl'.
    mma: the matrix-core variant (Vulkan only; name ends in '-mma-'); None: fmt.mma."""
    if not fmt.supported:
        raise ValueError(fmt.reason)
    mma = fmt.mma if mma is None else bool(mma)
    directory = Path(directory)
    dyn = 'hdr' if fmt.hdr else 'sdr'

    def named(digest):
        return directory / (f'rca-{fmt.width}x{fmt.height}-{fmt.bits}bit-{fmt.sub[0]}{fmt.sub[1]}-{dyn}-{preset}-'
                            f'{"xdbl-" if luma_unless else ""}{"mma-" if mma else ""}{digest}.glsl')
    key = (generate, _weights(), fmt, preset, luma_unless, mma)
    known = _DIGESTS.get(key)
    kept = KEPT
    if known is None and kept is not None:
        known = kept.get(directory, (fmt, preset, luma_unless, mma))
        if known is not None and named(known).is_file():
            _DIGESTS[key] = known
            return named(known)     # generated by an earlier launch of this build: no text needed
    if known is not None and named(known).is_file():
        return named(known)     # generated before in this process, and still there: no new text needed
    text = generate(fmt.width, fmt.height, fmt.bits, sub=fmt.sub, preset=preset, hdr=fmt.hdr, luma_unless=luma_unless,
                    mma=mma)
    digest = _DIGESTS[key] = hashlib.sha256(text.encode()).hexdigest()[:12]
    if kept is not None:
        kept.put(directory, (fmt, preset, luma_unless, mma), digest)
    path = named(digest)
    if not path.is_file():
        directory.mkdir(parents=True, exist_ok=True)
        write_once(path, text)      # writers may run in parallel
    return path


def compile_class(fmt, mma=False):
    """The format whose shader compiles to the same GPU programs as fmt's, or None
    for an unsupported format; mma: the matrix-core variant's class. The pass text depends only on the bit depth, the
    chroma layout (the chroma net runs for 4:2:0) and the feature-buffer bucket:
    sizes are read at run time, and the preset and HDR only set the strength
    parameter's default. Compiling the class once (mpv's shader cache keeps it)
    serves every video in it with the same upload format and colours on the same
    display (luxacris/shader_warmup.py)."""
    if not fmt.supported:
        return None
    luma_only = tuple(fmt.sub) != (2, 2)
    need = feature_buffer(fmt.width, fmt.height, luma_only)
    w, h = next((s for s in CLASS_SIZES if feature_buffer(*s, luma_only) == need), (fmt.width, fmt.height))
    return VideoFormat(w, h, fmt.bits, tuple(fmt.sub), mma=bool(mma))
