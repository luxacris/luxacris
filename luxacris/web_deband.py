# SPDX-License-Identifier: GPL-3.0-only
# Copyright 2026 The Lux Acris authors
"""The Deband WGSL for the browser (edge-extension/processing/deband.js).

`script(gen)` returns that file's text; `gen` is the player's Deband generator package (the GPL
driver luxacris.browser_shaders finds it through luxacris.plugin_shaders.REGISTRY), so this module
imports nothing else. The script carries no comments: its header is the licence and copyright.
"""
import json

HEADER = '// SPDX-' 'License-Identifier: GPL-3.0-only\n// Copyright 2026 The Lux Acris authors\n'
BITS = (8, 10, 12)


def _f(x):
    s = f'{float(x):.9g}'
    return s if ('.' in s or 'e' in s) else s + '.0'


_T0 = '''
struct U {
  Y13: vec2i, k0: i32, k1: i32, k2: i32, k3: i32, r0: i32, r1: i32,
  k4: array<vec4i, 6>,
  k5: vec2f, k6: vec2f, k7: vec2f, k8: vec2f, k9: f32, k10: f32, r2: f32, r3: f32,
}
@group(0) @binding(0) var<uniform> u: U;
@group(0) @binding(1) var<storage, read_write> bA: array<vec4f>;
@group(0) @binding(2) var<storage, read_write> bB: array<vec4f>;
@group(0) @binding(3) var<storage, read> Y18: array<f32>;
@group(0) @binding(4) var<storage, read_write> Y19: array<f32>;
struct Q0 { a0: f32, a1: f32, a2: f32, a3: f32, a4: f32, a5: f32, a6: f32, a7: f32, a8: f32, a9: f32 }
var<private> Y14: i32;
var<private> WG: vec2i;
var<private> Y15: vec2i;
var<private> Y16: i32;
fn h0(Y10: vec3u, Y11: vec3u, Y12: u32, a7: i32) {
  Y14 = i32(Y10.x) / a7;
  WG = vec2i(i32(Y10.x) % a7, i32(Y10.y));
  Y15 = vec2i(Y11.xy);
  Y16 = i32(Y12);
}
fn h1(l: i32) -> vec2i { return u.k4[l - 3].xy; }
fn h2(q: vec2i) -> f32 {
  let c = clamp(q, vec2i(0), u.Y13 - 1);
  return Y18[Y14 * u.Y13.x * u.Y13.y + c.y * u.Y13.x + c.x];
}
fn h3(l: i32, p: vec2i) -> i32 { let g = u.k4[l - 3]; return g.z + Y14 * u.k1 + p.y * g.x + p.x; }
fn h4(l: i32, p: vec2i) -> Q0 {
  let i = h3(l, p) * 3;
  let a = bA[i]; let b = bA[i + 1]; let c = bA[i + 2];
  return Q0(a.x, a.y, a.z, a.w, b.x, b.y, b.z, b.w, c.x, c.y);
}
fn h5(l: i32, p: vec2i, c: Q0) {
  let i = h3(l, p) * 3;
  bA[i] = vec4f(c.a0, c.a1, c.a2, c.a3);
  bA[i + 1] = vec4f(c.a4, c.a5, c.a6, c.a7);
  bA[i + 2] = vec4f(c.a8, c.a9, 0.0, 0.0);
}
fn h6() -> Q0 { return Q0(0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0); }
fn h7(a3: f32, a4: f32, a5: f32, z5: f32, z6: f32) -> vec2f {
  let z31 = a3 + a5;
  let z30 = a3 * a5 - a4 * a4;
  if (z30 > 1e-6 * z31 * z31) { return vec2f(a5 * z5 - a4 * z6, a3 * z6 - a4 * z5) / z30; }
  if (z31 > 0.0) { return vec2f(z5, z6) / z31; }
  return vec2f(0.0);
}
fn h8(c0: Q0, c1: Q0, c2: Q0, c3: Q0, h: f32) -> Q0 {
  let o = 0.5 * h;
  var c = array<Q0, 4>(c0, c1, c2, c3);
  var z32 = array<vec2f, 4>(vec2f(-o, -o), vec2f(o, -o), vec2f(-o, o), vec2f(o, o));
  var N = 0.0;
  var P = vec2f(0.0);
  for (var k = 0; k < 4; k++) { N += c[k].a0; P += c[k].a0 * (z32[k] + vec2f(c[k].a1, c[k].a2)); }
  if (N <= 0.0) { return h6(); }
  let z10 = 1.0 / N;
  P *= z10;
  var d: array<vec2f, 4>;
  var a3 = 0.0; var a4 = 0.0; var a5 = 0.0; var a = 0.0;
  for (var k = 0; k < 4; k++) {
    d[k] = z32[k] + vec2f(c[k].a1, c[k].a2) - P;
    a3 += c[k].a0 * (c[k].a3 + d[k].x * d[k].x);
    a4 += c[k].a0 * (c[k].a4 + d[k].x * d[k].y);
    a5 += c[k].a0 * (c[k].a5 + d[k].y * d[k].y);
    a += c[k].a0 * c[k].a6;
  }
  a3 *= z10; a4 *= z10; a5 *= z10; a *= z10;
  var z5 = 0.0; var z6 = 0.0;
  for (var k = 0; k < 4; k++) {
    let z11 = c[k].a6 - a;
    z5 += c[k].a0 * (d[k].x * z11 + c[k].a3 * c[k].a7 + c[k].a4 * c[k].a8);
    z6 += c[k].a0 * (d[k].y * z11 + c[k].a4 * c[k].a7 + c[k].a5 * c[k].a8);
  }
  let g = h7(a3, a4, a5, z5 * z10, z6 * z10);
  var V = 0.0;
  for (var k = 0; k < 4; k++) {
    let r = a + g.x * d[k].x + g.y * d[k].y - c[k].a6;
    let ex = g.x - c[k].a7; let ey = g.y - c[k].a8;
    V += c[k].a0 * (c[k].a9 + r * r + c[k].a3 * ex * ex + 2.0 * c[k].a4 * ex * ey + c[k].a5 * ey * ey);
  }
  return Q0(N, P.x, P.y, a3, a4, a5, a, g.x, g.y, V * z10);
}
fn h9(v: f32, lh: vec2f) -> f32 { return clamp((lh.y - v) / (lh.y - lh.x), 0.0, 1.0); }
fn h10(c: Q0, z25: f32) -> f32 {
  let z9 = z25 * z25;
  return h9(c.a9 * z9 / (z9 - 3.0), u.k5) * h9(1.0 - c.a0 / z9, u.k7);
}
fn h11(c: Q0) -> f32 { return c.a6 - c.a7 * c.a1 - c.a8 * c.a2; }
'''

