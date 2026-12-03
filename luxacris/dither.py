# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 The Lux Acris authors
"""Output dithering for mpv/libplacebo (gpu-next).

Modes (config.DITHERS):
  auto      our error diffusion for video up to 30 fps on an 8-bit output (the
            swapchain's depth capped by the display's: output_depth), and on a
            10-bit one where the output stages are in 32-bit float, except above
            ED10_RENDERS pictures a second; libplacebo's temporal blue noise for
            faster video (a new pattern every frame averages out, at a fraction
            of the cost), in that 10-bit exception, and on another or unknown
            output depth
  ed        our error diffusion at the output depth (8 if unknown; libplacebo's
            temporal blue noise, said, at a depth other than 8 or 10)
  temporal  libplacebo blue noise with a new pattern every frame
  static    libplacebo blue noise, mpv's default (and Compare's)

The error diffusion is a compute OUTPUT hook: tile-parallel Floyd-Steinberg
with a blue-noise-modulated threshold, a vector quantizer that picks one
vertex of the colour's red<->cyan Freudenthal simplex (a fixed split of its
cube cell) by the threshold, so the expected output is the input, and a
threshold pattern that rotates or mirrors every frame. That split is not the
optimum: the split of the cell that minimises the expected perceptual error
is another fixed one, which shares 2 of its 6 tetrahedra with this one; in
a CPU model of this error diffusion the two score the same on texture,
ramps and flats, and this one 1.5-2.8 % higher (8-bit SDR) and 3.6 % (10-bit
PQ) on the colour scene. It needs the output depth (libplacebo passes none
to user shaders), so mpv then runs with `dither=no` and
`dither-depth=<depth>`; the depth is the output format's that mpv reports in
video-target-params (`format_depth`), capped by the display's
(`output_depth`). libplacebo stores the hook's input in rgba16f, which some
GPUs round toward zero; a one-texel calibration pass detects that and the
hook takes the midpoint of the truncation interval.

The pattern's orientation follows libplacebo's `frame`, which counts the hook file's pass runs, two a
render (the calibration's and the diffusion's): it takes the next of its 8 orientations with every
rendered picture (a redraw, a screenshot, each refresh under display sync), not with the video's frames.
`phase` fixes it, for a picture that does not depend on how often a frame was rendered (the golden
frames).

At 10 bits the fp16 hook input keeps only about a quarter code of precision
above half signal. So auto runs the error diffusion at 10 bits only on the
output stages in 32-bit float (the player's mpv build's libplacebo option
config.OUTPUT_FLOAT32_OPTION; `stages`), where the hook reads the picture as
libplacebo's own dither would; without them it leaves 10-bit output to
libplacebo's fused dither, and says why. What ships and its measurements:
docs/plugins/dither.md.
"""
import hashlib
import re
from pathlib import Path

from .shader_write import APACHE, COPYRIGHT, licence_line, made_for, with_header, write_once

# Header of the generated shader (Apache-2.0); the lines of hook_gate.SHADER_LICENCE.
LICENCE = f'{licence_line(APACHE)}\n// {COPYRIGHT}\n'
MASK = Path(__file__).parent / 'shaders' / 'luxacris-bluenoise128.r16'   # void-and-cluster 128x128, r16 thresholds
MASK_SIZE = 128
BT709 = (0.2126, 0.7152, 0.0722)
TILE = (28, 248)      # rows x columns per tile: 28 + 4 halo rows, stacked twice = one 64-lane workgroup
HALO = 4
STACK = 2
AMPLITUDE = 0.5       # blue-noise threshold modulation: thresholds 0.5 +/- 0.25
FILM_FPS = 30.5       # auto: error diffusion up to this frame rate

_FLOAT_FORMAT = re.compile(r'[a-z]+(?:16|32)h?f')
ED_DEPTHS = (8, 10)         # the output depths error diffusion is made for

