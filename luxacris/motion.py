# SPDX-License-Identifier: GPL-3.0-only
# Copyright 2026 The Lux Acris authors
"""Lux Acris Motion: new pictures between the film's frames, generated as an mpv/libplacebo
(gpu-next) OUTPUT shader for one output size. docs/plugins/motion.md says what it does.

Integration for a player that controls mpv:

    path = shader_file(width, height, trc, cache)    # the output size (osd-dimensions minus margins)
    opts = shader_opts(level, display_fps, fps, speed, epoch)   # glsl-shader-opts, live

The shader goes after Downscale's and before Sharpen's in glsl-shaders. Off adds no shader
(bit-exact passthrough). The picture is one source frame behind mpv's clock, so the player
adds one frame duration to audio-delay and sub-delay while Motion runs. `epoch` changes on a
seek or a file change; `pause` shows the frame mpv is showing.
"""
import functools
import hashlib
import struct
from pathlib import Path

from .shader_write import made_for, with_header, write_once

__all__ = ['FASTER', 'FULL', 'LIGHTER', 'LEVELS', 'OVER', 'OVER2', 'OVER3', 'VERSION', 'faster_form',
           'faster_runs', 'frames_per_refresh', 'has_form',
           'generate', 'lag', 'shader_file', 'shader_name', 'shader_opts', 'size_supported']

LICENCE = ('// SPDX-' 'License-Identifier: GPL-3.0-only\n'
           '// Copyright 2026 The Lux Acris authors\n'
           '// Source code: Lux Acris, see its LuxAcris-SOURCE-OFFER.txt\n')
VERSION = 4
LEVELS = ('off', 'even', 'partial', 'smooth')
LEVEL_IDS = {'even': 1, 'partial': 2, 'smooth': 3}
MAX_SIZE = (7680, 4320)
PREFIX = 'luxacris motion'
FULL, LIGHTER = 2, 1
FASTER = (1.01, 1.98)
OVER2, OVER3 = 3, 4
OVER = {OVER2: (2.02, 2.98), OVER3: (3.02, 3.98)}
SOURCE_MAX = (3840, 2160)
_Y = {'sdr': (0.2126, 0.7152, 0.0722), 'pq': (0.2627, 0.6780, 0.0593), 'hlg': (0.2627, 0.6780, 0.0593)}
_C = dict(p17=8, p16=2, p25=6, p19=0.1, p39=10.0, p40=0.25, p41=5.0, p11=12.5, p42=0.002, p43=0.004, p44=3,
          p45=8, p48=4.0, p49=1.0, p1=8, p0=32, p50=0.5, p51=3.0, p52=1.8, p53=1.4, p54=4, p55=0.6, p56=0.001953125,
          p57=0.6, p58=1.5)


def size_supported(width, height):
    return 16 <= width <= MAX_SIZE[0] and 16 <= height <= MAX_SIZE[1]


def _f(v):
    s = repr(float(v))
    return s if ('.' in s or 'e' in s) else s + '.0'


def _f32(v):
    return _f(struct.unpack('f', struct.pack('f', v))[0])


