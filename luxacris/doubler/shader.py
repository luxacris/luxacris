# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 The Lux Acris authors
"""mpv/libplacebo user-shader text for the luma doublers.

Every pass hooks LUMA. The intermediate passes chain through tiny dummy SAVE textures
(which also set their dispatch sizes) and two storage buffers; the last pass writes the
doubled LUMA plane. Every hook is gated on the source size (planes up to hook_gate.PAD - 1 larger:
below) and on the picture shown
(after a crop) being enlarged by more than ACTIVATE on both axes, so the doubler never runs for a
picture shown at its own size, smaller, or enlarged by ACTIVATE or less (there the player's
scaling policy has Upscale enlarge: docs/plugins/double.md, "The choice and when it runs").

Vulkan Video hands LUMA over at the decoder's coded size (H.264 1080p: 1920x1088; see
luxacris.hook_gate). The hooks run on any plane from the picture size up to hook_gate.PAD larger
and double only the picture, dbl_w x dbl_h: reads are clamped to it, and the output is twice
the plane, so libplacebo's crop (the picture) maps exactly onto the doubled picture. The rows
and columns past it repeat the picture's edge, which is what a scaler sampling past the crop
reads.

The pass text does not depend on the frame size (sizes come from HOOKED_size and the dynamic
picture-size parameters at run time) and the feature buffers are sized per bucket, so libplacebo's shader cache serves every
video of a bucket and bit depth once a program has been compiled (D3D11 compiles through
FXC on first use; luxacris/shader_warmup.py does that in the background, as for RCA).
"""
import json
import re
import struct
from pathlib import Path

from ..hook_gate import SHADER_LICENCE, plane_gate
from ..rca.shader import F16, code_scale
from ..rca.glsl import f
from . import glsl

NL = '\n'
WEIGHTS = Path(__file__).resolve().parent / 'weights'
# The scaling policy (docs/plugins/double.md): Double runs above 1.6x, Upscale at or below it.
ACTIVATE = 1.6
# Feature-buffer buckets by source size; larger sources get exact-size buffers.
BUCKETS = ((1280, 720), (1920, 1088), (2560, 1440))


def load_weights(name):
    return json.loads((WEIGHTS / f'{name}.json').read_text(encoding='utf-8'))


def glue(bits):
    s8 = f(code_scale(bits) / (1 << (bits - 8)))   # texture units -> 8-bit-equivalent codes
    return F16 + NL.join([
        '#define IMG min(ivec2(HOOKED_size), ivec2(dbl_w, dbl_h))',   # the picture inside a padded plane
        '#define OUTC ivec2(HOOKED_size)',                            # cells the last pass writes
        f'#define S8 {s8}',
        '#define LOADPIX(q) (texelFetch(HOOKED_raw, q, 0).x * HOOKED_mul * S8)',
        '#define STOREPIX(p, v) imageStore(out_image, p, F16V(vec4((v) / S8)))', ''])


def hookify(src):
    import re
    src = re.sub(r'layout\(local_size_x = \d+, local_size_y = \d+\) in;' + NL, '', src)
    return src.replace('void main()', 'void hook()')


