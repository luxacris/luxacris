# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 The Lux Acris authors
"""Matrix-core variant of the RCA passes (Vulkan GL_KHR_cooperative_matrix, pure Python).

The 3x3 C -> C layers and chroma's last layer (C -> Cb, Cr residuals) run as implicit
GEMMs on the GPU's matrix cores: per 16-cell row block and 16-output block, C[16 cells x 16 out] +=
A[cells x 16 inputs] B[16 x 16] over the 9 taps, fp16 inputs and weights, fp32
accumulation. The emitter is Double's (luxacris.doubler.glsl.flex_layer_mid_mma2,
its measured configuration from use_mma()), called with an RCA net described in its
terms (plain ReLU layers, no residuals); this module adds only RCA's last-layer epilogue
(residuals added to the hooked plane's pixels) and, optionally (FUSE), passes that run
two layers at once with the intermediate tile in shared memory. Chroma's first layer
(its pixels and the luma guide) runs on the matrix cores from per-cell slots built
straight from the textures, with fp16 high + low weights (layer0c_s2d). Luma's first and
last layers stay the scalar passes of luxacris.rca.glsl: both measured slower on the matrix
cores (luma's 4 residuals fill a quarter of the 16-wide output tile). The feature buffers keep the plain passes' interleaved
layout, so scalar and matrix passes mix freely. Defaults are the measured best on an
RX 9070 XT; the other knobs are the measured alternatives.

The result is the same network as the plain passes, up to fp16 rounding of the weights
(measured: the outputs differ by fp16 noise). Only Vulkan offers cooperative
matrices; Direct3D 11 (FXC, SM5.0) and OpenGL keep the plain passes.
"""
from contextlib import contextmanager
import struct

from . import glsl as G

LAYOUT = 'interleaved'  # feature buffers: 'interleaved' (the plain passes' layout) or 'planar' (8-channel planes)
LAST = 'chroma'     # the last layer on the matrix cores: True (both nets), 'chroma' (chroma only) or False
STAGED_LAST = False  # matrix last layer: residuals staged in shared memory, pixels written in row order
FIRST = 's2d-c'     # the first layer on the matrix cores too: False (scalar), True (im2col of the pixels),
                    # or from slots: 's2d' (both nets), 's2d-y' (luma only), 's2d-c' (chroma only: the
                    # default, the one measured faster than the scalar pass)
FIRST_SPLIT = True  # FIRST='s2d': the weights as fp16 high + low parts (the plain pass's precision)
L0C_ROWS = 4        # chroma's slot first layer: 16-cell row blocks per workgroup (16 threads each)
L0C_MPS = 4         # ... row blocks per subgroup (each B block loaded once for all of them)
FUSE = False        # layers fused in pairs: False, 'mid' (hidden pairs only), 'all' (the last layer too),
                    # 'mid2' (hidden pairs, the epilogue on the matrix cores: layer_pair2)
FUSE_BW = 2         # fused pass: 16-cell output blocks per tile row
FUSE_ROWS = 4       # fused pass: tile rows
FUSE_THREADS = 128  # fused pass: threads per workgroup (whole subgroups of 32 or 64 lanes)
FUSE_CF16 = False   # fused pass: accumulators to shared memory as halves (fp32 otherwise)
LAST4 = False       # luma's last layer on the matrix cores, 4 cells per row of A (layer_last4)
NOSTORE = 'RCA_NOSTORE'


def _net(d):
    """d in the doubler emitter's terms: every layer C wide, ReLU, no residual."""
    L = len(d['W'])
    return dict(d, arch={'w': [d['C']] * L, 'act': 'relu'}, resid=[False] * L)


@contextmanager
def _emitter():
    """The doubler's matrix-core emitter in its measured configuration; its module
    settings are restored afterwards, so the doubler's own shaders never change. Holds
    the emitter's LOCK (an RLock, which the doubler's plan() holds for its own switch)
    for the whole generation: the player generates the doubler on its shader worker
    thread while it generates RCA on the GUI thread."""
    from ..doubler import glsl as dg
    from ..doubler.shader import MMA_STATE
    with dg.LOCK:
        saved = {k: getattr(dg, k) for k in MMA_STATE}
        try:
            dg.use_mma(True)
            yield dg
        finally:
            for k, v in saved.items():
                setattr(dg, k, v)


def _geometry(dg):
    """(cells per workgroup (x, y), threads per workgroup) of the emitter's passes."""
    rows = dg.MMA_ROWS
    threads = 64 * rows // dg.MMA_MPS if dg.MMA_CHUNKED else 16 * rows
    return (16, rows), threads


# A decoder's padding below / right of the picture (IMG) in the hooked plane is copied
# through unchanged, as the plain last pass does (luxacris.hook_gate).
PAD = 'else if (all(lessThan(p, ivec2(HOOKED_size))))'


def _copy(d):
    return 'STOREC(p, LOADC(p));' if d.get('chroma') else 'STOREPIX(p, LOADPIX(p));'


def _residual_lines(d):
    """Add the cell's 2x2 residuals to the hooked plane's pixels (luma: a0, channel
    dy*2 + dx; chroma: Cb a0, Cr a1); pixels past the picture are copied."""
    out = ['ivec2 p0 = cell * 2;']
    for dy in range(2):
        for dx in range(2):
            c = 'xyzw'[dy * 2 + dx]
            store = (f'STOREC(p, LOADC(p) + {G.f(G.OSCALE)} * vec2(a0.{c}, a1.{c}));' if d.get('chroma') else
                     f'STOREPIX(p, LOADPIX(p) + {G.f(G.OSCALE)} * a0.{c});')
            out.append(f'{{ ivec2 p = p0 + ivec2({dx}, {dy}); if (all(lessThan(p, IMG))) {store} {PAD} {_copy(d)} }}')
    return out


def layer_mid(dg, d, k, inbuf, outbuf):
    return dg.flex_layer_mid_mma2(_net(d), k, inbuf, outbuf, act=True, resid=False)


def layer_last(dg, d, k, inbuf):
    """Last layer: the emitter's products and conditioning, then RCA's epilogue: every
    thread adds its cell's 2x2 residuals to the hooked plane."""
    assert d['r'] == 2 or d.get('chroma'), 'the matrix-core epilogue writes 2x2-pixel cells'
    (_, rows), threads = _geometry(dg)
    assert threads == 16 * rows, 'one epilogue cell per thread'
    src = dg.flex_layer_mid_mma2(_net(d), k, inbuf, NOSTORE, act=False, resid=False)
    lines = [ln for ln in src.split('\n') if NOSTORE not in ln]
    assert lines[-1] == '}' and 'ivec2 cell = ' in src
    ret = '  if (any(greaterThanEqual(cell, CELLS))) return;'
    assert lines.count(ret) == 1
    if not STAGED_LAST:     # cells past the picture: their pixels inside the plane are padding
        lines[lines.index(ret)] = ('  if (any(greaterThanEqual(cell, CELLS))) { for (int j = 0; j < 4; j++) { '
                                   'ivec2 p = cell * 2 + ivec2(j & 1, j >> 1); '
                                   f'if (all(lessThan(p, ivec2(HOOKED_size)))) {_copy(d)} }} return; }}')
        return '\n'.join(lines[:-1] + ['  ' + x for x in _residual_lines(d)] + ['}'])
    # Residuals staged in shared memory, then read-modify-written in row order (coalesced),
    # as the plain last pass does: every thread reaches the barrier (none returns early).
    lines.remove(ret)
    BW, BH = 32, 2 * rows
    chroma = bool(d.get('chroma'))
    decl = f'shared {"vec2" if chroma else "float"} sres[{BH}][{BW}];'
    lines.insert(next(i for i, ln in enumerate(lines) if ln.startswith('void main()')), decl)
    out = lines[:-1] + ['  ivec2 lq = 2 * ivec2(int(t % 16u), int(t / 16u));']
    for dy in range(2):
        for dx in range(2):
            c = 'xyzw'[dy * 2 + dx]
            v = f'vec2(a0.{c}, a1.{c})' if chroma else f'a0.{c}'
            out.append(f'  sres[lq.y + {dy}][lq.x + {dx}] = {G.f(G.OSCALE)} * {v};')
    store = 'STOREC(p, LOADC(p) + sres[q.y][q.x]);' if chroma else 'STOREPIX(p, LOADPIX(p) + sres[q.y][q.x]);'
    out += ['  barrier();',
            f'  for (uint e = t; e < {BW * BH}u; e += {threads}u) {{',
            f'    ivec2 q = ivec2(int(e % {BW}u), int(e / {BW}u)), p = org * 2 + q;',
            f'    if (all(lessThan(p, IMG))) {store} {PAD} {_copy(d)}',
            '  }', '}']
    return '\n'.join(out)