def _div_up(a, b):
    return -(-a // b)


def _g(width, height):
    f = 2 if (width > 2560 or height > 1600) else 1
    z0 = [(_div_up(width, f), _div_up(height, f))]
    for _ in range(4):
        w, h = z0[-1]
        z0.append((_div_up(w, 2), _div_up(h, 2)))
    z1 = [(_div_up(w, _C['p17']), _div_up(h, _C['p17'])) for w, h in z0]
    return f, z0, z1


def _n(a, b):
    if a == b:
        return 'a27'
    if a == 2 * b:
        return '(a27 >> 1)'
    return f'min(int(floor(float(a27) * {_f32(b / a)})), {b - 1})'


def _x(i):
    return f'MOTION_X{i}'


def _pass(n, body, binds=(), save=None, size=None, compute=(1, 1), comps=None, gate='', h='OUTPUT'):
    lines = [f'//!HOOK {h}']
    lines += [f'//!BIND {b}' for b in binds]
    if save:
        lines.append(f'//!SAVE {save}')
        if comps:
            lines.append(f'//!COMPONENTS {comps}')
    if size:
        lines.append(f'//!WIDTH {size[0]}')
        lines.append(f'//!HEIGHT {size[1]}')
    lines.append(gate)
    lines.append(f'//!DESC {PREFIX} {n}')
    lines.append('//!COMPUTE ' + ' '.join(str(c) for c in compute))
    return '\n'.join(lines) + '\n' + body.strip('\n') + '\n\n'


_T0 = '''//!BUFFER MOTION_X0
//!VAR float a0
//!VAR int a1
//!VAR int a2
//!VAR int a3
//!VAR float a4
//!VAR int a5
//!VAR int a6
//!VAR float a7[@p0@]
//!VAR int a8
//!VAR int a9
//!VAR int a10
//!VAR int a11
//!VAR float a12
//!VAR int a13
//!VAR uint a14
//!VAR uint a15
//!VAR uint a16
//!VAR uint a130
//!VAR uint a17[64]
//!VAR uint a18[64]
//!VAR int a19[@p1@]
//!VAR int a20
//!VAR int a21
//!VAR float a120[@p54@]
//!VAR float a121[@p54@]
//!VAR int a122
//!VAR int a131
//!VAR uint a132
@p59@//!STORAGE

//!TEXTURE MOTION_X1
//!SIZE @p2@ @p3@
//!FORMAT rgba16hf
//!STORAGE

//!TEXTURE MOTION_X2
//!SIZE @p4@ @p5@
//!FORMAT rgba16hf
//!STORAGE

@p60@//!PARAM PTS
//!TYPE DYNAMIC float
0.0

//!PARAM motion_r
//!TYPE DYNAMIC float
1.0

//!PARAM motion_dur
//!TYPE DYNAMIC float
0.041708

//!PARAM motion_level
//!TYPE DYNAMIC int
3

//!PARAM motion_epoch
//!TYPE DYNAMIC int
1

//!PARAM motion_pause
//!TYPE DYNAMIC int
0

//!PARAM motion_t
//!TYPE DYNAMIC float
-1.0

'''

_T1 = '''
shared float a133[64];
void hook() {
    uint a134 = gl_LocalInvocationID.x;
    ivec2 a135 = ivec2((int(a134 % 8u) * 2 + 1) * @p2@ / 16, (int(a134 / 8u) * 2 + 1) * @p9@ / 16);
    vec3 a136 = abs(texelFetch(HOOKED_raw, a135, 0).rgb * HOOKED_mul
                    - imageLoad(MOTION_X1, ivec2(a135.x, a135.y + a9 * @p9@)).rgb);
    a133[a134] = max(a136.r, max(a136.g, a136.b));
    barrier();
    if (a134 != 0u)
        return;
    float a137 = 0.0;
    for (int a27 = 0; a27 < 64; a27++)
        a137 = max(a137, a133[a27]);
    bool a22 = PTS != a0 || motion_epoch != a1;
    a131 = (!a22 && a2 > 0 && a137 > @p56@) ? 1 : 0;
    if (a22) {
        float a23 = PTS - a0;
        if (motion_epoch != a1 || a2 == 0 || a23 <= 0.0 || a23 > 1.5 * motion_dur) {
            a1 = motion_epoch;
            a2 = 0;
            a5 = 0;
            a6 = 0;
            a4 = 0.0;
            a11 = 0;
            a20 = 0;
            a21 = 0;
            a122 = 0;@p62@
        }
        a0 = PTS;
        float a24 = max(motion_r, 1.0);
        if (a2 > 0) {
            float a25 = a4 + float(a3) - a24;
            float a26 = a25;
            if (a5 > 0) {
                a26 = a7[0];
                for (int a27 = 1; a27 < a5; a27++)
                    a26 = min(a26, a7[a27]);
            }
            if (a25 >= a26 + 1.0)
                a25 -= floor(a25 - a26);
            else if (a25 < a26 - 1.0 + 1e-6 && a5 > 0)
                a25 += ceil(a26 - 1.0 - a25);
            a7[a6] = a25;
            a6 = (a6 + 1) % @p0@;
            a5 = min(a5 + 1, @p0@);
            a26 = a7[0];
            for (int a27 = 1; a27 < a5; a27++)
                a26 = min(a26, a7[a27]);
            for (int a27 = 0; a27 < a5; a27++)
                a7[a27] -= a26;
            a4 = a25 - a26;
        }
        a10 = a2 > 0 ? 1 : 0;
        a9 = 1 - a9;
        a2 += 1;@p61@
        a3 = 0;
        a14 = 0u;
        a15 = 0u;
        a130 = 0u;
        a16 = 0u;
        a132 = 0u;
        for (int a27 = 0; a27 < 64; a27++) {
            a17[a27] = 0u;
            a18[a27] = 0u;
        }
        a13 = 3;
    }
    a8 = a22 ? 1 : 0;
    float a24 = max(motion_r, 1.0);
    float a28 = float(a3);
    float a29 = clamp((a28 + a4) / a24, 0.0, 1.0);
    float a30 = clamp(a28 + a4 + 1.0 - a24, 0.0, 1.0);
    float a31 = motion_level == 1 ? a30 : (motion_level == 2 ? 0.5 * (a30 + a29) : a29);
    if (motion_t >= 0.0)
        a31 = motion_t;
    a12 = a31;
    a3 += 1;@p63@
    imageStore(out_image, ivec2(0, 0), vec4(0.0));
}
'''

_T2 = '''
const vec3 a32 = @p6@;
shared float a139[256];
void hook() {
    ivec2 a33 = ivec2(gl_GlobalInvocationID.xy);
    float a140 = 0.0;
    if (a8 != 0 && a33.x < @p7@ && a33.y < @p8@) {
        int a34 = a9 * @p9@, a35 = (1 - a9) * @p9@;
        float a36 = 0.0, a37 = 0.0, a38 = 0.0;
        for (int a39 = 0; a39 < @p10@; a39++) {
            for (int a40 = 0; a40 < @p10@; a40++) {
                ivec2 a41 = a33 * @p10@ + ivec2(a40, a39);
                if (a41.x < @p2@ && a41.y < @p9@) {
                    vec4 a42 = texelFetch(HOOKED_raw, a41, 0) * HOOKED_mul;
                    imageStore(MOTION_X1, ivec2(a41.x, a41.y + a34), a42);
                    a37 += dot(a42.rgb, a32);
                    a36 += dot(imageLoad(MOTION_X1, ivec2(a41.x, a41.y + a35)).rgb, a32);
                    a38 += 1.0;
                }
            }
        }
        a36 *= 255.0 / a38;
        a37 *= 255.0 / a38;
        a140 = abs(a36 - a37);
        if (a10 == 1 && a140 > @p11@)
            atomicAdd(a14, 1u);
        imageStore(out_image, a33, vec4(a36, a37, 0.0, 0.0));
    }
    uint a141 = gl_LocalInvocationIndex;
    a139[a141] = a140;
    barrier();
    if (a141 < 128u)
        a139[a141] += a139[a141 + 128u];
    barrier();
    if (a141 < 64u)
        a139[a141] += a139[a141 + 64u];
    barrier();
    if (a141 < 32u)
        a139[a141] += a139[a141 + 32u];
    barrier();
    if (a141 < 16u)
        a139[a141] += a139[a141 + 16u];
    barrier();
    if (a141 < 8u)
        a139[a141] += a139[a141 + 8u];
    barrier();
    if (a141 < 4u)
        a139[a141] += a139[a141 + 4u];
    barrier();
    if (a141 < 2u)
        a139[a141] += a139[a141 + 2u];
    barrier();
    if (a141 < 1u)
        a139[a141] += a139[a141 + 1u];
    barrier();
    if (a141 == 0u && a8 != 0 && a10 == 1)
        atomicAdd(a132, uint(a139[0] + 0.5));
}
'''

_T3 = '''
void hook() {
    if (a8 == 0 || a10 == 0)
        return;
    ivec2 a33 = ivec2(gl_GlobalInvocationID.xy);
    if (a33.x >= @p7@ || a33.y >= @p8@)
        return;
    vec2 a25 = vec2(0.0);
    float a38 = 0.0;
    for (int a39 = 0; a39 < 2; a39++) {
        for (int a40 = 0; a40 < 2; a40++) {
            ivec2 a41 = a33 * 2 + ivec2(a40, a39);
            if (a41.x < @p12@ && a41.y < @p13@) {
                a25 += texelFetch(@p14@_raw, a41, 0).xy;
                a38 += 1.0;
            }
        }
    }
    a25 /= a38;
@p15@    imageStore(out_image, a33, vec4(a25, 0.0, 0.0));
}
'''

_T4 = '''    atomicAdd(a17[clamp(int(a25.x * 0.25), 0, 63)], 1u);
    atomicAdd(a18[clamp(int(a25.y * 0.25), 0, 63)], 1u);
'''

_T5 = '''
const vec2 a43 = vec2(@p7@.0, @p8@.0);
float a44(ivec2 a45, vec2 a46) {
    float a47 = 0.0;
    for (int a48 = -@p16@; a48 < @p17@ + @p16@; a48++) {
        float a49 = float(clamp(a45.y * @p17@ + a48, 0, @p8@ - 1));
        for (int a50 = -@p16@; a50 < @p17@ + @p16@; a50++) {
            float a51 = float(clamp(a45.x * @p17@ + a50, 0, @p7@ - 1));
            float a52 = textureLod(@p18@_raw, (vec2(a51, a49) - 0.5 * a46 + 0.5) / a43, 0.0).x;
            float a42 = textureLod(@p18@_raw, (vec2(a51, a49) + 0.5 * a46 + 0.5) / a43, 0.0).y;
            a47 += abs(a52 - a42);
        }
    }
    return a47 * (1.0 / float((@p17@ + 2 * @p16@) * (@p17@ + 2 * @p16@)));
}
'''

_T6 = '''
vec2 a53;
float a54;
vec2 a55;
void a56(ivec2 a45, vec2 a46) {
    float a42 = a44(a45, a46) + @p19@ * (abs(a46.x - a55.x) + abs(a46.y - a55.y));
    if (a42 < a54) {
        a54 = a42;
        a53 = a46;
    }
}
@p20@
void hook() {
    if (a8 == 0 || a10 == 0)
        return;
    ivec2 a45 = ivec2(gl_GlobalInvocationID.xy);
    if (a45.x >= @p21@ || a45.y >= @p22@)
        return;
    a54 = 1e30;
    a53 = vec2(0.0);
@p23@
    vec2 a57 = a53;
    for (int a39 = -1; a39 <= 1; a39++)
        for (int a40 = -1; a40 <= 1; a40++)
            a56(a45, a57 + vec2(float(a40), float(a39)));
@p24@
    imageStore(out_image, a45, vec4(a53, 0.0, 0.0));
}
'''

_T7 = '''    a55 = vec2(0.0);
    for (int a39 = -@p25@; a39 <= @p25@; a39++)
        for (int a40 = -@p25@; a40 <= @p25@; a40++)
            a56(a45, vec2(float(a40), float(a39)));'''

_T8 = '''vec2 a58(ivec2 a42) {
    int a27 = a42.x;
    int a59 = @p26@;
    a27 = a42.y;
    int a60 = @p27@;
    return 2.0 * texelFetch(@p28@_raw, ivec2(a59, a60), 0).xy;
}
vec2 a61(ivec2 a42) {
    int a27 = a42.x;
    int a59 = @p29@;
    a27 = a42.y;
    int a60 = @p30@;
    return imageLoad(MOTION_X2, ivec2(a59, a60)).xy * @p31@;
}'''

_T9 = '''    a55 = a58(a45);
    for (int a39 = -1; a39 <= 1; a39++)
        for (int a40 = -1; a40 <= 1; a40++)
            a56(a45, a58(clamp(a45 + ivec2(a40, a39), ivec2(0), ivec2(@p21@ - 1, @p22@ - 1))));
    a56(a45, vec2(0.0));
    if (a11 == 1)
        a56(a45, a61(a45));'''

_T10 = '''    a57 = a53;
    for (int a39 = -1; a39 <= 1; a39++)
        for (int a40 = -1; a40 <= 1; a40++)
            a56(a45, a57 + 0.5 * vec2(float(a40), float(a39)));'''

_T11 = '''
float a62(float a46[9]) {
    for (int a27 = 0; a27 < 5; a27++) {
        int a63 = a27;
        for (int a64 = a27 + 1; a64 < 9; a64++)
            if (a46[a64] < a46[a63])
                a63 = a64;
        float a65 = a46[a27];
        a46[a27] = a46[a63];
        a46[a63] = a65;
    }
    return a46[4];
}
@p32@
void hook() {
    if (a8 == 0 || a10 == 0)
        return;
    ivec2 a45 = ivec2(gl_GlobalInvocationID.xy);
    if (a45.x >= @p21@ || a45.y >= @p22@)
        return;
    float a66[9], a67[9];
    int a38 = 0;
    for (int a39 = -1; a39 <= 1; a39++) {
        for (int a40 = -1; a40 <= 1; a40++) {
            vec2 a46 = texelFetch(@p33@_raw, clamp(a45 + ivec2(a40, a39), ivec2(0), ivec2(@p21@ - 1, @p22@ - 1)), 0).xy;
            a66[a38] = a46.x;
            a67[a38] = a46.y;
            a38++;
        }
    }
    vec2 a26 = vec2(a62(a66), a62(a67));
@p34@    imageStore(out_image, a45, vec4(a26, 0.0, 0.0));
}
'''

_T12 = '''    {
        float a47 = 0.0, a68 = 0.0, a125 = 0.0, a126 = 0.0, a129 = 0.0;
        float a69[@p35@];
        int a63 = 0;
        for (int a48 = -@p16@; a48 < @p17@ + @p16@; a48++) {
            float a49 = float(clamp(a45.y * @p17@ + a48, 0, @p8@ - 1));
            for (int a50 = -@p16@; a50 < @p17@ + @p16@; a50++) {
                float a51 = float(clamp(a45.x * @p17@ + a50, 0, @p7@ - 1));
                float a52 = textureLod(@p18@_raw, (vec2(a51, a49) - 0.5 * a26 + 0.5) / a43, 0.0).x;
                float a42 = textureLod(@p18@_raw, (vec2(a51, a49) + 0.5 * a26 + 0.5) / a43, 0.0).y;
                a69[a63] = a52 - a42;
                a47 += a69[a63];
                a125 += a52;
                a126 += a42;
                a63++;
            }
        }
        float a70 = a47 / float(@p35@);
        float a71 = 0.0;
        for (int a27 = 0; a27 < @p35@; a27++) {
            a71 += abs(a69[a27]);
            a68 += abs(a69[a27] - a70);
        }
        atomicAdd(a15, uint(a71 / float(@p35@) * 1024.0 + 0.5));
        atomicAdd(a16, uint(a68 / float(@p35@) * 1024.0 + 0.5));
        a125 /= float(@p35@);
        a126 /= float(@p35@);
        for (int a48 = -@p16@; a48 < @p17@ + @p16@; a48++) {
            float a49 = float(clamp(a45.y * @p17@ + a48, 0, @p8@ - 1));
            for (int a50 = -@p16@; a50 < @p17@ + @p16@; a50++) {
                float a51 = float(clamp(a45.x * @p17@ + a50, 0, @p7@ - 1));
                a129 += abs(textureLod(@p18@_raw, (vec2(a51, a49) - 0.5 * a26 + 0.5) / a43, 0.0).x - a125);
                a129 += abs(textureLod(@p18@_raw, (vec2(a51, a49) + 0.5 * a26 + 0.5) / a43, 0.0).y - a126);
            }
        }
        atomicAdd(a130, uint(a129 * 0.5 / float(@p35@) * 1024.0 + 0.5));
    }
'''

_T13 = '''    imageStore(MOTION_X2, a45, vec4(a26, 0.0, 0.0));
'''

_T14 = '''
void hook() {
    if (a8 == 1) {
        if (a10 == 0) {
            a13 = 3;
        } else {
            float a44 = float(a15) / 1024.0 / @p36@.0;
            float a72 = float(a16) / 1024.0 / @p36@.0;
            float a73 = 0.0;
            for (int a27 = 0; a27 < 64; a27++)
                a73 += abs(float(a17[a27]) - float(a18[a27]));
            a73 *= 0.5 / @p37@.0;
            float a74 = float(a14) / @p38@.0;
            bool a75 = a44 > @p39@ && a73 > @p40@ && a72 > @p41@;
            if (a122 > 0) {
                float a123 = @p50@, a124 = @p50@;
                for (int a27 = 0; a27 < a122; a27++) {
                    a123 = max(a123, a120[a27]);
                    a124 = max(a124, a121[a27]);
                }
                a75 = a44 > @p51@ && a44 > @p52@ * a123 && a72 > @p53@ * a124;
            }
            a75 = a75 && a72 > @p55@ * max(float(a130) / 1024.0 / @p36@.0, @p50@);
            if (a122 == @p54@) {
                for (int a27 = 0; a27 < @p54@ - 1; a27++) {
                    a120[a27] = a120[a27 + 1];
                    a121[a27] = a121[a27 + 1];
                }
                a122 -= 1;
            }
            a120[a122] = a44;
            a121[a122] = a72;
            a122 += 1;
            int a76 = a75 ? 0 : (a74 < @p42@ ? 1 : (a74 > @p43@ ? 2 : 0));
            if (a76 == 1 && float(a132) / @p38@.0 >= @p57@)
                a76 = 0;
            if (float(a2) * motion_dur > @p58@) {
                if (a20 == @p1@) {
                    for (int a27 = 0; a27 < @p1@ - 1; a27++)
                        a19[a27] = a19[a27 + 1];
                    a19[@p1@ - 1] = a76;
                } else {
                    a19[a20] = a76;
                    a20 += 1;
                }
            }
            int a77 = 0;
            for (int a27 = 0; a27 + 1 < a20; a27++)
                a77 += (a19[a27] + a19[a27 + 1] == 3) ? 1 : 0;
            bool a78 = a77 >= @p44@;
            a21 = a78 ? @p45@ : max(a21 - 1, 0);
            bool a79 = a78 || a21 > 0;
            a13 = a75 ? 2 : (a79 ? 1 : 0);
            a11 = 1;
        }
    }
    imageStore(out_image, ivec2(0, 0), vec4(0.0));
}
'''

_T15 = '''
void hook() {
    ivec2 a41 = ivec2(gl_GlobalInvocationID.xy);
    if (a41.x >= @p2@ || a41.y >= @p9@ || a13 != 0 || a12 <= 0.0 || a12 >= 1.0 || motion_pause == 1@p64@)
        return;
    imageStore(out_image, a41, imageLoad(MOTION_X1, ivec2(a41.x, a41.y + (1 - a9) * @p9@)));
}
'''

_T16 = '''
const vec3 a32 = @p6@;
const int a80 = 16, a81 = 2, a82 = a80 + 2 * a81;
shared float a83[4][a82 * a82];
float a84[4];
void a85(float a31) {
    float a86 = a31 + 1.0, a87 = 1.0 - a31, a88 = 2.0 - a31, a52 = -0.75;
    a84[0] = ((a52 * a86 - 5.0 * a52) * a86 + 8.0 * a52) * a86 - 4.0 * a52;
    a84[1] = ((a52 + 2.0) * a31 - (a52 + 3.0)) * a31 * a31 + 1.0;
    a84[2] = ((a52 + 2.0) * a87 - (a52 + 3.0)) * a87 * a87 + 1.0;
    a84[3] = ((a52 * a88 - 5.0 * a52) * a88 + 8.0 * a52) * a88 - 4.0 * a52;
}
vec4 a89(sampler2D a90, vec2 a91) {
    vec2 a92 = floor(a91);
    vec2 a93 = a91 - a92;
    ivec2 a94 = ivec2(a92);
    a85(a93.x);
    float a95[4] = float[4](a84[0], a84[1], a84[2], a84[3]);
    a85(a93.y);
    vec4 a96 = vec4(0.0);
    for (int a64 = 0; a64 < 4; a64++) {
        int a97 = clamp(a94.y + a64 - 1, 0, @p9@ - 1);
        vec4 a98 = vec4(0.0);
        for (int a27 = 0; a27 < 4; a27++)
            a98 += a95[a27] * texelFetch(a90, ivec2(clamp(a94.x + a27 - 1, 0, @p2@ - 1), a97), 0);
        a96 += a84[a64] * a98;
    }
    return a96;
}
ivec2 a99(ivec2 a41, int a25) {
    vec2 a100 = (vec2(a41) + 0.5) / @p46@ - 0.5;
    ivec2 a45 = ivec2(floor(a100)) + ivec2(a25 % 2, a25 / 2);
    return clamp(a45, ivec2(0), ivec2(@p4@ - 1, @p5@ - 1));
}
void hook() {
    ivec2 a101 = ivec2(gl_LocalInvocationID.xy);
    ivec2 a102 = ivec2(gl_WorkGroupID.xy) * a80;
    ivec2 a41 = a102 + a101;
    bool a103 = a41.x < @p2@ && a41.y < @p9@;
    int a104 = a13;
    float a31 = a12;
    bool a105 = a104 == 0 && a31 > 0.0 && a31 < 1.0 && motion_pause == 0 && a131 == 0@p65@;
    vec3 a106[4];
    if (a105) {
    for (int a25 = 0; a25 < 4; a25++) {
        ivec2 a33 = clamp(a41, ivec2(0), ivec2(@p2@ - 1, @p9@ - 1));
        vec2 a46 = imageLoad(MOTION_X2, a99(a33, a25)).xy * @p47@;
        vec2 a51 = vec2(a33);
        vec4 a52 = a89(MOTION_X18_raw, a51 - a31 * a46);
        vec4 a42 = a89(HOOKED_raw, a51 + (1.0 - a31) * a46) * HOOKED_mul;
        a83[a25][(a101.y + a81) * a82 + a101.x + a81] = a103 ? abs(dot(a52.rgb - a42.rgb, a32)) * 255.0 : -1.0;
        a106[a25] = (1.0 - a31) * a52.rgb + a31 * a42.rgb;
    }
    int a107 = a101.y * a80 + a101.x;
    int a108 = a82 * a82 - a80 * a80;
    if (a107 < a108) {
        int a63 = a107;
        ivec2 a109;
        if (a63 < a81 * a82) {
            a109 = ivec2(a63 % a82, a63 / a82);
        } else if (a63 < 2 * a81 * a82) {
            a63 -= a81 * a82;
            a109 = ivec2(a63 % a82, a82 - a81 + a63 / a82);
        } else {
            a63 -= 2 * a81 * a82;
            int a110 = a63 / (a80 * a81);
            a63 = a63 % (a80 * a81);
            a109 = ivec2(a110 == 0 ? a63 % a81 : a82 - a81 + a63 % a81, a81 + a63 / a81);
        }
        ivec2 a33 = a102 - a81 + a109;
        bool a111 = a33.x >= 0 && a33.y >= 0 && a33.x < @p2@ && a33.y < @p9@;
        for (int a25 = 0; a25 < 4; a25++) {
            float a112 = -1.0;
            if (a111) {
                vec2 a46 = imageLoad(MOTION_X2, a99(a33, a25)).xy * @p47@;
                vec2 a51 = vec2(a33);
                vec4 a52 = a89(MOTION_X18_raw, a51 - a31 * a46);
                vec4 a42 = a89(HOOKED_raw, a51 + (1.0 - a31) * a46) * HOOKED_mul;
                a112 = abs(dot(a52.rgb - a42.rgb, a32)) * 255.0;
            }
            a83[a25][a109.y * a82 + a109.x] = a112;
        }
    }
    }
    barrier();
    if (!a103)
        return;
    if (!a105) {@p66@
        vec4 a42 = texelFetch(HOOKED_raw, a41, 0) * HOOKED_mul;
        if (motion_pause == 0 && a131 == 0 && (a104 == 1 || (a104 == 0 && a31 <= 0.0) || (a104 == 2 && a31 < 1.0)))
            a42 = imageLoad(MOTION_X1, ivec2(a41.x, a41.y + (1 - a9) * @p9@));
        imageStore(out_image, a41, a42);@p67@
        return;
    }
    vec3 a113 = vec3(0.0);
    float a114 = 0.0;
    for (int a25 = 0; a25 < 4; a25++) {
        float a47 = 0.0, a115 = 0.0;
        for (int a39 = -a81; a39 <= a81; a39++) {
            for (int a40 = -a81; a40 <= a81; a40++) {
                float a112 = a83[a25][(a101.y + a81 + a39) * a82 + a101.x + a81 + a40];
                if (a112 >= 0.0) {
                    a47 += a112;
                    a115 += 1.0;
                }
            }
        }
        ivec2 a45 = a99(a41, a25);
        vec2 a116 = (vec2(a45) + 0.5) * @p46@ - 0.5;
        float a117 = (abs(float(a41.y) - a116.y) + abs(float(a41.x) - a116.x)) / @p46@;
        float a118 = exp(-(a47 / a115) / @p48@ - @p49@ * a117);
        a113 += a118 * a106[a25];
        a114 += a118;
    }
    vec4 a119 = texelFetch(HOOKED_raw, a41, 0) * HOOKED_mul;
@p68@
}
'''

_U0 = '''//!VAR float a146
//!VAR int a147
//!VAR int a148
//!VAR int a149[4]
//!VAR int a150[4]
//!VAR int a151[4]
//!VAR int a152
//!VAR int a153
//!VAR int a154[2]
//!VAR int a155
//!VAR int a156
//!VAR int a157[4]
//!VAR float a158[4]
//!VAR int a159[4]
//!VAR int a234[4]
'''

_U1 = '''//!TEXTURE MOTION_X22
//!SIZE @p2@ @p69@
//!FORMAT rgba16hf
//!STORAGE

//!TEXTURE MOTION_X23
//!SIZE @p4@ @p70@
//!FORMAT rgba16hf
//!STORAGE

//!PARAM motion_f
//!TYPE DYNAMIC float
0.0

'''

_U4 = '''
shared float a133[64];
bool a173(int a174) {
    return a149[a174 & 3] == a174;
}
void hook() {
    uint a134 = gl_LocalInvocationID.x;
    ivec2 a135 = ivec2((int(a134 % 8u) * 2 + 1) * @p2@ / 16, (int(a134 / 8u) * 2 + 1) * @p9@ / 16);
    vec3 a136 = abs(texelFetch(HOOKED_raw, a135, 0).rgb * HOOKED_mul
                    - imageLoad(MOTION_X22, ivec2(a135.x, a135.y + (a148 & 3) * @p9@)).rgb);
    a133[a134] = max(a136.r, max(a136.g, a136.b));
    barrier();
    if (a134 != 0u)
        return;
    float a137 = 0.0;
    for (int a27 = 0; a27 < 64; a27++)
        a137 = max(a137, a133[a27]);
    bool a22 = PTS != a0 || motion_epoch != a1;
    a131 = (!a22 && a2 > 0 && a173(a148) && a137 > @p56@) ? 1 : 0;
    a153 = 0;
    a156 = 0;
    if (a22) {
        int a175 = int(floor(PTS / motion_dur + 0.5));
        float a23 = PTS - a0;
        bool a176 = motion_epoch != a1 || a2 == 0 || a23 <= 0.0 || a23 > 2.5 * motion_dur;
        int a177 = a176 ? 0 : max(int(floor(a23 / motion_dur + 0.5)), 1);
        if (a176) {
            a1 = motion_epoch;
            a2 = 0;
            a11 = 0;
            a20 = 0;
            a21 = 0;
            a122 = 0;
            for (int a27 = 0; a27 < 4; a27++) {
                a149[a27] = -1000;
                a150[a27] = -1000;
                a151[a27] = 3;
                a234[a27] = -1000;
            }
            a152 = -1000;
            a146 = 0.5;
        } else {
            a146 = clamp(a146 + motion_f - float(a177), 0.0, 0.999);
        }
        a0 = PTS;
        a147 = a177;
        a148 = a175;
        a149[a175 & 3] = a175;
        a234[a175 & 3] = a175;
        a156 = 1;
        if (a177 >= 2 && !a173(a175 - 1) && a234[(a175 - 1) & 3] == a175 - 1)
            a149[(a175 - 1) & 3] = a175 - 1;
@p95@@p78@        if (a153 > 0)
            a152 = a154[a153 - 1];
        if (a2 == 0)
            a2 = 1;
    } else {
        a146 = clamp(a146 + motion_f, 0.0, 0.999);
    }
    if (motion_t >= 0.0)
        a146 = motion_t;
    imageStore(out_image, ivec2(0, 0), vec4(0.0));
}
'''

_U5 = ('''        if (a173(a175 - 1)) {
            a154[0] = a175 - 1;
            a153 = 1;
        }
''', '''        if (a234[(a175 + 1) & 3] == a175 + 1)
            a149[(a175 + 1) & 3] = a175 + 1;
        int a178 = a173(a175 + 1) ? a175 : a175 - 1;
        for (int a179 = max(a152 + 1, a178 - 1); a179 <= a178; a179++) {
            if (a173(a179) && a173(a179 + 1) && a153 < 2) {
                a154[a153] = a179;
                a153 += 1;
            }
        }
''')

_U6 = '''
void hook() {
    ivec2 a194 = ivec2(gl_GlobalInvocationID.xy);
    if (a156 == 0 || a194.x >= @p2@ || a194.y >= @p9@)
        return;
    int a175 = a148;
    if ((a156 & 1) != 0)
        imageStore(MOTION_X22, ivec2(a194.x, a194.y + (a175 & 3) * @p9@), texelFetch(HOOKED_raw, a194, 0) * HOOKED_mul);
@p96@}
'''

_U14 = '''
void hook() {
    ivec2 a194 = ivec2(gl_GlobalInvocationID.xy);
    if (a194.x >= @p2@ || a194.y >= @p9@)
        return;
    int a175 = a148;
@p96@}
'''

_U15 = '''        if (@p97@_valid == 1 && ivec2(@p97@_size) == ivec2(@p2@, @p9@)) {
            a234[(a175 + @p98@) & 3] = a175 + @p98@;
            a156 |= @p99@;
        }
'''

_U16 = '''    if ((a156 & @p99@) != 0)
        imageStore(MOTION_X22, ivec2(a194.x, a194.y + ((a175 + @p98@) & 3) * @p9@),
                   texelFetch(@p97@_raw, a194, 0) * @p97@_mul);
'''

_U17 = '''    if ((a156 & @p99@) != 0 && a194 == ivec2(0))
        a149[(a175 + @p98@) & 3] = -1000;
'''

_U7 = '''
void hook() {
    if (a153 > @p79@) {
        a155 = a154[@p79@];
        a8 = 1;
        a10 = 1;
        a2 += 1;
        a13 = 3;
        a14 = 0u;
        a15 = 0u;
        a16 = 0u;
        a130 = 0u;
        a132 = 0u;
        for (int a27 = 0; a27 < 64; a27++) {
            a17[a27] = 0u;
            a18[a27] = 0u;
        }
    } else {
        a8 = 0;
    }
    imageStore(out_image, ivec2(0, 0), vec4(0.0));
}
'''

_U8 = '''
bool a173(int a174) {
    return a149[a174 & 3] == a174;
}
void hook() {
    int a175 = a148;
    const float a202[@p76@] = float[@p76@](@p77@);
    for (int a203 = 0; a203 < @p76@; a203++) {
        float a204 = a146 + a202[a203] * motion_f;
        float a205 = floor(a204 + 1e-6);
        int a179 = a175 - 1 + int(a205);
        float a174 = max(a204 - a205, 0.0);
        bool a206 = a173(a179), a207 = a173(a179 + 1), a208 = a150[a179 & 3] == a179;
        int a209;
        if (a174 <= 1e-6) {
            a209 = a206 ? 1 : 3;
        } else if (!(a206 && a207 && a208)) {
            a209 = (a174 < 0.5 && a206) ? 1 : (a207 ? 2 : (a206 ? 1 : 3));
        } else {
            int a210 = a151[a179 & 3];
            a209 = a210 == 0 ? 0 : ((a210 == 1 || a210 == 2) ? 1 : 2);
        }
        if (motion_pause == 1 || a131 == 1)
            a209 = 3;
        a157[a203] = a179;
        a158[a203] = a174;
        a159[a203] = a209;
    }
    imageStore(out_image, ivec2(0, 0), vec4(0.0));
}
'''

_U9 = '''
const vec3 a32 = @p6@;
const int a80 = 16, a81 = 2, a82 = a80 + 2 * a81;
shared float a83[4][a82 * a82];
float a84[4];
void a85(float a31) {
    float a86 = a31 + 1.0, a87 = 1.0 - a31, a88 = 2.0 - a31, a52 = -0.75;
    a84[0] = ((a52 * a86 - 5.0 * a52) * a86 + 8.0 * a52) * a86 - 4.0 * a52;
    a84[1] = ((a52 + 2.0) * a31 - (a52 + 3.0)) * a31 * a31 + 1.0;
    a84[2] = ((a52 + 2.0) * a87 - (a52 + 3.0)) * a87 * a87 + 1.0;
    a84[3] = ((a52 * a88 - 5.0 * a52) * a88 + 8.0 * a52) * a88 - 4.0 * a52;
}
vec4 a211(int a212, vec2 a91) {
    vec2 a92 = floor(a91);
    vec2 a93 = a91 - a92;
    ivec2 a94 = ivec2(a92);
    a85(a93.x);
    float a95[4] = float[4](a84[0], a84[1], a84[2], a84[3]);
    a85(a93.y);
    vec4 a96 = vec4(0.0);
    for (int a64 = 0; a64 < 4; a64++) {
        int a97 = clamp(a94.y + a64 - 1, 0, @p9@ - 1) + a212 * @p9@;
        vec4 a98 = vec4(0.0);
        for (int a27 = 0; a27 < 4; a27++)
            a98 += a95[a27] * imageLoad(MOTION_X22, ivec2(clamp(a94.x + a27 - 1, 0, @p2@ - 1), a97));
        a96 += a84[a64] * a98;
    }
    return a96;
}
ivec2 a99(ivec2 a41, int a25) {
    vec2 a100 = (vec2(a41) + 0.5) / @p46@ - 0.5;
    ivec2 a45 = ivec2(floor(a100)) + ivec2(a25 % 2, a25 / 2);
    return clamp(a45, ivec2(0), ivec2(@p4@ - 1, @p5@ - 1));
}
vec2 a213(ivec2 a41, int a25, int a214) {
    return imageLoad(MOTION_X23, a99(a41, a25) + ivec2(0, a214 * @p5@)).xy * @p47@;
}
void hook() {
    ivec2 a101 = ivec2(gl_LocalInvocationID.xy);
    ivec2 a102 = ivec2(gl_WorkGroupID.xy) * a80;
    ivec2 a41 = a102 + a101;
    bool a103 = a41.x < @p2@ && a41.y < @p9@;
    ivec2 a215 = clamp(a41, ivec2(0), ivec2(@p2@ - 1, @p9@ - 1));
    vec3 a216 = vec3(0.0);
    for (int a203 = 0; a203 < @p76@; a203++) {
        int a209 = a159[a203];
        int a179 = a157[a203];
        float a31 = a158[a203];
        int a217 = a179 & 3, a218 = (a179 + 1) & 3;
        bool a105 = a209 == 0;
        vec3 a106[4];
        if (a105) {
            for (int a25 = 0; a25 < 4; a25++) {
                vec2 a46 = a213(a215, a25, a217);
                vec2 a51 = vec2(a215);
                vec4 a52 = a211(a217, a51 - a31 * a46);
                vec4 a42 = a211(a218, a51 + (1.0 - a31) * a46);
                a83[a25][(a101.y + a81) * a82 + a101.x + a81] = a103 ? abs(dot(a52.rgb - a42.rgb, a32)) * 255.0 : -1.0;
                a106[a25] = (1.0 - a31) * a52.rgb + a31 * a42.rgb;
            }
            int a107 = a101.y * a80 + a101.x;
            int a108 = a82 * a82 - a80 * a80;
            if (a107 < a108) {
                int a63 = a107;
                ivec2 a109;
                if (a63 < a81 * a82) {
                    a109 = ivec2(a63 % a82, a63 / a82);
                } else if (a63 < 2 * a81 * a82) {
                    a63 -= a81 * a82;
                    a109 = ivec2(a63 % a82, a82 - a81 + a63 / a82);
                } else {
                    a63 -= 2 * a81 * a82;
                    int a110 = a63 / (a80 * a81);
                    a63 = a63 % (a80 * a81);
                    a109 = ivec2(a110 == 0 ? a63 % a81 : a82 - a81 + a63 % a81, a81 + a63 / a81);
                }
                ivec2 a33 = a102 - a81 + a109;
                bool a111 = a33.x >= 0 && a33.y >= 0 && a33.x < @p2@ && a33.y < @p9@;
                for (int a25 = 0; a25 < 4; a25++) {
                    float a112 = -1.0;
                    if (a111) {
                        vec2 a46 = a213(a33, a25, a217);
                        vec2 a51 = vec2(a33);
                        vec4 a52 = a211(a217, a51 - a31 * a46);
                        vec4 a42 = a211(a218, a51 + (1.0 - a31) * a46);
                        a112 = abs(dot(a52.rgb - a42.rgb, a32)) * 255.0;
                    }
                    a83[a25][a109.y * a82 + a109.x] = a112;
                }
            }
        }
        barrier();
        if (a103) {
            if (a105) {
                vec3 a113 = vec3(0.0);
                float a114 = 0.0;
                for (int a25 = 0; a25 < 4; a25++) {
                    float a47 = 0.0, a115 = 0.0;
                    for (int a39 = -a81; a39 <= a81; a39++) {
                        for (int a40 = -a81; a40 <= a81; a40++) {
                            float a112 = a83[a25][(a101.y + a81 + a39) * a82 + a101.x + a81 + a40];
                            if (a112 >= 0.0) {
                                a47 += a112;
                                a115 += 1.0;
                            }
                        }
                    }
                    ivec2 a45 = a99(a41, a25);
                    vec2 a116 = (vec2(a45) + 0.5) * @p46@ - 0.5;
                    float a117 = (abs(float(a41.y) - a116.y) + abs(float(a41.x) - a116.x)) / @p46@;
                    float a118 = exp(-(a47 / a115) / @p48@ - @p49@ * a117);
                    a113 += a118 * a106[a25];
                    a114 += a118;
                }
                a216 += a113 / max(a114, 1e-30);
            } else if (a209 == 1) {
                a216 += imageLoad(MOTION_X22, ivec2(a41.x, a41.y + a217 * @p9@)).rgb;
            } else if (a209 == 2) {
                a216 += imageLoad(MOTION_X22, ivec2(a41.x, a41.y + a218 * @p9@)).rgb;
            } else {
                a216 += (texelFetch(HOOKED_raw, a41, 0) * HOOKED_mul).rgb;
            }
        }
        barrier();
    }
    if (!a103)
        return;
    vec4 a119 = texelFetch(HOOKED_raw, a41, 0) * HOOKED_mul;
    imageStore(out_image, a41, vec4(a216 / @p76@.0, a119.a));
}
'''
_U10 = {1: (1, '0.0'), 2: (4, '-0.375, -0.125, 0.125, 0.375'), 3: (1, '0.0'), 4: (1, '0.0')}
_U11 = {1: ((1, False),), 2: ((1, False),), 3: ((1, False), (2, False)), 4: ((2, False), (3, True))}


def _r1(text, a, b):
    assert text.count(a) == 1, a[:60]
    return text.replace(a, b)


def _fill(text, tokens):
    for k, v in tokens.items():
        text = text.replace(f'@{k}@', str(v))
    assert '@' not in text, text[text.index('@') - 40:text.index('@') + 40]
    return text


def _s(width, height, stepped):
    q = '    imageStore(out_image, a41, vec4(a113 / max(a114, 1e-30), a119.a));'
    if not stepped:
        return dict({f'p{k}': '' for k in range(59, 68)}, p68=q)
    return dict(
        p59='//!VAR uint a142\n//!VAR int a143\n',
        p60=(f'//!TEXTURE {_x(19)}\n//!SIZE {width} {height}\n//!FORMAT rgba16hf\n//!STORAGE\n\n'
             '//!PARAM motion_step\n//!TYPE DYNAMIC int\n1\n\n'),
        p61=('\n        float a144 = max(motion_r, 1.0);\n'
             '        if (abs(a144 - round(a144)) < 0.02 && int(round(a144)) % max(motion_step, 1) == 0)\n'
             '            a142 = 0u;'),
        p62='\n            a142 = 0u;',
        p63=('\n    a143 = (motion_step > 1 && motion_pause == 0 && a131 == 0 && a2 > 1\n'
             '            && a142 % uint(motion_step) != uint(motion_step / 2)) ? 1 : 0;\n'
             '    a142 += 1u;'),
        p64=' || a143 != 0',
        p65=' && a143 == 0',
        p66=(f'\n        if (a143 != 0) {{\n            imageStore(out_image, a41, imageLoad({_x(19)}, a41));\n'
             '            return;\n        }'),
        p67=f'\n        if (motion_step > 1)\n            imageStore({_x(19)}, a41, a42);',
        p68=('    vec4 a145 = vec4(a113 / max(a114, 1e-30), a119.a);\n'
             '    imageStore(out_image, a41, a145);\n    if (motion_step > 1)\n'
             f'        imageStore({_x(19)}, a41, a145);'))


def generate(width, height, trc='sdr', stepped=False, faster=0):
    """Shader text for one output size (width x height pixels) and output transfer. `stepped`: the
    shader that also shows fewer pictures a second than the display's rate (shader_opts' `step`).
    `faster` (FULL or LIGHTER): the shader for video frames that come faster than the display's
    refreshes, 1 to 2 frames a refresh (shader_opts' `faster`); LIGHTER takes less of the GPU. OVER2 and
    OVER3: the lighter one between 2 and 3, and 3 and 4 frames a refresh (OVER)."""
    if not size_supported(width, height):
        raise ValueError(f'output size {width}x{height} not supported')
    if trc not in _Y:
        raise ValueError(f'output transfer {trc} not supported')
    if faster and (faster not in _U10 or stepped):
        raise ValueError(f'Motion form {faster!r} not supported here')
    f, z0, z1 = _g(width, height)
    gate = f'//!WHEN HOOKED.w {width} = HOOKED.h {height} = *'
    y = 'vec3(%s, %s, %s)' % tuple(_f(c) for c in _Y[trc])
    common = dict(_C, p2=width, p9=height, p3=2 * height, p10=f, p4=z1[1][0], p5=z1[1][1], p6=y)
    common = {k: (_f(v) if isinstance(v, float) else v) for k, v in common.items()}
    common = dict(common, **_s(width, height, stepped))
    common.update(p46=_f(_C['p17'] * 2 * f), p47=_f(2.0 * f))
    head = f'// Lux Acris Motion\n{LICENCE}\n'
    t0 = _fill(_T0, common)
    ps = []

    def add(body, **kw):
        ps.append((body, dict(kw, gate=gate)))

    add(_fill(_T1, common), binds=('HOOKED', _x(0), _x(1)), save=_x(3), size=(1, 1), compute=(64, 1))
    add(_fill(_T2, dict(common, p7=z0[0][0], p8=z0[0][1])), binds=('HOOKED', _x(0), _x(1)),
        save=_x(4), comps=2, size=z0[0], compute=(16, 16))
    for k in range(1, 5):
        tok = dict(common, p7=z0[k][0], p8=z0[k][1], p12=z0[k - 1][0], p13=z0[k - 1][1], p14=_x(3 + k),
                   p15=_T4 if k == 2 else '')
        add(_fill(_T3, tok), binds=(_x(0), _x(3 + k)), save=_x(4 + k), comps=2, size=z0[k], compute=(16, 16))
    for k in range(4, 0, -1):
        nx, ny = z1[k]
        tok = dict(common, p7=z0[k][0], p8=z0[k][1], p21=nx, p22=ny, p18=_x(4 + k))
        c0 = _fill(_T5, tok)
        if k == 4:
            u0, u1 = '', _fill(_T7, tok)
            binds = (_x(0), _x(4 + k))
        else:
            mx, my = z1[k + 1]
            u0 = _fill(_T8, dict(tok, p26=_n(nx, mx), p27=_n(ny, my), p28=_x(13 + k), p29=_n(nx, z1[1][0]),
                                 p30=_n(ny, z1[1][1]), p31=_f(2.0 ** (1 - k))))
            u1 = _fill(_T9, tok)
            binds = (_x(0), _x(4 + k), _x(13 + k), _x(2))
        body = c0 + _fill(_T6, dict(tok, p20=u0, p23=u1, p24=_T10 if k == 1 else ''))
        add(body, binds=binds, save=_x(8 + k), comps=2, size=(nx, ny), compute=(8, 8))
        u2, b2, c2 = '', [_x(0), _x(8 + k)], ''
        if k == 2:
            u2 = _fill(_T12, dict(tok, p35=(_C['p17'] + 2 * _C['p16']) ** 2))
            c2 = 'const vec2 a43 = vec2(%d.0, %d.0);' % z0[k]
            b2.append(_x(4 + k))
        if k == 1:
            u2 = _T13
            b2.append(_x(2))
        add(_fill(_T11, dict(tok, p33=_x(8 + k), p34=u2, p32=c2)), binds=tuple(b2),
            save=_x(12 + k), comps=2, size=(nx, ny), compute=(8, 8))
    add(_fill(_T14, dict(common, p36=z1[2][0] * z1[2][1], p37=z0[2][0] * z0[2][1], p38=z0[0][0] * z0[0][1])),
        binds=(_x(0),), save=_x(17), size=(1, 1))
    add(_fill(_T15, common), binds=(_x(0), _x(1)), save=_x(18), size=(width, height), compute=(16, 16))
    add(_fill(_T16, common), binds=('HOOKED', _x(18), _x(0), _x(1), _x(2)) + ((_x(19),) if stepped else ()),
        compute=(16, 16))
    if faster:
        t0, ps = _v(width, height, t0, ps, common, faster)
    out = [head, t0] + [_pass(n, body, **kw) for n, (body, kw) in enumerate(ps, 1)]
    return with_header(''.join(out), 'Motion', made_for([(width, height)], signal=trc), version=VERSION)


def _v(width, height, t0, ps, common, faster):
    k, e = _U10[faster]
    ov = OVER.get(faster)
    if not has_form(width, height, faster):
        raise ValueError(f'no form for frames faster than the refreshes at {width}x{height}')
    tok = dict(common, p69=4 * height, p70=4 * common['p5'], p76=k, p77=e, p78=_U5[0 if ov else faster - 1])
    t0 = _r1(t0, f'//!TEXTURE {_x(1)}\n//!SIZE {width} {2 * height}\n//!FORMAT rgba16hf\n//!STORAGE\n\n', '')
    t0 = _r1(t0, '//!VAR uint a132\n', '//!VAR uint a132\n' + _U0)
    t0 = _r1(t0, '//!PARAM PTS\n', _fill(_U1, tok) + '//!PARAM PTS\n')
    lo, hi = ov or (1.0, 1.98)
    g2 = f'//!WHEN HOOKED.w {width} = HOOKED.h {height} = * motion_f {lo} > * motion_f {hi} < *'
    q0 = [dict(tok, p97=f"NEXT{'' if n == 1 else n}_OUTPUT", p98=n, p99=8 << i, q3=b)
          for i, (n, b) in enumerate(_U11[faster])]
    u4 = _fill(_U4, dict(tok, p95=''.join(_fill(_U15, a) for a in q0)))
    if ov:
        u4 = _r1(u4, 'a23 > 2.5 * motion_dur', f'a23 > {ov[1] + 1.5} * motion_dur')
    u6 = _fill(_U6, dict(tok, p96=''.join(_fill(_U16, a) for a in q0 if not a['q3'])))
    out = [(u4, dict(binds=('HOOKED', _x(0), _x(22)) + tuple(a['p97'] for a in q0), save=_x(3), size=(1, 1), compute=(64, 1), gate=g2)),
           (u6, dict(binds=('HOOKED', _x(0), _x(22)) + tuple(a['p97'] for a in q0 if not a['q3']), save=_x(19),
                     comps=1, size=(width, height), compute=(16, 16), gate=g2))]
    s = [(body, dict(kw, gate=g2)) for body, kw in ps[1:15]]
    b0, w0 = s[0]
    b0 = _r1(b0, '                    vec4 a42 = texelFetch(HOOKED_raw, a41, 0) * HOOKED_mul;\n'
                 f'                    imageStore({_x(1)}, ivec2(a41.x, a41.y + a34), a42);\n',
             f'                    vec4 a42 = imageLoad({_x(22)}, ivec2(a41.x, a41.y + ((a155 + 1) & 3) * {height}));\n')
    b0 = _r1(b0, f'imageLoad({_x(1)}, ivec2(a41.x, a41.y + a35))',
             f'imageLoad({_x(22)}, ivec2(a41.x, a41.y + (a155 & 3) * {height}))')
    b0 = _r1(b0, f'        int a34 = a9 * {height}, a35 = (1 - a9) * {height};\n', '')
    s[0] = (b0, dict(w0, binds=tuple(_x(22) if b == _x(1) else b for b in w0['binds'])))
    b1, w1 = s[12]
    b1 = _r1(b1, f'    imageStore({_x(2)}, a45, vec4(a26, 0.0, 0.0));\n',
             f'    imageStore({_x(2)}, a45, vec4(a26, 0.0, 0.0));\n'
             f'    imageStore({_x(23)}, ivec2(a45.x, a45.y + (a155 & 3) * {common["p5"]}), vec4(a26, 0.0, 0.0));\n')
    s[12] = (b1, dict(w1, binds=w1['binds'] + (_x(23),)))
    b2, w2 = s[13]
    s[13] = (_r1(b2, '            a11 = 1;\n        }\n    }\n',
                 '            a11 = 1;\n        }\n        a151[a155 & 3] = a13;\n        a150[a155 & 3] = a155;\n    }\n'),
             w2)
    for q in range(2 if k > 1 else 1):
        out.append((_fill(_U7, dict(tok, p79=q)), dict(binds=(_x(0),), save=_x(20), size=(1, 1), gate=g2)))
        out += s
    out.append((_fill(_U8, tok), dict(binds=(_x(0),), save=_x(21), size=(1, 1), gate=g2)))
    out.append((_fill(_U9, tok), dict(binds=('HOOKED', _x(0), _x(22), _x(23)), compute=(16, 16), gate=g2)))
    q1 = [a for a in q0 if a['q3']]
    if q1:
        out.append((_fill(_U14, dict(tok, p96=''.join(_fill(_U16, a) + _fill(_U17, a) for a in q1))),
                    dict(binds=(_x(0), _x(22)) + tuple(a['p97'] for a in q1), save=_x(26), comps=1,
                         size=(width, height), compute=(16, 16), gate=g2)))
    return t0, out


def shader_file(width, height, trc, directory, stepped=False, faster=0):
    """Write (once) and return the shader for an output size; the name carries a content hash."""
    text = generate(width, height, trc, stepped, faster)
    path = Path(directory) / _name(width, height, trc, stepped, faster, text)
    if not path.is_file():
        path.parent.mkdir(parents=True, exist_ok=True)
        write_once(path, text)
    return path


def _name(width, height, trc, stepped, faster, text):
    digest = hashlib.sha256(text.encode()).hexdigest()[:12]
    k1 = '-s' if stepped else (f'-f{int(faster)}' if faster else '')
    return f'motion-{width}x{height}-{trc}{k1}-{digest}.glsl'


@functools.lru_cache(maxsize=32)
def shader_name(width, height, trc='sdr', stepped=False, faster=0):
    """The file name shader_file gives this shader, without writing it."""
    return _name(width, height, trc, stepped, faster, generate(width, height, trc, stepped, faster))


def lag(fps, speed=1.0):
    """Seconds the picture trails mpv's clock while Motion runs: one source frame."""
    return 1.0 / (fps * max(speed, 1e-6)) if fps and fps > 0 else 0.0


def shader_opts(level, display_fps, fps, speed=1.0, epoch=1, pause=False, phase=None, step=1, faster=False):
    """glsl-shader-opts values (a dict) for a level (LEVEL_IDS: ValueError for any other) and the
    current rates. `step` above 1 (the stepped shader only): a new picture every `step` refreshes.
    `faster`: for the shader for frames faster than the refreshes, which takes the frames a refresh."""
    if level not in LEVEL_IDS:
        raise ValueError(f'Motion level {level!r} not known')
    r = vsyncs_per_frame(display_fps, fps, speed) or 1.0
    o = {'motion_r': _f(max(r, 1.0)), 'motion_dur': _f(1.0 / fps if fps else 0.0417),
         'motion_level': str(LEVEL_IDS[level]), 'motion_epoch': str(int(epoch)),
         'motion_pause': '1' if pause else '0', 'motion_t': _f(-1.0 if phase is None else phase),
         **({'motion_step': str(int(step))} if step > 1 else {})}
    if faster:
        o['motion_f'] = _f(round(frames_per_refresh(display_fps, fps, speed), 6))
    return o


def frames_per_refresh(display_fps, fps, speed=1.0):
    """Video frames per display refresh at `speed` (0 while a rate is not known)."""
    return fps * max(speed, 1e-6) / display_fps if fps and display_fps else 0.0


def faster_runs(display_fps, fps, speed=1.0):
    """Whether the frames come between FASTER[0] and FASTER[1] frames a refresh, or in one of OVER's ranges: a
    shader for frames faster than the refreshes (`faster`) runs there."""
    return faster_form(display_fps, fps, speed) is not None


def has_form(width, height, faster):
    """Whether the form `faster` (FULL, LIGHTER, OVER2 or OVER3) runs at a picture of width x height: OVER's
    forms up to SOURCE_MAX, the others at any size."""
    return not (faster in OVER and (width > SOURCE_MAX[0] or height > SOURCE_MAX[1]))


def faster_form(display_fps, fps, speed=1.0):
    """The forms for these rates: (FULL, LIGHTER) between FASTER[0] and FASTER[1] frames a refresh, (OVER2,) or
    (OVER3,) in OVER's ranges, else None."""
    f = frames_per_refresh(display_fps, fps, speed)
    if FASTER[0] < f < FASTER[1]:
        return FULL, LIGHTER
    for g, (lo, hi) in OVER.items():
        if lo < f < hi:
            return g,
    return None


def vsyncs_per_frame(display_fps, fps, speed=1.0):
    """Display refreshes per source frame at `speed` (0 while a rate is not known)."""
    return display_fps / (fps * max(speed, 1e-6)) if fps and display_fps else 0.0


def has_new_pictures(level, display_fps, fps, speed=1.0):
    """Whether a level shows any new picture at these rates (Remove judder, 'even', needs an uneven
    cadence)."""
    r = vsyncs_per_frame(display_fps, fps, speed)
    if r <= 1.01:
        return False
    if level == 'even':
        return abs(r - round(r)) > 0.02
    return True
