# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Which picture stages actually run for this video (design section 10, package UX-B).

Pure: mpv property values and the player's own decisions in, menu values and
info-overlay text out. No Qt, no mpv process.

Verified in the bundled mpv 0.41 (gpu-next; Vulkan, the default, and d3d11)
with an off-screen --wid window (tests/test_picture_status_mpv.py pins each
point; libplacebo names the passes the same on both APIs, except that Direct3D
11 lists a "map frame (hwdec)" pass for its hardware frames):
- ``osd-dimensions`` is the video window in physical pixels (Qt's device pixel
  ratio already applied); the rendered video rectangle is w - ml - mr by
  h - mt - mb. Zoom and panscan push the margins below zero, so the
  difference stays the rendered size when the picture overflows the window.
- ``video-out-params`` crop-w/crop-h is the source rectangle after video-crop
  (video-params keeps the coded size); without a crop it equals w/h.
- libplacebo scales by that rendered rectangle against the source rectangle,
  per axis. At exactly 1:1 its pass list (``vo-passes``) has no scaling pass
  at all, whatever scale/dscale say; bilinear (Upscaling off, Compare) is
  plain texture sampling without a pass of its own. Once either axis shrinks,
  libplacebo uses mpv's dscale (Mitchell) for both axes: a 4:3 override that
  narrows the picture while it grows taller gets an "ortho (vert) upscaling
  (mitchell)" and an "ortho (horiz) downscaling (mitchell)" pass, not scale.
- Downscale runs only while both axes shrink, down to 1/7: not at 1:1 nor
  while upscaling; with a crop it follows the cropped rectangle, as
  libplacebo's own scalers do.
- Sharpening (luxacris.sharpen) hooks OUTPUT without a condition: it runs at
  output size, after every scaler, at 1:1, while upscaling and while
  downscaling.