# The output stages in 32-bit float (plan's `stages`): in effect (a frame rendered with them, and libplacebo did not
# refuse them), asked for and not confirmed yet, refused by libplacebo on this GPU, or None: this mpv's build has none.
EXACT, CHECKING, REFUSED = 'exact', 'checking', 'refused'
STAGES_WHY = {None: "this mpv's build lacks 32-bit output stages", CHECKING: 'checking the 32-bit output stages',
              REFUSED: 'no 32-bit output stages on this GPU'}
# Auto's 10-bit error diffusion runs while mpv renders at most this many pictures a second (the video's rate times
# the playback speed with the audio clock, the display's under display sync), within RENDERS_MARGIN (a 60.002 Hz
# display is a 60 Hz one). Above it, on a PQ output libplacebo's temporal blue noise turning at every render is lower
# on colour (docs/plugins/dither.md, "Measured against"); on any output the diffusion is paid at every render
# ("Cost"); under display sync without Motion Fit to this GPU weighs the output stages' whole render, its passes
# with them, at each refresh, but not whether that render fits one refresh.
ED10_RENDERS = 60
RENDERS_MARGIN = 1.01
_OUTPUT_FORMAT = re.compile(r'(?:rgba|bgra|rgb|bgr|argb|abgr)(\d+)|(?:rgb|bgr)(10)a2')


def format_depth(name):
    """Bits per colour channel of the output format in mpv's
    video-target-params/pixelformat: libplacebo's name for the swapchain format
    (rgba8, bgra8, rgb10a2, ...). None for float formats (rgba16hf), OpenGL's
    'fbo' and anything unknown."""
    m = _OUTPUT_FORMAT.fullmatch((name or '').strip().lower())
    return int(m[1] or m[2]) if m else None


def output_depth(name, bits_per_color=None):
    """The depth the picture reaches the display at: the swapchain format's
    depth (format_depth), capped by the display's own (DXGI BitsPerColor,
    display_probe.DisplayInfo.bits_per_color). This is what mpv's
    dither-depth=auto quantises to: D3D11 takes the smaller of the two
    (d3d11_color_depth), Vulkan on Windows the display's. Both pick a 10-bit
    swapchain (rgb10a2) for SDR as well, so on an 8-bit desktop the format alone
    says 10 while libplacebo dithers to 8 (measured); error
    diffusion to 10 bits there would leave the last 2 bits to the driver.
    None when the format's depth is unknown."""
    depth = format_depth(name)
    bits = bits_per_color if isinstance(bits_per_color, int) and not isinstance(bits_per_color, bool) else 0
    return bits if depth and 0 < bits < depth else depth


def float_format(name):
    """True for a floating-point output (rgba16hf, rgba32f): nothing to quantise to."""
    return bool(_FLOAT_FORMAT.fullmatch((name or '').strip().lower()))


def plan(mode, depth, failed=False, fps=None, float_output=False, rate_text=None, stages=None, renders=None,
         synced=False):
    """-> (method, bits, status): method 'ed', 'temporal' or 'static'. `fps` is
    the video's picture rate (the pictures a second mpv renders after
    deinterlacing: PlayerWindow.picture_rate), None if unknown; `rate_text` names
    it in Auto's status ('50 fps video (deinterlaced)'). On a floating-point
    output error diffusion would quantise to 8 bits, so even an explicit choice
    uses libplacebo's dither. `stages`: the output stages in 32-bit float (EXACT,
    CHECKING, REFUSED, or None where this mpv's build has none): Auto's error
    diffusion at 10 bits runs only on them. `renders`: the pictures mpv renders a
    second (the display's rate under display sync, `synced`; else the video's rate
    times the speed; None: unknown): Auto's 10-bit error diffusion runs only up
    to ED10_RENDERS, on SDR, PQ and HLG outputs alike."""
    if mode == 'static':
        return 'static', None, 'libplacebo static blue noise'
    if mode == 'temporal' or failed:
        why = ' · error diffusion failed on this GPU' if failed and mode in ('auto', 'ed') else ''
        return 'temporal', None, 'libplacebo temporal blue noise' + why
    if float_output:
        return 'temporal', None, 'libplacebo temporal blue noise · floating-point output'
    if mode == 'ed':
        if depth and depth not in ED_DEPTHS:
            # a depth error diffusion is not made for (a 6-bit panel): mpv's own dither, said
            return 'temporal', None, f'libplacebo temporal blue noise · error diffusion not made for {depth}-bit output'
        bits = depth or 8
        return 'ed', bits, f'Error diffusion · {bits}-bit' + ('' if depth else ' (output depth unknown)')
    rate = (rate_text or f'{fps:.3g} fps video') if fps else ''
    film = not (fps and fps > FILM_FPS)
    if depth == 8 and film:
        return 'ed', 8, 'Error diffusion · 8-bit output' + (f' · {rate}' if rate else '')
    if depth == 10 and film:
        if renders and renders > ED10_RENDERS * RENDERS_MARGIN:
            fast = f'display sync at {renders:.3g} Hz' if synced else f'{renders:.3g} pictures a second'
            return 'temporal', None, f'libplacebo temporal blue noise · 10-bit output · {fast}'
        if stages == EXACT:
            return 'ed', 10, 'Error diffusion · 10-bit output' + (f' · {rate}' if rate else '')
        return 'temporal', None, f'libplacebo temporal blue noise · 10-bit output · {STAGES_WHY[stages]}'
    reason = (f'{depth}-bit output' if depth not in (8, 10) else rate) if depth else 'output depth unknown'
    return 'temporal', None, f'libplacebo temporal blue noise · {reason}'


