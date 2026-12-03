# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 The Lux Acris authors
"""GLSL compute kernels of the Double luma doublers, one pass per layer (pure Python).

The networks run on the source (low-resolution) grid: a cell is one source pixel. Feature
maps live in storage buffers as packed fp16 (C/8 uvec4 per pixel), as in the RCA kernels
(luxacris/rca/glsl.py), whose layout, tiling and strength conditioning this reuses:
  L0     pixel -> C features: zero-DC 3x3 conv (weights pre-scaled by 1/SCALE), bias (or a
         per-8x8-grid-phase bias for the streaming model), conditioning, ReLU
  Lk     C -> C 3x3 conv on a 10x10-pixel feature tile staged in shared memory, ReLU
  Llast  C -> 4 residuals (the 2x2 output phases, pixel-shuffle order dy*2 + dx), added to
         a bilinear 2x upscale of the source; writes the doubled plane (one thread per
         source pixel, 2x2 output pixels each)
Borders replicate per layer (clamped pixel coordinates), and the bilinear base clamps too.

Macros expected from the glue (luxacris/doubler/shader.py): IMG (source size), LOADPIX(q)
(source luma in 8-bit-equivalent codes), STOREPIX(p, v) (output pixel from codes), FA / FB
(uvec4 storage arrays), SIGMA (conditioned nets only).

Weights `d` (JSON-compatible nested lists):
  W: [[weight[out][in][ky][kx], bias[out]], ...]   C: int   (first layer already zero-DC)
  phase: [C][8][8] or None, grid: 8
  knots: [K], cg / cu: per layer [channels][K]       (sigma-conditioned nets only)
"""
import threading

from ..rca.glsl import TW, _cond as _cond_const, _cond_head, f, mat4, vec4

COND_UBO = True   # flexible nets: the sigma-conditioning tables in the pass's uniform block
_COLLECT = threading.local()   # set while _with_wbuf builds a pass (the uniform block exists)


