# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Brightness, Contrast and Saturation: one definition for both players and this extension's picture
processing on other sites (edge-extension/processing/chain.js, its present pass).

On the picture as it is shown, after scaling and tone mapping, in the video's own colours: R'G'B' of the light
relative to the SDR white (black 0, the SDR white 1) coded with gamma 2.4, in the working primaries, and Y'CbCr
of the working luma weights kr, kb (`apply`, the reference):

    Y' = (Y' - 1/2) * contrast + 1/2 + brightness        Cb, Cr = Cb, Cr * saturation

with brightness from -0.2 to 0.2 (the menus' -20 to 20, hundredths of white), contrast from 0.5 to 1.5 and
saturation from 0 to 2 (50 % to 150 %, 0 % to 200 %); contrast moves the luma only. Every value the picture
holds goes through it; light below black is cut at black, and the output keeps what it can show: an SDR
output cuts at white, an HDR output keeps what lies above the SDR white up to its peak.

The working colours (`working`): SDR video's own primaries and colour matrix, its light relative to the SDR white
mpv shows it at; HDR video in BT.2020, its container, with BT.2020's weights, relative to 203 nits (BT.2408's
reference white), with its headroom above white kept. The page gets SDR video's own R'G'B', so on every output the
players change the picture as the page does.

