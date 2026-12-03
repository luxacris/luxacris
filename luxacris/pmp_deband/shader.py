# SPDX-License-Identifier: GPL-3.0-only
# Copyright 2026 The Lux Acris authors
import re

from . import kernels
from ..hook_gate import exact_gate, plane_gate
from ..shader_write import made_for, neutral_names, plain, with_header

TITLE = '// Lux Acris Deband'
LICENCE = ('// SPDX-' 'License-Identifier: GPL-3.0-only\n'
           '// Copyright 2026 The Lux Acris authors\n'
           '// Source code: Lux Acris, see its LuxAcris-SOURCE-OFFER.txt')
VERSION = 2

_g6 = ('#define F16(v) uintBitsToFloat((floatBitsToUint(v) + 0x1000u) & 0xFFFFE000u)\n'
       '#define F16V(v) vec4(F16((v).x), F16((v).y), F16((v).z), F16((v).w))\n')
_g7 = '#define F16V(v) (v)\n'

PASS_PREFIX = 'PMP'
PW, PH = 'pmp_w', 'pmp_h'
BUCKETS = (((4096, 2304), (1920, 1080)),)

PRESETS = {
    'quality': {},
    'compressed': {'p5': 0.5, 'p0': (0.2, 0.4), 'p1': (0.75, 1.1)},
}

BUNDLE_SIZES = [(3840, 2160), (4096, 2160), (3840, 2076), (3840, 2080), (3840, 1920), (3840, 1644), (3840, 1608),
                (3840, 1606), (3840, 1600), (2560, 1440), (1920, 1080), (1920, 1040), (1920, 1038), (1920, 960),
                (1920, 816), (1920, 804), (1920, 802), (1920, 800), (1280, 720), (1280, 536)]


def _h3(f16, padded=False):
    return ((_g6 if f16 else _g7)
            + '#define LOADPIX(q) (texelFetch(HOOKED_raw, clamp(q, ivec2(0), IMG - 1), 0)[COMP_] * HOOKED_mul * SCALE)\n'
            + ('#define LOADRAW(q) (texelFetch(HOOKED_raw, q, 0)[COMP_] * HOOKED_mul * SCALE)\n' if padded else '')
            + '#define LOADPIX2(q) (texelFetch(HOOKED_raw, q, 0).rg * HOOKED_mul * SCALE)\n'
            '#define STOREOUT(p, o) imageStore(out_image, p, F16V(vec4((o) / SCALE)))\n'
            '#define STOREOUT2(p, o) { vec4 k_ = texelFetch(HOOKED_raw, p, 0) * HOOKED_mul; k_.rg = (o) / SCALE; '
            'imageStore(out_image, p, F16V(k_)); }\n')


def _h4(src):
    src = re.sub(r'layout\(local_size_x = \d+, local_size_y = \d+\) in;\n', '', src)
    return src.replace('void main()', 'void hook()')


def code_scale(bits):
    return 255.0 if bits == 8 else 65535.0 / (1 << (16 - bits))


def resolve(params, bits):
    p = dict(kernels.DEFAULTS, **(params or {}))
    s = 2.0 ** ((bits - 8) * float(p.pop('p5', 0)))
    p['p0'] = tuple(v * s * s for v in p['p0'])
    p['p1'] = tuple(v * s for v in p['p1'])
    p['p2'] = tuple(v * s for v in p['p2'])
    p['p3'] = p['p3'] * s
    return p


def preset_params(preset='quality', params=None):
    return dict(PRESETS[preset], **(params or {}))


def _h1(hook, tag, w, h, nc, scale, params, f16, prefix, buffers, exact=False, q=None):
    if q:
        passes, _ = kernels._k11(w, h, nc, scale, params, q)
    else:
        passes, _ = kernels.plan(w, h, nc, scale, params, padded=not exact)
    when = exact_gate(w, h) if exact else plane_gate(w, h)
    glue = _h3(f16, not exact)
    out, prev = [], None
    for i, p in enumerate(passes):
        last = i == len(passes) - 1
        lines = [f'//!HOOK {hook}', f'//!DESC {prefix} {tag} {i + 1}', when, '//!BIND HOOKED',
                 f'//!BIND {buffers}_B0', f'//!BIND {buffers}_B1']
        if prev:
            lines.append(f'//!BIND {prev}')
        tw, th = p['threads']
        if last:
            bw, bh = p['block']
            lines.append(f'//!COMPUTE {bw} {bh} {tw} {th}')
        else:
            prev = f'{prefix}_{tag}_{i}'
            gx, gy = p['groups']
            lines += [f'//!SAVE {prev}', f'//!WIDTH {gx}', f'//!HEIGHT {gy}', '//!COMPONENTS 1',
                      f'//!COMPUTE 1 1 {tw} {th}']
        out += lines + ['', _h4(glue + p['src']), '']
    return out