# ------------------------------------------------------------------------------- first layer
EXTENSIONS = ['#extension GL_KHR_cooperative_matrix : require', '#extension GL_KHR_memory_scope_semantics : require',
              '#extension GL_EXT_shader_explicit_arithmetic_types_float16 : require',
              '#extension GL_KHR_shader_subgroup_basic : require']
L0X, L0Y = 16, 4        # cells per workgroup (64 threads, one cell each; 4 row blocks of 16 cells)


def _f16(x):
    return struct.unpack('<e', struct.pack('<e', x))[0]


def _l0_inputs(d):
    """The first layer's conv inputs per cell, in phases (groups of K rows staged at once):
    [[(GLSL value from the staged tiles, weights of the 16 outputs), ...], ...]."""
    w, C = d['W'][0][0], d['C']
    S = G.SCALE
    if not d.get('chroma'):
        assert d['r'] == 2
        rows = []
        for j in range(6):
            for i in range(6):
                ky, dy, kx, dx = j // 2, j % 2, i // 2, i % 2
                rows.append((f'px[o.y + {j}][o.x + {i}]', [w[n][dy * 2 + dx][ky][kx] / S for n in range(C)]))
        return [rows]
    assert int(d.get('guide', 1)) == 1
    phases = []
    for ky in range(3):
        rows = []
        for kx in range(3):
            for dy in range(2):
                v = f'cpx[lc.y * 2 + {ky * 2 + dy}][lc.x + {kx}]'
                for c, ch in zip('xyzw', [dy * 2, dy * 2 + 1, 4 + dy * 2, 4 + dy * 2 + 1]):
                    rows.append((f'{v}.{c}', [w[n][ch][ky][kx] / S for n in range(C)]))
            for dy in range(4):
                v = f'lpx[lc.y * 4 + {ky * 4 + dy}][lc.x + {kx}]'
                for dx, c in enumerate('xyzw'):
                    rows.append((f'{v}.{c}', [w[n][8 + dy * 4 + dx][ky][kx] / S for n in range(C)]))
        phases.append(rows)
    return phases