_T1 = '''
var<workgroup> sA: array<array<vec4f, 8>, 8>;
var<workgroup> sB: array<array<vec4f, 8>, 8>;
var<workgroup> sC: array<array<vec2f, 8>, 8>;
fn h12(t: vec2i, c: Q0) {
  sA[t.y][t.x] = vec4f(c.a0, c.a1, c.a2, c.a3);
  sB[t.y][t.x] = vec4f(c.a4, c.a5, c.a6, c.a7);
  sC[t.y][t.x] = vec2f(c.a8, c.a9);
}
fn h13(t: vec2i) -> Q0 {
  let a = sA[t.y][t.x]; let b = sB[t.y][t.x]; let c = sC[t.y][t.x];
  return Q0(a.x, a.y, a.z, a.w, b.x, b.y, b.z, b.w, c.x, c.y);
}
'''

_T2 = '''
fn h14(a: f32, b: f32, c: f32) -> f32 { return max(min(a, b), min(max(a, b), c)); }
fn h15(c0: Q0, c1: Q0, c2: Q0, c3: Q0, h: f32) -> Q0 {
  let z7 = (h * h - 1.0) / 12.0; let z8 = z7 + h * h * 0.25; let o = 0.5 * h;
  let m = (c0.a6 + c1.a6 + c2.a6 + c3.a6) * 0.25;
  let a7 = ((c1.a6 + c3.a6 - c0.a6 - c2.a6) * o * 0.25 + (c0.a7 + c1.a7 + c2.a7 + c3.a7) * 0.25 * z7) / z8;
  let a8 = ((c2.a6 + c3.a6 - c0.a6 - c1.a6) * o * 0.25 + (c0.a8 + c1.a8 + c2.a8 + c3.a8) * 0.25 * z7) / z8;
  var V = 0.0;
@TERMS@
  let z9 = 4.0 * h * h;
  return Q0(z9, 0.0, 0.0, z8, 0.0, z8, m, a7, a8, V * 0.25);
}
fn h16(s: vec2i, h: f32) -> Q0 {
  let a = h13(s); let b = h13(s + vec2i(1, 0)); let c = h13(s + vec2i(0, 1)); let d = h13(s + vec2i(1, 1));
  let z27 = h * h;
  if (min(min(a.a0, b.a0), min(c.a0, d.a0)) >= z27) { return h15(a, b, c, d, h); }
  return h8(a, b, c, d, h);
}
'''


def _s7():
    out = []
    for c, z2, z3 in (('c0', '-1.0', '-1.0'), ('c1', '1.0', '-1.0'), ('c2', '-1.0', '1.0'), ('c3', '1.0', '1.0')):
        out.append(f'  {{ let r = {c}.a6 - m - a7 * ({z2} * o) - a8 * ({z3} * o); let ex = {c}.a7 - a7; '
                   f'let ey = {c}.a8 - a8; V += {c}.a9 + r * r + z7 * (ex * ex + ey * ey); }}')
    return '\n'.join(out)


def _entry(name, x, y, a7):
    return (f'@compute @workgroup_size({x}, {y})\n'
            f'fn {name}(@builtin(workgroup_id) Y10: vec3u, @builtin(local_invocation_id) Y11: vec3u, '
            f'@builtin(local_invocation_index) Y12: u32) {{\n  h0(Y10, Y11, Y12, {a7});\n')