def _h8(w, h, sub, chroma):
    def u(w, h, nc):
        g = kernels.geometry(w, h)
        a, b = g['grid'][kernels.STOP]
        return 3 * nc * g['n0'], nc * (g['n0'] + a * b)
    c4, f4 = u(w, h, 1)
    if chroma:
        c, f = u(-(-w // sub[0]), -(-h // sub[1]), 2)
        c4, f4 = max(c4, c), max(f4, f)
    return c4, f4


def _h9(w, h, sub, chroma):
    c4, f4 = _h8(w, h, sub, chroma)
    for a, b in BUCKETS:
        c, f = _h8(*a, sub, chroma)
        if c4 <= c:
            return c, f, b
    return c4, f4, (w, h)


def class_size(w, h, sub=(2, 2)):
    return _h9(w, h, sub, True)[2]


def _h10(w, h):
    out = []
    for name, v in ((PW, w), (PH, h)):
        out += [f'//!PARAM {name}', '//!TYPE DYNAMIC int', f'//!MINIMUM {v}', f'//!MAXIMUM {v}', str(v), '']
    return out


def _h2(w, h, bits, sub, preset, params, chroma, f16, prefix, buffers, exact=False):
    scale = code_scale(bits)
    py = resolve(preset_params(preset, params), bits)
    q = None if exact else (PW, PH)
    yl = _h1('LUMA', 'Y', w, h, 1, scale, py, f16, prefix, buffers, exact, q)
    cl = []
    if chroma:
        cw, ch = -(-w // sub[0]), -(-h // sub[1])
        qc = q and (f'{-(-kernels._S(PW) // sub[0])}', f'{-(-kernels._S(PH) // sub[1])}')
        cl = _h1('CHROMA', 'C', cw, ch, 2, scale, py, f16, prefix, buffers, exact, qc)
    return yl + cl, *_h8(w, h, sub, chroma), py


def _buffers(name, c4, f4):
    return [f'//!BUFFER {name}_B0', f'//!VAR vec4 Q59[{c4}]', '//!STORAGE', '',
            f'//!BUFFER {name}_B1', f'//!VAR vec4 Q60[{f4}]', '//!STORAGE', '']


def _h7(lines, readable, made, preset):
    body = '\n'.join(lines)
    return with_header('\n'.join([TITLE, LICENCE, '', body if readable else neutral_names(plain(body))]), 'Deband', made,
                       [('preset', preset, tuple(PRESETS))], VERSION)


def generate(w, h, bits=8, sub=(2, 2), preset='quality', params=None, chroma=True, f16=True, prefix=PASS_PREFIX,
             exact=False, readable=False):
    hooks, c4, f4, _ = _h2(w, h, bits, sub, preset, params, chroma, f16, prefix, prefix, exact)
    hd = []
    if not exact:
        c4, f4, _ = _h9(w, h, sub, chroma)
        hd = _h10(w, h)
    return _h7(hd + _buffers(prefix, c4, f4) + hooks, readable, made_for([(w, h)], bits, sub), preset)


def bundle(sizes=BUNDLE_SIZES, bits=8, sub=(2, 2), preset='quality', params=None, f16=True, readable=False):
    parts, c4, f4 = [], 0, 0
    for w, h in sizes:
        hooks, c, f, _ = _h2(w, h, bits, sub, preset, params, True, f16, f'{PASS_PREFIX}{w}x{h}', PASS_PREFIX, exact=True)
        parts += hooks
        c4, f4 = max(c4, c), max(f4, f)
    return _h7(_buffers(PASS_PREFIX, c4, f4) + parts, readable, made_for(sizes, bits, sub), preset)

