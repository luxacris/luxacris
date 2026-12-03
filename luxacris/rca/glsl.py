# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 The Lux Acris authors
"""GLSL compute kernels of the restoration nets, one pass per layer (pure Python).

Networks work on cells (r x r pixels, aligned to the codec transform grid). Feature
maps live in storage buffers as packed fp16 (C/8 uvec4 per cell). Passes:
  L0    pixels -> C features: zero-DC 3x3 conv over the cell neighbourhood, plus the
        cell mean (level) and a per-grid-phase bias, then strength conditioning, ReLU.
        Chroma L0 also sees the luma plane (the 4x4 luma block of each chroma cell).
  Lk    C -> C 3x3 conv (the cell tile is staged in shared memory), conditioning, ReLU
  Llast C -> residuals; the workgroup's residual block is staged in shared memory and
        its pixels are then read-modified-written in coalesced order.
Borders replicate at the cell level (clamped cell coordinates). Weights are literals
in straight-line code. Strength conditioning: every pre-activation a becomes
a * G(sigma) + U(sigma), linear between per-knot constant tables (uniform index).

Kernel bodies use macros so the same text runs in an offscreen GL harness and as an
mpv hook: LOADPIX / STOREPIX (luma), LOADC / STOREC / LOADY (chroma), IMG, IMGY,
FA / FB (uvec4 storage arrays) and SIGMA.

Weights `d` (JSON-compatible, nested lists):
  W: [[weight[out][in][ky][kx], bias[out]], ...]   r, C, grid: ints
  phase: [C][g][g] or None    level: [C] (luma) / [C][2 or 3] (chroma) or None
  chroma: bool, guide: 0/1/2, gw: [C][16] (guide 2)
  knots: [K], cg / cu: per layer [channels][K]  (conditioned nets)
"""
import struct

TW = 8   # cells per workgroup side
SCALE = 32.0    # input codes -> network units (first layer)
OSCALE = 4.0    # network output units -> codes (last layer)


def f(v):
    """GLSL float literal of v rounded to float32 (shortest round-trip repr)."""
    s = repr(struct.unpack('f', struct.pack('f', float(v)))[0])
    return s if ('e' in s or '.' in s or 'n' in s) else s + '.0'


def vec4(a):
    return 'vec4(' + ', '.join(f(x) for x in a) + ')'


def mat4(cols):
    """cols: 4x4, cols[i] = column i (the 4 outputs for input i)."""
    return 'mat4(' + ', '.join(f(cols[i][o]) for i in range(4) for o in range(4)) + ')'


def _cond_head(d):
    """Per pass: knot segment index cj and fraction ct for the frame's SIGMA."""
    if d.get('knots') is None:
        return ''
    k = d['knots']
    cj = ' + '.join(f'int(s_ >= {f(x)})' for x in k[1:-1])
    kk = f'float[{len(k)}](' + ', '.join(f(x) for x in k) + ')'
    return (f'#define COND_SETUP float s_ = clamp(float(SIGMA), {f(k[0])}, {f(k[-1])}); int cj = {cj}; '
            f'const float KN[{len(k)}] = {kk}; float ct = (s_ - KN[cj]) / (KN[cj + 1] - KN[cj]);\n')


def _cond(d, layer, n4, acc='a'):
    if d.get('knots') is None:
        return []
    K = len(d['knots'])
    G, U = d['cg'][layer], d['cu'][layer]          # [channels][K]
    out = ['  COND_SETUP']
    gt = ', '.join(vec4([1 + G[c][j] for c in range(4 * q, 4 * q + 4)]) for j in range(K) for q in range(n4))
    ut = ', '.join(vec4([U[c][j] for c in range(4 * q, 4 * q + 4)]) for j in range(K) for q in range(n4))
    out.append(f'  const vec4 CG[{K * n4}] = vec4[{K * n4}]({gt});')
    out.append(f'  const vec4 CU[{K * n4}] = vec4[{K * n4}]({ut});')
    for q in range(n4):
        out.append(f'  {acc}{q} = {acc}{q} * mix(CG[cj * {n4} + {q}], CG[cj * {n4} + {n4 + q}], ct) '
                   f'+ mix(CU[cj * {n4} + {q}], CU[cj * {n4} + {n4 + q}], ct);')
    return out


