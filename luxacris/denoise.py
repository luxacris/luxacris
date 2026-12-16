# SPDX-License-Identifier: GPL-3.0-only
# Copyright 2026 The Lux Acris authors
"""Denoise: shader generator for mpv/libplacebo (gpu-next). What it does: docs/plugins/denoise.md.
With a Dolby Vision full enhancement layer (EL_COMPOSED) Denoise still runs: video_format names the
form it runs in (VideoFormat.after).

    fmt = video_format(video_params, layer)
    if fmt.supported:
        path = shader_file(fmt, strength, cache_dir)
"""
from dataclasses import dataclass
import hashlib
import math
from pathlib import Path

from .hook_gate import plane_gate
from .pixel_formats import EL_COMPOSED, FIRST_FRAME, decoded, layer_reason, layout as _layout
from .shader_write import made_for, with_header, write_once

VERSION = 4
LICENCE = ('// SPDX-' 'License-Identifier: GPL-3.0-only\n'
           '// Copyright 2026 The Lux Acris authors\n'
           '// Source code: Lux Acris, see its LuxAcris-SOURCE-OFFER.txt')
TITLE = '// Lux Acris Denoise'

PRESETS = {
    'medium': {'p0': 3.0, 'p1': 0.25, 'p2': 0.5},
    'medium-temporal': {'p0': 3.0, 'p1': 0.25, 'p2': 0.5, 'p6': 1.0, 'p7': 1.0, 'p8': 1.0, 'p10': 1.0, 'p11': 0.5},
    'strong': {'p0': 3.0, 'p1': 0.0, 'p3': 0.9, 'p4': 0.0, 'p5': True},
    'strong-temporal': {'p0': 3.0, 'p1': 0.0, 'p3': 0.9, 'p4': 0.0, 'p5': True, 'p6': 1.0, 'p7': 1.0, 'p8': 1.0,
                        'p10': 1.0, 'p11': 0.5},
}
STRENGTHS = ('medium', 'medium-temporal', 'strong', 'strong-temporal')
DEFAULT = 'medium'
PASS_PREFIX = 'luxacris denoise'
AFTER_LAYER = 'after the Dolby Vision enhancement layer'
TEMPORAL_MEASURED = {'vulkan': ((1920 * 1080, 1432), (3840 * 2160, 2736)),
                     'd3d11': ((1920 * 1080, 504), (3840 * 2160, 1876))}
TEMPORAL_MARGIN = 1024
SITES = {'mpeg2/4/h264': 'left', 'unknown': 'left', 'uhd': 'top-left', 'mpeg1/jpeg': 'centre'}

B = 8
H0, H1, H2 = 128, -6.0, 0.125
F1, C0 = 4096.0, 256.0
F3 = 4096.0
Q = 0.02
N1 = 61
B1 = 0.780614
T1 = (0.014473, 0.100336, 0.191244, 0.265081, 0.323689, 0.370932, 0.409811, 0.442429, 0.470258, 0.494340,
      0.515434, 0.534104, 0.550777, 0.565781, 0.579377, 0.591771, 0.603129, 0.613588, 0.623259, 0.632237,
      0.640601, 0.648417, 0.655743, 0.662628, 0.669114, 0.675239, 0.681034, 0.686529, 0.691748, 0.696714,
      0.701446, 0.705963, 0.710280, 0.714411, 0.718370, 0.722168, 0.725816, 0.729323, 0.732699, 0.735950,
      0.739085, 0.742111, 0.745034, 0.747859, 0.750591, 0.753237, 0.755799, 0.758283, 0.760693, 0.763031,
      0.765302, 0.767509, 0.769654, 0.771741, 0.773772, 0.775749, 0.777675, 0.779552, 0.781383, 0.783168,
      0.784910, 0.786610, 0.788271, 0.789894)


def t1(n):
    n = min(max(float(n), 1.0), 64.0)
    i = min(int(n), 63)
    return T1[i - 1] + (n - i) * (T1[i] - T1[i - 1])


M0 = 40000
E0 = N1 * 0.05 ** 2
F0 = 1.0
L0 = (20.0, 233.0)
N2 = 256

F16 = ('#define F16(v) uintBitsToFloat((floatBitsToUint(v) + 0x1000u) & 0xFFFFE000u)\n'
       '#define Z2(v) vec4(F16((v).x), F16((v).y), F16((v).z), F16((v).w))\n')


@dataclass(frozen=True)
class VideoFormat:
    width: int = 0
    height: int = 0
    bits: int = 0
    sub: tuple = (2, 2)
    reason: str = ''
    after: str = ''

    @property
    def supported(self):
        return not self.reason

    def describe(self):
        if not self.supported:
            return self.reason
        chroma = {(2, 2): '4:2:0', (2, 1): '4:2:2'}[self.sub]
        return f'{self.width}×{self.height} {self.bits}-bit {chroma}'


def video_format(params, layer=None):
    params = params or {}
    w, h = int(params.get('w') or 0), int(params.get('h') or 0)
    if not w or not h:
        return VideoFormat(reason='no video')
    w5 = layer_reason(layer)
    after = SITES.get(params.get('chroma-location') or 'unknown', '') if layer == EL_COMPOSED else ''
    if w5 and not after:
        return VideoFormat(w, h, reason=w5)
    fmt = decoded(params)
    if fmt is None:
        return VideoFormat(w, h, reason=FIRST_FRAME)
    layout = _layout(fmt)
    if layout is None:
        return VideoFormat(w, h, reason=f'pixel format {fmt or "unknown"} not supported')
    if w < 2 * B or h < 2 * B:
        return VideoFormat(w, h, reason='picture too small')
    bits, sub = layout
    if after and tuple(sub) != (2, 2):
        return VideoFormat(w, h, reason=w5)
    return VideoFormat(w, h, bits, sub, after=after)


