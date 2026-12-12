# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 The Lux Acris authors
"""Sharpen, the adaptive sharpener for mpv/libplacebo (gpu-next): a compute hook at OUTPUT, or at
CONVERTED where libplacebo has that stage.

Integration for a player that controls mpv:

    trc = transfer(target_params)              # mpv's video-target-params (the output signal)
    strength, reason = choose(mode, trc, streamed, Source(quality, scale, doubled, restored, hdr))
    hdr = hdr_amount(trc, video_params.get('gamma'))   # a PQ source on a PQ output: the HDR amount
    path = shader_file(strength, trc, cache, hdr, stage)   # append to glsl-shaders, before an OUTPUT dither shader

Off (the switch, or a choice that cannot run) adds no shader at all (bit-exact passthrough);
the reason says why it is off. Nothing else is substituted. The hook works on the displayed
signal (sRGB/gamma on an SDR output, PQ on an HDR output), at output resolution, after every
scaler, the debander and the artifact remover, so it never sharpens what those removed and
behaves the same for upscaled, 1:1 and downscaled pictures.

Its stage (STAGES): OUTPUT, the displayed picture, runs at every picture mpv renders, so under
display sync at every refresh of a film frame. CONVERTED (libplacebo-0017) is the signal before
frame mixing and the frame's subtitles, and libplacebo's frame mixer keeps its result with the
frame: it runs once per frame. On a full-range output the two give the same picture; on a limited
one OUTPUT reads the signal in its limited codes (limited_output), so Sharpen stays there. Beside
Motion's forms for frames faster than the refreshes
Sharpen stays at OUTPUT, after them; beside its other forms it is at CONVERTED, before Motion, which
then moves the sharpened frames.

Method (docs/plugins/sharpen.md): luma-only unsharp mask with
  1. a 3x3 binomial detail band  D = Y - B(Y);
  2. soft coring  D^3 / (D^2 + T^2)  so noise, grain and one-code steps (banding, block edges)
     are not amplified (T in perceptual units: codes of 255 for SDR, scaled for PQ);
  3. a texture weight from the coherence of the structure tensor of the four 2x2-cell
     gradients inside the 3x3: edges and lines full, isotropic texture WTEX of it;
  4. a peak-aware soft limiter: pixels stay within their 3x3 min/max (no halos, no
     ringing), except line cores: pixels brighter or darker than both neighbours of an
     opposite pair, weighted by the coherence (oriented structure, not texture or noise).
     They may extend by up to OV of the local range, so thin lines gain contrast instead
     of only getting thinner. The limit is a smooth knee h*d/sqrt(h^2 + d^2), not a clip.
The luma change is added to R', G' and B' alike. One compute pass: an 18x18 luma tile per
16x16 pixels in shared memory (everything reads the 3x3 neighbourhood only); stores are rounded to nearest fp16 (a plain store truncates on
some GPUs). Like any OUTPUT or CONVERTED hook it makes libplacebo render the picture into an
rgba16f intermediate first (about a quarter of a 10-bit code of precision above half signal).
"""
import hashlib
from pathlib import Path
from typing import NamedTuple

from .shader_write import APACHE, COPYRIGHT, licence_line, made_for, with_header, write_once

__all__ = ['AUTO_STREAM', 'HDR_SCALE', 'PRESETS', 'QUALITIES', 'STAGES', 'STRENGTHS', 'Source', 'auto_local',
           'choose', 'generate', 'hdr_amount', 'limited_output', 'preset', 'shader_file', 'transfer']

