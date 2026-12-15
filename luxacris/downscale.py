# SPDX-License-Identifier: GPL-3.0-only
# Copyright 2026 The Lux Acris authors
import hashlib
import math
from pathlib import Path
import struct

from .shader_write import made_for, neutral_names, plain, with_header, write_once

__all__ = ['DESIGN', 'TRANSFERS', 'VERSION', 'generate', 'shader_file', 't0', 'transfer']

TITLE = '// Lux Acris Downscale'
LICENCE = ('// SPDX-' 'License-Identifier: GPL-3.0-only\n'
           '// Copyright 2026 The Lux Acris authors\n'
           '// Source code: Lux Acris, see its LuxAcris-SOURCE-OFFER.txt')
VERSION = 1
DESIGN = {'p0': 1.0, 'p1': 0.3, 'p2': 0.1, 'p3': 4.0, 'p4': 3.0}
A5 = 1.0
A6 = 4096
R_MIN = 0.1429
_B = ((0.4999, 1.0, 2.01), (0.2499, 0.4999, 4.01), (R_MIN, 0.2499, 7.0))
TW, TR = 32, 8

TRANSFERS = {'srgb': ('srgb', 2.4), 'bt.1886': ('gamma', 2.4), 'gamma1.8': ('gamma', 1.8),
             'gamma2.0': ('gamma', 2.0), 'gamma2.2': ('gamma', 2.2), 'gamma2.4': ('gamma', 2.4),
             'gamma2.6': ('gamma', 2.6), 'gamma2.8': ('gamma', 2.8), 'linear': ('gamma', 1.0),
             'pq': ('pq', 1.0), 'hlg': ('hlg', 1.0), 'prophoto': ('prophoto', 1.8), 'st428': ('st428', 2.6),
             'v-log': ('v-log', 1.0), 's-log1': ('s-log1', 1.0), 's-log2': ('s-log2', 1.0), 'scrgb': ('scrgb', 1.0)}
TRC_ID = {'srgb': 0, 'gamma': 1, 'pq': 2, 'hlg': 3}


def _b0(z):
    s = t = 1.0
    k = 0
    while t > 1e-17 * s:
        k += 1
        t *= (z / (2 * k)) ** 2
        s += t
    return s


def _b1(x, q0, d):
    if abs(x) < 1e-9:
        return 2 * q0
    u = math.sin(2 * math.pi * q0 * x) / (math.pi * x)
    q = 2 * d * x
    if abs(abs(q) - 1) < 1e-7:
        return u * math.pi / 4
    return u * math.cos(math.pi * d * x) / (1 - q * q)


def t0(x, p0=DESIGN['p0'], p1=DESIGN['p1'], p2=DESIGN['p2'], p3=DESIGN['p3'], p4=DESIGN['p4']):
    ax = abs(x)
    if ax >= p3:
        return 0.0
    q0, d, e = p0 / 2, p1 / 2, 1e-3
    h = _b1(ax, q0, d)
    h2 = (_b1(ax + e, q0, d) - 2 * h + _b1(ax - e, q0, d)) / (e * e)
    t = ax / p3
    return (h - p2 / math.pi ** 2 * h2) * _b0(p4 * math.sqrt(1 - t * t)) / _b0(p4)


def transfer(video_params):
    p = video_params or {}
    if not p:
        return 'bt.1886'
    name = p.get('gamma')
    return name if name in TRANSFERS else None


