# SPDX-License-Identifier: GPL-3.0-only
# Copyright 2026 The Lux Acris authors
"""Chroma: the default chroma upscaler for 4:2:0 video, an mpv/libplacebo (gpu-next) shader. It
is the Rescale pipeline's chroma choice `chroma`, Chroma · detail (config.CHROMA_SCALERS, config.DEFAULT_CHROMA);
docs/local-player-design.md 11.18 says when it runs and what it costs.

Integration for a player that controls mpv:

    where, why = siting(video_params)              # None and the reason when it cannot run
    path = shader_file(where, cache_dir, double)   # in glsl-shaders, at config.PIPELINE's "chroma" place

One shader per chroma siting (SITINGS), chosen from the stream's chroma location (LOCATIONS). With the
doubler loaded, `double` (Double) names the source size and the doubler's threshold, and the file is the
variant made to run with Double. The file is generated (pure Python) and named by a digest of its text.
"""
import hashlib
from pathlib import Path
from typing import NamedTuple

from .hook_gate import PAD
from .pixel_formats import EL_COMPOSED, FIRST_FRAME, any_layout, decoded, layer_reason, layout as _layout
from .shader_write import made_for, neutral_names, plain, with_header, write_once

__all__ = ['BASE_LAYER', 'CUSTOM', 'Double', 'FOR_420', 'LOCATIONS', 'PREFIX', 'SITINGS', 'VERSION', 'generate',
           'on_base_layer', 'passes', 'shader_file', 'shader_path', 'siting']

TITLE = '// Lux Acris Chroma'
LICENCE = ('// SPDX-' 'License-Identifier: GPL-3.0-only\n'
           '// Copyright 2026 The Lux Acris authors\n'
           '// Source code: Lux Acris, see its LuxAcris-SOURCE-OFFER.txt')
VERSION = 2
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
    return tuple(f'{PREFIX} {n}' for n in ((1, 2, 3, 6, 7, 8) if double else (1, 2, 3, 4, 5)))


def _f(x):
    return f'{x:.9f}'


def _v(x, y):
    return f'vec2({_f(x)}, {_f(y)})'


def _taps(f):
    off, ws = _K[round(f % 1.0, 6)]
    return [(off + i, w) for i, w in enumerate(ws)]


def _sum(tex, axis, taps, base, comps):
    parts = []
    for o, w in taps:
        d = f'vec2({o}.0, 0.0)' if axis == 0 else f'vec2(0.0, {o}.0)'
        parts.append(f'{_f(w)} * {tex}_tex(({base} + {d} + 0.5) * {tex}_pt).{comps}')
    return ' + '.join(parts)


def _pick(var, exprs, target='r'):
    n = len(exprs)
    out = []
    for j, e in enumerate(exprs):
        head = (f'    if (mod({var}, {n}.0) < 0.5)' if j == 0 else
                f'    else if (mod({var}, {n}.0) < {j}.5)' if j < n - 1 else '    else')
        out += [head, f'        {target} = {e};']
    return out


def _head(n, binds, save=None, width='HOOKED.w', height='HOOKED.h', comps=None, when=None, align=False):
    lines = ['//!HOOK CHROMA', '//!BIND HOOKED', *(f'//!BIND {b}' for b in binds)]
    lines += [f'//!SAVE {save}'] if save else []
    lines += [f'//!WIDTH {width}', f'//!HEIGHT {height}']
    lines += [f'//!COMPONENTS {comps}'] if comps else []
    lines += ['//!OFFSET ALIGN'] if align else []
    lines += [f'//!WHEN {when}'] if when else []
    return lines + [f'//!DESC {PREFIX} {n}']