def _s1(Y42):
    L = [_T2.replace('@TERMS@', _s7())]
    a = L.append
    a('fn h17(x: i32, y: i32, ey: i32, ry: i32) -> f32 {\n'
      '  if (y > ey) { return 2.0 * h2(vec2i(x, ey)) - h2(vec2i(x, ry)); }\n'
      '  return h2(vec2i(x, y));\n}\n')
    s = 1 << Y42
    a('fn h18(q0: vec2i) -> f32 {\n  let e = u.Y13 - 1;\n'
      f'  let q = clamp(q0, vec2i(0), (u.Y13 + {s - 1}) / {s} * {s} - 1);\n'
      '  if (all(q <= e)) { return h2(q); }\n  let r = max(2 * e - q, vec2i(0));\n'
      '  if (q.x > e.x) { return 2.0 * h17(e.x, q.y, e.y, r.y) - h17(r.x, q.y, e.y, r.y); }\n'
      '  return h17(q.x, q.y, e.y, r.y);\n}\n')
    a(_entry('p0', 8, 8, 'h1(3).x / 4'))
    a('  let t = Y15;\n  let wg = WG;\n  let li = Y16;\n  let b = wg * 32 + t * 4 - 1;\n')
    names = [f'v{j}{i}' for j in range(6) for i in range(6)]
    for n in names:
        a(f'  var {n}: f32;\n')
    a('  if (all(wg * 32 + 32 < u.Y13)) {\n')
    for j in range(6):
        for i in range(6):
            a(f'    v{j}{i} = h2(b + vec2i({i}, {j}));\n')
    a('  } else {\n')
    for j in range(6):
        for i in range(6):
            a(f'    v{j}{i} = h18(b + vec2i({i}, {j}));\n')
    a('  }\n  var z0 = 0.0;\n')
    for j in range(4):
        for i in range(6):
            x, y, z = f'v{j}{i}', f'v{j + 1}{i}', f'v{j + 2}{i}'
            a(f'  let zl{j}{i} = min({x}, {y}); let zh{j}{i} = max({x}, {y});\n')
            a(f'  let L{j}{i} = min(zl{j}{i}, {z}); let H{j}{i} = max(zh{j}{i}, {z}); '
              f'let M{j}{i} = max(zl{j}{i}, min(zh{j}{i}, {z}));\n')
        for i in range(4):
            a(f'  let zm{j}{i} = h14(max(max(L{j}{i}, L{j}{i + 1}), L{j}{i + 2}), h14(M{j}{i}, M{j}{i + 1}, '
              f'M{j}{i + 2}), min(min(H{j}{i}, H{j}{i + 1}), H{j}{i + 2}));\n')
            a(f'  let f{j}{i} = v{j + 1}{i + 1}; let w{j}{i} = select(0.0, 1.0, abs(f{j}{i} - zm{j}{i}) <= u.k10); '
              f'z0 += w{j}{i};\n')
    bA = [(j, i) for j in range(4) for i in range(4)]
    a('  var c = h6();\n  if (z0 >= 16.0) {\n')
    a('    let m = (' + ' + '.join(f'f{j}{i}' for j, i in bA) + ') * (1.0 / 16.0);\n')
    a('    let z2 = ' + ' + '.join(f'{_f(i - 1.5)} * f{j}{i}' for j, i in bA) + ';\n')
    a('    let z3 = ' + ' + '.join(f'{_f(j - 1.5)} * f{j}{i}' for j, i in bA) + ';\n')
    a('    let a7 = z2 / 20.0; let a8 = z3 / 20.0;\n    var z4 = 0.0;\n')
    for j, i in bA:
        a(f'    {{ let e = f{j}{i} - m; z4 += e * e; }}\n')
    a('    c = Q0(16.0, 0.0, 0.0, 1.25, 0.0, 1.25, m, a7, a8, max(z4 / 16.0 - 1.25 * (a7 * a7 + a8 * a8), 0.0));\n')
    a('  } else if (z0 > 0.0) {\n    let n = z0;\n')
    a('    let a1 = (' + ' + '.join(f'{_f(i - 1.5)} * w{j}{i}' for j, i in bA) + ') / n;\n')
    a('    let a2 = (' + ' + '.join(f'{_f(j - 1.5)} * w{j}{i}' for j, i in bA) + ') / n;\n')
    a('    let m = (' + ' + '.join(f'w{j}{i} * f{j}{i}' for j, i in bA) + ') / n;\n')
    a('    var a3 = 0.0; var a4 = 0.0; var a5 = 0.0; var z5 = 0.0; var z6 = 0.0;\n')
    for j, i in bA:
        a(f'    {{ let dx = {_f(i - 1.5)} - a1; let dy = {_f(j - 1.5)} - a2; let df = f{j}{i} - m; let ww = w{j}{i}; '
          f'a3 += ww * dx * dx; a4 += ww * dx * dy; a5 += ww * dy * dy; z5 += ww * dx * df; z6 += ww * dy * df; }}\n')
    a('    a3 /= n; a4 /= n; a5 /= n;\n    let g = h7(a3, a4, a5, z5 / n, z6 / n);\n    var V = 0.0;\n')
    for j, i in bA:
        a(f'    {{ let r = f{j}{i} - m - g.x * ({_f(i - 1.5)} - a1) - g.y * ({_f(j - 1.5)} - a2); V += w{j}{i} * r * r; }}\n')
    a('    c = Q0(n, a1, a2, a3, a4, a5, m, g.x, g.y, V / n);\n  }\n')
    a('''  h12(t, c);
  workgroupBarrier();
  let a3 = all(t < vec2i(4));
  if (a3) { c = h16(t * 2, 4.0); h5(3, wg * 4 + t, c); }
  workgroupBarrier();
  if (a3) { h12(t, c); }
  workgroupBarrier();
  let a4 = all(t < vec2i(2));
  if (a4) { c = h16(t * 2, 8.0); h5(4, wg * 2 + t, c); }
  workgroupBarrier();
  if (a4) { h12(t, c); }
  workgroupBarrier();
  if (li == 0) { h5(5, wg, h16(vec2i(0), 16.0)); }
}
''')
    return ''.join(L)