_G6 = r'''
#define R         @R@
#define A5       @A5@
#define A6     @A6@.0
#define A7       @A7@
#define A8     @A8@
#define A9 @A9@

'''
_G7 = r'''vec3 A14(vec3 v)
{
    v = clamp(v, 0.0, 1.0);
#if A7 == 0
    return mix(v / 12.92, pow((v + 0.055) / 1.055, vec3(2.4)), greaterThan(v, vec3(0.04045)));
#elif A7 == 1
    return pow(v, vec3(A8));
#elif A7 == 2
    vec3 p = pow(v, vec3(1.0 / 78.84375));
    return pow(max(p - 0.8359375, 0.0) / (18.8515625 - 18.6875 * p), vec3(1.0 / 0.1593017578125));
#else
    return mix(v * v / 3.0, (exp((v - 0.55991073) / 0.17883277) + 0.28466892) / 12.0, greaterThan(v, vec3(0.5)));
#endif
}

vec3 A15(vec3 v)
{
    v = max(v, 0.0);
#if A7 == 0
    return mix(v * 12.92, 1.055 * pow(v, vec3(1.0 / 2.4)) - 0.055, greaterThan(v, vec3(0.0031308)));
#elif A7 == 1
    return pow(v, vec3(1.0 / A8));
#elif A7 == 2
    vec3 p = pow(v, vec3(0.1593017578125));
    return pow((0.8359375 + 18.8515625 * p) / (1.0 + 18.6875 * p), vec3(78.84375));
#else
    return mix(sqrt(3.0 * v), 0.17883277 * log(max(12.0 * v - 0.28466892, 1e-6)) + 0.55991073,
               greaterThan(v, vec3(1.0 / 12.0)));
#endif
}

'''
_G8 = r'''float A16(float d)
{
    float t = abs(d) * ((A6 - 1.0) / R);
    if (t >= A6 - 1.0)
        return 0.0;
    int i = int(t);
    return mix(texelFetch(LUXACRIS_X2, i, 0).x, texelFetch(LUXACRIS_X2, i + 1, 0).x, t - float(i));
}
'''
_G0 = _G6 + _G7 + _G8
_G9 = {k: f'vec3 A14(vec3 v)\n{{\n{a}\n}}\n\nvec3 A15(vec3 v)\n{{\n{b}\n}}\n\n' for k, (a, b) in {
    'prophoto': ('''    v = max(v, 0.0);
    return mix(v / 16.0, pow(v, vec3(1.8)), greaterThan(v, vec3(0.03125)));''',
                 '''    v = max(v, 0.0);
    return mix(v * 16.0, pow(v, vec3(1.0 / 1.8)), greaterThan(v, vec3(0.001953125)));'''),
    'st428': ('''    v = max(v, 0.0);
    return pow(v, vec3(2.6)) * (52.37 / 48.0);''',
              '''    v = max(v, 0.0);
    return pow(v * (48.0 / 52.37), vec3(1.0 / 2.6));'''),
    'v-log': ('''    v = max(v, 0.0);
    return mix((v - 0.125) / 5.6, exp((v - 0.598206) * (2.302585093 / 0.241514)) - 0.00873,
               greaterThanEqual(v, vec3(0.181)));''',
              '''    v = max(v, -0.125 / 5.6);
    return mix(5.6 * v + 0.125, (0.241514 * 0.4342944819) * log(max(v + 0.00873, 1e-6)) + 0.598206,
               greaterThanEqual(v, vec3(0.01)));'''),
    's-log1': ('''    v = max(v, 0.0);
    return exp((v - 0.646596) * (2.302585093 / 0.432699)) - 0.037584;''',
               '''    v = max(v, -0.005545814);
    return (0.432699 * 0.4342944819) * log(max(v + 0.037584, 1e-6)) + 0.646596;'''),
    's-log2': ('''    v = max(v, 0.0);
    return mix((v - 0.030001) / 3.538813,
               (exp((v - 0.646596) * (2.302585093 / 0.432699)) - 0.037584) * (219.0 / 155.0),
               greaterThanEqual(v, vec3(0.030001)));''',
               '''    v = max(v, -0.030001 / 3.538813);
    return mix(3.538813 * v + 0.030001,
               (0.432699 * 0.4342944819) * log(max((155.0 / 219.0) * v + 0.037584, 1e-6)) + 0.646596,
               greaterThanEqual(v, vec3(0.0)));'''),
    'scrgb': ('    return v;', '    return v;'),
}.items()}


def _b3(t):
    a = ''.join('\n        {' + t.replace('@K@', f'(k + {i})') + '\n        }' for i in range(4))
    return ('    int k = 0;\n    for (; k + 4 <= nt; k += 4) {' + a +
            '\n    }\n    for (; k < nt; k++) {' + t.replace('@K@', 'k') + '\n    }')