The players run it after the scalers and the tone mapping, before Sharpen, as the page runs it after Rescale,
before Sharpen, on the picture in the output's colours (FORMS, `form`): on an SDR output in the video's own colours,
the commonest case, that signal is the working one and the definition applies to it as it is ('direct'); elsewhere
the output's transfer (an SDR output's gamma 2.4, PQ) is decoded to light relative to the SDR white, taken into the
working primaries, coded with gamma 2.4, the definition applied, and back ('sdr', 'pq'). HLG and linear outputs get
none. Where the player's mpv build has them in its renderer's conversion to the output (libplacebo's `levels`:
config.LEVELS_PATCH), they run there, in no pass of their own: on an SDR output on the signal the conversion ends
with, which the CONVERTED stage gets; on a PQ output in the colour mapping's linear light, before Room's
correction. Their values are libplacebo options (`placebo_options`), so a change of a value compiles nothing.
Without that build the players run none and say why (player_shaders.LEVELS_UNCARRIED). `generate` writes the same
definition as one shader at libplacebo's CONVERTED stage, its values options of the shader (`shader_opts`): the
reference the renderer's is compared with.
"""
import hashlib
from pathlib import Path

from .room import C1, C2, C3, M1, M2, nits_to_pq, pq_to_nits
from .shader_write import COPYRIGHT, GPL, licence_line, write_once

LICENCE = f'{licence_line(GPL)}\n// {COPYRIGHT}\n'
FORMS = ('direct', 'sdr', 'pq')
GAMMA = 2.4                     # the working signal's coding of the light relative to the SDR white (BT.1886's)
WHITE = 203.0                   # nits: HDR video's SDR white (BT.2408's reference), and where mpv names none
# Luma weights (kr, kb) by mpv's colour matrix name: SDR video's own, as the page reads the frame's (MATRICES in
# processing/logic.js); BT.709 for any other.
MATRICES = {'bt.601': (0.299, 0.114), 'bt.709': (0.2126, 0.0722), 'bt.2020-ncl': (0.2627, 0.0593)}
BT709, BT2020 = MATRICES['bt.709'], MATRICES['bt.2020-ncl']
HDR_PRIMARIES = 'bt.2020'       # HDR video's working primaries
IDENTITY = ((1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0))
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
# White points other than D65 among mpv's primaries (libplacebo colorspace.c), CIE xy
D65 = (0.3127, 0.3290)
WHITES = {'dci-p3': (0.314, 0.351), 'film-c': (0.310, 0.316)}
BRADFORD = ((0.8951, 0.2664, -0.1614), (-0.7502, 1.7135, 0.0367), (0.0389, -0.0685, 1.0296))

_PARAMS = '''//!PARAM levels_brightness
//!TYPE DYNAMIC float
0.0

//!PARAM levels_contrast
//!TYPE DYNAMIC float
1.0

//!PARAM levels_saturation
//!TYPE DYNAMIC float
1.0

//!PARAM levels_kr
//!TYPE DYNAMIC float
0.2126

//!PARAM levels_kb
//!TYPE DYNAMIC float
0.0722

'''
# the output's linear light into the working primaries (levels_in*) and back (levels_out*), by rows
_MATRIX = ''.join(f'//!PARAM levels_{name}{row}{column}\n//!TYPE DYNAMIC float\n{1.0 if row == column else 0.0}\n\n'
                  for name in ('in', 'out') for row in range(3) for column in range(3))
_WHITE = '''//!PARAM levels_white
//!TYPE DYNAMIC float
203.0

'''
_BODY = '''//!HOOK CONVERTED
//!BIND HOOKED
//!DESC luxacris levels (@FORM@)
@CONSTANTS@
vec4 hook() {
    vec4 c = HOOKED_texOff(0);
@IN@    float kr = levels_kr, kb = levels_kb, kg = 1.0 - kr - kb;
    float y = kr * v.r + kg * v.g + kb * v.b;
    float cb = (v.b - y) / (2.0 * (1.0 - kb)) * levels_saturation;
    float cr = (v.r - y) / (2.0 * (1.0 - kr)) * levels_saturation;
    y = (y - 0.5) * levels_contrast + 0.5 + levels_brightness;
    v.r = y + 2.0 * (1.0 - kr) * cr;
    v.b = y + 2.0 * (1.0 - kb) * cb;
    v.g = (y - kr * v.r - kb * v.b) / kg;
    v = max(v, 0.0);
@OUT@    return c;
}
'''
# The output's own signal is the working one (an SDR output in the video's own colours)
_DIRECT_IN = '    vec3 v = c.rgb;\n'
_DIRECT_OUT = '    c.rgb = v;\n'
# Light relative to the SDR white into the working primaries, coded with gamma 2.4; signs kept, so what lies below
# black on the way in passes through the definition; and back
_LIGHT = '''const float GAMMA = @GAMMA@;
vec3 levels_power(vec3 x, float e) {
    return sign(x) * pow(abs(x), vec3(e));
}

'''
_INTO = '''    light = vec3(dot(vec3(levels_in00, levels_in01, levels_in02), light),
                 dot(vec3(levels_in10, levels_in11, levels_in12), light),
                 dot(vec3(levels_in20, levels_in21, levels_in22), light));
    vec3 v = levels_power(light, 1.0 / GAMMA);
'''
_BACK = '''    light = pow(v, vec3(GAMMA));
    light = vec3(dot(vec3(levels_out00, levels_out01, levels_out02), light),
                 dot(vec3(levels_out10, levels_out11, levels_out12), light),
                 dot(vec3(levels_out20, levels_out21, levels_out22), light));
'''
# An SDR output in other colours: its signal is the light relative to its white coded with gamma 2.4 (BT.1886)
_SDR_IN = '    vec3 light = levels_power(c.rgb, GAMMA);\n' + _INTO
_SDR_OUT = _BACK + '    c.rgb = levels_power(light, 1.0 / GAMMA);\n'
_PQ_CONSTANTS = '''const float M1 = @M1@, M2 = @M2@, C1 = @C1@, C2 = @C2@, C3 = @C3@;
'''
_PQ_IN = '''    vec3 p = pow(clamp(c.rgb, 0.0, 1.0), vec3(1.0 / M2));
    vec3 light = 10000.0 / levels_white * pow(max(p - C1, 0.0) / (C2 - C3 * p), vec3(1.0 / M1));
''' + _INTO
_PQ_OUT = _BACK + '''    vec3 m = pow(max(light, 0.0) * levels_white / 10000.0, vec3(M1));
    c.rgb = pow((C1 + C2 * m) / (1.0 + C3 * m), vec3(M2));
'''
# form: (constants, in, out, parameters)
_FORMS = {'direct': ('', _DIRECT_IN, _DIRECT_OUT, ''), 'sdr': (_LIGHT, _SDR_IN, _SDR_OUT, '@MATRIX@'),
          'pq': (_LIGHT + _PQ_CONSTANTS, _PQ_IN, _PQ_OUT, '@MATRIX@@WHITE@')}


def form(trc, into=IDENTITY):
    """The shader's form for an output transfer ('sdr', 'pq', 'hlg', 'linear'; DisplayIntegration.output_signal) and
    the transform from the output's primaries into the working ones (`into`): 'direct' on an SDR output in the
    video's own colours (the identity), 'sdr' or 'pq' where the output's signal is not the working one; None where
    the levels do not run."""
    if trc == 'sdr' and into == IDENTITY:
        return 'direct'
    return trc if trc in ('sdr', 'pq') else None


def generate(form):
    """The shader of `form` (FORMS)."""
    if form not in FORMS:
        raise ValueError(f'the levels have no shader for a {form!r} output')
    constants, into, back, params = _FORMS[form]
    body = (_BODY.replace('@FORM@', form).replace('@CONSTANTS@', constants).replace('@IN@', into)
            .replace('@OUT@', back))
    for key, value in (('@M1@', M1), ('@M2@', M2), ('@C1@', C1), ('@C2@', C2), ('@C3@', C3), ('@GAMMA@', GAMMA)):
        body = body.replace(key, repr(value))
    return LICENCE + _PARAMS + params.replace('@MATRIX@', _MATRIX).replace('@WHITE@', _WHITE) + body


def shader_file(form, directory):
    """Write (once) and return the shader file; the name carries a content hash."""
    text = generate(form)
    digest = hashlib.sha256(text.encode()).hexdigest()[:12]
    path = Path(directory) / f'levels-{form}-{digest}.glsl'
    if not path.is_file():
        path.parent.mkdir(parents=True, exist_ok=True)
        write_once(path, text)
    return path


def _product(a, b):
    return tuple(tuple(sum(a[i][k] * b[k][j] for k in range(3)) for j in range(3)) for i in range(3))


def _apply_matrix(m, v):
    return tuple(sum(m[i][k] * v[k] for k in range(3)) for i in range(3))


def _inverse(m):
    (a, b, c), (d, e, f), (g, h, i) = m
    det = a * (e * i - f * h) - b * (d * i - f * g) + c * (d * h - e * g)
    return ((( e * i - f * h) / det, -(b * i - c * h) / det, ( b * f - c * e) / det),
            (-(d * i - f * g) / det, ( a * i - c * g) / det, -(a * f - c * d) / det),
            (( d * h - e * g) / det, -(a * h - b * g) / det, ( a * e - b * d) / det))


def _xyz(x, y):
    return (x / y, 1.0, (1 - x - y) / y)


def _to_xyz(primaries):
    """Linear RGB in mpv's `primaries` to CIE XYZ (white Y = 1)."""
    columns = [_xyz(*xy) for xy in PRIMARY_XY[primaries]]
    m = tuple(tuple(columns[j][i] for j in range(3)) for i in range(3))
    scale = _apply_matrix(_inverse(m), _xyz(*WHITES.get(primaries, D65)))
    return tuple(tuple(m[i][j] * scale[j] for j in range(3)) for i in range(3))


