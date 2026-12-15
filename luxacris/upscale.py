# SPDX-License-Identifier: GPL-3.0-only
# Copyright 2026 The Lux Acris authors
"""Lux Acris Upscale: an mpv/libplacebo (gpu-next) shader that enlarges the picture at any
enlargement. docs/plugins/upscale.md says what it does.

Integration for a player that controls mpv:

    path = shader_file(cache_dir, api='vulkan')   # in glsl-shaders, at config.PIPELINE's "upscale" place

It runs wherever the picture is enlarged (WHEN, WHEN_W, WHEN_H: no axis shrinks and at least one
grows, the window against the picture as MAIN has it); otherwise mpv's scalers run as before. The file is generated (pure Python) and named by a digest of its text.
"""
import functools
import hashlib
import math
from pathlib import Path
import struct

from .shader_write import with_header, write_once

__all__ = ['DESIGN', 'VERSION', 'WHEN', 'WHEN_H', 'WHEN_W', 'generate', 'shader_file', 't0']

LICENCE = ('// SPDX-' 'License-Identifier: GPL-3.0-only\n'
           '// Copyright 2026 The Lux Acris authors\n'
           '// Source code: Lux Acris, see its LuxAcris-SOURCE-OFFER.txt\n')
VERSION = 2
DESIGN = {'p0': -0.6, 'p1': 0.05, 'p2': 2.0, 'p3': 0.5, 'p4': 0.1, 'p5': 4, 'p6': 4.0,
          'p7': 1.0, 'p8': 0.5, 'p9': 1.0, 'p10': 1.2}
_D0 = DESIGN.copy()
N0 = 1024
N1 = 500
PREFIX = 'luxacris upscale'
K0 = None
X1, X2 = 'UPSCALE_X1', 'UPSCALE_X2'


def _k(p0, x):
    x = abs(x)
    if p0 > 0:
        if x >= p0:
            return 0.0
        if x < 1e-9:
            return 1.0
        return p0 * math.sin(math.pi * x) * math.sin(math.pi * x / p0) / (math.pi * math.pi * x * x)
    a = p0
    if x < 1:
        return (a + 2) * x ** 3 - (a + 3) * x ** 2 + 1
    if x < 2:
        return a * x ** 3 - 5 * a * x ** 2 + 8 * a * x - 4 * a
    return 0.0


def _b(z):
    s = t = 1.0
    k = 0
    while t > 1e-17 * s:
        k += 1
        t *= (z / (2 * k)) ** 2
        s += t
    return s


@functools.lru_cache(maxsize=None)
def t0(p0, p1, p2, p3, p4, p5, p6, n=N0):
    """The shader's table for these parameters (n values)."""
    q = p0 if p0 > 0 else 2
    a = [(i + 0.5) / 100 - q for i in range(int(200 * q))]
    b = [_k(p0, x) for x in a]
    c = sum(b)
    d = [i / N1 for i in range(N1 + 1)]
    e = [sum(h * math.cos(2 * math.pi * u * x) for h, x in zip(b, a)) / c for u in d]
    e = [k / (k * k + p1) for k in e]
    e = [min(v / e[0], p2) for v in e]
    lo, hi = p3 - p4 / 2, p3 + p4 / 2
    f = [v * (1.0 if u <= lo else 0.0 if u >= hi else 0.5 * (1 + math.cos(math.pi * (u - lo) / p4)))
         for v, u in zip(e, d)]
    g = [(u, s * (0.5 if i in (0, N1) else 1.0)) for i, (u, s) in enumerate(zip(d, f)) if s]
    du = 1.0 / N1
    out = []
    for i in range(n):
        x = p5 * i / (n - 1)
        h = 2 * du * sum(s * math.cos(2 * math.pi * u * x) for u, s in g)
        t = x / p5
        out.append(h * _b(p6 * math.sqrt(max(0.0, 1 - t * t))) / _b(p6))
    return out


_T0 = r'''
#define k0 @R@
#define k1 @N@.0
float f0(float a0)
{
    float a1 = abs(a0) * ((k1 - 1.0) / float(k0));
    if (a1 >= k1 - 1.0)
        return 0.0;
    int a2 = int(a1);
    return mix(texelFetch(UPSCALE_X2, a2, 0).x, texelFetch(UPSCALE_X2, a2 + 1, 0).x, a1 - float(a2));
}
'''

