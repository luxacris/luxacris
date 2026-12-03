# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 The Lux Acris authors
"""mpv/libplacebo user-shader text for the restoration nets.

Feature maps live in two storage buffers shared by all passes (the luma chain
finishes before the chroma chain starts, so both chains reuse them); tiny dummy SAVE
textures chain the passes and set their dispatch sizes. Every hook is gated on the
plane size (luxacris.hook_gate: Vulkan Video's padded coded planes included; only the
picture, rca_w x rca_h, is processed). The CHROMA hook sees the merged 2-component
Cb/Cr texture and binds the restored luma plane as guidance (in the player, a copy
saved right after the luma chain, so a later LUMA hook that enlarges the plane cannot
change it). The strength is the dynamic parameter
rca_sigma: the luma codec-error RMS, in 8-bit codes, that the nets assume.

The player's pass text does not depend on the frame size: sizes come from the hooked
textures at run time and the feature buffers are sized for a bucket of frame sizes.
libplacebo compiles every pass on first use (Vulkan, the default: about 1.4 s;
Direct3D 11: about 30 s through FXC for the whole shader); mpv's shader cache then serves every video of that bit depth and
bucket, whatever its resolution or preset, as long as the hooked planes' format
and colours, the display's target and the GPU API are the same (luxacris/shader_warmup.py).
"""
import functools
import json
from pathlib import Path
import re
import struct

from . import glsl
from ..hook_gate import SHADER_LICENCE, exact_gate, plane_gate
from ..shader_write import made_for, with_header

NL = '\n'
WEIGHTS = Path(__file__).resolve().parent / 'weights'
# Round-to-nearest fp16 (hook outputs are stored as fp16; a plain store truncates).
F16 = ('#define F16(v) uintBitsToFloat((floatBitsToUint(v) + 0x1000u) & 0xFFFFE000u)' + NL +
       '#define F16V(v) vec4(F16((v).x), F16((v).y), F16((v).z), F16((v).w))' + NL)

# Strength (rca_sigma) per preset and transfer. PQ/HLG code values carry less
# codec error per code than SDR at the same bitrate, so they need a lower strength.
PRESETS = {
    'detail': {'sdr': 1.0, 'hdr': 0.4},        # high-quality sources: clean up, keep all texture
    'compressed': {'sdr': 3.0, 'hdr': 1.5},    # streaming / low-bitrate sources
}
# Feature-buffer buckets (by frame area); larger frames get exact-size buffers.
BUCKETS = ((1920, 1088), (4096, 2304))
LUMA_NET = 'luma'
CHROMA_NET = 'chroma'


def load_weights(name):
    return json.loads((WEIGHTS / f'{name}.json').read_text(encoding='utf-8'))


def code_scale(bits):
    """Codes per unit of HOOKED_raw * HOOKED_mul (libplacebo 16-bit containers for >8 bit)."""
    return 255.0 if bits == 8 else 65535.0 / (1 << (16 - bits))


def _s8(bits):
    return glsl.f(code_scale(bits) / (1 << (bits - 8)))   # units -> 8-bit-equivalent codes


# The picture inside the hooked plane (dynamic shaders): the plane may be the decoder's
# padded coded size (luxacris.hook_gate); rca_w x rca_h is the luma picture size.
PICTURE = 'ivec2(rca_w, rca_h)'


def glue(w, h, bits, dynamic=False):
    return F16 + NL.join([
        f'#define IMG min(ivec2(HOOKED_size), {PICTURE})' if dynamic else f'#define IMG ivec2({w}, {h})',
        f'#define S8 {_s8(bits)}',
        '#define LOADPIX(q) (texelFetch(HOOKED_raw, q, 0).x * HOOKED_mul * S8)',
        '#define STOREPIX(p, v) imageStore(out_image, p, F16V(vec4((v) / S8)))', ''])


def glue_c(cw, ch, w, h, bits, dynamic=False, guide='LUMA'):
    """guide: the texture holding the restored luma plane at the source size."""
    return F16 + NL.join([
        f'#define IMG min(ivec2(HOOKED_size), ({PICTURE} + 1) / 2)' if dynamic else f'#define IMG ivec2({cw}, {ch})',
        f'#define IMGY min(ivec2({guide}_size), {PICTURE})' if dynamic else f'#define IMGY ivec2({w}, {h})',
        f'#define S8 {_s8(bits)}',
        '#define LOADC(q) (texelFetch(HOOKED_raw, q, 0).xy * HOOKED_mul * S8)',
        f'#define LOADY(q) (texelFetch({guide}_raw, q, 0).x * {guide}_mul * S8)',
        '#define STOREC(p, v) imageStore(out_image, p, F16V(vec4((v) / S8, 0., 0.)))', ''])