def transform(source, target):
    """The 3x3 matrix (rows) taking linear light in mpv's primaries `source` to `target`, white to white
    (Bradford's adaptation where their whites differ, as libplacebo's relative colorimetric conversion). The
    identity where they are the same or either is not one of PRIMARY_XY's."""
    if source == target or source not in PRIMARY_XY or target not in PRIMARY_XY:
        return IDENTITY
    m = _to_xyz(source)
    ws, wt = WHITES.get(source, D65), WHITES.get(target, D65)
    if ws != wt:
        cone_s, cone_t = _apply_matrix(BRADFORD, _xyz(*ws)), _apply_matrix(BRADFORD, _xyz(*wt))
        scale = tuple(tuple((cone_t[i] / cone_s[i]) if i == j else 0.0 for j in range(3)) for i in range(3))
        m = _product(_product(_inverse(BRADFORD), _product(scale, BRADFORD)), m)
    return _product(_inverse(_to_xyz(target)), m)


def working(kind, primaries, matrix):
    """(primaries, luma weights or None, white or None) the definition works in for a video of `kind` ('sdr', 'hdr')
    with mpv's `primaries` and colour `matrix` names: SDR video's own primaries and matrix (BT.709's weights for a
    matrix MATRICES lacks; None while the matrix is not known), its white the SDR white mpv shows it at (None: the
    player's, hdr-reference-white); HDR video BT.2020 relative to 203 nits."""
    if kind == 'hdr':
        return HDR_PRIMARIES, BT2020, WHITE
    return primaries, MATRICES.get(matrix, BT709) if matrix else None, None


