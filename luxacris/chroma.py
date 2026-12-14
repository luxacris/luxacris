# SPDX-License-Identifier: GPL-3.0-only
# Copyright 2026 The Lux Acris authors
"""Chroma: the default chroma upscaler for 4:2:0 video, an mpv/libplacebo (gpu-next) shader. It
is the Rescale pipeline's chroma choice `chroma`, Chroma · detail (config.CHROMA_SCALERS, config.DEFAULT_CHROMA);
docs/local-player-design.md 11.18 says when it runs and what it costs.

Integration for a player that controls mpv:

    where, why = siting(video_params)              # None and the reason when it cannot run
    path = shader_file(where, cache_dir, double, api=api)   # in glsl-shaders, at config.PIPELINE's "chroma" place

Choose the siting (SITINGS) from the stream's chroma location (LOCATIONS). Pass the GPU API or
mpv context to choose the program for that renderer. With the doubler loaded, `double` (Double)
names the source size and the doubler's threshold. The file is generated in Python and named by a
digest of its text.
"""
import hashlib
from functools import lru_cache
from pathlib import Path
from typing import NamedTuple

from .gpu_context import context_api
from .hook_gate import PAD
from .pixel_formats import EL_COMPOSED, FIRST_FRAME, any_layout, decoded, layer_reason, layout as _layout
from .shader_write import made_for, neutral_names, plain, with_header, write_once

__all__ = ['BASE_LAYER', 'CUSTOM', 'Double', 'FOR_420', 'LOCATIONS', 'PREFIX', 'SITINGS', 'VERSION', 'generate',
           'layout', 'on_base_layer', 'passes', 'shader_file', 'shader_path', 'siting']

TITLE = '// Lux Acris Chroma'
LICENCE = ('// SPDX-' 'License-Identifier: GPL-3.0-only\n'
           '// Copyright 2026 The Lux Acris authors\n'
           '// Source code: Lux Acris, see its LuxAcris-SOURCE-OFFER.txt')
VERSION = 3
PREFIX = 'luxacris chroma'
# Chroma sitings the shader is made for: (x, y) of a chroma sample in luma pixels from its 2x2 block.
SITINGS = {'left': (0.0, 0.5), 'top-left': (0.0, 0.0), 'centre': (0.5, 0.5)}
# mpv's chroma-location (video-params) -> siting. mpv plays an untagged stream ('unknown') as left.
LOCATIONS = {'mpeg2/4/h264': 'left', 'unknown': 'left', 'uhd': 'top-left', 'mpeg1/jpeg': 'centre'}

_K = {
    0.0: (0, (1.000000000,)),
    0.125: (-2, (0.012363562, -0.074181370, 0.966647353, 0.119701331, -0.029437051, 0.004906175)),
    0.25: (-2, (0.019063995, -0.114383971, 0.879410885, 0.268615431, -0.063247608, 0.010541268)),
    0.375: (-2, (0.021166642, -0.126999850, 0.752140027, 0.432892868, -0.095039623, 0.015839937)),
    0.5: (-2, (0.019736842, -0.118421053, 0.598684211, 0.598684211, -0.118421053, 0.019736842)),
    0.625: (-2, (0.015839937, -0.095039623, 0.432892868, 0.752140027, -0.126999850, 0.021166642)),
    0.75: (-2, (0.010541268, -0.063247608, 0.268615431, 0.879410885, -0.114383971, 0.019063995)),
    0.875: (-2, (0.004906175, -0.029437051, 0.119701331, 0.966647353, -0.074181370, 0.012363562)),
}
_S = {
    0.0: ((-3, -0.034716910), (-1, 0.281226096), (0, 0.506981628), (1, 0.281226096), (3, -0.034716910)),
    0.5: ((-3, -0.017661453), (-2, -0.034616449), (-1, 0.070391665), (0, 0.481886238), (1, 0.481886238),
          (2, 0.070391665), (3, -0.034616449), (4, -0.017661453)),
}
_E = (6.115454e-05, 3.057727e-05, 7.644318e-06, 9.555397e-05)
_G = (0.15, 0.7, 0.97, 0.3)
_T = ('LUXACRIS_C1', 'LUXACRIS_C2', 'LUXACRIS_C3', 'LUXACRIS_C4', 'LUXACRIS_C5')