def _s2():
    return _entry('p1', 8, 8, 'h1(8).x') + '''  let t = Y15;
  let g = WG;
  h12(t, h4(5, g * 8 + t));
  workgroupBarrier();
  var r = h6();
  if (all(t < vec2i(4))) {
    let s = t * 2;
    r = h8(h13(s), h13(s + vec2i(1, 0)), h13(s + vec2i(0, 1)), h13(s + vec2i(1, 1)), 32.0);
    h5(6, g * 4 + t, r);
  }
  workgroupBarrier();
  if (all(t < vec2i(4))) { h12(t, r); }
  workgroupBarrier();
  if (all(t < vec2i(2))) {
    let s = t * 2;
    r = h8(h13(s), h13(s + vec2i(1, 0)), h13(s + vec2i(0, 1)), h13(s + vec2i(1, 1)), 64.0);
    h5(7, g * 2 + t, r);
  }
  workgroupBarrier();
  if (all(t < vec2i(2))) { h12(t, r); }
  workgroupBarrier();
  if (t.x == 0 && t.y == 0) {
    r = h8(h13(vec2i(0, 0)), h13(vec2i(1, 0)), h13(vec2i(0, 1)), h13(vec2i(1, 1)), 128.0);
    h5(8, g, r);
  }
}
'''


def _s6(l, ld):
    pl = l + 1
    z28 = _f(1 << pl)
    return f'''
fn h19_{l}(p: vec2i, f: vec4f) -> vec2f {{
  let sz = h1({pl});
  var Y0 = 0.0; var Y1 = 0.0; var z12 = 0.0; var z13 = 0.0;
  if (p.x + 1 < sz.x) {{ let q = {ld('p + vec2i(1, 0)')}; Y0 += q.w * (q.y - f.y); Y1 += q.w; }}
  if (p.x > 0) {{ let q = {ld('p - vec2i(1, 0)')}; Y0 += q.w * (f.y - q.y); Y1 += q.w; }}
  z12 = select(0.0, Y0 / Y1 / {z28}, Y1 > 1e-6);
  Y0 = 0.0; Y1 = 0.0;
  if (p.y + 1 < sz.y) {{ let q = {ld('p + vec2i(0, 1)')}; Y0 += q.w * (q.z - f.z); Y1 += q.w; }}
  if (p.y > 0) {{ let q = {ld('p - vec2i(0, 1)')}; Y0 += q.w * (f.z - q.z); Y1 += q.w; }}
  z13 = select(0.0, Y0 / Y1 / {z28}, Y1 > 1e-6);
  return vec2f(z12, z13);
}}
fn h20_{l}(z29: vec2i, K: f32) -> vec4f {{
  let sz = h1({pl});
  let u2 = (vec2f(z29) + 0.5) / K - 0.5;
  let fl = floor(u2);
  let i0 = clamp(vec2i(fl), vec2i(0), sz - 1);
  let i1 = clamp(i0 + 1, vec2i(0), sz - 1);
  var fr = u2 - fl;
  fr = select(fr, vec2f(0.0), u2 < vec2f(0.0));
  fr = select(fr, vec2f(1.0), u2 > vec2f(sz - 1));
  var z18 = 0.0; var z14 = 0.0; var z15 = 0.0; var z16 = 0.0; var z17 = 0.0; var z19 = 0.0;
  for (var j = 0; j < 2; j++) {{
    for (var i = 0; i < 2; i++) {{
      let q = vec2i(select(i1.x, i0.x, i == 0), select(i1.y, i0.y, j == 0));
      let bw = select(fr.x, 1.0 - fr.x, i == 0) * select(fr.y, 1.0 - fr.y, j == 0);
      let f = {ld('q')};
      let b = bw * f.w;
      if (b <= 0.0) {{ continue; }}
      let h = h19_{l}(q, f);
      let dd = (u2 - vec2f(q)) * {z28};
      z18 += b * (f.x + f.y * dd.x + f.z * dd.y);
      z14 += b * f.y; z15 += b * f.z; z16 += b * h.x; z17 += b * h.y; z19 += b;
    }}
  }}
  let Y1 = max(z19, 1e-9);
  let ex = u2 - clamp(u2, vec2f(0.0), vec2f(sz - 1));
  let tt = fr * (1.0 - fr) + ex * ex;
  let m = z18 / Y1 + 0.5 * {z28} * {z28} * (tt.x * z16 + tt.y * z17) / Y1;
  return vec4f(m, (z14 + {z28} * ex.x * z16) / Y1, (z15 + {z28} * ex.y * z17) / Y1, z19);
}}
fn h21_{l}(p: vec2i) -> vec4f {{
  let z25 = {_f(1 << l)};
  let c = h4({l}, p);
  let z24 = h20_{l}(p, 2.0);
  let z23 = z24.x + z24.y * c.a1 + z24.z * c.a2;
  let ex = c.a7 - z24.y; let ey = c.a8 - z24.z;
  let D = (c.a6 - z23) * (c.a6 - z23) + c.a3 * ex * ex + 2.0 * c.a4 * ex * ey + c.a5 * ey * ey;
  let ok = h10(c, z25);
  let z20 = z24.w * h9(sqrt(max(D, 0.0)), u.k6) * ok;
  let z21 = ok * (1.0 - z20);
  let z22 = z20 + z21;
  let s = max(z22, 1e-9);
  return vec4f((z20 * z24.x + z21 * h11(c)) / s, (z20 * z24.y + z21 * c.a7) / s,
               (z20 * z24.z + z21 * c.a8) / s, z22);
}}
'''