def _p1(sx, sy):
    hx, vy = _S[sx], _S[sy]
    body = ['vec4 hook()', '{', '    vec2 k = floor(HOOKED_pos * HOOKED_size);', '    vec2 l = 2.0 * k;',
            '    float s = 0.0;', '    float r;']
    for oy, wy in vy:
        terms = ' + '.join(f'{_f(wx)} * LUMA_tex(vec2(clamp(l.x + {ox}.0, 0.0, LUMA_size.x - 1.0) + 0.5, '
                           f'clamp(l.y + {oy}.0, 0.0, LUMA_size.y - 1.0) + 0.5) * LUMA_pt).x' for ox, wx in hx)
        body += [f'    r = {terms};', f'    s += {_f(wy)} * r;']
    body += ['    vec2 c = HOOKED_tex((k + 0.5) * HOOKED_pt).xy;', '    return vec4(s - 0.5, c - 0.5, 0.0);', '}']
    return _head(1, ['LUMA'], _T[0], comps=3) + body


def _p2():
    t = _T[0]
    return _head(2, [t], _T[1], comps=2) + [
        'vec4 hook()', '{',
        '    vec2 k = floor(HOOKED_pos * HOOKED_size);',
        f'    vec3 c0 = {t}_tex((k + 0.5) * {t}_pt).xyz;',
        '    vec3 m = vec3(0.0);', '    vec3 q = vec3(0.0);', '    vec2 x = vec2(0.0);',
        '    for (int j = -1; j <= 1; j++)',
        '    for (int i = -1; i <= 1; i++) {',
        f'        vec3 v = {t}_tex((k + vec2(i, j) + 0.5) * {t}_pt).xyz - c0;',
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
        '    vec2 k = floor(HOOKED_pos * HOOKED_size);',
        '    vec2 s = vec2(0.0);',
        '    for (int j = -1; j <= 1; j++)',
        '    for (int i = -1; i <= 1; i++)',
        f'        s += {t}_tex((k + vec2(i, j) + 0.5) * {t}_pt).xy;',
        '    return vec4(s / 9.0, 0.0, 0.0);', '}']