class Double(NamedTuple):
    """The doubler that runs before: its source picture size and threshold (doubler.shader_file's
    fmt.width, fmt.height and activate)."""
    width: int
    height: int
    activate: float


FOR_420 = '4:2:0 video only'
# One of the user's own shaders hooks the chroma planes or resizes the luma plane (the player reads
# that from the shader: luxacris.user_shaders.Shader.chroma_conflict).
CUSTOM = 'one of your shaders works on the chroma or resizes the luma'
# Where it runs with a Dolby Vision full enhancement layer (on_base_layer): docs/dev/names.md.
BASE_LAYER = 'on the Dolby Vision base layer'


def siting(video_params, layer=None):
    """(siting, '') for a 4:2:0 video whose chroma location the shader is made for, else (None, why):
    the Dolby Vision enhancement layer's reason where it is not identified (`layer`:
    pixel_formats.layer_reason), FIRST_FRAME before the first frame, the bit depth for a 4:2:0 video
    at one it does not take ('16-bit video not supported'), FOR_420 for any other layout, or the
    chroma location it is not made for. With a full enhancement layer added after the shader
    (EL_COMPOSED) it runs on the base layer (on_base_layer)."""
    p = video_params or {}
    why = '' if layer == EL_COMPOSED else layer_reason(layer)
    if why:
        return None, why
    fmt = decoded(p)
    if fmt is None:
        return None, FIRST_FRAME
    lay = _layout(fmt)
    if lay is None:
        other = any_layout(fmt)
        if other is not None and other[1] == (2, 2):
            return None, f'{other[0]}-bit video not supported'
    if lay is None or tuple(lay[1]) != (2, 2):
        return None, FOR_420
    location = p.get('chroma-location') or 'unknown'
    where = LOCATIONS.get(location)
    if where is None:
        return None, f'chroma siting {location} not supported'
    return where, ''


def on_base_layer(layer):
    """Chroma, where it runs, works on the Dolby Vision base layer: mpv adds the full enhancement
    layer (EL_COMPOSED) after it. Said as BASE_LAYER on its line and in the Playback log."""
    return layer == EL_COMPOSED


def passes(double=False):
    """The pass names (//!DESC) that run: at the picture's size, or (`double`) where Double runs."""
    return tuple(f'{PREFIX} {n}' for n in ((1, 2, 3, 5, 6, 7) if double else (1, 2, 3, 4)))


def _f(x):
    return f'{x:.9f}'


def _v(x, y):
    return f'vec2({_f(x)}, {_f(y)})'


def _head(n, binds, save=None, width='HOOKED.w', height='HOOKED.h', comps=None, when=None, align=False):
    lines = ['//!HOOK CHROMA', '//!BIND HOOKED', *(f'//!BIND {b}' for b in binds)]
    lines += [f'//!SAVE {save}'] if save else []
    lines += [f'//!WIDTH {width}', f'//!HEIGHT {height}']
    lines += [f'//!COMPONENTS {comps}'] if comps else []
    lines += ['//!OFFSET ALIGN'] if align else []
    lines += [f'//!WHEN {when}'] if when else []
    return lines + [f'//!DESC {PREFIX} {n}']