# Header of the generated shader (Apache-2.0); the lines of hook_gate.SHADER_LICENCE.
LICENCE = f'{licence_line(APACHE)}\n// {COPYRIGHT}\n'
# Perceptual unit for the thresholds: 1/255 of an SDR signal. SDR content in a PQ output
# (203-nit white) changes about half as fast per step at mid grey, and native PQ video
# carries less noise per code, hence the PQ scale.
UNITS = {'sdr': 1.0 / 255.0, 'pq': 0.5 / 255.0, 'hlg': 0.8 / 255.0}
LUMA = {'sdr': (0.2126, 0.7152, 0.0722), 'pq': (0.2627, 0.6780, 0.0593), 'hlg': (0.2627, 0.6780, 0.0593)}
# Strength -> parameters (amount, core, wtex, ov, kappa), chosen by measurement.
PRESETS = {
    'low': {'amount': 1.0, 'core': 1.5, 'wtex': 0.5, 'ov': 0.25, 'kappa': 0.25},
    'medium': {'amount': 2.0, 'core': 1.5, 'wtex': 0.5, 'ov': 0.25, 'kappa': 0.25},
    'high': {'amount': 3.0, 'core': 1.5, 'wtex': 0.5, 'ov': 0.25, 'kappa': 0.25},
}
STRENGTHS = tuple(PRESETS)
# The HDR amount: a PQ source on a PQ output gets
# HDR_SCALE times each strength's amount. Picked on the tuning sets so that Medium costs on sharp PQ
# masters no more than it costs on sharp SDR masters, then judged once on the frozen evaluation set.
# Every other source and output keeps the presets as they are, byte for byte.
HDR_SCALE = 0.25
BLOCK = 16
HALO = 1
# The hook stages it runs at (module docstring): OUTPUT everywhere, CONVERTED once per frame where libplacebo has it.
STAGES = ('OUTPUT', 'CONVERTED')

_BODY = '''//!HOOK @STAGE@
//!BIND HOOKED
//!DESC luxacris sharpen (@NAME@)
//!COMPUTE @B@ @B@ @B@ @B@

// Adaptive luma sharpener: cored unsharp mask, coherence-weighted, peak-aware soft limit.
// Generated by luxacris/sharpen.py for a @TRC@ output signal.
#define F16(v) uintBitsToFloat((floatBitsToUint(v) + 0x1000u) & 0xFFFFE000u)
const float AMOUNT = @AMOUNT@, CORE2 = @CORE2@, WTEX = @WTEX@, OV = @OV@, KAPPA = @KAPPA@;
const vec3 LUMA = @LUMA@;
const int B = @B@, H = @H@, TS = @B@ + 2 * @H@;
shared float tile[TS * TS];

vec4 fetch(ivec2 q) {
    return texelFetch(HOOKED_raw, q, 0);
}

void hook() {
    ivec2 size = ivec2(HOOKED_size);
    ivec2 p = ivec2(gl_GlobalInvocationID.xy);
    ivec2 t = ivec2(gl_LocalInvocationID.xy) + H;
    int o = t.y * TS + t.x;
    // Keep the centre colour for the store. Padded threads replicate the frame edge.
    vec4 raw = fetch(min(p, size - 1));
    vec3 rgb = raw.rgb * HOOKED_mul;
    tile[o] = dot(rgb, LUMA);
    // Two side columns, then two full rows including the corners.
    int i = int(gl_LocalInvocationIndex);
    if (i < 2 * B + 2 * TS) {
        int j = i - 2 * B;
        ivec2 q = i < 2 * B ? ivec2((i / B) * (TS - 1), i % B + H)
                            : ivec2(j % TS, (j / TS) * (TS - 1));
        tile[q.y * TS + q.x] = dot(fetch(clamp(p - t + q, ivec2(0), size - 1)).rgb * HOOKED_mul, LUMA);
    }
    barrier();
    if (p.x >= size.x || p.y >= size.y)
        return;
#define T(dx, dy) tile[o + (dy) * TS + (dx)]
    float c = T(0, 0);
    float n = T(0, -1), s = T(0, 1), w = T(-1, 0), e = T(1, 0);
    float nw = T(-1, -1), ne = T(1, -1), sw = T(-1, 1), se = T(1, 1);
    float D = c - (4.0 * c + 2.0 * (n + s + w + e) + (nw + ne + sw + se)) * (1.0 / 16.0);
    float d = D * D * D / (D * D + CORE2 + 1e-20);
    // structure tensor of the four 2x2-cell gradients of the 3x3 (each x2)
    float ax = ne - n + e - c, ay = c - n + e - ne;
    float bx = n - nw + c - w, by = w - nw + c - n;
    float cx = c - w + s - sw, cy = sw - w + s - c;
    float ex = e - c + se - s, ey = s - c + se - e;
    float jxx = ax * ax + bx * bx + cx * cx + ex * ex;
    float jyy = ay * ay + by * by + cy * cy + ey * ey;
    float jxy = ax * ay + bx * by + cx * cy + ex * ey;
    float tr = jxx + jyy, df = jxx - jyy;
    float coh = (df * df + 4.0 * jxy * jxy) / (tr * tr + 1e-20);   // ((l1 - l2) / (l1 + l2))^2
    d *= AMOUNT * (WTEX + (1.0 - WTEX) * coh);
    float mxn = max(max(max(n, s), max(w, e)), max(max(nw, ne), max(sw, se)));
    float mnn = min(min(min(n, s), min(w, e)), min(min(nw, ne), min(sw, se)));
    float mx = max(mxn, c), mn = min(mnn, c), R = mx - mn;
    // how far the pixel is an extremum across some direction (a line core), where the
    // structure is oriented (not texture or noise)
    float ext;
    if (d > 0.0)
        ext = max(max(c - max(n, s), c - max(w, e)), max(c - max(nw, se), c - max(ne, sw)));
    else
        ext = max(max(min(n, s) - c, min(w, e) - c), max(min(nw, se) - c, min(ne, sw) - c));
    float lim = (d > 0.0 ? mx - c : c - mn) + OV * R * clamp(ext * coh / (KAPPA * R + 1e-6), 0.0, 1.0);
    d *= lim * inversesqrt(lim * lim + d * d + 1e-20);
    vec3 px = rgb + d;
    imageStore(out_image, p, vec4(F16(px.r), F16(px.g), F16(px.b), raw.a));
}
'''