TEMPORAL_OPTION = 'dither_temporal=yes'      # libplacebo's temporal blue noise (libplacebo-opts)


def properties(method, bits=None, depth=None):
    """mpv properties for a planned method (the error-diffusion shader is added
    to glsl-shaders separately, last, so it sees the final picture). `depth`: the
    depth libplacebo's dither quantises to (output_depth), where mpv's
    dither-depth=auto would take another (Vulkan: the display's, not capped by
    the swapchain's); None: auto."""
    if method == 'ed':
        return {'dither': 'no', 'dither-depth': bits, 'libplacebo-opts': ''}
    return {'dither': 'fruit', 'dither-depth': depth or 'auto',
            'libplacebo-opts': TEMPORAL_OPTION if method == 'temporal' else ''}


# The calibration is stored in the format of the picture it corrects: four components, as the hooked
# picture's texture (with compact_hook_fbos a hook gets the format of the components it declares, and a
# one-component texture need not convert as the picture's does).
_CALIBRATION = '''//!HOOK OUTPUT
//!BIND HOOKED
//!SAVE LUXACRIS_DITHER_CAL
//!WIDTH 1
//!HEIGHT 1
//!COMPONENTS 4
//!DESC luxacris dither calibration

vec4 hook() {
    return vec4(1.0 + 0.75 / 1024.0);   // stored as 1.0 when fp16 conversion truncates
}

'''