_G1 = r'''
#define TW 32
#define TR 8
#define A10 @A10@
#define A11 @A11@
#define A12 @A12@
#define A13 @A13@
shared uvec2 A17[TR * A10];
shared float A18[TW * A11];

void hook()
{
    ivec2 isz = ivec2(HOOKED_size);
    ivec2 osz = imageSize(out_image);
    float sx = HOOKED_size.x / float(osz.x);
    float rx = float(osz.x) / HOOKED_size.x;
    ivec2 base = ivec2(gl_WorkGroupID.xy) * ivec2(TW, TR);
    int tx = int(gl_LocalInvocationID.x), ty = int(gl_LocalInvocationID.y);
    int x0 = int(floor((float(base.x) + 0.5) * sx - 0.5 - R * sx));
    int iw = min(int(ceil((float(base.x + TW) - 0.5) * sx - 0.5 + R * sx)) - x0 + 1, A10);
    float cx = (float(base.x + tx) + 0.5) * sx - 0.5;
    int i0 = int(ceil(cx - R * sx - 1e-4));
    int nt = min(int(floor(cx + R * sx + 1e-4)) - i0 + 1, A11);

    int A26 = min(base.y + ty, isz.y - 1);
    vec3 src[A12];
    for (int j = 0; j < A12; j++)
        src[j] = texelFetch(HOOKED_raw, ivec2(clamp(x0 + tx + j * TW, 0, isz.x - 1), A26), 0).rgb;
    float A19[A13];
    for (int j = 0; j < A13; j++) {
        int k = ty + j * TR;
        A19[j] = k < nt ? A16((float(i0 + k) - cx) * rx) : 0.0;
    }
    for (int j = 0; j < A13; j++) {
        int k = ty + j * TR;
        if (k < A11)
            A18[tx * A11 + k] = A19[j];
    }
    for (int j = 0; j < A12; j++) {
        int cc = tx + j * TW;
        if (cc < iw) {
            vec3 v = A14(HOOKED_mul * src[j]) * A9;
            A17[ty * A10 + cc] = uvec2(packHalf2x16(v.rg), packHalf2x16(vec2(v.b, 0.0)));
        }
    }
    barrier();

    vec3 A21 = vec3(0.0);
    float ws = 0.0;
    int t0 = ty * A10 + (i0 - x0);
''' + _b3(r'''
        float w = A18[tx * A11 + @K@];
        uvec2 q = A17[t0 + @K@];
        A21 += w * vec3(unpackHalf2x16(q.x), unpackHalf2x16(q.y).x);
        ws += w;''') + r'''
    ivec2 o = base + ivec2(tx, ty);
    if (o.x < osz.x && o.y < osz.y)
        imageStore(out_image, o, vec4(A21 / ws, 1.0));
}
'''

_G11 = r'''            vec4 r4 = textureGather(HOOKED_raw, uv, 0);
            vec4 g4 = textureGather(HOOKED_raw, uv, 1);
            vec4 b4 = textureGather(HOOKED_raw, uv, 2);
            lo = min(lo, vec3(A24(r4), A24(g4), A24(b4)));
            hi = max(hi, vec3(A25(r4), A25(g4), A25(b4)));
'''

_G2 = r'''
#define TW 32
#define TH 8
#define A11 @A11@
shared float A20[TH * A11];

float A24(vec4 v) { return min(min(v.x, v.y), min(v.z, v.w)); }
float A25(vec4 v) { return max(max(v.x, v.y), max(v.z, v.w)); }

void hook()
{
    int ih = int(HOOKED_size.y);
    ivec2 osz = imageSize(out_image);
    vec2 s = HOOKED_size / vec2(osz);
    float ry = float(osz.y) / HOOKED_size.y;
    ivec2 base = ivec2(gl_WorkGroupID.xy) * ivec2(TW, TH);
    int tx = int(gl_LocalInvocationID.x), ty = int(gl_LocalInvocationID.y);
    ivec2 o = base + ivec2(tx, ty);

    float cy = (float(o.y) + 0.5) * s.y - 0.5;
    int j0 = int(ceil(cy - R * s.y - 1e-4));
    int nt = min(int(floor(cy + R * s.y + 1e-4)) - j0 + 1, A11);
    for (int k = tx; k < nt; k += TW)
        A20[ty * A11 + k] = A16((float(j0 + k) - cy) * ry);
    barrier();
    if (o.x >= osz.x || o.y >= osz.y)
        return;

    vec3 A21 = vec3(0.0);
    float ws = 0.0;
    for (int k = 0; k < nt; k++) {
        float w = A20[ty * A11 + k];
        A21 += w * LUXACRIS_X1_mul * texelFetch(LUXACRIS_X1_raw, ivec2(o.x, clamp(j0 + k, 0, ih - 1)), 0).rgb;
        ws += w;
    }
    vec3 A22 = A21 / (ws * A9);

    float cx = (float(o.x) + 0.5) * s.x - 0.5;
    vec2 A23 = A5 * s + 1e-4;
    int ax0 = int(ceil(cx - A23.x)), ax1 = int(floor(cx + A23.x));
    int ay0 = int(ceil(cy - A23.y)), ay1 = int(floor(cy + A23.y));
    vec3 lo = vec3(1e9), hi = vec3(-1e9);
    for (int yb = ay0; yb <= ay1; yb += 2) {
        int yq = min(yb, ay1 - 1);
        for (int xb = ax0; xb <= ax1; xb += 2) {
            vec2 uv = (vec2(min(xb, ax1 - 1), yq) + 1.0) * HOOKED_pt;
''' + _G11 + r'''        }
    }
    A22 = clamp(A22, A14(HOOKED_mul * lo), A14(HOOKED_mul * hi));
    imageStore(out_image, o, vec4(A15(A22), 1.0));
}
'''

