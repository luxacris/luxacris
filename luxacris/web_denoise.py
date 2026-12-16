# SPDX-License-Identifier: GPL-3.0-only
# Copyright 2026 The Lux Acris authors
"""The Denoise WGSL for the browser (edge-extension/processing/denoise.js).

`script(gen)` returns that file's text; `gen` is the player's Denoise generator (the GPL driver
luxacris.browser_shaders finds it through luxacris.plugin_shaders.REGISTRY), so this module imports
nothing else. The script carries no comments: its header is the licence and copyright.
"""
import json

HEADER = '// SPDX-' 'License-Identifier: GPL-3.0-only\n// Copyright 2026 The Lux Acris authors\n'
BITS = (8, 10, 12)
L9 = ((False, True), (False, False), (True, False))

_U = '''struct U { z: vec2i, s: i32, f: f32, l: f32, k: f32, m: f32 }
@group(0) @binding(0) var<uniform> u: U;
'''

_X = '''@group(0) @binding(4) var<storage, read> x0: array<f32>;
fn l0(q: vec2i, c: i32) -> f32 { return x0[c * u.z.x * u.z.y + q.y * u.z.x + q.x] / u.m; }
'''

_X1 = '''@group(0) @binding(5) var<storage, read_write> x1: array<f32>;
fn l1(p: vec2i, c: i32, v: f32) {
  x1[c * u.z.x * u.z.y + p.y * u.z.x + p.x] = bitcast<f32>((bitcast<u32>(v) + 0x1000u) & 0xFFFFE000u) * u.k * u.m;
}
'''

_E = '@compute @workgroup_size(@W@) fn p0(@builtin(workgroup_id) z9: vec3u, @builtin(local_invocation_index) t: u32) {\n'

_P1 = '''@compute @workgroup_size(@N2@) fn p0(@builtin(local_invocation_index) t: u32) {
  for (var i = t; i < @NH@u; i += @N2@u) { a0[i] = 0u; }
  for (var i = t; i < @NS@u; i += @N2@u) { b0[i] = 0u; }
  if (t < @N3@u) { c0[t] = 0u; }
}
'''

_G = '''const M8 = array<f32, 64>(@M8@);
var<workgroup> x8: array<array<f32, 64>, @N@>;
var<workgroup> x9: array<array<f32, 64>, @N@>;
var<workgroup> r9: array<array<f32, 4>, @N@>;
fn g2(k: u32) -> bool {
  if (k < 32u) { return ((@M1@u >> k) & 1u) != 0u; }
  return ((@M2@u >> (k - 32u)) & 1u) != 0u;
}
fn g1(o9: vec2i, t: u32) {
  let i = i32(t >> 3u);
  let j = i32(t & 7u);
  for (var c = 0; c < @N@; c++) { x8[c][t] = l0(o9 + vec2i(j, i), c); }
  workgroupBarrier();
  if (t < @N@u) {
    var s = 0.0;
    var sx = 0.0;
    var sy = 0.0;
    for (var k = 0u; k < 64u; k++) {
      let v = x8[t][k];
      s += v;
      sx += v * (f32(k & 7u) - 3.5);
      sy += v * (f32(k >> 3u) - 3.5);
    }
    r9[t][0] = s / 64.0;
    r9[t][1] = sx / 336.0;
    r9[t][2] = sy / 336.0;
  }
  workgroupBarrier();
  for (var c = 0; c < @N@; c++) { x8[c][t] -= r9[c][0] + r9[c][1] * (f32(j) - 3.5) + r9[c][2] * (f32(i) - 3.5); }
  workgroupBarrier();
  for (var c = 0; c < @N@; c++) {
    var s = 0.0;
    for (var q = 0; q < 8; q++) { s += x8[c][i * 8 + q] * M8[j * 8 + q]; }
    x9[c][t] = s;
  }
  workgroupBarrier();
  for (var c = 0; c < @N@; c++) {
    var s = 0.0;
    for (var q = 0; q < 8; q++) { s += M8[i * 8 + q] * x9[c][q * 8 + j]; }
    x8[c][t] = s;
  }
  workgroupBarrier();
  if (t < @N@u) {
    var e = 0.0;
    for (var k = 0u; k < 64u; k++) { if (g2(k)) { e += x8[t][k] * x8[t][k]; } }
    r9[t][3] = e;
  }
  workgroupBarrier();
}
fn g3(e: f32, m: f32) -> bool { return e >= @E0@@L1@; }
fn g4(e: f32) -> f32 { return (log2(max(e, 1e-12) / @N1@) - (@H1@)) / @H2@; }
'''

