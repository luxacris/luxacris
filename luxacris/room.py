# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Room: HDR video's picture for a room that is not dark.

HDR video is graded for a dark room (a surround of 5 cd/m2). In a brighter room the eye adapts to the
room and the picture's dark and middle tones look too dark. Report ITU-R BT.2390 gives the correction
for it: the system gamma falls as the surround gets brighter, by the factor
`MU ** log2(surround / REFERENCE)` (its model with the surround's luminance, MU = 0.98), 1 in the dark
room.

Here that factor is the exponent of a power on the displayed luminance, relative to the output's peak
(`adapt`, the reference; `generate`, the same as a hook on a PQ output):

    Y' = peak * (Y / peak) ** exponent      for 0 < Y < peak, Y unchanged elsewhere (the gain is 1 or less)

with the three channels scaled alike (the colour keeps its hue), and no further than the peak in any
channel: a saturated colour's luminance is far below its brightest channel. The peak itself and
black stay where they are; everything between is brighter, the dark tones most.

The surrounds the two choices stand for are assumed, not measured (SURROUND).

As a pass the player hooks it at OUTPUT, the displayed signal, the last before Dither: it runs at every picture mpv
renders, so under display sync at every refresh of a film frame, and needs a full-range BT.2020 output
(display_output.room_plan). The generator also hooks CONVERTED (STAGES; libplacebo-0017), the same signal before
frame mixing and the frame's subtitles, kept with the frame by libplacebo's frame mixer: the same picture.

In the renderer's own colour mapping (MAPPING; the player's mpv build, libplacebo-opts' surround_power and
surround_peak) the same power runs on the mapped picture's linear light, after the tone and gamut mapping and
before the output's encoding: no pass of its own, once per frame, not on the subtitles and only on a PQ output
(in its primaries, of either range). Its picture equals the shader's within the floor: about a code of a 10-bit
output apart, as much as two sessions of one of them differ.
Where it runs: PlayerWindow._room_stage.
"""
import hashlib
import math
from pathlib import Path

from .shader_write import COPYRIGHT, GPL, licence_line, write_once

# Header of the generated shader (the player's licence).
LICENCE = f'{licence_line(GPL)}\n// {COPYRIGHT}\n'

REFERENCE = 5.0                             # cd/m2: the surround HDR video is graded for (BT.2100)
MU = 0.98                                   # BT.2390: the gamma's factor per doubling of the surround
SURROUND = {'dim': 50.0, 'bright': 250.0}   # cd/m2, assumed: a lit room in the evening; a room by day
PEAKS = (100, 10000)                        # nits: the output peaks a shader is made for

# SMPTE ST 2084 (PQ)
M1, M2 = 2610 / 16384, 2523 / 4096 * 128
C1, C2, C3 = 3424 / 4096, 2413 / 4096 * 32, 2392 / 4096 * 32
LUMA = (0.2627, 0.6780, 0.0593)             # BT.2020: the HDR output's primaries
STAGES = ('OUTPUT', 'CONVERTED')            # the hook stages it runs at (module docstring)
MAPPING = 'mapping'                         # in the renderer's colour mapping: no shader (module docstring)


def exponent(room):
    """The power for `room` (a key of SURROUND): below 1, the brighter the room the lower."""
    return MU ** math.log2(SURROUND[room] / REFERENCE)


def pq_to_nits(value):
    p = min(max(value, 0.0), 1.0) ** (1 / M2)
    return 10000.0 * (max(p - C1, 0.0) / (C2 - C3 * p)) ** (1 / M1)


def nits_to_pq(nits):
    m = (max(nits, 0.0) / 10000.0) ** M1
    return ((C1 + C2 * m) / (1 + C3 * m)) ** M2


def adapt(rgb, power, peak):
    """One PQ-coded BT.2020 pixel (three values 0-1) as the shader leaves it: the reference of `generate`."""
    light = [pq_to_nits(v) for v in rgb]
    y = sum(w * v for w, v in zip(LUMA, light))
    if y <= 0.0:
        return tuple(rgb)
    gain = min((y / peak) ** (power - 1.0), peak / max(light))
    if gain <= 1.0:         # the luminance, or a channel, at or over the peak: the pixel as it is, not coded anew
        return tuple(rgb)
    return tuple(nits_to_pq(v * gain) for v in light)


_BODY = '''//!HOOK @STAGE@
//!BIND HOOKED
//!DESC luxacris room (@ROOM@, @PEAK@ nits)

const float M1 = @M1@, M2 = @M2@, C1 = @C1@, C2 = @C2@, C3 = @C3@;
const float PEAK = @PEAKY@, POWER = @POWER@;       // the peak as a part of 10000 nits
const vec3 LUMA = vec3(@LUMA@);

vec4 hook() {
    vec4 c = HOOKED_texOff(0);
    vec3 p = pow(clamp(c.rgb, 0.0, 1.0), vec3(1.0 / M2));
    vec3 light = pow(max(p - C1, 0.0) / (C2 - C3 * p), vec3(1.0 / M1));
    float y = dot(light, LUMA);
    if (y <= 0.0)
        return c;
    float top = max(light.r, max(light.g, light.b));
    float gain = min(pow(y / PEAK, POWER - 1.0), PEAK / top);
    if (gain <= 1.0)        // the luminance, or a channel, at or over the peak
        return c;
    light *= gain;
    vec3 m = pow(light, vec3(M1));
    c.rgb = pow((C1 + C2 * m) / (1.0 + C3 * m), vec3(M2));
    return c;
}
'''


def generate(room, peak, stage='OUTPUT'):
    """The shader for `room` on a PQ BT.2020 output whose peak is `peak` nits, hooked at `stage` (STAGES)."""
    if room not in SURROUND:
        raise ValueError(f'Room has no shader for {room!r}')
    if isinstance(peak, bool) or not isinstance(peak, int) or not PEAKS[0] <= peak <= PEAKS[1]:
        raise ValueError(f'Room needs the output peak in whole nits, {PEAKS[0]}-{PEAKS[1]}')
    tokens = {'@STAGE@': stage, '@ROOM@': room, '@PEAK@': str(peak), '@PEAKY@': repr(peak / 10000.0),
              '@POWER@': repr(exponent(room)), '@M1@': repr(M1), '@M2@': repr(M2), '@C1@': repr(C1),
              '@C2@': repr(C2), '@C3@': repr(C3), '@LUMA@': ', '.join(repr(v) for v in LUMA)}
    body = _BODY
    for key, value in tokens.items():
        body = body.replace(key, value)
    return LICENCE + body


def shader_file(room, peak, directory, stage='OUTPUT'):
    """Write (once) and return the shader file, `room-<room>-<peak>nits[-converted]-<sha12>.glsl` (the stage
    CONVERTED named; the same pass); the name carries a content hash."""
    text = generate(room, peak, stage)
    digest = hashlib.sha256(text.encode()).hexdigest()[:12]
    tag = '-converted' if stage == 'CONVERTED' else ''
    path = Path(directory) / f'room-{room}-{peak}nits{tag}-{digest}.glsl'
    if not path.is_file():
        path.parent.mkdir(parents=True, exist_ok=True)
        write_once(path, text)
    return path
