# SPDX-License-Identifier: GPL-3.0-only
# Copyright 2026 The Lux Acris authors
from . import glsl as K

TOP, STOP, LO = 8, 3, 4
DEFAULTS = {'p0': (0.12, 0.25), 'p1': (0.6, 0.9), 'p2': (1.25, 1.5, 3.0), 'p3': 1.5, 'p4': (0.3, 0.6)}


def _f(x):
    return f'{float(x):.9g}'


def geometry(w, h):
    s = 1 << TOP
    wp, hp = -(-w // s) * s, -(-h // s) * s
    grid = {l: (wp >> l, hp >> l) for l in range(STOP, TOP + 1)}
    off, n = {}, 0
    for l in range(STOP, TOP + 1):
        off[l] = n
        n += grid[l][0] * grid[l][1]
    return {'w': w, 'h': h, 'wp': wp, 'hp': hp, 'grid': grid, 'off': off, 'n0': n}


class _S:
    def __init__(s, e, m=False):
        s.e, s.m = e, m

    def __format__(s, f):
        return f'(-{s.e})' if s.m else s.e

    def __neg__(s):
        return _S(s.e, not s.m)

    def __mul__(s, o):
        return _S(f'({s} * {o})')

    __rmul__ = __mul__

    def __add__(s, o):
        return _S(f'({s} + {o})')

    __radd__ = __add__

    def __floordiv__(s, k):
        if s.m:
            return _S(f'(({s.e} + {k - 1}) / {k})', True)
        return _S(f'({s.e} / {k})')


def _k9():
    r = range(STOP, TOP + 1)
    return {'wp': _S('WP'), 'hp': _S('HP'), 'grid': {l: (_S(f'GW{l}'), _S(f'GH{l}')) for l in r},
            'off': {l: _S(f'OF{l}') for l in r}, 'n0': _S('NC')}


def _k10(iw, ih):
    s = 1 << TOP
    out = [f'#define IW {iw}\n#define IH {ih}\n'
           f'#define WP ((IW + {s - 1}) / {s} * {s})\n#define HP ((IH + {s - 1}) / {s} * {s})\n']
    for l in range(STOP, TOP + 1):
        o = '0' if l == STOP else f'(OF{l - 1} + GW{l - 1} * GH{l - 1})'
        out.append(f'#define GW{l} (WP >> {l})\n#define GH{l} (HP >> {l})\n#define OF{l} {o}\n')
    out.append(f'#define NC (OF{TOP} + GW{TOP} * GH{TOP})\n')
    return ''.join(out)


def _k7(p, scale, w, h, img=None):
    return ''.join([
        f'#define Q25 vec2({_f(p["p0"][0])}, {_f(p["p0"][1])})\n',
        f'#define Q26 vec2({_f(p["p1"][0])}, {_f(p["p1"][1])})\n',
        f'#define Q27 vec2({_f(p["p4"][0])}, {_f(p["p4"][1])})\n',
        f'#define Q28 {_f(p["p2"][0])}\n',
        f'#define Q29 vec2({_f(p["p2"][1])}, {_f(p["p2"][2])})\n',
        f'#define Q24 {_f(p["p3"])}\n',
        f'#define SCALE {_f(scale)}\n',
        f'#define IMG {img or f"ivec2({w}, {h})"}\n'])


def _k8(gx, u):
    c = ('#define COMP_ (int(gl_WorkGroupID.x) / Q30)\n'
         '#define Q31 ivec2(int(gl_WorkGroupID.x) % Q30, int(gl_WorkGroupID.y))\n',
         '#define COMP_ 0\n'
         '#define Q31 ivec2(gl_WorkGroupID.xy)\n',
         '#define COMP_ int(int(gl_WorkGroupID.x) >= Q30)\n'
         '#define Q31 ivec2(int(gl_WorkGroupID.x) - COMP_ * Q30, int(gl_WorkGroupID.y))\n')[u]
    return (f'#define Q30 {gx}\n' + c +
            '#define Q32 ivec2(gl_LocalInvocationID.xy)\n'
            '#define Q33 int(gl_LocalInvocationIndex)\n')


def _k6(g):
    out = [f'#define Q34 {g["n0"]}\n']
    for l in range(STOP, TOP + 1):
        gw = g['grid'][l][0]
        o = g['off'][l]
        out.append(
            f'int L{l}_Q35(ivec2 p) {{ return {o} + COMP_ * Q34 + p.y * {gw} + p.x; }}\n'
            f'Q0 Q36_{l}(ivec2 p) {{ int i = L{l}_Q35(p) * 3; vec4 a = Q59[i], b = Q59[i + 1], c = Q59[i + 2]; '
            f'return Q0(a.x, a.y, a.z, a.w, b.x, b.y, b.z, b.w, c.x, c.y); }}\n'
            f'void Q37_{l}(ivec2 p, Q0 c) {{ int i = L{l}_Q35(p) * 3; Q59[i] = vec4(c.n, c.Q70, c.Q71, c.Q67); '
            f'Q59[i + 1] = vec4(c.Q68, c.Q69, c.m, c.gx); Q59[i + 2] = vec4(c.gy, c.V, 0., 0.); }}\n')
    return ''.join(out)


def _k12(c):
    def g(q):
        return f'textureGather(HOOKED_raw, {q}, {c})'

    L = []
    a = L.append
    a('    if (all(greaterThanEqual(b, ivec2(0))) && all(lessThan(b + 5, IMG))) {\n')
    a('        vec2 z0 = 1. / vec2(textureSize(HOOKED_raw, 0));\n')
    for j in range(0, 6, 2):
        for i in range(0, 6, 2):
            q = f'z0 * vec2(b + ivec2({i + 1}, {j + 1}))'
            a(f'        vec4 z{j}{i} = ({g(q)} * HOOKED_mul * SCALE);\n')
            a(f'        v{j}{i} = z{j}{i}.w; v{j}{i + 1} = z{j}{i}.z;\n')
            a(f'        v{j + 1}{i} = z{j}{i}.x; v{j + 1}{i + 1} = z{j}{i}.y;\n')
    a('    } else {\n')
    a('        ivec2 e = IMG - 1;\n')
    a(f'        ivec2 m = (IMG + {(1 << TOP) - 1}) / {1 << TOP} * {1 << TOP} - 1;\n')
    for i in range(6):
        a(f'        ivec2 u{i} = clamp(b + {i}, ivec2(0), m);\n')
        a(f'        ivec2 r{i} = max(min(u{i}, 2 * e - u{i}), ivec2(0));\n')
    a('        vec2 zr = 1. / vec2(textureSize(HOOKED_raw, 0));\n')
    for j in range(0, 6, 2):
        for i in range(0, 6, 2):
            q = f'zr * vec2(ivec2(min(r{i}.x,r{i+1}.x),min(r{j}.y,r{j+1}.y)) + 1)'
            z = f'zz{j}{i}'
            a(f'        vec4 {z} = ({g(q)});\n')
            a(f'        {z} = r{i}.x > r{i+1}.x ? {z}.yxwz : (r{i}.x == r{i+1}.x ? {z}.xxww : {z});\n')
            a(f'        {z} = r{j}.y > r{j+1}.y ? {z}.wzyx : (r{j}.y == r{j+1}.y ? {z}.wzzw : {z});\n')
    for j in range(6):
        for l in (1, 0):
            a(f'        if (u{j}.y > e.y) {{\n' if l else '        } else {\n')
            for i in range(6):
                b = 'wzxy'[(j % 2) * 2 + i % 2]
                z = f'(zz{j - j % 2}{i - i % 2}.{b} * HOOKED_mul * SCALE)'
                if l:
                    z = f'2. * LOADPIX(ivec2(r{i}.x,e.y)) - {z}'
                a(f'            v{j}{i} = {z};\n')
        a('        }\n')
    a('        if (b.x + 5 > e.x) {\n')
    for j in range(6):
        a(f'            float d{j} = 2. * Q62(e.x, u{j}.y, e.y, r{j}.y);\n')
    for i in range(6):
        a(f'            if (u{i}.x > e.x) {{\n')
        for j in range(6):
            a(f'                v{j}{i} = d{j} - v{j}{i};\n')
        a('            }\n')
    a('        }\n    }\n')
    return ''.join(L)


def _k1(nc):
    L = []
    a = L.append
    a('layout(local_size_x = 8, local_size_y = 8) in;\n')
    a('shared vec4 sA[8][8]; shared vec4 sB[8][8]; shared vec2 sC[8][8];\n')
    a('void Q7(ivec2 t, Q0 c) { sA[t.y][t.x] = vec4(c.n, c.Q70, c.Q71, c.Q67); '
      'sB[t.y][t.x] = vec4(c.Q68, c.Q69, c.m, c.gx); sC[t.y][t.x] = vec2(c.gy, c.V); }\n')
    a('Q0 Q8(ivec2 t) { vec4 a = sA[t.y][t.x], b = sB[t.y][t.x]; vec2 c = sC[t.y][t.x]; '
      'return Q0(a.x, a.y, a.z, a.w, b.x, b.y, b.z, b.w, c.x, c.y); }\n')
    a('float Q9(float a, float b, float c) { return max(min(a, b), min(max(a, b), c)); }\n')
    a('float Q62(int x, int y, int ey, int ry) { return y > ey ? 2. * LOADPIX(ivec2(x, ey)) - LOADPIX(ivec2(x, ry)) '
      ': LOADPIX(ivec2(x, y)); }\n')
    a(f'float Q61(ivec2 q) {{ ivec2 e = IMG - 1; q = clamp(q, ivec2(0), (IMG + {(1 << TOP) - 1}) / {1 << TOP} * {1 << TOP} - 1); '
      'if (all(lessThanEqual(q, e))) return LOADPIX(q); ivec2 r = max(2 * e - q, ivec2(0)); '
      'return q.x > e.x ? 2. * Q62(e.x, q.y, e.y, r.y) - Q62(r.x, q.y, e.y, r.y) : Q62(q.x, q.y, e.y, r.y); }\n')
    a(K.G1)
    a('void main() {\n')
    a('    ivec2 t = Q32;\n    ivec2 wg = Q31;\n    int li = Q33;\n    ivec2 b = wg * 32 + t * 4 - 1;\n')
    a('    float ' + ', '.join(f'v{j}{i}' for j in range(6) for i in range(6)) + ';\n')
    if nc == 1:
        a(_k12(0))
    elif nc == 2:
        a('        if (COMP_ == 0) {\n' + _k12(0) + '        } else {\n' + _k12(1) + '        }\n')
    else:
        a('    if (all(lessThan(wg * 32 + 32, IMG))) {\n')
        for j in range(6):
            for i in range(6):
                a(f'        v{j}{i} = LOADPIX(b + ivec2({i}, {j}));\n')
        a('    } else {\n')
        for j in range(6):
            for i in range(6):
                a(f'        v{j}{i} = Q61(b + ivec2({i}, {j}));\n')
        a('    }\n')
    a('    float Q23 = 0.;\n')
    for j in range(4):
        for i in range(6):
            x, y, z = f'v{j}{i}', f'v{j + 1}{i}', f'v{j + 2}{i}'
            a(f'    float lo{j}{i} = min({x}, {y}), hi{j}{i} = max({x}, {y});\n')
            a(f'    float L{j}{i} = min(lo{j}{i}, {z}), H{j}{i} = max(hi{j}{i}, {z}), M{j}{i} = max(lo{j}{i}, min(hi{j}{i}, {z}));\n')
        for i in range(4):
            a(f'    float md{j}{i} = Q9(max(max(L{j}{i}, L{j}{i + 1}), L{j}{i + 2}), Q9(M{j}{i}, M{j}{i + 1}, M{j}{i + 2}), '
              f'min(min(H{j}{i}, H{j}{i + 1}), H{j}{i + 2}));\n')
            a(f'    float f{j}{i} = v{j + 1}{i + 1}; float w{j}{i} = abs(f{j}{i} - md{j}{i}) <= Q24 ? 1. : 0.; Q23 += w{j}{i};\n')
    c4 = [(j, i) for j in range(4) for i in range(4)]
    a('    Q0 c = Q1();\n    if (Q23 >= 16.) {\n')
    a('        float m = (' + ' + '.join(f'f{j}{i}' for j, i in c4) + ') * (1. / 16.);\n')
    a('        float sx = ' + ' + '.join(f'{_f(i - 1.5)} * f{j}{i}' for j, i in c4) + ';\n')
    a('        float sy = ' + ' + '.join(f'{_f(j - 1.5)} * f{j}{i}' for j, i in c4) + ';\n')
    a('        float gx = sx / 20., gy = sy / 20.;\n        float ss = 0.;\n')
    for j, i in c4:
        a(f'        {{ float e = f{j}{i} - m; ss += e * e; }}\n')
    a('        c = Q0(16., 0., 0., 1.25, 0., 1.25, m, gx, gy, max(ss / 16. - 1.25 * (gx * gx + gy * gy), 0.));\n')
    a('    } else if (Q23 > 0.) {\n        float n = Q23;\n')
    a('        float Q70 = (' + ' + '.join(f'{_f(i - 1.5)} * w{j}{i}' for j, i in c4) + ') / n;\n')
    a('        float Q71 = (' + ' + '.join(f'{_f(j - 1.5)} * w{j}{i}' for j, i in c4) + ') / n;\n')
    a('        float m = (' + ' + '.join(f'w{j}{i} * f{j}{i}' for j, i in c4) + ') / n;\n')
    a('        float Q67 = 0., Q68 = 0., Q69 = 0., bx = 0., by = 0.;\n')
    for j, i in c4:
        a(f'        {{ float dx = {_f(i - 1.5)} - Q70, dy = {_f(j - 1.5)} - Q71, df = f{j}{i} - m, ww = w{j}{i}; '
          f'Q67 += ww * dx * dx; Q68 += ww * dx * dy; Q69 += ww * dy * dy; bx += ww * dx * df; by += ww * dy * df; }}\n')
    a('        Q67 /= n; Q68 /= n; Q69 /= n;\n        vec2 g = Q2(Q67, Q68, Q69, bx / n, by / n);\n        float V = 0.;\n')
    for j, i in c4:
        a(f'        {{ float r = f{j}{i} - m - g.x * ({_f(i - 1.5)} - Q70) - g.y * ({_f(j - 1.5)} - Q71); V += w{j}{i} * r * r; }}\n')
    a('        c = Q0(n, Q70, Q71, Q67, Q68, Q69, m, g.x, g.y, V / n);\n    }\n')
    a('''    Q7(t, c);
    barrier();
    bool a3 = all(lessThan(t, ivec2(4)));
    if (a3) { c = Q12(t * 2, 4.); Q37_3(wg * 4 + t, c); }
    barrier();
    if (a3) Q7(t, c);
    barrier();
    bool a4 = all(lessThan(t, ivec2(2)));
    if (a4) { c = Q12(t * 2, 8.); Q37_4(wg * 2 + t, c); }
    barrier();
    if (a4) Q7(t, c);
    barrier();
    if (li == 0) Q37_5(wg, Q12(ivec2(0), 16.));
}
''')
    return ''.join(L)


def _k2():
    src = K.G2
    src = src.replace('ivec2 t = ivec2(gl_LocalInvocationID.xy);', 'ivec2 t = Q32;')
    src = src.replace('ivec2 g = ivec2(gl_WorkGroupID.xy);', 'ivec2 g = Q31;')
    for a, b in (('Q38', 'Q36_5'), ('Q39', 'Q37_6'), ('Q40', 'Q37_7'), ('Q41', 'Q37_8')):
        src = src.replace(a + '(', b + '(')
    return src


def _k3(g):
    R = 16
    sizes = {LO: R}
    for l in range(LO, TOP):
        sizes[l + 1] = sizes[l] // 2 + 4
    grid = g['grid']
    L = [f'layout(local_size_x = {R}, local_size_y = {R}) in;\n']
    a = L.append
    for l in range(LO + 1, TOP + 1):
        s = sizes[l]
        a(f'shared vec4 F{l}[{s}][{s}];\n')
    for l in range(LO, TOP + 1):
        a(f'ivec2 LO{l}; ivec2 HI{l};\n')
    a('int Q63(int a, int b) { return (a >= 0) ? a / b : -((-a + b - 1) / b); }\n')
    b3 = K.G3
    body = b3[b3.index('    ivec2 sz = Q44;'):b3.rindex('}')]
    body = body.replace('    if (any(greaterThanEqual(p, sz))) return;\n', '')
    body = body.replace('Q45(p, vec4(v, c.gx, c.gy, w));', 'return vec4(v, c.gx, c.gy, w);')
    a(f'#define Q44 ivec2({grid[TOP][0]}, {grid[TOP][1]})\n#define Q43 {float(1 << TOP)}\n#define Q42 Q36_{TOP}\n')
    a('vec4 Q48(ivec2 p) {\n' + body + '}\n')
    a('#undef Q44\n#undef Q43\n#undef Q42\n')
    b2 = K.G5
    b1 = b2[b2.index('    float side = Q54;'):b2.rindex('}')]
    b1 = b1.replace('Q45(p, vec4(', 'return (vec4(')
    for l in range(TOP - 1, LO - 1, -1):
        pl = l + 1
        a(f'#define Q51 ivec2({grid[pl][0]}, {grid[pl][1]})\n#define Q52 {float(1 << pl)}\n'
          f'#define Q53(q) F{pl}[(q).y - LO{pl}.y][(q).x - LO{pl}.x]\n'
          f'#define Q46 Q46_{l}\n#define Q47 Q47_{l}\n'
          f'#define Q54 {float(1 << l)}\n#define Q56 Q36_{l}\n')
        a(K.G4)
        a(f'vec4 Q49_{l}(ivec2 p) {{\n    Q0 c = Q56(p);\n' + b1.replace('    Q0 c = Q56(p);\n', '') + '}\n')
        a('#undef Q51\n#undef Q52\n#undef Q53\n#undef Q46\n#undef Q47\n#undef Q54\n#undef Q56\n')
    a('void main() {\n')
    a(f'    LO{LO} = Q31 * {R}; HI{LO} = min(LO{LO} + {R}, ivec2({grid[LO][0]}, {grid[LO][1]}));\n')
    for l in range(LO, TOP):
        n = l + 1
        a(f'    LO{n} = max(ivec2(Q63(LO{l}.x - 1, 2), Q63(LO{l}.y - 1, 2)) - 1, ivec2(0));\n')
        a(f'    HI{n} = min(ivec2(Q63(HI{l}.x - 2, 2), Q63(HI{l}.y - 2, 2)) + 3, ivec2({grid[n][0]}, {grid[n][1]}));\n')
    for l in range(TOP, LO - 1, -1):
        fn = 'Q48' if l == TOP else f'Q49_{l}'
        a(f'    {{ ivec2 ext = HI{l} - LO{l};\n'
          f'      for (int k = Q33; k < ext.x * ext.y; k += {R * R}) {{\n'
          f'        ivec2 p = LO{l} + ivec2(k % ext.x, k / ext.x);\n'
          f'        vec4 v = {fn}(p);\n')
        if l > LO:
            a(f'        F{l}[p.y - LO{l}.y][p.x - LO{l}.x] = v;\n')
        else:
            a(f'        Q60[{g["off"][LO]} + COMP_ * Q34 + p.y * {grid[LO][0]} + p.x] = v;\n')
        a('      }\n    }\n')
        if l > LO:
            a('    barrier();\n')
    a('}\n')
    return ''.join(L)


def _k4(g, nc):
    grid = g['grid']
    pl, l = STOP + 1, STOP
    gw = grid[l][0]
    fx = lambda lv: f'({g["off"][lv]} + COMP_ * Q34 + (q).y * {grid[lv][0]} + (q).x)'
    b2 = K.G5
    b1 = b2[b2.index('    float side = Q54;'):b2.rindex('}')].replace('Q45(p, vec4(', 'return (vec4(')
    side = float(1 << l)
    s = K.G4
    h = ''
    if nc <= 2:
        s = s.replace('Q53(', 'z1(').replace('vec2 Q46(', '''shared vec4 z0[64];
vec4 z1(ivec2 q) {
    ivec2 t = q - (Q31 * 4 - 2);
    return z0[t.y * 8 + t.x];
}
vec2 Q46(''')
        h = '''    ivec2 t = clamp(Q31 * 4 - 2 + Q32, ivec2(0), Q51 - 1);
    z0[Q33] = Q53(t);
    barrier();
'''
    return (f'#define Q51 ivec2({grid[pl][0]}, {grid[pl][1]})\n#define Q52 {float(1 << pl)}\n'
            f'#define Q53(q) Q60[{fx(pl)}]\n'
            f'#define Q55 ivec2({grid[l][0]}, {grid[l][1]})\n#define Q54 {side}\n#define Q56 Q36_{l}\n'
            + s
            + 'vec4 Q50(ivec2 p) {\n    Q0 c = Q56(p);\n' + b1.replace('    Q0 c = Q56(p);\n', '') + '}\n'
            + f'''layout(local_size_x = 8, local_size_y = 8) in;
shared vec4 S[10][10];
void main() {{
{h}    ivec2 o = Q31 * 8 - 1;
    for (int k = Q33; k < 100; k += 64) {{
        ivec2 q = o + ivec2(k % 10, k / 10);
        S[k / 10][k % 10] = all(greaterThanEqual(q, ivec2(0))) && all(lessThan(q, Q55)) ? Q50(q) : vec4(0.);
    }}
    barrier();
    ivec2 q = Q31 * 8 + Q32;
    if (any(greaterThanEqual(q, Q55))) return;
    ivec2 s = Q32 + 1;
    vec4 f = S[s.y][s.x];
    vec4 a = S[s.y][s.x + 1], b = S[s.y][s.x - 1];
    float den = a.w + b.w;
    float hx = den > 1e-6 ? (a.w * (a.y - f.y) + b.w * (f.y - b.y)) / den / {side} : 0.;
    a = S[s.y + 1][s.x]; b = S[s.y - 1][s.x];
    den = a.w + b.w;
    float hy = den > 1e-6 ? (a.w * (a.z - f.z) + b.w * (f.z - b.z)) / den / {side} : 0.;
    Q60[{fx(l)}] = vec4(f.w * f.x, f.w * {side} * f.y, f.w * {side} * f.z, f.w);
    Q60[Q57 + COMP_ * Q58 + q.y * {gw} + q.x] = vec4(f.w * {0.5 * side * side} * vec2(hx, hy), 0., 0.);
}}
''')


def _k5(g, nc, tx, ty, bh, padded=False):
    pg = g['grid'][STOP]
    gw = pg[0]
    T = 'float' if nc == 1 else f'vec{nc}'
    load, store = ('LOADPIX(p)', 'STOREOUT') if nc == 1 else (f'LOADPIX{nc}(p)', f'STOREOUT{nc}')
    A = lambda k, q: f'Q60[{g["off"][STOP]} + {k} * Q34 + {q}]'
    B = lambda k, q: f'Q60[Q57 + {k} * Q58 + {q}]'
    L = [f'#define Q51 ivec2({pg[0]}, {pg[1]})\n', f'layout(local_size_x = {tx}, local_size_y = {ty}) in;\n']
    a = L.append
    a('''void main() {
    ivec2 t = Q32;
    ivec2 tile = Q31 * ''' + (f'ivec2({tx}, {bh})' if nc <= 2 else '32') + ''';
    ivec2 sz = Q51;
    float ux = (float(tile.x + t.x) + 0.5) * 0.125 - 0.5;
    float flx = floor(ux);
    int x0 = clamp(int(flx), 0, sz.x - 1), x1 = clamp(int(flx) + 1, 0, sz.x - 1);
    float frx = ux < 0. ? 0. : (ux > float(sz.x - 1) ? 1. : ux - flx);
    vec2 bx = vec2(1. - frx, frx);
    vec2 dx = vec2(ux - float(x0), ux - float(x1));
    float ex = ux - clamp(ux, 0., float(sz.x - 1));
    float ttx = frx * (1. - frx) + ex * ex;
    int y0p = tile.y + ''' + ('max(t.y * 8 - 4, 0)' if nc <= 2 else 't.y * 4') + ''';
    float uy = (float(y0p) + 0.5) * 0.125 - 0.5;
    float fly = floor(uy);
    int y0 = clamp(int(fly), 0, sz.y - 1), y1 = clamp(int(fly) + 1, 0, sz.y - 1);
''')
    a(f'    int i00 = y0 * {gw} + x0, i01 = y0 * {gw} + x1, i10 = y1 * {gw} + x0, i11 = y1 * {gw} + x1;\n')
    for k in range(nc):
        a(f'    vec4 a{k}0 = {A(k, "i00")}, a{k}1 = {A(k, "i01")}, a{k}2 = {A(k, "i10")}, a{k}3 = {A(k, "i11")};\n')
        a(f'    vec4 b{k}0 = {B(k, "i00")}, b{k}1 = {B(k, "i01")}, b{k}2 = {B(k, "i10")}, b{k}3 = {B(k, "i11")};\n')
    for k in range(nc):
        a(f'    vec2 C{k} = vec2(dot(bx, vec2(a{k}0.x, a{k}1.x) + vec2(a{k}0.y, a{k}1.y) * dx + vec2(b{k}0.x, b{k}1.x) * ttx),\n'
          f'                  dot(bx, vec2(a{k}2.x, a{k}3.x) + vec2(a{k}2.y, a{k}3.y) * dx + vec2(b{k}2.x, b{k}3.x) * ttx));\n')
        a(f'    vec2 D{k} = vec2(dot(bx, vec2(a{k}0.z, a{k}1.z)), dot(bx, vec2(a{k}2.z, a{k}3.z)));\n')
        a(f'    vec2 E{k} = vec2(dot(bx, vec2(b{k}0.y, b{k}1.y)), dot(bx, vec2(b{k}2.y, b{k}3.y)));\n')
        a(f'    vec2 W{k} = vec2(dot(bx, vec2(a{k}0.w, a{k}1.w)), dot(bx, vec2(a{k}2.w, a{k}3.w)));\n')
    b4 = (('        if (any(greaterThanEqual(p, IMG))) {\n'
                f'            if (all(lessThan(p, ivec2(HOOKED_size)))) '
                f'{"STOREOUT(p, LOADRAW(p))" if nc == 1 else "STOREOUT2(p, LOADPIX2(p))"};\n'
                '            continue;\n        }\n') if padded else
               '        if (any(greaterThanEqual(p, IMG))) continue;\n')
    M = []
    b = M.append
    b('        float vy = (float(p.y) + 0.5) * 0.125 - 0.5;\n'
      '        float fry = vy < 0. ? 0. : (vy > float(sz.y - 1) ? 1. : vy - floor(vy));\n'
      '        vec2 by = vec2(1. - fry, fry);\n'
      '        vec2 dy = vec2(vy - float(y0), vy - float(y1));\n'
      '        float ey = vy - clamp(vy, 0., float(sz.y - 1));\n'
      '        float tty = fry * (1. - fry) + ey * ey;\n'
      f'        {T} o;\n')
    for k in range(nc):
        sub = '' if nc == 1 else f'[{k}]'
        b(f'        {{ float aw = dot(by, W{k});\n'
          f'          float d = dot(by, C{k} + D{k} * dy + E{k} * tty) / max(aw, 1e-9) - src{sub};\n'
          f'          o{sub} = src{sub} + aw * clamp(d, -Q28, Q28) * Q4(abs(d), Q29); }}\n')
    b(f'        {store}(p, o);\n')
    s = ''.join(M)
    if nc <= 2:
        k = 'LOADPIX' if nc == 1 else 'LOADPIX2'
        for ok in (True, False):
            sp = '        ' if ok else '    '
            if ok:
                a(f'    if (all(lessThan(tile + ivec2({tx-1}, {bh-1}), IMG))) {{\n')
            for o in ('', '4 + '):
                if o:
                    a(f'{sp}if (t.y > 0 && t.y < {ty-1}) {{\n')
                if ok:
                    for j in range(4):
                        a(f'        {T} src{j} = {k}(ivec2(tile.x + t.x, y0p + {o}{j}));\n')
                    for j in range(4):
                        a(f'        {{ ivec2 p = ivec2(tile.x + t.x, y0p + {o}{j}); {T} src = src{j};\n' + s + '\n        }\n')
                else:
                    a('    for (int j = 0; j < 4; j++) {\n')
                    a(f'        ivec2 p = ivec2(tile.x + t.x, y0p + {o}j);\n')
                    a(b4 + f'        {T} src = {load};\n' + s + '    }\n')
                if o:
                    a(sp + '}\n')
            if ok:
                a('        return;\n    }\n')
    else:
        a('    for (int j = 0; j < 4; j++) {\n        ivec2 p = tile + ivec2(t.x, t.y * 4 + j);\n')
        a(b4 + f'        {T} src = {load};\n' + s + '    }\n')
    a('}\n')
    return ''.join(L)


def plan(w, h, nc, scale, params=None, padded=False, img=None, g=None, u=False):
    assert not u or nc <= 2
    p = dict(DEFAULTS, **(params or {}))
    g = g or geometry(w, h)
    n3 = g['grid'][STOP][0] * g['grid'][STOP][1]
    common = _k7(p, scale, w, h, img) + f'#define Q58 {n3}\n#define Q57 {nc * g["n0"]}\n' + K.G0
    g['n1'] = nc * (g['n0'] + n3)
    grid = g['grid']
    passes = []

    def add(name, gx, gy, threads, body, split=True):
        passes.append(dict(name=name, groups=(gx * (nc if split else 1), gy), threads=threads,
                           src=_k8(gx, u and (2 if split and nc > 1 else 1)) + common + _k6(g) + body))
    add('1', g['wp'] // 32, g['hp'] // 32, (8, 8), _k1(nc))
    add('2', g['wp'] // 256, g['hp'] // 256, (8, 8), _k2())
    add('3', -(-grid[LO][0] // 16), -(-grid[LO][1] // 16), (16, 16), _k3(g))
    add('4', -(-grid[STOP][0] // 8), -(-grid[STOP][1] // 8), (8, 8), _k4(g, nc))
    tx, ty = (16, 16) if nc <= 2 else (32, 8)
    bh = (ty - 1) * 8 if nc <= 2 else 32
    add('5', -(-w // tx), -(-h // bh), (tx, ty), _k5(g, nc, tx, ty, bh, padded), split=False)
    passes[-1]['block'] = (tx, bh)
    return passes, g


def _k11(w, h, nc, scale, params, q):
    b, g = plan(w, h, nc, scale, params, True)
    a, _ = plan(_S('IW'), _S('IH'), nc, scale, params, True, 'ivec2(IW, IH)', _k9(), True)
    for x, y in zip(a, b):
        x['groups'] = y['groups']
        x['src'] = _k10(*q) + x['src']
    return a, g