_P2 = '''  let g = vec2i(z9.xy);
  g1(g * u.s, t);
  if (t < @N@u) {
    let e = r9[t][3];
    if (g3(e, r9[t][0])) {
      let h7 = clamp(i32(floor(g4(e))), 0, @H9@);
      atomicAdd(&a0[t * @H0@u + u32(h7)], 1u);
    }
  }
}
'''

_P3 = '''var<workgroup> h0: array<u32, @NG@>;
fn g5(b7: u32) -> f32 {
  var n7 = 0u;
  let b6 = b7 / 8u;
  for (var i = 0u; i < @G8@u; i++) { n7 += h0[b6 + i]; }
  let y7 = @Q@ * f32(n7);
  var m7 = 0u;
  for (var j = 0u; j < @G8@u; j++) {
    let p = h0[b6 + j];
    if (n7 > 0u && f32(m7 + p) >= y7) {
      for (var i = j * 8u; i < (j + 1u) * 8u; i++) {
        let n = a0[b7 + i];
        if (f32(m7 + n) >= y7) { return f32(i) + (y7 - f32(m7)) / f32(max(n, 1u)); }
        m7 += n;
      }
      return -1.0;
    }
    m7 += p;
  }
  return -1.0;
}
var<workgroup> s9: array<u32, @N@>;
'''

_Q3 = '''  let g = vec2i(z9.xy);
  if (t < @NG@u) { h0[t] = @HS@; }
  g1(g * u.s, t);
  if (t < @N@u) {
    let e = r9[t][3];
    s9[t] = select(0u, 1u, g3(e, r9[t][0]) && g4(e) <= g5(t * @H0@u));
  }
  workgroupBarrier();
  for (var c = 0; c < @N@; c++) {
    let v = x8[c][t];
    let q = u32(floor(min(v * v, @C0@) * u.f + 0.5));
    if (s9[c] != 0u) { atomicAdd(&b0[u32(c) * 64u + t], q); }
  }
  if (t < @N@u && s9[t] != 0u) { atomicAdd(&c0[t], 1u); }
}
'''

_V1 = '''  for (var i = t; i < @NT@u; i += @N2@u) {
    let c = i / 64u;
    let uv = i % 64u;
    let n = f32(c0[c]);
    let s = sqrt(f32(b0[i]) / (u.f * max(n, 1.0)));
    w0[i] = s / select(1.0, @B1@, (uv >> 3u) + (uv & 7u) >= 2u);
  }
'''

_V2 = '''  for (var i = t; i < @NT@u; i += @N2@u) {
    let c = i / 64u;
    w0[i] = f32(b0[i]) / (u.f * max(f32(c0[c]), 1.0));
  }
  workgroupBarrier();
  if (t < @N@u) {
    var a = 0.0;
    var b = 0.0;
    for (var uv = 0u; uv < 64u; uv++) {
      if ((uv >> 3u) + (uv & 7u) >= 2u) {
        let x = w0[t * 64u + uv];
        a += x;
        b += x * x;
      }
    }
    let m = clamp(a * a / max(b, 1e-30), 1.0, 64.0);
    let j = min(i32(m), 63);
    w4[t] = W5[j - 1] + (m - f32(j)) * (W5[j] - W5[j - 1]);
  }
  workgroupBarrier();
  for (var i = t; i < @NT@u; i += @N2@u) {
    let c = i / 64u;
    let uv = i % 64u;
    w0[i] = sqrt(w0[i]) / select(1.0, w4[c], (uv >> 3u) + (uv & 7u) >= 2u);
  }
'''