def shader_opts(brightness, contrast, saturation, weights=BT709, into=None, white=None):
    """glsl-shader-opts for the menus' values (-20..20, 50..150, 0..200), the luma weights (kr, kb), for the forms
    that transform the matrix taking the output's linear light into the working primaries (`into`, rows; its inverse
    goes back) and, on a PQ output, the SDR white in nits."""
    opts = {'levels_brightness': repr(brightness / 100), 'levels_contrast': repr(contrast / 100),
            'levels_saturation': repr(saturation / 100), 'levels_kr': repr(float(weights[0])),
            'levels_kb': repr(float(weights[1]))}
    for name, matrix in (('in', into), ('out', _inverse(into))) if into is not None else ():
        for row in range(3):
            for column in range(3):
                opts[f'levels_{name}{row}{column}'] = repr(float(matrix[row][column]))
    if white is not None:
        opts['levels_white'] = repr(float(white))
    return opts


# libplacebo's options for the levels' values in the renderer's conversion (placebo_options); the switch is `levels`
PLACEBO_VALUES = ('levels_brightness', 'levels_contrast', 'levels_saturation', 'levels_kr', 'levels_kb',
                  'levels_white', *(f'levels_m{row}{column}' for row in range(3) for column in range(3)))
PLACEBO_OFF = {'levels': 'no', **dict.fromkeys(PLACEBO_VALUES)}     # with_libplacebo: off, the values left out


def placebo_options(brightness, contrast, saturation, weights=BT709, into=IDENTITY, white=None):
    """libplacebo-opts for the levels in the renderer's conversion to the output (a build with config.LEVELS_PATCH),
    for the menus' values, the luma weights (kr, kb), the matrix taking the output's linear light into the working
    primaries (`into`, rows: the identity for the direct form, where the signal is the working one; libplacebo
    takes its inverse back) and, on a PQ output, the SDR white in nits (None: WHITE; unused on an SDR output)."""
    opts = {'levels': 'yes', 'levels_brightness': repr(brightness / 100), 'levels_contrast': repr(contrast / 100),
            'levels_saturation': repr(saturation / 100), 'levels_kr': repr(float(weights[0])),
            'levels_kb': repr(float(weights[1])), 'levels_white': repr(float(WHITE if white is None else white))}
    for row in range(3):
        for column in range(3):
            opts[f'levels_m{row}{column}'] = repr(float(into[row][column]))
    return opts


def _power(x, e):
    return abs(x) ** e * (1 if x >= 0 else -1)


def apply(rgb, brightness, contrast, saturation, weights=BT709, form='direct', white=WHITE, into=IDENTITY):
    """One pixel (three values in the output's colours: an SDR output's signal, PQ codes on a PQ one) as the shader
    of `form` leaves it, for the menus' values: the reference of `generate`."""
    kr, kb = weights
    kg = 1.0 - kr - kb
    if form == 'direct':
        v = list(rgb)
    else:
        light = ([pq_to_nits(min(max(x, 0.0), 1.0)) / white for x in rgb] if form == 'pq'
                 else [_power(x, GAMMA) for x in rgb])
        v = [_power(x, 1 / GAMMA) for x in _apply_matrix(into, light)]
    y = kr * v[0] + kg * v[1] + kb * v[2]
    cb = (v[2] - y) / (2 * (1 - kb)) * saturation / 100
    cr = (v[0] - y) / (2 * (1 - kr)) * saturation / 100
    y = (y - 0.5) * contrast / 100 + 0.5 + brightness / 100
    r = y + 2 * (1 - kr) * cr
    b = y + 2 * (1 - kb) * cb
    g = (y - kr * r - kb * b) / kg
    if form == 'direct':
        return tuple(max(x, 0.0) for x in (r, g, b))
    light = _apply_matrix(_inverse(into), [max(x, 0.0) ** GAMMA for x in (r, g, b)])
    if form == 'pq':
        return tuple(nits_to_pq(white * max(x, 0.0)) for x in light)
    return tuple(_power(x, 1 / GAMMA) for x in light)