def hookify(src):
    src = re.sub(r'layout\(local_size_x = \d+, local_size_y = \d+\) in;' + NL, '', src)
    return src.replace('void main()', 'void hook()')


MMA_TAG = ' mma'     # suffix of every pass name in the matrix-core variant (luxacris.app._variant_named)


def plane_hooks(d, w, h, glue_src, prefix='RCA', tag='Y', stage='LUMA', extra_bind=(), dynamic=False, unless='',
                mma=False, buffers=None):
    """unless: an RPN condition under which these hooks do not run (appended as '<cond> ! *').
    mma: the matrix-core passes (luxacris.rca.mma); their fp16 weight buffers are appended to
    `buffers` (lines for the shader's head), and every pass name ends in MMA_TAG, so a
    failure or a vo-passes entry says which variant it comes from."""
    if mma:
        if buffers is None:
            raise ValueError('plane_hooks(mma=True) needs a buffers list for the fp16 weight buffers')
        from . import mma as matrix
        passes, n, cells = matrix.plan(d, w, h, dynamic)
    else:
        passes, n, cells = glsl.plan(d, w, h, dynamic)
    when = (plane_gate(w, h) if dynamic else exact_gate(w, h)) + (f' {unless} ! *' if unless else '')
    out, prev = [], None
    blk = glsl.TW * d['r']
    for i, p in enumerate(passes):
        last = i == len(passes) - 1
        lines = [f'//!HOOK {stage}', f'//!DESC {prefix} {tag} {p["name"]}{MMA_TAG if mma else ""}', when, '//!BIND HOOKED',
                 f'//!BIND {prefix}_FA', f'//!BIND {prefix}_FB'] + [f'//!BIND {b}' for b in extra_bind]
        if prev:
            lines.append(f'//!BIND {prev}')
        src = p['src']
        if p.get('sbuf'):        # matrix-core weights: fp16, 8 per uvec4, in a storage buffer
            ws = f'WS_{tag}{p["name"]}'
            lines.append(f'//!BIND {prefix}_{tag}_S{i}')
            src = re.sub(r'\bWS\b', ws, src)
            raw = struct.pack(f'<{len(p["sbuf"])}{p.get("sfmt", "e")}', *p['sbuf'])    # fp16 ('e') or fp32 ('f')
            buffers += [f'//!BUFFER {prefix}_{tag}_S{i}', f'//!VAR uvec4 {ws}[{len(raw) // 16}]', '//!STORAGE',
                        raw.hex(), '']
        tx, ty = p.get('threads', (glsl.TW, glsl.TW))
        if last:
            bw, bh = p.get('block', (blk, blk))
            lines.append(f'//!COMPUTE {bw} {bh} {tx} {ty}')
        else:
            prev = f'{prefix}_{tag}_{i}'
            gx, gy = p['groups']
            lines += [f'//!SAVE {prev}', f'//!WIDTH {gx}', f'//!HEIGHT {gy}', '//!COMPONENTS 1',
                      f'//!COMPUTE 1 1 {tx} {ty}']
        out += lines + ['', hookify(glue_src + src), '']
    return out, n