_P4 = '''const T = @T@;
const TI = @TI@;
const TW = @TW@;
var<workgroup> w0: array<f32, @NT@>;
var<workgroup> w1: array<array<f32, @TI2@>, @N@>;
var<workgroup> m0: array<atomic<u32>, 8>;
var<workgroup> m1: array<f32, @N@>;
var<workgroup> w2: array<array<atomic<i32>, @N6@>, @N@>;
var<workgroup> w3: array<array<f32, @TW2@>, @N@>;
fn m9(q0: vec2i) -> vec2i {
  let q = abs(q0);
  return max(min(q, 2 * (u.z - 1) - q), vec2i(0));
}
fn f9(c: i32, lp: vec2i) -> f32 {
  var ws = 0.0;
  for (var a = 0; a < 8; a++) {
    for (var b = 0; b < 8; b++) { ws += w3[c][(lp.y + 7 - a) * TW + lp.x + 7 - b]; }
  }
  let u9 = f32(atomicLoad(&w2[c][(lp.y + 7) * TW + lp.x + 7])) / (@F3@ * ws);
  let v = w1[c][(lp.y + 7) * TI + lp.x + 7];
  return (u9 + @KP@ * (v - u9)) / u.k;
}
'''

_Q4 = '''  if (t < 8u) { atomicStore(&m0[t], 0u); }
  let t0 = vec2i(z9.xy) * T;
@V3@  for (var i = t; i < @TI2@u; i += @N2@u) {
    let q = m9(t0 - 7 + vec2i(i32(i % @TI@u), i32(i / @TI@u)));
    for (var c = 0; c < @N@; c++) { w1[c][i] = l0(q, c); }
  }
  for (var i = t; i < @N6@u; i += @N2@u) {
    for (var c = 0; c < @N@; c++) { atomicStore(&w2[c][i], 0); }
  }
  workgroupBarrier();
  if (t < @N@u) {
    let o = t * 64u;
    let s = 0.5 * (w0[o + 9u] + 0.5 * (w0[o + 2u] + w0[o + 16u]));
    w0[o + 1u] = s;
    w0[o + 8u] = s;
    w0[o] = 0.0;
  }
  workgroupBarrier();
  for (var i = t; i < @NT@u; i += @N2@u) { w0[i] = @V4@; }
  workgroupBarrier();
  var d6 = 0u;
  for (var i = t; i < @TI2@u; i += @N2@u) {
    for (var c = 0; c < @N@; c++) { d6 |= bitcast<u32>(w1[c][i]) ^ bitcast<u32>(w1[c][0]); }
  }
  if (d6 != 0u) { atomicOr(&m0[t % 8u], 1u); }
  workgroupBarrier();
  let m4 = (@M0@) == 0u;
  for (var jb = t; jb < @NW@u; jb += @N2@u) {
    let c = i32(jb / @TW2@u);
    let wi = i32(jb % @TW2@u);
    let ox = wi % TW - 7;
    let oy = wi / TW - 7;
    if (m4 && max(ox, oy) > 0) { continue; }
    if (t0.x + ox >= u.z.x || t0.y + oy >= u.z.y) {
      w3[c][wi] = 0.0;
      continue;
    }
    let ib = (oy + 7) * TI + ox + 7;
@BD@  }
  workgroupBarrier();
  if (m4 && t < @N@u) { m1[t] = f9(i32(t), vec2i(0)); }
  workgroupBarrier();
  for (var i = t; i < @T2@u; i += @N2@u) {
    let k = i32(i);
    let lp = vec2i(k % T, k / T);
    let p = t0 + lp;
    if (any(p >= u.z)) { continue; }
@ST@  }
}
'''