# Auto: streams (soft, compressed web video) get this strength; a local file gets the strength measured
# for its class (Source, auto_local). A default only: Low/Medium/High apply to any source.
AUTO_STREAM = 'medium'
# A local file's quality class, as Restore's Auto reads it (luxacris.rca.auto): 'high' where it leaves the
# source alone (a high-quality rate, a remux, a lossless codec), 'detail' and 'compressed' its presets,
# 'unknown' while it has decided nothing.
QUALITIES = ('high', 'detail', 'compressed', 'unknown')


class Source(NamedTuple):
    """What Auto reads for a local file: its quality class (QUALITIES); the enlargement, shown size over
    source size on the smaller axis (None while not known); whether a Double model enlarges it; whether
    Restore runs; whether Sharpen runs at the HDR amount (hdr_amount)."""
    quality: str = 'unknown'
    scale: float | None = None
    doubled: bool = False
    restored: bool = False
    hdr: bool = False


def auto_local(source):
    """(strength or None, reason): Auto's strength for a local file (docs/plugins/sharpen.md, "Auto rule").
    Measured per class: on a high-quality master every strength costs fidelity, except Low on an SDR picture
    enlarged about 2× by Upscale; on Double's picture every strength costs more (Double restores the detail);
    a compressed source takes the strength whose added codec error is no more than Medium's on the detail
    class, a stream's."""
    scale = source.scale or 1.0
    enlarged = scale >= 1.25
    if source.quality in ('high', 'unknown'):
        known = 'high-quality source' if source.quality == 'high' else 'source quality not known'
        if not source.hdr and not source.doubled and 1.75 <= scale < 2.5:
            return 'low', f'{known}, enlarged about 2×'
        if source.doubled:
            return None, f'{known}, enlarged by Double'
        return None, f'{known}, left as mastered'
    if source.quality == 'detail' or not enlarged:
        return 'medium', 'compressed source' if source.quality == 'detail' else 'heavily compressed source'
    if source.hdr and source.restored:
        return 'high', 'heavily compressed source, with Restore'
    if not source.hdr and not source.restored and not source.doubled:
        return 'low', 'heavily compressed source, without Restore'
    return 'medium', 'heavily compressed source'


def transfer(target_params):
    """'pq', 'hlg' or 'sdr' from mpv's video-target-params (the output signal): SDR when not
    known yet (before the first frame). None for a linear-light output (scRGB): sharpening
    there would halo, and it is not done (the shader math expects a perceptual signal)."""
    gamma = str((target_params or {}).get('gamma') or '').lower()
    if gamma == 'linear':
        return None
    return gamma if gamma in ('pq', 'hlg') else 'sdr'