HEAD = '''
#define CELLS ivec2({nx}, {ny})
#define R {r}
uint cidx(ivec2 c) {{ c = clamp(c, ivec2(0), CELLS - 1); return uint(c.y * CELLS.x + c.x); }}
'''
HEAD_DYNAMIC = HEAD.replace('ivec2({nx}, {ny})', '((IMG + (R - 1)) / R)')


def _pack_store(buf, idx, accs, C):
    lines = []
    for q in range(C // 8):
        a, b = accs[2 * q], accs[2 * q + 1]
        lines.append(f'{buf}[{idx} * {C // 8}u + {q}u] = uvec4(packHalf2x16({a}.xy), packHalf2x16({a}.zw), '
                     f'packHalf2x16({b}.xy), packHalf2x16({b}.zw));')
    return lines


def _unpack(buf, idx, C, dst):
    lines = []
    for q in range(C // 8):
        lines.append(f'{{ uvec4 u = {buf}[{idx} * {C // 8}u + {q}u]; '
                     f'{dst}[{2 * q}] = vec4(unpackHalf2x16(u.x), unpackHalf2x16(u.y)); '
                     f'{dst}[{2 * q + 1}] = vec4(unpackHalf2x16(u.z), unpackHalf2x16(u.w)); }}')
    return lines


def _bias(d, b, n4):
    g = d['grid'] // d['r']
    ph = d.get('phase')
    out = [f'  int phs = (cell.y % {g}) * {g} + (cell.x % {g});']
    for q in range(n4):
        ch = range(4 * q, 4 * q + 4)
        if ph is None:
            out.append(f'  vec4 a{q} = {vec4([b[c] for c in ch])};')
        else:
            opts = [vec4([b[c] + ph[c][py][px] for c in ch]) for py in range(g) for px in range(g)]
            expr = opts[-1]
            for k in range(len(opts) - 2, -1, -1):
                expr = f'(phs == {k} ? {opts[k]} : {expr})'
            out.append(f'  vec4 a{q} = {expr};')
    return out


def _tail0(d, n4, C, level_lines):
    src = list(level_lines)
    src += _cond(d, 0, n4)
    for q in range(n4):
        src.append(f'  a{q} = max(a{q}, vec4(0.));')
    src += ['  ' + s for s in _pack_store('FA', 'cidx(cell)', [f'a{q}' for q in range(n4)], C)]
    src.append('}')
    return '\n'.join(src)


def layer0(d):
    r, C = d['r'], d['C']
    w, b = d['W'][0]
    n4 = C // 4
    P = (TW + 2) * r
    vec = r == 4
    src = [f'layout(local_size_x = {TW}, local_size_y = {TW}) in;',
           (f'shared vec4 px[{P}][{TW + 2}];' if vec else f'shared float px[{P}][{P + 1}];'),
           'void main() {',
           '  ivec2 lc = ivec2(gl_LocalInvocationID.xy);',
           f'  ivec2 cell = ivec2(gl_WorkGroupID.xy) * {TW} + lc;',
           f'  ivec2 c0 = ivec2(gl_WorkGroupID.xy) * {TW} - 1;']
    if vec:
        src += [f'  for (int k = int(gl_LocalInvocationIndex); k < {P * (TW + 2)}; k += {TW * TW}) {{',
                f'    ivec2 q = ivec2(k % {TW + 2}, k / {TW + 2});',
                '    ivec2 cc = clamp(c0 + ivec2(q.x, q.y / R), ivec2(0), CELLS - 1);',
                '    int py = min(cc.y * R + q.y % R, IMG.y - 1), px0 = cc.x * R;',
                '    px[q.y][q.x] = vec4(LOADPIX(ivec2(min(px0, IMG.x - 1), py)), LOADPIX(ivec2(min(px0 + 1, IMG.x - 1), py)),',
                '                        LOADPIX(ivec2(min(px0 + 2, IMG.x - 1), py)), LOADPIX(ivec2(min(px0 + 3, IMG.x - 1), py)));',
                '  }']
    else:
        src += [f'  for (int k = int(gl_LocalInvocationIndex); k < {P * P}; k += {TW * TW}) {{',
                f'    ivec2 q = ivec2(k % {P}, k / {P});',
                '    ivec2 cc = clamp(c0 + q / R, ivec2(0), CELLS - 1);',
                '    px[q.y][q.x] = LOADPIX(min(cc * R + q % R, IMG - 1));',
                '  }']
    src += ['  barrier();', '  if (any(greaterThanEqual(cell, CELLS))) return;']
    src += _bias(d, b, n4)
    src.append('  float m = 0.;')
    if vec:
        for j in range(3 * r):
            ky, dy = j // r, j % r
            for kx in range(3):
                src.append(f'  {{ vec4 v = px[lc.y * 4 + {j}][lc.x + {kx}];')
                for q in range(n4):
                    cols = [[w[4 * q + o][dy * r + dx][ky][kx] / SCALE for o in range(4)] for dx in range(4)]
                    src.append(f'    a{q} += {mat4(cols)} * v;')
                if ky == 1 and kx == 1:
                    src.append('    m += v.x + v.y + v.z + v.w;')
                src.append('  }')
    else:
        src.append('  ivec2 o = lc * R;')
        for j in range(3 * r):
            for i in range(3 * r):
                ky, dy, kx, dx = j // r, j % r, i // r, i % r
                col = [w[c][dy * r + dx][ky][kx] / SCALE for c in range(C)]
                src.append(f'  {{ float v = px[o.y + {j}][o.x + {i}];' +
                           ''.join(f' a{q} += v * {vec4(col[4 * q:4 * q + 4])};' for q in range(n4)) +
                           (' m += v;' if (ky == 1 and kx == 1) else '') + ' }')
    lvl = []
    if d.get('level') is not None:
        lv = [x / 128.0 for x in d['level']]
        lvl.append(f'  m = m * {f(1.0 / (r * r))} - 128.;')
        for q in range(n4):
            lvl.append(f'  a{q} += m * {vec4(lv[4 * q:4 * q + 4])};')
    return '\n'.join(src) + '\n' + _tail0(d, n4, C, lvl)


def layer0_c(d):
    """Chroma L0: cells of 2x2 chroma pixels (Cb, Cr) plus the co-sited 4x4 luma pixels
    (guide 1: in the 3x3 conv; guide 2: centre cell only). IMG = chroma plane size,
    IMGY = luma plane size."""
    C = d['C']
    w, b = d['W'][0]
    n4 = C // 4
    T = TW + 2
    g = int(d.get('guide', 1))
    src = [f'layout(local_size_x = {TW}, local_size_y = {TW}) in;',
           f'shared vec4 cpx[{2 * T}][{T}];']
    if g == 1:
        src.append(f'shared vec4 lpx[{4 * T}][{T}];')
    src += ['void main() {',
            '  ivec2 lc = ivec2(gl_LocalInvocationID.xy);',
            f'  ivec2 cell = ivec2(gl_WorkGroupID.xy) * {TW} + lc;',
            f'  ivec2 c0 = ivec2(gl_WorkGroupID.xy) * {TW} - 1;',
            f'  for (int k = int(gl_LocalInvocationIndex); k < {2 * T * T}; k += {TW * TW}) {{',
            f'    ivec2 q = ivec2(k % {T}, k / {T});',
            '    ivec2 cc = clamp(c0 + ivec2(q.x, q.y >> 1), ivec2(0), CELLS - 1);',
            '    int py = min(cc.y * 2 + (q.y & 1), IMG.y - 1);',
            '    vec2 u0 = LOADC(ivec2(min(cc.x * 2, IMG.x - 1), py)), u1 = LOADC(ivec2(min(cc.x * 2 + 1, IMG.x - 1), py));',
            '    cpx[q.y][q.x] = vec4(u0.x, u1.x, u0.y, u1.y);',
            '  }']
    if g == 1:
        src += [f'  for (int k = int(gl_LocalInvocationIndex); k < {4 * T * T}; k += {TW * TW}) {{',
                f'    ivec2 q = ivec2(k % {T}, k / {T});',
                '    ivec2 cc = clamp(c0 + ivec2(q.x, q.y >> 2), ivec2(0), CELLS - 1);',
                '    int py = min(cc.y * 4 + (q.y & 3), IMGY.y - 1), px0 = cc.x * 4;',
                '    lpx[q.y][q.x] = vec4(LOADY(ivec2(min(px0, IMGY.x - 1), py)), LOADY(ivec2(min(px0 + 1, IMGY.x - 1), py)),',
                '                         LOADY(ivec2(min(px0 + 2, IMGY.x - 1), py)), LOADY(ivec2(min(px0 + 3, IMGY.x - 1), py)));',
                '  }']
    src += ['  barrier();', '  if (any(greaterThanEqual(cell, CELLS))) return;']
    src += _bias(d, b, n4)
    src.append('  vec3 m = vec3(0.);')
    for ky in range(3):
        for kx in range(3):
            for dy in range(2):
                chans = [dy * 2, dy * 2 + 1, 4 + dy * 2, 4 + dy * 2 + 1]
                src.append(f'  {{ vec4 v = cpx[lc.y * 2 + {ky * 2 + dy}][lc.x + {kx}];')
                for q in range(n4):
                    cols = [[w[4 * q + o][ch][ky][kx] / SCALE for o in range(4)] for ch in chans]
                    src.append(f'    a{q} += {mat4(cols)} * v;')
                if ky == 1 and kx == 1:
                    src.append('    m.xy += v.xz + v.yw;')
                src.append('  }')
            if g == 1:
                for dy in range(4):
                    chans = [8 + dy * 4 + dx for dx in range(4)]
                    src.append(f'  {{ vec4 v = lpx[lc.y * 4 + {ky * 4 + dy}][lc.x + {kx}];')
                    for q in range(n4):
                        cols = [[w[4 * q + o][ch][ky][kx] / SCALE for o in range(4)] for ch in chans]
                        src.append(f'    a{q} += {mat4(cols)} * v;')
                    if ky == 1 and kx == 1:
                        src.append('    m.z += v.x + v.y + v.z + v.w;')
                    src.append('  }')
    if g == 2:   # centre cell luma only: the thread's own 4x4 luma block, straight from the texture
        gw = d['gw']
        for dy in range(4):
            src.append(f'  {{ int py = min(cell.y * 4 + {dy}, IMGY.y - 1), px0 = cell.x * 4;')
            src.append('    vec4 v = vec4(LOADY(ivec2(min(px0, IMGY.x - 1), py)), LOADY(ivec2(min(px0 + 1, IMGY.x - 1), py)), '
                       'LOADY(ivec2(min(px0 + 2, IMGY.x - 1), py)), LOADY(ivec2(min(px0 + 3, IMGY.x - 1), py)));')
            for q in range(n4):
                cols = [[gw[4 * q + o][dy * 4 + dx] / SCALE for o in range(4)] for dx in range(4)]
                src.append(f'    a{q} += {mat4(cols)} * v;')
            src.append('    m.z += v.x + v.y + v.z + v.w;')
            src.append('  }')
    lvl = []
    if d.get('level') is not None:
        lv = [[x / 128.0 for x in row] for row in d['level']]      # [C][2 or 3]
        lvl.append('  m = m * vec3(0.25, 0.25, 0.0625) - 128.;')
        for q in range(n4):
            for j in range(len(lv[0])):
                lvl.append(f'  a{q} += m.{"xyz"[j]} * {vec4([lv[c][j] for c in range(4 * q, 4 * q + 4)])};')
    return '\n'.join(src) + '\n' + _tail0(d, n4, C, lvl)


def _conv_body(w, n4in, n4):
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


def layer_mid(d, k, inbuf, outbuf, last=False):
    r, C = d['r'], d['C']
    w, b = d['W'][k]
    n4in = C // 4
    n4 = len(w) // 4
    T = TW + 2
    B = TW * r
    src = [f'layout(local_size_x = {TW}, local_size_y = {TW}) in;']
    if last and d.get('chroma'):
        src.append(f'shared vec4 sres[{2 * TW}][{TW}];')
    src.append(f'shared vec4 sf[{n4in}][{T}][{T + 1}];')
    if last and not d.get('chroma'):
        src.append(f'shared vec4 sres[{B}][{TW * r // 4}];' if r == 4 else f'shared vec2 sres[{B}][{TW}];')
    src += ['void main() {',
            '  ivec2 lc = ivec2(gl_LocalInvocationID.xy);',
            f'  ivec2 cell = ivec2(gl_WorkGroupID.xy) * {TW} + lc;',
            f'  ivec2 c0 = ivec2(gl_WorkGroupID.xy) * {TW} - 1;',
            f'  for (int k = int(gl_LocalInvocationIndex); k < {T * T}; k += {TW * TW}) {{',
            f'    ivec2 q = ivec2(k % {T}, k / {T});',
            f'    vec4 t[{n4in}];']
    src += ['    ' + s for s in _unpack(inbuf, 'cidx(c0 + q)', C, 't')]
    src += [f'    sf[{g}][q.y][q.x] = t[{g}];' for g in range(n4in)]
    src += ['  }', '  barrier();']
    if not last:
        src.append('  if (any(greaterThanEqual(cell, CELLS))) return;')
    for q in range(n4):
        src.append(f'  vec4 a{q} = {vec4(b[4 * q:4 * q + 4])};')
    src += _conv_body(w, n4in, n4)
    src += _cond(d, k, n4)
    if not last:
        for q in range(n4):
            src.append(f'  a{q} = max(a{q}, vec4(0.));')
        src += ['  ' + s for s in _pack_store(outbuf, 'cidx(cell)', [f'a{q}' for q in range(n4)], C)]
        src.append('}')
        return '\n'.join(src)
    # Invalid edge cells still reach the barrier; their residuals are never stored.
    if d.get('chroma'):
        B = 2 * TW   # a0 = Cb (dy, dx) 2x2, a1 = Cr: rows of vec4(cb dx0, cb dx1, cr dx0, cr dx1)
        src += ['  sres[lc.y * 2][lc.x] = vec4(a0.xy, a1.xy);', '  sres[lc.y * 2 + 1][lc.x] = vec4(a0.zw, a1.zw);',
                '  barrier();',
                f'  ivec2 base = ivec2(gl_WorkGroupID.xy) * {B};',
                f'  for (int k = int(gl_LocalInvocationIndex); k < {B * B}; k += {TW * TW}) {{',
                f'    ivec2 q = ivec2(k % {B}, k / {B});',
                '    ivec2 p = base + q;',
                '    if (all(lessThan(p, IMG))) {',
                '      vec4 rr = sres[q.y][q.x >> 1];',
                '      vec2 rv = (q.x & 1) == 0 ? rr.xz : rr.yw;',
                f'      STOREC(p, LOADC(p) + {f(OSCALE)} * rv);',
                # a decoder's padding below/right of the picture: unchanged (luxacris.hook_gate)
                '    } else if (all(lessThan(p, ivec2(HOOKED_size)))) {', '      STOREC(p, LOADC(p));',
                '    }', '  }', '}']
        return '\n'.join(src)
    if r == 4:    # residual channel c = dy*r + dx
        for dy in range(4):
            src.append(f'  sres[lc.y * 4 + {dy}][lc.x] = a{dy};')
    else:
        src.append('  sres[lc.y * 2][lc.x] = a0.xy; sres[lc.y * 2 + 1][lc.x] = a0.zw;')
    src += ['  barrier();',
            f'  ivec2 base = ivec2(gl_WorkGroupID.xy) * {B};',
            f'  for (int k = int(gl_LocalInvocationIndex); k < {B * B}; k += {TW * TW}) {{',
            f'    ivec2 q = ivec2(k % {B}, k / {B});',
            '    ivec2 p = base + q;',
            '    if (all(lessThan(p, IMG))) {',
            ('      float rv = sres[q.y][q.x >> 2][q.x & 3];' if r == 4 else
             '      float rv = sres[q.y][q.x >> 1][q.x & 1];'),
            f'      STOREPIX(p, LOADPIX(p) + {f(OSCALE)} * rv);',
            '    } else if (all(lessThan(p, ivec2(HOOKED_size)))) {', '      STOREPIX(p, LOADPIX(p));',
            '    }', '  }', '}']
    return '\n'.join(src)


def plan(d, w, h, dynamic=False):
    """-> list of passes {name, src, groups}, feature buffer size (uvec4 count), cell grid.
    dynamic: the text reads the plane size at run time (IMG from the hook), so one
    shader text (and one compiled shader in mpv's cache) serves every frame size."""
    r, C = d['r'], d['C']
    nx, ny = -(-w // r), -(-h // r)
    head = (HEAD_DYNAMIC.format(r=r) if dynamic else HEAD.format(nx=nx, ny=ny, r=r)) + _cond_head(d)
    groups = (-(-nx // TW), -(-ny // TW))
    L = len(d['W'])
    passes = [{'name': 'L0', 'src': head + (layer0_c(d) if d.get('chroma') else layer0(d)), 'groups': groups}]
    bufs = ['FA', 'FB']
    for k in range(1, L):
        passes.append({'name': f'L{k}', 'src': head + layer_mid(d, k, bufs[(k - 1) % 2], bufs[k % 2], k == L - 1),
                       'groups': groups})
    return passes, nx * ny * C // 8, (nx, ny)