_J = '''
globalThis.LuxAcrisDenoise = (() => {
  const D = `@D@`;
  const P = @P@;
  const Q = @Q@;
  const G = @G@;
  const K = @K@, L = @L@;
  const B = @B@, M0 = @M0@, F1 = @F1@, C0 = @C0@, H0 = @H0@, Z = @Z@;
  const Y23 = new WeakMap();
  function Y0(device, k) {
    let p = Y23.get(device);
    if (!p) {
      const buffer = type => ({buffer: {type}});
      const layout = device.createBindGroupLayout({entries: ['uniform', 'storage', 'storage', 'storage',
        'read-only-storage', 'storage'].map((type, binding) => ({binding, visibility: GPUShaderStage.COMPUTE,
        ...buffer(type)}))});
      p = {layout, pipelineLayout: device.createPipelineLayout({bindGroupLayouts: [layout]}), Y8: []};
      Y23.set(device, p);
    }
    if (!p.Y8[k]) {
      const Y6 = code => device.createComputePipelineAsync({layout: p.pipelineLayout,
        compute: {module: device.createShaderModule({code: code.replace('@BD@', D)}), entryPoint: 'p0'}});
      const Y1 = Object.entries(P).flatMap(([n, [a, b, c]]) =>
        [[n, 0, a], [n, 1, b], [n, 2, c], ...Object.entries(Q[k][n]).map(([e, f]) => [n, e, f])]);
      p.Y8[k] = Promise.all(Y1.map(([, , code]) => Y6(code))).then(Y2 => {
        const Y7 = {};
        Y1.forEach(([n, e], i) => { (Y7[n] ||= {})[e] = Y2[i]; });
        return Y7;
      });
    }
    return p;
  }
  function available(gpu, video) {
    return video.width < Z[0] || video.height < Z[1] ? 'too-small' : null;
  }
  async function create(device, Y46, preset, bits) {
    if (!(preset in Q[0].Y) || !(bits in K)) throw Object.assign(new Error('unsupported'), {reason: 'unsupported'});
    const k = G.findIndex(([s, n]) => s <= device.limits.maxComputeWorkgroupStorageSize &&
      n <= device.limits.maxComputeInvocationsPerWorkgroup);
    if (k < 0) throw Object.assign(new Error('gpu-error'), {reason: 'gpu-error'});
    const Y25 = Y0(device, k);
    const Y26 = await Y25.Y8[k];
    const storage = GPUBufferUsage.STORAGE;
    const Y28 = [];
    const Y27 = Y46.map(Y45 => {
      const n = Y45.components === 1 ? 'Y' : 'C', [nc, T] = G[k][2][n];
      const w = Y45.width, h = Y45.height, bw = Math.floor(w / B), bh = Math.floor(h / B);
      let s = 1;
      while (Math.ceil(bw / s) * Math.ceil(bh / s) > M0) s++;
      const gx = Math.ceil(bw / s), gy = Math.ceil(bh / s);
      let f = F1;
      while (gx * gy * C0 * f > 0xFFFFFFFF) f /= 2;
      const ub = new ArrayBuffer(32), ui = new Int32Array(ub), uf = new Float32Array(ub);
      ui.set([w, h, B * s]);
      uf.set([f, L[bits], K[bits], 2 ** (bits - 8)], 3);
      const uniform = device.createBuffer({size: 32, usage: GPUBufferUsage.UNIFORM | GPUBufferUsage.COPY_DST});
      device.queue.writeBuffer(uniform, 0, ub);
      const Y3 = [nc * H0, nc * 64, Math.max(nc, 2)].map(e => device.createBuffer({size: 4 * e, usage: storage}));
      Y28.push(uniform, ...Y3);
      return {Y45, Y3, uniform, Y4: [Y26[n][0], Y26[n][1], Y26[n][2], Y26[n][preset]],
        Y5: [[1, 1], [gx, gy], [gx, gy], [Math.ceil(w / T), Math.ceil(h / T)]]};
    });
    const Y29 = new Map();
    function Y47(r, Y34, Y35) {
      const Y38 = r.Y45.index + ':' + Y34.label + '>' + Y35.label;
      let g = Y29.get(Y38);
      if (!g) {
        g = device.createBindGroup({layout: Y25.layout, entries: [r.uniform, ...r.Y3, Y34, Y35]
          .map((b, binding) => ({binding, resource: {buffer: b}}))});
        Y29.set(Y38, g);
      }
      return g;
    }
    return {
      encode(pass, Y36, Y37) {
        for (const r of Y27) {
          pass.setBindGroup(0, Y47(r, Y36[r.Y45.index], Y37[r.Y45.index]));
          r.Y4.forEach((Y39, e) => { pass.setPipeline(Y39); pass.dispatchWorkgroups(...r.Y5[e]); });
        }
      },
      destroy() { Y28.forEach(b => b.destroy()); Y29.clear(); },
    };
  }
  return {create, available, presets: Object.keys(Q[0].Y)};
})();
'''