_T10 = r'''
#define k0 4
vec4 u0(vec4 d)
{
    vec4 x = abs(d) * 255.75;
    int i = int(dot(floor(x), vec4(1.0))) - 1533;
    vec4 a = texelFetch(UPSCALE_X2, i, 0);
    vec4 b = texelFetch(UPSCALE_X2, i + 4, 0);
    vec4 u = mix(a, b, @U@);
    if (x.w >= 1023.0)
        u.w = 0.0;
    return u;
}
'''


def _v1(table):
    return [table[min(N0 - 1, ((N0 - 1) * j + i) // 4)]
            for i in range(N0 + 4) for j in range(4)]


def _v(v, a, b, t):
    if v:
        v = (f'    vec4 h0 = u0(vec4({a} + ivec4(3, 2, 1, 0)) - {b}).wzyx;\n'
             f'    vec4 h1 = u0(vec4({a} + ivec4(4, 5, 6, 7)) - {b});\n')
        w = 'b6 < 4 ? h0[b6] : h1[b6 - 4]'
    else:
        v, w = '', f'f0(float({a} + b6) - {b})'
    return v + f"""    for (int b6 = 0; b6 < 2 * k0; b6++) {{
        float b7 = {w};
        b4 += b7 * texelFetch({t}, 0);
        b5 += b7;
    }}"""


_T1 = r'''
vec4 hook()
{
    int b0 = int(HOOKED_size.x);
    float b1 = HOOKED_pos.x * HOOKED_size.x - 0.5;
    int b2 = int(HOOKED_pos.y * HOOKED_size.y);
    int b3 = int(floor(b1)) - k0 + 1;
    vec4 b4 = vec4(0.0);
    float b5 = 0.0;
@V@
    vec4 c = HOOKED_mul * b4 / b5;
@Y@
}
'''

_T2 = '''    return c;'''

_T3 = '''    int p = int(floor(b1));
    vec4 a = texelFetch(HOOKED_raw, ivec2(clamp(p, 0, b0 - 1), b2), 0);
    vec4 b = texelFetch(HOOKED_raw, ivec2(clamp(p + 1, 0, b0 - 1), b2), 0);
    return mix(c, clamp(c, HOOKED_mul * min(a, b), HOOKED_mul * max(a, b)), @K@);'''

_T4 = r'''
vec4 hook()
{
    int d0 = int(@T@_size.y);
    vec2 d1 = HOOKED_size;
    float d2 = HOOKED_pos.y * d1.y - 0.5;
    int d3 = int(HOOKED_pos.x * @T@_size.x);
    int d4 = int(floor(d2)) - k0 + 1;
    vec4 b4 = vec4(0.0);
    float b5 = 0.0;
@V@
    vec4 c = @T@_mul * b4 / b5;
@Y@
}
'''

_T5 = '''    int q = int(floor(d2));
    vec4 f = UPSCALE_X1_mul * texelFetch(UPSCALE_X1_raw, ivec2(d3, clamp(q, 0, d0 - 1)), 0);
    vec4 g = UPSCALE_X1_mul * texelFetch(UPSCALE_X1_raw, ivec2(d3, clamp(q + 1, 0, d0 - 1)), 0);
    c = mix(c, clamp(c, min(f, g), max(f, g)), k6);
'''

_T11 = '''    ivec2 e0 = ivec2(d1) - 1;
    vec4 e1 = vec4(1e30), e2 = vec4(-1e30), e3 = e1, e4 = e2;
    for (int j = -1; j <= 2; j++)
        for (int i = -1; i <= 2; i++) {
            vec4 t = texelFetch(HOOKED_raw, clamp(p + ivec2(i, j), ivec2(0), e0), 0);
            e3 = min(e3, t);
            e4 = max(e4, t);
            if (i >= 0 && i <= 1 && j >= 0 && j <= 1) {
                e1 = min(e1, t);
                e2 = max(e2, t);
            }
        }
    e1 *= HOOKED_mul;
    e2 *= HOOKED_mul;
    vec4 f = clamp(1.0 - (e2 - e1) / max(HOOKED_mul * (e4 - e3), vec4(1e-6)), 0.0, 1.0);
    float e5 = @F@;
    vec4 s = e5 + (k2 - e5) * @S@;
'''

_T6 = '    ivec2 p = ivec2(floor(HOOKED_pos * d1 - 0.5));\n' + _T11 + '    return mix(c, clamp(c, e1, e2), s);'

_T7 = '''    int p = int(floor(@C@));
    vec4 e1 = vec4(1e30), e2 = vec4(-1e30), e3 = e1, e4 = e2;
    for (int i = -1; i <= 2; i++) {
        vec4 t = texelFetch(HOOKED_raw, @AT@, 0);
        e3 = min(e3, t);
        e4 = max(e4, t);
        if (i >= 0 && i <= 1) {
            e1 = min(e1, t);
            e2 = max(e2, t);
        }
    }
    e1 *= HOOKED_mul;
    e2 *= HOOKED_mul;
    vec4 f = clamp(1.0 - (e2 - e1) / max(HOOKED_mul * (e4 - e3), vec4(1e-6)), 0.0, 1.0);
    float e5 = @F@;
    vec4 s = e5 + (k2 - e5) * @S@;
    return mix(c, clamp(c, e1, e2), s);'''

_T8 = '''    ivec2 p = ivec2(floor(HOOKED_pos * d1 - 0.5));
    ivec2 e0 = ivec2(d1) - 1;
    vec4 a = texelFetch(HOOKED_raw, clamp(p, ivec2(0), e0), 0);
    vec4 b = texelFetch(HOOKED_raw, clamp(p + ivec2(1, 0), ivec2(0), e0), 0);
    vec4 d = texelFetch(HOOKED_raw, clamp(p + ivec2(0, 1), ivec2(0), e0), 0);
    vec4 e = texelFetch(HOOKED_raw, clamp(p + ivec2(1, 1), ivec2(0), e0), 0);
    vec4 e1 = HOOKED_mul * min(min(a, b), min(d, e));
    vec4 e2 = HOOKED_mul * max(max(a, b), max(d, e));
    return mix(c, clamp(c, e1, e2), k2);'''

_T9 = '''    int p = int(floor(d2));
    vec4 a = texelFetch(HOOKED_raw, ivec2(d3, clamp(p, 0, d0 - 1)), 0);
    vec4 b = texelFetch(HOOKED_raw, ivec2(d3, clamp(p + 1, 0, d0 - 1)), 0);
    return mix(c, clamp(c, HOOKED_mul * min(a, b), HOOKED_mul * max(a, b)), k2);'''


_T12 = r'''
    vec4 e1[2], e2[2], s[2];
    vec4 q0 = vec4(1e30), q1 = -q0;
    for (int k = 0; k < 2; k++) {
        e1[k] = q0;
        e2[k] = q1;
    }
    vec4 f0 = q0, f1 = q1, g0 = q0, g1 = q1;
    for (int j = -1; j < 4; j++) {
        for (int i = -1; i < 3; i++) {
            vec4 r = texelFetch(HOOKED_raw, clamp(p + ivec2(i, j), ivec2(0), ivec2(d1) - 1), 0);
            if (j < 0) {
                f0 = min(f0, r);
                f1 = max(f1, r);
            } else if (j == 3) {
                g0 = min(g0, r);
                g1 = max(g1, r);
            } else {
                q0 = min(q0, r);
                q1 = max(q1, r);
                if (i == 0 || i == 1) {
                    if (j < 2) {
                        e1[0] = min(e1[0], r);
                        e2[0] = max(e2[0], r);
                    }
                    if (j > 0) {
                        e1[1] = min(e1[1], r);
                        e2[1] = max(e2[1], r);
                    }
                }
            }
        }
    }
    for (int k = 0; k < 2; k++) {
        vec4 e3 = min(q0, k == 0 ? f0 : g0);
        vec4 e4 = max(q1, k == 0 ? f1 : g1);
        e1[k] *= HOOKED_mul;
        e2[k] *= HOOKED_mul;
        vec4 f = clamp(1.0 - (e2[k] - e1[k]) / max(HOOKED_mul * (e4 - e3), vec4(1e-6)), 0.0, 1.0);
        float e5 = @F@;
        s[k] = e5 + (k2 - e5) * f;
    }
'''


def _v2(table, x):
    def f(v):
        return struct.unpack('<f', struct.pack('<f', v))[0]

    def at(j):
        a = f(f(j + x) * ((N0 - 1) / 4))
        i = int(a)
        r = a - i
        return f(f(f(table[i]) * (1 - r)) + f(f(table[i + 1]) * r))

    return 'vec4(' + ', '.join(str(at(j)) for j in range(4)) + ')'


def _v3(n, table, v):
    p = '(id.x + 1) / 2 - 1' if n == 2 else '(4 * id.x + 5) / 6 - 1'

    def rd(i):
        return f'texelFetch({X1}_raw, ivec2(z.x, clamp(p.y + {i}, 0, int(d1.y) - 1)), 0)'

    x = 1 / (2 * n)
    a = f'''//!COMPUTE 16 {4 * n - 1} 16 4
{v}
void hook()
{{
    ivec2 id = ivec2(gl_GlobalInvocationID.xy);
    ivec2 p = ivec2({p}, {n - 1} * id.y - 1);
    ivec2 z = ivec2(id.x, {n} * id.y - 1);
    ivec2 n = imageSize(out_image);
    if (any(greaterThanEqual(z, n))) return;
    vec2 d1 = HOOKED_size;
    vec4 a0 = {_v2(table, x)}.wzyx;
    vec4 a1 = {_v2(table, 1 - x)};
    vec4 b0 = a1.wzyx, b1 = a0.wzyx;
'''
    if n == 3:
        a += f'    vec4 c0 = {_v2(table, 0.5)}.wzyx, c1 = c0.wzyx;\n'
    a += _T11 if n == 2 else _T12
    a += '''    vec4 u = vec4(0), v = vec4(0);
    float m = 0.0, l1 = 0.0;
'''
    if n == 3:
        a += f'''    vec4 l2 = vec4(0), g = {rd('-3')};
    float l3 = 0.0;
'''
    a += '    for (int i = 0; i < 8; i++) {\n'
    if n == 3:
        a += f'''        vec4 r = g;
        g = {rd('i - 2')};
        float c = i < 4 ? c0[i] : c1[i - 4];
        l2 += c * g;
        l3 += c;
'''
    else:
        a += f"        vec4 r = {rd('i - 3')};\n"
    a += '''        float a = i < 4 ? a0[i] : a1[i - 4];
        float b = i < 4 ? b0[i] : b1[i - 4];
        u += a * r;
        v += b * r;
        m += a;
        l1 += b;
    }
'''
    for i, (c, m) in enumerate((('u', 'm'), ('v', 'l1'), ('l2', 'l3'))[:n]):
        s = '' if n == 2 else f'[{int(i == 2)}]'
        a += f'''    {{
        ivec2 x = z + ivec2(0, {i});
        if (x.y >= 0 && x.y < n.y) {{
            vec4 c = {X1}_mul * {c} / {m};
            imageStore(out_image, x, mix(c, clamp(c, e1{s}, e2{s}), s{s}));
        }}
    }}
'''
    return a + '}\n'


_G = {'w': 'OUTPUT.w HOOKED.w >', 'h': 'OUTPUT.h HOOKED.h >'}
_E = {'w': 'OUTPUT.w HOOKED.w =', 'h': 'OUTPUT.h HOOKED.h ='}
WHEN = f'{_G["w"]} {_G["h"]} *'
WHEN_W = f'{_G["w"]} {_E["h"]} *'
WHEN_H = f'{_E["w"]} {_G["h"]} *'


def _fill(text, **values):
    for key, value in values.items():
        text = text.replace(f'@{key}@', str(value))
    return text


def generate(design=None, *, api=''):
    """The shader text (DESIGN, updated with `design`)."""
    d = {**DESIGN, **(design or {})}
    r = int(d['p5'])
    g = r == 4 and api in ('vulkan', 'd3d11')
    v = (_fill(_T10, U='x - floor(x)' if api == 'd3d11' else 'fract(x)') if g else _fill(_T0, R=r, N=N0))
    k = f'#define k2 {float(d["p7"]):.6f}\n'
    for n, key in ((3, 'p8'), (4, 'p10'), (5, 'p11'), (6, 'p12')):
        if d.get(key) is not None:
            k += f'#define k{n} {float(d[key]):.6f}\n'
    v += k
    if d.get('p8') is not None:
        e = float(d.get('p9', 1.0))
        s = 'f' if e == 1 else 'f * f' if e == 2 else f'pow(f, vec4({e:.6f}))'

        def fl(x):
            return f'k3 + (k2 - k3) * clamp((k4 - {x}) / (k4 - 1.0), 0.0, 1.0)' if d.get('p10') else 'k3'
        f2 = fl('min(target_size.x / d1.x, target_size.y / d1.y)')
        y = _fill(_T6, S=s, F=f2)
        y1 = _fill(_T7, C='b1', AT='ivec2(clamp(p + i, 0, b0 - 1), b2)', S=s, F=fl('target_size.x / HOOKED_size.x'))
        y2 = _fill(_T7, C='d2', AT='ivec2(d3, clamp(p + i, 0, d0 - 1))', S=s, F=fl('target_size.y / HOOKED_size.y'))
    else:
        y, y1, y2 = _T8, _fill(_T3, K='k2'), _T9
    if d.get('p12'):
        y = _T5 + y
    table = t0(float(d['p0']), float(d['p1']), float(d['p2']), float(d['p3']), float(d['p4']), float(r),
               float(d['p6']))

    t1 = _fill(_T1, V=_v(g, 'b3', 'b1', 'HOOKED_raw, ivec2(clamp(b3 + b6, 0, b0 - 1), b2)'))
    t4 = _fill(_T4, V=_v(g, 'd4', 'd2', '@T@_raw, ivec2(d3, clamp(d4 + b6, 0, d0 - 1))'))

    def head(n, when, binds, save=None, height='OUTPUT.h', width='OUTPUT.w'):
        lines = ['//!HOOK MAIN', '//!BIND HOOKED', *(f'//!BIND {b}' for b in binds)]
        lines += [f'//!SAVE {save}'] if save else []
        lines += [f'//!DESC {PREFIX} {n}', f'//!WIDTH {width}', f'//!HEIGHT {height}', f'//!WHEN {when}']
        return '\n'.join(lines + (['//!COMPONENTS 4'] if save else []))

    z = ['// Lux Acris Upscale\n' + LICENCE, head(1, WHEN, [X2], X1, 'HOOKED.h'),
         v + _fill(t1, Y=_fill(_T3, K='k5') if d.get('p11') else _T2)]
    when = WHEN
    if api == 'vulkan' and d == _D0:
        for n, r1 in ((3, '1.5'), (2, '2')):
            w = f'OUTPUT.w HOOKED.w {r1} * = OUTPUT.h HOOKED.h {r1} * = *'
            when += f' {w} ! *'
            z += [head(2, w, [X1]), _fill(_v3(n, table, k), F=f2, S=s)]
    n0, f = N0, 'r32f'
    if g:
        n0, f = N0 + 4, 'rgba32f'
        table = _v1(table)
    z += [head(2, when, [X1, X2]), v + _fill(t4, T=X1, Y=y),
          head(3, WHEN_W, [X2], height='HOOKED.h'), v + _fill(t1, Y=y1),
          head(4, WHEN_H, [X2], width='HOOKED.w'), v + _fill(t4, T='HOOKED', Y=y2),
          '\n'.join([f'//!TEXTURE {X2}', f'//!SIZE {n0}', f'//!FORMAT {f}', '//!FILTER NEAREST',
                     '//!BORDER CLAMP', struct.pack(f'<{len(table)}f', *table).hex(), ''])]
    return with_header('\n'.join(z), 'Upscale', version=VERSION)


def shader_file(directory, design=None, *, api=''):
    """Write (once) and return the shader; the file name carries a digest of its text."""
    directory = Path(directory)
    key = design, api
    d = K0.get(directory, key) if K0 is not None else None
    if d is not None and (directory / f'upscale-{d}.glsl').is_file():
        return directory / f'upscale-{d}.glsl'
    text = generate(design, api=api)
    digest = hashlib.sha256(text.encode()).hexdigest()[:12]
    path = directory / f'upscale-{digest}.glsl'
    if not path.is_file():
        path.parent.mkdir(parents=True, exist_ok=True)
        write_once(path, text)
    if K0 is not None:
        K0(directory, key, digest)
    return path