def buffer_size(d, w, h, ch=None):
    ch = glsl.buffer_channels(d)[0] if ch is None else ch
    n = w * h * ch // 8
    return next((b for b in (bw * bh * ch // 8 for bw, bh in BUCKETS) if b >= n), n)


MMA_STATE = glsl.MMA_STATE
MMA_TAG = ' mma'     # suffix of every pass name in the matrix-core variant (mma=True), so a failure
                    # or a vo-passes entry says which variant it comes from (luxacris.app._variant_named)


def plan(d, w, h, mma=None, gate_last_in=glsl.KEEP):
    """glsl.plan with the hidden layers on the matrix cores (mma=True: Vulkan with
    VK_KHR_cooperative_matrix) or scalar (False); None keeps glsl's current settings.
    gate_last_in: glsl.GATE_LAST_IN for this plan (glsl.KEEP: the current one).
    Thread-safe: the variant is an argument, and glsl holds its lock while it applies it."""
    return glsl.plan(d, w, h, mma, gate_last_in)


def runs_when(activate=ACTIVATE):
    """The doubler's run condition in a LUMA hook's //!WHEN (RPN): both axes of the shown picture
    grow by more than `activate` against the source picture shown, after a crop (NATIVE_CROPPED; a
    crop does not shrink HOOKED, the whole plane). libplacebo gives OUTPUT and NATIVE_CROPPED in the
    source's orientation, on Vulkan and Direct3D 11 alike (tests/test_doubler_rescale_gpu.py). RCA's
    luma hooks use its negation while the streaming model restores and doubles
    (luxacris.rca.shader_file(luma_unless=...)), so luma is restored once."""
    return f'OUTPUT.w NATIVE_CROPPED.w {activate} * > OUTPUT.h NATIVE_CROPPED.h {activate} * > *'


def generate_net(d, w, h, bits, prefix='DBL', sigma=None, title=None, activate=ACTIVATE, mma=None,
                 gate_last_in=glsl.KEEP):
    """Shader text doubling the luma of a w x h source with net weights d (bucketed buffers).
    mma, gate_last_in: see plan(); with mma=True every pass name ends in MMA_TAG."""
    passes, _ = plan(d, w, h, mma, gate_last_in)
    when = f'{plane_gate(w, h)} {runs_when(activate)} *'      # the picture's plane, padded or not
    gl = glue(bits)
    fc = glsl.buffer_channels(d)[1]
    if d.get('knots') is not None:
        gl = '#define SIGMA dbl_sigma' + NL + gl
    out, prev = [], None
    for i, p in enumerate(passes):
        last = i == len(passes) - 1
        lines = ['//!HOOK LUMA', f'//!DESC {prefix} {p["name"]}{MMA_TAG if mma else ""}', when, '//!BIND HOOKED',
                 f'//!BIND {prefix}_FA', f'//!BIND {prefix}_FB'] + ([f'//!BIND {prefix}_FC'] if fc else [])
        if prev:
            lines.append(f'//!BIND {prev}')
        if p.get('wbuf'):
            lines.append(f'//!BIND {prefix}_W{i}')
        if p.get('sbuf'):
            lines.append(f'//!BIND {prefix}_S{i}')
        if last:
            lines += ['//!WIDTH HOOKED.w 2 *', '//!HEIGHT HOOKED.h 2 *', f'//!COMPUTE {2 * glsl.TW} {2 * glsl.TW} {glsl.TW} {glsl.TW}']
        else:
            prev = f'{prefix}_{i}'
            gx, gy = p['groups']
            tx, ty = p.get('threads', (glsl.TW, glsl.TW))
            lines += [f'//!SAVE {prev}', f'//!WIDTH {gx}', f'//!HEIGHT {gy}', '//!COMPONENTS 1',
                      f'//!COMPUTE 1 1 {tx} {ty}']
        body = re.sub(r'\bWS\b', f'WS_{p["name"]}', p['src']) if p.get('sbuf') else p['src']
        if last:    # cover the whole (padded) plane; past the picture the clamped reads repeat its edge
            body = body.replace('lessThan(cell, CELLS)', 'lessThan(cell, OUTC)').replace(
                'greaterThanEqual(cell, CELLS)', 'greaterThanEqual(cell, OUTC)')
        out += lines + ['', hookify(gl + body), '']
    n = buffer_size(d, w, h)
    head = [*SHADER_LICENCE, title or f'// Lux Acris Double for {w}x{h} {bits}-bit.']
    if d.get('knots') is not None:
        head += ['//!PARAM dbl_sigma', '//!DESC Strength: codec-error RMS of the source the net assumes (8-bit codes)',
                 '//!TYPE DYNAMIC float', '//!MINIMUM 0.0', f'//!MAXIMUM {f(d["knots"][-1])}',
                 repr(float(1.0 if sigma is None else sigma)), '']
    for name, value in (('dbl_w', w), ('dbl_h', h)):
        head += [f'//!PARAM {name}', f'//!DESC Picture {"width" if name == "dbl_w" else "height"} (luma)',
                 '//!TYPE DYNAMIC int', '//!MINIMUM 1', '//!MAXIMUM 16384', str(int(value)), '']
    for i, p in enumerate(passes):
        if p.get('wbuf'):        # weights in a uniform block (std140: mat4 = 16 floats, column-major)
            wb = p['wbuf']
            assert len(wb) * 4 <= 65536, 'uniform block above 64 KB'
            head += [f'//!BUFFER {prefix}_W{i}', f'//!VAR mat4 WM_{p["name"]}[{len(wb) // 16}]',
                     struct.pack(f'<{len(wb)}f', *wb).hex(), '']
    for i, p in enumerate(passes):
        if p.get('sbuf'):        # matrix-core weights: fp16, 8 per uvec4, in a storage buffer
            raw = struct.pack(f'<{len(p["sbuf"])}e', *p['sbuf'])
            head += [f'//!BUFFER {prefix}_S{i}', f'//!VAR uvec4 WS_{p["name"]}[{len(raw) // 16}]', '//!STORAGE',
                     raw.hex(), '']
    head += [f'//!BUFFER {prefix}_FA', f'//!VAR uvec4 FA[{n}]', '//!STORAGE', '',
             f'//!BUFFER {prefix}_FB', f'//!VAR uvec4 FB[{n}]', '//!STORAGE', '']
    if fc:
        head += [f'//!BUFFER {prefix}_FC', f'//!VAR uvec4 FC[{buffer_size(d, w, h, fc)}]', '//!STORAGE', '']
    return NL.join(head + out)