def _r(x, **k):
    for a, b in k.items():
        x = x.replace(f'@{a}@', str(b))
    return x


def _js(v):
    if isinstance(v, dict):
        return '{' + ', '.join(f'{a}: {_js(b)}' for a, b in v.items()) + '}'
    if isinstance(v, list):
        return '[' + ', '.join(_js(b) for b in v) + ']'
    if '`' in v or '${' in v or '\\' in v:
        raise ValueError(v[:80])
    return '`' + v + '`'


def _h(a):
    return ''.join(f'@group(0) @binding({i + 1}) var<storage, read_write> {n}: array<{"atomic<u32>" if x else "u32"}>;\n'
                   for i, (n, x) in enumerate(zip(('a0', 'b0', 'c0'), a)))


def _bd(gen):
    f, B = gen._f, gen.B
    w8 = [[f'p{i}{j}' for j in range(B)] for i in range(B)]
    r8 = [[f'q{i}{v}' for v in range(B)] for i in range(B)]
    c8 = [[f'c{a}{v}' for v in range(B)] for a in range(B)]
    out = [f'var {n}: f32;' for g in (w8, r8, c8) for x in g for n in x]
    out += [f'var {n}{i}: f32;' for n in 'eo' for i in range(4)]
    out += [f'p{i}{j} = w1[c][ib + {i} * TI + {j}];' for i in range(B) for j in range(B)]
    for i in range(B):
        out += gen._b2(w8[i], r8[i])
    for v in range(B):
        out += gen._b2([r8[i][v] for i in range(B)], [c8[a][v] for a in range(B)])
    out += ['let ot = c * 64;', 'var nz = 1.0;']
    for a in range(B):
        for v in range(B):
            if a or v:
                out.append(f'if (abs(c{a}{v}) > w0[ot + {a * 8 + v}]) {{ nz += 1.0; }} else {{ c{a}{v} = 0.0; }}')
    for a in range(B):
        out += gen._b3(c8[a], r8[a])
    for j in range(B):
        out += gen._b3([r8[a][j] for a in range(B)], [w8[i][j] for i in range(B)])
    out += ['let wt = 1.0 / nz;', 'w3[c][wi] = wt;', f'let sc = wt * {f(gen.F3)};']
    out += [f'atomicAdd(&w2[c][wi + {i} * TW + {j}], i32(round(p{i}{j} * sc)));' for i in range(B) for j in range(B)]
    return ''.join(f'    {x}\n' for x in out)