_BODY = '''//!HOOK OUTPUT
//!BIND HOOKED
//!BIND LUXACRIS_DITHER_MASK
//!BIND LUXACRIS_DITHER_CAL
//!DESC luxacris dither (error diffusion, @BITS@-bit)
//!COMPUTE @TW@ @BH@ @THREADS@ 1

// One thread per row of a region (tile + HALO rows above, HALO columns left and
// right; the halo carries the neighbours' error in, only the tile is written).
// Rows advance as a wavefront, pixel (r, c) at step c + 2r, so each row needs
// only the previous row's last errors: a 4-entry ring per row in shared memory
// and one barrier per step. STACK tiles run side by side in one workgroup.
const int TW = @TW@, TH = @TH@, HALO = @HALO@, ROWS = @ROWS@, COLS = @COLS@;
const float TOP = @TOP@, AMP = @AMP@;
const vec3 LUMA = @LUMA@;
shared vec3 ring[@THREADS@ * 4];

// Vertex of the red<->cyan Freudenthal simplex containing fractions f, chosen by
// t from the cumulative barycentric weights in ascending luminance. The simplex
// is the chain R -> C that flips channels in descending order of the reflected
// fractions (1-r, g, b); vertices are channel bitmasks, and each one's weight
// interval starts at the summed weights of the vertices darker than it.
vec3 rcvert(vec3 f, float t, vec3 w) {
    float a0 = 1.0 - f.r, a1 = f.g, a2 = f.b;
    float d0 = -w.r, d1 = w.g, d2 = w.b;        // luminance change of flipping that channel
    int m0 = 1, m1 = 2, m2 = 4;
    if (a0 < a1) { float ta = a0; a0 = a1; a1 = ta; float td = d0; d0 = d1; d1 = td; int tm = m0; m0 = m1; m1 = tm; }
    if (a1 < a2) { float ta = a1; a1 = a2; a2 = ta; float td = d1; d1 = d2; d2 = td; int tm = m1; m1 = m2; m2 = tm; }
    if (a0 < a1) { float ta = a0; a0 = a1; a1 = ta; float td = d0; d0 = d1; d1 = td; int tm = m0; m0 = m1; m1 = tm; }
    int v1 = 1 ^ m0, v2 = v1 ^ m1;              // v0 = R (1), v3 = C (6)
    float l0 = w.r, l1 = l0 + d0, l2 = l1 + d1, l3 = l2 + d2;
    vec4 b = vec4(1.0 - a0, a0 - a1, a1 - a2, a2), P = vec4(0.0);
    bool c;
    c = l0 <= l1; P.y += c ? b.x : 0.0; P.x += c ? 0.0 : b.y;
    c = l0 <= l2; P.z += c ? b.x : 0.0; P.x += c ? 0.0 : b.z;
    c = l0 <= l3; P.w += c ? b.x : 0.0; P.x += c ? 0.0 : b.w;
    c = l1 <= l2; P.z += c ? b.y : 0.0; P.y += c ? 0.0 : b.z;
    c = l1 <= l3; P.w += c ? b.y : 0.0; P.y += c ? 0.0 : b.w;
    c = l2 <= l3; P.w += c ? b.z : 0.0; P.z += c ? 0.0 : b.w;
    int v = 1;
    if (P.y <= t && t < P.y + b.y) v = v1;
    if (P.z <= t && t < P.z + b.z) v = v2;
    if (P.w <= t && t < P.w + b.w) v = 6;
    return vec3(ivec3(v, v >> 1, v >> 2) & 1);
}

// Blue-noise threshold; the mask turns or mirrors with every render (8 orientations: `frame` counts
// this file's passes, two a render).
float threshold(ivec2 p) {
    ivec2 q = p & @N1@;
    int k = @PHASE@;
    if (k >= 4) q.x = @N1@ - q.x;
    int i = q.y, j = q.x;
    if ((k & 3) == 1) q = ivec2(j, @N1@ - i);
    else if ((k & 3) == 2) q = ivec2(@N1@ - i, @N1@ - j);
    else if ((k & 3) == 3) q = ivec2(@N1@ - j, i);
    else q = ivec2(i, j);
    return texelFetch(LUXACRIS_DITHER_MASK, q.yx, 0).x;
}

vec3 fetch(ivec2 p, ivec2 size, bool trunc) {
    vec3 c = texelFetch(HOOKED_raw, clamp(p, ivec2(0), size - 1), 0).rgb * HOOKED_mul;
    if (trunc)   // midpoint of the fp16 truncation interval: half an fp16 ulp = 2^(exponent - 11)
        c += uintBitsToFloat(floatBitsToUint(max(c, vec3(6.103515625e-05))) & uvec3(0x7F800000u)) * (1.0 / 2048.0);
    return c;
}

void hook() {
    int li = int(gl_LocalInvocationID.x);
    int r = li % ROWS;
    ivec2 size = ivec2(HOOKED_size);
    ivec2 org = ivec2(gl_WorkGroupID.xy) * ivec2(TW, @BH@) + ivec2(0, (li / ROWS) * TH) - HALO;
    int y = org.y + r;
    bool trunc = texelFetch(LUXACRIS_DITHER_CAL_raw, ivec2(0), 0).x == 1.0;
    bool rowout = r >= HALO && y < size.y;
    int a = (li - 1) * 4, b = li * 4;
    vec3 eL = vec3(0.0), cur = vec3(0.0), nxt = vec3(0.0);
    float thc = 0.5, thn = 0.5;
    if (r == 0) {
        cur = fetch(ivec2(org.x, y), size, trunc); thc = threshold(ivec2(org.x, y));
    }
    for (int s = 0; s < COLS + 2 * ROWS - 2; s++) {
        int c = s - 2 * r;
        if (c + 1 >= 0 && c + 1 < COLS) {   // fetch the next step's pixel before this step's barrier
            nxt = fetch(ivec2(org.x + c + 1, y), size, trunc); thn = threshold(ivec2(org.x + c + 1, y));
        }
        if (c >= 0 && c < COLS) {
            int x = org.x + c;
            vec3 v = clamp(cur, 0.0, 1.0) * TOP + 0.4375 * eL;
            if (r > 0) {   // the row above finished c + 1 one step ago, c two and c - 1 three steps ago
                v += 0.3125 * ring[a + (c & 3)];
                if (c > 0) v += 0.0625 * ring[a + ((c - 1) & 3)];
                if (c + 1 < COLS) v += 0.1875 * ring[a + ((c + 1) & 3)];
            }
            float thr = 0.5 + AMP * (thc - 0.5);
            vec3 n = floor(v);
            vec3 qv = clamp(n + rcvert(clamp(v - n, 0.0, 1.0), 1.0 - thr, LUMA), 0.0, TOP);
            eL = v - qv;
            ring[b + (c & 3)] = eL;
            if (rowout && c >= HALO && c < HALO + TW && x < size.x)
                imageStore(out_image, ivec2(x, y), vec4(qv * (1.0 / TOP), 1.0));
        }
        barrier();
        cur = nxt; thc = thn;
    }
}

'''