def choose(mode, trc, streamed, source=None):
    """(strength or None, reason) for a choice: 'auto' or a strength from STRENGTHS. None is
    off, with the reason shown to the user. Auto on a local file reads `source` (Source; None: nothing
    known yet)."""
    if trc is None:
        return None, 'linear-light output'
    if mode != 'auto':
        return str(mode).lower(), ''
    if streamed:
        return AUTO_STREAM, 'stream'
    return auto_local(source or Source())


def hdr_amount(trc, source_gamma):
    """Whether the HDR amount applies: a PQ source (mpv's video-params/gamma) shown on a PQ output
    (`trc`, from transfer()). SDR video on a PQ output, PQ video tone-mapped to an SDR output and
    HLG keep the presets' amounts: they have no measured truth."""
    return trc == 'pq' and str(source_gamma or '').lower() == 'pq'


def limited_output(target_params):
    """Whether mpv's video-target-params name a limited-range output (where OUTPUT and CONVERTED differ)."""
    return isinstance(target_params, dict) and target_params.get('colorlevels') == 'limited'


def preset(strength, hdr=False):
    """The strength's parameters; `hdr`: with the HDR amount (HDR_SCALE times the amount)."""
    p = dict(PRESETS[str(strength).lower()])
    if hdr:
        p['amount'] = round(p['amount'] * HDR_SCALE, 6)
    return p


def _f(v):
    return repr(float(v))


def generate(amount=2.0, core=1.5, wtex=0.5, ov=0.25, kappa=0.25, trc='sdr', name=None, stage='OUTPUT'):
    """Shader text for these parameters (thresholds in perceptual units of `trc`), hooked at `stage` (STAGES)."""
    if stage not in STAGES:
        raise ValueError(f'Sharpen hooks {" or ".join(STAGES)}, not {stage}')
    unit = UNITS[trc]
    tokens = {'@STAGE@': stage, '@NAME@': name or f'{amount:g}', '@TRC@': trc, '@B@': str(BLOCK),
              '@H@': str(HALO), '@AMOUNT@': _f(amount), '@CORE2@': _f((core * unit) ** 2), '@WTEX@': _f(wtex),
              '@OV@': _f(ov), '@KAPPA@': _f(kappa), '@LUMA@': 'vec3(%r, %r, %r)' % LUMA[trc]}
    text = LICENCE + _BODY
    for k, v in tokens.items():
        text = text.replace(k, v)
    strength = (name or '').removesuffix(' hdr')
    options = ([('strength', strength, STRENGTHS), ('hdr-amount', 'on' if name != strength else 'off', ('off', 'on'))]
               if strength in STRENGTHS else [])        # a name outside STRENGTHS has no option of its own
    return with_header(text, 'Sharpen', made_for(signal=trc), options)


def shader_file(strength, trc, directory, hdr=False, stage='OUTPUT'):
    """Write (once) and return the shader for a strength preset; the name carries a content hash.
    `hdr`: with the HDR amount (hdr_amount(); a PQ output only), named
    `sharpen-<strength>-pq-hdr-<sha12>.glsl`, pass `luxacris sharpen (<strength> hdr)`. Without it
    the shader is the preset's, unchanged. `stage` CONVERTED: hooked there, named
    `sharpen-<strength>-<trc>[-hdr]-converted-<sha12>.glsl` (the same passes)."""
    if hdr and trc != 'pq':
        raise ValueError(f'the HDR amount is for a PQ output, not {trc}')
    name = str(strength).lower()
    text = generate(trc=trc, name=f'{name} hdr' if hdr else name, stage=stage, **preset(strength, hdr))
    digest = hashlib.sha256(text.encode()).hexdigest()[:12]
    tags = ('-hdr' if hdr else '') + ('-converted' if stage == 'CONVERTED' else '')
    path = Path(directory) / f'sharpen-{name}-{trc}{tags}-{digest}.glsl'
    if not path.is_file():
        path.parent.mkdir(parents=True, exist_ok=True)
        write_once(path, text)
    return path