_G12 = (_G2.replace('void hook()', r'''shared vec3 A27[(TW + 1) * (TH + 1)];
shared vec3 A28[(TW + 1) * (TH + 1)];

ivec2 A29(ivec2 p, vec2 s)
{
    precise vec2 c = (vec2(p - 1) + 0.5) * s - 0.5;
    return ivec2(ceil(c - 1e-4));
}
ivec2 A30(ivec2 p, vec2 s)
{
    precise vec2 c = (vec2(p) + 0.5) * s - 0.5;
    return ivec2(floor(c + 1e-4));
}

void hook()''').replace('    barrier();', r'''    bool A31 = all(greaterThanEqual(s, vec2(2.0)));
    if (A31) {
        for (int i = ty * TW + tx; i < (TW + 1) * (TH + 1); i += TW * TH) {
            ivec2 p = base + ivec2(i % (TW + 1), i / (TW + 1));
            ivec2 a = A29(p, s), b = A30(p, s) - a + 1;
            vec3 lo = vec3(1e9), hi = vec3(-1e9);
            for (int y = 0; y < b.y; y += 2) {
                for (int x = 0; x < b.x; x += 2) {
                    vec2 uv = (vec2(a + min(ivec2(x, y), b - 2)) + 1.0) * HOOKED_pt;
''' + _G11 + r'''                }
            }
            A27[i] = lo;
            A28[i] = hi;
        }
    }
    barrier();''').replace('    for (int yb', r'''    if (A31 && all(equal(A29(o, s), ivec2(ax0, ay0))) &&
        all(equal(A30(o + 1, s), ivec2(ax1, ay1)))) {
        int i = ty * (TW + 1) + tx;
        lo = min(min(A27[i], A27[i + 1]), min(A27[i + TW + 1], A27[i + TW + 2]));
        hi = max(max(A28[i], A28[i + 1]), max(A28[i + TW + 1], A28[i + TW + 2]));
    } else
    for (int yb'''))


_G4 = (('    vec3 lo = vec3(1e9), hi = vec3(-1e9);',
        '    vec3 lo = A14(HOOKED_mul * vec3(1e9)), hi = A14(HOOKED_mul * vec3(-1e9));'),
       ('            lo = min(lo, vec3(A24(r4), A24(g4), A24(b4)));',
        '            lo = min(lo, A14(HOOKED_mul * vec3(A24(r4), A24(g4), A24(b4))));'),
       ('            hi = max(hi, vec3(A25(r4), A25(g4), A25(b4)));',
        '            hi = max(hi, A14(HOOKED_mul * vec3(A25(r4), A25(g4), A25(b4))));'),
       ('    A22 = clamp(A22, A14(HOOKED_mul * lo), A14(HOOKED_mul * hi));',
        '    A22 = clamp(A22, lo, hi);'))
_F0 = ('hlg', 'gamma2.0')
_G5 = (('    v = clamp(v, 0.0, 1.0);\n#if A7 == 0', '    v = max(v, 0.0);\n#if A7 == 0'),)


_G10 = '''        {
            vec3 v = texelFetch(HOOKED_raw, clamp(ivec2(@X@, @Y@), ivec2(0), ivec2(HOOKED_size) - 1), 0).rgb;
            lo = min(lo, v);
            hi = max(hi, v);
        }
'''


def _g2(trc):
    text = _G2
    if trc in _F0:
        for a, b in _G4:
            assert a in text
            text = text.replace(a, b)
    else:
        a = '    for (int yb'
        assert a in text
        t = ''.join(_fill(_G10, X=x, Y=y) for x in ('ax0', 'ax0 + 1', 'ax1')
                    for y in ('ay0', 'ay0 + 1', 'ay1'))
        c = '    if (s.x >= 1.25 && s.y >= 1.25 && s.x <= 1.5 && s.y <= 1.5 && ax1 - ax0 <= 2 && ay1 - ay0 <= 2)'
        text = text.replace(a, c + ' {\n' + t + '    } else\n' + a)
    return text


