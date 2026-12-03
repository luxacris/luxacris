# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 The Lux Acris authors
"""Double, the luma doublers for mpv/libplacebo: learned 2x luma upscaling on the source grid.

Three models (docs/plugins/double.md):
  clean     model A (Double Movie): films, remuxes, high-bitrate web video (fidelity first)
  streamed  model B (Double Stream): codec-damaged sources; restores and doubles in one network,
            conditioned on the codec-error strength sigma (RCA's presets)
  max       model A60 (Double Max): the largest clean model, the highest fidelity at 4K60; it runs
            only on matrix cores (the player keeps it off elsewhere, with the reason)

Integration for a player that controls mpv:

    fmt = video_format(video_params, layer)     # layer: pixel_formats.EL_* or None
    if fmt.supported and doubles((fmt.width, fmt.height), video_rect):
        path = shader_file(fmt, 'clean', cache_dir, api='vulkan')   # or ('streamed', sigma); the GPU API
        # in glsl-shaders after restoration and debanding, before MAIN-stage effects

The doubler hooks LUMA and writes the doubled luma plane, only above ACTIVATE (1.6x on both
axes, the player's scaling policy). Upscale (luxacris.upscale, MAIN) then enlarges the rest of the way
above 2x, and Downscale (luxacris.downscale) shrinks it to the window below 2x; at or below
ACTIVATE Upscale does all of the enlarging. The shader is
generated per source size and bit depth (pure Python, 25-50 ms) and cached under a digest
of its inputs (generator code, weights, format, model, options, the layout for the GPU API:
layout()): shader_path() names the
file without generating it, so a player can find a cached shader at once and write a
missing one off its GUI thread.
"""
from dataclasses import dataclass
import functools
import hashlib
import importlib.util
import json
import marshal
import threading
from pathlib import Path

from ..gpu_context import context_api, vulkan_context
from ..pixel_formats import FIRST_FRAME, decoded, layer_reason, layout as _layout
from ..shader_write import made_for, with_header, write_once
from .shader import ACTIVATE, BUCKETS, WEIGHTS, generate_net, load_weights, runs_when

__all__ = ['ACTIVATE', 'MODELS', 'Choice', 'VideoFormat', 'WarmClass', 'choose', 'compile_class', 'doubles',
           'generate', 'runs_when', 'shader_file', 'shader_path', 'shipped', 'video_format']

MODELS = {'clean': 'a', 'streamed': 'b', 'max': 'a60'}     # model -> weights file in weights/
MATRIX_ONLY = {'max'}     # models that run only on matrix cores (too slow without them)
_WRITING = threading.Lock()     # shader_file: one generation at a time per process
NAMES = {'clean': 'Double Movie', 'streamed': 'Double Stream', 'max': 'Double Max'}     # the shader header's name
HDR_TRANSFERS = {'pq', 'hlg'}
# The plain variant's gated layers by GPU API (glsl.GATE_LAST_IN: input channels of the last part, the
# one that computes every output and the gate; None: equal parts). Each is the faster one on that API
# (docs/plugins/double.md, "Gate layout"); the output is the same up to fp32 summation order. The
# matrix-core variant's text does not depend on it.
GATE_LAST_IN = {'d3d11': None, 'vulkan': 8}
# Streaming model strength per RCA preset (codec-error RMS in 8-bit codes; PQ/HLG codes
# carry less codec error per code, as for RCA: luxacris/rca/shader.PRESETS).
SIGMA = {'detail': {'sdr': 1.0, 'hdr': 0.4}, 'compressed': {'sdr': 3.0, 'hdr': 1.5}}


def matrix_cores(gpu_context):
    """mpv's current-gpu-context is a Vulkan one ('winvk', 'waylandvk', ...), the only API
    with cooperative matrices (luxacris.gpu_context.vulkan_context). Whether the matrix-core
    variant runs is luxacris.matrix_cores.decide(): Vulkan and a GPU of its allow-list."""
    return vulkan_context(gpu_context)


def shipped(model):
    """The model's weights are part of this build (a model that failed its gate is not)."""
    return (WEIGHTS / f'{MODELS[model]}.json').is_file()


@dataclass(frozen=True)
class VideoFormat:
    width: int = 0
    height: int = 0
    bits: int = 0
    hdr: bool = False
    reason: str = ''     # why the doubler cannot run; empty when supported

    @property
    def supported(self):
        return not self.reason

    def describe(self):
        if not self.supported:
            return self.reason
        return f'{self.width}×{self.height} {self.bits}-bit {"HDR" if self.hdr else "SDR"}'


