# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Brightness, Contrast and Saturation: one definition for both players and this extension's picture
processing on other sites (edge-extension/processing/chain.js, its present pass).

On the picture as it is shown, after scaling and tone mapping, in R'G'B' with black at 0 and the SDR white at 1,
in Y'CbCr of the luma weights kr, kb (`apply`, the reference):

    Y' = (Y' - 1/2) * contrast + 1/2 + brightness        Cb, Cr = Cb, Cr * saturation

with brightness from -0.2 to 0.2 (the menus' -20 to 20, hundredths of white), contrast from 0.5 to 1.5 and
saturation from 0 to 2 (50 % to 150 %, 0 % to 200 %); contrast moves the luma only. Every value the picture
holds goes through it; light below black is cut at black, and the output keeps what it can show: an SDR
output cuts at white, an HDR output keeps what lies above the SDR white up to its peak.

The players run it as one shader at libplacebo's CONVERTED stage (`generate`): after the scalers and the tone
mapping, before Sharpen, as the page runs it after Rescale, before Sharpen. Its values are options of the
shader (glsl-shader-opts, `shader_opts`), so a change compiles nothing. On an SDR output it works on the
output's own signal; on a PQ output on its light relative to the SDR white (mpv's hdr-reference-white), coded
with gamma 2.4 as SDR video is, and coded back to PQ (FORMS). HLG and linear outputs get none (`form`).
"""
import hashlib
from pathlib import Path

from .room import C1, C2, C3, M1, M2, nits_to_pq, pq_to_nits
from .shader_write import COPYRIGHT, GPL, licence_line, write_once

LICENCE = f'{licence_line(GPL)}\n// {COPYRIGHT}\n'
FORMS = ('sdr', 'pq')
GAMMA = 2.4                     # the coding of the light relative to the SDR white on a PQ output (BT.1886's)
WHITE = 203.0                   # nits: the SDR white where mpv names none (BT.2408's reference)
# Luma weights (kr, kb) by mpv's colour matrix name: SDR video's own on an SDR output, as the page reads the
# frame's (MATRICES in processing/logic.js); BT.709 for any other.
MATRICES = {'bt.601': (0.299, 0.114), 'bt.709': (0.2126, 0.0722), 'bt.2020-ncl': (0.2627, 0.0593)}
BT709, BT2020 = MATRICES['bt.709'], MATRICES['bt.2020-ncl']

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
_SDR_IN = '    vec3 v = c.rgb;\n'
_SDR_OUT = '    c.rgb = v;\n'
_PQ_CONSTANTS = '''const float M1 = @M1@, M2 = @M2@, C1 = @C1@, C2 = @C2@, C3 = @C3@, GAMMA = @GAMMA@;
'''
_PQ_IN = '''    vec3 p = pow(clamp(c.rgb, 0.0, 1.0), vec3(1.0 / M2));
    vec3 light = 10000.0 * pow(max(p - C1, 0.0) / (C2 - C3 * p), vec3(1.0 / M1));
    vec3 v = pow(light / levels_white, vec3(1.0 / GAMMA));
'''
_PQ_OUT = '''    vec3 m = pow(levels_white * pow(v, vec3(GAMMA)) / 10000.0, vec3(M1));
    c.rgb = pow((C1 + C2 * m) / (1.0 + C3 * m), vec3(M2));
'''


def form(trc):
    """The shader's form for an output transfer (sharpen.transfer's values: 'sdr', 'pq', 'hlg', None for a
    linear one), None where the levels do not run."""
    return trc if trc in FORMS else None


def generate(form):
    """The shader for an output of `form` (FORMS)."""
    if form not in FORMS:
        raise ValueError(f'the levels have no shader for a {form!r} output')
    pq = form == 'pq'
    body = (_BODY.replace('@FORM@', form).replace('@CONSTANTS@', _PQ_CONSTANTS if pq else '')
            .replace('@IN@', _PQ_IN if pq else _SDR_IN).replace('@OUT@', _PQ_OUT if pq else _SDR_OUT))
    for key, value in (('@M1@', M1), ('@M2@', M2), ('@C1@', C1), ('@C2@', C2), ('@C3@', C3), ('@GAMMA@', GAMMA)):
        body = body.replace(key, repr(value))
    return LICENCE + _PARAMS + (_WHITE if pq else '') + body


def shader_file(form, directory):
    """Write (once) and return the shader file; the name carries a content hash."""
    text = generate(form)
    digest = hashlib.sha256(text.encode()).hexdigest()[:12]
    path = Path(directory) / f'levels-{form}-{digest}.glsl'
    if not path.is_file():
        path.parent.mkdir(parents=True, exist_ok=True)
        write_once(path, text)
    return path


def shader_opts(brightness, contrast, saturation, weights=BT709, white=None):
    """glsl-shader-opts for the menus' values (-20..20, 50..150, 0..200), the luma weights (kr, kb) and, on a PQ
    output, the SDR white in nits."""
    opts = {'levels_brightness': repr(brightness / 100), 'levels_contrast': repr(contrast / 100),
            'levels_saturation': repr(saturation / 100), 'levels_kr': repr(float(weights[0])),
            'levels_kb': repr(float(weights[1]))}
    if white is not None:
        opts['levels_white'] = repr(float(white))
    return opts


def apply(rgb, brightness, contrast, saturation, weights=BT709, form='sdr', white=WHITE):
    """One pixel (three values: the signal on an SDR output, PQ codes on a PQ one) as the shader leaves it, for
    the menus' values: the reference of `generate`."""
    kr, kb = weights
    kg = 1.0 - kr - kb
    if form == 'pq':
        v = [(pq_to_nits(x) / white) ** (1 / GAMMA) for x in rgb]
    else:
        v = list(rgb)
    y = kr * v[0] + kg * v[1] + kb * v[2]
    cb = (v[2] - y) / (2 * (1 - kb)) * saturation / 100
    cr = (v[0] - y) / (2 * (1 - kr)) * saturation / 100
    y = (y - 0.5) * contrast / 100 + 0.5 + brightness / 100
    r = y + 2 * (1 - kr) * cr
    b = y + 2 * (1 - kb) * cb
    g = (y - kr * r - kb * b) / kg
    out = [max(x, 0.0) for x in (r, g, b)]
    if form == 'pq':
        return tuple(nits_to_pq(white * x ** GAMMA) for x in out)
    return tuple(out)