def _k(gen, nc, l1):
    f, B = gen._f, gen.B
    D = gen._b1()
    m = [sum(1 << i for i in range(a, a + 32) if gen._b4(i // B, i % B)) >> a for a in (0, 32)]
    g8 = gen.H0 // 8
    return dict(N=nc, NH=nc * gen.H0, NS=nc * 64, N3=max(nc, 2), H0=gen.H0, H9=gen.H0 - 1, G8=g8, NG=g8 * nc,
                HS=' + '.join(f'a0[t * 8u + {j}u]' for j in range(8)),
                M8=', '.join(f(D[a][n]) for a in range(B) for n in range(B)), M1=hex(m[0]), M2=hex(m[1]),
                E0=f(gen.E0), L1=f' || (m > {f(gen.L0[0])} && m < {f(gen.L0[1])})' if l1 else '', N1=f(gen.N1),
                H1=f(gen.H1), H2=f(gen.H2), Q=f(gen.Q), C0=f(gen.C0))


def _p(gen, nc, l1):
    k = _k(gen, nc, l1)
    e8 = _r(_E, W='8, 8')
    return [_h((0, 0, 0)) + _r(_P1, N2=gen.N2, **k),
            _r(_U + _h((1, 0, 0)) + _X + _G + e8 + _P2, **k),
            _r(_U + _h((0, 1, 1)) + _X + _G + _P3 + e8 + _Q3, **k)]


def _q(gen, nc, l1, s5, l5):
    f = gen._f
    k = _k(gen, nc, l1)
    T, ny = gen._c19(nc, s5, l5)
    TI, TW, n6 = gen._c20(T)
    n2 = 16 * ny
    d = {}
    for preset in ('medium', 'strong'):
        q = gen.PRESETS[preset]
        a, kp = float(q['p0']), float(q['p1'] if nc == 1 else q.get('p2', q['p1']))
        s2, d2 = float(q.get('p3' if nc == 1 else 'p4', 0.0)), bool(q.get('p5', False))
        v4 = 'sqrt(max(w0[i] * w0[i] - u.l, 0.0))'
        v4 = f'{f(a)} * ' + (f'select(max({v4}, {f(s2)}), 0.0, i % 64u == 0u)' if s2 else v4)
        w5 = (f'const W5 = array<f32, 64>({", ".join(f(x) for x in gen.T1)});\nvar<workgroup> w4: array<f32, {nc}>;\n'
              if d2 else '')
        st = ''.join(f'    if (m4) {{ l1(p, {c}, m1[{c}]); }} else {{ l1(p, {c}, f9({c}, lp)); }}\n' for c in range(nc))
        d[preset] = _r(_U + _h((0, 0, 0)) + _X + _X1 + w5 + _P4 + _r(_E, W=f'16, {ny}') + _Q4,
                       V3=_V2 if d2 else _V1, V4=v4, ST=st, KP=f(kp), F3=f(gen.F3), B1=f(gen.B1), T=T, TI=TI, TW=TW,
                       N6=n6, TI2=TI * TI, TW2=TW * TW, T2=T * T, NT=nc * 64, NW=nc * TW * TW, N2=n2,
                       M0=' | '.join(f'atomicLoad(&m0[{i}])' for i in range(8)), **k)
    return d


def _z(gen, nc, T):
    TI, TW, n6 = gen._c20(T)
    return sum(-(-4 * x // 16) * 16 for x in (64 * nc, nc * TI * TI, 8, nc, nc * n6, nc * TW * TW, nc))


def script(gen):
    """The text of edge-extension/processing/denoise.js."""
    p = {'Y': _p(gen, 1, True), 'C': _p(gen, 2, False)}
    q, g = [], []
    for s5, l5 in L9:
        q.append({'Y': _q(gen, 1, True, s5, l5), 'C': _q(gen, 2, False, s5, l5)})
        y, c = gen._c19(1, s5, l5), gen._c19(2, s5, l5)
        g.append([max(_z(gen, 1, y[0]), _z(gen, 2, c[0])), 16 * max(y[1], c[1]), {'Y': [1, y[0]], 'C': [2, c[0]]}])
    k = {b: float(gen._f(gen.code_scale(b))) for b in BITS}
    m = {b: float(gen._f((1.0 / (1 << (b - 8))) ** 2 / 12.0 + gen.F0 * gen.F0)) for b in BITS}
    z = [next(n for n in range(1, 4097) if gen.video_format({'w': n, 'h': 4096, 'pixelformat': 'yuv420p'}).supported),
         next(n for n in range(1, 4097) if gen.video_format({'w': 4096, 'h': n, 'pixelformat': 'yuv420p'}).supported)]
    return HEADER + _r(_J, D=_js(_bd(gen))[1:-1], P=_js(p), Q=_js(q), G=json.dumps(g),
                       K=json.dumps(k), L=json.dumps(m), B=gen.B, M0=gen.M0, F1=gen._f(gen.F1),
                       C0=gen._f(gen.C0), H0=gen.H0, Z=json.dumps(z))