def video_format(params, layer=None):
    """VideoFormat from mpv's video-params (a dict) and the Dolby Vision enhancement layer as the
    player renders it (`layer`: one of pixel_formats' EL_ states, None without one). Off where mpv
    adds a full enhancement layer (FEL: composed at the source size after the LUMA hooks) and for a
    profile 7 layer that was not identified; it runs with a minimal layer (MEL), the layer off or
    the RPU off, where nothing is added after the hooks (docs/plugins/double.md)."""
    params = params or {}
    w, h = int(params.get('w') or 0), int(params.get('h') or 0)
    if not w or not h:
        return VideoFormat(reason='no video')
    if layer_reason(layer):
        return VideoFormat(w, h, reason=layer_reason(layer))
    fmt = decoded(params)
    if fmt is None:
        return VideoFormat(w, h, reason=FIRST_FRAME)
    layout = _layout(fmt)
    if layout is None:
        # the 4:2:0 and 4:2:2 layouts only (pixel_formats.layout); 4:4:4 and RGB are not supported
        return VideoFormat(w, h, reason=f'pixel format {fmt or "unknown"} not supported')
    bits, _ = layout
    return VideoFormat(w, h, bits, str(params.get('gamma') or '').lower() in HDR_TRANSFERS)


def doubles(source, picture):
    """True when the picture (w, h) enlarges the source (w, h; after a crop, as shown) by more than
    ACTIVATE on both axes, the condition every pass of the shader also checks (//!WHEN, runs_when). Both
    in one orientation: with a 90 or 270 degree rotation, the source turned as the picture is shown
    (picture_status.ScaleState turns both alike)."""
    if not source or not picture:
        return False
    return picture[0] > source[0] * ACTIVATE and picture[1] > source[1] * ACTIVATE


@dataclass(frozen=True)
class Choice:
    model: str | None     # 'clean', 'streamed', 'max' or None
    sigma: float | None   # streaming strength
    reason: str


def choose(mode, fmt, rca_choice=None):
    """Model for a video. mode: 'auto' or 'clean' (Double, the policy's default: always the clean
    model, Double Movie), 'streamed' (Double Stream, opt-in) or 'max' (Double Max: the max model,
    which the caller runs only on matrix cores). Auto never takes the streaming model (opt-in
    only: it trails Double Movie on clean sources); artifact removal, when it
    runs, restores the source before Double Movie.
    The streaming model runs at the strength of the Restore preset that applies to the video
    (rca_choice: luxacris.rca.auto.Choice, Auto's pick or a hand-picked preset), else at the detail
    strength (rca_choice None: Restore off; or Restore's Auto found nothing to restore). An
    undecided Auto (preset None, no reason) leaves the model undecided: it waits, never guessing a
    strength it would change later."""
    dyn = 'hdr' if fmt.hdr else 'sdr'
    if mode == 'max':
        return Choice('max', None, '')
    if mode != 'streamed':
        return Choice('clean', None, '')
    if rca_choice is not None and rca_choice.preset is None and not rca_choice.reason:
        return Choice(None, None, '')
    preset = rca_choice.preset if rca_choice is not None and rca_choice.preset else 'detail'
    return Choice('streamed', SIGMA[preset][dyn], rca_choice.reason if rca_choice is not None else '')


def layout(api, mma=False):
    """Which API's layout the plain variant uses (GATE_LAST_IN): 'vulkan' on Vulkan, else '' (Direct3D
    11's, also for another or a not yet known API). '' for the matrix-core variant, whose text is the
    same either way. api: 'vulkan', 'd3d11', or mpv's current-gpu-context ('winvk')."""
    api = context_api(api) or str(api or '').strip().lower()
    return 'vulkan' if api == 'vulkan' and not mma else ''


def generate(fmt, model, sigma=None, mma=False, activate=ACTIVATE, api=''):
    """mma: hidden layers on the GPU's matrix cores (GL_KHR_cooperative_matrix; gpu-api=vulkan
    on a device with VK_KHR_cooperative_matrix). The output is the same up to fp16 rounding.
    activate: the enlargement from which the passes run (0: always, the warm-up's tiny window).
    api: the GPU API it runs on (layout())."""
    d = load_weights(MODELS[model])
    on = layout(api, mma)
    variant = ' (matrix cores)' if mma else ' (Vulkan)' if on else ''
    title = (f'// Lux Acris {NAMES[model]} for {fmt.width}x{fmt.height} {fmt.bits}-bit '
             f'{"HDR" if fmt.hdr else "SDR"}{variant}; generated by luxacris.doubler, see docs/plugins/double.md.')
    text = generate_net(d, fmt.width, fmt.height, fmt.bits, sigma=sigma, title=title, mma=mma, activate=activate,
                        gate_last_in=GATE_LAST_IN[on or 'd3d11'])
    return with_header(text, 'Double', made_for([(fmt.width, fmt.height)], fmt.bits, None, 'hdr' if fmt.hdr else 'sdr'),
                       [('model', model, tuple(MODELS))])