def layer0(d):
    """First layer on the matrix cores: the cell's conv inputs (pixels minus 128, exact in
    fp16 for 8- to 12-bit sources) are staged per phase as rows of A (im2col, 64 cells x K)
    and multiplied by fp16 weight blocks; the bias absorbs the 128 offset. Bias (with the
    grid phase), the level term, conditioning and ReLU stay in fp32 as in the plain pass.
    -> (source, fp16 weights as a flat list of 16x16 row-major B blocks)."""
    C = d['C']
    assert C == 16
    n4 = C // 4
    phases = _l0_inputs(d)
    kp = max(-(-len(p) // 16) * 16 for p in phases)            # staged K per phase (padded)
    sbuf, comp = [], [0.0] * C
    for rows in phases:
        for g in range(-(-len(rows) // 16)):
            for k in range(16):
                r = g * 16 + k
                ws = [_f16(x) for x in rows[r][1]] if r < len(rows) else [0.0] * C
                sbuf += ws
                comp = [a + 128.0 * b for a, b in zip(comp, ws)]
    b = [x + c for x, c in zip(d['W'][0][1], comp)]
    acc = 'coopmat<float, gl_ScopeSubgroup, 16, 16, gl_MatrixUseAccumulator>'
    src = EXTENSIONS + [f'shared float16_t sX[{64 * kp}];', 'shared float sO[1024];']
    if d.get('chroma'):
        src += [f'shared vec4 cpx[{2 * (L0Y + 2)}][{L0X + 2}];', f'shared vec4 lpx[{4 * (L0Y + 2)}][{L0X + 2}];']
    else:
        src += [f'shared float px[{2 * (L0Y + 2)}][{2 * (L0X + 2)}];']
    src += ['void main() {',
            '  uint t = gl_LocalInvocationIndex;',
            f'  ivec2 lc = ivec2(int(t % {L0X}u), int(t / {L0X}u));',
            f'  ivec2 org = ivec2(gl_WorkGroupID.xy) * ivec2({L0X}, {L0Y});',
            '  ivec2 cell = org + lc, o = lc * 2, c0 = org - 1;']
    if d.get('chroma'):      # the plain pass's staging (luxacris.rca.glsl.layer0_c) for a 16x4-cell tile
        tx, ty = L0X + 2, L0Y + 2
        src += [f'  for (int k = int(t); k < {2 * ty * tx}; k += 64) {{',
                f'    ivec2 q = ivec2(k % {tx}, k / {tx});',
                '    ivec2 cc = clamp(c0 + ivec2(q.x, q.y >> 1), ivec2(0), CELLS - 1);',
                '    int py = min(cc.y * 2 + (q.y & 1), IMG.y - 1);',
                '    vec2 u0 = LOADC(ivec2(min(cc.x * 2, IMG.x - 1), py)), u1 = LOADC(ivec2(min(cc.x * 2 + 1, IMG.x - 1), py));',
                '    cpx[q.y][q.x] = vec4(u0.x, u1.x, u0.y, u1.y);',
                '  }',
                f'  for (int k = int(t); k < {4 * ty * tx}; k += 64) {{',
                f'    ivec2 q = ivec2(k % {tx}, k / {tx});',
                '    ivec2 cc = clamp(c0 + ivec2(q.x, q.y >> 2), ivec2(0), CELLS - 1);',
                '    int py = min(cc.y * 4 + (q.y & 3), IMGY.y - 1), px0 = cc.x * 4;',
                '    lpx[q.y][q.x] = vec4(LOADY(ivec2(min(px0, IMGY.x - 1), py)), LOADY(ivec2(min(px0 + 1, IMGY.x - 1), py)),',
                '                         LOADY(ivec2(min(px0 + 2, IMGY.x - 1), py)), LOADY(ivec2(min(px0 + 3, IMGY.x - 1), py)));',
                '  }']
    else:                    # luxacris.rca.glsl.layer0's scalar staging, 16x4 cells of 2x2 pixels
        pw, ph = 2 * (L0X + 2), 2 * (L0Y + 2)
        src += [f'  for (int k = int(t); k < {pw * ph}; k += 64) {{',
                f'    ivec2 q = ivec2(k % {pw}, k / {pw});',
                '    ivec2 cc = clamp(c0 + q / R, ivec2(0), CELLS - 1);',
                '    px[q.y][q.x] = LOADPIX(min(cc * R + q % R, IMG - 1));',
                '  }']
    src += ['  barrier();',
            '  bool act_ = gl_SubgroupID == 0u;       // one subgroup runs the 4 row blocks (as the hidden layers)',
            f'  {acc} ' + ', '.join(f'C{i} = {acc}(0.0)' for i in range(4)) + ';',
            '  coopmat<float16_t, gl_ScopeSubgroup, 16, 16, gl_MatrixUseA> A;',
            '  coopmat<float16_t, gl_ScopeSubgroup, 16, 16, gl_MatrixUseB> B;']
    g0 = 0
    for pi, rows in enumerate(phases):
        if pi:
            src.append('  barrier();')
        src += [f'  sX[t * {kp}u + {r}u] = float16_t({v} - 128.0);' for r, (v, _) in enumerate(rows)]
        src += [f'  sX[t * {kp}u + {r}u] = float16_t(0.0);' for r in range(len(rows), kp)] if pi == 0 or len(rows) < kp else []
        src += ['  barrier();', '  if (act_) {']
        for g in range(-(-len(rows) // 16)):
            src.append(f'    coopMatLoad(B, WS, {(g0 + g) * 32}u, 2, gl_CooperativeMatrixLayoutRowMajor);')
            for i in range(4):
                src += [f'    coopMatLoad(A, sX, {i * 16 * kp + g * 16}u, {kp}, gl_CooperativeMatrixLayoutRowMajor);',
                        f'    C{i} = coopMatMulAdd(A, B, C{i});']
        src.append('  }')
        g0 += -(-len(rows) // 16)
    src += ['  if (act_) {'] + [f'    coopMatStore(C{i}, sO, {i * 256}u, 16, gl_CooperativeMatrixLayoutRowMajor);'
                                 for i in range(4)] + ['  }', '  barrier();']
    # the level term's input: the centre cell's mean (luma; chroma: Cb, Cr and the luma guide)
    if d.get('chroma'):
        src += ['  vec3 m = vec3(0.);']
        for dy in range(2):
            src.append(f'  {{ vec4 v = cpx[lc.y * 2 + {2 + dy}][lc.x + 1]; m.xy += v.xz + v.yw; }}')
        for dy in range(4):
            src.append(f'  {{ vec4 v = lpx[lc.y * 4 + {4 + dy}][lc.x + 1]; m.z += v.x + v.y + v.z + v.w; }}')
    else:
        src += ['  float m = px[o.y + 2][o.x + 2] + px[o.y + 2][o.x + 3] + px[o.y + 3][o.x + 2] + px[o.y + 3][o.x + 3];']
    src.append('  if (any(greaterThanEqual(cell, CELLS))) return;')
    src += G._bias(d, b, n4)
    src += [f'  a{q} += vec4(sO[t * 16u + {4 * q}u], sO[t * 16u + {4 * q + 1}u], sO[t * 16u + {4 * q + 2}u], '
            f'sO[t * 16u + {4 * q + 3}u]);' for q in range(n4)]
    lvl = []
    if d.get('level') is not None:
        if d.get('chroma'):
            lv = [[x / 128.0 for x in row] for row in d['level']]
            lvl.append('  m = m * vec3(0.25, 0.25, 0.0625) - 128.;')
            for q in range(n4):
                for j in range(len(lv[0])):
                    lvl.append(f'  a{q} += m.{"xyz"[j]} * {G.vec4([lv[c][j] for c in range(4 * q, 4 * q + 4)])};')
        else:
            lv = [x / 128.0 for x in d['level']]
            lvl.append(f'  m = m * {G.f(1.0 / 4)} - 128.;')
            for q in range(n4):
                lvl.append(f'  a{q} += m * {G.vec4(lv[4 * q:4 * q + 4])};')
    return '\n'.join(src) + '\n' + G._tail0(d, n4, C, lvl), sbuf


def _split(x):
    """x as fp16 high and low parts (hi + lo matches x to about 2^-22 relative)."""
    hi = _f16(x)
    return hi, _f16(x - hi)


def l0s_weights(d):
    """Luma's first layer as B blocks for layer0_s2d: block ky (hi parts 0..2, then lo
    parts 3..5 with FIRST_SPLIT) maps slot entry k = dy * 6 + i (pixel row dy of the cell
    row, pixel column i of the 3-cell window: kx = i // 2, dx = i % 2) to the 16
    outputs; entries 12..15 are zero. -> (flat fp16 list, per-output sum of the weights)."""
    w, C, S = d['W'][0][0], d['C'], G.SCALE
    hi, lo = [], []
    for ky in range(3):
        for k in range(16):
            dy, i = divmod(k, 6)
            for n in range(C):
                x = w[n][dy * 2 + i % 2][ky][i // 2] / S if k < 12 else 0.0
                h, l = _split(x)
                hi.append(h)
                lo.append(l if FIRST_SPLIT else 0.0)
    tot = [sum(hi[(ky * 16 + k) * C + n] + lo[(ky * 16 + k) * C + n] for ky in range(3) for k in range(16))
           for n in range(C)]
    return hi + (lo if FIRST_SPLIT else []), tot


def layer0_s2d(d):
    """Luma's first layer on the matrix cores without im2col: the pixel tile is staged
    once (as the plain pass does), then every cell of the tile (with a cell row of halo
    above and below) gets one 16-half slot: its cell row's 2 pixel rows x the 6 pixel
    columns of the 3-cell window around it, minus 128 (exact in fp16 for 8- to 12-bit
    codes), and 4 zeros. A rows are slots (a 32-byte stride, as the hidden layers load
    theirs), so the 3 kernel columns fold into K and a 16-cell row block takes 3 products
    (6 with FIRST_SPLIT: the weights' fp16 high and low parts, which keep the plain pass's
    fp32 weight precision). Bias (absorbing the 128 offset), level term, conditioning and
    ReLU are layer0's fp32 epilogue. -> (source, B blocks)."""
    C = d['C']
    assert C == 16 and d['r'] == 2 and not d.get('chroma')
    n4 = C // 4
    sbuf, tot = l0s_weights(d)
    b = [x + 128.0 * t for x, t in zip(d['W'][0][1], tot)]
    nb = 2 if FIRST_SPLIT else 1
    acc = 'coopmat<float, gl_ScopeSubgroup, 16, 16, gl_MatrixUseAccumulator>'
    pw, ph = 2 * (L0X + 2), 2 * (L0Y + 2)
    ns = L0X * (L0Y + 2)                                         # slots: tile cells x cell rows with halo
    src = EXTENSIONS + [f'shared float px[{ph}][{pw}];', f'shared uvec4 sA[{2 * ns}];', 'shared float sO[1024];',
                        'void main() {',
                        '  uint t = gl_LocalInvocationIndex;',
                        f'  ivec2 lc = ivec2(int(t % {L0X}u), int(t / {L0X}u));',
                        f'  ivec2 org = ivec2(gl_WorkGroupID.xy) * ivec2({L0X}, {L0Y});',
                        '  ivec2 cell = org + lc, o = lc * 2, c0 = org - 1;',
                        f'  for (int k = int(t); k < {pw * ph}; k += 64) {{',
                        f'    ivec2 q = ivec2(k % {pw}, k / {pw});',
                        '    ivec2 cc = clamp(c0 + q / R, ivec2(0), CELLS - 1);',
                        '    px[q.y][q.x] = LOADPIX(min(cc * R + q % R, IMG - 1));',
                        '  }',
                        '  barrier();',
                        f'  for (uint s = t; s < {ns}u; s += 64u) {{',
                        f'    int sx = int(s % {L0X}u) * 2, sy = int(s / {L0X}u) * 2;']
    for h in range(2):
        words = []
        for wd in range(4):
            k0 = h * 8 + wd * 2
            pair = []
            for k in (k0, k0 + 1):
                dy, i = divmod(k, 6)
                pair.append(f'px[sy + {dy}][sx + {i}] - 128.' if k < 12 else '0.')
            words.append(f'packHalf2x16(vec2({pair[0]}, {pair[1]}))')
        src.append(f'    sA[2u * s + {h}u] = uvec4({", ".join(words)});')
    src += ['  }', '  barrier();',
            '  if (gl_SubgroupID == 0u) {       // one subgroup runs the 4 row blocks (as the hidden layers)',
            f'    {acc} ' + ', '.join(f'C{j} = {acc}(0.0)' for j in range(L0Y)) + ';',
            '    coopmat<float16_t, gl_ScopeSubgroup, 16, 16, gl_MatrixUseA> A;',
            '    coopmat<float16_t, gl_ScopeSubgroup, 16, 16, gl_MatrixUseB> ' + ', '.join(f'B{p}' for p in range(nb)) + ';',
            '    for (uint ky = 0u; ky < 3u; ky++) {']
    src += [f'      coopMatLoad(B{p}, WS, (ky + {3 * p}u) * 32u, 2, gl_CooperativeMatrixLayoutRowMajor);' for p in range(nb)]
    for j in range(L0Y):
        src.append(f'      coopMatLoad(A, sA, ({j}u + ky) * {2 * L0X}u, 2, gl_CooperativeMatrixLayoutRowMajor);')
        src += [f'      C{j} = coopMatMulAdd(A, B{p}, C{j});' for p in range(nb)]
    src += ['    }']
    src += [f'    coopMatStore(C{j}, sO, {j * 256}u, 16, gl_CooperativeMatrixLayoutRowMajor);' for j in range(L0Y)]
    src += ['  }', '  barrier();',
            '  float m = px[o.y + 2][o.x + 2] + px[o.y + 2][o.x + 3] + px[o.y + 3][o.x + 2] + px[o.y + 3][o.x + 3];',
            '  if (any(greaterThanEqual(cell, CELLS))) return;']
    src += G._bias(d, b, n4)
    src += [f'  a{q} += vec4(sO[t * 16u + {4 * q}u], sO[t * 16u + {4 * q + 1}u], sO[t * 16u + {4 * q + 2}u], '
            f'sO[t * 16u + {4 * q + 3}u]);' for q in range(n4)]
    lvl = []
    if d.get('level') is not None:
        lv = [x / 128.0 for x in d['level']]
        lvl.append(f'  m = m * {G.f(1.0 / 4)} - 128.;')
        for q in range(n4):
            lvl.append(f'  a{q} += m * {G.vec4(lv[4 * q:4 * q + 4])};')
    return '\n'.join(src) + '\n' + G._tail0(d, n4, C, lvl), sbuf


# chroma slot entry k -> conv input channel (luxacris.rca.glsl.layer0_c's order): 0..7 the cell's
# 2x2 chroma pixels per row dy as (Cb dx0, Cb dx1, Cr dx0, Cr dx1), 8..23 the 4x4 luma guide
# pixels (row-major), 24..31 zero
_C_SLOT = [(dy * 2 + c % 2 if c < 2 else 4 + dy * 2 + c % 2) for dy in range(2) for c in range(4)] + \
          [8 + i for i in range(16)] + [None] * 8


def l0c_weights(d):
    """Chroma's first layer as B blocks for layer0c_s2d: block (tap t, half h) maps slot
    entries 16h..16h+15 of the tap's cell to the 16 outputs; the hi parts of the 18 blocks,
    then (FIRST_SPLIT) their lo parts. -> (flat fp16 list, per-output sum of the weights)."""
    w, C, S = d['W'][0][0], d['C'], G.SCALE
    hi, lo = [], []
    for t in range(9):
        ky, kx = divmod(t, 3)
        for k in range(32):
            ch = _C_SLOT[k]
            for n in range(C):
                h, l = _split(w[n][ch][ky][kx] / S) if ch is not None else (0.0, 0.0)
                hi.append(h)
                lo.append(l if FIRST_SPLIT else 0.0)
    tot = [sum(hi[i * C + n] + lo[i * C + n] for i in range(9 * 32)) for n in range(C)]
    return hi + (lo if FIRST_SPLIT else []), tot


def layer0c_s2d(d):
    """Chroma's first layer on the matrix cores without im2col: every cell of the tile (one
    cell of halo all round) gets one 32-half slot straight from the textures (its 2x2 Cb/Cr
    pixels and 4x4 luma guide pixels minus 128, clamped as the plain pass clamps them, and 8
    zeros). Each 3x3 tap loads A from the slots (a 64-byte stride) as 2 K blocks: 18 products
    per 16-cell row block (36 with FIRST_SPLIT). The level term reads the centre slot; bias,
    conditioning and ReLU are the plain pass's fp32 epilogue. -> (source, B blocks)."""
    C = d['C']
    assert C == 16 and d.get('chroma') and int(d.get('guide', 1)) == 1
    n4 = C // 4
    sbuf, tot = l0c_weights(d)
    b = [x + 128.0 * t for x, t in zip(d['W'][0][1], tot)]
    nb = 2 if FIRST_SPLIT else 1
    acc = 'coopmat<float, gl_ScopeSubgroup, 16, 16, gl_MatrixUseAccumulator>'
    R, M = L0C_ROWS, L0C_MPS
    assert M >= 4 and R % M == 0, 'every row block has a subgroup (whole 64-lane subgroups of M row blocks)'
    NT = 16 * R
    tx, ty = L0X + 2, R + 2
    ns = tx * ty
    src = EXTENSIONS + [f'layout(local_size_x = {NT}, local_size_y = 1) in;',
                        f'shared uvec4 sA[{4 * ns}];', f'shared float sO[{256 * R}];',
                        'void main() {',
                        '  uint t = gl_LocalInvocationIndex;',
                        f'  ivec2 lc = ivec2(int(t % {L0X}u), int(t / {L0X}u));',
                        f'  ivec2 org = ivec2(gl_WorkGroupID.xy) * ivec2({L0X}, {R});',
                        '  ivec2 cell = org + lc, c0 = org - 1;',
                        f'  for (uint s = t; s < {ns}u; s += {NT}u) {{',
                        f'    ivec2 cc = clamp(c0 + ivec2(int(s % {tx}u), int(s / {tx}u)), ivec2(0), CELLS - 1);',
                        '    int cx0 = min(cc.x * 2, IMG.x - 1), cx1 = min(cc.x * 2 + 1, IMG.x - 1);',
                        '    vec2 a0 = LOADC(ivec2(cx0, min(cc.y * 2, IMG.y - 1))), a1 = LOADC(ivec2(cx1, min(cc.y * 2, IMG.y - 1)));',
                        '    vec2 b0 = LOADC(ivec2(cx0, min(cc.y * 2 + 1, IMG.y - 1))), b1 = LOADC(ivec2(cx1, min(cc.y * 2 + 1, IMG.y - 1)));',
                        '    sA[4u * s] = uvec4(packHalf2x16(vec2(a0.x, a1.x) - 128.), packHalf2x16(vec2(a0.y, a1.y) - 128.),',
                        '                       packHalf2x16(vec2(b0.x, b1.x) - 128.), packHalf2x16(vec2(b0.y, b1.y) - 128.));',
                        '    int lx0 = min(cc.x * 4, IMGY.x - 1), lx1 = min(cc.x * 4 + 1, IMGY.x - 1), '
                        'lx2 = min(cc.x * 4 + 2, IMGY.x - 1), lx3 = min(cc.x * 4 + 3, IMGY.x - 1);',
                        '    uint lw[8];',
                        '    for (int dy = 0; dy < 4; dy++) {',
                        '      int py = min(cc.y * 4 + dy, IMGY.y - 1);',
                        '      lw[2 * dy] = packHalf2x16(vec2(LOADY(ivec2(lx0, py)), LOADY(ivec2(lx1, py))) - 128.);',
                        '      lw[2 * dy + 1] = packHalf2x16(vec2(LOADY(ivec2(lx2, py)), LOADY(ivec2(lx3, py))) - 128.);',
                        '    }',
                        '    sA[4u * s + 1u] = uvec4(lw[0], lw[1], lw[2], lw[3]);',
                        '    sA[4u * s + 2u] = uvec4(lw[4], lw[5], lw[6], lw[7]);',
                        '    sA[4u * s + 3u] = uvec4(0u);',
                        '  }', '  barrier();',
                        f'  uint mb0 = gl_SubgroupID * {M}u;      // this subgroup\'s first row block',
                        f'  if (mb0 < {R}u) {{',
                        f'    {acc} ' + ', '.join(f'C{j} = {acc}(0.0)' for j in range(M)) + ';',
                        '    coopmat<float16_t, gl_ScopeSubgroup, 16, 16, gl_MatrixUseA> A;',
                        '    coopmat<float16_t, gl_ScopeSubgroup, 16, 16, gl_MatrixUseB> ' +
                        ', '.join(f'B{p}' for p in range(nb)) + ';',
                        '    for (uint tp = 0u; tp < 9u; tp++) {',
                        '      for (uint h = 0u; h < 2u; h++) {']
    src += [f'        coopMatLoad(B{p}, WS, ({18 * p}u + tp * 2u + h) * 32u, 2, gl_CooperativeMatrixLayoutRowMajor);'
            for p in range(nb)]
    for j in range(M):
        src.append(f'        coopMatLoad(A, sA, ((mb0 + {j}u + tp / 3u) * {tx}u + tp % 3u) * 4u + h * 2u, 4, '
                   'gl_CooperativeMatrixLayoutRowMajor);')
        src += [f'        C{j} = coopMatMulAdd(A, B{p}, C{j});' for p in range(nb)]
    src += ['      }', '    }']
    src += [f'    coopMatStore(C{j}, sO, (mb0 + {j}u) * 256u, 16, gl_CooperativeMatrixLayoutRowMajor);' for j in range(M)]
    src += ['  }', '  barrier();',
            '  if (any(greaterThanEqual(cell, CELLS))) return;',
            # the level term: the centre cell's Cb, Cr and luma means, minus 128 (the slot's values)
            f'  uint cs = 4u * uint((lc.y + 1) * {tx} + lc.x + 1);',
            '  vec2 q0 = unpackHalf2x16(sA[cs].x), q1 = unpackHalf2x16(sA[cs].y), '
            'q2 = unpackHalf2x16(sA[cs].z), q3 = unpackHalf2x16(sA[cs].w);',
            '  vec3 m = vec3(q0.x + q0.y + q2.x + q2.y, q1.x + q1.y + q3.x + q3.y, 0.);',
            '  for (int i = 0; i < 4; i++) { vec2 u = unpackHalf2x16(sA[cs + 1u][i]), v = unpackHalf2x16(sA[cs + 2u][i]); '
            'm.z += u.x + u.y + v.x + v.y; }']
    src += G._bias(d, b, n4)
    src += [f'  a{q} += vec4(sO[t * 16u + {4 * q}u], sO[t * 16u + {4 * q + 1}u], sO[t * 16u + {4 * q + 2}u], '
            f'sO[t * 16u + {4 * q + 3}u]);' for q in range(n4)]
    lvl = []
    if d.get('level') is not None:
        lv = [[x / 128.0 for x in row] for row in d['level']]
        lvl.append('  m = m * vec3(0.25, 0.25, 0.0625);')
        for q in range(n4):
            for j in range(len(lv[0])):
                lvl.append(f'  a{q} += m.{"xyz"[j]} * {G.vec4([lv[c][j] for c in range(4 * q, 4 * q + 4)])};')
    return '\n'.join(src) + '\n' + G._tail0(d, n4, C, lvl), sbuf


# ------------------------------------------------------------------------------ fused pairs
def _epilogue(d, k, n4, acc, relu=True):
    """Bias + accumulators acc(channel), conditioning and (relu) ReLU of layer k."""
    b = d['W'][k][1]
    src = [f'vec4 a{q} = {G.vec4(b[4 * q:4 * q + 4])} + vec4({acc(4 * q)}, {acc(4 * q + 1)}, '
           f'{acc(4 * q + 2)}, {acc(4 * q + 3)});' for q in range(n4)]
    src += [x.strip() for x in G._cond(d, k, n4)]
    return src + ([f'a{q} = max(a{q}, vec4(0.));' for q in range(n4)] if relu else [])


def _gemm(tile, tile_w, blocks, wofs):
    """Per subgroup: the 9 tap B matrices (WS from uvec4 wofs) once, then for each of its
    16-cell blocks (row r, first cell x0) 9 A loads from the staged tile (tile_w cells per
    row, 2 uvec4 per cell) and products, stored to sC at the block's cells."""
    ct = 'float16_t' if FUSE_CF16 else 'float'
    cm = 'coopmat<float, gl_ScopeSubgroup, 16, 16, gl_MatrixUseAccumulator>'
    out = ['  {', '    coopmat<float16_t, gl_ScopeSubgroup, 16, 16, gl_MatrixUseB> ' +
           ', '.join(f'B{t}' for t in range(9)) + ';',
           '    coopmat<float16_t, gl_ScopeSubgroup, 16, 16, gl_MatrixUseA> A;']
    out += [f'    coopMatLoad(B{t}, WS, {wofs + 32 * t}u, 2, gl_CooperativeMatrixLayoutRowMajor);' for t in range(9)]
    out += [f'    const uvec2 BL[{len(blocks)}] = uvec2[{len(blocks)}](' +
            ', '.join(f'uvec2({x0}u, {r}u)' for r, x0 in blocks) + ');',
            f'    for (uint b = gl_SubgroupID; b < {len(blocks)}u; b += gl_NumSubgroups) {{',
            '      uint x0 = BL[b].x, r = BL[b].y;',
            f'      {cm} C = {cm}(0.0);']
    for t in range(9):
        ky, kx = divmod(t, 3)
        out += [f'      coopMatLoad(A, {tile}, ((r + {ky}u) * {tile_w}u + x0 + {kx}u) * 2u, 2, '
                'gl_CooperativeMatrixLayoutRowMajor);',
                f'      C = coopMatMulAdd(A, B{t}, C);']
    v = 'C' if not FUSE_CF16 else f'coopmat<{ct}, gl_ScopeSubgroup, 16, 16, gl_MatrixUseAccumulator>(C)'
    sw = tile_w - 2       # the result tile is the input tile less its halo
    out += [f'      coopMatStore({v}, sC, (r * {sw}u + x0) * 16u, 16, gl_CooperativeMatrixLayoutRowMajor);',
            '    }', '  }', '  barrier();']
    return out


def layer_pair(d, k, inbuf, outbuf, last=False):
    """Layers k and k + 1 in one pass. Layer k's output tile (with a one-cell halo) is
    computed on the matrix cores from an input tile with a two-cell halo, conditioned,
    ReLU'd and kept in shared memory as fp16 (the rounding of the buffer it replaces);
    layer k + 1 then runs from it. Halo cells outside the picture take the nearest picture
    cell's value, as the clamped buffer reads of separate passes do. last: layer k + 1 is
    the last layer (residuals added to the hooked plane instead of a buffer store)."""
    from ..doubler.glsl import MMA_EXT
    C, n4 = d['C'], d['C'] // 4
    BW, R, NT = FUSE_BW, FUSE_ROWS, FUSE_THREADS
    WO = 16 * BW
    WM, RM, WI, RI = WO + 2, R + 2, WO + 4, R + 4
    xs = list(range(0, WM - 15, 16))
    if xs[-1] + 16 < WM:
        xs.append(WM - 16)                   # an overlapping block covers the rest of the halo
    mid = [(r, x0) for r in range(RM) for x0 in xs]
    outb = [(r, 16 * j) for r in range(R) for j in range(BW)]
    ct = 'float16_t' if FUSE_CF16 else 'float'
    acc = (lambda c: f'float(sC[cb + {c}u])') if FUSE_CF16 else (lambda c: f'sC[cb + {c}u]')
    src = [f'layout(local_size_x = {NT}, local_size_y = 1) in;',
           f'shared uvec4 sI[{WI * RI * 2}];', f'shared uvec4 sM[{WM * RM * 2}];', f'shared {ct} sC[{WM * RM * 16}];',
           'void main() {',
           '  uint t = gl_LocalInvocationIndex;',
           f'  ivec2 org = ivec2(gl_WorkGroupID.xy) * ivec2({WO}, {R});',
           f'  for (uint p = t; p < {WI * RI}u; p += {NT}u) {{',
           f'    ivec2 q = ivec2(int(p % {WI}u), int(p / {WI}u));',
           '    uint base = cidx(org - 2 + q);']
    src += [f'    sI[2u * p + {h}u] = {inbuf}[base * {C // 8}u + {h}u];' for h in range(C // 8)]
    src += ['  }', '  barrier();']
    src += _gemm('sI', WI, mid, 0)
    src += [f'  for (uint p = t; p < {WM * RM}u; p += {NT}u) {{',
            f'    ivec2 q = ivec2(int(p % {WM}u), int(p / {WM}u));',
            '    ivec2 s = clamp(org - 1 + q, ivec2(0), CELLS - 1) - (org - 1);',
            f'    uint cb = uint(s.y * {WM} + s.x) * 16u;']
    src += ['    ' + x for x in _epilogue(d, k, n4, acc)]
    for h in range(C // 8):
        a, b = f'a{2 * h}', f'a{2 * h + 1}'
        src.append(f'    sM[2u * p + {h}u] = uvec4(packHalf2x16({a}.xy), packHalf2x16({a}.zw), '
                   f'packHalf2x16({b}.xy), packHalf2x16({b}.zw));')
    src += ['  }', '  barrier();']
    src += _gemm('sM', WM, outb, 288)
    src += [f'  for (uint e = t; e < {WO * R}u; e += {NT}u) {{',
            f'    ivec2 cell = org + ivec2(int(e % {WO}u), int(e / {WO}u));',
            '    if (any(greaterThanEqual(cell, CELLS))) continue;',
            '    uint cb = e * 16u;']
    if not last:
        src += ['    ' + x for x in _epilogue(d, k + 1, n4, acc)]
        src += ['  ' + x for x in G._pack_store(outbuf, 'cidx(cell)', [f'a{q}' for q in range(n4)], C)]
    else:
        assert d['r'] == 2 or d.get('chroma'), 'the matrix-core epilogue writes 2x2-pixel cells'
        src += ['    ' + x for x in _epilogue(d, k + 1, len(d['W'][k + 1][1]) // 4, acc, relu=False)]
        src += ['    ' + x for x in _residual_lines(d)]
    src += ['  }', '}']
    return MMA_EXT + '\n'.join(src)


# ---------------------------------------------------------------- luma's last layer, 4 cells a row
LAST4_ROWS = 4      # luma's 4-cell last layer: cell rows per workgroup (64 cells each)
LAST4_THREADS = 256  # luma's 4-cell last layer: threads (64: one subgroup runs every row; 64 x rows: one cell each)


def last4_weights(d):
    """Luma's last layer (C -> 4 residuals) as 18 fp16 B blocks for 4-cell rows of A: block
    (ky, s) maps the 16 inputs of staged cell s (0..5, cell 4g + s - 1 of a row's group g)
    to output n = o * 4 + j (residual j of cell 4g + o): the weight at tap (ky, s - o),
    zero where s - o is outside the 3x3 kernel."""
    w, C = d['W'][-1][0], d['C']
    assert C == 16 and len(w) == 4
    out = []
    for ky in range(3):
        for s in range(6):
            for c in range(16):
                for n in range(16):
                    o, j = divmod(n, 4)
                    kx = s - o
                    out.append(float(w[j][c][ky][kx]) if 0 <= kx <= 2 else 0.0)
    return out


def layer_last4(d, inbuf):
    """Luma's last layer (16 -> 4 residuals of a 2x2-pixel cell) on the matrix cores with 4
    cells per row of A, so the 16 outputs of a product are all used: N indexes (cell
    offset o, residual j). Per cell row of the workgroup's 64 x LAST4_ROWS cells: 3 kernel
    rows x 6 staged cells = 18 products for 64 cells (the C -> C emitter would take 36,
    of which 3/4 are zero columns). The accumulator, stored row-major, holds each cell's
    4 residuals side by side, so the epilogue is the scalar pass's."""
    from ..doubler.glsl import MMA_EXT
    assert d['r'] == 2 and not d.get('chroma') and d['C'] == 16
    R, TWc, NT = LAST4_ROWS, 66, LAST4_THREADS
    assert NT == 64 or NT == 64 * R
    k = len(d['W']) - 1
    cm = 'coopmat<float, gl_ScopeSubgroup, 16, 16, gl_MatrixUseAccumulator>'
    src = [f'layout(local_size_x = {NT}, local_size_y = 1) in;',
           f'shared uvec4 sA[{TWc * (R + 2) * 2}];', f'shared float sC[{R * 256}];',
           'void main() {',
           '  uint t = gl_LocalInvocationIndex;',
           f'  ivec2 org = ivec2(gl_WorkGroupID.xy) * ivec2(64, {R});',
           f'  for (uint p = t; p < {TWc * (R + 2)}u; p += {NT}u) {{',
           f'    ivec2 q = ivec2(int(p % {TWc}u), int(p / {TWc}u));',
           '    uint base = cidx(org - 1 + q);',
           f'    sA[2u * p] = {inbuf}[base * 2u]; sA[2u * p + 1u] = {inbuf}[base * 2u + 1u];',
           '  }', '  barrier();',
           '  coopmat<float16_t, gl_ScopeSubgroup, 16, 16, gl_MatrixUseA> A;',
           '  coopmat<float16_t, gl_ScopeSubgroup, 16, 16, gl_MatrixUseB> B;']
    if NT == 64:            # one subgroup: every row's accumulator at once, each B loaded once
        src += [f'  {cm} ' + ', '.join(f'C{r} = {cm}(0.0)' for r in range(R)) + ';',
                '  for (uint b = 0u; b < 18u; b++) {',
                '    uint ky = b / 6u, s = b % 6u;',
                '    coopMatLoad(B, WS, b * 32u, 2, gl_CooperativeMatrixLayoutRowMajor);']
        for r in range(R):
            src += [f'    coopMatLoad(A, sA, (({r}u + ky) * {TWc}u + s) * 2u, 8, gl_CooperativeMatrixLayoutRowMajor);',
                    f'    C{r} = coopMatMulAdd(A, B, C{r});']
        src += ['  }']
        src += [f'  coopMatStore(C{r}, sC, {r * 256}u, 16, gl_CooperativeMatrixLayoutRowMajor);' for r in range(R)]
    else:                   # each subgroup its rows (whatever the subgroup size)
        src += [f'  for (uint r = gl_SubgroupID; r < {R}u; r += gl_NumSubgroups) {{',
                f'    {cm} C = {cm}(0.0);',
                '    for (uint b = 0u; b < 18u; b++) {',
                '      uint ky = b / 6u, s = b % 6u;',
                '      coopMatLoad(B, WS, b * 32u, 2, gl_CooperativeMatrixLayoutRowMajor);',
                f'      coopMatLoad(A, sA, ((r + ky) * {TWc}u + s) * 2u, 8, gl_CooperativeMatrixLayoutRowMajor);',
                '      C = coopMatMulAdd(A, B, C);',
                '    }',
                '    coopMatStore(C, sC, r * 256u, 16, gl_CooperativeMatrixLayoutRowMajor);',
                '  }']
    src += ['  barrier();',
            f'  for (uint e = t; e < {64 * R}u; e += {NT}u) {{',
            '    ivec2 cell = org + ivec2(int(e % 64u), int(e / 64u));',
            '    if (any(greaterThanEqual(cell, CELLS))) { for (int j = 0; j < 4; j++) { '
            'ivec2 p = cell * 2 + ivec2(j & 1, j >> 1); '
            f'if (all(lessThan(p, ivec2(HOOKED_size)))) {_copy(d)} }} continue; }}']
    src += ['    ' + x for x in _epilogue(d, k, 1, lambda c: f'sC[e * 4u + {c}u]', relu=False)]
    src += ['    ' + x for x in _residual_lines(d)]
    src += ['  }', '}']
    return MMA_EXT + '\n'.join(src)


# --------------------------------------------------------------------------- fused pairs, v2
def _cond_vecs(d, layer, name):
    """GLSL: vec4 {name}G{q} / {name}U{q}, layer's conditioning scale and shift for this
    frame's SIGMA (1 and 0 without conditioning)."""
    n4 = d['C'] // 4
    if d.get('knots') is None:
        return [f'  const vec4 {name}G{q} = vec4(1.), {name}U{q} = vec4(0.);' for q in range(n4)]
    K = len(d['knots'])
    Gc, Uc = d['cg'][layer], d['cu'][layer]
    gt = ', '.join(G.vec4([1 + Gc[c][j] for c in range(4 * q, 4 * q + 4)]) for j in range(K) for q in range(n4))
    ut = ', '.join(G.vec4([Uc[c][j] for c in range(4 * q, 4 * q + 4)]) for j in range(K) for q in range(n4))
    out = [f'  const vec4 {name}CG[{K * n4}] = vec4[{K * n4}]({gt});',
           f'  const vec4 {name}CU[{K * n4}] = vec4[{K * n4}]({ut});']
    out += [f'  vec4 {name}G{q} = mix({name}CG[cj * {n4} + {q}], {name}CG[cj * {n4} + {n4 + q}], ct), '
            f'{name}U{q} = mix({name}CU[cj * {n4} + {q}], {name}CU[cj * {n4} + {n4 + q}], ct);' for q in range(n4)]
    return out


def fuse2_weights(d, k):
    """Layers k and k + 1 as fp32 for layer_pair2: per layer, per tap t, input c, output n."""
    out = []
    for layer in (k, k + 1):
        w = d['W'][layer][0]
        for t in range(9):
            ky, kx = divmod(t, 3)
            out += [float(w[n][c][ky][kx]) for c in range(16) for n in range(16)]
    return out


def layer_pair2(d, k, inbuf, outbuf):
    """Hidden layers k and k + 1 in one pass, the epilogue on the matrix cores: conditioning's
    per-output scale g(SIGMA) is folded into the weights once per workgroup (fp32 weights
    times g, rounded to fp16 once), bias and shift (b g + u, as fp16 high and low parts) are one
    more product with a constant A of ones, and ReLU runs on the accumulator elements. Layer
    k's tile (one-cell halo) goes from the accumulators straight to shared memory as fp16 (the
    rounding of the buffer it replaces) and layer k + 1 runs from it; halo cells outside the
    picture take the nearest picture cell's value, as the clamped buffer reads of separate
    passes do. Interior workgroups store layer k + 1 straight from the accumulators."""
    from ..doubler.glsl import MMA_EXT
    C, n4 = d['C'], d['C'] // 4
    assert C == 16
    BW, R, NT = FUSE_BW, FUSE_ROWS, FUSE_THREADS
    WO = 16 * BW
    WM, RM, WI, RI = WO + 2, R + 2, WO + 4, R + 4
    xs = list(range(0, WM - 15, 16))
    if xs[-1] + 16 < WM:
        xs.append(WM - 16)
    mid = [(r, x0) for r in range(RM) for x0 in xs]
    outb = [(r, 16 * j) for r in range(R) for j in range(BW)]
    assert WO * R * 2 <= WI * RI * 2
    cm = 'coopmat<float, gl_ScopeSubgroup, 16, 16, gl_MatrixUseAccumulator>'
    hm = 'coopmat<float16_t, gl_ScopeSubgroup, 16, 16, gl_MatrixUseAccumulator>'
    src = [f'layout(local_size_x = {NT}, local_size_y = 1) in;',
           f'shared uvec4 sI[{WI * RI * 2}];', f'shared uvec4 sM[{WM * RM * 2}];',
           'shared uvec4 sW[640];          // per layer: 9 tap blocks and a bias block, fp16, 32 uvec4 each',
           'shared uvec4 sOnes[32];',
           'void main() {',
           '  uint t = gl_LocalInvocationIndex;',
           f'  ivec2 org = ivec2(gl_WorkGroupID.xy) * ivec2({WO}, {R});',
           '  COND_SETUP' if d.get('knots') is not None else '']
    src += _cond_vecs(d, k, 'P') + _cond_vecs(d, k + 1, 'Q')
    src += [f'  for (uint p = t; p < {WI * RI}u; p += {NT}u) {{',
            f'    ivec2 q = ivec2(int(p % {WI}u), int(p / {WI}u));',
            '    uint base = cidx(org - 2 + q);',
            f'    sI[2u * p] = {inbuf}[base * 2u]; sI[2u * p + 1u] = {inbuf}[base * 2u + 1u];',
            '  }',
            # the weights times g(SIGMA), as fp16 pairs: entry (layer, t, c, n), n = 2 m, 2 m + 1
            f'  for (uint e = t; e < 2304u; e += {NT}u) {{',
            '    uint L = e / 1152u, r = e % 1152u, tc = r / 8u, m = r % 8u, n = m * 2u;',
            '    uint i = L * 2304u + tc * 16u + n;',
            '    vec2 w = vec2(uintBitsToFloat(WS[i >> 2u][i & 3u]), uintBitsToFloat(WS[(i + 1u) >> 2u][(i + 1u) & 3u]));',
            '    vec4 g4 = L == 0u ? (n < 4u ? PG0 : n < 8u ? PG1 : n < 12u ? PG2 : PG3) '
            ': (n < 4u ? QG0 : n < 8u ? QG1 : n < 12u ? QG2 : QG3);',
            '    vec2 g = (n & 2u) == 0u ? g4.xy : g4.zw;',
            '    uint tap = tc / 16u, c = tc % 16u;',
            '    uint word = (L * 10u + tap) * 128u + c * 8u + m;     // uint index: block 128 words, row 8',
            '    sW[word >> 2u][word & 3u] = packHalf2x16(w * g);',
            '  }']
    # the two bias blocks start as zeros (rows 2..15 stay so); rows 0 and 1 follow the barrier
    src += [f'  for (uint e = t; e < 256u; e += {NT}u) {{ uint word = ((e / 128u) * 10u + 9u) * 128u + e % 128u; '
            'sW[word >> 2u][word & 3u] = 0u; }']
    src = [x for x in src if x]
    src += ['  barrier();']
    for L, name in ((0, 'P'), (1, 'Q')):
        b = d['W'][k + L][1]
        src += [f'  if (t < 8u) {{        // layer {k + L}: bias rows 0, 1, two outputs per word',
                f'    const float B_[16] = float[16]({", ".join(G.f(x) for x in b)});',
                '    uint n0 = t * 2u, n1 = n0 + 1u;',
                f'    vec4 ga = n0 < 4u ? {name}G0 : n0 < 8u ? {name}G1 : n0 < 12u ? {name}G2 : {name}G3;',
                f'    vec4 ua = n0 < 4u ? {name}U0 : n0 < 8u ? {name}U1 : n0 < 12u ? {name}U2 : {name}U3;',
                '    vec2 v = vec2(B_[n0] * ga[n0 & 3u] + ua[n0 & 3u], B_[n1] * ga[n1 & 3u] + ua[n1 & 3u]);',
                '    vec2 hi = vec2(float16_t(v.x), float16_t(v.y)), lo = v - hi;',
                f'    uint w0 = ({L * 10 + 9}u) * 128u + t;',
                '    sW[w0 >> 2u][w0 & 3u] = packHalf2x16(hi);',
                '    sW[(w0 + 8u) >> 2u][(w0 + 8u) & 3u] = packHalf2x16(lo);',
                '  }']
    src += ['  if (t < 32u) sOnes[t] = uvec4(t % 2u == 0u ? packHalf2x16(vec2(1.)) : 0u, 0u, 0u, 0u);',
            '  barrier();']

    def gemm(tile, tile_w, blocks, L, store):
        out = ['  {', '    coopmat<float16_t, gl_ScopeSubgroup, 16, 16, gl_MatrixUseB> ' +
               ', '.join(f'B{q}' for q in range(10)) + ';',
               '    coopmat<float16_t, gl_ScopeSubgroup, 16, 16, gl_MatrixUseA> A, A1;',
               '    coopMatLoad(A1, sOnes, 0u, 2, gl_CooperativeMatrixLayoutRowMajor);']
        out += [f'    coopMatLoad(B{q}, sW, {(L * 10 + q) * 32}u, 2, gl_CooperativeMatrixLayoutRowMajor);'
                for q in range(10)]
        out += [f'    const uvec2 BL[{len(blocks)}] = uvec2[{len(blocks)}](' +
                ', '.join(f'uvec2({x0}u, {r}u)' for r, x0 in blocks) + ');',
                f'    for (uint b = gl_SubgroupID; b < {len(blocks)}u; b += gl_NumSubgroups) {{',
                '      uint x0 = BL[b].x, r = BL[b].y;',
                f'      {cm} C = coopMatMulAdd(A1, B9, {cm}(0.0));']
        for tp in range(9):
            ky, kx = divmod(tp, 3)
            out += [f'      coopMatLoad(A, {tile}, ((r + {ky}u) * {tile_w}u + x0 + {kx}u) * 2u, 2, '
                    'gl_CooperativeMatrixLayoutRowMajor);',
                    f'      C = coopMatMulAdd(A, B{tp}, C);']
        out += ['      for (int i = 0; i < C.length(); i++) C[i] = max(C[i], 0.);',
                f'      {hm} H = {hm}(C);'] + store + ['    }', '  }']
        return out
    src += gemm('sI', WI, mid, 0, [f'      coopMatStore(H, sM, (r * {WM}u + x0) * 2u, 2, gl_CooperativeMatrixLayoutRowMajor);'])
    src += ['  barrier();',
            f'  bool edge = any(lessThan(org, ivec2(1))) || any(greaterThan(org + ivec2({WO + 1}, {R + 1}), CELLS));',
            '  if (edge) {          // halo cells outside the picture: the nearest picture cell (clamped reads)',
            f'    for (uint p = t; p < {WM * RM}u; p += {NT}u) {{',
            f'      ivec2 q = ivec2(int(p % {WM}u), int(p / {WM}u)), gc = org - 1 + q;',
            '      ivec2 s = clamp(gc, ivec2(0), CELLS - 1) - (org - 1);',
            f'      uint sp = uint(s.y * {WM} + s.x);',
            '      if (sp != p) { sM[2u * p] = sM[2u * sp]; sM[2u * p + 1u] = sM[2u * sp + 1u]; }',
            '    }', '  }', '  barrier();']
    src += gemm('sM', WM, outb, 1, [
        f'      if (edge) coopMatStore(H, sI, (r * {WO}u + x0) * 2u, 2, gl_CooperativeMatrixLayoutRowMajor);',
        f'      else coopMatStore(H, {outbuf}, cidx(org + ivec2(int(x0), int(r))) * 2u, 2, gl_CooperativeMatrixLayoutRowMajor);'])
    src += ['  if (edge) {', '    barrier();',
            f'    for (uint e = t; e < {WO * R}u; e += {NT}u) {{',
            f'      ivec2 cell = org + ivec2(int(e % {WO}u), int(e / {WO}u));',
            '      if (all(lessThan(cell, CELLS))) { uint o = cidx(cell) * 2u; '
            f'{outbuf}[o] = sI[2u * e]; {outbuf}[o + 1u] = sI[2u * e + 1u]; }}',
            '    }', '  }', '}']
    return MMA_EXT + '\n'.join(src)


def plan(d, w, h, dynamic=False):
    """luxacris.rca.glsl.plan's passes with the 3x3 C -> C layers (and the last layer) on the
    matrix cores. Matrix-core passes carry 'sbuf' (fp16 weights for a storage buffer WS),
    'threads' and, the last one, 'block' (output pixels per workgroup)."""
    r, C = d['r'], d['C']
    nx, ny = -(-w // r), -(-h // r)
    head = (G.HEAD_DYNAMIC.format(r=r) if dynamic else G.HEAD.format(nx=nx, ny=ny, r=r)) + G._cond_head(d)
    groups = (-(-nx // G.TW), -(-ny // G.TW))
    L = len(d['W'])
    passes = [{'name': 'L0', 'src': head + (G.layer0_c(d) if d.get('chroma') else G.layer0(d)), 'groups': groups}]
    ib = 'FA'                                # L0 writes FA; every pass reads one buffer and writes the other
    with _emitter() as dg:
        (cx, cy), threads = _geometry(dg)
        mgroups = (-(-nx // cx), -(-ny // cy))
        chroma = bool(d.get('chroma'))
        if FIRST in ('s2d', 's2d-y', 's2d-c') and FIRST != ('s2d-c' if not chroma else 's2d-y'):
            src0, sbuf0 = layer0c_s2d(d) if chroma else layer0_s2d(d)
            rows = L0C_ROWS if chroma else L0Y
            passes[0] = {'name': 'L0', 'src': head + src0, 'groups': (-(-nx // L0X), -(-ny // rows)),
                         'threads': (16 * rows, 1), 'sbuf': sbuf0}
        elif FIRST is True:
            src0, sbuf0 = layer0(d)
            passes[0] = {'name': 'L0', 'src': head + src0, 'groups': (-(-nx // L0X), -(-ny // L0Y)),
                         'threads': (64, 1), 'sbuf': sbuf0}
        mlast = LAST is True or (LAST == 'chroma' and bool(d.get('chroma')))   # last layer on the matrix cores
        k = 1
        while k < L:
            ob = 'FB' if ib == 'FA' else 'FA'
            last = k == L - 1
            pair_last = k + 1 == L - 1
            if FUSE == 'mid2' and k + 1 < L and not pair_last:
                passes.append({'name': f'L{k}L{k + 1}', 'src': head + layer_pair2(d, k, ib, ob),
                               'groups': (-(-nx // (16 * FUSE_BW)), -(-ny // FUSE_ROWS)), 'threads': (FUSE_THREADS, 1),
                               'sbuf': fuse2_weights(d, k), 'sfmt': 'f'})
                ib, k = ob, k + 2
                continue
            if FUSE in ('mid', 'all') and k + 1 < L and (not pair_last or (FUSE == 'all' and mlast)):
                wo = 16 * FUSE_BW
                p = {'name': f'L{k}L{k + 1}', 'src': head + layer_pair(d, k, ib, ob, pair_last),
                     'groups': (-(-nx // wo), -(-ny // FUSE_ROWS)), 'threads': (FUSE_THREADS, 1),
                     'sbuf': dg.mma_weights(_net(d), k, 0, C) + dg.mma_weights(_net(d), k + 1, 0, len(d['W'][k + 1][1]))}
                if pair_last:
                    p['block'] = (wo * r, FUSE_ROWS * r)
                passes.append(p)
                ib, k = ob, k + 2
                continue
            if last and LAST4 and not d.get('chroma') and not FUSE:
                passes.append({'name': f'L{k}', 'src': head + layer_last4(d, ib),
                               'groups': (-(-nx // 64), -(-ny // LAST4_ROWS)), 'threads': (LAST4_THREADS, 1),
                               'sbuf': last4_weights(d), 'block': (64 * r, LAST4_ROWS * r)})
            elif last and not mlast:
                passes.append({'name': f'L{k}', 'src': head + G.layer_mid(d, k, ib, ob, True), 'groups': groups})
            else:
                src = layer_last(dg, d, k, ib) if last else layer_mid(dg, d, k, ib, ob)
                p = {'name': f'L{k}', 'src': head + src, 'groups': mgroups, 'threads': (threads, 1),
                     'sbuf': dg.mma_weights(_net(d), k, 0, len(d['W'][k][1]))}
                if last:
                    p['block'] = (cx * r, cy * r)
                passes.append(p)
            ib, k = ob, k + 1
        if LAYOUT == 'planar':
            for p in passes:
                p['src'] = dg.planar(p['src'])
    return passes, nx * ny * C // 8, (nx, ny)