def _s3(Y42, Y44):
    R = 16
    sizes = {Y44: R}
    for l in range(Y44, Y42):
        sizes[l + 1] = sizes[l] // 2 + 4
    L = []
    a = L.append
    for l in range(Y44 + 1, Y42 + 1):
        s = sizes[l]
        a(f'var<workgroup> F{l}: array<array<vec4f, {s}>, {s}>;\n')
    for l in range(Y44, Y42 + 1):
        a(f'var<private> Y44{l}: vec2i;\nvar<private> HI{l}: vec2i;\n')
    a('fn h23(a: i32, b: i32) -> i32 { if (a >= 0) { return a / b; } return -((-a + b - 1) / b); }\n')
    z25 = _f(1 << Y42)
    a(f'''fn h22(p: vec2i) -> vec4f {{
  let sz = h1({Y42});
  let z25 = {z25};
  let c = h4({Y42}, p);
  let w = h10(c, z25);
  var z12 = 0.0; var z13 = 0.0;
  {{
    var Y0 = 0.0; var Y1 = 0.0;
    if (p.x + 1 < sz.x) {{ let q = h4({Y42}, p + vec2i(1, 0)); let wq = h10(q, z25); Y0 += wq * (q.a7 - c.a7); Y1 += wq; }}
    if (p.x > 0) {{ let q = h4({Y42}, p - vec2i(1, 0)); let wq = h10(q, z25); Y0 += wq * (c.a7 - q.a7); Y1 += wq; }}
    z12 = select(0.0, Y0 / Y1 / z25, Y1 > 1e-6);
    Y0 = 0.0; Y1 = 0.0;
    if (p.y + 1 < sz.y) {{ let q = h4({Y42}, p + vec2i(0, 1)); let wq = h10(q, z25); Y0 += wq * (q.a8 - c.a8); Y1 += wq; }}
    if (p.y > 0) {{ let q = h4({Y42}, p - vec2i(0, 1)); let wq = h10(q, z25); Y0 += wq * (c.a8 - q.a8); Y1 += wq; }}
    z13 = select(0.0, Y0 / Y1 / z25, Y1 > 1e-6);
  }}
  let v = h11(c) - 0.5 * (z25 * z25 - 1.0) / 12.0 * (z12 + z13);
  return vec4f(v, c.a7, c.a8, w);
}}
''')
    for l in range(Y42 - 1, Y44 - 1, -1):
        pl = l + 1
        a(_s6(l, lambda q, pl=pl: f'F{pl}[({q}).y - Y44{pl}.y][({q}).x - Y44{pl}.x]'))
    a(_entry('p2', R, R, f'(h1({Y44}).x + {R - 1}) / {R}'))
    a(f'  Y44{Y44} = WG * {R}; HI{Y44} = min(Y44{Y44} + {R}, h1({Y44}));\n')
    for l in range(Y44, Y42):
        n = l + 1
        a(f'  Y44{n} = max(vec2i(h23(Y44{l}.x - 1, 2), h23(Y44{l}.y - 1, 2)) - 1, vec2i(0));\n')
        a(f'  HI{n} = min(vec2i(h23(HI{l}.x - 2, 2), h23(HI{l}.y - 2, 2)) + 3, h1({n}));\n')
    for l in range(Y42, Y44 - 1, -1):
        fn = 'h22' if l == Y42 else f'h21_{l}'
        a(f'  {{\n    let Y17 = HI{l} - Y44{l};\n'
          f'    for (var k = Y16; k < Y17.x * Y17.y; k += {R * R}) {{\n'
          f'      let p = Y44{l} + vec2i(k % Y17.x, k / Y17.x);\n'
          f'      let v = {fn}(p);\n')
        if l > Y44:
            a(f'      F{l}[p.y - Y44{l}.y][p.x - Y44{l}.x] = v;\n')
        else:
            a(f'      bB[u.k4[{Y44 - 3}].z + Y14 * u.k1 + p.y * h1({Y44}).x + p.x] = v;\n')
        a('    }\n  }\n')
        if l > Y44:
            a('  workgroupBarrier();\n')
    a('}\n')
    return ''.join(L)