@functools.lru_cache(maxsize=None)
def _code_digest():
    """Digest of the generator's code: its sources, or in a frozen build (no .py files)
    their compiled code objects."""
    h = hashlib.sha256()
    # every module the generator imports text from (rca.shader/rca.glsl: F16, code_scale and the GLSL helpers;
    # shader_write: the interface header)
    for name in ('luxacris.doubler', 'luxacris.doubler.shader', 'luxacris.doubler.glsl', 'luxacris.hook_gate',
                 'luxacris.rca.shader', 'luxacris.rca.glsl', 'luxacris.shader_write'):
        spec = importlib.util.find_spec(name)
        try:
            h.update(Path(spec.origin).read_bytes())
        except (OSError, TypeError):
            h.update(marshal.dumps(spec.loader.get_code(name)))
    return h.hexdigest()


_WEIGHT_DIGESTS = {}


def _weights_digest(model):
    path = WEIGHTS / f'{MODELS[model]}.json'
    st = path.stat()
    key = (str(path), st.st_mtime_ns, st.st_size)
    if key not in _WEIGHT_DIGESTS:
        _WEIGHT_DIGESTS[key] = hashlib.sha256(path.read_bytes()).hexdigest()
    return _WEIGHT_DIGESTS[key]


def shader_path(fmt, model, directory, sigma=None, mma=False, activate=ACTIVATE, api=''):
    """Where shader_file() keeps this shader, without generating it (well under 1 ms once the
    weights' digest is known). The digest covers everything the text depends on, so generator
    or weight changes never reuse a stale file. The Vulkan layout's file (layout()) says '-vk'."""
    if not fmt.supported:
        raise ValueError(fmt.reason)
    on = layout(api, mma)
    key = json.dumps([_code_digest(), _weights_digest(model), fmt.width, fmt.height, fmt.bits, fmt.hdr,
                      model, sigma, bool(mma), activate, on])
    digest = hashlib.sha256(key.encode()).hexdigest()[:12]
    warm = '' if activate == ACTIVATE else '-warm' if activate == 0 else f'-from{activate:g}'
    variant = '-mma' if mma else '-vk' if on else ''
    return Path(directory) / f'double-{model}-{fmt.width}x{fmt.height}-{fmt.bits}bit{variant}{warm}-{digest}.glsl'


def shader_file(fmt, model, directory, sigma=None, mma=False, activate=ACTIVATE, api=''):
    """Write (once) and return the shader. activate=0 is the warm-up's variant: the same
    GPU programs (//!WHEN is evaluated by libplacebo, not compiled), running in any window.
    api: the GPU API it runs on (layout()).
    Safe to call from several threads or processes at once: each writes its own temporary
    file and the last rename wins with identical text."""
    path = shader_path(fmt, model, directory, sigma, mma, activate, api)
    if path.is_file():
        return path
    with _WRITING:              # one generation at a time in this process (they take 25-50 ms)
        if path.is_file():
            return path
        text = generate(fmt, model, sigma, mma, activate, api)
        path.parent.mkdir(parents=True, exist_ok=True)
        write_once(path, text)
    return path


@dataclass(frozen=True)
class WarmClass:
    """What a doubler's GPU programs depend on (compile_class): model, matrix-core variant,
    bit depth, feature-buffer bucket and the plain variant's layout. width x height is a source
    size of the bucket."""
    model: str
    width: int
    height: int
    bits: int
    mma: bool = False
    sub: tuple = (2, 2)       # chroma layout of the warm-up clip (mpv converts it to the video's)
    api: str = ''             # layout(): 'vulkan' for the plain variant's Vulkan layout, else ''

    @property
    def format(self):
        return VideoFormat(self.width, self.height, self.bits)


def compile_class(fmt, model='clean', mma=False, api=''):
    """The WarmClass whose shader compiles to the same GPU programs as fmt's with this model
    on this GPU API (the pass text depends only on the weights, the bit depth, the feature-buffer
    bucket and layout(); sizes are read at run time, sigma is a run-time parameter), or None."""
    if not fmt.supported or model is None:
        return None
    n = fmt.width * fmt.height
    w, h = next(((w, h) for w, h in BUCKETS if n <= w * h), (fmt.width, fmt.height))
    return WarmClass(model, w, h, fmt.bits, bool(mma), api=layout(api, mma))