def _cond(d, layer, n4, acc='a'):
    """Sigma conditioning of a layer's accumulators (as luxacris.rca.glsl._cond). In a flexible net's
    pass the per-knot gain/offset tables go into the pass's uniform block: as GLSL const arrays
    SPIRV-Cross copies them into a local array at every dynamic index, and FXC runs out of its
    4096 temporaries for a 64-channel layer (error X4505). Layout: knot j of the gain table is
    m = ceil(n4 / 4) matrices, accumulator q in column q % 4 of matrix q // 4, then the offsets;
    only the matrix index depends on the frame's sigma segment cj."""
    if d.get('knots') is None or not COND_UBO or not getattr(_COLLECT, 'on', False):
        return _cond_const(d, layer, n4, acc)
    K = len(d['knots'])
    G, U = d['cg'][layer], d['cu'][layer]          # [channels][K]
    m = -(-n4 // 4)
    bases = []
    for tab, add in ((G, 1.0), (U, 0.0)):
        bases.append(len(_WM) // 16)
        for j in range(K):
            cols = [[add + tab[c][j] for c in range(4 * q, 4 * q + 4)] for q in range(n4)] + [[0.0] * 4] * (4 * m - n4)
            for jj in range(m):
                _WM.extend(cols[4 * jj + i][o] for i in range(4) for o in range(4))
    bg, bu = bases
    out = ['  COND_SETUP', f'  int cg0 = {bg} + cj * {m}, cu0 = {bu} + cj * {m};']
    for q in range(n4):
        r, c = q // 4, q % 4
        out.append(f'  {acc}{q} = {acc}{q} * mix(WM[cg0 + {r}][{c}], WM[cg0 + {m + r}][{c}], ct) '
                   f'+ mix(WM[cu0 + {r}][{c}], WM[cu0 + {m + r}][{c}], ct);')
    return out

SCALE = 32.0    # input codes -> network units (first layer)
OSCALE = 4.0    # network output units -> codes (last layer)

HEAD = '''
#define CELLS IMG
uint cidx(ivec2 c) { c = clamp(c, ivec2(0), CELLS - 1); return uint(c.y * CELLS.x + c.x); }
'''


def _pack_store(buf, idx, accs, C):
    out = []
    for q in range(C // 8):
        a, b = accs[2 * q], accs[2 * q + 1]
        out.append(f'{buf}[{idx} * {C // 8}u + {q}u] = uvec4(packHalf2x16({a}.xy), packHalf2x16({a}.zw), '
                   f'packHalf2x16({b}.xy), packHalf2x16({b}.zw));')
    return out


def _unpack(buf, idx, C, dst):
    out = []
    for q in range(C // 8):
        out.append(f'{{ uvec4 u = {buf}[{idx} * {C // 8}u + {q}u]; '
                   f'{dst}[{2 * q}] = vec4(unpackHalf2x16(u.x), unpackHalf2x16(u.y)); '
                   f'{dst}[{2 * q + 1}] = vec4(unpackHalf2x16(u.z), unpackHalf2x16(u.w)); }}')
    return out


PH_UBO = True   # flexible nets: the phase-bias table in the pass's uniform block, not a const array


def _bias(d, b, n4, ubo=False):
    """First-layer bias, plus the per-phase bias table of a phase-conditioned net (B). ubo: the
    table goes into the pass's uniform block (WM, 4 table rows per mat4) instead of a GLSL const
    array. D3D11's FXC turns a dynamically indexed const array into indexable temporaries, and a
    wide first layer's table (8 x 8 phases x 12 vec4 = float4[768]) passes its 4096-register limit
    (error X4505); a uniform block is a constant buffer there, indexed without temporaries."""
    ph = d.get('phase')
    if ph is None:
        return [f'  vec4 a{q} = {vec4(b[4 * q:4 * q + 4])};' for q in range(n4)]
    g = d['grid']
    n = g * g * n4
    rows = [[b[c] + ph[c][py][px] for c in range(4 * q, 4 * q + 4)]
            for py in range(g) for px in range(g) for q in range(n4)]
    if ubo:
        # one phase = m = ceil(n4 / 4) matrices; accumulator q is column q % 4 of matrix q // 4, so
        # only the matrix index depends on the phase and every column index is a constant (a
        # dynamic column index would make FXC copy matrices into indexable temporaries again)
        base, m = len(_WM) // 16, -(-n4 // 4)
        for ph_i in range(g * g):
            cols = rows[ph_i * n4:(ph_i + 1) * n4] + [[0.0] * 4] * (4 * m - n4)
            for j in range(m):                  # mat4 column i = accumulator 4j + i (column-major)
                _WM.extend(cols[4 * j + i][o] for i in range(4) for o in range(4))
        idx = f'  int phm = {base} + ((cell.y % {g}) * {g} + (cell.x % {g})) * {m};'
        return [idx] + [f'  vec4 a{q} = WM[phm + {q // 4}][{q % 4}];' for q in range(n4)]
    idx = f'  int phs = ((cell.y % {g}) * {g} + (cell.x % {g})) * {n4};'
    table = ', '.join(vec4(r) for r in rows)
    return [f'  const vec4 PH[{n}] = vec4[{n}]({table});', idx] + [f'  vec4 a{q} = PH[phs + {q}];' for q in range(n4)]


def _prologue(shared):
    return [f'layout(local_size_x = {TW}, local_size_y = {TW}) in;'] + shared + [
        'void main() {',
        '  ivec2 lc = ivec2(gl_LocalInvocationID.xy);',
        f'  ivec2 cell = ivec2(gl_WorkGroupID.xy) * {TW} + lc;',
        f'  ivec2 c0 = ivec2(gl_WorkGroupID.xy) * {TW} - 1;']


def layer0(d):
    C = d['C']
    w, b = d['W'][0]
    n4 = C // 4
    T = TW + 2
    src = _prologue([f'shared float px[{T}][{T + 1}];'])
    src += [f'  for (int k = int(gl_LocalInvocationIndex); k < {T * T}; k += {TW * TW}) {{',
            f'    ivec2 q = ivec2(k % {T}, k / {T});',
            '    px[q.y][q.x] = LOADPIX(clamp(c0 + q, ivec2(0), IMG - 1));',
            '  }', '  barrier();', '  if (any(greaterThanEqual(cell, CELLS))) return;']
    src += _bias(d, b, n4)
    for ky in range(3):
        for kx in range(3):
            col = [w[c][0][ky][kx] / SCALE for c in range(C)]
            src.append(f'  {{ float v = px[lc.y + {ky}][lc.x + {kx}];' +
                       ''.join(f' a{q} += v * {vec4(col[4 * q:4 * q + 4])};' for q in range(n4)) + ' }')
    src += _cond(d, 0, n4)
    src += [f'  a{q} = max(a{q}, vec4(0.));' for q in range(n4)]
    src += ['  ' + s for s in _pack_store('FA', 'cidx(cell)', [f'a{q}' for q in range(n4)], C)]
    return '\n'.join(src + ['}'])


def _stage(inbuf, C):
    n4 = C // 4
    T = TW + 2
    src = [f'  for (int k = int(gl_LocalInvocationIndex); k < {T * T}; k += {TW * TW}) {{',
           f'    ivec2 q = ivec2(k % {T}, k / {T});',
           f'    vec4 t[{n4}];']
    src += ['    ' + s for s in _unpack(inbuf, 'cidx(c0 + q)', C, 't')]
    src += [f'    sf[{g}][q.y][q.x] = t[{g}];' for g in range(n4)]
    return src + ['  }', '  barrier();', '  if (any(greaterThanEqual(cell, CELLS))) return;']


def _conv(w, n4in, n4):
    src = []
    for ky in range(3):
        for kx in range(3):
            for g in range(n4in):
                src.append(f'  {{ vec4 x = sf[{g}][lc.y + {ky}][lc.x + {kx}];')
                for q in range(n4):
                    cols = [[w[4 * q + o][4 * g + i][ky][kx] for o in range(4)] for i in range(4)]
                    src.append(f'    a{q} += {mat4(cols)} * x;')
                src.append('  }')
    return src


def layer_mid(d, k, inbuf, outbuf):
    C = d['C']
    w, b = d['W'][k]
    n4 = C // 4
    T = TW + 2
    src = _prologue([f'shared vec4 sf[{n4}][{T}][{T + 1}];']) + _stage(inbuf, C)
    src += [f'  vec4 a{q} = {vec4(b[4 * q:4 * q + 4])};' for q in range(n4)]
    src += _conv(w, n4, n4) + _cond(d, k, n4)
    src += [f'  a{q} = max(a{q}, vec4(0.));' for q in range(n4)]
    src += ['  ' + s for s in _pack_store(outbuf, 'cidx(cell)', [f'a{q}' for q in range(n4)], C)]
    return '\n'.join(src + ['}'])


# Bilinear 2x weights of the source rows/columns (-1, 0, +1) for output phase 0 and 1.
BILINEAR = ((0.25, 0.75, 0.0), (0.0, 0.75, 0.25))


def layer_last(d, k, inbuf):
    C = d['C']
    w, b = d['W'][k]
    n4 = C // 4
    T = TW + 2
    src = _prologue([f'shared vec4 sf[{n4}][{T}][{T + 1}];']) + _stage(inbuf, C)
    src.append(f'  vec4 a0 = {vec4(b[0:4])};')
    src += _conv(w, n4, 1) + _cond(d, k, 1)
    src.append('  float p[9];')
    src += [f'  p[{3 * j + i}] = LOADPIX(clamp(cell + ivec2({i - 1}, {j - 1}), ivec2(0), IMG - 1));'
            for j in range(3) for i in range(3)]
    base = []
    for dy in range(2):
        for dx in range(2):
            terms = [f'{f(BILINEAR[dy][j] * BILINEAR[dx][i])} * p[{3 * j + i}]'
                     for j in range(3) for i in range(3) if BILINEAR[dy][j] * BILINEAR[dx][i]]
            base.append(' + '.join(terms))
    src.append(f'  vec4 o = {f(OSCALE)} * a0 + vec4({", ".join(base)});')
    src += ['  ivec2 h = cell * 2;',
            '  STOREPIX(h, o.x);', '  STOREPIX(h + ivec2(1, 0), o.y);',
            '  STOREPIX(h + ivec2(0, 1), o.z);', '  STOREPIX(h + ivec2(1, 1), o.w);']
    return '\n'.join(src + ['}'])


# The generator reads its variant (scalar or matrix cores, and the knobs above) from module
# state. plan() takes the variant as an argument and holds LOCK while it sets and reads that
# state, so generations on several threads (the player's shader worker, a warm-up, a probe)
# never see each other's variant.
LOCK = threading.RLock()
MMA_STATE = ('MMA', 'MMA_PACKED', 'MMA_CHUNKED', 'MMA_CF16', 'MMA_DB', 'MMA_OUT', 'MMA_ROWS', 'MMA_MPS')
KEEP = object()     # plan(gate_last_in=KEEP): the module's current GATE_LAST_IN


def plan(d, w, h, mma=None, gate_last_in=KEEP):
    """-> list of passes {name, src, groups}, feature buffer size (uvec4 count). The pass text
    reads the source size at run time (IMG), so one compiled program serves every size.
    mma: True for the matrix-core variant (Vulkan, VK_KHR_cooperative_matrix), False for the
    scalar one, None for the module's current settings (use_mma and the MMA_* switches below).
    gate_last_in: GATE_LAST_IN for this plan (the player keys it to the GPU API:
    luxacris.doubler.layout), KEEP for the module's current value."""
    with LOCK:
        if mma is None and gate_last_in is KEEP:
            return _plan(d, w, h)
        saved = {k: globals()[k] for k in MMA_STATE + ('GATE_LAST_IN',)}
        try:
            if mma is not None:
                use_mma(mma)
            if gate_last_in is not KEEP:
                globals()['GATE_LAST_IN'] = gate_last_in
            return _plan(d, w, h)
        finally:
            globals().update(saved)


def _plan(d, w, h):
    if d.get('arch') is not None:
        return plan_flex(d, w, h)
    head = HEAD + _cond_head(d)
    groups = (-(-w // TW), -(-h // TW))
    L = len(d['W'])
    passes = [{'name': 'L0', 'src': head + layer0(d), 'groups': groups}]
    bufs = ['FA', 'FB']
    for k in range(1, L - 1):
        passes.append({'name': f'L{k}', 'src': head + layer_mid(d, k, bufs[(k - 1) % 2], bufs[k % 2]), 'groups': groups})
    passes.append({'name': f'L{L - 1}', 'src': head + layer_last(d, L - 1, bufs[(L - 2) % 2]), 'groups': groups})
    return passes, w * h * d['C'] // 8


# ---------------------------------------------------------------------------------------
# Flexible family: per-layer widths, a k0 x k0 first layer,
# ReLU / PReLU / CReLU, residual hidden layers and a learned 5x5 linear base. Weights carry
# 'arch' (the spec); every conv is already collapsed to one plain kxk kernel.
#   relu / prelu: the buffers hold activations; crelu: they hold pre-activations z and the
#   next layer reads max(z, 0) and max(-z, 0) (its input channels cin + i are the negative
#   half); residual layers add the centre of their staged input tile.

def _act_lines(d, k, n4):
    act = d['arch']['act']
    if act == 'relu':
        return [f'  a{q} = max(a{q}, vec4(0.));' for q in range(n4)]
    if act == 'prelu':
        s = d['prelu'][k]
        return [f'  a{q} = max(a{q}, vec4(0.)) + {vec4(s[4 * q:4 * q + 4])} * min(a{q}, vec4(0.));' for q in range(n4)]
    return []        # crelu: stored pre-activation


WMODE = 'lit'   # 'lit': weights as literals in the code; 'ubo': in a uniform buffer per pass
_WM = []        # the current pass's uniform-buffer matrices (column-major floats), WMODE 'ubo'


STAGE_CH = None  # input channels staged in shared memory at once; None: stage_ch(cin)
ALWAYS_CHUNKED = False  # probe: narrow layers through the chunked staging path as well


def stage_ch(cin):
    """Chunk of input channels per staging round (measured: 16-channel
    inputs staged whole, 17-32 in chunks of 16, wider in chunks of 32)."""
    if STAGE_CH is not None:
        return STAGE_CH
    return cin if cin <= 16 else (16 if cin <= 32 else 32)


def _flex_conv(w, cin, n4, crelu, ch0=0, cc=None):
    """Accumulate a 3x3 conv over the staged tile sf into a0..a{n4-1}. The tile holds the
    stored input channels ch0 .. ch0+cc of cin (all of them by default)."""
    src = []
    cc = cin if cc is None else cc
    n4in = cc // 4
    for ky in range(3):
        for kx in range(3):
            for g in range(n4in):
                src.append(f'  {{ vec4 x = sf[{g}][lc.y + {ky}][lc.x + {kx}];')
                halves = ((0, 'x'),) if not crelu else ((0, 'max(x, vec4(0.))'), (cin, 'max(-x, vec4(0.))'))
                for off, expr in halves:
                    if crelu:
                        src.append(f'    {{ vec4 xh = {expr};')
                    v = 'xh' if crelu else 'x'
                    for q in range(n4):
                        cols = [[w[4 * q + o][off + ch0 + 4 * g + i][ky][kx] for o in range(4)] for i in range(4)]
                        if WMODE == 'ubo':
                            src.append(f'    a{q} += WM[{len(_WM) // 16}] * {v};')
                            _WM.extend(cols[i][o] for i in range(4) for o in range(4))
                        else:
                            src.append(f'    a{q} += {mat4(cols)} * {v};')
                    if crelu:
                        src.append('    }')
                src.append('  }')
    return src


def flex_layer0(d):
    a = d['arch']
    C = a['w'][0]
    w, b = d['W'][0]
    k0 = a['k0']
    r0 = k0 // 2
    n4 = C // 4
    T = TW + 2 * r0
    src = [f'layout(local_size_x = {TW}, local_size_y = {TW}) in;', f'shared float px[{T}][{T + 1}];',
           'void main() {', '  ivec2 lc = ivec2(gl_LocalInvocationID.xy);',
           f'  ivec2 cell = ivec2(gl_WorkGroupID.xy) * {TW} + lc;',
           f'  ivec2 c0 = ivec2(gl_WorkGroupID.xy) * {TW} - {r0};',
           f'  for (int k = int(gl_LocalInvocationIndex); k < {T * T}; k += {TW * TW}) {{',
           f'    ivec2 q = ivec2(k % {T}, k / {T});',
           '    px[q.y][q.x] = LOADPIX(clamp(c0 + q, ivec2(0), IMG - 1));',
           '  }', '  barrier();', '  if (any(greaterThanEqual(cell, CELLS))) return;']
    src += _bias(d, b, n4, PH_UBO)
    for ky in range(k0):
        for kx in range(k0):
            col = [w[c][0][ky][kx] / SCALE for c in range(C)]
            src.append(f'  {{ float v = px[lc.y + {ky}][lc.x + {kx}];' +
                       ''.join(f' a{q} += v * {vec4(col[4 * q:4 * q + 4])};' for q in range(n4)) + ' }')
    src += _cond(d, 0, n4) + _act_lines(d, 0, n4)
    if d.get('gates') is not None and GATE0_FUSE:
        src += _gate_lines(d['gates'][0], n4)
    src += ['  ' + s for s in _pack_store('FA', 'cidx(cell)', [f'a{q}' for q in range(n4)], C)]
    return '\n'.join(src + ['}'])


GATE0_FUSE = True  # the first layer's gate runs in the first layer's pass (it computes every channel)


def _gate_lines(gate, n4, wmat=None):
    """a{q} *= sigmoid(G a + g) for all n4 accumulators (all of the layer's channels)."""
    wmat = wmat or _wmat
    gw, gb = gate
    src = []
    for q in range(n4):
        src.append(f'  vec4 g{q} = {vec4(gb[4 * q:4 * q + 4])};')
        for i4 in range(n4):
            cols = [[gw[4 * q + o][4 * i4 + i] for o in range(4)] for i in range(4)]
            src.append(f'  g{q} += {wmat(cols)} * a{i4};')
    return src + [f'  a{q} = a{q} / (1. + exp(-g{q}));' for q in range(n4)]


def _chunked(d, w, cin, n4, inbuf, resid):
    """Shared-memory staging in chunks of STAGE_CH input channels (D3D11 allows 32 KB of
    groupshared memory: a 64-channel tile is 28 KB, 96 channels would not fit). Every
    thread passes every barrier; cells outside the picture only skip the store."""
    T = TW + 2
    nq = cin // 8
    src = _prologue([f'shared vec4 sf[{stage_ch(cin) // 4}][{T}][{T + 1}];'])
    src.append('  bool inside = all(lessThan(cell, CELLS));')
    return src, T, nq


def _stage_chunk(inbuf, cin, ch0, cc):
    T = TW + 2
    nq = cin // 8
    src = [f'  for (int k = int(gl_LocalInvocationIndex); k < {T * T}; k += {TW * TW}) {{',
           f'    ivec2 q = ivec2(k % {T}, k / {T});',
           '    uint base = cidx(c0 + q);']
    for j in range(cc // 8):
        qi = ch0 // 8 + j
        src.append(f'    {{ uvec4 u = {inbuf}[base * {nq}u + {qi}u]; '
                   f'sf[{2 * j}][q.y][q.x] = vec4(unpackHalf2x16(u.x), unpackHalf2x16(u.y)); '
                   f'sf[{2 * j + 1}][q.y][q.x] = vec4(unpackHalf2x16(u.z), unpackHalf2x16(u.w)); }}')
    return src + ['  }', '  barrier();']


def _chunked_conv(w, cin, n4, crelu, inbuf, k0c=0, kc=None):
    """Chunked staging and conv over the stored input channels k0c .. k0c+kc (all by default)."""
    src = []
    sc = stage_ch(cin if kc is None else kc)
    end = cin if kc is None else k0c + kc
    for ch0 in range(k0c, end, sc):
        cc = min(sc, end - ch0)
        if ch0 > k0c:
            src.append('  barrier();')
        src += _stage_chunk(inbuf, cin, ch0, cc)
        src += _flex_conv(w, cin, n4, crelu, ch0, cc)
    return src


def _resid_direct(inbuf, cin, n4):
    """Residual input read from the buffer at the cell itself (the chunked tile is gone)."""
    src = [f'  {{ vec4 t[{cin // 4}];']
    src += ['    ' + x for x in _unpack(inbuf, 'cidx(cell)', cin, 't')]
    src += [f'    a{q} += t[{q}];' for q in range(n4)]
    return src + ['  }']


GATE_LAST_IN = None  # GATE_SPLIT: input channels of the last (all-output, gating) part; None: equal parts
                     # (the player's shaders set it per GPU API: luxacris.doubler.GATE_LAST_IN)
GATE_UBO = False  # fused gate weights from the pass's uniform block instead of literals (smaller code)
GATE_SPLIT = True  # GATE_OUT layers split over inputs: only the last part computes every output
GATE_OUT = 32   # scalar path: a gated layer of up to this many outputs runs as one pass with its gate
                # in the epilogue (no separate memory-bound gate pass)
OUT_SLICE = 16  # output channels per pass: wider layers run as several passes (register pressure)
IN_SPLIT = 'auto'  # stored input channels per pass; wider inputs run as several passes that
                   # accumulate a partial sum in the output buffer (None: one pass; 'auto': in_split)


def in_split(cin, mult=1):
    """Stored input channels per pass (measured: inputs of 32 or more
    channels in passes of 16; w64x5 62.6 -> 22.6 ms, w48x5 28.6 -> 14.2, w32x5 6.1 -> 5.7 on
    Vulkan). mult 2 (CReLU): every stored channel feeds two input channels of the conv."""
    if IN_SPLIT == 'auto':
        return 16 // mult if cin * mult >= 32 else None
    return IN_SPLIT


def _slice(d, k, s0, sc):
    """d with layer k's output channels cut to s0 .. s0+sc (weights, bias, PReLU, conditioning)."""
    ds = dict(d)
    w, b = d['W'][k]
    ds['W'] = list(d['W'])
    ds['W'][k] = [w[s0:s0 + sc], b[s0:s0 + sc]]
    for key in ('cg', 'cu', 'prelu'):
        if d.get(key) is not None and k < len(d[key]):
            ds[key] = list(d[key])
            ds[key][k] = d[key][k][s0:s0 + sc]
    return ds


def _store_slice(buf, accs, cout, s0):
    out = []
    for q in range(len(accs) // 2):
        a, b = accs[2 * q], accs[2 * q + 1]
        out.append(f'  {buf}[cidx(cell) * {cout // 8}u + {s0 // 8 + q}u] = uvec4(packHalf2x16({a}.xy), '
                   f'packHalf2x16({a}.zw), packHalf2x16({b}.xy), packHalf2x16({b}.zw));')
    return out


def flex_layer_mid(d, k, inbuf, outbuf, s0=0, sc=None, act=True, resid=None, k0c=0, kc=None, gate=None):
    """Layer k (output channels s0 .. s0+sc; all by default) from inbuf to outbuf. act=False
    stores the conditioned pre-activation (late upsampling's last source-grid layer);
    resid=False leaves the residual to a following gate pass.
    k0c, kc: only the stored input channels k0c .. k0c+kc (split over passes, IN_SPLIT). The
    first part starts from the bias, later parts from the partial sum the previous part left
    in outbuf; only the last part conditions, activates and adds the residual.
    gate: (G, g) when this pass computes all outputs: the last part gates before the residual."""
    a = d['arch']
    cin, cout = a['w'][k - 1], len(d['W'][k][1])
    resid = d['resid'][k] if resid is None else resid
    sc = cout if sc is None else sc
    ds = _slice(d, k, s0, sc) if sc != cout else d
    w, b = ds['W'][k]
    n4in, n4 = cin // 4, sc // 4
    T = TW + 2
    crelu = a['act'] == 'crelu'
    split = kc is not None and kc < cin
    first, final = (k0c == 0, k0c + kc >= cin) if split else (True, True)
    staged = not split and cin <= stage_ch(cin) and not ALWAYS_CHUNKED
    if staged:
        src = _prologue([f'shared vec4 sf[{n4in}][{T}][{T + 1}];']) + _stage(inbuf, cin)
        src += [f'  vec4 a{q} = {vec4(b[4 * q:4 * q + 4])};' for q in range(n4)]
        src += _flex_conv(w, cin, n4, crelu)
    else:
        src, _, _ = _chunked(d, w, cin if not split else kc, n4, inbuf, d['resid'][k])
        if first:
            src += [f'  vec4 a{q} = {vec4(b[4 * q:4 * q + 4])};' for q in range(n4)]
        else:
            src += [f'  vec4 a{q} = vec4(0.);' for q in range(n4)]
        src += _chunked_conv(w, cin, n4, crelu, inbuf, k0c, kc if split else None)
        src += ['  if (!inside) return;']
        if not first:               # the partial sum of the earlier input channels
            for j in range(n4 // 2):
                src.append(f'  {{ uvec4 u = {outbuf}[cidx(cell) * {cout // 8}u + {s0 // 8 + j}u]; '
                           f'a{2 * j} += vec4(unpackHalf2x16(u.x), unpackHalf2x16(u.y)); '
                           f'a{2 * j + 1} += vec4(unpackHalf2x16(u.z), unpackHalf2x16(u.w)); }}')
    if not final:
        src += _store_slice(outbuf, [f'a{q}' for q in range(n4)], cout, s0)
        return '\n'.join(src + ['}'])
    src += _cond(ds, k, n4) + (_act_lines(ds, k, n4) if act else [])
    if gate is not None:
        assert s0 == 0 and sc == cout, 'a fused gate needs all of the layer outputs'
        src += _gate_lines(gate, n4, _wmat_ubo if GATE_UBO else None)
    if resid:
        if staged:
            src += [f'  a{q} += sf[{s0 // 4 + q}][lc.y + 1][lc.x + 1];' for q in range(n4)]
        else:                       # the chunked tile is gone: read the cell's own input channels
            for j in range(n4 // 2):
                src.append(f'  {{ uvec4 u = {inbuf}[cidx(cell) * {cin // 8}u + {s0 // 8 + j}u]; '
                           f'a{2 * j} += vec4(unpackHalf2x16(u.x), unpackHalf2x16(u.y)); '
                           f'a{2 * j + 1} += vec4(unpackHalf2x16(u.z), unpackHalf2x16(u.w)); }}')
    src += _store_slice(outbuf, [f'a{q}' for q in range(n4)], cout, s0)
    return '\n'.join(src + ['}'])


# The matrix-core switches: use_mma sets the product's configuration; the others are for development
# (comparing layouts on a GPU) and stay at these values in the product.
MMA = False     # hidden layers on the matrix cores (Vulkan GL_KHR_cooperative_matrix, fp16 16x16x16)
MMA_EMU = False  # development check: the matrix-core passes' products in scalar code, to compare on a GPU
MMA_PACKED = True  # stage the input tile as packed halves (uvec4), no unpacking
MMA_CHUNKED = False  # stage one 16-input chunk at a time; accumulators of 4 row blocks per subgroup
MMA_MPS = 4     # MMA_CHUNKED: tile row blocks per 64-lane subgroup (B reuse; 8: 64 threads for 8 rows)
MMA_MIN_IN = 16  # layers with fewer conv inputs stay scalar (an 8-input layer wastes 3/4 of a 16x16 block)
MMA_GATE = True  # MMA_CHUNKED: a gated layer computed in one pass runs its gate in the epilogue
MMA_DB = False  # MMA_CHUNKED: double-buffered staging (next chunk fetched during the products)
MMA_CF16 = False  # MMA_CHUNKED: accumulators to shared memory as halves
MMA_OUT = 16    # output channels per matrix-core pass (the input tile is staged once per pass)
MMA_ROWS = 4    # tile rows per workgroup (16 cells wide: one 16-cell matrix row block per tile row)
MMA_EXT = ('#extension GL_KHR_cooperative_matrix : require\n#extension GL_KHR_memory_scope_semantics : require\n'
           '#extension GL_EXT_shader_explicit_arithmetic_types_float16 : require\n'
           '#extension GL_KHR_shader_subgroup_basic : require\n')


def mma_out(cout):
    """Output channels per matrix-core pass: MMA_OUT, or 'auto' (measured: one pass up to 48
    outputs, 32 per pass above)."""
    if MMA_OUT == 'auto':
        return cout if cout <= 48 else 32
    return MMA_OUT


def use_mma(on=True):
    """Switch the hidden layers to the measured best matrix-core configuration (Vulkan only);
    on=False restores the scalar defaults."""
    global MMA, MMA_PACKED, MMA_CHUNKED, MMA_CF16, MMA_DB, MMA_OUT, MMA_ROWS, MMA_MPS
    MMA, MMA_PACKED, MMA_CHUNKED, MMA_CF16, MMA_DB = on, True, on, on, False
    MMA_OUT, MMA_ROWS, MMA_MPS = ('auto' if on else 16), 4, 4


def mma_weights(d, k, s0, sc):
    """Layer k's output channels s0..s0+sc as fp16 B blocks for the matrix cores: block
    (output block nb, input chunk g, tap t) is 16 conv inputs x 16 outputs, row-major; conv
    input g*16+i is stored channel g*16+i (CReLU: inputs cin.. are the negative halves);
    missing inputs/outputs are zero."""
    a = d['arch']
    cin = a['w'][k - 1]
    ceff = cin * (2 if a['act'] == 'crelu' else 1)
    G, NB = -(-ceff // 16), -(-sc // 16)
    w = d['W'][k][0]
    out = []
    for nb in range(NB):
        for g in range(G):
            for t in range(9):
                ky, kx = divmod(t, 3)
                for i in range(16):
                    j = g * 16 + i
                    for n in range(nb * 16, nb * 16 + 16):
                        out.append(float(w[s0 + n][j][ky][kx]) if j < ceff and n < sc else 0.0)
    return out


def flex_layer_mid_mma(d, k, inbuf, outbuf, s0=0, sc=None, act=True, resid=None):
    """Hidden layer k, output channels s0..s0+sc, as an implicit GEMM on the matrix cores: per
    16-cell row block of the tile and 16-output block, C[16 cells x 16 out] += A[cells x 16
    inputs] B[16 x 16] over the input chunks and the 9 taps (fp16 inputs and weights, fp32
    accumulation); the input tile is staged once for all output blocks. The epilogue (bias,
    conditioning, activation, residual) is the scalar one of flex_layer_mid.
    Index expressions are written 16u * x so that planar() leaves them alone."""
    a = d['arch']
    cin, cout = a['w'][k - 1], len(d['W'][k][1])
    resid = d['resid'][k] if resid is None else resid
    sc = cout if sc is None else sc
    ds = _slice(d, k, s0, sc) if sc != cout else d
    b = ds['W'][k][1]
    n4 = sc // 4
    mult = 2 if a['act'] == 'crelu' else 1
    ceff = cin * mult
    G, NB = -(-ceff // 16), -(-sc // 16)
    CW = NB * 16                             # sC row: the output blocks of one cell
    R = MMA_ROWS
    assert R >= 4, 'a matrix-core workgroup needs at least one full 64-lane subgroup'
    TWc, TH = 18, R + 2                      # tile with a one-cell halo
    TS = TWc * TH * 16                       # halves per chunk tile
    nq = cin // 8
    src = [f'layout(local_size_x = {16 * R}, local_size_y = 1) in;',
           (f'shared uvec4 sA[{G * TS // 8}];' if MMA_PACKED else f'shared float16_t sA[{G * TS}];'),
           f'shared float sC[{R * 16 * CW}];',
           'void main() {',
           '  uint t = gl_LocalInvocationIndex;',
           f'  ivec2 org = ivec2(gl_WorkGroupID.xy) * ivec2(16, {R});',
           f'  for (uint p = t; p < {TWc * TH}u; p += {16 * R}u) {{',
           f'    ivec2 q = ivec2(int(p % {TWc}u), int(p / {TWc}u));',
           '    uint base = cidx(org - 1 + q);']
    if MMA_PACKED:     # the tile as packed halves, 2 uvec4 per cell and chunk: stored words copy as they are
        if ceff % 16:
            src.append(f'    sA[{(G - 1) * TS // 8}u + 2u * p + 1u] = uvec4(0u);')
        for qi in range(nq):
            g, h = divmod(qi, 2)
            if mult == 1:
                src.append(f'    sA[{g * TS // 8}u + 2u * p + {h}u] = {inbuf}[base * {nq}u + {qi}u];')
            else:
                gn, hn = divmod(cin // 8 + qi, 2)
                src += [f'    {{ uvec4 u = {inbuf}[base * {nq}u + {qi}u], up, un;',
                        '      for (int c = 0; c < 4; c++) { f16vec2 v = unpackFloat2x16(u[c]); '
                        'up[c] = packFloat2x16(max(v, f16vec2(0.))); un[c] = packFloat2x16(max(-v, f16vec2(0.))); }',
                        f'      sA[{g * TS // 8}u + 2u * p + {h}u] = up; sA[{gn * TS // 8}u + 2u * p + {hn}u] = un; }}']
    else:
        if ceff % 16:      # zero the padded inputs of the last chunk
            src.append(f'    for (uint i = {ceff % 16}u; i < 16u; i++) sA[{(G - 1) * TS}u + 16u * p + i] = float16_t(0.);')
        for qi in range(nq):
            src.append(f'    {{ uvec4 u = {inbuf}[base * {nq}u + {qi}u];')
            src.append('      vec2 v0 = unpackHalf2x16(u.x), v1 = unpackHalf2x16(u.y), v2 = unpackHalf2x16(u.z), '
                       'v3 = unpackHalf2x16(u.w);')
            for e, v in enumerate(['v0.x', 'v0.y', 'v1.x', 'v1.y', 'v2.x', 'v2.y', 'v3.x', 'v3.y']):
                g, i = divmod(qi * 8 + e, 16)
                if mult == 1:
                    src.append(f'      sA[{g * TS}u + 16u * p + {i}u] = float16_t({v});')
                else:
                    gn, inn = divmod(cin + qi * 8 + e, 16)
                    src.append(f'      sA[{g * TS}u + 16u * p + {i}u] = float16_t(max({v}, 0.)); '
                               f'sA[{gn * TS}u + 16u * p + {inn}u] = float16_t(max(-{v}, 0.));')
            src.append('    }')
    src += ['  }', '  barrier();']
    if MMA_EMU:        # debug: the same products in scalar code (staging, weight layout, epilogue)
        src += ['  { uint r = t / 16u, x = t % 16u; float acc[16];',
                f'    for (uint nb = 0u; nb < {NB}u; nb++) {{',
                '    for (uint n = 0u; n < 16u; n++) acc[n] = 0.;',
                f'    for (uint g = 0u; g < {G}u; g++) for (uint tp = 0u; tp < 9u; tp++) for (uint i = 0u; i < 16u; i++) {{',
                (f'      uint ia = g * {TS}u + ((r + tp / 3u) * {TWc}u + x + tp % 3u) * 16u + i; '
                 'float av = unpackHalf2x16(sA[ia / 8u][(ia % 8u) / 2u])[ia % 2u];' if MMA_PACKED else
                 f'      float av = float(sA[g * {TS}u + ((r + tp / 3u) * {TWc}u + x + tp % 3u) * 16u + i]);'),
                f'      for (uint n = 0u; n < 16u; n++) {{ uint e = ((nb * {G}u + g) * 9u + tp) * 256u + i * 16u + n;',
                '        uint wd = WS[e / 8u][(e % 8u) / 2u]; acc[n] += av * unpackHalf2x16(wd)[e % 2u]; } }',
                f'    for (uint n = 0u; n < 16u; n++) sC[{CW}u * t + nb * 16u + n] = acc[n]; }} }}']
    else:
        cm = 'coopmat<float, gl_ScopeSubgroup, 16, 16, gl_MatrixUseAccumulator>'
        src += [f'  for (uint mb = gl_SubgroupID; mb < {R}u; mb += gl_NumSubgroups) {{']
        src += [f'    {cm} C{nb} = {cm}(0.0);' for nb in range(NB)]
        src += ['    coopmat<float16_t, gl_ScopeSubgroup, 16, 16, gl_MatrixUseA> A;',
                '    coopmat<float16_t, gl_ScopeSubgroup, 16, 16, gl_MatrixUseB> B;',
                f'    for (uint g = 0u; g < {G}u; g++) {{',
                '      for (uint tp = 0u; tp < 9u; tp++) {',
                (f'        coopMatLoad(A, sA, g * {TS // 8}u + ((mb + tp / 3u) * {TWc}u + tp % 3u) * 2u, 2, '
                 'gl_CooperativeMatrixLayoutRowMajor);' if MMA_PACKED else
                 f'        coopMatLoad(A, sA, g * {TS}u + ((mb + tp / 3u) * {TWc}u + tp % 3u) * 16u, 16, '
                 'gl_CooperativeMatrixLayoutRowMajor);')]
        for nb in range(NB):
            src += [f'        coopMatLoad(B, WS, ({nb * G}u + g) * 288u + tp * 32u, 2, gl_CooperativeMatrixLayoutRowMajor);',
                    f'        C{nb} = coopMatMulAdd(A, B, C{nb});']
        src += ['      }', '    }']
        src += [f'    coopMatStore(C{nb}, sC, mb * {16 * CW}u + {nb * 16}u, {CW}, gl_CooperativeMatrixLayoutRowMajor);'
                for nb in range(NB)]
        src += ['  }']
    src += ['  barrier();',
            '  ivec2 cell = org + ivec2(int(t % 16u), int(t / 16u));',
            '  if (any(greaterThanEqual(cell, CELLS))) return;',
            f'  uint cb = {CW}u * t;']
    src += [f'  vec4 a{q} = {vec4(b[4 * q:4 * q + 4])} + vec4(sC[cb + {4 * q}u], sC[cb + {4 * q + 1}u], '
            f'sC[cb + {4 * q + 2}u], sC[cb + {4 * q + 3}u]);' for q in range(n4)]
    src += _cond(ds, k, n4) + (_act_lines(ds, k, n4) if act else [])
    if resid:
        for j in range(n4 // 2):
            src.append(f'  {{ uvec4 u = {inbuf}[cidx(cell) * {cin // 8}u + {s0 // 8 + j}u]; '
                       f'a{2 * j} += vec4(unpackHalf2x16(u.x), unpackHalf2x16(u.y)); '
                       f'a{2 * j + 1} += vec4(unpackHalf2x16(u.z), unpackHalf2x16(u.w)); }}')
    src += _store_slice(outbuf, [f'a{q}' for q in range(n4)], cout, s0)
    return MMA_EXT + '\n'.join(src + ['}'])


def flex_layer_mid_mma2(d, k, inbuf, outbuf, s0=0, sc=None, act=True, resid=None, gate=None):
    """flex_layer_mid_mma with the input staged one 16-input chunk at a time (a small tile, so
    more workgroups fit a compute unit) and each subgroup holding the accumulators of 4 row
    blocks x all output blocks across the chunks: per tap, 4 A loads and NB B loads feed
    4 * NB matrix products. MMA_CF16: the accumulators go to shared memory as halves.
    gate: (G, g) of a gated layer whose outputs this pass computes in full: the gate
    h * sigmoid(G h + g) runs in the epilogue (before the residual), not as its own pass."""
    a = d['arch']
    cin, cout = a['w'][k - 1], len(d['W'][k][1])
    resid = d['resid'][k] if resid is None else resid
    sc = cout if sc is None else sc
    ds = _slice(d, k, s0, sc) if sc != cout else d
    b = ds['W'][k][1]
    n4 = sc // 4
    crelu = a['act'] == 'crelu'
    ceff = cin * (2 if crelu else 1)
    G, NB = -(-ceff // 16), -(-sc // 16)
    CW = NB * 16
    R = MMA_ROWS
    M = MMA_MPS                              # row blocks per subgroup
    assert M >= 4 and R % M == 0, 'a matrix-core workgroup is whole 64-lane subgroups of MMA_MPS row blocks'
    NT = 64 * R // M                         # threads
    TWc, TH = 18, R + 2
    nq = cin // 8
    ct = 'float16_t' if MMA_CF16 else 'float'
    cm = 'coopmat<float, gl_ScopeSubgroup, 16, 16, gl_MatrixUseAccumulator>'
    src = [f'layout(local_size_x = {NT}, local_size_y = 1) in;',
           f'shared uvec4 sA[{TWc * TH * 2 * (2 if MMA_DB else 1)}];', f'shared {ct} sC[{R * 16 * CW}];',
           ('uvec4 relu16(float s, uvec4 u) { uvec4 o; for (int c = 0; c < 4; c++) '
            'o[c] = packFloat2x16(max(float16_t(s) * unpackFloat2x16(u[c]), f16vec2(0.))); return o; }' if crelu else ''),
           'void main() {',
           '  uint t = gl_LocalInvocationIndex;',
           f'  ivec2 org = ivec2(gl_WorkGroupID.xy) * ivec2(16, {R});',
           f'  uint mb0 = gl_SubgroupID * {M}u;',
           f'  bool act_ = mb0 < {R}u;']
    src += [f'  {cm} C{j}_{nb} = {cm}(0.0);' for j in range(M) for nb in range(NB)]
    src += ['  coopmat<float16_t, gl_ScopeSubgroup, 16, 16, gl_MatrixUseA> ' + ', '.join(f'A{j}' for j in range(M)) + ';',
            '  coopmat<float16_t, gl_ScopeSubgroup, 16, 16, gl_MatrixUseB> B;']

    def half(j0):          # (stored word index, sign) of conv inputs j0 .. j0+7, or None (zero)
        if j0 >= ceff:
            return None
        return (j0 // 8, 1) if j0 < cin else ((j0 - cin) // 8, -1)

    def word(g, h, base):  # the uvec4 of conv inputs 16g+8h .. +7 at cell index `base`
        hs = half(16 * g + 8 * h)
        if hs is None:
            return 'uvec4(0u)'
        w = f'{inbuf}[{base} * {nq}u + {hs[0]}u]'
        if not crelu:
            return w
        sg = '' if hs[1] > 0 else '-'
        return f'relu16({sg}1, {w})'

    def compute(g, off):
        out = ['  if (act_) {',
               '    for (uint tp = 0u; tp < 9u; tp++) {',
               f'      uint o0 = {off}u + ((mb0 + tp / 3u) * {TWc}u + tp % 3u) * 2u;']
        out += [f'      coopMatLoad(A{j}, sA, o0 + {j * TWc * 2}u, 2, gl_CooperativeMatrixLayoutRowMajor);' for j in range(M)]
        for nb in range(NB):
            out.append(f'      coopMatLoad(B, WS, {(nb * G + g) * 288}u + tp * 32u, 2, gl_CooperativeMatrixLayoutRowMajor);')
            out += [f'      C{j}_{nb} = coopMatMulAdd(A{j}, B, C{j}_{nb});' for j in range(M)]
        return out + ['    }', '  }']

    NC = TWc * TH
    if MMA_DB:             # double-buffered: chunk g+1 is fetched into registers while chunk g multiplies
        its = -(-NC // NT)
        src += [f'  uint pc{i} = min(t + {i * NT}u, {NC - 1}u); '
                f'uint ba{i} = cidx(org - 1 + ivec2(int(pc{i} % {TWc}u), int(pc{i} / {TWc}u)));' for i in range(its)]
        for i in range(its):
            for h in range(2):
                src.append(f'  sA[2u * pc{i} + {h}u] = {word(0, h, f"ba{i}")};')
        src.append('  barrier();')
        for g in range(G):
            off = (g % 2) * NC * 2
            if g + 1 < G:
                src += [f'  uvec4 n{g}_{i}_{h} = {word(g + 1, h, f"ba{i}")};' for i in range(its) for h in range(2)]
            src += compute(g, off)
            if g + 1 < G:
                noff = ((g + 1) % 2) * NC * 2
                src += [f'  sA[{noff}u + 2u * pc{i} + {h}u] = n{g}_{i}_{h};' for i in range(its) for h in range(2)]
                src.append('  barrier();')
    else:
        for g in range(G):
            if g:
                src.append('  barrier();')
            src += [f'  for (uint p = t; p < {NC}u; p += {NT}u) {{',
                    f'    ivec2 q = ivec2(int(p % {TWc}u), int(p / {TWc}u));',
                    '    uint base = cidx(org - 1 + q);']
            src += [f'    sA[2u * p + {h}u] = {word(g, h, "base")};' for h in range(2)]
            src += ['  }', '  barrier();'] + compute(g, 0)
    src.append('  if (act_) {')
    for j in range(M):
        for nb in range(NB):
            v = f'C{j}_{nb}' if not MMA_CF16 else \
                f'coopmat<float16_t, gl_ScopeSubgroup, 16, 16, gl_MatrixUseAccumulator>(C{j}_{nb})'
            src.append(f'    coopMatStore({v}, sC, (mb0 + {j}u) * {16 * CW}u + {nb * 16}u, {CW}, '
                       'gl_CooperativeMatrixLayoutRowMajor);')
    src += ['  }', '  barrier();']
    if NT == 16 * R:
        src += ['  ivec2 cell = org + ivec2(int(t % 16u), int(t / 16u));',
                '  if (any(greaterThanEqual(cell, CELLS))) return;',
                f'  uint cb = {CW}u * t;']
    else:                  # fewer threads than cells: each thread runs the epilogue for several
        src += [f'  for (uint e = t; e < {16 * R}u; e += {NT}u) {{',
                '  ivec2 cell = org + ivec2(int(e % 16u), int(e / 16u));',
                '  if (any(greaterThanEqual(cell, CELLS))) continue;',
                f'  uint cb = {CW}u * e;']
    src += [f'  vec4 a{q} = {vec4(b[4 * q:4 * q + 4])} + vec4(float(sC[cb + {4 * q}u]), float(sC[cb + {4 * q + 1}u]), '
            f'float(sC[cb + {4 * q + 2}u]), float(sC[cb + {4 * q + 3}u]));' for q in range(n4)]
    src += _cond(ds, k, n4) + (_act_lines(ds, k, n4) if act else [])
    if gate is not None:
        assert s0 == 0 and sc == cout, 'a fused gate needs all of the layer outputs'
        src += _gate_lines(gate, n4, mat4)
    if resid:
        for j in range(n4 // 2):
            src.append(f'  {{ uvec4 u = {inbuf}[cidx(cell) * {cin // 8}u + {s0 // 8 + j}u]; '
                       f'a{2 * j} += vec4(unpackHalf2x16(u.x), unpackHalf2x16(u.y)); '
                       f'a{2 * j + 1} += vec4(unpackHalf2x16(u.z), unpackHalf2x16(u.w)); }}')
    src += _store_slice(outbuf, [f'a{q}' for q in range(n4)], cout, s0)
    if NT != 16 * R:
        src.append('  }')
    return MMA_EXT + '\n'.join(src + ['}'])


PX = 1          # cells per thread along x in hidden layers (1: one cell per thread)


def _wmat(cols):
    """A weight matrix as GLSL: a literal, or (WMODE 'ubo') an element of the pass's uniform block."""
    if WMODE == 'ubo':
        _WM.extend(cols[i][o] for i in range(4) for o in range(4))
        return f'WM[{len(_WM) // 16 - 1}]'
    return mat4(cols)


def _wmat_ubo(cols):
    """A weight matrix from the pass's uniform block whatever WMODE is."""
    _WM.extend(cols[i][o] for i in range(4) for o in range(4))
    return f'WM[{len(_WM) // 16 - 1}]'


def _rename(lines, p):
    import re
    return [re.sub(r'\ba(\d+)\b', lambda m: f'a{m.group(1)}_{p}', x) for x in lines]


def flex_layer_mid_px(d, k, inbuf, outbuf, s0=0, sc=None, act=True, resid=None, px=2):
    """Layer k like flex_layer_mid, but every thread computes px horizontally adjacent cells:
    a weight is fetched once for px multiply-adds, and a staged row of px + 2 taps serves
    3 * px products. Input channels are staged in chunks of stage_ch(cin)."""
    a = d['arch']
    cin, cout = a['w'][k - 1], len(d['W'][k][1])
    resid = d['resid'][k] if resid is None else resid
    sc = cout if sc is None else sc
    ds = _slice(d, k, s0, sc) if sc != cout else d
    w, b = ds['W'][k]
    n4 = sc // 4
    crelu = a['act'] == 'crelu'
    st = min(stage_ch(cin), cin)
    T, TX = TW + 2, TW * px + 2
    src = [f'layout(local_size_x = {TW}, local_size_y = {TW}) in;', f'shared vec4 sf[{st // 4}][{T}][{TX + 1}];',
           'void main() {', '  ivec2 lc = ivec2(gl_LocalInvocationID.xy);',
           f'  ivec2 g0 = ivec2(gl_WorkGroupID.xy) * ivec2({TW * px}, {TW});',
           f'  ivec2 cell = g0 + lc * ivec2({px}, 1);', '  ivec2 c0 = g0 - 1;']
    src += [f'  vec4 a{q}_{p} = {vec4(b[4 * q:4 * q + 4])};' for p in range(px) for q in range(n4)]
    for ch0 in range(0, cin, st):
        cc = min(st, cin - ch0)
        if ch0:
            src.append('  barrier();')
        src += [f'  for (int k = int(gl_LocalInvocationIndex); k < {T * TX}; k += {TW * TW}) {{',
                f'    ivec2 q = ivec2(k % {TX}, k / {TX});', '    uint base = cidx(c0 + q);']
        for j in range(cc // 8):
            src.append(f'    {{ uvec4 u = {inbuf}[base * {cin // 8}u + {ch0 // 8 + j}u]; '
                       f'sf[{2 * j}][q.y][q.x] = vec4(unpackHalf2x16(u.x), unpackHalf2x16(u.y)); '
                       f'sf[{2 * j + 1}][q.y][q.x] = vec4(unpackHalf2x16(u.z), unpackHalf2x16(u.w)); }}')
        src += ['  }', '  barrier();']
        for ky in range(3):
            for g in range(cc // 4):
                src.append('  {' + ' '.join(f'vec4 x{j} = sf[{g}][lc.y + {ky}][lc.x * {px} + {j}];'
                                            for j in range(px + 2)))
                halves = ((0, 'x'),) if not crelu else ((0, 'max(x{j}, vec4(0.))'), (cin, 'max(-x{j}, vec4(0.))'))
                for off, expr in halves:
                    v = 'x'
                    if crelu:
                        v = 'h'
                        src.append('    {' + ' '.join(f'vec4 h{j} = {expr.format(j=j)};' for j in range(px + 2)))
                    for kx in range(3):
                        for q in range(n4):
                            cols = [[w[4 * q + o][off + ch0 + 4 * g + i][ky][kx] for o in range(4)] for i in range(4)]
                            m = _wmat(cols)
                            if WMODE == 'ubo':
                                src.append('    ' + ' '.join(f'a{q}_{p} += {m} * {v}{p + kx};' for p in range(px)))
                            else:
                                src.append(f'    {{ mat4 m = {m}; ' + ' '.join(f'a{q}_{p} += m * {v}{p + kx};'
                                                                         for p in range(px)) + ' }')
                    if crelu:
                        src.append('    }')
                src.append('  }')
    cond = _cond(ds, k, n4)     # once: in the uniform block its tables serve all px cells
    for p in range(px):
        c = f'(cell + ivec2({p}, 0))'
        body = list(cond) + (_act_lines(ds, k, n4) if act else [])
        if resid:
            for j in range(n4 // 2):
                body.append(f'  {{ uvec4 u = {inbuf}[cidx{c} * {cin // 8}u + {s0 // 8 + j}u]; '
                            f'a{2 * j} += vec4(unpackHalf2x16(u.x), unpackHalf2x16(u.y)); '
                            f'a{2 * j + 1} += vec4(unpackHalf2x16(u.z), unpackHalf2x16(u.w)); }}')
        body += [x.replace('cidx(cell)', f'cidx{c}') for x in _store_slice(outbuf, [f'a{q}' for q in range(n4)], cout, s0)]
        src += [f'  if (all(lessThan{c[:-1]}, CELLS))) {{'] + ['  ' + x for x in _rename(body, p)] + ['  }']
    return '\n'.join(src + ['}'])


def flex_layer_last(d, k, inbuf):
    a = d['arch']
    cin = a['w'][-1]
    w, b = d['W'][k]
    n4in = cin // 4
    T = TW + 2
    if cin > stage_ch(cin):
        src, _, _ = _chunked(d, w, cin, 1, inbuf, False)
        src.append(f'  vec4 a0 = {vec4(b[0:4])};')
        src += _chunked_conv(w, cin, 1, a['act'] == 'crelu', inbuf)
        src += ['  if (!inside) return;']
    else:
        src = _prologue([f'shared vec4 sf[{n4in}][{T}][{T + 1}];']) + _stage(inbuf, cin)
        src.append(f'  vec4 a0 = {vec4(b[0:4])};')
        src += _flex_conv(w, cin, 1, a['act'] == 'crelu')
    src += _cond(d, k, 1)
    src += _base_lines(d) + [f'  o += {f(OSCALE)} * a0;'] + _store4()
    return '\n'.join(src + ['}'])


def _base_lines(d):
    """vec4 o = the base upscale's 2x2 output phases (dy * 2 + dx) at the cell."""
    base = d.get('base')
    if base is None:
        src = ['  float p[9];']
        src += [f'  p[{3 * j + i}] = LOADPIX(clamp(cell + ivec2({i - 1}, {j - 1}), ivec2(0), IMG - 1));'
                for j in range(3) for i in range(3)]
        terms4 = []
        for dy in range(2):
            for dx in range(2):
                terms = [f'{f(BILINEAR[dy][j] * BILINEAR[dx][i])} * p[{3 * j + i}]'
                         for j in range(3) for i in range(3) if BILINEAR[dy][j] * BILINEAR[dx][i]]
                terms4.append(' + '.join(terms))
        return src + [f'  vec4 o = vec4({", ".join(terms4)});']
    src = ['  vec4 o = vec4(0.);']
    for j in range(5):
        for i in range(5):
            wv = [base[ph][0][j][i] for ph in range(4)]
            src.append(f'  o += {vec4(wv)} * LOADPIX(clamp(cell + ivec2({i - 2}, {j - 2}), ivec2(0), IMG - 1));')
    return src


def _store4():
    return ['  ivec2 h = cell * 2;',
            '  STOREPIX(h, o.x);', '  STOREPIX(h + ivec2(1, 0), o.y);',
            '  STOREPIX(h + ivec2(0, 1), o.z);', '  STOREPIX(h + ivec2(1, 1), o.w);']


def _cell_pass(shared=()):
    """Prologue of a cell-local pass (no shared tile): cells outside the picture return."""
    return _prologue(list(shared)) + ['  if (any(greaterThanEqual(cell, CELLS))) return;']


def flex_dw(d, k, inbuf, outbuf='FC'):
    """Depthwise k x k part of a separable layer: every stored input channel (both CReLU
    halves) convolved with its own kernel plus bias, into outbuf (cin * mult channels).
    Input channels are staged 8 at a time in a (TW + 2r)^2 tile."""
    a = d['arch']
    cin = a['w'][k - 1]
    crelu = a['act'] == 'crelu'
    dw, db = d['dwk'][k]              # [cin * mult][kk][kk], [cin * mult]
    kk = len(dw[0])
    r = kk // 2
    T = TW + 2 * r
    ctot = cin * (2 if crelu else 1)
    src = [f'layout(local_size_x = {TW}, local_size_y = {TW}) in;', f'shared vec4 sf[2][{T}][{T + 1}];',
           'void main() {', '  ivec2 lc = ivec2(gl_LocalInvocationID.xy);',
           f'  ivec2 cell = ivec2(gl_WorkGroupID.xy) * {TW} + lc;',
           f'  ivec2 c0 = ivec2(gl_WorkGroupID.xy) * {TW} - {r};',
           '  bool inside = all(lessThan(cell, CELLS));']
    for j in range(cin // 8):
        if j:
            src.append('  barrier();')
        src += [f'  for (int k = int(gl_LocalInvocationIndex); k < {T * T}; k += {TW * TW}) {{',
                f'    ivec2 q = ivec2(k % {T}, k / {T});',
                f'    uvec4 u = {inbuf}[cidx(c0 + q) * {cin // 8}u + {j}u];',
                '    sf[0][q.y][q.x] = vec4(unpackHalf2x16(u.x), unpackHalf2x16(u.y));',
                '    sf[1][q.y][q.x] = vec4(unpackHalf2x16(u.z), unpackHalf2x16(u.w));', '  }', '  barrier();']
        src.append('  {')
        halves = [(0, '{}')] if not crelu else [(0, 'max({}, vec4(0.))'), (cin, 'max(-{}, vec4(0.))')]
        for off, expr in halves:
            for g in range(2):
                c = [off + 8 * j + 4 * g + i for i in range(4)]
                src.append(f'  vec4 e{g}_{off} = {vec4([db[x] for x in c])};')
            for ky in range(kk):
                for kx in range(kk):
                    for g in range(2):
                        c = [off + 8 * j + 4 * g + i for i in range(4)]
                        x = expr.format(f'sf[{g}][lc.y + {ky}][lc.x + {kx}]')
                        src.append(f'  e{g}_{off} += {vec4([dw[q][ky][kx] for q in c])} * {x};')
            q0 = (off + 8 * j) // 8
            src.append(f'  if (inside) {outbuf}[cidx(cell) * {ctot // 8}u + {q0}u] = uvec4(packHalf2x16(e0_{off}.xy), '
                       f'packHalf2x16(e0_{off}.zw), packHalf2x16(e1_{off}.xy), packHalf2x16(e1_{off}.zw));')
        src.append('  }')
    return '\n'.join(src + ['}'])


def flex_pw(d, k, inbuf, outbuf, s0=0, sc=None, resid_buf=None):
    """Pointwise part of a separable layer (output channels s0 .. s0+sc) from the depthwise
    result in FC: conditioning, activation, residual (resid_buf: the layer input)."""
    a = d['arch']
    cin = a['w'][k - 1] * (2 if a['act'] == 'crelu' else 1)
    cout = len(d['W'][k][1])
    sc = cout if sc is None else sc
    ds = _slice(d, k, s0, sc) if sc != cout else d
    w, b = ds['W'][k]
    n4 = sc // 4
    src = _cell_pass()
    src += [f'  vec4 a{q} = {vec4(b[4 * q:4 * q + 4])};' for q in range(n4)]
    for j in range(cin // 8):
        src.append(f'  {{ uvec4 u = {inbuf}[cidx(cell) * {cin // 8}u + {j}u]; '
                   'vec4 x0 = vec4(unpackHalf2x16(u.x), unpackHalf2x16(u.y)); '
                   'vec4 x1 = vec4(unpackHalf2x16(u.z), unpackHalf2x16(u.w));')
        for g in range(2):
            for q in range(n4):
                cols = [[w[4 * q + o][8 * j + 4 * g + i][0][0] for o in range(4)] for i in range(4)]
                src.append(f'    a{q} += {_wmat(cols)} * x{g};')
        src.append('  }')
    src += _cond(ds, k, n4) + _act_lines(ds, k, n4)
    if resid_buf:
        cr = a['w'][k - 1]
        for j in range(n4 // 2):
            src.append(f'  {{ uvec4 u = {resid_buf}[cidx(cell) * {cr // 8}u + {s0 // 8 + j}u]; '
                       f'a{2 * j} += vec4(unpackHalf2x16(u.x), unpackHalf2x16(u.y)); '
                       f'a{2 * j + 1} += vec4(unpackHalf2x16(u.z), unpackHalf2x16(u.w)); }}')
    src += _store_slice(outbuf, [f'a{q}' for q in range(n4)], cout, s0)
    return '\n'.join(src + ['}'])


def flex_gate(d, k, buf, resid_buf=None):
    """Pointwise gate of layer k in place: h * sigmoid(G h + g), then the residual."""
    c = d['arch']['w'][k]
    gw, gb = d['gates'][k]            # [c][c], [c]
    n4 = c // 4
    src = _cell_pass() + [f'  vec4 t[{n4}];'] + ['  ' + x for x in _unpack(buf, 'cidx(cell)', c, 't')]
    for q in range(n4):
        src.append(f'  vec4 g{q} = {vec4(gb[4 * q:4 * q + 4])};')
        for i4 in range(n4):
            cols = [[gw[4 * q + o][4 * i4 + i] for o in range(4)] for i in range(4)]
            src.append(f'  g{q} += {_wmat(cols)} * t[{i4}];')
    src += [f'  vec4 a{q} = t[{q}] / (1. + exp(-g{q}));' for q in range(n4)]
    if resid_buf:
        src += _resid_direct(resid_buf, c, n4)
    src += ['  ' + x for x in _pack_store(buf, 'cidx(cell)', [f'a{q}' for q in range(n4)], c)]
    return '\n'.join(src + ['}'])


def flex_hr_out(d, inbuf):
    """Late upsampling: the last source-grid layer left 4 * hr channels per cell (channel
    c * 4 + dy * 2 + dx is output channel c at phase (dy, dx)). They are ReLU'd, and a 3x3
    conv over the output grid (replicated borders) gives the residual added to the base."""
    hr = d['arch']['hr']
    hw, hb = d['hconv']                # [hr][3][3], bias
    nq = 4 * hr // 8
    src = _cell_pass() + _base_lines(d)
    src += ['  ivec2 H2 = 2 * IMG - 1;', '  vec4 acc = vec4(0.);']
    for j in range(4):                 # output rows 2y-1 .. 2y+2 (relative -1 .. 2)
        for i in range(4):
            src.append(f'  {{ ivec2 O = clamp(2 * cell + ivec2({i - 1}, {j - 1}), ivec2(0), H2); '
                       'uint base = cidx(O >> 1); int ph = (O.y & 1) * 2 + (O.x & 1);')
            src.append(f'    float v[{hr}];')
            for qq in range(nq):
                src.append(f'    {{ uvec4 u = {inbuf}[base * {nq}u + {qq}u]; '
                           f'v[{2 * qq}] = max(vec4(unpackHalf2x16(u.x), unpackHalf2x16(u.y))[ph], 0.); '
                           f'v[{2 * qq + 1}] = max(vec4(unpackHalf2x16(u.z), unpackHalf2x16(u.w))[ph], 0.); }}')
            for dy in range(2):
                for dx in range(2):
                    ey, ex = j - 1 - dy, i - 1 - dx
                    if -1 <= ey <= 1 and -1 <= ex <= 1:
                        comp = 'xyzw'[dy * 2 + dx]
                        terms = ' + '.join(f'{f(hw[c][ey + 1][ex + 1])} * v[{c}]' for c in range(hr))
                        src.append(f'    acc.{comp} += {terms};')
            src.append('  }')
    src += [f'  o += {f(OSCALE)} * (acc + {f(hb)});'] + _store4()
    return '\n'.join(src + ['}'])


def buffer_channels(d):
    """Stored channels of the ping-pong feature buffers (FA, FB) and of FC (depthwise)."""
    a = d.get('arch')
    if a is None:
        return d['C'], 0
    mult = 2 if a['act'] == 'crelu' else 1
    ab = max(max(a['w']), 4 * a.get('hr', 0))
    return ab, (max(a['w']) * mult if a.get('dw') else 0)


def plan_flex(d, w, h):
    """Passes of a flexible net. Separable layers run as a depthwise pass into FC and
    pointwise pass(es); gated layers get an in-place gate pass, which also adds the
    residual; late upsampling ends with a source-grid layer of 4 * hr channels (sliced like
    a hidden layer) and an output pass."""
    a = d['arch']
    head = HEAD + _cond_head(d)
    groups = (-(-w // TW), -(-h // TW))
    L = len(d['W'])
    gated = d.get('gates') is not None
    if gated and a['act'] == 'crelu':
        raise ValueError('gates need relu or prelu layers')
    passes = [dict(_with_wbuf(lambda: head + flex_layer0(d), 'L0'), groups=groups)]
    if gated and not GATE0_FUSE:
        passes.append(dict(_with_wbuf(lambda: head + flex_gate(d, 0, 'FA'), 'G0'), groups=groups))
    bufs = ['FA', 'FB']
    mid = flex_layer_mid if PX == 1 else (lambda *x, **kw: flex_layer_mid_px(*x, px=PX, **kw))
    gm = groups if PX == 1 else (-(-w // (TW * PX)), -(-h // TW))
    hr = a.get('hr', 0)
    last = L - 1
    for k in range(1, L if hr else L - 1):
        cout = len(d['W'][k][1])
        ib, ob = bufs[(k - 1) % 2], bufs[k % 2]
        is_last = k == last
        res = bool(d['resid'][k]) if k < len(d['resid']) else False
        sep = bool(a.get('dw')) and not is_last
        if sep:
            passes.append({'name': f'D{k}', 'src': head + flex_dw(d, k, ib), 'groups': groups})
        mm = MMA and not sep and a['w'][k - 1] * (2 if a['act'] == 'crelu' else 1) >= MMA_MIN_IN
        osl = mma_out(cout) if mm else OUT_SLICE
        sfuse = gated and not is_last and not mm and not sep and PX == 1 and cout <= GATE_OUT
        if sfuse:
            osl = cout
        slices = [(0, None)] if cout <= osl else [(s0, min(osl, cout - s0)) for s0 in range(0, cout, osl)]
        fused = False
        for j, (s0, sc) in enumerate(slices):
            name = f'L{k}' + (f's{j}' if len(slices) > 1 else '')
            if sep:
                rb = ib if (res and not gated) else None
                p = _with_wbuf(lambda: head + flex_pw(d, k, 'FC', ob, s0, sc, rb), name)
                passes.append(dict(p, groups=groups))
            elif MMA and a['w'][k - 1] * (2 if a['act'] == 'crelu' else 1) >= MMA_MIN_IN:
                fuse = gated and not is_last and MMA_CHUNKED and MMA_GATE and len(slices) == 1
                kw = {'act': not is_last, 'resid': res and (fuse or not gated)}
                if fuse:
                    kw['gate'] = d['gates'][k]
                    fused = True
                p = {'name': name, 'src': head + (flex_layer_mid_mma2 if MMA_CHUNKED else flex_layer_mid_mma)(d, k, ib, ob, s0, sc if sc else cout, **kw),
                     'sbuf': mma_weights(d, k, s0, sc if sc else cout), 'threads': ((64 * MMA_ROWS // MMA_MPS) if MMA_CHUNKED else 16 * MMA_ROWS, 1)}
                passes.append(dict(p, groups=(-(-w // 16), -(-h // MMA_ROWS))))
            else:
                kw = {'act': not is_last, 'resid': res and (sfuse or not gated)}
                if sfuse:
                    kw['gate'] = d['gates'][k]
                    fused = True
                cin = a['w'][k - 1]
                ks = in_split(cin, 2 if a['act'] == 'crelu' else 1)
                if ks and PX == 1 and cin > ks:
                    bounds = [(k0c, min(ks, cin - k0c)) for k0c in range(0, cin, ks)]
                    if sfuse and GATE_SPLIT and GATE_LAST_IN and GATE_LAST_IN < bounds[-1][1]:
                        bounds = [(0, cin - GATE_LAST_IN), (cin - GATE_LAST_IN, GATE_LAST_IN)]
                    chunks = list(enumerate(bounds))
                    for g, (k0c, kc) in chunks:
                        # a fused gate needs every output only in the last part: the partial
                        # sums before it keep the narrower (cheaper) output slices
                        sub = ([(s1, min(OUT_SLICE, cout - s1)) for s1 in range(0, cout, OUT_SLICE)]
                               if sfuse and GATE_SPLIT and g < len(chunks) - 1 and cout > OUT_SLICE
                               else [(s0, sc)])
                        for j1, (s1, c1) in enumerate(sub):
                            nm = f'L{k}s{j1}k{g}' if len(sub) > 1 else f'{name}k{g}'
                            p = _with_wbuf(lambda: head + flex_layer_mid(d, k, ib, ob, s1, c1, k0c=k0c, kc=kc, **kw), nm)
                            passes.append(dict(p, groups=gm))
                    continue
                p = _with_wbuf(lambda: head + mid(d, k, ib, ob, s0, sc, **kw), name)
                passes.append(dict(p, groups=gm))
        if gated and not is_last and not fused:
            p = _with_wbuf(lambda: head + flex_gate(d, k, ob, ib if res else None), f'G{k}')
            passes.append(dict(p, groups=groups))
    if hr:
        passes.append({'name': 'HR', 'src': head + flex_hr_out(d, bufs[last % 2]), 'groups': groups})
    else:
        p = _with_wbuf(lambda: head + flex_layer_last(d, last, bufs[(last - 1) % 2]), f'L{last}')
        passes.append(dict(p, groups=groups))
    if ARITH == 'f16':
        for p in passes:
            if p['name'].startswith('L') and p['name'] not in ('L0', f'L{last}'):
                p['src'] = f16ify(p['src'])
    if LAYOUT == 'planar':
        for p in passes:
            p['src'] = planar(p['src'])
    return passes, w * h * buffer_channels(d)[0] // 8


ARITH = 'f32'   # hidden-layer arithmetic: 'f32', or 'f16' (packed half precision; Vulkan probe,
                # needs GL_EXT_shader_explicit_arithmetic_types_float16)
F16_EXT = '#extension GL_EXT_shader_explicit_arithmetic_types_float16 : require\n'


def f16ify(src):
    """Hidden-layer pass text in half precision: staged tile, accumulators, weights and the
    multiply-adds as float16 (stores and loads stay packed halves)."""
    import re
    src = src.replace('shared vec4 sf', 'shared f16vec4 sf')
    src = src.replace('vec4(unpackHalf2x16(u.x), unpackHalf2x16(u.y))', 'f16vec4(unpackFloat2x16(u.x), unpackFloat2x16(u.y))')
    src = src.replace('vec4(unpackHalf2x16(u.z), unpackHalf2x16(u.w))', 'f16vec4(unpackFloat2x16(u.z), unpackFloat2x16(u.w))')
    src = re.sub(r'\bvec4 (a\d+|x|xh|t\[\d+\]) = ', r'f16vec4 \1 = ', src)
    src = re.sub(r'= vec4\(', '= f16vec4(', src)
    src = src.replace('mat4(', 'f16mat4(').replace('vec4(0.)', 'f16vec4(0.)')
    src = re.sub(r'packHalf2x16\((a\d+)\.(xy|zw)\)', r'packFloat2x16(\1.\2)', src)
    return F16_EXT + src.replace('f16f16', 'f16')


LAYOUT = 'planar'   # feature buffers: 'planar' (8-channel planes, measured faster) or 'interleaved' (cell-major)


def planar(src):
    """Rewrite buffer indices [cell * n + q] to [q * NPIX + cell]: each group of 8 channels
    becomes a plane, so a chunk of channels is read contiguously across neighbouring cells."""
    import re
    src = src.replace('uint cidx(ivec2 c)', '#define NPIX uint(CELLS.x * CELLS.y)\nuint cidx(ivec2 c)', 1)
    return re.sub(r'\[([^\[\]]+?) \* (\d+)u \+ ([^\[\]]+?)u\]', r'[(\3u) * NPIX + \1]', src)


def _with_wbuf(build, name):
    """Run a pass builder; in WMODE 'ubo' attach its weight matrices as p['wbuf']."""
    _WM.clear()
    _COLLECT.on = True
    try:
        src = build()
    finally:
        _COLLECT.on = False
    p = {'name': name, 'src': src}
    if _WM:
        p['src'] = src.replace('WM[', f'WM_{name}[')
        p['wbuf'] = list(_WM)
        _WM.clear()
    return p