def _s4(Y43):
    l, pl = Y43, Y43 + 1
    _ix = lambda k4, q: f'(u.k4[{k4 - 3}].z + Y14 * u.k1 + ({q}).y * h1({k4}).x + ({q}).x)'  # noqa: E731
    z25 = _f(1 << l)
    z26 = _f(0.5 * (1 << l) * (1 << l))
    return ('var<workgroup> Z: array<vec4f, 64>;\n'
            'fn h25(q: vec2i) -> vec4f { let t = q - (WG * 4 - 2); return Z[t.y * 8 + t.x]; }\n'
            + _s6(l, lambda q: f'h25({q})').replace(f'h21_{l}', 'h24')
            + 'var<workgroup> S: array<array<vec4f, 10>, 10>;\n'
            + _entry('p3', 8, 8, f'(h1({Y43}).x + 7) / 8')
            + f'''  {{ let t = clamp(WG * 4 - 2 + Y15, vec2i(0), h1({pl}) - 1); Z[Y16] = bB[{_ix(pl, 't')}]; }}
  workgroupBarrier();
  let CG = h1({Y43});
  let o = WG * 8 - 1;
  for (var k = Y16; k < 100; k += 64) {{
    let q = o + vec2i(k % 10, k / 10);
    var v = vec4f(0.0);
    if (all(q >= vec2i(0)) && all(q < CG)) {{ v = h24(q); }}
    S[k / 10][k % 10] = v;
  }}
  workgroupBarrier();
  let q = WG * 8 + Y15;
  if (any(q >= CG)) {{ return; }}
  let s = Y15 + 1;
  let f = S[s.y][s.x];
  var a = S[s.y][s.x + 1]; var b = S[s.y][s.x - 1];
  var Y1 = a.w + b.w;
  let z12 = select(0.0, (a.w * (a.y - f.y) + b.w * (f.y - b.y)) / Y1 / {z25}, Y1 > 1e-6);
  a = S[s.y + 1][s.x]; b = S[s.y - 1][s.x];
  Y1 = a.w + b.w;
  let z13 = select(0.0, (a.w * (a.z - f.z) + b.w * (f.z - b.z)) / Y1 / {z25}, Y1 > 1e-6);
  bB[{_ix(l, 'q')}] = vec4f(f.w * f.x, f.w * {z25} * f.y, f.w * {z25} * f.z, f.w);
  bB[u.k3 + Y14 * u.k2 + q.y * CG.x + q.x] = vec4f(f.w * {z26} * vec2f(z12, z13), 0.0, 0.0);
}}
''')