def generate(bits=8, luma=BT709, phase=None):
    """The error-diffusion shader for `bits` of output (ED_DEPTHS; run mpv with dither=no,
    dither-depth=bits). `phase` (0-7): the pattern's orientation fixed at that one, for tests (None, as
    shipped: it turns with every rendered picture)."""
    if bits not in ED_DEPTHS:
        raise ValueError('Dither supports 8- and 10-bit output')
    if phase is not None and phase not in range(8):
        raise ValueError('a phase is one of the 8 orientations, 0-7')
    th, tw = TILE
    tokens = {'@BITS@': str(bits), '@TW@': str(tw), '@TH@': str(th), '@BH@': str(STACK * th),
              '@THREADS@': str(STACK * (th + HALO)), '@HALO@': str(HALO), '@ROWS@': str(th + HALO),
              '@COLS@': str(tw + 2 * HALO), '@TOP@': repr(float((1 << bits) - 1)), '@AMP@': repr(AMPLITUDE),
              '@LUMA@': 'vec3(%r, %r, %r)' % tuple(float(v) for v in luma), '@N1@': str(MASK_SIZE - 1),
              '@PHASE@': '(frame >> 1) & 7' if phase is None else str(phase)}
    body = _BODY
    for key, value in tokens.items():
        body = body.replace(key, value)
    mask = MASK.read_bytes()
    if len(mask) != MASK_SIZE * MASK_SIZE * 2:
        raise ValueError(f'{MASK.name} is damaged')
    texture = (f'//!TEXTURE LUXACRIS_DITHER_MASK\n//!SIZE {MASK_SIZE} {MASK_SIZE}\n//!FORMAT r16\n'
               f'//!FILTER NEAREST\n//!BORDER REPEAT\n{mask.hex()}\n\n')
    return with_header(LICENCE + _CALIBRATION + body + texture, 'Dither', made_for(bits=bits))


def shader_file(bits, directory, phase=None):
    """Write (once) and return the shader file; the name carries a content hash. `phase`: generate's."""
    text = generate(bits, phase=phase)
    digest = hashlib.sha256(text.encode()).hexdigest()[:12]
    path = Path(directory) / f'dither-ed-{bits}bit-{digest}.glsl'
    if not path.is_file():
        path.parent.mkdir(parents=True, exist_ok=True)
        write_once(path, text)
    return path