_G3 = (f'OUTPUT.w HOOKED.w < OUTPUT.h HOOKED.h < * OUTPUT.w HOOKED.w / {R_MIN} > * '
          f'OUTPUT.h HOOKED.h / {R_MIN} > *')


def _fill(template, **values):
    for key, value in values.items():
        template = template.replace(f'@{key}@', str(value))
    return template


def _b2(axis, lo, hi):
    ratio = f'OUTPUT.{axis} HOOKED.{axis} /'
    return f'{ratio} {lo} > *' + (f' {ratio} {hi} > ! *' if hi < 1.0 else '')


def generate(trc='bt.1886'):
    kind, gamma = TRANSFERS[trc]
    R = DESIGN['p3']
    if kind in TRC_ID:
        common = _fill(_G0, R=f'{R:.6f}', A5=f'{A5:.6f}', A6=A6, A7=TRC_ID[kind], A8=f'{gamma:.6f}',
                       A9='100.0' if kind == 'pq' else '1.0')
        for a, b in _G5 if kind != 'pq' else ():
            assert a in common
            common = common.replace(a, b)
    else:
        common = _fill(_G6.replace('#define A7       @A7@\n#define A8     @A8@\n', '') + _G9[kind] + _G8,
                       R=f'{R:.6f}', A5=f'{A5:.6f}', A6=A6, A9='1.0')
    parts = []
    for n, (lo, hi, s0) in enumerate(_B, 1):
        s1 = math.ceil((TW - 1 + 2 * R) * s0) + 4
        s2 = math.ceil(2 * R * s0) + 4
        s2 += 1 - s2 % 2
        assert TR * s1 * 8 + TW * s2 * 4 <= 32768
        parts.append('\n'.join([
            '//!HOOK MAIN', '//!BIND HOOKED', '//!BIND LUXACRIS_X2', '//!SAVE LUXACRIS_X1',
            f'//!DESC luxacris downscale {n}', '//!WIDTH OUTPUT.w', '//!HEIGHT HOOKED.h',
            f'//!WHEN {_G3} {_b2("w", lo, hi)}', f'//!COMPUTE {TW} {TR} {TW} {TR}']))
        parts.append(common + _fill(_G1, A10=s1, A11=s2, A12=-(-s1 // TW),
                                    A13=-(-s2 // TR)))
    for n, (lo, hi, s0) in enumerate(_B, len(_B) + 1):
        s2 = math.ceil(2 * R * s0) + 4
        s2 += 1 - s2 % 2
        parts.append('\n'.join([
            '//!HOOK MAIN', '//!BIND HOOKED', '//!BIND LUXACRIS_X1', '//!BIND LUXACRIS_X2',
            f'//!DESC luxacris downscale {n}', '//!WIDTH OUTPUT.w', '//!HEIGHT OUTPUT.h',
            f'//!WHEN {_G3} {_b2("h", lo, hi)}', f'//!COMPUTE {TW} {TR} {TW} {TR}']))
        t = _G12 if n > 4 and trc not in _F0 else _g2(trc)
        parts.append(common + _fill(t, A11=s2))
    tb = [t0(R * k / (A6 - 1)) for k in range(A6)]
    parts.append('\n'.join(['//!TEXTURE LUXACRIS_X2', f'//!SIZE {A6}', '//!FORMAT r32f', '//!FILTER NEAREST',
                            '//!BORDER CLAMP', struct.pack(f'<{A6}f', *tb).hex(), '']))
    return with_header('\n'.join([TITLE, LICENCE, '', neutral_names(plain('\n'.join(parts)))]), 'Downscale',
                       made_for(signal=trc), version=VERSION)


_d0 = {}
K0 = None


def shader_file(trc, directory):
    directory = Path(directory)
    d = _d0.get((generate, trc))
    if d is None and K0 is not None:
        d = K0.get(directory, (trc,))
        if d is not None and (directory / f'downscale-{trc}-{d}.glsl').is_file():
            _d0[(generate, trc)] = d
    if d is not None and (directory / f'downscale-{trc}-{d}.glsl').is_file():
        return directory / f'downscale-{trc}-{d}.glsl'
    text = generate(trc)
    digest = _d0[(generate, trc)] = hashlib.sha256(text.encode()).hexdigest()[:12]
    if K0 is not None:
        K0(directory, (trc,), digest)
    path = directory / f'downscale-{trc}-{digest}.glsl'
    if not path.is_file():
        directory.mkdir(parents=True, exist_ok=True)
        write_once(path, text)
    return path