def _cells(d, w, h):
    return -(-w // d['r']) * -(-h // d['r']) * d['C'] // 8


def buffer_size(d, dc, w, h):
    """Feature-buffer size (uvec4 count) for the larger plane chain of a w x h frame,
    rounded up to the smallest bucket that holds it."""
    def need(fw, fh):
        return max(_cells(d, fw, fh) if d is not None else 0,
                   _cells(dc, -(-fw // 2), -(-fh // 2)) if dc is not None else 0)
    n = need(w, h)
    return next((b for b in (need(bw, bh) for bw, bh in BUCKETS) if b >= n), n)


@functools.lru_cache(maxsize=64)
def feature_buffer(w, h, luma_only=False):
    """generate()'s feature-buffer size (uvec4 count) for a w x h frame."""
    return buffer_size(load_weights(LUMA_NET), None if luma_only else load_weights(CHROMA_NET), w, h)


def generate_nets(d, w, h, bits, prefix='RCA', sigma=1.5, dc=None, title=None, dynamic=False, luma_unless='',
                  mma=False):
    """Shader text for luma net weights d and chroma net weights dc (either may be None)
    on a 4:2:0 frame w x h. dynamic: size-independent pass text (see module doc).
    luma_unless: RPN condition under which the luma net does not run (the streaming doubler
    restores luma itself where it doubles); the guide copy and the chroma net still run.
    mma: the hidden and last layers on the GPU's matrix cores (luxacris.rca.mma; Vulkan with
    GL_KHR_cooperative_matrix only)."""
    wbufs = []
    hooks, n = (plane_hooks(d, w, h, glue(w, h, bits, dynamic), prefix, dynamic=dynamic, unless=luma_unless,
                            mma=mma, buffers=wbufs)
                if d is not None else ([], 0))
    if dc is not None:
        cw, ch = -(-w // 2), -(-h // 2)
        guide = 'LUMA'
        if dynamic:
            # The chroma net's guide is the restored luma at the source size. libplacebo hooks
            # the planes in order, so a later LUMA hook that enlarges the plane (Double,
            # luxacris.doubler) runs before every CHROMA hook: keep a copy taken right here.
            guide = f'{prefix}_GUIDE'
            hooks += ['//!HOOK LUMA', f'//!DESC {prefix} Y guide{MMA_TAG if mma else ""}',
                      plane_gate(w, h) if dynamic else exact_gate(w, h),
                      '//!BIND HOOKED', f'//!SAVE {guide}', '//!COMPONENTS 1', '',
                      'vec4 hook() { return HOOKED_texOff(0); }', '']
        ch_hooks, nc = plane_hooks(dc, cw, ch, glue_c(cw, ch, w, h, bits, dynamic, guide), prefix, 'C', 'CHROMA',
                                   (guide,), dynamic, mma=mma, buffers=wbufs)
        hooks += ch_hooks
        n = max(n, nc)
    if dynamic:
        n = buffer_size(d, dc, w, h)
    cond = [x for x in (d, dc) if x is not None and x.get('knots') is not None]
    head = [*SHADER_LICENCE, title or f'// Lux Acris Restore for {w}x{h}, {bits}-bit.']
    if cond:
        head += ['//!PARAM rca_sigma', '//!DESC Strength: luma codec-error RMS the net assumes (8-bit codes)',
                 '//!TYPE DYNAMIC float', '//!MINIMUM 0.0', f'//!MAXIMUM {glsl.f(cond[0]["knots"][-1])}',
                 repr(float(sigma)), '']
        hooks = [ln.replace('#define IMG ', '#define SIGMA rca_sigma' + NL + '#define IMG ', 1) for ln in hooks]
    head += wbufs
    if dynamic:     # the picture size (uniforms: the compiled passes stay size-independent)
        for name, value in (('rca_w', w), ('rca_h', h)):
            head += [f'//!PARAM {name}', f'//!DESC Picture {"width" if name == "rca_w" else "height"} (luma)',
                     '//!TYPE DYNAMIC int', '//!MINIMUM 1', '//!MAXIMUM 16384', str(int(value)), '']
    head += [f'//!BUFFER {prefix}_FA', f'//!VAR uvec4 FA[{n}]', '//!STORAGE', '',
             f'//!BUFFER {prefix}_FB', f'//!VAR uvec4 FB[{n}]', '//!STORAGE', '']
    return NL.join(head + hooks)


def generate(w, h, bits=8, sub=(2, 2), preset='detail', hdr=False, chroma=True, prefix='RCA', luma_unless='',
             mma=False):
    """Player shader: luma net, plus the chroma net for 4:2:0. luma_unless: see
    generate_nets (only //!WHEN changes: the GPU programs are the same). mma: the
    matrix-core variant (Vulkan with cooperative matrices; the same output up to fp16
    rounding)."""
    sigma = PRESETS[preset]['hdr' if hdr else 'sdr']
    dc = load_weights(CHROMA_NET) if chroma and tuple(sub) == (2, 2) else None
    title = (f'// Lux Acris Restore ({preset}, {"HDR" if hdr else "SDR"}) for {w}x{h} '
             f'{bits}-bit{" (matrix cores)" if mma else ""}; generated by luxacris.rca, see docs/plugins/restore.md.')
    text = generate_nets(load_weights(LUMA_NET), w, h, bits, prefix, sigma, dc, title, dynamic=True,
                         luma_unless=luma_unless, mma=mma)
    return with_header(text, 'Restore', made_for([(w, h)], bits, sub, 'hdr' if hdr else 'sdr'),
                       [('preset', preset, tuple(PRESETS))])