- 4:2:0/4:2:2 chroma is upsampled to luma size with cscale (the "merging
  planes" / "... color decoding" passes) before any scaling, at 1:1 too.
- Double (luxacris.doubler) runs only while both axes grow by more than its
  ACTIVATE. The doubled picture then reaches the window through Upscale or
  scale (Lanczos) when it is still smaller, dscale (Mitchell) or Downscale when
  it is larger, nothing at exactly 2x. At or below ACTIVATE, Upscale enlarges
  the source picture itself (the scaling policy, docs/plugins/double.md).
"""
import re
from typing import NamedTuple

from . import dither
from .doubler import ACTIVATE as DOUBLER_ACTIVATE
from .downscale import R_MIN

__all__ = ['DOUBLER_NAMES', 'INDENT', 'Reason', 'Scaling', 'Stage', 'SCALER_NAMES', 'SHARPEN_HDR', 'WIDTH', 'chroma_line', 'chroma_value', 'doubled', 'downscaling', 'enlarger', 'fit', 'keeps_up', 'render_cost',
           'depth_label', 'input_line', 'rescale', 'shrinker',
           'output_line', 'pixel_layout', 'refresh_text', 'scaling', 'scaling_light', 'shader_hooks', 'sharpening', 'sigmoid_in_passes', 'sigmoid_rule', 'sigmoid_upscaling', 'source_peak', 'source_rect',
           'swapchain_label', 'gamut_exceeds', 'gamut_line', 'switch_value', 'tone_line', 'tone_metadata', 'upscale_runs',
           'upscaling', 'video_rect']

# mpv scaler names as the menus and the overlay say them (config.SCALERS keys plus mpv's plain ones).
SCALER_NAMES = {'ewa_lanczossharp': 'Lanczos', 'spline36': 'Spline36', 'bilinear': 'bilinear',
                'mitchell': 'Mitchell', 'double-movie': 'Double', 'double-stream': 'Double Stream', 'double-max': 'Double Max', 'upscale': 'Upscale',
                'chroma': 'Chroma'}
# The doubler's models (doubler.MODELS) as the menus and the overlay name the one that runs.
DOUBLER_NAMES = {'clean': 'Double Movie', 'streamed': 'Double Stream', 'max': 'Double Max'}
DOUBLER_THEN = 'ewa_lanczossharp'   # config.RESCALE_SCALER: mpv's scale with Rescale on, where Upscale cannot


class Reason(str):
    """Why a choice, a switch or a step cannot be taken now, or a step that is on does not run (design 10 R6, R2),
    raised with both its forms: the whole reason (the string itself: the row's tip, the status line, the Playback
    log, a refusal) and `short`, said beside it on its own row (the whole where it is short already)."""

    def __new__(cls, whole, short=None):
        reason = super().__new__(cls, whole)
        reason.short = whole if short is None else short
        return reason

    def __getnewargs__(self):
        return str(self), self.short

    def row(self):
        """The one form of a greyed row: both desktop players' menus and the browser's render it."""
        return {'enabled': False, 'value': self.short, 'tip': str(self)}


def switch_value(checked, value):
    """A switch row's value (design 10 R2): what its step does, never the switch's own word alone again."""
    return '' if str(value).strip().lower() == ('on' if checked else 'off') else value


def _int(value):
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def video_rect(osd):
    """(w, h) of the rendered video in physical pixels from osd-dimensions, or None."""
    if not isinstance(osd, dict):
        return None
    w, h = _int(osd.get('w')), _int(osd.get('h'))
    margins = [_int(osd.get(key)) or 0 for key in ('ml', 'mr', 'mt', 'mb')]
    if not w or not h:
        return None
    size = (w - margins[0] - margins[1], h - margins[2] - margins[3])
    return size if size[0] > 0 and size[1] > 0 else None


def source_rect(video_params, crop=None):
    """(w, h) of the source pixels shown: video-out-params crop-w/crop-h when
    known (`crop`), else video-params w/h; swapped for a 90/270° rotation."""
    params = video_params if isinstance(video_params, dict) else {}
    w, h = _int(params.get('w')), _int(params.get('h'))
    if crop and _int(crop[0]) and _int(crop[1]):
        w, h = crop
    if not w or not h:
        return None
    return (h, w) if _int(params.get('rotate')) in (90, 270) else (w, h)


class Scaling(NamedTuple):
    source: tuple   # source rectangle (coded pixels after crop)
    shown: tuple    # rendered rectangle (physical pixels)
    plane: tuple | None = None  # the whole decoded picture (video-params w/h, before crop); None: source

    @property
    def up(self):
        """Enlarged without shrinking either axis: libplacebo's scale (the upscaler) runs."""
        return not self.down and (self.shown[0] > self.source[0] or self.shown[1] > self.source[1])

    @property
    def down(self):
        """Either axis shrinks: dscale runs, on both axes (a mixed case included)."""
        return self.shown[0] < self.source[0] or self.shown[1] < self.source[1]

    @property
    def none(self):
        return self.shown == self.source

    @property
    def stretched(self):
        """Shrunk on one axis only (the other kept or enlarged): no Downscale."""
        return self.down and not all(s < o for s, o in zip(self.shown, self.source))

    @property
    def mixed(self):
        """One axis shrinks while the other grows: dscale enlarges that one too."""
        return self.down and any(s > o for s, o in zip(self.shown, self.source))

    @property
    def downscale_range(self):
        """Where Downscale runs: both axes shrink, neither below 1/7."""
        return all(R_MIN < shown / source < 1 for shown, source in zip(self.shown, self.source))

    @property
    def grows(self):
        """Both axes grow: the rendered rectangle against the source rectangle (after crop, swapped
        for a 90/270° rotation), as downscale_range compares them."""
        return all(shown > size for shown, size in zip(self.shown, self.source))

    @property
    def upscales(self):
        """Where Upscale runs: enlarged at all, no axis shrinking and at least one growing (an axis
        kept 1:1 stays as it is), by the rendered rectangle against the source rectangle (after crop,
        swapped for a 90/270° rotation), as for Double."""
        return self.up

    @property
    def doubles(self):
        """Inside Double's //!WHEN: both axes grow by more than its ACTIVATE."""
        return self.doubles_by(DOUBLER_ACTIVATE)

    def doubles_by(self, activate):
        """doubles with the doubler's gate at `activate` (Rescale's policy, config.RescalePolicy). The
        gate compares the rendered rectangle (OUTPUT) with the source rectangle after a crop
        (NATIVE_CROPPED, doubler.runs_when), not with the whole decoded plane: a 2.39:1 crop of 1080p
        (1920x804) shown at 3840x1608 is doubled. A 90/270° rotation swaps both rectangles alike."""
        return all(shown > size * activate for shown, size in zip(self.shown, self.source))

    def text(self):
        if self.none:
            return f'{self.source[0]}×{self.source[1]} shown 1:1'
        return f'{self.source[0]}×{self.source[1]} → {self.shown[0]}×{self.shown[1]}'


class RenderCost(NamedTuple):
    """What the GPU spends per rendered frame (vo-passes 'fresh' averages): the doubler's
    passes (None when none of them rendered: it did not run, never 0 ms) and all passes, in ms."""
    doubler: float | None
    frame: float


def render_cost(vo_passes, prefix='DBL '):
    """RenderCost from mpv's vo-passes, or None without timings. A timer that has not
    answered yet reads as about 2^56 ns (seen on Direct3D 11): such a sample is no
    measurement, so the whole reply counts as none. Without a pass named `prefix` the
    doubler's time is None (not run), not 0."""
    fresh = vo_passes.get('fresh') if isinstance(vo_passes, dict) else None
    if not isinstance(fresh, list):
        return None
    passes = [p for p in fresh if isinstance(p, dict) and isinstance(p.get('avg'), (int, float))]
    if not passes or any(not 0 <= p['avg'] < 1e9 for p in passes):
        return None
    total = sum(p['avg'] for p in passes) / 1e6
    doubler = [p['avg'] for p in passes if str(p.get('desc', '')).startswith(prefix)]
    return RenderCost(sum(doubler) / 1e6 if doubler else None, total)


def keeps_up(cost, fps, budget=None, ahead=None):
    """(True/False/None, text) for a doubler cost against the time allowed for the whole frame:
    False when this frame exceeds its limit, None
    while unknown. What the player does then is Fit to this GPU's question (quality_tiers.decide).
    `budget`: what a new frame may take while Motion runs (quality_tiers.motion_budget), at `fps` new
    frames a second, or the limit under display sync without Motion (`ahead`: whether rendering ahead
    sets that limit). Without a budget use one frame's time."""
    if cost is None or not fps:
        return None, ''
    doubler = 'no passes rendered' if cost.doubler is None else f'{cost.doubler:.1f} ms per frame'
    unit = ' per new frame' if budget is not None and ahead is None else ''
    budget = budget if budget is not None else 1000.0 / fps
    early = ', rendered ahead' if ahead else ''
    text = f'{doubler} (whole frame {cost.frame:.1f} of {budget:.1f} ms{unit} at {fps:g} fps{early})'
    return cost.frame <= budget, text


# Upscale's GPU time as a share of Double's, both measured at 1080p → 2160p on the RX 9070 XT
# (docs/plugins/upscale.md, docs/plugins/double.md: Vulkan 0.36 against 3.25 ms on matrix cores,
# Direct3D 11 0.73 against 7.08 ms): the larger of the two measured shares (0.1108; 0.1031) to two places. An estimate
# for another GPU, scaled by Double's time measured there; labelled as such wherever it is used.
UPSCALE_SHARE = 0.11


def doubled(scale):
    """What libplacebo scales after Double: the doubled picture to the window."""
    return Scaling((2 * scale.source[0], 2 * scale.source[1]), scale.shown)


def doubling_text(scale):
    """Double's own step: '1920×1080 → 3840×2160'."""
    (w, h), (dw, dh) = scale.source, doubled(scale).source
    return f'{w}×{h} → {dw}×{dh}'


def enlarger(scale, upscale=None):
    """(name, note) of what enlarges `scale` where mpv's scale would: 'Upscale' while its
    shader is loaded (`upscale` '') and the picture is enlarged, else Lanczos with why Upscale
    does not run (`upscale`: its failure as text; None: Upscale is not loaded, no note)."""
    lanczos = SCALER_NAMES[DOUBLER_THEN]
    if upscale is None:
        return lanczos, ''
    if upscale:
        return lanczos, upscale
    return ('Upscale', '') if scale.upscales else (lanczos, '')


def upscale_runs(scale, upscale=None):
    """Upscale enlarges `scale`."""
    return scale is not None and scale.up and enlarger(scale, upscale)[0] == 'Upscale'


def after_doubler(after, upscale=None):
    """The line of the step after Double when the doubled picture is still
    enlarged (Upscale to the window, or Lanczos with why Upscale does not run: see
    enlarger), else ''. A shrinking step is the Downscaling line's."""
    if not after.up:
        return ''
    then, note = enlarger(after, upscale)
    return f'{after.text()} · {then}' + (f' · {note}' if note else '')


def scaling(video_params, crop, osd):
    """Scaling for the current video and window, or None while either is unknown."""
    source, shown = source_rect(video_params, crop), video_rect(osd)
    params = video_params if isinstance(video_params, dict) else {}
    plane = (_int(params.get('w')), _int(params.get('h')))
    return Scaling(source, shown, plane if all(plane) else None) if source and shown else None


class Stage(NamedTuple):
    active: bool | None   # None: not known yet (no video, or no size yet)
    value: str            # the step's short name (the Rescale row is rescale()'s)
    line: str             # the signal-path line ('' when nothing runs)


# mpv's dscale where Downscale or the picked upscaler does not run, as the menus and overlay say it.
STANDARD = 'Mitchell'
STRETCHED = 'stretched one way'


def upscaling(scale, on, doubler_off='', cost=None, fps=None, path='', model=None, upscale='',
              activate=DOUBLER_ACTIVATE, stepped='', name=None, budget=None, room=False, ahead=None, drops=False):
    """The enlarging step as it runs, for the I overlay's Upscaling line. `on`: Rescale is on (else
    mpv's bilinear, the browser-like picture). Rescale's policy (config.RescalePolicy): where both
    axes grow by more than `activate` Double runs, unless `doubler_off` says why not; at
    or below it, and while the doubler is off, Upscale enlarges (or Lanczos, with why: enlarger;
    `upscale` as there). `cost` (RenderCost) and `fps`: the doubler's measured GPU time and whether
    the frame fits the frame interval (when it does not and Upscale in Double's place would fit, the
    player turns to Upscale: doubler_off 'too slow on this GPU'; see quality_tiers.decide). `path`: how the doubler runs ('matrix cores', or why not). `model`: the
    doubler model that runs (DOUBLER_NAMES). `stepped`: Fit to this GPU's step in the model ('Double
    Movie in place of Double Max'), said after the model as 'in place of Double Max (too slow on this
    GPU)'. While the doubler runs, the line is its own step (source → twice the source); the step from
    there to the window is a line of its own (after_doubler, or the Downscaling line). `name`: what doubles
    in Double's place (a doubler of the user's own), else the model's name. `budget`: the whole frame's limit
    under display sync or with Motion. `ahead`: whether rendering ahead sets the display-sync limit.
    `room`: the step in the model is Fit to this GPU's step up ('Double Max in place of
    Double Movie'), said as 'in place of Double Movie (this GPU has room)'."""
    if scale is None:
        return Stage(None, '', '')
    if scale.mixed:
        return Stage(False, f'{STANDARD} · {STRETCHED}', '')   # dscale runs on both axes
    if not scale.up:
        return Stage(False, 'Not needed (1:1)' if scale.none else 'Not needed', '')
    if not on:
        return Stage(False, SCALER_NAMES['bilinear'], f'{scale.text()} · {SCALER_NAMES["bilinear"]}')
    then, note = enlarger(scale, upscale)
    then += f' · {note}' if note else ''
    if not scale.doubles_by(activate):
        return Stage(True, then, f'{scale.text()} · {then}')
    if doubler_off:
        return Stage(True, then, f'{scale.text()} · {then} · Double {doubler_off}')
    _, timing = keeps_up(cost, fps, budget, ahead)
    name = name or DOUBLER_NAMES.get(model, 'Double')
    why = 'this GPU has room' if room else 'too slow on this GPU'
    instead = f' · {stepped.removeprefix(name).strip()} ({why})' if stepped else ''
    return Stage(True, name, f'{doubling_text(scale)} · {name} 2×{instead}' + (f' · {path}' if path else '')
                 + (f' · {timing}' if timing else '') + (' · frames drop' if drops else ''))


def shrinker(scale, on, downscaler, failed=False):
    """(name, why) of what shrinks `scale`: 'Downscale' while its shader is in glsl-shaders
    (`downscaler`) and the picture is in its range; else Mitchell (mpv's dscale) with why: a failure
    or a transfer it does not take (`failed`: True for a GPU failure, or the reason as text), one axis
    only, a very small picture; no why with Rescale off."""
    if on and downscaler and scale.downscale_range:
        return 'Downscale', ''
    failure = failed if isinstance(failed, str) else 'Downscale failed on this GPU' if failed else ''
    why = ('' if not on else failure if failure else STRETCHED if scale.stretched else
           'very small picture' if not scale.downscale_range else '')
    return STANDARD, why


def downscaling(scale, on, downscaler, failed=False):
    """The shrinking step as it runs (the I overlay's Downscaling line): Downscale, or mpv's dscale
    (Mitchell), with why (shrinker)."""
    if scale is None:
        return Stage(None, '', '')
    if not scale.down:
        return Stage(False, 'Not needed (1:1)' if scale.none else 'Not needed', '')
    name, why = shrinker(scale, on, downscaler, failed)
    if name == 'Downscale':
        return Stage(True, name, f'{scale.text()} · Downscale')
    return Stage(False, STANDARD, f'{scale.text()} · {STANDARD}' + (f' · {why}' if why else ''))


def rescale(scale, on, upscale='', doubling=False, doubler_off='', activate=DOUBLER_ACTIVATE, downscaler=True,
            down_failed=False, drops=False, stepped='', name=None):
    """The Rescale row (Stage: active, value): 'Off', 'On' (no picture size yet), 'On · Not needed
    (1:1)', or 'On · ' and the chain that runs now, with why a step of the policy does not run in
    parentheses: 'On · Double → Upscale', 'On · Upscale', 'On · Double → Downscale', 'On · Double'
    (exactly 2×), 'On · Upscale (Double too slow on this GPU)', 'On · Lanczos (Upscale failed on this
    GPU)', 'On · Mitchell (stretched one way)'. `doubling`: the doubler's shader is loaded and the
    picture is past its gate (`activate`); `doubler_off`: why the doubler does not run; `upscale`:
    as enlarger; `downscaler` and `down_failed`: Downscale's shader is loaded, or why not (shrinker),
    'On · Mitchell (transfer not known)';
    `drops`: frames drop while the doubler runs and no step of Fit to this GPU would make the frame
    fit, or Keep my choices (the player keeps the chain: quality_tiers.decide), '(frames drop)';
    `stepped`: Fit to this GPU's step in Double's model, said while it doubles: 'On · Double (Double
    Movie in place of Double Max)'. `name`: what doubles in Double's place (a doubler of the user's own,
    'tint.glsl (your doubler)'), else Double."""
    if not on:
        return Stage(False, 'Off', '')
    if scale is None:
        return Stage(None, 'On', '')
    if scale.none:
        return Stage(False, 'On · Not needed (1:1)', '')
    steps, notes = [], []
    if doubling:
        steps.append(name or 'Double')
        scale = doubled(scale)
        notes += [stepped] if stepped else []
    elif scale.up and scale.doubles_by(activate) and doubler_off:
        notes.append(f'Double {doubler_off}')
    if scale.up:
        name, note = enlarger(scale, upscale)
    elif scale.down:
        name, note = shrinker(scale, True, downscaler, down_failed)
    else:
        name, note = '', ''
    steps += [name] if name else []
    notes = [note] + notes if note else notes
    notes += ['frames drop'] if doubling and drops else []
    tail = f' ({"; ".join(notes)})' if notes else ''
    return Stage(True, f'On · {" → ".join(steps)}{tail}', '')


def restore_auto_value(preset):
    return f"Auto · Restore {'detail' if preset == 'detail' else 'compressed'}"


def deband_auto_value(preset):
    return f"Auto · Deband {'detail' if preset == 'quality' else 'compressed'}"


SHARPEN_HDR = 'HDR amount'     # Sharpen runs its own amount for a PQ source on a PQ output (luxacris.sharpen)


def sharpening(on, video, strength=None, reason='', auto=False, trc='sdr', hdr=False):
    """Sharpening as it runs. `strength`: the preset in glsl-shaders, or None when
    it is off for this video (`reason` says why: an Auto choice for a local file, a
    linear-light output, a shader failure). `hdr`: the preset runs with the HDR
    amount (sharpen.hdr_amount), which the value and the line say. The hook has no
    condition of its own: with a video it runs, at output size."""
    if not on:
        return Stage(False, '', '')
    if not video:
        return Stage(None, '', '')
    prefix = 'Auto · ' if auto else ''
    if strength:
        name = str(strength).capitalize() + (f' · {SHARPEN_HDR}' if hdr else '')
        signal = {'pq': 'PQ', 'hlg': 'HLG'}.get(trc, 'SDR')
        why = f' · auto, {reason}' if auto and reason else ''
        return Stage(True, f'{prefix}{name}', f'{name}{why} · at output size, {signal} signal')
    # a cause that is no choice of Auto's says itself (design 10 R2): Auto · off is Auto's own decision (R1)
    for cause, value in (('shader could not be written', 'Off · shader could not be written'),
                         ('shader failed on this GPU', 'Off · failed on this GPU'),
                         ('too slow on this GPU', 'Off · too slow on this GPU'),
                         ('linear-light output', 'Off · linear-light output')):
        if (reason or '').startswith(cause):
            return Stage(False, value, f'off · {reason}')
    return Stage(False, f'{prefix}off' if auto else 'Off for this video',
                 f'off · {reason}' if reason else 'off')


# FFmpeg/mpv pixel formats: semi-planar and packed names that do not spell their subsampling.
_LAYOUTS = {'nv12': (8, '4:2:0'), 'nv21': (8, '4:2:0'), 'p010': (10, '4:2:0'), 'p012': (12, '4:2:0'),
            'p016': (16, '4:2:0'), 'nv16': (8, '4:2:2'), 'p210': (10, '4:2:2'), 'p216': (16, '4:2:2'),
            'y210': (10, '4:2:2'), 'yuyv422': (8, '4:2:2'), 'uyvy422': (8, '4:2:2'), 'nv24': (8, '4:4:4'),
            'p410': (10, '4:4:4'), 'y410': (10, '4:4:4'), 'ayuv': (8, '4:4:4'), 'vuyx': (8, '4:4:4')}


def pixel_layout(name):
    """(bits, chroma) of a pixel format: 'yuv420p10' → (10, '4:2:0'), 'p010' →
    (10, '4:2:0'), 'rgb24' → (8, None) for RGB. (None, None) when unknown."""
    name = name.lower().removesuffix('le') if isinstance(name, str) else ''
    if name in _LAYOUTS:
        return _LAYOUTS[name]
    for chroma in ('420', '422', '444', '411', '410', '440'):
        if name.startswith(('yuv' + chroma, 'yuvj' + chroma, 'yuva' + chroma)):
            rest = name.split(chroma, 1)[1].lstrip('p')
            bits = int(rest) if rest.isdigit() else 8
            return bits, f'{chroma[0]}:{chroma[1]}:{chroma[2]}'
    if name.startswith(('rgb', 'bgr', 'gbr', 'argb', 'abgr', 'rgba', 'bgra', 'x2rgb', 'x2bgr', 'gray', 'y8')):
        digits = ''.join(ch for ch in name[3:] if ch.isdigit())
        return (int(digits) if name.startswith(('gbrp', 'gray')) and digits else 8), None
    return None, None


def chroma_line(pixelformat, scaler, off='', form=''):
    """'4:2:0 → 4:4:4 · Lanczos' for subsampled video, else ''. `scaler` is
    mpv's cscale (config.CHROMA_SCALERS) or 'chroma' while Chroma runs; `off`: why Chroma,
    chosen, is off ('4:2:0 → 4:4:4 · Spline36 · Chroma off: 4:2:0 video only'); `form`: where Chroma
    runs, said after it ('4:2:0 → 4:4:4 · Chroma · on the Dolby Vision base layer')."""
    chroma = pixel_layout(pixelformat)[1]
    if chroma in (None, '4:4:4'):
        return ''
    return (f'{chroma} → 4:4:4 · {SCALER_NAMES.get(scaler, scaler)}' + (f' · Chroma off: {off}' if off else '')
            + (f' · {form}' if form and scaler == 'chroma' and not off else ''))


def chroma_value(pixelformat, choice, scaler, off=''):
    """The chroma value (picture_values; no row since Rescale): 'Spline36', 'As upscaling ·
    Lanczos' (`choice` 'auto', Rescale's scaler), 'Spline36 · Chroma off' (`off`: why Chroma, chosen,
    is off), or 'Not needed (4:4:4)' for full-resolution chroma; '' while the format is not known.
    `scaler`: the cscale that runs, or 'chroma'."""
    bits, chroma = pixel_layout(pixelformat)
    if bits is None:
        return ''
    if chroma in (None, '4:4:4'):
        return f"Not needed ({chroma or 'RGB'})"
    name = SCALER_NAMES.get(scaler, scaler)
    if off:
        return f'{name} · Chroma off'
    return f'As upscaling · {name}' if choice == 'auto' else name


# mpv user-shader HOOK names by what they do to libplacebo's main scaler
# (renderer.c pass_scale_main, v7). A hook on a scaling or linear-light stage forces
# a main-scaler pass, so sigmoid runs even with bilinear. A hook on a stage between
# the chroma upscale and the main scaler writes the picture to a texture. A bilinear
# main scaler then samples that texture straight into the output, with no sigmoid.
FORCES_SCALER_PASS = frozenset({'PREKERNEL', 'POSTKERNEL', 'LINEAR', 'SIGMOID'})
WRITES_PICTURE = frozenset({'DOVI_COMPOSED', 'NATIVE', 'MAINPRESUB', 'MAIN'})      # the merged planes
WRITES_CHROMA = frozenset({'CHROMA_SCALED'}) | WRITES_PICTURE       # the upscaled chroma
# mpv's texture names that are libplacebo stages (shaders/custom_mpv.c); a shader that
# binds one, or sizes itself by one, is run at that stage too, to save its texture.
STAGES = frozenset({'RGB_PREGRAIN', 'LUMA_PREGRAIN', 'CHROMA_PREGRAIN', 'RGB', 'LUMA', 'CHROMA', 'ALPHA', 'XYZ',
                    'DOVI_COMPOSED', 'CHROMA_SCALED', 'ALPHA_SCALED', 'NATIVE', 'MAINPRESUB', 'MAIN', 'LINEAR',
                    'SIGMOID', 'PREKERNEL', 'POSTKERNEL', 'SCALED', 'CONVERTED', 'PREOUTPUT', 'OUTPUT'})
PLANE_STAGES = frozenset({'RGB_PREGRAIN', 'LUMA_PREGRAIN', 'CHROMA_PREGRAIN', 'RGB', 'LUMA', 'CHROMA', 'ALPHA',
                          'XYZ', 'CHROMA_SCALED', 'ALPHA_SCALED'})
# shader_hooks' marker for a plane hook that sets its own size (a doubler, a chroma
# upscaler): the planes' topology is then the shader's, not the settings'.
RESIZES_PLANE = 'resizes a plane'


def shader_hooks(text):
    """The stages libplacebo runs a user shader at, from its source (read by luxacris.user_shaders.parse):
    each pass's //!HOOK, the stages it //!BINDs, and the stages its //!WIDTH, //!HEIGHT and
    //!WHEN expressions read the size of (OUTPUT excepted: it is always there).
    Directives may be indented. A plane hook with its own //!WIDTH or //!HEIGHT adds
    RESIZES_PLANE."""
    from .user_shaders import parse
    shader = parse(text)
    stages = shader.stages(STAGES)
    if any(p.sized and set(p.hooks) & PLANE_STAGES for p in shader.passes):
        stages.add(RESIZES_PLANE)
    return stages


def sigmoid_rule(scaler, chroma_scaler, subsampled, hooks, deband=False, film_grain=False):
    """Whether libplacebo sigmoidizes an SDR upscale, from the settings and the
    loaded shaders' stages (`hooks`, shader_hooks). None when that cannot be told.
    It skips sigmoid when the main scaler samples directly: the scaler is bilinear
    and nothing forces a main-scaler pass. These force one:
    - a hook on a scaling or linear-light stage (FORCES_SCALER_PASS);
    - a shader still pending with a fixed output size. That is a chroma upscale with
      a non-bilinear filter (`subsampled` video) not written out (WRITES_CHROMA), or
      mpv's `deband` or AV1 `film_grain` on a plane that is not scaled and not hooked
      at its own stage (LUMA, and CHROMA for 4:4:4). A hook on NATIVE, MAINPRESUB
      or MAIN writes all of it out. A hook before the film grain (LUMA_PREGRAIN...)
      writes its plane out only where no grain is added after it.
    `film_grain` None: an AV1 source whose grain is not known (libplacebo applies it
    only when the stream carries grain). A plane hook that resizes its plane
    (RESIZES_PLANE): not known either. Measured by pixels with sigmoid-upscaling on
    and off (tests/test_overlay_audit_mpv.py)."""
    if scaler != 'bilinear':
        return True
    hooks = set(hooks)
    if hooks & FORCES_SCALER_PASS:
        return True
    if hooks & WRITES_PICTURE:
        return False
    if RESIZES_PLANE in hooks:
        return None
    if subsampled and chroma_scaler != 'bilinear' and not hooks & WRITES_CHROMA:
        return True
    # a scaled chroma plane is written out before its upscale; the others are merged
    # into the colour-decoding shader unless hooked at their own stage
    def written(plane):
        return plane in hooks or (f'{plane}_PREGRAIN' in hooks and film_grain is False)
    planes_written = written('LUMA') and (subsampled or written('CHROMA'))
    if planes_written:
        return False
    if deband or film_grain:
        return True
    return None if film_grain is None else False


def sigmoid_in_passes(passes):
    """What the rendered pass names prove about sigmoid upscaling. False: one pass
    decodes and encodes colour, so there is no intermediate picture to sigmoidize.
    True: a nameless pass ('(unknown shader)', libplacebo's linearize and sigmoidize)
    runs after colour decoding, right before a main-scaler pass. It shows as its own
    pass only when a hook wrote the picture out first (a MAIN hook).
    None when the names cannot tell: without a hook, sigmoidize joins the colour
    decoding pass with no name of its own, and with a bilinear scaler the names are
    the same either way. The OSD (the I overlay itself) is drawn by a pass of its own,
    'overlay, color decoding, color encoding', which says nothing about the video."""
    if passes is None:
        return None
    video = [name for name in passes if not name.startswith('overlay')]
    if any('color decoding' in name and 'color encoding' in name for name in video):
        return False
    decoded = next((i for i, name in enumerate(video) if 'color decoding' in name), None)
    if decoded is not None and any(name == '(unknown shader)' and ' upscaling (' in following
                                   for name, following in zip(video[decoded + 1:], video[decoded + 2:])):
        return True
    return None


def sigmoid_upscaling(passes, scaler, chroma_scaler, subsampled, hooks, deband=False, av1=False):
    """Whether sigmoid upscaling runs: the rendered passes when they prove it
    (sigmoid_in_passes), otherwise libplacebo's rule from the settings and the loaded
    shaders (sigmoid_rule). None: not known, and the overlay claims nothing. For an
    `av1` source the passes say whether libplacebo applies film grain ('AV1 film
    grain'); before they are known, that is not known."""
    seen = sigmoid_in_passes(passes)
    if seen is not None:
        return seen
    grain = (None if passes is None else any('film grain' in name for name in passes)) if av1 else False
    return sigmoid_rule(scaler, chroma_scaler, subsampled, hooks, deband, grain)


def scaling_light(scale, hdr, sigmoid=True):
    """How the scaler treats light, for the I overlay's scaling lines. 'linear light'
    while downscaling: libplacebo's dscale with mpv's linear-downscaling, HDR sources
    included on the floating-point intermediate both APIs have (no note while Downscale
    or Upscale runs: the caller leaves it out). 'sigmoid' while upscaling an SDR source when libplacebo runs it
    (`sigmoid`: sigmoid_upscaling). '' for an HDR source upscaled (libplacebo skips
    sigmoid, which clips to [0, 1], and scales the PQ/HLG signal), at 1:1, for a
    bilinear upscale sampled directly, or when it is not known (`sigmoid` None: no
    claim either way). Pinned by pixels in
    tests/test_picture_status_mpv.py and tests/test_overlay_audit_mpv.py."""
    if scale is None or scale.none:
        return ''
    if scale.down:
        return 'linear light'
    return 'sigmoid' if sigmoid and not hdr else ''


# ---------------------------------------------------------------- the I overlay's signal path (design 10 R3)

# Indents the lines under a section heading; mpv's OSD keeps leading spaces
# (tests/test_picture_status_mpv.py).
INDENT = ' ' * 4
HDR_GAMMAS = ('pq', 'hlg')
OUTPUT_HDR = ('pq', 'hlg', 'scrgb', 'linear')
TRANSFER_NAMES = {'pq': 'PQ', 'hlg': 'HLG', 'bt.1886': 'BT.1886', 'srgb': 'sRGB', 'linear': 'linear',
                  'scrgb': 'scRGB', 'gamma2.2': 'gamma 2.2', 'gamma2.4': 'gamma 2.4'}
PRIMARY_NAMES = {'bt.2020': 'BT.2020', 'bt.709': 'BT.709', 'dci-p3': 'DCI-P3', 'display-p3': 'P3-D65',
                 'bt.601-525': 'BT.601', 'bt.601-625': 'BT.601'}


def _number(value):
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0 else 0.0


def _nits(value):
    return f'{_number(value):.0f}'


def _black(value):
    """A black level in nits with two significant digits: '0.01', '0.0005', '0.12'."""
    return f'{_number(value):.2g}'


def input_line(video_params, track, codec='', container='', hwdec=''):
    """'Input: MKV · HEVC Main 10 · 3840×2160 · 23.976 fps · 10-bit 4:2:0 ·
    hardware decoding'.
    `codec` is the track's codec label, `hwdec` mpv's hwdec-current ('no': software)."""
    params = video_params if isinstance(video_params, dict) else {}
    track = track if isinstance(track, dict) else {}
    w, h = _int(params.get('w')) or _int(track.get('demux-w')), _int(params.get('h')) or _int(track.get('demux-h'))
    size = f'{w}×{h}' if w and h else ''
    dw, dh = _int(params.get('dw')), _int(params.get('dh'))
    if size and dw and dh and (dw, dh) != (w, h):
        size += f' (shown {dw}×{dh})'   # anamorphic, or an aspect override
    fps = _number(track.get('demux-fps')) or _number(params.get('fps'))
    bits, chroma = pixel_layout(params.get('hw-pixelformat') or params.get('pixelformat'))
    layout = f'{bits}-bit {chroma or "RGB"}' if bits else ''
    decoder = '' if not hwdec else 'software decoding' if hwdec == 'no' else 'hardware decoding'
    parts = [container, codec, size, f'{fps:.3f}'.rstrip('0').rstrip('.') + ' fps' if fps else '', layout, decoder]
    return 'Input: ' + ' · '.join(p for p in parts if p)


def swapchain_label(name):
    """libplacebo's swapchain format as a depth: 'rgba8' → '8-bit', 'rgb10a2' →
    '10-bit', 'rgba16hf' → '16-bit float'; '' when unknown."""
    if dither.float_format(name):
        digits = ''.join(ch for ch in str(name) if ch.isdigit())
        return f'{digits[-2:]}-bit float' if digits else 'float'
    bits = dither.format_depth(name)
    return f'{bits}-bit' if bits else ''


def depth_label(swapchain, depth=None):
    """The depth the picture reaches the display at: swapchain_label, or, when the
    display has fewer bits than the swapchain (`depth`, dither.output_depth: an 8-bit
    desktop behind the 10-bit swapchain both APIs pick for SDR), '8-bit (10-bit
    swapchain)': libplacebo then dithers to the display's depth, not the format's."""
    label = swapchain_label(swapchain)
    bits = dither.format_depth(swapchain)
    if label and bits and isinstance(depth, int) and not isinstance(depth, bool) and 0 < depth < bits:
        return f'{depth}-bit ({label} swapchain)'
    return label


def output_line(short, target_params, swapchain='', depth=None):
    """'Output: SDR · tone-mapped · BT.1886 · BT.709 · 8-bit · full range (0–255)' from
    output_summary's short text, mpv's video-target-params, the swapchain
    format (video-target-params/pixelformat) and the depth it reaches the display at
    (`depth`: the player's output_depth; depth_label)."""
    target = target_params if isinstance(target_params, dict) else {}
    parts = [short]
    transfer, primaries = TRANSFER_NAMES.get(target.get('gamma'), ''), PRIMARY_NAMES.get(target.get('primaries'), '')
    if transfer and transfer not in short:
        # Always transfer, then primaries ('HDR10 · PQ BT.2020'): an SDR short text that
        # names its primaries ('SDR · BT.709') gets the transfer before them.
        if primaries and short.endswith(' · ' + primaries):
            parts = [short[:-len(primaries) - 3], transfer, primaries]
        else:
            parts.append(transfer)
    if primaries and primaries not in ' · '.join(parts):
        parts.append(primaries)
    if target.get('gamma') in OUTPUT_HDR and _number(target.get('max-luma')):
        parts.append(f"{_nits(target['max-luma'])} nits")
    if depth_label(swapchain, depth):
        parts.append(depth_label(swapchain, depth))
    if target.get('colorlevels') in RANGE_NAMES:
        parts.append(RANGE_NAMES[target['colorlevels']])
    return 'Output: ' + ' · '.join(parts)


# Video levels as the Range menus name them ('Limited (16–235)', 'Full (0–255)'), in a line's words.
RANGE_NAMES = {'limited': 'limited range (16–235)', 'full': 'full range (0–255)'}


def source_peak(video_params):
    """The source's static peak in nits, in libplacebo's order
    (pl_color_space_nominal_luma_ex): the mastering display's peak, else MaxCLL,
    else HLG's nominal 1000; 0 when the stream does not say."""
    params = video_params if isinstance(video_params, dict) else {}
    peak = _number(params.get('max-luma')) or _number(params.get('max-cll'))
    return peak or (1000.0 if params.get('gamma') == 'hlg' else 0.0)


def tone_peak(video_params):
    """The static peak the player's tone map starts from: source_peak, but for PQ with static metadata
    only, a MaxCLL below the mastering peak (and not below MaxFALL), as the player's libplacebo maps it
    (installer/mpv-patches/libplacebo-0006-*). What the display is told stays source_peak."""
    params = video_params if isinstance(video_params, dict) else {}
    peak = source_peak(params)
    maxcll, maxfall = _number(params.get('max-cll')), _number(params.get('max-fall'))
    if (params.get('gamma') == 'pq' and maxcll and not (maxfall and maxfall > maxcll) and maxcll < peak
            and not has_hdr10plus(params) and not _number(params.get('avg-pq-y'))):
        return maxcll
    return peak


HDR10PLUS_KEYS = ('scene-max-r', 'scene-max-g', 'scene-max-b', 'scene-avg')


def has_hdr10plus(video_params):
    """The frame carries HDR10+ (ST 2094-40) scene data: mpv lists scene-max-*
    and scene-avg only then."""
    params = video_params if isinstance(video_params, dict) else {}
    return any(key in params for key in HDR10PLUS_KEYS)


DV_METADATA = 'dynamic: Dolby Vision (L1)'     # tone_metadata's label while the RPU's L1 drives the curve


def tone_metadata(video_params, passes=None, curve='', dolby_vision=False, peak_detect=True, ahead=False):
    """What libplacebo fits the tone curve to for this frame (measured):
    'dynamic: Dolby Vision (L1)', 'dynamic: HDR10+ (ST 2094-40)', 'measured peak',
    'measured ahead per scene', 'static HDR10 · mastering 1000 nits', or why nothing is used. '' for SDR video.

    Verified with the bundled libplacebo on real files: the curve's input peak
    and average come from the static metadata, replaced per scene by HDR10+
    scene max/avg, replaced in turn by CIE Y brightness (the Dolby Vision L1 of
    an applied RPU, the HDR10+ percentiles, or peak detection's measurement).
    Peak detection runs only without source CIE Y, so its pass ("peak
    detection" in `passes`) means the measured peak drives the curve. `video_params`
    is mpv's video-params (the decoder's metadata: it keeps the Dolby Vision L1
    even with the RPU off, so `dolby_vision` says whether the RPU is applied; a
    "reshaping" pass says so too). `passes` None: not read yet, predicted from
    `peak_detect` (hdr-compute-peak). Clip ignores all of it; ST 2094-40 also
    uses the HDR10+ curve (its Bezier OOTF): 'dynamic: HDR10+ scene data and curve' (with an
    applied RPU: 'dynamic: Dolby Vision (L1) + HDR10+ curve'), and says when the file has none.
    `ahead`: mpv measures each scene ahead (hdr-scene-ahead-state 'in use'): its frames carry the
    scene's CIE Y, so no peak detection runs."""
    params = video_params if isinstance(video_params, dict) else {}
    if params.get('gamma') not in HDR_GAMMAS:
        return ''
    curve = str(curve or '').replace('.', '')
    if curve == 'clip':
        return 'Clip ignores the metadata'
    hdr10plus = has_hdr10plus(params)
    names = list(passes) if passes is not None else None
    dv = bool(dolby_vision and params.get('avg-pq-y')) or any('reshaping' in n for n in names or ())
    if names is not None:
        measured = any('peak detection' in n for n in names)
    else:   # libplacebo skips the measurement when the source gives CIE Y (DV L1, HDR10+
        # percentiles), and for ST 2094-40 when the HDR10+ curve is there
        measured = (peak_detect and not dv and not ahead
                    and not (hdr10plus and (params.get('avg-pq-y') or curve == 'st2094-40')))
    if measured:
        label = 'measured peak' + (' · HDR10+ scene data not used' if hdr10plus else '')
    elif dv:
        label = DV_METADATA
    elif ahead and not hdr10plus:
        label = 'measured ahead per scene'
    elif hdr10plus:
        label = 'dynamic: HDR10+ (ST 2094-40)'
    else:
        mastering, maxcll = _number(params.get('max-luma')), _number(params.get('max-cll'))
        if params.get('gamma') == 'hlg' and (not mastering or mastering == 1000):   # mpv's nominal
            label = 'static · HLG nominal 1000 nits'
        elif mastering and maxcll and tone_peak(params) == maxcll < mastering:   # the player maps from MaxCLL
            label = f'static HDR10 · MaxCLL {_nits(maxcll)} nits (mastering {_nits(mastering)})'
        elif mastering and not (mastering >= 10000 and not maxcll):
            label = f'static HDR10 · mastering {_nits(mastering)} nits'
        elif maxcll:
            label = f'static HDR10 · MaxCLL {_nits(maxcll)} nits'
        else:   # mpv reports PQ's nominal 10000 when the stream has no metadata; mastering
            # primaries alone (prim-*, the Input line's '(P3-D65 mastering)') leave only the peak out
            missing = 'peak' if 'prim-red-x' in params else 'HDR'
            label = f'no {missing} metadata · assumes 10000 nits'
    if curve == 'st2094-40' and not (hdr10plus and measured):   # measured: no HDR10+ curve either
        if hdr10plus and not dv:
            # The line names the curve ST 2094-40 before this: the standard and HDR10+ are not said twice.
            label = 'dynamic: HDR10+ scene data and curve'
        else:   # an applied RPU: its L1 drives the curve, the HDR10+ data its shape
            label += ' + HDR10+ curve' if hdr10plus else ' · no HDR10+ in this file'
    return label


class ToneMap(NamedTuple):
    curve: str       # libplacebo's name: 'spline', 'bt2390', 'st2094-40', …
    source: float    # nits it maps from (the detected or signalled peak)
    target: float    # nits it maps to
    dynamic: bool    # a peak-detection pass runs (the measured peak drives the curve)


_TONE_PASS = re.compile(r'([\w.-]+) tone map \((\d+(?:\.\d+)?) -> (\d+(?:\.\d+)?)\)')


def pass_names(vo_passes):
    """The descriptions of mpv's vo-passes 'fresh' (rendered frame) passes, or None
    when not known: also while paused, when 'fresh' is empty (no frame rendered),
    which must not read as "no tone mapping" or "no peak detection"."""
    fresh = vo_passes.get('fresh') if isinstance(vo_passes, dict) else None
    return [p.get('desc') or '' for p in fresh if isinstance(p, dict)] if isinstance(fresh, list) and fresh else None


def tone_pass(passes):
    """libplacebo's tone-mapping pass in the pass descriptions, e.g. 'spline tone
    map (9573 -> 203)' and whether 'peak detection' runs; None when no pass maps."""
    for name in passes or ():
        match = _TONE_PASS.search(name)
        if match:
            return ToneMap(match[1], float(match[2]), float(match[3]), any('peak detection' in n for n in passes))
    return None


# mpv's VO_PASS_PERF_MAX: the passes vo-passes lists per frame; later ones are cut off. The player's own mpv
# build lists 128 (installer/mpv-patches/0002-*), a stock mpv 64: a list of exactly 64 may be a stock mpv's cut
# one, a longer one is the build's and complete below 128 (passes_cut_off).
VO_PASSES_MAX = 128
STOCK_PASSES_MAX = 64


def passes_cut_off(count):
    """Whether a vo-passes list of `count` passes may have lost later passes: it is as long as an mpv lists
    (64 on a stock mpv, 128 on the player's own build), whichever mpv gave it."""
    return count == STOCK_PASSES_MAX or count >= VO_PASSES_MAX
# libplacebo's colour stage: the steps the output pass (or the passes before it) name. The tone map is one of
# them, after 'color decoding'; the last pass's steps vary (a frame rendered while paused after a seek ends
# at 'gamut map', without 'color encoding': measured with a Dolby Vision profile 8.1 stream).
_OUTPUT_STEPS = ('tone map', 'gamut map', 'color encoding')
_COLOUR_STEPS = ('color decoding', 'colorspace conversion') + _OUTPUT_STEPS


def tone_pass_unknown(passes):
    """Why a missing tone-map pass proves nothing: 'not read yet' (passes None), 'pass list cut off'
    (mpv listed as many passes as it lists, passes_cut_off, and none of the video's colour output among them: the tone map
    may be in the passes cut off) or 'passes not recognised' (no step of libplacebo's colour stage
    named, or a tone map named in a form tone_pass cannot read). '' when the list answers it."""
    if passes is None:
        return 'not read yet'
    names = [n for n in passes if not n.startswith('overlay')]     # the OSD's own colour steps
    if any('tone map' in n for n in names) and tone_pass(names) is None:
        return 'passes not recognised'
    if not any(step in n for n in names for step in _OUTPUT_STEPS) and passes_cut_off(len(passes)):
        return 'pass list cut off'
    if not any(step in n for n in names for step in _COLOUR_STEPS):
        return 'passes not recognised'
    return ''


def pq_nits(signal):
    """A PQ signal value (0–1) in nits: the SMPTE ST 2084 EOTF."""
    m1, m2, c1, c2, c3 = 2610 / 16384, 2523 / 4096 * 128, 3424 / 4096, 2413 / 4096 * 32, 2392 / 4096 * 32
    e = min(max(_number(signal), 0.0), 1.0) ** (1 / m2)
    return 10000 * (max(e - c1, 0.0) / (c2 - c3 * e)) ** (1 / m1)


def scene_peak(video_params):
    """The frame's scene peak in nits from its CIE Y brightness (mpv's max-pq-y: the Dolby Vision L1
    max_pq / 4095), 0 when the frame carries none. Not libplacebo's mapping peak: that is the
    rendered pass's (tone_pass), for a frame that may be a few frames behind the decoder's."""
    params = video_params if isinstance(video_params, dict) else {}
    return pq_nits(params['max-pq-y']) if _number(params.get('max-pq-y')) else 0.0


def output_names(target_params, nits=None):
    """Whether the Output line (output_line) gives this peak: an HDR output's target peak (`nits`, a
    pass's target, within half a nit of it; None: the target's own). The overlay says the output's
    peak once: the Processing lines then call it "the output"."""
    target = target_params if isinstance(target_params, dict) else {}
    goal = _number(target.get('max-luma')) if target.get('gamma') in OUTPUT_HDR else 0.0
    return bool(goal) and (nits is None or abs(_number(nits) - goal) <= 0.5)


def _the_output(target_params, nits):
    """'the output' where the Output line gives the peak `nits` (or none is known), else 'the 203 nits output'."""
    return 'the output' if not _number(nits) or output_names(target_params, nits) else f'the {_nits(nits)} nits output'


def _maps(target_params, start, nits):
    """A mapping's peaks: '1000 → 203 nits', or '4000 nits → output' where the Output line gives the
    target `nits`; there a peak not known yet ('source') says nothing, so ''. `start`: what it maps
    from ('548', 'maps 548', 'source')."""
    if output_names(target_params, nits):
        return f'{start} nits → output' if start[-1:].isdigit() else ''
    return f'{start} → {_nits(nits)} nits'


def scene_line(video_params, target_params, mapper, dolby_vision=False, passes=None, tone=''):
    """'Scene peak: 548 nits (Dolby Vision L1)': the current scene's brightness, apart from the static
    mastering peak (the Input line), then whether the player tone maps this scene (libplacebo's pass
    lowers the peak, tone_pass) and to what: 'tone mapped to HDR 1000 nits', 'tone mapped to SDR 203 nits';
    with libplacebo's own peak where it is not the L1's ('tone mapped 650 → HDR 400 nits': Offsets (L3)
    added, or the rendered frame behind the decoded one), and the Dolby Vision trim in use (trim_label:
    'trim (100-nit metadata on the 4000-nit master)'). A scene that fits says nothing more.
    Only while the RPU is applied (`dolby_vision`): the decoder keeps the L1 in video-params with
    it off too, and libplacebo then does not use it. '' without one. `tone`: the Tone mapping line above
    it; where that names the L1 (DV_METADATA) the peak's source is not said twice: 'Scene peak: 548 nits'."""
    params = video_params if isinstance(video_params, dict) else {}
    peak = scene_peak(params)
    if not dolby_vision or params.get('gamma') not in HDR_GAMMAS or not peak:
        return ''
    running = tone_pass(passes) if mapper == 'player' else None
    mapped = ''
    if running and running.source > running.target + 0.5:
        gamma = (target_params if isinstance(target_params, dict) else {}).get('gamma')
        kind = ('HDR ' if gamma in OUTPUT_HDR else 'SDR ') if gamma else ''
        apart = abs(running.source - peak) > max(5.0, 0.02 * peak)
        mapped = f"tone mapped {f'{_nits(running.source)} → ' if apart else 'to '}{kind}{_nits(running.target)} nits"
    named = DV_METADATA in str(tone or '')
    return ' · '.join(p for p in (f"Scene peak: {_nits(peak)} nits{'' if named else ' (Dolby Vision L1)'}", mapped,
                                  trim_label(passes, target_params)) if p)


# libplacebo's tone-mapping pass names the Dolby Vision trim it applies (--hdr-trims) and the title's trims it
# comes from (installer/mpv-patches/libplacebo-0027-*)
_TRIM_PASS = re.compile(r'trim for (\d+) nits \(([^)]*)\)')


def trim_label(passes, target_params=None):
    """The Dolby Vision trim in the rendered frame's passes and the title's metadata it comes from: 'trim
    (100-nit metadata on the 4000-nit master)', 'trim for 800 nits (600 and 1000-nit metadata)'. The trim's
    nits only where neither the Output line (output_names; the pass gives them to three digits) nor a single
    trim of those nits gives them; '' when none runs."""
    target = target_params if isinstance(target_params, dict) else {}
    goal = _number(target.get('max-luma')) if output_names(target) else 0.0
    for name in passes or ():
        match = _TRIM_PASS.search(name)
        if match:
            single = re.fullmatch(r'the (\d+)-nit trim', match[2])
            said = (output_names(target, float(match[1])) or (goal and abs(float(match[1]) - goal) <= 0.005 * goal)
                    or (single and single[1] == match[1]))
            source = (match[2].replace('-nit trims', '-nit metadata').replace('-nit trim and none at', '-nit metadata on')
                      .replace('-nit trim', '-nit metadata').replace('none below', 'no trim below'))
            return f"trim{'' if said else f' for {match[1]} nits'} ({source.removeprefix('the ')})"
    return ''


def tone_line(video_params, target_params, mapper, curve, dolby_vision=False, passes=None):
    """The tone-mapping stage of an HDR source, '' for SDR: 'Tone mapping: player ·
    BT.2390 · measured peak · 1000 → 203 nits'. `mapper`: 'player' (the player maps to
    the target peak), 'display' or 'display-dynamic' (HDR output; the display
    maps with the metadata); `curve` the curve's summary; `dolby_vision`: the
    RPU drives the curve per scene. `passes`: the rendered frame's pass names
    (pass_names) when known: libplacebo's own tone-map pass then gives the peaks,
    and its absence from a list that shows the colour stage (tone_pass_unknown) means
    nothing is mapped: on an HDR output a static source fits, and a per-scene peak
    (Dolby Vision L1, HDR10+, measured) means this scene fits, not the film: no peaks
    then. With an applied RPU the line names the curve only; the scene line says
    whether this scene is tone mapped (scene_line). An HDR output's peak, which the
    Output line gives, is "output" here (output_names): '4000 nits → output'."""
    params = video_params if isinstance(video_params, dict) else {}
    if params.get('gamma') not in HDR_GAMMAS:
        return ''
    target = target_params if isinstance(target_params, dict) else {}
    source = source_peak(params)
    running = tone_pass(passes)
    unknown = tone_pass_unknown(passes) if running is None and passes is not None else ''
    # A pass that keeps the peak (e.g. 'bt2390 tone map (10000 -> 10000)') only moves the
    # black point: a target whose black level is above the source's (a display's
    # min-luma, verified on Vulkan on a real screen: 0.01 against PQ's 1e-6 nits).
    black = _number(target.get('min-luma'))
    black_only = f'black level only ({_black(black)} nits)' if black else 'black level only'
    if running and running.source <= running.target + 0.5:
        if mapper != 'player':
            meta = 'per-scene metadata' if mapper == 'display-dynamic' else 'HDR10 metadata'
            return f'Tone mapping: display · {meta} · player adapts the {black_only}'
        if running.dynamic or dolby_vision or has_hdr10plus(params):
            # A per-scene peak (measured, HDR10+ or Dolby Vision L1) at or below the output's:
            # libplacebo raises it to the output peak, so the pass reads '203 -> 203', or, with a
            # Dolby Vision trim after the curve, keeps the scene's ('548 -> 548, trim for 1000
            # nits'). That is this scene, not the film: the curve and what drives it stay named, and
            # no peaks (nothing is mapped). A pass that applies a trim is there for the trim (the
            # scene line names it), not for the black level alone.
            return ' · '.join(p for p in ('Tone mapping: player', curve, '' if trim_label(passes) else black_only)
                              if p)
        return (f'Tone mapping: player · {black_only} · '
                f'{_nits(running.source)} nits fit {_the_output(target, running.target)}')
    if mapper != 'player':
        meta = 'per-scene metadata' if mapper == 'display-dynamic' else 'HDR10 metadata'
        if running:     # a manual peak below the signalled one: libplacebo maps first (verified)
            return (f'Tone mapping: display · {meta} · player also maps '
                    f'{_maps(target, _nits(running.source), running.target)}')
        return f'Tone mapping: display · {meta}' + (f' · source {_nits(source)} nits' if source else '')
    source = tone_peak(params)      # the player maps: from MaxCLL where its libplacebo does
    goal = _number(target.get('max-luma'))
    out_hdr = target.get('gamma') in OUTPUT_HDR
    if unknown:
        # No tone-map pass in a list that cannot show it: neither "not needed" nor a mapping is claimed.
        return ' · '.join(p for p in ('Tone mapping: player', curve, f'mapping unknown ({unknown})') if p)
    if passes is None and dolby_vision:
        # The RPU sets the peak per scene: before the rendered frame's passes are read
        # (tone_pass_unknown(None)) whether this scene is mapped is not known.
        return ' · '.join(p for p in ('Tone mapping: player', curve, 'mapping pending') if p)
    # A static peak that fits says so for the whole film; with an applied RPU libplacebo
    # fits the curve to the frame's L1 instead, whatever the static peak says.
    per_scene = dolby_vision or ((has_hdr10plus(params) or any('peak detection' in n for n in passes or ()))
                                 and not (source and source <= goal))
    if goal and running is None and passes is not None and per_scene:
        # This frame's peak (Dolby Vision L1, HDR10+ or measured) is at or below the output's:
        # libplacebo maps nothing, and no peaks are named. The next scene may be brighter: the curve and
        # what drives it stay named.
        return ' · '.join(p for p in ('Tone mapping: player', curve) if p)
    if out_hdr and goal and (running is None and passes is not None
                             or passes is None and source and source <= goal and not dolby_vision):
        # No tone-map pass on an HDR output: libplacebo found nothing to map. A
        # signalled peak above the output's does not "fit", so that is not claimed.
        if source and source <= goal:
            return f'Tone mapping: not needed · {_nits(source)} nits fit {_the_output(target, goal)}'
        if source:
            return 'Tone mapping: not needed · nothing above the output peak'
        return f'Tone mapping: not needed · the source fits {_the_output(target, goal)}'
    if dolby_vision and scene_peak(params):
        # The scene line gives the frame's L1 peak and whether this scene is tone mapped (scene_line)
        return ' · '.join(p for p in ('Tone mapping: player', curve) if p)
    if running:
        source, goal = running.source, running.target
    elif dolby_vision:
        source = 0      # the RPU sets the peak per scene
    elif passes is None and (has_hdr10plus(params) or 'measured peak' in str(curve)):
        source = 0      # a per-scene peak, not known before the passes: not the static one
    if running and dolby_vision:
        # metadata without an L1 peak (no scene line): libplacebo's mapping peak here
        start = f'maps {_nits(source)}'
    else:
        start = ' '.join(p for p in ('Dolby Vision' if dolby_vision else '', _nits(source) if source else '') if p) or 'source'
    peaks = _maps(target, start, goal) if goal else ''
    # A per-scene peak not known yet, on an output the Output line gives: not the curve alone, which
    # says a scene fits
    return ' · '.join(p for p in ('Tone mapping: player', curve, peaks or (goal and 'mapping pending')) if p)


_GAMUT_PASS = re.compile(r'gamut map \((\w+)\)')
# CIE xy of the red, green and blue primaries mpv names (libplacebo colorspace.c).
PRIMARY_XY = {
    'bt.709': ((0.640, 0.330), (0.300, 0.600), (0.150, 0.060)),
    'bt.2020': ((0.708, 0.292), (0.170, 0.797), (0.131, 0.046)),
    'dci-p3': ((0.680, 0.320), (0.265, 0.690), (0.150, 0.060)),
    'display-p3': ((0.680, 0.320), (0.265, 0.690), (0.150, 0.060)),
    'bt.601-525': ((0.630, 0.340), (0.310, 0.595), (0.155, 0.070)),     # SMPTE C
    'bt.601-625': ((0.640, 0.330), (0.290, 0.600), (0.150, 0.060)),     # EBU
    'bt.470m': ((0.670, 0.330), (0.210, 0.710), (0.140, 0.080)),
    'ebu3213': ((0.630, 0.340), (0.295, 0.605), (0.155, 0.077)),
    'apple': ((0.625, 0.340), (0.280, 0.595), (0.155, 0.070)),
    'adobe': ((0.640, 0.330), (0.210, 0.710), (0.150, 0.060)),
    'film-c': ((0.681, 0.319), (0.243, 0.692), (0.145, 0.049)),
}
# How far (in xy) a primary may lie outside the output's triangle and still count as
# inside: BT.601 NTSC's red is 0.0023 outside BT.709 (a matrix excursion under 1 %),
# DCI-P3's red 0.0013 outside BT.2020; BT.601 PAL's green, 0.0096 outside BT.709, clips.
GAMUT_TOLERANCE = 0.003


def gamut_exceeds(source, output):
    """True when a source primary lies outside the output's gamut triangle (beyond
    GAMUT_TOLERANCE), so a plain matrix clips colours; False when the source fits
    inside; None when either is not in PRIMARY_XY."""
    src, out = PRIMARY_XY.get(source), PRIMARY_XY.get(output)
    if src is None or out is None:
        return None

    def outside(point):
        worst = 0.0
        for i in range(3):
            (ax, ay), (bx, by), (cx, cy) = out[i], out[(i + 1) % 3], out[(i + 2) % 3]
            ex, ey = bx - ax, by - ay
            length = (ex * ex + ey * ey) ** 0.5
            side = lambda x, y: (ex * (y - ay) - ey * (x - ax)) / length
            inward = 1 if side(cx, cy) > 0 else -1
            worst = max(worst, -side(*point) * inward)
        return worst

    return max(outside(point) for point in src) > GAMUT_TOLERANCE


def gamut_line(video_params, target_params, passes=None):
    """The gamut step when the source's primaries differ from the output's, '' when
    they match or are not known: 'Gamut: BT.2020 → BT.709 · perceptual mapping'.
    `passes`: the rendered frame's pass names. libplacebo names the mapping it runs
    ('gamut map (perceptual)'); a pass that only says 'colorspace conversion' is the
    plain matrix, and colours outside the output's gamut clip, said only when the
    source's gamut exceeds the output's (gamut_exceeds: not BT.601 NTSC into BT.709).
    Otherwise (passes not known, or neither named) just the conversion."""
    params = video_params if isinstance(video_params, dict) else {}
    target = target_params if isinstance(target_params, dict) else {}
    source, output = params.get('primaries'), target.get('primaries')
    if not source or not output or source == output or 'auto' in (source, output):
        return ''
    text = f'Gamut: {PRIMARY_NAMES.get(source, source)} → {PRIMARY_NAMES.get(output, output)}'
    if passes is None:
        return text
    found = next((match[1] for match in map(_GAMUT_PASS.search, passes) if match), '')
    if found:
        return f'{text} · {found} mapping'
    if any('colorspace conversion' in name for name in passes):
        if gamut_exceeds(source, output):
            return f'{text} · matrix only · colours outside {PRIMARY_NAMES.get(output, output)} clip'
        return f'{text} · matrix only'
    return text


def refresh_text(display_fps, matched=None):
    """'120 Hz', '23.976 Hz (matched)' (to the video), or ''."""
    fps = _number(display_fps)
    if matched:
        return f'{matched} (matched)'
    return f'{fps:.3f}'.rstrip('0').rstrip('.') + ' Hz' if fps else ''


# About 85 characters fit across a TV at osd-font-size=28; 80 leaves a margin. Both players start
# mpv with OSD_FONT_SIZE (PlayerWindow.mpv_arguments).
OSD_FONT_SIZE = 28
WIDTH = 80


# A narrower window holds fewer: mpv scales the OSD with the window's height, so the line holds
# WIDTH characters at 16:9 and proportionally fewer at a narrower aspect, never below INFO_MIN_WIDTH.
INFO_MIN_WIDTH = 40


def info_width(osd_dimensions):
    """The characters a Playback info line holds in this window (osd-dimensions; WIDTH unknown)."""
    dims = osd_dimensions if isinstance(osd_dimensions, dict) else {}
    w, h = dims.get('w'), dims.get('h')
    if not (isinstance(w, (int, float)) and isinstance(h, (int, float))) or w <= 0 or h <= 0:
        return WIDTH
    return max(INFO_MIN_WIDTH, min(WIDTH, int(WIDTH * (w / h) / (16 / 9))))


# The same scaling makes the lines that fit the window's height the same in every window: INFO_ROWS at
# OSD_FONT_SIZE (with mpv's margins), more at a smaller size. Playback info shrinks to fit, to
# INFO_MIN_FONT at most.
INFO_ROWS = 24
INFO_MIN_FONT = 18


def info_layout(rows, osd_dimensions):
    """(lines, osd-font-size) of Playback info: ``rows`` fitted to the window's width (info_width) at
    OSD_FONT_SIZE when they fit its height too, else at the largest smaller size at which they do (a
    line holds more characters there), INFO_MIN_FONT at the least."""
    width = info_width(osd_dimensions)
    for size in range(OSD_FONT_SIZE, INFO_MIN_FONT - 1, -1):
        lines = [part for row in rows for part in fit(row, width * OSD_FONT_SIZE // size)]
        if len(lines) * size <= INFO_ROWS * OSD_FONT_SIZE:
            break
    return lines, size


# Playback info's Frames line: mpv's counters of the file playing, read with each refresh in one
# expand-text request (a counter mpv does not have now reads as ''), with whether display sync is
# active: mpv counts late (delayed) frames only then, so under audio sync its 0 says nothing.
FRAME_COUNTERS = ('frame-drop-count', 'decoder-frame-drop-count', 'vo-delayed-frame-count')
DISPLAY_SYNC = 'display-sync-active'
FRAME_COUNT_TEXT = '/'.join(f'${{{name}:}}' for name in (*FRAME_COUNTERS, DISPLAY_SYNC))


def frame_counts(text):
    """{counter: int} of an expand-text reply of FRAME_COUNT_TEXT (only the counters mpv gave), and
    DISPLAY_SYNC: True or False where mpv said."""
    counts = {}
    values = str(text).split('/')
    for name, value in zip(FRAME_COUNTERS, values):
        try:
            counts[name] = int(value)
        except ValueError:
            pass
    if len(values) > len(FRAME_COUNTERS) and values[len(FRAME_COUNTERS)] in ('yes', 'no'):
        counts[DISPLAY_SYNC] = values[len(FRAME_COUNTERS)] == 'yes'
    return counts


def gpu_ms_text(ms):
    return f'{ms:.2f}' if ms < 10 else f'{ms:.1f}'


def frames_line(counts, gpu_ms=None):
    """'Frames: 3 dropped (1 by the decoder) · 0 late · GPU 4.21 ms per frame': dropped by the
    renderer and the decoder (mpv's frame-drop-count and decoder-frame-drop-count), late
    (vo-delayed-frame-count, only while display sync is active: mpv counts them only then) and
    the GPU time of a rendered frame (Fit to this GPU's measure, PlayerWindow._info_gpu_ms).
    Only what is known; '' when nothing is."""
    parts = []
    output, decoder = counts.get('frame-drop-count'), counts.get('decoder-frame-drop-count')
    if output is not None or decoder is not None:
        dropped = (output or 0) + (decoder or 0)
        parts.append(f'{dropped} dropped' + (f' ({decoder} by the decoder)' if decoder else ''))
    late = counts.get('vo-delayed-frame-count')
    if late is not None and counts.get(DISPLAY_SYNC) is True:
        parts.append(f'{late} late')
    if gpu_ms is not None:
        parts.append(f'GPU {gpu_ms_text(gpu_ms)} ms per frame')
    return 'Frames: ' + ' · '.join(parts) if parts else ''


# The Playback log's record of dropped frames: while a video plays, the player reads mpv's counters with the
# position (DROPS_TEXT) and writes each rise as one line with its time in the video (drops_line), so a stutter
# seen in a film can be found in the log. A video's first DROPS_LINES rises are written; then one line says so.
DROPS_TEXT = FRAME_COUNT_TEXT + '/${=time-pos:}'
DROPS_LINES = 40
DROPS_MORE = 'Player: more dropped or late frames in this video are not written one by one'
DROPS_MARK = '; this video so far: '
# A line names the programs that came to the front shortly before it (win_window.front_changes, read by
# InfoMixin._drops_read): a full-screen picture is held for a refresh or more when another window takes the
# foreground from the player, and again when the player gets it back.
DROPS_FRONT_NAMES = 3
DROPS_FRONT_OWN = 'a window of the player'
DROPS_FRONT_OTHER = 'another program'


def program_text(name):
    """A program's file name as a log line holds it: a character that is not printable (a line or paragraph
    separator, a control character, half of a surrogate pair: Windows allows them in a file name) as '?', so the
    line stays one line and can be written."""
    return ''.join(ch if ch.isprintable() else '?' for ch in name)


def front_text(front, named=True):
    """', after example.exe, then a window of the player came to the front' for the windows that came to the
    front, oldest first, each (own, name): a window of the player, or another program by its file name
    (DROPS_FRONT_OTHER where Windows gave none, and for every other program with ``named`` False). A name
    twice in a row is said once, and only the latest DROPS_FRONT_NAMES are said; '' for none."""
    names = []
    for own, name in front:
        text = DROPS_FRONT_OWN if own else (program_text(name) if named and name else DROPS_FRONT_OTHER)
        if not names or names[-1] != text:
            names.append(text)
    return f', after {", then ".join(names[-DROPS_FRONT_NAMES:])} came to the front' if names else ''


def drops_read(text):
    """(counts, position) of an expand-text reply of DROPS_TEXT: the counts as frame_counts reads them, the
    position in seconds (None when mpv gave none)."""
    head, _, position = str(text).rpartition('/')
    try:
        at = float(position)
    except ValueError:
        at = None
    return frame_counts(head), at


def clock(seconds):
    """'1:06:12' (or '6:12' under an hour) of a position in seconds. config.clock_text says the same, but config
    is a player module and this one is core (tests/test_layers.py)."""
    whole = int(max(0.0, seconds))
    hours, rest = divmod(whole, 3600)
    return f'{hours}:{rest // 60:02d}:{rest % 60:02d}' if hours else f'{rest // 60}:{rest % 60:02d}'


def drops_line(before, after, position, front=(), named=True):
    """The Playback log's line for the frames dropped (by the renderer and the decoder) and late (only while
    display sync is active: mpv counts them only then) between two reads of the counters, with the video's
    totals so far; '' when none rose. A counter missing from either read counts nothing. ``front``: the
    windows that came to the front shortly before (front_text, with ``named``)."""
    def rise(name):
        if before.get(name) is None or after.get(name) is None:
            return 0
        return max(0, after[name] - before[name])
    output, decoder = rise('frame-drop-count'), rise('decoder-frame-drop-count')
    late = rise('vo-delayed-frame-count') if after.get(DISPLAY_SYNC) is True else 0
    if not (output or decoder or late):
        return ''
    parts = []
    if output or decoder:
        parts.append(f'{output + decoder} frame{"s" if output + decoder != 1 else ""} dropped'
                     + (f' ({decoder} by the decoder)' if decoder else ''))
    if late:
        parts.append(f'{late} late' if parts else f'{late} frame{"s" if late != 1 else ""} late')
    totals = [f'{(after.get("frame-drop-count") or 0) + (after.get("decoder-frame-drop-count") or 0)} dropped']
    if after.get(DISPLAY_SYNC) is True and after.get('vo-delayed-frame-count') is not None:
        totals.append(f'{after["vo-delayed-frame-count"]} late')
    where = f' at {clock(position)}' if position is not None else ''
    return f'Player: {" · ".join(parts)}{where}{front_text(front, named)}{DROPS_MARK}{" · ".join(totals)}'


def fit(line, width=WIDTH):
    """`line` as OSD lines of at most `width` characters: split at ' · ', a part
    longer than a line at its spaces; continuations are indented two steps
    deeper than the line itself."""
    if len(line) <= width:
        return [line]
    lead = line[:len(line) - len(line.lstrip(' '))]
    lines, current = [], lead

    def put(text, sep):
        nonlocal current
        if current.strip() and len(current) + len(sep) + len(text) <= width:
            current += sep + text
            return
        if current.strip():
            lines.append(current)
            current = lead + INDENT * 2
        if len(current) + len(text) <= width or ' ' not in text:
            current += text
            return
        for i, word in enumerate(text.split(' ')):
            put(word, ' ' if i else '')

    for i, part in enumerate(line[len(lead):].split(' · ')):
        put(part, ' · ' if i else '')
    return lines + [current]