def _phases(s, n):
    out = []
    for j in range(n):
        v = ((j * 0.5 - 0.25) if n == 4 else j) - s
        v *= 0.5
        out.append(v - (v // 1.0))
    return out


def _passes(sx, sy, double):
    t1, _, t3, t4, t2 = _T
    ox, oy = sx - 0.5, sy - 0.5
    out = [_p1(sx, sy), _p2(), _p3()]
    plain_when = when = None
    if double is not None:
        from .doubler.shader import runs_when
        w, h = double.width, double.height
        when = (f'LUMA.w {w - 1} > LUMA.w {w + PAD} < * LUMA.h {h - 1} > * LUMA.h {h + PAD} < * '
                f'{runs_when(double.activate)} *')
        plain_when = f'{when} !'
    fv, fh = _phases(sy, 2), _phases(sx, 2)
    out.append(_head(4, ['LUMA', t1], t3, height='LUMA.h', comps=3, when=plain_when) + [
        'vec4 hook()', '{',
        '    float k = floor(HOOKED_pos.x * HOOKED_size.x);',
        '    float y = floor(HOOKED_pos.y * LUMA_size.y);',
        f'    vec2 b = vec2(k, floor((y - {_f(sy)}) * 0.5));',
        '    vec3 r;',
        *_pick('y', [_sum(t1, 1, _taps(f), 'b', 'xyz') for f in fv]),
        '    return vec4(r, 0.0);', '}'])
    out.append(_head(5, ['LUMA', t3, t2], width='HOOKED.w 2 *', height='HOOKED.h 2 *', when=plain_when, align=True) + [
        'vec4 hook()', '{',
        f'    vec2 p = floor(HOOKED_pos * HOOKED_size * 2.0 + {_v(ox, oy)});',
        f'    float u = (p.x - {_f(sx)}) * 0.5;',
        '    vec2 b = vec2(floor(u), p.y);',
        '    vec3 r;',
        *_pick('p.x', [_sum(t3, 0, _taps(f), 'b', 'xyz') for f in fh]),
        f'    vec2 a = {t2}_tex((vec2(u, (p.y - {_f(sy)}) * 0.5) + 0.5) * {t2}_pt).xy;',
        '    float z = LUMA_tex((p + 0.5) * LUMA_pt).x;',
        '    return vec4(r.yz + 0.5 + a * (z - 0.5 - r.x), 0.0, 0.0);', '}'])
    if double is None:
        return out
    fv, fh = _phases(sy, 4), _phases(sx, 4)
    out.append(_head(6, ['LUMA', t1], t3, height='LUMA.h 2 *', comps=3, when=when) + [
        'vec4 hook()', '{',
        '    float k = floor(HOOKED_pos.x * HOOKED_size.x);',
        '    float y = floor(HOOKED_pos.y * LUMA_size.y * 2.0);',
        f'    vec2 b = vec2(k, floor((y * 0.5 - 0.25 - {_f(sy)}) * 0.5));',
        '    vec3 r;',
        *_pick('y', [_sum(t1, 1, _taps(f), 'b', 'xyz') for f in fv]),
        '    return vec4(r, 0.0);', '}'])
    out.append(_head(7, ['LUMA'], t4, width='LUMA.w', height='LUMA.h 2 *', comps=1, when=when) + [
        'vec4 hook()', '{',
        '    vec2 p = floor(HOOKED_pos * vec2(LUMA_size.x, LUMA_size.y * 2.0));',
        '    vec2 b = vec2(p.x, floor(p.y * 0.5 - 0.25));',
        '    float r;',
        *_pick('p.y', [_sum('LUMA', 1, _taps(f), 'b', 'x') for f in (0.75, 0.25)]),
        '    return vec4(r - 0.5, 0.0, 0.0, 0.0);', '}'])
    out.append(_head(8, ['LUMA', t3, t2, t4], width='HOOKED.w 4 *', height='HOOKED.h 4 *', when=when, align=True) + [
        'vec4 hook()', '{',
        f'    vec2 p = floor(HOOKED_pos * HOOKED_size * 4.0 + {_v(2 * ox, 2 * oy)});',
        f'    float u = (p.x * 0.5 - 0.25 - {_f(sx)}) * 0.5;',
        '    vec2 b = vec2(floor(u), p.y);',
        '    vec3 r;',
        *_pick('p.x', [_sum(t3, 0, _taps(f), 'b', 'xyz') for f in fh]),
        f'    vec2 a = {t2}_tex((vec2(u, (p.y * 0.5 - 0.25 - {_f(sy)}) * 0.5) + 0.5) * {t2}_pt).xy;',
        '    vec2 c = vec2(floor(p.x * 0.5 - 0.25), p.y);',
        '    float z;',
        *_pick('p.x', [_sum(t4, 0, _taps(f), 'c', 'x') for f in (0.75, 0.25)], 'z'),
        '    return vec4(r.yz + 0.5 + a * (z - r.x), 0.0, 0.0);', '}'])
    return out


def generate(where='left', double=None):
    """The shader text for a siting (SITINGS key); `double`: Double, or None without the doubler."""
    sx, sy = SITINGS[where]
    body = '\n\n'.join('\n'.join(p) for p in _passes(sx, sy, double))
    return with_header('\n'.join([TITLE, LICENCE, '', neutral_names(plain(body)), '']), 'Chroma',
                       made_for([(double.width, double.height)] if double else (), sub=(2, 2)),
                       [('siting', where, tuple(SITINGS)), ('double', 'on' if double else 'off', ('off', 'on'))], VERSION)


def shader_path(where, directory, double=None):
    """The shader file of a siting, without writing it; its name carries a digest of its text."""
    digest = hashlib.sha256(generate(where, double).encode()).hexdigest()[:12]
    return Path(directory) / f'chroma-{digest}.glsl'


def shader_file(where, directory, double=None):
    """Write (once) and return the shader for a siting (shader_path)."""
    text = generate(where, double)
    path = shader_path(where, directory, double)
    if not path.is_file():
        path.parent.mkdir(parents=True, exist_ok=True)
        write_once(path, text)
    return path