def _s5(Y43, k0, tx, ty, bh, r):
    T = 'f32' if k0 == 1 else f'vec{k0}f'
    name = f'p{4 + k0}'
    A = lambda k, q: f'bB[o3 + {k} * u.k1 + {q}]'  # noqa: E731
    B = lambda k, q: f'bB[u.k3 + {k} * u.k2 + {q}]'  # noqa: E731
    L = [f'@compute @workgroup_size({tx}, {ty})\nfn {name}(@builtin(workgroup_id) Y10: vec3u, '
         '@builtin(local_invocation_id) Y11: vec3u) {\n']
    a = L.append
    a(f'''  let t = vec2i(Y11.xy);
  let Y2 = vec2i(Y10.xy) * vec2i({tx}, {bh});
  let sz = h1({Y43});
  let gw = sz.x;
  let o3 = u.k4[{Y43 - 3}].z;
  let wh = u.Y13.x * u.Y13.y;
  let ux = (f32(Y2.x + t.x) + 0.5) * 0.125 - 0.5;
  let Y3 = floor(ux);
  let x0 = clamp(i32(Y3), 0, sz.x - 1); let x1 = clamp(i32(Y3) + 1, 0, sz.x - 1);
  var Y5 = ux - Y3;
  if (ux < 0.0) {{ Y5 = 0.0; }} else if (ux > f32(sz.x - 1)) {{ Y5 = 1.0; }}
  let z5 = vec2f(1.0 - Y5, Y5);
  let dx = vec2f(ux - f32(x0), ux - f32(x1));
  let ex = ux - clamp(ux, 0.0, f32(sz.x - 1));
  let Y7 = Y5 * (1.0 - Y5) + ex * ex;
  let Y9 = Y2.y + max(t.y * {r} - {r // 2}, 0);
  let uy = (f32(Y9) + 0.5) * 0.125 - 0.5;
  let Y4 = floor(uy);
  let y0 = clamp(i32(Y4), 0, sz.y - 1); let y1 = clamp(i32(Y4) + 1, 0, sz.y - 1);
  let i00 = y0 * gw + x0; let i01 = y0 * gw + x1; let i10 = y1 * gw + x0; let i11 = y1 * gw + x1;
''')
    for k in range(k0):
        a(f'  let a{k}0 = {A(k, "i00")}; let a{k}1 = {A(k, "i01")}; let a{k}2 = {A(k, "i10")}; let a{k}3 = {A(k, "i11")};\n')
        a(f'  let b{k}0 = {B(k, "i00")}; let b{k}1 = {B(k, "i01")}; let b{k}2 = {B(k, "i10")}; let b{k}3 = {B(k, "i11")};\n')
    for k in range(k0):
        a(f'  let C{k} = vec2f(dot(z5, vec2f(a{k}0.x, a{k}1.x) + vec2f(a{k}0.y, a{k}1.y) * dx + vec2f(b{k}0.x, b{k}1.x) * Y7),\n'
          f'                 dot(z5, vec2f(a{k}2.x, a{k}3.x) + vec2f(a{k}2.y, a{k}3.y) * dx + vec2f(b{k}2.x, b{k}3.x) * Y7));\n')
        a(f'  let D{k} = vec2f(dot(z5, vec2f(a{k}0.z, a{k}1.z)), dot(z5, vec2f(a{k}2.z, a{k}3.z)));\n')
        a(f'  let E{k} = vec2f(dot(z5, vec2f(b{k}0.y, b{k}1.y)), dot(z5, vec2f(b{k}2.y, b{k}3.y)));\n')
        a(f'  let W{k} = vec2f(dot(z5, vec2f(a{k}0.w, a{k}1.w)), dot(z5, vec2f(a{k}2.w, a{k}3.w)));\n')
    M = [f'    let vy = (f32(p.y) + 0.5) * 0.125 - 0.5;\n'
         '    var Y6 = vy - floor(vy);\n'
         '    if (vy < 0.0) { Y6 = 0.0; } else if (vy > f32(sz.y - 1)) { Y6 = 1.0; }\n'
         '    let z6 = vec2f(1.0 - Y6, Y6);\n'
         '    let dy = vec2f(vy - f32(y0), vy - f32(y1));\n'
         '    let ey = vy - clamp(vy, 0.0, f32(sz.y - 1));\n'
         '    let Y8 = Y6 * (1.0 - Y6) + ey * ey;\n'
         f'    var o: {T};\n']
    for k in range(k0):
        sub = '' if k0 == 1 else f'[{k}]'
        M.append(f'    {{ let z19 = dot(z6, W{k});\n'
                 f'      let d = dot(z6, C{k} + D{k} * dy + E{k} * Y8) / max(z19, 1e-9) - z33{sub};\n'
                 f'      o{sub} = z33{sub} + z19 * clamp(d, -u.k9, u.k9) * h9(abs(d), u.k8); }}\n')
    M.append('    Y19[i] = o;\n' if k0 == 1 else '    Y19[i] = o.x; Y19[wh + i] = o.y;\n')
    s = ''.join(M)
    load = (lambda i: f'Y18[{i}]') if k0 == 1 else (lambda i: f'vec2f(Y18[{i}], Y18[wh + {i}])')
    a(f'  if (all(Y2 + vec2i({tx - 1}, {bh - 1}) < u.Y13)) {{\n')
    for o in ('', f'{r // 2} + '):
        if o:
            a(f'    if (t.y > 0 && t.y < {ty - 1}) {{\n')
        n = r // 2 if o else 0
        for j in range(r // 2):
            a(f'    let q{n + j} = (Y9 + {o}{j}) * u.Y13.x + Y2.x + t.x; let r{n + j}: {T} = {load(f"q{n + j}")};\n')
        for j in range(r // 2):
            a(f'    {{ let p = vec2i(Y2.x + t.x, Y9 + {o}{j}); let i = q{n + j}; let z33 = r{n + j};\n' + s + '    }\n')
        if o:
            a('    }\n')
    a('    return;\n  }\n')
    for o in ('', f'{r // 2} + '):
        if o:
            a(f'  if (t.y > 0 && t.y < {ty - 1}) {{\n')
        a(f'  for (var j = 0; j < {r // 2}; j++) {{\n    let p = vec2i(Y2.x + t.x, Y9 + {o}j);\n'
          '    if (any(p >= u.Y13)) { continue; }\n    let i = p.y * u.Y13.x + p.x;\n'
          f'    let z33: {T} = {load("i")};\n' + s + '  }\n')
        if o:
            a('  }\n')
    a('}\n')
    return ''.join(L)


def _s8(gen, k0):
    K = gen.kernels
    p = K.plan(256, 256, k0, 1.0)[0][-1]
    (tx, ty), (bw, bh) = p['threads'], p['block']
    r = bh // (ty - 1)
    if (bw, bh, r) != (tx, (ty - 1) * r, 1 << K.STOP):
        raise ValueError(f"the page has no form of the player's Deband plan {p['threads']} {p['block']}")
    return tx, ty, bh, r


def wgsl(gen):
    K = gen.kernels
    return (_T0 + _T1 + _s1(K.TOP) + _s2() + _s3(K.TOP, K.LO) + _s4(K.STOP)
            + _s5(K.STOP, 1, *_s8(gen, 1)) + _s5(K.STOP, 2, *_s8(gen, 2)))


def presets(gen):
    """{'<preset>-<bits>': the preset's values, in the order the script's uniform holds them}."""
    out = {}
    for preset in gen.PRESETS:
        for bits in BITS:
            p = gen.shader.resolve(gen.shader.preset_params(preset), bits)
            out[f'{preset}-{bits}'] = [float(x) for x in (*p['p0'], *p['p1'], *p['p4'], p['p2'][1], p['p2'][2],
                                                          p['p2'][0], p['p3'])]
    return out


HOST = r'''
globalThis.LuxAcrisDeband = (() => {
  const WGSL = `@WGSL@`;
  const Y42 = @Y42@, Y43 = @Y43@, Y44 = @Y44@;
  const Y48 = @Y48@;
  const PRESETS = @PRESETS@;
  function Y20(w, h) {
    const s = 1 << Y42, wp = Math.ceil(w / s) * s, hp = Math.ceil(h / s) * s;
    const k4 = [];
    let n = 0;
    for (let l = Y43; l <= Y42; l++) { k4.push([wp >> l, hp >> l, n]); n += (wp >> l) * (hp >> l); }
    const k2 = k4[0][0] * k4[0][1];
    return {w, h, wp, hp, k4, k1: n, k2};
  }
  function Y21(g, k0, Y33) {
    const b = new ArrayBuffer(176), i = new Int32Array(b), f = new Float32Array(b);
    i[0] = g.w; i[1] = g.h; i[2] = k0; i[3] = g.k1; i[4] = g.k2; i[5] = k0 * g.k1;
    g.k4.forEach((v, k) => { i[8 + 4 * k] = v[0]; i[9 + 4 * k] = v[1]; i[10 + 4 * k] = v[2]; });
    f.set(Y33.slice(0, 10), 32);
    return b;
  }
  function Y22(g, k0) {
    const k4 = l => g.k4[l - Y43];
    return [
      ['p0', g.wp / 32 * k0, g.hp / 32],
      ['p1', g.wp / 256 * k0, g.hp / 256],
      ['p2', Math.ceil(k4(Y44)[0] / 16) * k0, Math.ceil(k4(Y44)[1] / 16)],
      ['p3', Math.ceil(k4(Y43)[0] / 8) * k0, Math.ceil(k4(Y43)[1] / 8)],
      [k0 === 1 ? 'p5' : 'p6', Math.ceil(g.w / Y48[k0 - 1][0]), Math.ceil(g.h / Y48[k0 - 1][1])],
    ];
  }
  const Y41 = ['p0', 'p1', 'p2', 'p3', 'p5', 'p6'];
  let Y23 = new WeakMap();
  function Y24(device) {
    let p = Y23.get(device);
    if (p) return p;
    const module = device.createShaderModule({code: WGSL});
    const buffer = type => ({buffer: {type}});
    const layout = device.createBindGroupLayout({entries: [
      {binding: 0, visibility: GPUShaderStage.COMPUTE, ...buffer('uniform')},
      {binding: 1, visibility: GPUShaderStage.COMPUTE, ...buffer('storage')},
      {binding: 2, visibility: GPUShaderStage.COMPUTE, ...buffer('storage')},
      {binding: 3, visibility: GPUShaderStage.COMPUTE, ...buffer('read-only-storage')},
      {binding: 4, visibility: GPUShaderStage.COMPUTE, ...buffer('storage')}]});
    const pipelineLayout = device.createPipelineLayout({bindGroupLayouts: [layout]});
    const Y30 = Promise.all(Y41.map(entryPoint =>
      device.createComputePipelineAsync({layout: pipelineLayout, compute: {module, entryPoint}})));
    p = {module, layout, Y40: Y30.then(Y31 => Object.fromEntries(Y41.map((e, k) => [e, Y31[k]])))};
    Y23.set(device, p);
    return p;
  }
  async function create(device, Y46, preset, bits) {
    const Y33 = PRESETS[`${preset}-${bits}`] || PRESETS[`${preset}-8`];
    const Y25 = Y24(device);
    const Y26 = await Y25.Y40;
    const Y27 = Y46.map(Y45 => ({Y45, g: Y20(Y45.width, Y45.height)}));
    const bA = Math.max(...Y27.map(r => 3 * r.Y45.components * r.g.k1));
    const bB = Math.max(...Y27.map(r => r.Y45.components * (r.g.k1 + r.g.k2)));
    const storage = GPUBufferUsage.STORAGE;
    const bufA = device.createBuffer({size: bA * 16, usage: storage});
    const bufB = device.createBuffer({size: bB * 16, usage: storage});
    const Y28 = [bufA, bufB];
    for (const r of Y27) {
      r.uniform = device.createBuffer({size: 176, usage: GPUBufferUsage.UNIFORM | GPUBufferUsage.COPY_DST});
      device.queue.writeBuffer(r.uniform, 0, Y21(r.g, r.Y45.components, Y33));
      Y28.push(r.uniform);
      r.Y32 = Y22(r.g, r.Y45.components);
    }
    const Y29 = new Map();
    function Y47(r, Y34, Y35) {
      const Y38 = Y34.label + '>' + Y35.label;
      let g = Y29.get(Y38);
      if (!g) {
        g = device.createBindGroup({layout: Y25.layout, entries: [
          {binding: 0, resource: {buffer: r.uniform}}, {binding: 1, resource: {buffer: bufA}},
          {binding: 2, resource: {buffer: bufB}}, {binding: 3, resource: {buffer: Y34}},
          {binding: 4, resource: {buffer: Y35}}]});
        Y29.set(Y38, g);
      }
      return g;
    }
    return {
      encode(pass, Y36, Y37) {
        for (const r of Y27) {
          pass.setBindGroup(0, Y47(r, Y36[r.Y45.index], Y37[r.Y45.index]));
          for (const [Y39, x, y] of r.Y32) { pass.setPipeline(Y26[Y39]); pass.dispatchWorkgroups(x, y); }
        }
      },
      destroy() { Y28.forEach(b => b.destroy()); Y29.clear(); },
    };
  }
  return {create, presets: Object.keys(PRESETS), warm: device => Y24(device).Y40};
})();
'''


def script(gen):
    """The text of edge-extension/processing/deband.js."""
    K = gen.kernels
    host = (HOST.replace('@Y42@', str(K.TOP)).replace('@Y43@', str(K.STOP)).replace('@Y44@', str(K.LO))
            .replace('@Y48@', json.dumps([[tx, bh] for tx, ty, bh, r in (_s8(gen, 1), _s8(gen, 2))]))
            .replace('@PRESETS@', json.dumps(presets(gen))))
    return HEADER + host.replace('@WGSL@', wgsl(gen))