def _phases(s, n):
    out = []
    for j in range(n):
        v = (((j * 0.5 - 0.25) if n == 4 else j) - s) * 0.5
        off, weights = _K[v % 1.0]
        out.append([(int(v // 1) + off + i, w) for i, w in enumerate(weights)])
    return out


def _sum(taps, read, kind=None, initial=None):
    if kind is None:
        return ' + '.join(f'{_f(w)} * {read(o)}' for o, w in taps)
    value = initial
    for o, w in taps:
        if value is None:
            value = f'{_f(w)} * {read(o)}'
        else:
            value = f'fma({kind}({_f(w)}), {read(o)}, {value})'
    return value


def _offsets(groups):
    return sorted({o for group in groups for o, _ in group})


def _read(t, pos, sw):
    return f'(texelFetch({t}_raw, clamp({pos}, ivec2(0), ivec2({t}_size) - 1), 0).{sw} * {t}_mul)'


def _p1(sx, sy, compute=False, when=None):
    if compute:
        body = ['//!COMPUTE 8 16 8 16', 'void hook()', '{',
                '    ivec2 k = ivec2(gl_GlobalInvocationID.xy);',
                '    if (any(greaterThanEqual(k, ivec2(HOOKED_size)))) return;']
    else:
        body = ['vec4 hook()', '{', '    ivec2 k = ivec2(floor(HOOKED_pos * HOOKED_size));']
    body += ['    float s = 0.0;', '    float r;']
    for y, wy in _S[sy]:
        value = _sum(_S[sx], lambda x: _read('LUMA', f'2 * k + ivec2({x}, {y})', 'x'))
        body += [f'    r = {value};', f'    s += {_f(wy)} * r;']
    result = 'vec4(s - 0.5, c - 0.5, 0.0)'
    body += ['    vec2 c = HOOKED_tex((vec2(k) + 0.5) * HOOKED_pt).xy;',
             f'    imageStore(out_image, k, {result});' if compute else f'    return {result};', '}']
    return _head(1, ['LUMA'], _T[0], comps=3, when=when) + body


def _p2():
    t = _T[0]
    return _head(2, [t], _T[1], comps=2) + [
        'vec4 hook()', '{',
        '    ivec2 k = ivec2(floor(HOOKED_pos * HOOKED_size));',
        f'    vec3 c0 = texelFetch({t}_raw, k, 0).xyz;',
        '    vec3 m = vec3(0.0);', '    vec3 q = vec3(0.0);', '    vec2 x = vec2(0.0);',
        '    for (int j = -1; j <= 1; j++)',
        '    for (int i = -1; i <= 1; i++) {',
        f'        vec3 v = texelFetch({t}_raw, clamp(k + ivec2(i, j), ivec2(0), ivec2({t}_size) - 1), 0).xyz - c0;',
        '        m += v;', '        q += v * v;', '        x += v.x * v.yz;',
        '    }',
        '    m /= 9.0;', '    q /= 9.0;', '    x /= 9.0;',
        '    float vl = max(q.x - m.x * m.x, 0.0);',
        '    vec2 vc = max(q.yz - m.yz * m.yz, 0.0);',
        '    vec2 cv = x - m.x * m.yz;',
        f'    vec2 g = clamp(cv * cv / ((vl + {_E[1]:.6e}) * (vc + {_E[2]:.6e})), 0.0, 1.0);',
        f'    g = {_f(_G[0])} + {_f(1.0 - _G[0])} * clamp((g - {_f(_G[1])}) * {_f(1.0 / (_G[2] - _G[1]))}, 0.0, 1.0);',
        f'    g = mix(g, vec2({_f(_G[3])}), {_E[3]:.6e} / (vc + {_E[3]:.6e}));',
        f'    return vec4(cv / (vl + {_E[0]:.6e}) * g, 0.0, 0.0);', '}']


def _p3():
    t = _T[1]
    return _head(3, [t], _T[4], comps=2) + [
        'vec4 hook()', '{',
        '    ivec2 k = ivec2(floor(HOOKED_pos * HOOKED_size));',
        '    vec2 s = vec2(0.0);',
        '    for (int j = -1; j <= 1; j++)',
        '    for (int i = -1; i <= 1; i++)',
        f'        s += texelFetch({t}_raw, clamp(k + ivec2(i, j), ivec2(0), ivec2({t}_size) - 1), 0).xy;',
        '    return vec4(s / 9.0, 0.0, 0.0);', '}']


def _p4(sx, sy, when, vk):
    w, h = 32, 4
    left = 2 if not sx else 3
    stride = w + left + 3
    tex, t = _T[0], _T[4]
    body = [
        f'//!COMPUTE {w*2} {h*2} {w} {h*2}',
        f'shared uvec3 rows[{stride*h}];',
        'void hook()', '{',
        f'    ivec2 base = ivec2(gl_WorkGroupID.xy) * ivec2({w}, {h});',
        '    int id = int(gl_LocalInvocationIndex);',
        f'    if (id < {stride*h}) {{',
        f'        ivec2 k = base + ivec2(id % {stride} - {left}, id / {stride});',
        '        k = clamp(k, ivec2(0), ivec2(HOOKED_size) - 1);']
    taps = _phases(sy, 2)
    for o in _offsets(taps):
        value = _read(tex, f'k + ivec2(0, {o})', 'xyz')
        body += [f'        vec3 v{o+3} = {value};']
    even, odd = (_sum(group, lambda o: f'v{o+3}', 'vec3' if sy else None) for group in taps)
    body += [f'        vec3 a = {even};']
    if sy:
        body += [f'        vec3 b = {odd};', '        if (k.y * 2 + 1 >= int(LUMA_size.y)) b = a;']
    else:
        body += ['        vec3 b = a;', f'        if (k.y * 2 + 1 < int(LUMA_size.y)) b = {odd};']
    for d in 'xyz':
        body += [f'        rows[id].{d} = packHalf2x16(vec2(a.{d}, b.{d}));']
    body += [
        '    }',
        '    barrier();',
        f'    ivec2 loc = ivec2(gl_LocalInvocationID.xy) % ivec2({w}, {h});',
        '    ivec2 q = base + loc;',
        '    if (any(greaterThanEqual(q, ivec2(HOOKED_size)))) return;',
        f'    int j = loc.y * {stride} + loc.x;',
        f'    int phase = int(gl_LocalInvocationID.y) / {h};',
        '    ivec2 p = q * 2;',
        '    ivec2 i = p + ivec2(phase, 0);',
        f'    vec2 l = vec2({_read("LUMA", "i", "x")}, {_read("LUMA", "i + ivec2(0, 1)", "x")});']
    for y in range(2):
        u = f'((vec2(i) + vec2(0.0, {y}.0) - {_v(sx, sy)}) * 0.5 + 0.5)'
        body += [f'    vec2 a{y} = {t}_tex({u} * {t}_pt).xy;']
    body += ['    vec2 rx, ry, rz;']
    fused = vk and sx != 0.0
    for x, group in enumerate(_phases(sx, 2)):
        body += ['    if (phase == 0) {' if not x else '    else {']
        for d in 'xyz':
            value = _sum(group, lambda o: f'unpackHalf2x16(rows[j + {o+left}].{d})',
                         'vec2' if fused else None, 'vec2(0.5)' if fused and d != 'x' else None)
            if vk and d == 'x':
                value = f'0.5 + ({value})'
            body += [f'        r{d} = {value};']
        body += ['    }']
    extra = '' if fused else '0.5 + '
    bias = '' if vk else '0.5 - '
    for y, d in enumerate('xy'):
        body += [f'    vec3 r{y} = vec3(rx.{d}, ry.{d}, rz.{d});',
                 f'    vec2 c{y} = r{y}.yz + {extra}a{y} * (l.{d} - {bias}r{y}.x);',
                 f'    imageStore(out_image, i + ivec2(0, {y}), vec4(c{y}, 0.0, 0.0));']
    head = _head(4, ['LUMA', tex, t], width='HOOKED.w 2 *', height='HOOKED.h 2 *', when=when, align=True)
    return head + body + ['}']


def _p56(n, sy, when):
    if n == 5:
        t, count, kind, sw = _T[0], 4, 'vec3', 'xyz'
        head = _head(5, ['LUMA', t], _T[2], height='LUMA.h 2 *', comps=3, when=when)
    else:
        t, count, kind, sw = 'LUMA', 2, 'float', 'x'
        head = _head(6, [t], _T[3], width='LUMA.w', height='LUMA.h 2 *', comps=1, when=when)
    body = [
        f'//!COMPUTE 8 {16*count} 8 16',
        'void hook()', '{',
        '    ivec2 k = ivec2(gl_GlobalInvocationID.xy);',
        f'    if (any(greaterThanEqual(k, ivec2({t}_size)))) return;',
        f'    ivec2 p = k * ivec2(1, {count});']
    taps = _phases(sy, count)
    for o in _offsets(taps):
        value = _read(t, f'k + ivec2(0, {o})', sw)
        body += [f'    {kind} v{o+3} = {value};']
    for i, group in enumerate(taps):
        value = _sum(group, lambda o: f'v{o+3}', kind)
        if n == 5:
            body += [f'    if (p.y + {i} < int(LUMA_size.y) * 2)',
                     f'        imageStore(out_image, p + ivec2(0, {i}), vec4({value}, 0.0));']
        else:
            body += [f'    imageStore(out_image, p + ivec2(0, {i}), vec4({value} - 0.5, 0.0, 0.0, 0.0));']
    return head + body + ['}']


def _p6(when):
    head = _head(6, ['LUMA'], _T[3], width='LUMA.w', height='LUMA.h 2 *', comps=1, when=when)
    body = [
        'vec4 hook()', '{',
        '    vec2 p = floor(HOOKED_pos * vec2(LUMA_size.x, LUMA_size.y * 2.0));',
        '    vec2 b = vec2(p.x, floor(p.y * 0.5 - 0.25));',
        '    float r;']
    for i, phase in enumerate((0.75, 0.25)):
        start, weights = _K[phase]
        value = _sum(enumerate(weights, start), lambda o: f'LUMA_tex((b + vec2(0.0, {o}.0) + 0.5) * LUMA_pt).x')
        body += ['    if (mod(p.y, 2.0) < 0.5)' if not i else '    else', f'        r = {value};']
    return head + body + ['    return vec4(r - 0.5, 0.0, 0.0, 0.0);', '}']


def _p7_vk(sx, sy, t3, t4, t2):
    body = ['//!COMPUTE 32 16 8 16', 'void hook()', '{',
            '    ivec2 k = ivec2(gl_GlobalInvocationID.xy);',
            '    if (any(greaterThanEqual(k, ivec2(HOOKED_size) * ivec2(1, 4)))) return;',
            '    ivec2 p = k * ivec2(4, 1);',
            '    ivec2 q = k * ivec2(2, 1);']
    c = _phases(sx, 4)
    guide = _phases(0.5, 2)
    guide += [[(o + 1, w) for o, w in group] for group in guide]
    for phases, tex, pos, kind, sw, key in ((c, t3, 'k', 'vec3', 'xyz', 'v'), (guide, t4, 'q', 'float', 'x', 'l')):
        for o in _offsets(phases):
            value = _read(tex, f'{pos} + ivec2({o}, 0)', sw)
            body += [f'    {kind} {key}{o+3} = {value};']
    for i, (cs, ls) in enumerate(zip(c, guide)):
        r = _sum(cs, lambda o: f'v{o+3}', 'vec3')
        z = _sum(ls, lambda o: f'l{o+3}', 'float')
        body += ['    {', f'        ivec2 j = p + ivec2({i}, 0);',
                 f'        vec2 a = {t2}_tex(((vec2(j) * 0.5 - 0.25 - {_v(sx,sy)}) * 0.5 + 0.5) * {t2}_pt).xy;',
                 f'        precise vec3 r = {r};', f'        precise float z = {z};',
                 '        precise vec2 b = r.yz + 0.5;',
                 '        imageStore(out_image, j, vec4(fma(a, vec2(z - r.x), b), 0.0, 0.0));', '    }']
    return body + ['}']


def _p7(sx, sy, when, vk):
    _, _, t3, t4, t2 = _T
    head = _head(7, ['LUMA', t3, t2, t4], width='HOOKED.w 4 *', height='HOOKED.h 4 *', when=when, align=True)
    if vk:
        return head + _p7_vk(sx, sy, t3, t4, t2)
    body = [
        '//!COMPUTE 32 8 8 32',
        'void hook()', '{',
        '    ivec2 k = ivec2(gl_WorkGroupID.xy) * 8 + ivec2(gl_LocalInvocationID.xy) % 8;',
        '    if (any(greaterThanEqual(k, ivec2(HOOKED_size) * ivec2(1, 4)))) return;',
        '    int phase = int(gl_LocalInvocationID.y) / 8;',
        '    ivec2 p = k * ivec2(4, 1) + ivec2(phase, 0);',
        '    vec3 r;']
    for i, group in enumerate(_phases(sx, 4)):
        s = _sum(group, lambda o: _read(t3, f'k + ivec2({o}, 0)', 'xyz'))
        cond = 'if (phase == 0)' if not i else f'else if (phase == {i})' if i < 3 else 'else'
        body += [f'    {cond}', f'        r = {s};']
    body += [
        f'    vec2 a = {t2}_tex(((vec2(p) * 0.5 - 0.25 - {_v(sx,sy)}) * 0.5 + 0.5) * {t2}_pt).xy;',
        '    ivec2 q = ivec2(p.x / 2, p.y);',
        '    float z;']
    for i, group in enumerate(_phases(0.5, 2)):
        s = _sum(group, lambda o: _read(t4, f'q + ivec2({o}, 0)', 'x'))
        body += ['    if (phase % 2 == 0)' if not i else '    else', f'        z = {s};']
    return head + body + ['    imageStore(out_image, p, vec4(r.yz + 0.5 + a * (z - r.x), 0.0, 0.0));', '}']


def _passes(sx, sy, when, vk):
    if when and vk:
        out = [_p1(sx, sy, when=f'{when} !'), _p1(sx, sy, compute=True, when=when)]
    else:
        out = [_p1(sx, sy)]
    out += [_p2(), _p3()]
    if when is None:
        return out + [_p4(sx, sy, None, vk)]
    p6 = _p56(6, 0.5, when) if vk else _p6(when)
    return out + [_p4(sx, sy, f'{when} !', vk), _p56(5, sy, when), p6, _p7(sx, sy, when, vk)]


def layout(api):
    """The file suffix for the player and shader pack. OpenGL shares Chroma's Vulkan
    program. Direct3D 11 and an unidentified renderer use the unsuffixed file."""
    api = context_api(api) or str(api or '').strip().lower()
    return 'vulkan' if api in ('vulkan', 'opengl') else ''


def generate(where='left', double=None, *, api='vulkan'):
    """Shader text for a siting and renderer. Pass Double when the doubler is loaded."""
    from .doubler import runs_when
    vk = layout(api) == 'vulkan'
    if double is None:
        return _generate(where, (), None, vk)
    w, h = double.width, double.height
    when = (f'LUMA.w {w - 1} > LUMA.w {w + PAD} < * LUMA.h {h - 1} > * LUMA.h {h + PAD} < * '
            f'{runs_when(double.activate)} *')
    return _generate(where, ((w, h),), when, vk)


# Warm-up, Fit and the file writer need the same text. Cache only the immutable text, never a path.
@lru_cache(maxsize=24)
def _generate(where, sizes, when, vk):
    sx, sy = SITINGS[where]
    body = '\n\n'.join('\n'.join(p) for p in _passes(sx, sy, when, vk))
    return with_header('\n'.join([TITLE, LICENCE, '', neutral_names(plain(body)), '']), 'Chroma',
                       made_for(sizes, sub=(2, 2)),
                       [('siting', where, tuple(SITINGS)), ('double', 'on' if when else 'off', ('off', 'on'))], VERSION)


def shader_path(where, directory, double=None, *, api='vulkan'):
    """The shader file of a siting, without writing it; its name carries a digest of its text."""
    digest = hashlib.sha256(generate(where, double, api=api).encode()).hexdigest()[:12]
    return Path(directory) / f'chroma-{digest}.glsl'


def shader_file(where, directory, double=None, *, api='vulkan'):
    """Write (once) and return the shader for a siting (shader_path)."""
    text = generate(where, double, api=api)
    path = shader_path(where, directory, double, api=api)
    if not path.is_file():
        path.parent.mkdir(parents=True, exist_ok=True)
        write_once(path, text)
    return path