def _c17(w, h, sub):
    return -(-w // sub[0]), -(-h // sub[1])


def _c18(cw, ch):
    return cw * ch >= 1920 * 800


def wide_chroma(fmt):
    return fmt.supported and not fmt.after and _c18(*_c17(fmt.width, fmt.height, fmt.sub))


def temporal_memory(width, height, api):
    """Bytes of video memory a GPU needs for Temporal at this source size on this renderer ('vulkan' or
    'd3d11'): TEMPORAL_MEASURED along the source's pixels (straight through the two readings, beyond them too,
    never below the smaller one) plus TEMPORAL_MARGIN."""
    (p0, m0), (p1, m1) = TEMPORAL_MEASURED[api]
    mib = max(m0, m0 + (m1 - m0) * (width * height - p0) / (p1 - p0))
    return int((mib + TEMPORAL_MARGIN) * 2 ** 20)


def code_scale(bits):
    return ((1 << bits) - 1) / (1 << (bits - 8))


def f2(n):
    f = F1
    while n * C0 * f > 0xFFFFFFFF:
        f /= 2
    return f


def s1(w, h):
    s = 1
    while -(-(w // B) // s) * -(-(h // B) // s) > M0:
        s += 1
    return s


def _f(v):
    return f'{float(v):.9g}' if float(v) != int(v) or abs(v) >= 1e6 else f'{float(v):.1f}'


def _b1():
    return [[(math.sqrt(1 / B) if u == 0 else math.sqrt(2 / B)) * math.cos((2 * n + 1) * u * math.pi / (2 * B))
             for n in range(B)] for u in range(B)]


def _b2(src, dst):
    D = _b1()
    out = []
    for n in range(4):
        out.append(f'e{n} = {src[n]} + {src[7 - n]}; o{n} = {src[n]} - {src[7 - n]};')
    for k in range(B):
        v = 'e' if k % 2 == 0 else 'o'
        out.append(f'{dst[k]} = ' + ' + '.join(f'{_f(D[k][n])} * {v}{n}' for n in range(4)) + ';')
    return out


def _b3(src, dst):
    D = _b1()
    out = []
    for n in range(4):
        ev = ' + '.join(f'{_f(D[k][n])} * {src[k]}' for k in range(0, B, 2))
        od = ' + '.join(f'{_f(D[k][n])} * {src[k]}' for k in range(1, B, 2))
        out.append(f'e{n} = {ev}; o{n} = {od};')
        out.append(f'{dst[n]} = e{n} + o{n}; {dst[7 - n]} = e{n} - o{n};')
    return out


def _b4(u, v):
    return u + v >= 2


def _c1(w, h, bits):
    return [F16,
            f'#define S8 {_f(code_scale(bits))}',
            f'#define Z0 ivec2({w}, {h})',
            f'#define Z1(q, c) (texelFetch(HOOKED_raw, (q), 0)[c] * HOOKED_mul * S8)',
            '']


def _c2(nc, l1):
    m1 = ' | '.join(f'(1u << {i})' for i in range(32) if _b4(i // 8, i % 8))
    m2 = ' | '.join(f'(1u << {i - 32})' for i in range(32, 64) if _b4(i // 8, i % 8))
    D = _b1()
    dm = ', '.join(_f(D[u][n]) for u in range(B) for n in range(B))
    l1 = f' || (m > {_f(L0[0])} && m < {_f(L0[1])})' if l1 else ''
    return f'''const float M8[64] = float[64]({dm});
shared float x8[{nc}][64];
shared float x9[{nc}][64];
shared float r9[{nc}][4];

bool g2(uint k) {{ return k < 32u ? ((({m1}) >> k) & 1u) != 0u : ((({m2}) >> (k - 32u)) & 1u) != 0u; }}

void g1(ivec2 o9)
{{
    uint t = gl_LocalInvocationIndex;
    int i = int(t >> 3u), j = int(t & 7u);
    for (int c = 0; c < {nc}; c++)
        x8[c][t] = Z1(o9 + ivec2(j, i), c);
    barrier();
    if (t < {nc}u) {{
        float s = 0.0, sx = 0.0, sy = 0.0;
        for (uint k = 0u; k < 64u; k++) {{
            float v = x8[t][k];
            s += v;
            sx += v * (float(k & 7u) - 3.5);
            sy += v * (float(k >> 3u) - 3.5);
        }}
        r9[t][0] = s / 64.0;
        r9[t][1] = sx / 336.0;
        r9[t][2] = sy / 336.0;
    }}
    barrier();
    for (int c = 0; c < {nc}; c++)
        x8[c][t] -= r9[c][0] + r9[c][1] * (float(j) - 3.5) + r9[c][2] * (float(i) - 3.5);
    barrier();
    for (int c = 0; c < {nc}; c++) {{
        float s = 0.0;
        for (int q = 0; q < 8; q++)
            s += x8[c][i * 8 + q] * M8[j * 8 + q];
        x9[c][t] = s;
    }}
    barrier();
    for (int c = 0; c < {nc}; c++) {{
        float s = 0.0;
        for (int q = 0; q < 8; q++)
            s += M8[i * 8 + q] * x9[c][q * 8 + j];
        x8[c][t] = s;
    }}
    barrier();
    if (t < {nc}u) {{
        float e = 0.0;
        for (uint k = 0u; k < 64u; k++)
            if (g2(k))
                e += x8[t][k] * x8[t][k];
        r9[t][3] = e;
    }}
    barrier();
}}

bool g3(float e, float m) {{ return e >= {_f(E0)}{l1}; }}

float g4(float e) {{ return (log2(max(e, 1e-12) / {_f(N1)}) - ({_f(H1)})) / {_f(H2)}; }}

'''


def _c19(nc, small=False, large=False, z1=False):
    return 41 if z1 else ((25, 15) if small else (41, 25))[nc - 1], 32 if large and not z1 else 16


def _c20(T):
    return T + 14, T + 7, (T + 7) * (T + 14) + 7


def _c3(hook, tag, w, h, nc, bits, k, kp, l1, s2=0.0, d2=False, tb=None, small=False, large=False, z1=False):
    tl, ny = _c19(nc, small, large, z1)
    n2 = 16 * ny
    p9 = f'LUXACRIS_DNZ_{tag}'
    b9 = f'{p9}_X1'
    x7, x9 = f'{p9}_X7', f'{p9}_X9'
    g0 = plane_gate(w, h)
    s0 = s1(w, h)
    gx, gy = -(-(w // B) // s0), -(-(h // B) // s0)
    f0 = f2(gx * gy)
    nh, ns, n3 = nc * H0, nc * 64, max(nc, 2)
    hd = _c1(w, h, bits)
    fm = 'r32f' if nc == 1 else 'rg32f'
    lines = []
    if tb:
        for name in (x7, x9):
            lines += [f'//!TEXTURE {name}', f'//!SIZE {w} {h}', f'//!FORMAT {fm}', '//!STORAGE', '']
    lines += [f'//!BUFFER {b9}', f'//!VAR uint {tag}a0[{nh}]', f'//!VAR uint {tag}b0[{ns}]',
              f'//!VAR uint {tag}c0[{n3}]']
    if tb:
        lines += [f'//!VAR uint {tag}z0[{ns + nc}]']
    lines += ['//!STORAGE', '']

    def ph(n, save, size, compute, binds=(), a1=True, n4=1, p8=False):
        out = [f'//!HOOK {hook}', f'//!DESC {PASS_PREFIX} {tag} {n}', g0, '//!BIND HOOKED']
        out += [f'//!BIND {b}' for b in ([b9] if a1 else []) + [b for b in binds]]
        if save:
            out += [f'//!SAVE {save}', f'//!WIDTH {size[0]}', f'//!HEIGHT {size[1]}', f'//!COMPONENTS {n4}']
        out += ['//!PERSIST'] if p8 else []
        out += [f'//!COMPUTE {compute}', '']
        return out

    lines += ph(1, f'{p9}_1', (1, 1), f'1 1 {N2} 1')
    lines += hd + [f'''void hook()
{{
    uint t = gl_LocalInvocationIndex;
    for (uint i = t; i < {nh}u; i += {N2}u)
        {tag}a0[i] = 0u;
    for (uint i = t; i < {ns}u; i += {N2}u)
        {tag}b0[i] = 0u;
    if (t < {n3}u)
        {tag}c0[t] = 0u;
    if (t == 0u)
        imageStore(out_image, ivec2(0), vec4(0.0));
}}
''']
    lines += ph(2, f'{p9}_2', (gx, gy), '1 1 8 8', [f'{p9}_1'])
    c2 = _c2(nc, l1)
    lines += hd + [c2, f'''void hook()
{{
    uint t = gl_LocalInvocationIndex;
    ivec2 g = ivec2(gl_WorkGroupID.xy);
    g1(g * {B * s0});
    if (t < {nc}u) {{
        float e = r9[t][3];
        if (g3(e, r9[t][0])) {{
            int h7 = clamp(int(floor(g4(e))), 0, {H0 - 1});
            atomicAdd({tag}a0[t * {H0}u + uint(h7)], 1u);
        }}
    }}
    if (t == 0u)
        imageStore(out_image, g, vec4(0.0));
}}
''']
    lines += ph(3, f'{p9}_3', (gx, gy), '1 1 8 8', [f'{p9}_2'])
    n8 = H0 // 8
    h8 = ' + '.join(f'{tag}a0[t * 8u + {j}u]' for j in range(8))
    lines += hd + [c2, f'''shared uint h0[{n8 * nc}];

float g5(uint b7)
{{
    uint n7 = 0u;
    uint b6 = b7 / 8u;
    for (uint i = 0u; i < {n8}u; i++)
        n7 += h0[b6 + i];
    float y7 = {_f(Q)} * float(n7);
    uint m7 = 0u;
    for (uint j = 0u; j < {n8}u; j++) {{
        uint p = h0[b6 + j];
        if (n7 > 0u && float(m7 + p) >= y7) {{
            for (uint i = j * 8u; i < (j + 1u) * 8u; i++) {{
                uint n = {tag}a0[b7 + i];
                if (float(m7 + n) >= y7)
                    return float(i) + (y7 - float(m7)) / float(max(n, 1u));
                m7 += n;
            }}
            return -1.0;
        }}
        m7 += p;
    }}
    return -1.0;
}}

shared uint s9[{nc}];

void hook()
{{
    uint t = gl_LocalInvocationIndex;
    ivec2 g = ivec2(gl_WorkGroupID.xy);
    if (t < {n8 * nc}u)
        h0[t] = {h8};
    g1(g * {B * s0});
    if (t < {nc}u) {{
        float e = r9[t][3];
        s9[t] = (g3(e, r9[t][0]) && g4(e) <= g5(t * {H0}u)) ? 1u : 0u;
    }}
    barrier();
    for (int c = 0; c < {nc}; c++) {{
        float v = x8[c][t];
        uint q = uint(floor(min(v * v, {_f(C0)}) * {_f(f0)} + 0.5));
        if (s9[c] != 0u)
            atomicAdd({tag}b0[c * 64 + int(t)], q);
    }}
    if (t < {nc}u && s9[t] != 0u)
        atomicAdd({tag}c0[t], 1u);
    if (t == 0u)
        imageStore(out_image, g, vec4(0.0));
}}
''']
    fl = (1.0 / (1 << (bits - 8))) ** 2 / 12.0 + F0 * F0
    v0, v3, v4 = _c11(tag, nc, k, fl, f0, s2, d2, N2 if tb else n2)
    if not tb:
        lines += ph(4, None, None, f'{tl} {tl} 16 {ny}', [f'{p9}_3'])
        lines += hd + [_c4(nc, kp, tl, n2, v0, v3, v4, z1=z1)]
        return lines
    lines += ph(6, f'{p9}_6', (1, 1), '1 1 128 1', [f'{p9}_3'])
    lines += hd + [f'''{v0}

void hook()
{{
    uint t = gl_LocalInvocationIndex;
{v3}
{v4}
    if (t < {ns}u)
        {tag}z0[t] = floatBitsToUint(w0[t]);
    if (t < {nc}u) {{
        float s = 0.0;
        for (uint uv = 0u; uv < 64u; uv++)
            if ((uv >> 3u) + (uv & 7u) >= 2u)
                s += w0[t * 64u + uv] * w0[t * 64u + uv];
        {tag}z0[{ns}u + t] = floatBitsToUint(sqrt(s / 61.0) / {_f(k)});
    }}
    barrier();
    if (t == 0u)
        imageStore(out_image, ivec2(0), vec4(0.0));
}}
''']
    tw, th = -(-w // 16), -(-h // 16)
    lines += ph(9, f'{p9}_9', (tw, th), '1 1 16 16', [f'{p9}_6', x7, x9, f'{p9}_8_PREV', f'NEXT_{hook}'])
    lines += hd + [_c12(hook, tag, nc, tb, p9, x7, x9)]
    lines += ph(4, f'{p9}_8', (w, h), f'{tl} {tl} 16 {ny}', [f'{p9}_9', x7, x9], n4=4, p8=True)
    v4 = f'''    for (uint i = t; i < {ns}u; i += {n2}u)
        w0[i] = uintBitsToFloat({tag}z0[i]);
    barrier();'''
    lines += hd + [_c4(nc, kp, tl, n2, f'shared float w0[{ns}];', '', v4, (x7, x9), z1)]
    lines += ph(5, None, None, '16 16', [f'{p9}_8'], a1=False)
    lines += hd + [_c15(p9, nc, kp)]
    return lines


def _c11(tag, nc, k, fl, f0, s2, d2, n2):
    nt = nc * 64
    v1 = f'''    for (uint i = t; i < {nt}u; i += {n2}u) {{
        uint c = i / 64u, uv = i % 64u;
        float n = float({tag}c0[c]);
        float s = sqrt(float({tag}b0[i]) / ({_f(f0)} * max(n, 1.0)));
        uint u = uv >> 3u, v = uv & 7u;
        w0[i] = s / (u + v >= 2u ? {_f(B1)} : 1.0);
    }}'''
    v2 = f'''    for (uint i = t; i < {nt}u; i += {n2}u) {{
        uint c = i / 64u;
        w0[i] = float({tag}b0[i]) / ({_f(f0)} * max(float({tag}c0[c]), 1.0));
    }}
    barrier();
    if (t < {nc}u) {{
        float a = 0.0, b = 0.0;
        for (uint uv = 0u; uv < 64u; uv++)
            if ((uv >> 3u) + (uv & 7u) >= 2u) {{
                float x = w0[t * 64u + uv];
                a += x;
                b += x * x;
            }}
        float m = clamp(a * a / max(b, 1e-30), 1.0, 64.0);
        int j = min(int(m), 63);
        w4[t] = W5[j - 1] + (m - float(j)) * (W5[j] - W5[j - 1]);
    }}
    barrier();
    for (uint i = t; i < {nt}u; i += {n2}u) {{
        uint c = i / 64u, uv = i % 64u;
        w0[i] = sqrt(w0[i]) / ((uv >> 3u) + (uv & 7u) >= 2u ? w4[c] : 1.0);
    }}'''
    v3 = v2 if d2 else v1
    if s2:
        v4 = f'''    for (uint i = t; i < {nt}u; i += {n2}u)
        w0[i] = {_f(k)} * (i % 64u == 0u ? 0.0 : max(sqrt(max(w0[i] * w0[i] - {_f(fl)}, 0.0)), {_f(s2)}));'''
    else:
        v4 = f'''    for (uint i = t; i < {nt}u; i += {n2}u)
        w0[i] = {_f(k)} * sqrt(max(w0[i] * w0[i] - {_f(fl)}, 0.0));'''
    v7 = ''
    if d2:
        v7 = (f'const float W5[64] = float[64]({", ".join(_f(x) for x in T1)});\n'
              f'shared float w4[{nc}];\n')
    v8 = f'''    if (t < {nc}u) {{
        uint o = t * 64u;
        float s = 0.5 * (w0[o + 9u] + 0.5 * (w0[o + 2u] + w0[o + 16u]));
        w0[o + 1u] = s;
        w0[o + 8u] = s;
        w0[o] = 0.0;
    }}'''
    return v7 + f'shared float w0[{nt}];', v3, f'''    barrier();
{v8}
    barrier();
{v4}
    barrier();'''


def _c12(hook, tag, nc, tb, p9, x7, x9):
    q1, q2, q3, q4, q5 = tb
    n9 = f'NEXT_{hook}'
    cm, ty = ('x', 'float') if nc == 1 else ('xy', 'vec2')
    return f'''shared float h5[{nc}];

vec4 h1(ivec2 q)
{{
    return texelFetch(HOOKED_raw, clamp(q, ivec2(0), Z0 - 1), 0) * HOOKED_mul * S8;
}}

vec4 h2(ivec2 q)
{{
    return texelFetch({n9}_raw, min(clamp(q, ivec2(0), Z0 - 1), ivec2({n9}_size) - 1), 0) * {n9}_mul * S8;
}}

vec4 h3(ivec2 q)
{{
    vec4 v = texelFetch({p9}_8_PREV_raw, clamp(q, ivec2(0), Z0 - 1), 0);
    return vec4(v.x + v.z, v.y + v.w, 0.0, 0.0);
}}

vec4 h4(ivec2 q, bool nx)
{{
    vec4 s = vec4(0.0);
    for (int a = -1; a <= 1; a++)
        for (int b = -1; b <= 1; b++)
            s += nx ? h2(clamp(q + ivec2(b, a), ivec2(0), Z0 - 1)) : h1(clamp(q + ivec2(b, a), ivec2(0), Z0 - 1));
    return s / 9.0;
}}

shared {ty} h7[400], h8[400];
shared {ty} i1[324];

void hook()
{{
    uint t = gl_LocalInvocationIndex;
    if (t < {nc}u)
        h5[t] = uintBitsToFloat({tag}z0[{nc * 64}u + t]);
    barrier();
    if (t == 0u)
        imageStore(out_image, ivec2(gl_WorkGroupID.xy), vec4(0.0));
    bool hp = {p9}_8_PREV_valid != 0, hn = {n9}_valid != 0;
    ivec2 t0 = ivec2(gl_WorkGroupID.xy) * 16;
    for (uint j = t; j < 400u; j += 256u) {{
        ivec2 q = clamp(t0 + ivec2(j % 20u, j / 20u) - 2, ivec2(0), Z0 - 1);
        vec4 g0 = h4(q, false);
        h7[j] = hp ? abs(g0 - h3(q)).{cm} : {ty}(0.0);
        h8[j] = hn ? abs(g0 - h4(q, true)).{cm} : {ty}(0.0);
    }}
    barrier();
    for (uint l = t; l < 324u; l += 256u) {{
        ivec2 z = t0 + ivec2(l % 18u, l / 18u) - 1;
        ivec2 p = clamp(z, ivec2(0), Z0 - 1);
        ivec2 r = p - t0 + 1;
        vec4 dp = vec4(0.0), dn = vec4(0.0);
        for (int a = 0; a < 3; a++)
            for (int b = 0; b < 3; b++) {{
                int j = (r.y + a) * 20 + r.x + b;
                dp.{cm} += h7[j];
                dn.{cm} += h8[j];
            }}
        dp /= 9.0;
        dn /= 9.0;
        vec4 x = h1(p), yp = hp ? h3(p) : vec4(0.0), xn = hn ? h2(p) : vec4(0.0);
        vec4 xt = x, sc = vec4(1.0);
        for (int c = 0; c < {nc}; c++) {{
            float g8 = max(h5[c], 1e-3);
            float rp = dp[c] / ({_f(q2)} * g8), rn = dn[c] / ({_f(q4)} * g8);
            float wp = hp ? {_f(q1)} * clamp(1.0 - rp * rp, 0.0, 1.0) : 0.0;
            float wn = hn ? {_f(q3)} * clamp(1.0 - rn * rn, 0.0, 1.0) : 0.0;
            float e9 = 1.0 + wp + wn;
            xt[c] = (x[c] + wp * yp[c] + wn * xn[c]) / e9;
            sc[c] = sqrt(1.0 + wp * wp * {_f(q5 * q5)} + wn * wn) / e9;
        }}
        if (l % 18u >= 1u && l % 18u <= 16u && l / 18u >= 1u && l / 18u <= 16u && all(equal(z, p)))
            imageStore({x7}, p, xt);
        i1[l] = sc.{cm};
    }}
    barrier();
    ivec2 p = ivec2(gl_GlobalInvocationID.xy);
    if (any(greaterThanEqual(p, Z0)))
        return;
    vec4 s = vec4(0.0);
    for (int a = 0; a < 3; a++)
        for (int b = 0; b < 3; b++)
            s.{cm} += i1[(int(gl_LocalInvocationID.y) + a) * 18 + int(gl_LocalInvocationID.x) + b];
    imageStore({x9}, p, s / 9.0);
}}
'''


def _c15(p9, nc, kp):
    cm = 'xy'[:nc]
    return f'''void hook()
{{
    ivec2 p = ivec2(gl_GlobalInvocationID.xy);
    if (any(greaterThanEqual(p, ivec2(HOOKED_size))))
        return;
    vec4 o = texelFetch(HOOKED_raw, p, 0) * HOOKED_mul;
    if (all(lessThan(p, Z0))) {{
        vec4 v = texelFetch({p9}_8_raw, p, 0);
        vec4 x = o * S8, y = vec4(v.x + v.z, v.y + v.w, 0.0, 0.0);
        vec4 r = (y + {_f(kp)} * (x - y)) / S8;
        o.{cm} = r.{cm};
    }}
    imageStore(out_image, p, Z2(o));
}}
'''


def _c16(T, n2, ix, x6):
    n = T * T
    if x6:
        v = f'w1[0][m4 ? {7 * (T + 14) + 7} : {ix}]'
        out = f'''    for (uint j = t; j < (m4 ? 1u : {n}u); j += {n2}u) {{
        int k = int(j);
        ivec2 lp = ivec2(k % {T}, k / {T});
        if (all(lessThan(t0 + lp, Z0)))
            w1[0][{ix}] = f9(c, lp);
    }}
    barrier();'''
    else:
        v = 'm4 ? m1[0] : f9(c, lp)'
        out = '''    if (m4 && t == 0u)
        m1[0] = f9(c, ivec2(0));
    barrier();'''
    sv = []
    for i, j in enumerate(range(0, n, n2)):
        sv.append(f'    float s{i} = 0.0;')
        if x6:
            st = f'''            if (all(lessThan(p, Z0))) {{
                float z = {v};
                if (c == 0)
                    s{i} = z;
                else {{
                    vec2 v = vec2(s{i}, z);
                    vec2 h = unpackHalf2x16(packHalf2x16(v));
                    imageStore(out_image, p, vec4(h, v - h));
                }}
            }}'''
        else:
            st = f'''            if (all(lessThan(p, ivec2(HOOKED_size)))) {{
                bool ok = all(lessThan(p, Z0));
                if (c == 0) {{
                    if (ok)
                        s{i} = {v};
                }} else {{
                    vec4 o = texelFetch(HOOKED_raw, p, 0) * HOOKED_mul;
                    if (ok)
                        o.xy = vec2(s{i}, {v});
                    imageStore(out_image, p, Z2(o));
                }}
            }}'''
        out += f'''
    {{
        int k = int(t) + {j};
        if (k < {n}) {{
            ivec2 lp = ivec2(k % {T}, k / {T});
            ivec2 p = t0 + lp;
{st}
        }}
    }}'''
    return '\n'.join(sv), out


def _c4(nc, kp, T, n2, v0, v3, v4, x6=None, z1=False):
    TI, TW, n6 = _c20(T)
    n7 = 1 if z1 else nc
    ch = '0' if z1 else 'c'
    n3, n4 = (1, nc * TI * TI) if n2 > N2 else (n7, TI * TI)

    def w1(c, i):
        if n2 > N2:
            return f'w1[0][{c} * {TI * TI} + ({i})]'
        return f'w1[{c}][{i}]'

    h6 = ' * h6' if x6 else ''
    w8 = [[f'p{i}{j}' for j in range(B)] for i in range(B)]
    r8 = [[f'q{i}{v}' for v in range(B)] for i in range(B)]
    c8 = [[f'c{u}{v}' for v in range(B)] for u in range(B)]
    bd = []
    for i in range(B):
        bd += [f'p{i}{j} = {w1(ch, f"ib + {i * TI + j}")};' for j in range(B)]
    for i in range(B):
        bd += _b2(w8[i], r8[i])
    for v in range(B):
        bd += _b2([r8[i][v] for i in range(B)], [c8[u][v] for u in range(B)])
    bd += ['int ot = c * 64;', 'float nz = 1.0;']
    for u in range(B):
        for v in range(B):
            if u == 0 and v == 0:
                continue
            n = u * 8 + v
            bd += [f'if (abs(c{u}{v}) > w0[ot + {n}]{h6}) nz += 1.0; else c{u}{v} = 0.0;']
    for u in range(B):
        bd += _b3(c8[u], r8[u])
    for j in range(B):
        bd += _b3([r8[u][j] for u in range(B)], [w8[i][j] for i in range(B)])
    bd += ['float wt = 1.0 / nz;', f'w3[{ch}][wi] = wt;', f'float sc = wt * {_f(F3)};']
    for i in range(B):
        for j in range(B):
            bd.append(f'atomicAdd(w2[{ch}][wi + {i * TW + j}], int(round(p{i}{j} * sc)));')
    dc = ('float ' + ', '.join(f'p{i}{j}' for i in range(B) for j in range(B)) + ';\n        float '
            + ', '.join(f'q{i}{j}' for i in range(B) for j in range(B)) + ';\n        float '
            + ', '.join(f'c{i}{j}' for i in range(B) for j in range(B)) + ';\n        float e0, e1, e2, e3, o0, o1, o2, o3;')
    wd = '\n        '.join(bd)
    ix = f'(lp.y + 7) * {TI} + lp.x + 7'
    if x6:
        m1 = ''
        e7 = [f'imageLoad({x6[0]}, q)', f'imageLoad({x6[1]}, m9(t0 + ivec2(ox, oy) + 4))']
        e7 = [f'{e}.x' if nc == 1 else f'(c == 0 ? {e}.x : {e}.y)' for e in e7]
        w9, h7 = e7[0], f'        float h6 = {e7[1]};\n'
    else:
        m1 = f'shared float m1[{nc}];\n'
        w9, h7 = 'Z1(q, c)', ''
    if z1:
        sv, v5 = _c16(T, n2, ix, x6)
    elif x6:
        jx = f'm4 ? {7 * TI + 7} : {ix}'
        sv = '\n            '.join(f'{w1(c, ix)} = f9({c}, lp);' for c in range(nc))
        st = '\n            '.join(f'o.{a} = {w1(c, jx)};' for c, a in enumerate('xy'[:nc]))
        v5 = f'''    for (uint j = t; j < (m4 ? 1u : {T * T}u); j += {n2}u) {{
        int k = int(j);
        ivec2 lp = ivec2(k % {T}, k / {T});
        if (all(lessThan(t0 + lp, Z0))) {{
            {sv}
        }}
    }}
    barrier();
    for (uint i = t; i < {T * T}u; i += {n2}u) {{
        int k = int(i);
        ivec2 lp = ivec2(k % {T}, k / {T});
        ivec2 p = t0 + lp;
        if (all(lessThan(p, Z0))) {{
            vec4 o = vec4(0.0);
            {st}
            vec2 h = unpackHalf2x16(packHalf2x16(o.xy));
            imageStore(out_image, p, vec4(h, o.xy - h));
        }}
    }}'''
    else:
        st = '\n            '.join(f'o.{a} = m4 ? m1[{c}] : f9({c}, lp);' for c, a in enumerate('xy'[:nc]))
        v5 = f'''    if (m4 && t < {nc}u)
        m1[t] = f9(int(t), ivec2(0));
    barrier();
    for (uint i = t; i < {T * T}u; i += {n2}u) {{
        int k = int(i);
        ivec2 lp = ivec2(k % {T}, k / {T});
        ivec2 p = t0 + lp;
        if (any(greaterThanEqual(p, ivec2(HOOKED_size))))
            continue;
        vec4 o = texelFetch(HOOKED_raw, p, 0) * HOOKED_mul;
        if (all(lessThan(p, Z0))) {{
            {st}
        }}
        imageStore(out_image, p, Z2(o));
    }}'''
    m2 = '''    if (d6 != 0u)
        atomicOr(m0[t % 8u], 1u);
    barrier();'''
    m3 = '(m0[0] | m0[1] | m0[2] | m0[3] | m0[4] | m0[5] | m0[6] | m0[7]) == 0u'
    m5 = 'c == 0 ? d.x : d.y' if z1 else ('d.x' if nc == 1 else 'd.x | d.y')
    v6 = f'''{m2}
    bool m3 = {m3};
    barrier();
    if (m3) {{
        uvec4 m5 = floatBitsToUint(imageLoad({x6[1]}, m9(t0 - 3)));
        for (uint i = t; i < {TW * TW}u; i += {n2}u) {{
            ivec2 q = m9(t0 - 3 + ivec2(i % {TW}u, i / {TW}u));
            uvec4 d = floatBitsToUint(imageLoad({x6[1]}, q)) ^ m5;
            d6 |= {m5};
        }}
    }}
''' if x6 else ''
    hd = f'''{v0}
shared float w1[{n3}][{n4}];
shared uint m0[8];
{m1}shared int w2[{n7}][{n6}];
shared float w3[{n7}][{TW * TW}];

ivec2 m9(ivec2 q)
{{
    q = abs(q);
    return max(min(q, 2 * (Z0 - 1) - q), ivec2(0));
}}

float f9(int c, ivec2 lp)
{{
    float ws = 0.0;
    for (int a = 0; a < 8; a++)
        for (int b = 0; b < 8; b++)
            ws += w3[{ch}][(lp.y + 7 - a) * {TW} + lp.x + 7 - b];
    float u9 = float(w2[{ch}][(lp.y + 7) * {TW} + lp.x + 7]) / ({_f(F3)} * ws);
    float v = {w1(ch, ix)};
    return {'u9' if x6 else f'(u9 + {_f(kp)} * (v - u9)) / S8'};
}}

void hook()
{{
    uint t = gl_LocalInvocationIndex;
'''
    a0 = '    if (t < 8u) m0[t] = 0u;'
    t0 = f'    ivec2 t0 = ivec2(gl_WorkGroupID.xy) * {T};\n{v3}\n'
    f1 = '' if z1 else f'for (int c = 0; c < {nc}; c++)\n            '
    b1 = '    barrier();\n' if z1 else v4
    b2 = '' if z1 else f'        int c = m4 ? int(jb >> 6) : int(jb / {TW * TW}u);\n'
    b3 = 'int(jb)' if z1 else f'int(jb % {TW * TW}u)'
    bd = f'''    for (uint i = t; i < {TI * TI}u; i += {n2}u) {{
        ivec2 q = m9(t0 - 7 + ivec2(int(i % {TI}u), int(i / {TI}u)));
        {f1}{w1(ch, "i")} = {w9};
    }}
    for (uint i = t; i < {n6}u; i += {n2}u)
        {f1}w2[{ch}][i] = 0;
{b1}
    uint d6 = 0u;
    for (uint i = t; i < {TI * TI}u; i += {n2}u)
        {f1}d6 |= floatBitsToUint({w1(ch, "i")}) ^ floatBitsToUint({w1(ch, "0")});
{v6}{m2}
    bool m4 = {m3};
    for (uint jb = t; jb < (m4 ? {n7 * 64}u : {n7 * TW * TW}u); jb += {n2}u) {{
{b2}        int wi = m4 ? int(((jb >> 3) & 7u) * {TW}u + (jb & 7u)) : {b3};
        int ox = wi % {TW} - 7, oy = wi / {TW} - 7;
        if (t0.x + ox >= Z0.x || t0.y + oy >= Z0.y) {{
            w3[{ch}][wi] = 0.0;
            continue;
        }}
{h7}        int ib = (oy + 7) * {TI} + ox + 7;
        {dc}
        {wd}
    }}
    barrier();
{v5}'''
    if z1:
        b4 = '    ' + '\n    '.join((a0 + '\n' + bd).split('\n'))
        return (hd + t0 + v4 + '\n' + sv + '\n    for (int c = 0; c < 2; c++) {\n' + b4
                + '\n        barrier();\n    }\n}\n')
    return hd + a0 + '\n' + t0 + bd + '\n}\n'


def generate(w, h, bits=8, sub=(2, 2), strength=DEFAULT, chroma=True, params=None, after='', *, small=False, large=False, vulkan=False):
    if small and large:
        raise ValueError('small and large')
    p = dict(PRESETS[strength], **(params or {}))
    p0, p1 = float(p['p0']), float(p['p1'])
    p2, p3, p5 = float(p.get('p2', p1)), float(p.get('p3', 0.0)), bool(p.get('p5', False))
    tb = tuple(float(p[k]) for k in ('p6', 'p7', 'p8', 'p10', 'p11')) if 'p6' in p else None
    out = [TITLE, LICENCE, '']
    m6, o6 = made_for([(w, h)], bits, sub), [('strength', strength, STRENGTHS)]
    if after:
        if tb:
            raise ValueError(f'{strength} {AFTER_LAYER}')
        out += _c9(w, h, bits, _S9[after], p0, p1, p2, p3, float(p.get('p4', 0.0)), p5, small, large)
        return with_header('\n'.join(out), 'Denoise', m6, o6, VERSION)
    out += _c3('LUMA', 'Y', w, h, 1, bits, p0, p1, True, p3, p5, tb, small, large)
    if chroma:
        cw, ch = _c17(w, h, sub)
        z1 = vulkan and not small and _c18(cw, ch)
        out += _c3('CHROMA', 'C', cw, ch, 2, bits, p0, p2, False, float(p.get('p4', 0.0)), p5, tb, small, large, z1)
    return with_header('\n'.join(out), 'Denoise', m6, o6, VERSION)


_S9 = {'left': (0.0, 0.5), 'top-left': (0.0, 0.0), 'centre': (0.5, 0.5)}
_K9 = (0.2627, 0.6780, 0.0593)


def _t9(o):
    return ((-1, 0.25), (0, 0.5), (1, 0.25)) if o == 0.0 else ((0, 0.5), (1, 0.5))


def _c10(l0, s0, o0, z0, g7=None):
    q5 = '\n'.join(l0).split('//!HOOK ')
    r5 = [q5[0]]
    for i, q in enumerate(q5[1:]):
        h5, s5, b5 = q.partition('\n//!COMPUTE')
        h5 = h5.replace('//!BIND HOOKED', f'//!BIND HOOKED\n//!BIND {s0}')
        if g7:
            h5 = '\n'.join(g7 if ln.startswith('//!WHEN ') else ln for ln in h5.split('\n'))
        if i == len(q5) - 2:
            h5 += f'\n//!SAVE {o0}\n//!WIDTH {z0[0]}\n//!HEIGHT {z0[1]}\n//!COMPONENTS 4'
        for a in ('raw', 'mul', 'size'):
            b5 = b5.replace(f'HOOKED_{a}', f'{s0}_{a}')
        r5.append(h5 + s5 + b5)
    return '//!HOOK '.join(r5).split('\n')


def _c9(w, h, bits, s6, p0, p1, p2, p3, p4, p5, small, large):
    kr, kg, kb = _K9
    sx, sy = s6
    cw, ch = -(-w // 2), -(-h // 2)
    g0 = plane_gate(w, h)
    a0, a1, a2, a3 = 'LUXACRIS_DNZ_X1', 'LUXACRIS_DNZ_X2', 'LUXACRIS_DNZ_X3', 'LUXACRIS_DNZ_X4'
    out = ['//!HOOK MAIN', f'//!DESC {PASS_PREFIX} 1', g0, '//!BIND HOOKED', f'//!SAVE {a0}', f'//!WIDTH {w}',
           f'//!HEIGHT {h}', '//!COMPONENTS 1', '//!COMPUTE 16 16', '', f'''void hook()
{{
    ivec2 p = ivec2(gl_GlobalInvocationID.xy);
    if (any(greaterThanEqual(p, ivec2({w}, {h}))))
        return;
    vec3 c = texelFetch(HOOKED_raw, p, 0).rgb * HOOKED_mul;
    imageStore(out_image, p, vec4((876.0 * dot(c, vec3({kr}, {kg}, {kb})) + 64.0) / 1023.0, 0.0, 0.0, 0.0));
}}
''']
    a9 = '\n'.join(f'    s += {_f(wx * wy)} * v9(o + ivec2({dx}, {dy}));' for dy, wy in _t9(sy) for dx, wx in _t9(sx))
    out += ['//!HOOK MAIN', f'//!DESC {PASS_PREFIX} 2', g0, '//!BIND HOOKED', f'//!SAVE {a1}', f'//!WIDTH {cw}',
            f'//!HEIGHT {ch}', '//!COMPONENTS 2', '//!COMPUTE 16 16', '', f'''vec2 v9(ivec2 q)
{{
    vec3 c = texelFetch(HOOKED_raw, clamp(q, ivec2(0), ivec2({w - 1}, {h - 1})), 0).rgb * HOOKED_mul;
    float y = dot(c, vec3({kr}, {kg}, {kb}));
    return vec2((c.b - y) / {_f(2 * (1 - kb))}, (c.r - y) / {_f(2 * (1 - kr))});
}}

void hook()
{{
    ivec2 k = ivec2(gl_GlobalInvocationID.xy);
    if (any(greaterThanEqual(k, ivec2({cw}, {ch}))))
        return;
    ivec2 o = 2 * k;
    vec2 s = vec2(0.0);
{a9}
    imageStore(out_image, k, vec4((896.0 * s + 512.0) / 1023.0, 0.0, 0.0));
}}
''']
    out += _c10(_c3('MAIN', 'Y', w, h, 1, bits, p0, p1, True, p3, p5, small=small, large=large), a0, a2, (w, h))
    out += _c10(_c3('MAIN', 'C', cw, ch, 2, bits, p0, p2, False, p4, p5, small=small, large=large), a1, a3, (cw, ch), g0)
    out += ['//!HOOK MAIN', f'//!DESC {PASS_PREFIX} 3', g0, '//!BIND HOOKED', f'//!BIND {a0}', f'//!BIND {a1}',
            f'//!BIND {a2}', f'//!BIND {a3}', '//!COMPUTE 16 16', '', f'''vec2 d9(ivec2 k)
{{
    k = clamp(k, ivec2(0), ivec2({cw - 1}, {ch - 1}));
    return texelFetch({a3}_raw, k, 0).xy * {a3}_mul - texelFetch({a1}_raw, k, 0).xy * {a1}_mul;
}}

void hook()
{{
    ivec2 p = ivec2(gl_GlobalInvocationID.xy);
    if (any(greaterThanEqual(p, ivec2(HOOKED_size))))
        return;
    vec4 o = texelFetch(HOOKED_raw, p, 0) * HOOKED_mul;
    if (any(greaterThanEqual(p, ivec2({w}, {h})))) {{
        imageStore(out_image, p, o);
        return;
    }}
    float d0 = (texelFetch({a2}_raw, p, 0).x * {a2}_mul - texelFetch({a0}_raw, p, 0).x * {a0}_mul) * {_f(1023 / 876)};
    vec2 t = (vec2(p) - vec2({_f(sx)}, {_f(sy)})) * 0.5;
    ivec2 k = ivec2(floor(t));
    vec2 f = t - vec2(k);
    vec2 d = mix(mix(d9(k), d9(k + ivec2(1, 0)), f.x), mix(d9(k + ivec2(0, 1)), d9(k + ivec2(1, 1)), f.x), f.y)
             * {_f(1023 / 896)};
    float r = d0 + {_f(2 * (1 - kr))} * d.y, b = d0 + {_f(2 * (1 - kb))} * d.x;
    o.rgb += vec3(r, (d0 - {kr} * r - {kb} * b) / {kg}, b);
    imageStore(out_image, p, o);
}}
''']
    return out


def _c8(fmt, strength, directory, params=None, small=False, large=False, vulkan=False):
    if not fmt.supported:
        raise ValueError(fmt.reason)
    text = generate(fmt.width, fmt.height, fmt.bits, fmt.sub, strength, params=params, after=fmt.after,
                    small=small, large=large, vulkan=vulkan)
    digest = hashlib.sha256(text.encode()).hexdigest()[:12]
    f5 = f'-el-{fmt.after}' if fmt.after else ''
    path = Path(directory) / (f'denoise-{fmt.width}x{fmt.height}-{fmt.bits}bit-{fmt.sub[0]}{fmt.sub[1]}-'
                              f'{strength}{f5}-{digest}.glsl')
    return path, text


def shader_path(fmt, strength, directory, *, small=False, large=False, vulkan=False):
    return _c8(fmt, strength, directory, small=small, large=large, vulkan=vulkan)[0]


def shader_file(fmt, strength, directory, params=None, *, small=False, large=False, vulkan=False):
    path, text = _c8(fmt, strength, directory, params, small, large, vulkan)
    if not path.is_file():
        path.parent.mkdir(parents=True, exist_ok=True)
        write_once(path, text)
    return path
