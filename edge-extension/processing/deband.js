// SPDX-License-Identifier: GPL-3.0-only
// Copyright 2026 The Lux Acris authors

globalThis.LuxAcrisDeband = (() => {
  const WGSL = `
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

fn h14(a: f32, b: f32, c: f32) -> f32 { return max(min(a, b), min(max(a, b), c)); }
fn h15(c0: Q0, c1: Q0, c2: Q0, c3: Q0, h: f32) -> Q0 {
  let z7 = (h * h - 1.0) / 12.0; let z8 = z7 + h * h * 0.25; let o = 0.5 * h;
  let m = (c0.a6 + c1.a6 + c2.a6 + c3.a6) * 0.25;
  let a7 = ((c1.a6 + c3.a6 - c0.a6 - c2.a6) * o * 0.25 + (c0.a7 + c1.a7 + c2.a7 + c3.a7) * 0.25 * z7) / z8;
  let a8 = ((c2.a6 + c3.a6 - c0.a6 - c1.a6) * o * 0.25 + (c0.a8 + c1.a8 + c2.a8 + c3.a8) * 0.25 * z7) / z8;
  var V = 0.0;
  { let r = c0.a6 - m - a7 * (-1.0 * o) - a8 * (-1.0 * o); let ex = c0.a7 - a7; let ey = c0.a8 - a8; V += c0.a9 + r * r + z7 * (ex * ex + ey * ey); }
  { let r = c1.a6 - m - a7 * (1.0 * o) - a8 * (-1.0 * o); let ex = c1.a7 - a7; let ey = c1.a8 - a8; V += c1.a9 + r * r + z7 * (ex * ex + ey * ey); }
  { let r = c2.a6 - m - a7 * (-1.0 * o) - a8 * (1.0 * o); let ex = c2.a7 - a7; let ey = c2.a8 - a8; V += c2.a9 + r * r + z7 * (ex * ex + ey * ey); }
  { let r = c3.a6 - m - a7 * (1.0 * o) - a8 * (1.0 * o); let ex = c3.a7 - a7; let ey = c3.a8 - a8; V += c3.a9 + r * r + z7 * (ex * ex + ey * ey); }
  let z9 = 4.0 * h * h;
  return Q0(z9, 0.0, 0.0, z8, 0.0, z8, m, a7, a8, V * 0.25);
}
fn h16(s: vec2i, h: f32) -> Q0 {
  let a = h13(s); let b = h13(s + vec2i(1, 0)); let c = h13(s + vec2i(0, 1)); let d = h13(s + vec2i(1, 1));
  let z27 = h * h;
  if (min(min(a.a0, b.a0), min(c.a0, d.a0)) >= z27) { return h15(a, b, c, d, h); }
  return h8(a, b, c, d, h);
}
fn h17(x: i32, y: i32, ey: i32, ry: i32) -> f32 {
  if (y > ey) { return 2.0 * h2(vec2i(x, ey)) - h2(vec2i(x, ry)); }
  return h2(vec2i(x, y));
}
fn h18(q0: vec2i) -> f32 {
  let e = u.Y13 - 1;
  let q = clamp(q0, vec2i(0), (u.Y13 + 255) / 256 * 256 - 1);
  if (all(q <= e)) { return h2(q); }
  let r = max(2 * e - q, vec2i(0));
  if (q.x > e.x) { return 2.0 * h17(e.x, q.y, e.y, r.y) - h17(r.x, q.y, e.y, r.y); }
  return h17(q.x, q.y, e.y, r.y);
}
@compute @workgroup_size(8, 8)
fn p0(@builtin(workgroup_id) Y10: vec3u, @builtin(local_invocation_id) Y11: vec3u, @builtin(local_invocation_index) Y12: u32) {
  h0(Y10, Y11, Y12, h1(3).x / 4);
  let t = Y15;
  let wg = WG;
  let li = Y16;
  let b = wg * 32 + t * 4 - 1;
  var v00: f32;
  var v01: f32;
  var v02: f32;
  var v03: f32;
  var v04: f32;
  var v05: f32;
  var v10: f32;
  var v11: f32;
  var v12: f32;
  var v13: f32;
  var v14: f32;
  var v15: f32;
  var v20: f32;
  var v21: f32;
  var v22: f32;
  var v23: f32;
  var v24: f32;
  var v25: f32;
  var v30: f32;
  var v31: f32;
  var v32: f32;
  var v33: f32;
  var v34: f32;
  var v35: f32;
  var v40: f32;
  var v41: f32;
  var v42: f32;
  var v43: f32;
  var v44: f32;
  var v45: f32;
  var v50: f32;
  var v51: f32;
  var v52: f32;
  var v53: f32;
  var v54: f32;
  var v55: f32;
  if (all(wg * 32 + 32 < u.Y13)) {
    v00 = h2(b + vec2i(0, 0));
    v01 = h2(b + vec2i(1, 0));
    v02 = h2(b + vec2i(2, 0));
    v03 = h2(b + vec2i(3, 0));
    v04 = h2(b + vec2i(4, 0));
    v05 = h2(b + vec2i(5, 0));
    v10 = h2(b + vec2i(0, 1));
    v11 = h2(b + vec2i(1, 1));
    v12 = h2(b + vec2i(2, 1));
    v13 = h2(b + vec2i(3, 1));
    v14 = h2(b + vec2i(4, 1));
    v15 = h2(b + vec2i(5, 1));
    v20 = h2(b + vec2i(0, 2));
    v21 = h2(b + vec2i(1, 2));
    v22 = h2(b + vec2i(2, 2));
    v23 = h2(b + vec2i(3, 2));
    v24 = h2(b + vec2i(4, 2));
    v25 = h2(b + vec2i(5, 2));
    v30 = h2(b + vec2i(0, 3));
    v31 = h2(b + vec2i(1, 3));
    v32 = h2(b + vec2i(2, 3));
    v33 = h2(b + vec2i(3, 3));
    v34 = h2(b + vec2i(4, 3));
    v35 = h2(b + vec2i(5, 3));
    v40 = h2(b + vec2i(0, 4));
    v41 = h2(b + vec2i(1, 4));
    v42 = h2(b + vec2i(2, 4));
    v43 = h2(b + vec2i(3, 4));
    v44 = h2(b + vec2i(4, 4));
    v45 = h2(b + vec2i(5, 4));
    v50 = h2(b + vec2i(0, 5));
    v51 = h2(b + vec2i(1, 5));
    v52 = h2(b + vec2i(2, 5));
    v53 = h2(b + vec2i(3, 5));
    v54 = h2(b + vec2i(4, 5));
    v55 = h2(b + vec2i(5, 5));
  } else {
    v00 = h18(b + vec2i(0, 0));
    v01 = h18(b + vec2i(1, 0));
    v02 = h18(b + vec2i(2, 0));
    v03 = h18(b + vec2i(3, 0));
    v04 = h18(b + vec2i(4, 0));
    v05 = h18(b + vec2i(5, 0));
    v10 = h18(b + vec2i(0, 1));
    v11 = h18(b + vec2i(1, 1));
    v12 = h18(b + vec2i(2, 1));
    v13 = h18(b + vec2i(3, 1));
    v14 = h18(b + vec2i(4, 1));
    v15 = h18(b + vec2i(5, 1));
    v20 = h18(b + vec2i(0, 2));
    v21 = h18(b + vec2i(1, 2));
    v22 = h18(b + vec2i(2, 2));
    v23 = h18(b + vec2i(3, 2));
    v24 = h18(b + vec2i(4, 2));
    v25 = h18(b + vec2i(5, 2));
    v30 = h18(b + vec2i(0, 3));
    v31 = h18(b + vec2i(1, 3));
    v32 = h18(b + vec2i(2, 3));
    v33 = h18(b + vec2i(3, 3));
    v34 = h18(b + vec2i(4, 3));
    v35 = h18(b + vec2i(5, 3));
    v40 = h18(b + vec2i(0, 4));
    v41 = h18(b + vec2i(1, 4));
    v42 = h18(b + vec2i(2, 4));
    v43 = h18(b + vec2i(3, 4));
    v44 = h18(b + vec2i(4, 4));
    v45 = h18(b + vec2i(5, 4));
    v50 = h18(b + vec2i(0, 5));
    v51 = h18(b + vec2i(1, 5));
    v52 = h18(b + vec2i(2, 5));
    v53 = h18(b + vec2i(3, 5));
    v54 = h18(b + vec2i(4, 5));
    v55 = h18(b + vec2i(5, 5));
  }
  var z0 = 0.0;
  let zl00 = min(v00, v10); let zh00 = max(v00, v10);
  let L00 = min(zl00, v20); let H00 = max(zh00, v20); let M00 = max(zl00, min(zh00, v20));
  let zl01 = min(v01, v11); let zh01 = max(v01, v11);
  let L01 = min(zl01, v21); let H01 = max(zh01, v21); let M01 = max(zl01, min(zh01, v21));
  let zl02 = min(v02, v12); let zh02 = max(v02, v12);
  let L02 = min(zl02, v22); let H02 = max(zh02, v22); let M02 = max(zl02, min(zh02, v22));
  let zl03 = min(v03, v13); let zh03 = max(v03, v13);
  let L03 = min(zl03, v23); let H03 = max(zh03, v23); let M03 = max(zl03, min(zh03, v23));
  let zl04 = min(v04, v14); let zh04 = max(v04, v14);
  let L04 = min(zl04, v24); let H04 = max(zh04, v24); let M04 = max(zl04, min(zh04, v24));
  let zl05 = min(v05, v15); let zh05 = max(v05, v15);
  let L05 = min(zl05, v25); let H05 = max(zh05, v25); let M05 = max(zl05, min(zh05, v25));
  let zm00 = h14(max(max(L00, L01), L02), h14(M00, M01, M02), min(min(H00, H01), H02));
  let f00 = v11; let w00 = select(0.0, 1.0, abs(f00 - zm00) <= u.k10); z0 += w00;
  let zm01 = h14(max(max(L01, L02), L03), h14(M01, M02, M03), min(min(H01, H02), H03));
  let f01 = v12; let w01 = select(0.0, 1.0, abs(f01 - zm01) <= u.k10); z0 += w01;
  let zm02 = h14(max(max(L02, L03), L04), h14(M02, M03, M04), min(min(H02, H03), H04));
  let f02 = v13; let w02 = select(0.0, 1.0, abs(f02 - zm02) <= u.k10); z0 += w02;
  let zm03 = h14(max(max(L03, L04), L05), h14(M03, M04, M05), min(min(H03, H04), H05));
  let f03 = v14; let w03 = select(0.0, 1.0, abs(f03 - zm03) <= u.k10); z0 += w03;
  let zl10 = min(v10, v20); let zh10 = max(v10, v20);
  let L10 = min(zl10, v30); let H10 = max(zh10, v30); let M10 = max(zl10, min(zh10, v30));
  let zl11 = min(v11, v21); let zh11 = max(v11, v21);
  let L11 = min(zl11, v31); let H11 = max(zh11, v31); let M11 = max(zl11, min(zh11, v31));
  let zl12 = min(v12, v22); let zh12 = max(v12, v22);
  let L12 = min(zl12, v32); let H12 = max(zh12, v32); let M12 = max(zl12, min(zh12, v32));
  let zl13 = min(v13, v23); let zh13 = max(v13, v23);
  let L13 = min(zl13, v33); let H13 = max(zh13, v33); let M13 = max(zl13, min(zh13, v33));
  let zl14 = min(v14, v24); let zh14 = max(v14, v24);
  let L14 = min(zl14, v34); let H14 = max(zh14, v34); let M14 = max(zl14, min(zh14, v34));
  let zl15 = min(v15, v25); let zh15 = max(v15, v25);
  let L15 = min(zl15, v35); let H15 = max(zh15, v35); let M15 = max(zl15, min(zh15, v35));
  let zm10 = h14(max(max(L10, L11), L12), h14(M10, M11, M12), min(min(H10, H11), H12));
  let f10 = v21; let w10 = select(0.0, 1.0, abs(f10 - zm10) <= u.k10); z0 += w10;
  let zm11 = h14(max(max(L11, L12), L13), h14(M11, M12, M13), min(min(H11, H12), H13));
  let f11 = v22; let w11 = select(0.0, 1.0, abs(f11 - zm11) <= u.k10); z0 += w11;
  let zm12 = h14(max(max(L12, L13), L14), h14(M12, M13, M14), min(min(H12, H13), H14));
  let f12 = v23; let w12 = select(0.0, 1.0, abs(f12 - zm12) <= u.k10); z0 += w12;
  let zm13 = h14(max(max(L13, L14), L15), h14(M13, M14, M15), min(min(H13, H14), H15));
  let f13 = v24; let w13 = select(0.0, 1.0, abs(f13 - zm13) <= u.k10); z0 += w13;
  let zl20 = min(v20, v30); let zh20 = max(v20, v30);
  let L20 = min(zl20, v40); let H20 = max(zh20, v40); let M20 = max(zl20, min(zh20, v40));
  let zl21 = min(v21, v31); let zh21 = max(v21, v31);
  let L21 = min(zl21, v41); let H21 = max(zh21, v41); let M21 = max(zl21, min(zh21, v41));
  let zl22 = min(v22, v32); let zh22 = max(v22, v32);
  let L22 = min(zl22, v42); let H22 = max(zh22, v42); let M22 = max(zl22, min(zh22, v42));
  let zl23 = min(v23, v33); let zh23 = max(v23, v33);
  let L23 = min(zl23, v43); let H23 = max(zh23, v43); let M23 = max(zl23, min(zh23, v43));
  let zl24 = min(v24, v34); let zh24 = max(v24, v34);
  let L24 = min(zl24, v44); let H24 = max(zh24, v44); let M24 = max(zl24, min(zh24, v44));
  let zl25 = min(v25, v35); let zh25 = max(v25, v35);
  let L25 = min(zl25, v45); let H25 = max(zh25, v45); let M25 = max(zl25, min(zh25, v45));
  let zm20 = h14(max(max(L20, L21), L22), h14(M20, M21, M22), min(min(H20, H21), H22));
  let f20 = v31; let w20 = select(0.0, 1.0, abs(f20 - zm20) <= u.k10); z0 += w20;
  let zm21 = h14(max(max(L21, L22), L23), h14(M21, M22, M23), min(min(H21, H22), H23));
  let f21 = v32; let w21 = select(0.0, 1.0, abs(f21 - zm21) <= u.k10); z0 += w21;
  let zm22 = h14(max(max(L22, L23), L24), h14(M22, M23, M24), min(min(H22, H23), H24));
  let f22 = v33; let w22 = select(0.0, 1.0, abs(f22 - zm22) <= u.k10); z0 += w22;
  let zm23 = h14(max(max(L23, L24), L25), h14(M23, M24, M25), min(min(H23, H24), H25));
  let f23 = v34; let w23 = select(0.0, 1.0, abs(f23 - zm23) <= u.k10); z0 += w23;
  let zl30 = min(v30, v40); let zh30 = max(v30, v40);
  let L30 = min(zl30, v50); let H30 = max(zh30, v50); let M30 = max(zl30, min(zh30, v50));
  let zl31 = min(v31, v41); let zh31 = max(v31, v41);
  let L31 = min(zl31, v51); let H31 = max(zh31, v51); let M31 = max(zl31, min(zh31, v51));
  let zl32 = min(v32, v42); let zh32 = max(v32, v42);
  let L32 = min(zl32, v52); let H32 = max(zh32, v52); let M32 = max(zl32, min(zh32, v52));
  let zl33 = min(v33, v43); let zh33 = max(v33, v43);
  let L33 = min(zl33, v53); let H33 = max(zh33, v53); let M33 = max(zl33, min(zh33, v53));
  let zl34 = min(v34, v44); let zh34 = max(v34, v44);
  let L34 = min(zl34, v54); let H34 = max(zh34, v54); let M34 = max(zl34, min(zh34, v54));
  let zl35 = min(v35, v45); let zh35 = max(v35, v45);
  let L35 = min(zl35, v55); let H35 = max(zh35, v55); let M35 = max(zl35, min(zh35, v55));
  let zm30 = h14(max(max(L30, L31), L32), h14(M30, M31, M32), min(min(H30, H31), H32));
  let f30 = v41; let w30 = select(0.0, 1.0, abs(f30 - zm30) <= u.k10); z0 += w30;
  let zm31 = h14(max(max(L31, L32), L33), h14(M31, M32, M33), min(min(H31, H32), H33));
  let f31 = v42; let w31 = select(0.0, 1.0, abs(f31 - zm31) <= u.k10); z0 += w31;
  let zm32 = h14(max(max(L32, L33), L34), h14(M32, M33, M34), min(min(H32, H33), H34));
  let f32 = v43; let w32 = select(0.0, 1.0, abs(f32 - zm32) <= u.k10); z0 += w32;
  let zm33 = h14(max(max(L33, L34), L35), h14(M33, M34, M35), min(min(H33, H34), H35));
  let f33 = v44; let w33 = select(0.0, 1.0, abs(f33 - zm33) <= u.k10); z0 += w33;
  var c = h6();
  if (z0 >= 16.0) {
    let m = (f00 + f01 + f02 + f03 + f10 + f11 + f12 + f13 + f20 + f21 + f22 + f23 + f30 + f31 + f32 + f33) * (1.0 / 16.0);
    let z2 = -1.5 * f00 + -0.5 * f01 + 0.5 * f02 + 1.5 * f03 + -1.5 * f10 + -0.5 * f11 + 0.5 * f12 + 1.5 * f13 + -1.5 * f20 + -0.5 * f21 + 0.5 * f22 + 1.5 * f23 + -1.5 * f30 + -0.5 * f31 + 0.5 * f32 + 1.5 * f33;
    let z3 = -1.5 * f00 + -1.5 * f01 + -1.5 * f02 + -1.5 * f03 + -0.5 * f10 + -0.5 * f11 + -0.5 * f12 + -0.5 * f13 + 0.5 * f20 + 0.5 * f21 + 0.5 * f22 + 0.5 * f23 + 1.5 * f30 + 1.5 * f31 + 1.5 * f32 + 1.5 * f33;
    let a7 = z2 / 20.0; let a8 = z3 / 20.0;
    var z4 = 0.0;
    { let e = f00 - m; z4 += e * e; }
    { let e = f01 - m; z4 += e * e; }
    { let e = f02 - m; z4 += e * e; }
    { let e = f03 - m; z4 += e * e; }
    { let e = f10 - m; z4 += e * e; }
    { let e = f11 - m; z4 += e * e; }
    { let e = f12 - m; z4 += e * e; }
    { let e = f13 - m; z4 += e * e; }
    { let e = f20 - m; z4 += e * e; }
    { let e = f21 - m; z4 += e * e; }
    { let e = f22 - m; z4 += e * e; }
    { let e = f23 - m; z4 += e * e; }
    { let e = f30 - m; z4 += e * e; }
    { let e = f31 - m; z4 += e * e; }
    { let e = f32 - m; z4 += e * e; }
    { let e = f33 - m; z4 += e * e; }
    c = Q0(16.0, 0.0, 0.0, 1.25, 0.0, 1.25, m, a7, a8, max(z4 / 16.0 - 1.25 * (a7 * a7 + a8 * a8), 0.0));
  } else if (z0 > 0.0) {
    let n = z0;
    let a1 = (-1.5 * w00 + -0.5 * w01 + 0.5 * w02 + 1.5 * w03 + -1.5 * w10 + -0.5 * w11 + 0.5 * w12 + 1.5 * w13 + -1.5 * w20 + -0.5 * w21 + 0.5 * w22 + 1.5 * w23 + -1.5 * w30 + -0.5 * w31 + 0.5 * w32 + 1.5 * w33) / n;
    let a2 = (-1.5 * w00 + -1.5 * w01 + -1.5 * w02 + -1.5 * w03 + -0.5 * w10 + -0.5 * w11 + -0.5 * w12 + -0.5 * w13 + 0.5 * w20 + 0.5 * w21 + 0.5 * w22 + 0.5 * w23 + 1.5 * w30 + 1.5 * w31 + 1.5 * w32 + 1.5 * w33) / n;
    let m = (w00 * f00 + w01 * f01 + w02 * f02 + w03 * f03 + w10 * f10 + w11 * f11 + w12 * f12 + w13 * f13 + w20 * f20 + w21 * f21 + w22 * f22 + w23 * f23 + w30 * f30 + w31 * f31 + w32 * f32 + w33 * f33) / n;
    var a3 = 0.0; var a4 = 0.0; var a5 = 0.0; var z5 = 0.0; var z6 = 0.0;
    { let dx = -1.5 - a1; let dy = -1.5 - a2; let df = f00 - m; let ww = w00; a3 += ww * dx * dx; a4 += ww * dx * dy; a5 += ww * dy * dy; z5 += ww * dx * df; z6 += ww * dy * df; }
    { let dx = -0.5 - a1; let dy = -1.5 - a2; let df = f01 - m; let ww = w01; a3 += ww * dx * dx; a4 += ww * dx * dy; a5 += ww * dy * dy; z5 += ww * dx * df; z6 += ww * dy * df; }
    { let dx = 0.5 - a1; let dy = -1.5 - a2; let df = f02 - m; let ww = w02; a3 += ww * dx * dx; a4 += ww * dx * dy; a5 += ww * dy * dy; z5 += ww * dx * df; z6 += ww * dy * df; }
    { let dx = 1.5 - a1; let dy = -1.5 - a2; let df = f03 - m; let ww = w03; a3 += ww * dx * dx; a4 += ww * dx * dy; a5 += ww * dy * dy; z5 += ww * dx * df; z6 += ww * dy * df; }
    { let dx = -1.5 - a1; let dy = -0.5 - a2; let df = f10 - m; let ww = w10; a3 += ww * dx * dx; a4 += ww * dx * dy; a5 += ww * dy * dy; z5 += ww * dx * df; z6 += ww * dy * df; }
    { let dx = -0.5 - a1; let dy = -0.5 - a2; let df = f11 - m; let ww = w11; a3 += ww * dx * dx; a4 += ww * dx * dy; a5 += ww * dy * dy; z5 += ww * dx * df; z6 += ww * dy * df; }
    { let dx = 0.5 - a1; let dy = -0.5 - a2; let df = f12 - m; let ww = w12; a3 += ww * dx * dx; a4 += ww * dx * dy; a5 += ww * dy * dy; z5 += ww * dx * df; z6 += ww * dy * df; }
    { let dx = 1.5 - a1; let dy = -0.5 - a2; let df = f13 - m; let ww = w13; a3 += ww * dx * dx; a4 += ww * dx * dy; a5 += ww * dy * dy; z5 += ww * dx * df; z6 += ww * dy * df; }
    { let dx = -1.5 - a1; let dy = 0.5 - a2; let df = f20 - m; let ww = w20; a3 += ww * dx * dx; a4 += ww * dx * dy; a5 += ww * dy * dy; z5 += ww * dx * df; z6 += ww * dy * df; }
    { let dx = -0.5 - a1; let dy = 0.5 - a2; let df = f21 - m; let ww = w21; a3 += ww * dx * dx; a4 += ww * dx * dy; a5 += ww * dy * dy; z5 += ww * dx * df; z6 += ww * dy * df; }
    { let dx = 0.5 - a1; let dy = 0.5 - a2; let df = f22 - m; let ww = w22; a3 += ww * dx * dx; a4 += ww * dx * dy; a5 += ww * dy * dy; z5 += ww * dx * df; z6 += ww * dy * df; }
    { let dx = 1.5 - a1; let dy = 0.5 - a2; let df = f23 - m; let ww = w23; a3 += ww * dx * dx; a4 += ww * dx * dy; a5 += ww * dy * dy; z5 += ww * dx * df; z6 += ww * dy * df; }
    { let dx = -1.5 - a1; let dy = 1.5 - a2; let df = f30 - m; let ww = w30; a3 += ww * dx * dx; a4 += ww * dx * dy; a5 += ww * dy * dy; z5 += ww * dx * df; z6 += ww * dy * df; }
    { let dx = -0.5 - a1; let dy = 1.5 - a2; let df = f31 - m; let ww = w31; a3 += ww * dx * dx; a4 += ww * dx * dy; a5 += ww * dy * dy; z5 += ww * dx * df; z6 += ww * dy * df; }
    { let dx = 0.5 - a1; let dy = 1.5 - a2; let df = f32 - m; let ww = w32; a3 += ww * dx * dx; a4 += ww * dx * dy; a5 += ww * dy * dy; z5 += ww * dx * df; z6 += ww * dy * df; }
    { let dx = 1.5 - a1; let dy = 1.5 - a2; let df = f33 - m; let ww = w33; a3 += ww * dx * dx; a4 += ww * dx * dy; a5 += ww * dy * dy; z5 += ww * dx * df; z6 += ww * dy * df; }
    a3 /= n; a4 /= n; a5 /= n;
    let g = h7(a3, a4, a5, z5 / n, z6 / n);
    var V = 0.0;
    { let r = f00 - m - g.x * (-1.5 - a1) - g.y * (-1.5 - a2); V += w00 * r * r; }
    { let r = f01 - m - g.x * (-0.5 - a1) - g.y * (-1.5 - a2); V += w01 * r * r; }
    { let r = f02 - m - g.x * (0.5 - a1) - g.y * (-1.5 - a2); V += w02 * r * r; }
    { let r = f03 - m - g.x * (1.5 - a1) - g.y * (-1.5 - a2); V += w03 * r * r; }
    { let r = f10 - m - g.x * (-1.5 - a1) - g.y * (-0.5 - a2); V += w10 * r * r; }
    { let r = f11 - m - g.x * (-0.5 - a1) - g.y * (-0.5 - a2); V += w11 * r * r; }
    { let r = f12 - m - g.x * (0.5 - a1) - g.y * (-0.5 - a2); V += w12 * r * r; }
    { let r = f13 - m - g.x * (1.5 - a1) - g.y * (-0.5 - a2); V += w13 * r * r; }
    { let r = f20 - m - g.x * (-1.5 - a1) - g.y * (0.5 - a2); V += w20 * r * r; }
    { let r = f21 - m - g.x * (-0.5 - a1) - g.y * (0.5 - a2); V += w21 * r * r; }
    { let r = f22 - m - g.x * (0.5 - a1) - g.y * (0.5 - a2); V += w22 * r * r; }
    { let r = f23 - m - g.x * (1.5 - a1) - g.y * (0.5 - a2); V += w23 * r * r; }
    { let r = f30 - m - g.x * (-1.5 - a1) - g.y * (1.5 - a2); V += w30 * r * r; }
    { let r = f31 - m - g.x * (-0.5 - a1) - g.y * (1.5 - a2); V += w31 * r * r; }
    { let r = f32 - m - g.x * (0.5 - a1) - g.y * (1.5 - a2); V += w32 * r * r; }
    { let r = f33 - m - g.x * (1.5 - a1) - g.y * (1.5 - a2); V += w33 * r * r; }
    c = Q0(n, a1, a2, a3, a4, a5, m, g.x, g.y, V / n);
  }
  h12(t, c);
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
@compute @workgroup_size(8, 8)
fn p1(@builtin(workgroup_id) Y10: vec3u, @builtin(local_invocation_id) Y11: vec3u, @builtin(local_invocation_index) Y12: u32) {
  h0(Y10, Y11, Y12, h1(8).x);
  let t = Y15;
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
var<workgroup> F5: array<array<vec4f, 12>, 12>;
var<workgroup> F6: array<array<vec4f, 10>, 10>;
var<workgroup> F7: array<array<vec4f, 9>, 9>;
var<workgroup> F8: array<array<vec4f, 8>, 8>;
var<private> Y444: vec2i;
var<private> HI4: vec2i;
var<private> Y445: vec2i;
var<private> HI5: vec2i;
var<private> Y446: vec2i;
var<private> HI6: vec2i;
var<private> Y447: vec2i;
var<private> HI7: vec2i;
var<private> Y448: vec2i;
var<private> HI8: vec2i;
fn h23(a: i32, b: i32) -> i32 { if (a >= 0) { return a / b; } return -((-a + b - 1) / b); }
fn h22(p: vec2i) -> vec4f {
  let sz = h1(8);
  let z25 = 256.0;
  let c = h4(8, p);
  let w = h10(c, z25);
  var z12 = 0.0; var z13 = 0.0;
  {
    var Y0 = 0.0; var Y1 = 0.0;
    if (p.x + 1 < sz.x) { let q = h4(8, p + vec2i(1, 0)); let wq = h10(q, z25); Y0 += wq * (q.a7 - c.a7); Y1 += wq; }
    if (p.x > 0) { let q = h4(8, p - vec2i(1, 0)); let wq = h10(q, z25); Y0 += wq * (c.a7 - q.a7); Y1 += wq; }
    z12 = select(0.0, Y0 / Y1 / z25, Y1 > 1e-6);
    Y0 = 0.0; Y1 = 0.0;
    if (p.y + 1 < sz.y) { let q = h4(8, p + vec2i(0, 1)); let wq = h10(q, z25); Y0 += wq * (q.a8 - c.a8); Y1 += wq; }
    if (p.y > 0) { let q = h4(8, p - vec2i(0, 1)); let wq = h10(q, z25); Y0 += wq * (c.a8 - q.a8); Y1 += wq; }
    z13 = select(0.0, Y0 / Y1 / z25, Y1 > 1e-6);
  }
  let v = h11(c) - 0.5 * (z25 * z25 - 1.0) / 12.0 * (z12 + z13);
  return vec4f(v, c.a7, c.a8, w);
}

fn h19_7(p: vec2i, f: vec4f) -> vec2f {
  let sz = h1(8);
  var Y0 = 0.0; var Y1 = 0.0; var z12 = 0.0; var z13 = 0.0;
  if (p.x + 1 < sz.x) { let q = F8[(p + vec2i(1, 0)).y - Y448.y][(p + vec2i(1, 0)).x - Y448.x]; Y0 += q.w * (q.y - f.y); Y1 += q.w; }
  if (p.x > 0) { let q = F8[(p - vec2i(1, 0)).y - Y448.y][(p - vec2i(1, 0)).x - Y448.x]; Y0 += q.w * (f.y - q.y); Y1 += q.w; }
  z12 = select(0.0, Y0 / Y1 / 256.0, Y1 > 1e-6);
  Y0 = 0.0; Y1 = 0.0;
  if (p.y + 1 < sz.y) { let q = F8[(p + vec2i(0, 1)).y - Y448.y][(p + vec2i(0, 1)).x - Y448.x]; Y0 += q.w * (q.z - f.z); Y1 += q.w; }
  if (p.y > 0) { let q = F8[(p - vec2i(0, 1)).y - Y448.y][(p - vec2i(0, 1)).x - Y448.x]; Y0 += q.w * (f.z - q.z); Y1 += q.w; }
  z13 = select(0.0, Y0 / Y1 / 256.0, Y1 > 1e-6);
  return vec2f(z12, z13);
}
fn h20_7(z29: vec2i, K: f32) -> vec4f {
  let sz = h1(8);
  let u2 = (vec2f(z29) + 0.5) / K - 0.5;
  let fl = floor(u2);
  let i0 = clamp(vec2i(fl), vec2i(0), sz - 1);
  let i1 = clamp(i0 + 1, vec2i(0), sz - 1);
  var fr = u2 - fl;
  fr = select(fr, vec2f(0.0), u2 < vec2f(0.0));
  fr = select(fr, vec2f(1.0), u2 > vec2f(sz - 1));
  var z18 = 0.0; var z14 = 0.0; var z15 = 0.0; var z16 = 0.0; var z17 = 0.0; var z19 = 0.0;
  for (var j = 0; j < 2; j++) {
    for (var i = 0; i < 2; i++) {
      let q = vec2i(select(i1.x, i0.x, i == 0), select(i1.y, i0.y, j == 0));
      let bw = select(fr.x, 1.0 - fr.x, i == 0) * select(fr.y, 1.0 - fr.y, j == 0);
      let f = F8[(q).y - Y448.y][(q).x - Y448.x];
      let b = bw * f.w;
      if (b <= 0.0) { continue; }
      let h = h19_7(q, f);
      let dd = (u2 - vec2f(q)) * 256.0;
      z18 += b * (f.x + f.y * dd.x + f.z * dd.y);
      z14 += b * f.y; z15 += b * f.z; z16 += b * h.x; z17 += b * h.y; z19 += b;
    }
  }
  let Y1 = max(z19, 1e-9);
  let ex = u2 - clamp(u2, vec2f(0.0), vec2f(sz - 1));
  let tt = fr * (1.0 - fr) + ex * ex;
  let m = z18 / Y1 + 0.5 * 256.0 * 256.0 * (tt.x * z16 + tt.y * z17) / Y1;
  return vec4f(m, (z14 + 256.0 * ex.x * z16) / Y1, (z15 + 256.0 * ex.y * z17) / Y1, z19);
}
fn h21_7(p: vec2i) -> vec4f {
  let z25 = 128.0;
  let c = h4(7, p);
  let z24 = h20_7(p, 2.0);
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
}

fn h19_6(p: vec2i, f: vec4f) -> vec2f {
  let sz = h1(7);
  var Y0 = 0.0; var Y1 = 0.0; var z12 = 0.0; var z13 = 0.0;
  if (p.x + 1 < sz.x) { let q = F7[(p + vec2i(1, 0)).y - Y447.y][(p + vec2i(1, 0)).x - Y447.x]; Y0 += q.w * (q.y - f.y); Y1 += q.w; }
  if (p.x > 0) { let q = F7[(p - vec2i(1, 0)).y - Y447.y][(p - vec2i(1, 0)).x - Y447.x]; Y0 += q.w * (f.y - q.y); Y1 += q.w; }
  z12 = select(0.0, Y0 / Y1 / 128.0, Y1 > 1e-6);
  Y0 = 0.0; Y1 = 0.0;
  if (p.y + 1 < sz.y) { let q = F7[(p + vec2i(0, 1)).y - Y447.y][(p + vec2i(0, 1)).x - Y447.x]; Y0 += q.w * (q.z - f.z); Y1 += q.w; }
  if (p.y > 0) { let q = F7[(p - vec2i(0, 1)).y - Y447.y][(p - vec2i(0, 1)).x - Y447.x]; Y0 += q.w * (f.z - q.z); Y1 += q.w; }
  z13 = select(0.0, Y0 / Y1 / 128.0, Y1 > 1e-6);
  return vec2f(z12, z13);
}
fn h20_6(z29: vec2i, K: f32) -> vec4f {
  let sz = h1(7);
  let u2 = (vec2f(z29) + 0.5) / K - 0.5;
  let fl = floor(u2);
  let i0 = clamp(vec2i(fl), vec2i(0), sz - 1);
  let i1 = clamp(i0 + 1, vec2i(0), sz - 1);
  var fr = u2 - fl;
  fr = select(fr, vec2f(0.0), u2 < vec2f(0.0));
  fr = select(fr, vec2f(1.0), u2 > vec2f(sz - 1));
  var z18 = 0.0; var z14 = 0.0; var z15 = 0.0; var z16 = 0.0; var z17 = 0.0; var z19 = 0.0;
  for (var j = 0; j < 2; j++) {
    for (var i = 0; i < 2; i++) {
      let q = vec2i(select(i1.x, i0.x, i == 0), select(i1.y, i0.y, j == 0));
      let bw = select(fr.x, 1.0 - fr.x, i == 0) * select(fr.y, 1.0 - fr.y, j == 0);
      let f = F7[(q).y - Y447.y][(q).x - Y447.x];
      let b = bw * f.w;
      if (b <= 0.0) { continue; }
      let h = h19_6(q, f);
      let dd = (u2 - vec2f(q)) * 128.0;
      z18 += b * (f.x + f.y * dd.x + f.z * dd.y);
      z14 += b * f.y; z15 += b * f.z; z16 += b * h.x; z17 += b * h.y; z19 += b;
    }
  }
  let Y1 = max(z19, 1e-9);
  let ex = u2 - clamp(u2, vec2f(0.0), vec2f(sz - 1));
  let tt = fr * (1.0 - fr) + ex * ex;
  let m = z18 / Y1 + 0.5 * 128.0 * 128.0 * (tt.x * z16 + tt.y * z17) / Y1;
  return vec4f(m, (z14 + 128.0 * ex.x * z16) / Y1, (z15 + 128.0 * ex.y * z17) / Y1, z19);
}
fn h21_6(p: vec2i) -> vec4f {
  let z25 = 64.0;
  let c = h4(6, p);
  let z24 = h20_6(p, 2.0);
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
}

fn h19_5(p: vec2i, f: vec4f) -> vec2f {
  let sz = h1(6);
  var Y0 = 0.0; var Y1 = 0.0; var z12 = 0.0; var z13 = 0.0;
  if (p.x + 1 < sz.x) { let q = F6[(p + vec2i(1, 0)).y - Y446.y][(p + vec2i(1, 0)).x - Y446.x]; Y0 += q.w * (q.y - f.y); Y1 += q.w; }
  if (p.x > 0) { let q = F6[(p - vec2i(1, 0)).y - Y446.y][(p - vec2i(1, 0)).x - Y446.x]; Y0 += q.w * (f.y - q.y); Y1 += q.w; }
  z12 = select(0.0, Y0 / Y1 / 64.0, Y1 > 1e-6);
  Y0 = 0.0; Y1 = 0.0;
  if (p.y + 1 < sz.y) { let q = F6[(p + vec2i(0, 1)).y - Y446.y][(p + vec2i(0, 1)).x - Y446.x]; Y0 += q.w * (q.z - f.z); Y1 += q.w; }
  if (p.y > 0) { let q = F6[(p - vec2i(0, 1)).y - Y446.y][(p - vec2i(0, 1)).x - Y446.x]; Y0 += q.w * (f.z - q.z); Y1 += q.w; }
  z13 = select(0.0, Y0 / Y1 / 64.0, Y1 > 1e-6);
  return vec2f(z12, z13);
}
fn h20_5(z29: vec2i, K: f32) -> vec4f {
  let sz = h1(6);
  let u2 = (vec2f(z29) + 0.5) / K - 0.5;
  let fl = floor(u2);
  let i0 = clamp(vec2i(fl), vec2i(0), sz - 1);
  let i1 = clamp(i0 + 1, vec2i(0), sz - 1);
  var fr = u2 - fl;
  fr = select(fr, vec2f(0.0), u2 < vec2f(0.0));
  fr = select(fr, vec2f(1.0), u2 > vec2f(sz - 1));
  var z18 = 0.0; var z14 = 0.0; var z15 = 0.0; var z16 = 0.0; var z17 = 0.0; var z19 = 0.0;
  for (var j = 0; j < 2; j++) {
    for (var i = 0; i < 2; i++) {
      let q = vec2i(select(i1.x, i0.x, i == 0), select(i1.y, i0.y, j == 0));
      let bw = select(fr.x, 1.0 - fr.x, i == 0) * select(fr.y, 1.0 - fr.y, j == 0);
      let f = F6[(q).y - Y446.y][(q).x - Y446.x];
      let b = bw * f.w;
      if (b <= 0.0) { continue; }
      let h = h19_5(q, f);
      let dd = (u2 - vec2f(q)) * 64.0;
      z18 += b * (f.x + f.y * dd.x + f.z * dd.y);
      z14 += b * f.y; z15 += b * f.z; z16 += b * h.x; z17 += b * h.y; z19 += b;
    }
  }
  let Y1 = max(z19, 1e-9);
  let ex = u2 - clamp(u2, vec2f(0.0), vec2f(sz - 1));
  let tt = fr * (1.0 - fr) + ex * ex;
  let m = z18 / Y1 + 0.5 * 64.0 * 64.0 * (tt.x * z16 + tt.y * z17) / Y1;
  return vec4f(m, (z14 + 64.0 * ex.x * z16) / Y1, (z15 + 64.0 * ex.y * z17) / Y1, z19);
}
fn h21_5(p: vec2i) -> vec4f {
  let z25 = 32.0;
  let c = h4(5, p);
  let z24 = h20_5(p, 2.0);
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
}

fn h19_4(p: vec2i, f: vec4f) -> vec2f {
  let sz = h1(5);
  var Y0 = 0.0; var Y1 = 0.0; var z12 = 0.0; var z13 = 0.0;
  if (p.x + 1 < sz.x) { let q = F5[(p + vec2i(1, 0)).y - Y445.y][(p + vec2i(1, 0)).x - Y445.x]; Y0 += q.w * (q.y - f.y); Y1 += q.w; }
  if (p.x > 0) { let q = F5[(p - vec2i(1, 0)).y - Y445.y][(p - vec2i(1, 0)).x - Y445.x]; Y0 += q.w * (f.y - q.y); Y1 += q.w; }
  z12 = select(0.0, Y0 / Y1 / 32.0, Y1 > 1e-6);
  Y0 = 0.0; Y1 = 0.0;
  if (p.y + 1 < sz.y) { let q = F5[(p + vec2i(0, 1)).y - Y445.y][(p + vec2i(0, 1)).x - Y445.x]; Y0 += q.w * (q.z - f.z); Y1 += q.w; }
  if (p.y > 0) { let q = F5[(p - vec2i(0, 1)).y - Y445.y][(p - vec2i(0, 1)).x - Y445.x]; Y0 += q.w * (f.z - q.z); Y1 += q.w; }
  z13 = select(0.0, Y0 / Y1 / 32.0, Y1 > 1e-6);
  return vec2f(z12, z13);
}
fn h20_4(z29: vec2i, K: f32) -> vec4f {
  let sz = h1(5);
  let u2 = (vec2f(z29) + 0.5) / K - 0.5;
  let fl = floor(u2);
  let i0 = clamp(vec2i(fl), vec2i(0), sz - 1);
  let i1 = clamp(i0 + 1, vec2i(0), sz - 1);
  var fr = u2 - fl;
  fr = select(fr, vec2f(0.0), u2 < vec2f(0.0));
  fr = select(fr, vec2f(1.0), u2 > vec2f(sz - 1));
  var z18 = 0.0; var z14 = 0.0; var z15 = 0.0; var z16 = 0.0; var z17 = 0.0; var z19 = 0.0;
  for (var j = 0; j < 2; j++) {
    for (var i = 0; i < 2; i++) {
      let q = vec2i(select(i1.x, i0.x, i == 0), select(i1.y, i0.y, j == 0));
      let bw = select(fr.x, 1.0 - fr.x, i == 0) * select(fr.y, 1.0 - fr.y, j == 0);
      let f = F5[(q).y - Y445.y][(q).x - Y445.x];
      let b = bw * f.w;
      if (b <= 0.0) { continue; }
      let h = h19_4(q, f);
      let dd = (u2 - vec2f(q)) * 32.0;
      z18 += b * (f.x + f.y * dd.x + f.z * dd.y);
      z14 += b * f.y; z15 += b * f.z; z16 += b * h.x; z17 += b * h.y; z19 += b;
    }
  }
  let Y1 = max(z19, 1e-9);
  let ex = u2 - clamp(u2, vec2f(0.0), vec2f(sz - 1));
  let tt = fr * (1.0 - fr) + ex * ex;
  let m = z18 / Y1 + 0.5 * 32.0 * 32.0 * (tt.x * z16 + tt.y * z17) / Y1;
  return vec4f(m, (z14 + 32.0 * ex.x * z16) / Y1, (z15 + 32.0 * ex.y * z17) / Y1, z19);
}
fn h21_4(p: vec2i) -> vec4f {
  let z25 = 16.0;
  let c = h4(4, p);
  let z24 = h20_4(p, 2.0);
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
}
@compute @workgroup_size(16, 16)
fn p2(@builtin(workgroup_id) Y10: vec3u, @builtin(local_invocation_id) Y11: vec3u, @builtin(local_invocation_index) Y12: u32) {
  h0(Y10, Y11, Y12, (h1(4).x + 15) / 16);
  Y444 = WG * 16; HI4 = min(Y444 + 16, h1(4));
  Y445 = max(vec2i(h23(Y444.x - 1, 2), h23(Y444.y - 1, 2)) - 1, vec2i(0));
  HI5 = min(vec2i(h23(HI4.x - 2, 2), h23(HI4.y - 2, 2)) + 3, h1(5));
  Y446 = max(vec2i(h23(Y445.x - 1, 2), h23(Y445.y - 1, 2)) - 1, vec2i(0));
  HI6 = min(vec2i(h23(HI5.x - 2, 2), h23(HI5.y - 2, 2)) + 3, h1(6));
  Y447 = max(vec2i(h23(Y446.x - 1, 2), h23(Y446.y - 1, 2)) - 1, vec2i(0));
  HI7 = min(vec2i(h23(HI6.x - 2, 2), h23(HI6.y - 2, 2)) + 3, h1(7));
  Y448 = max(vec2i(h23(Y447.x - 1, 2), h23(Y447.y - 1, 2)) - 1, vec2i(0));
  HI8 = min(vec2i(h23(HI7.x - 2, 2), h23(HI7.y - 2, 2)) + 3, h1(8));
  {
    let Y17 = HI8 - Y448;
    for (var k = Y16; k < Y17.x * Y17.y; k += 256) {
      let p = Y448 + vec2i(k % Y17.x, k / Y17.x);
      let v = h22(p);
      F8[p.y - Y448.y][p.x - Y448.x] = v;
    }
  }
  workgroupBarrier();
  {
    let Y17 = HI7 - Y447;
    for (var k = Y16; k < Y17.x * Y17.y; k += 256) {
      let p = Y447 + vec2i(k % Y17.x, k / Y17.x);
      let v = h21_7(p);
      F7[p.y - Y447.y][p.x - Y447.x] = v;
    }
  }
  workgroupBarrier();
  {
    let Y17 = HI6 - Y446;
    for (var k = Y16; k < Y17.x * Y17.y; k += 256) {
      let p = Y446 + vec2i(k % Y17.x, k / Y17.x);
      let v = h21_6(p);
      F6[p.y - Y446.y][p.x - Y446.x] = v;
    }
  }
  workgroupBarrier();
  {
    let Y17 = HI5 - Y445;
    for (var k = Y16; k < Y17.x * Y17.y; k += 256) {
      let p = Y445 + vec2i(k % Y17.x, k / Y17.x);
      let v = h21_5(p);
      F5[p.y - Y445.y][p.x - Y445.x] = v;
    }
  }
  workgroupBarrier();
  {
    let Y17 = HI4 - Y444;
    for (var k = Y16; k < Y17.x * Y17.y; k += 256) {
      let p = Y444 + vec2i(k % Y17.x, k / Y17.x);
      let v = h21_4(p);
      bB[u.k4[1].z + Y14 * u.k1 + p.y * h1(4).x + p.x] = v;
    }
  }
}
var<workgroup> Z: array<vec4f, 64>;
fn h25(q: vec2i) -> vec4f { let t = q - (WG * 4 - 2); return Z[t.y * 8 + t.x]; }

fn h19_3(p: vec2i, f: vec4f) -> vec2f {
  let sz = h1(4);
  var Y0 = 0.0; var Y1 = 0.0; var z12 = 0.0; var z13 = 0.0;
  if (p.x + 1 < sz.x) { let q = h25(p + vec2i(1, 0)); Y0 += q.w * (q.y - f.y); Y1 += q.w; }
  if (p.x > 0) { let q = h25(p - vec2i(1, 0)); Y0 += q.w * (f.y - q.y); Y1 += q.w; }
  z12 = select(0.0, Y0 / Y1 / 16.0, Y1 > 1e-6);
  Y0 = 0.0; Y1 = 0.0;
  if (p.y + 1 < sz.y) { let q = h25(p + vec2i(0, 1)); Y0 += q.w * (q.z - f.z); Y1 += q.w; }
  if (p.y > 0) { let q = h25(p - vec2i(0, 1)); Y0 += q.w * (f.z - q.z); Y1 += q.w; }
  z13 = select(0.0, Y0 / Y1 / 16.0, Y1 > 1e-6);
  return vec2f(z12, z13);
}
fn h20_3(z29: vec2i, K: f32) -> vec4f {
  let sz = h1(4);
  let u2 = (vec2f(z29) + 0.5) / K - 0.5;
  let fl = floor(u2);
  let i0 = clamp(vec2i(fl), vec2i(0), sz - 1);
  let i1 = clamp(i0 + 1, vec2i(0), sz - 1);
  var fr = u2 - fl;
  fr = select(fr, vec2f(0.0), u2 < vec2f(0.0));
  fr = select(fr, vec2f(1.0), u2 > vec2f(sz - 1));
  var z18 = 0.0; var z14 = 0.0; var z15 = 0.0; var z16 = 0.0; var z17 = 0.0; var z19 = 0.0;
  for (var j = 0; j < 2; j++) {
    for (var i = 0; i < 2; i++) {
      let q = vec2i(select(i1.x, i0.x, i == 0), select(i1.y, i0.y, j == 0));
      let bw = select(fr.x, 1.0 - fr.x, i == 0) * select(fr.y, 1.0 - fr.y, j == 0);
      let f = h25(q);
      let b = bw * f.w;
      if (b <= 0.0) { continue; }
      let h = h19_3(q, f);
      let dd = (u2 - vec2f(q)) * 16.0;
      z18 += b * (f.x + f.y * dd.x + f.z * dd.y);
      z14 += b * f.y; z15 += b * f.z; z16 += b * h.x; z17 += b * h.y; z19 += b;
    }
  }
  let Y1 = max(z19, 1e-9);
  let ex = u2 - clamp(u2, vec2f(0.0), vec2f(sz - 1));
  let tt = fr * (1.0 - fr) + ex * ex;
  let m = z18 / Y1 + 0.5 * 16.0 * 16.0 * (tt.x * z16 + tt.y * z17) / Y1;
  return vec4f(m, (z14 + 16.0 * ex.x * z16) / Y1, (z15 + 16.0 * ex.y * z17) / Y1, z19);
}
fn h24(p: vec2i) -> vec4f {
  let z25 = 8.0;
  let c = h4(3, p);
  let z24 = h20_3(p, 2.0);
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
}
var<workgroup> S: array<array<vec4f, 10>, 10>;
@compute @workgroup_size(8, 8)
fn p3(@builtin(workgroup_id) Y10: vec3u, @builtin(local_invocation_id) Y11: vec3u, @builtin(local_invocation_index) Y12: u32) {
  h0(Y10, Y11, Y12, (h1(3).x + 7) / 8);
  { let t = clamp(WG * 4 - 2 + Y15, vec2i(0), h1(4) - 1); Z[Y16] = bB[(u.k4[1].z + Y14 * u.k1 + (t).y * h1(4).x + (t).x)]; }
  workgroupBarrier();
  let CG = h1(3);
  let o = WG * 8 - 1;
  for (var k = Y16; k < 100; k += 64) {
    let q = o + vec2i(k % 10, k / 10);
    var v = vec4f(0.0);
    if (all(q >= vec2i(0)) && all(q < CG)) { v = h24(q); }
    S[k / 10][k % 10] = v;
  }
  workgroupBarrier();
  let q = WG * 8 + Y15;
  if (any(q >= CG)) { return; }
  let s = Y15 + 1;
  let f = S[s.y][s.x];
  var a = S[s.y][s.x + 1]; var b = S[s.y][s.x - 1];
  var Y1 = a.w + b.w;
  let z12 = select(0.0, (a.w * (a.y - f.y) + b.w * (f.y - b.y)) / Y1 / 8.0, Y1 > 1e-6);
  a = S[s.y + 1][s.x]; b = S[s.y - 1][s.x];
  Y1 = a.w + b.w;
  let z13 = select(0.0, (a.w * (a.z - f.z) + b.w * (f.z - b.z)) / Y1 / 8.0, Y1 > 1e-6);
  bB[(u.k4[0].z + Y14 * u.k1 + (q).y * h1(3).x + (q).x)] = vec4f(f.w * f.x, f.w * 8.0 * f.y, f.w * 8.0 * f.z, f.w);
  bB[u.k3 + Y14 * u.k2 + q.y * CG.x + q.x] = vec4f(f.w * 32.0 * vec2f(z12, z13), 0.0, 0.0);
}
@compute @workgroup_size(16, 16)
fn p5(@builtin(workgroup_id) Y10: vec3u, @builtin(local_invocation_id) Y11: vec3u) {
  let t = vec2i(Y11.xy);
  let Y2 = vec2i(Y10.xy) * vec2i(16, 120);
  let sz = h1(3);
  let gw = sz.x;
  let o3 = u.k4[0].z;
  let wh = u.Y13.x * u.Y13.y;
  let ux = (f32(Y2.x + t.x) + 0.5) * 0.125 - 0.5;
  let Y3 = floor(ux);
  let x0 = clamp(i32(Y3), 0, sz.x - 1); let x1 = clamp(i32(Y3) + 1, 0, sz.x - 1);
  var Y5 = ux - Y3;
  if (ux < 0.0) { Y5 = 0.0; } else if (ux > f32(sz.x - 1)) { Y5 = 1.0; }
  let z5 = vec2f(1.0 - Y5, Y5);
  let dx = vec2f(ux - f32(x0), ux - f32(x1));
  let ex = ux - clamp(ux, 0.0, f32(sz.x - 1));
  let Y7 = Y5 * (1.0 - Y5) + ex * ex;
  let Y9 = Y2.y + max(t.y * 8 - 4, 0);
  let uy = (f32(Y9) + 0.5) * 0.125 - 0.5;
  let Y4 = floor(uy);
  let y0 = clamp(i32(Y4), 0, sz.y - 1); let y1 = clamp(i32(Y4) + 1, 0, sz.y - 1);
  let i00 = y0 * gw + x0; let i01 = y0 * gw + x1; let i10 = y1 * gw + x0; let i11 = y1 * gw + x1;
  let a00 = bB[o3 + 0 * u.k1 + i00]; let a01 = bB[o3 + 0 * u.k1 + i01]; let a02 = bB[o3 + 0 * u.k1 + i10]; let a03 = bB[o3 + 0 * u.k1 + i11];
  let b00 = bB[u.k3 + 0 * u.k2 + i00]; let b01 = bB[u.k3 + 0 * u.k2 + i01]; let b02 = bB[u.k3 + 0 * u.k2 + i10]; let b03 = bB[u.k3 + 0 * u.k2 + i11];
  let C0 = vec2f(dot(z5, vec2f(a00.x, a01.x) + vec2f(a00.y, a01.y) * dx + vec2f(b00.x, b01.x) * Y7),
                 dot(z5, vec2f(a02.x, a03.x) + vec2f(a02.y, a03.y) * dx + vec2f(b02.x, b03.x) * Y7));
  let D0 = vec2f(dot(z5, vec2f(a00.z, a01.z)), dot(z5, vec2f(a02.z, a03.z)));
  let E0 = vec2f(dot(z5, vec2f(b00.y, b01.y)), dot(z5, vec2f(b02.y, b03.y)));
  let W0 = vec2f(dot(z5, vec2f(a00.w, a01.w)), dot(z5, vec2f(a02.w, a03.w)));
  if (all(Y2 + vec2i(15, 119) < u.Y13)) {
    let q0 = (Y9 + 0) * u.Y13.x + Y2.x + t.x; let r0: f32 = Y18[q0];
    let q1 = (Y9 + 1) * u.Y13.x + Y2.x + t.x; let r1: f32 = Y18[q1];
    let q2 = (Y9 + 2) * u.Y13.x + Y2.x + t.x; let r2: f32 = Y18[q2];
    let q3 = (Y9 + 3) * u.Y13.x + Y2.x + t.x; let r3: f32 = Y18[q3];
    { let p = vec2i(Y2.x + t.x, Y9 + 0); let i = q0; let z33 = r0;
    let vy = (f32(p.y) + 0.5) * 0.125 - 0.5;
    var Y6 = vy - floor(vy);
    if (vy < 0.0) { Y6 = 0.0; } else if (vy > f32(sz.y - 1)) { Y6 = 1.0; }
    let z6 = vec2f(1.0 - Y6, Y6);
    let dy = vec2f(vy - f32(y0), vy - f32(y1));
    let ey = vy - clamp(vy, 0.0, f32(sz.y - 1));
    let Y8 = Y6 * (1.0 - Y6) + ey * ey;
    var o: f32;
    { let z19 = dot(z6, W0);
      let d = dot(z6, C0 + D0 * dy + E0 * Y8) / max(z19, 1e-9) - z33;
      o = z33 + z19 * clamp(d, -u.k9, u.k9) * h9(abs(d), u.k8); }
    Y19[i] = o;
    }
    { let p = vec2i(Y2.x + t.x, Y9 + 1); let i = q1; let z33 = r1;
    let vy = (f32(p.y) + 0.5) * 0.125 - 0.5;
    var Y6 = vy - floor(vy);
    if (vy < 0.0) { Y6 = 0.0; } else if (vy > f32(sz.y - 1)) { Y6 = 1.0; }
    let z6 = vec2f(1.0 - Y6, Y6);
    let dy = vec2f(vy - f32(y0), vy - f32(y1));
    let ey = vy - clamp(vy, 0.0, f32(sz.y - 1));
    let Y8 = Y6 * (1.0 - Y6) + ey * ey;
    var o: f32;
    { let z19 = dot(z6, W0);
      let d = dot(z6, C0 + D0 * dy + E0 * Y8) / max(z19, 1e-9) - z33;
      o = z33 + z19 * clamp(d, -u.k9, u.k9) * h9(abs(d), u.k8); }
    Y19[i] = o;
    }
    { let p = vec2i(Y2.x + t.x, Y9 + 2); let i = q2; let z33 = r2;
    let vy = (f32(p.y) + 0.5) * 0.125 - 0.5;
    var Y6 = vy - floor(vy);
    if (vy < 0.0) { Y6 = 0.0; } else if (vy > f32(sz.y - 1)) { Y6 = 1.0; }
    let z6 = vec2f(1.0 - Y6, Y6);
    let dy = vec2f(vy - f32(y0), vy - f32(y1));
    let ey = vy - clamp(vy, 0.0, f32(sz.y - 1));
    let Y8 = Y6 * (1.0 - Y6) + ey * ey;
    var o: f32;
    { let z19 = dot(z6, W0);
      let d = dot(z6, C0 + D0 * dy + E0 * Y8) / max(z19, 1e-9) - z33;
      o = z33 + z19 * clamp(d, -u.k9, u.k9) * h9(abs(d), u.k8); }
    Y19[i] = o;
    }
    { let p = vec2i(Y2.x + t.x, Y9 + 3); let i = q3; let z33 = r3;
    let vy = (f32(p.y) + 0.5) * 0.125 - 0.5;
    var Y6 = vy - floor(vy);
    if (vy < 0.0) { Y6 = 0.0; } else if (vy > f32(sz.y - 1)) { Y6 = 1.0; }
    let z6 = vec2f(1.0 - Y6, Y6);
    let dy = vec2f(vy - f32(y0), vy - f32(y1));
    let ey = vy - clamp(vy, 0.0, f32(sz.y - 1));
    let Y8 = Y6 * (1.0 - Y6) + ey * ey;
    var o: f32;
    { let z19 = dot(z6, W0);
      let d = dot(z6, C0 + D0 * dy + E0 * Y8) / max(z19, 1e-9) - z33;
      o = z33 + z19 * clamp(d, -u.k9, u.k9) * h9(abs(d), u.k8); }
    Y19[i] = o;
    }
    if (t.y > 0 && t.y < 15) {
    let q4 = (Y9 + 4 + 0) * u.Y13.x + Y2.x + t.x; let r4: f32 = Y18[q4];
    let q5 = (Y9 + 4 + 1) * u.Y13.x + Y2.x + t.x; let r5: f32 = Y18[q5];
    let q6 = (Y9 + 4 + 2) * u.Y13.x + Y2.x + t.x; let r6: f32 = Y18[q6];
    let q7 = (Y9 + 4 + 3) * u.Y13.x + Y2.x + t.x; let r7: f32 = Y18[q7];
    { let p = vec2i(Y2.x + t.x, Y9 + 4 + 0); let i = q4; let z33 = r4;
    let vy = (f32(p.y) + 0.5) * 0.125 - 0.5;
    var Y6 = vy - floor(vy);
    if (vy < 0.0) { Y6 = 0.0; } else if (vy > f32(sz.y - 1)) { Y6 = 1.0; }
    let z6 = vec2f(1.0 - Y6, Y6);
    let dy = vec2f(vy - f32(y0), vy - f32(y1));
    let ey = vy - clamp(vy, 0.0, f32(sz.y - 1));
    let Y8 = Y6 * (1.0 - Y6) + ey * ey;
    var o: f32;
    { let z19 = dot(z6, W0);
      let d = dot(z6, C0 + D0 * dy + E0 * Y8) / max(z19, 1e-9) - z33;
      o = z33 + z19 * clamp(d, -u.k9, u.k9) * h9(abs(d), u.k8); }
    Y19[i] = o;
    }
    { let p = vec2i(Y2.x + t.x, Y9 + 4 + 1); let i = q5; let z33 = r5;
    let vy = (f32(p.y) + 0.5) * 0.125 - 0.5;
    var Y6 = vy - floor(vy);
    if (vy < 0.0) { Y6 = 0.0; } else if (vy > f32(sz.y - 1)) { Y6 = 1.0; }
    let z6 = vec2f(1.0 - Y6, Y6);
    let dy = vec2f(vy - f32(y0), vy - f32(y1));
    let ey = vy - clamp(vy, 0.0, f32(sz.y - 1));
    let Y8 = Y6 * (1.0 - Y6) + ey * ey;
    var o: f32;
    { let z19 = dot(z6, W0);
      let d = dot(z6, C0 + D0 * dy + E0 * Y8) / max(z19, 1e-9) - z33;
      o = z33 + z19 * clamp(d, -u.k9, u.k9) * h9(abs(d), u.k8); }
    Y19[i] = o;
    }
    { let p = vec2i(Y2.x + t.x, Y9 + 4 + 2); let i = q6; let z33 = r6;
    let vy = (f32(p.y) + 0.5) * 0.125 - 0.5;
    var Y6 = vy - floor(vy);
    if (vy < 0.0) { Y6 = 0.0; } else if (vy > f32(sz.y - 1)) { Y6 = 1.0; }
    let z6 = vec2f(1.0 - Y6, Y6);
    let dy = vec2f(vy - f32(y0), vy - f32(y1));
    let ey = vy - clamp(vy, 0.0, f32(sz.y - 1));
    let Y8 = Y6 * (1.0 - Y6) + ey * ey;
    var o: f32;
    { let z19 = dot(z6, W0);
      let d = dot(z6, C0 + D0 * dy + E0 * Y8) / max(z19, 1e-9) - z33;
      o = z33 + z19 * clamp(d, -u.k9, u.k9) * h9(abs(d), u.k8); }
    Y19[i] = o;
    }
    { let p = vec2i(Y2.x + t.x, Y9 + 4 + 3); let i = q7; let z33 = r7;
    let vy = (f32(p.y) + 0.5) * 0.125 - 0.5;
    var Y6 = vy - floor(vy);
    if (vy < 0.0) { Y6 = 0.0; } else if (vy > f32(sz.y - 1)) { Y6 = 1.0; }
    let z6 = vec2f(1.0 - Y6, Y6);
    let dy = vec2f(vy - f32(y0), vy - f32(y1));
    let ey = vy - clamp(vy, 0.0, f32(sz.y - 1));
    let Y8 = Y6 * (1.0 - Y6) + ey * ey;
    var o: f32;
    { let z19 = dot(z6, W0);
      let d = dot(z6, C0 + D0 * dy + E0 * Y8) / max(z19, 1e-9) - z33;
      o = z33 + z19 * clamp(d, -u.k9, u.k9) * h9(abs(d), u.k8); }
    Y19[i] = o;
    }
    }
    return;
  }
  for (var j = 0; j < 4; j++) {
    let p = vec2i(Y2.x + t.x, Y9 + j);
    if (any(p >= u.Y13)) { continue; }
    let i = p.y * u.Y13.x + p.x;
    let z33: f32 = Y18[i];
    let vy = (f32(p.y) + 0.5) * 0.125 - 0.5;
    var Y6 = vy - floor(vy);
    if (vy < 0.0) { Y6 = 0.0; } else if (vy > f32(sz.y - 1)) { Y6 = 1.0; }
    let z6 = vec2f(1.0 - Y6, Y6);
    let dy = vec2f(vy - f32(y0), vy - f32(y1));
    let ey = vy - clamp(vy, 0.0, f32(sz.y - 1));
    let Y8 = Y6 * (1.0 - Y6) + ey * ey;
    var o: f32;
    { let z19 = dot(z6, W0);
      let d = dot(z6, C0 + D0 * dy + E0 * Y8) / max(z19, 1e-9) - z33;
      o = z33 + z19 * clamp(d, -u.k9, u.k9) * h9(abs(d), u.k8); }
    Y19[i] = o;
  }
  if (t.y > 0 && t.y < 15) {
  for (var j = 0; j < 4; j++) {
    let p = vec2i(Y2.x + t.x, Y9 + 4 + j);
    if (any(p >= u.Y13)) { continue; }
    let i = p.y * u.Y13.x + p.x;
    let z33: f32 = Y18[i];
    let vy = (f32(p.y) + 0.5) * 0.125 - 0.5;
    var Y6 = vy - floor(vy);
    if (vy < 0.0) { Y6 = 0.0; } else if (vy > f32(sz.y - 1)) { Y6 = 1.0; }
    let z6 = vec2f(1.0 - Y6, Y6);
    let dy = vec2f(vy - f32(y0), vy - f32(y1));
    let ey = vy - clamp(vy, 0.0, f32(sz.y - 1));
    let Y8 = Y6 * (1.0 - Y6) + ey * ey;
    var o: f32;
    { let z19 = dot(z6, W0);
      let d = dot(z6, C0 + D0 * dy + E0 * Y8) / max(z19, 1e-9) - z33;
      o = z33 + z19 * clamp(d, -u.k9, u.k9) * h9(abs(d), u.k8); }
    Y19[i] = o;
  }
  }
}
@compute @workgroup_size(16, 16)
fn p6(@builtin(workgroup_id) Y10: vec3u, @builtin(local_invocation_id) Y11: vec3u) {
  let t = vec2i(Y11.xy);
  let Y2 = vec2i(Y10.xy) * vec2i(16, 120);
  let sz = h1(3);
  let gw = sz.x;
  let o3 = u.k4[0].z;
  let wh = u.Y13.x * u.Y13.y;
  let ux = (f32(Y2.x + t.x) + 0.5) * 0.125 - 0.5;
  let Y3 = floor(ux);
  let x0 = clamp(i32(Y3), 0, sz.x - 1); let x1 = clamp(i32(Y3) + 1, 0, sz.x - 1);
  var Y5 = ux - Y3;
  if (ux < 0.0) { Y5 = 0.0; } else if (ux > f32(sz.x - 1)) { Y5 = 1.0; }
  let z5 = vec2f(1.0 - Y5, Y5);
  let dx = vec2f(ux - f32(x0), ux - f32(x1));
  let ex = ux - clamp(ux, 0.0, f32(sz.x - 1));
  let Y7 = Y5 * (1.0 - Y5) + ex * ex;
  let Y9 = Y2.y + max(t.y * 8 - 4, 0);
  let uy = (f32(Y9) + 0.5) * 0.125 - 0.5;
  let Y4 = floor(uy);
  let y0 = clamp(i32(Y4), 0, sz.y - 1); let y1 = clamp(i32(Y4) + 1, 0, sz.y - 1);
  let i00 = y0 * gw + x0; let i01 = y0 * gw + x1; let i10 = y1 * gw + x0; let i11 = y1 * gw + x1;
  let a00 = bB[o3 + 0 * u.k1 + i00]; let a01 = bB[o3 + 0 * u.k1 + i01]; let a02 = bB[o3 + 0 * u.k1 + i10]; let a03 = bB[o3 + 0 * u.k1 + i11];
  let b00 = bB[u.k3 + 0 * u.k2 + i00]; let b01 = bB[u.k3 + 0 * u.k2 + i01]; let b02 = bB[u.k3 + 0 * u.k2 + i10]; let b03 = bB[u.k3 + 0 * u.k2 + i11];
  let a10 = bB[o3 + 1 * u.k1 + i00]; let a11 = bB[o3 + 1 * u.k1 + i01]; let a12 = bB[o3 + 1 * u.k1 + i10]; let a13 = bB[o3 + 1 * u.k1 + i11];
  let b10 = bB[u.k3 + 1 * u.k2 + i00]; let b11 = bB[u.k3 + 1 * u.k2 + i01]; let b12 = bB[u.k3 + 1 * u.k2 + i10]; let b13 = bB[u.k3 + 1 * u.k2 + i11];
  let C0 = vec2f(dot(z5, vec2f(a00.x, a01.x) + vec2f(a00.y, a01.y) * dx + vec2f(b00.x, b01.x) * Y7),
                 dot(z5, vec2f(a02.x, a03.x) + vec2f(a02.y, a03.y) * dx + vec2f(b02.x, b03.x) * Y7));
  let D0 = vec2f(dot(z5, vec2f(a00.z, a01.z)), dot(z5, vec2f(a02.z, a03.z)));
  let E0 = vec2f(dot(z5, vec2f(b00.y, b01.y)), dot(z5, vec2f(b02.y, b03.y)));
  let W0 = vec2f(dot(z5, vec2f(a00.w, a01.w)), dot(z5, vec2f(a02.w, a03.w)));
  let C1 = vec2f(dot(z5, vec2f(a10.x, a11.x) + vec2f(a10.y, a11.y) * dx + vec2f(b10.x, b11.x) * Y7),
                 dot(z5, vec2f(a12.x, a13.x) + vec2f(a12.y, a13.y) * dx + vec2f(b12.x, b13.x) * Y7));
  let D1 = vec2f(dot(z5, vec2f(a10.z, a11.z)), dot(z5, vec2f(a12.z, a13.z)));
  let E1 = vec2f(dot(z5, vec2f(b10.y, b11.y)), dot(z5, vec2f(b12.y, b13.y)));
  let W1 = vec2f(dot(z5, vec2f(a10.w, a11.w)), dot(z5, vec2f(a12.w, a13.w)));
  if (all(Y2 + vec2i(15, 119) < u.Y13)) {
    let q0 = (Y9 + 0) * u.Y13.x + Y2.x + t.x; let r0: vec2f = vec2f(Y18[q0], Y18[wh + q0]);
    let q1 = (Y9 + 1) * u.Y13.x + Y2.x + t.x; let r1: vec2f = vec2f(Y18[q1], Y18[wh + q1]);
    let q2 = (Y9 + 2) * u.Y13.x + Y2.x + t.x; let r2: vec2f = vec2f(Y18[q2], Y18[wh + q2]);
    let q3 = (Y9 + 3) * u.Y13.x + Y2.x + t.x; let r3: vec2f = vec2f(Y18[q3], Y18[wh + q3]);
    { let p = vec2i(Y2.x + t.x, Y9 + 0); let i = q0; let z33 = r0;
    let vy = (f32(p.y) + 0.5) * 0.125 - 0.5;
    var Y6 = vy - floor(vy);
    if (vy < 0.0) { Y6 = 0.0; } else if (vy > f32(sz.y - 1)) { Y6 = 1.0; }
    let z6 = vec2f(1.0 - Y6, Y6);
    let dy = vec2f(vy - f32(y0), vy - f32(y1));
    let ey = vy - clamp(vy, 0.0, f32(sz.y - 1));
    let Y8 = Y6 * (1.0 - Y6) + ey * ey;
    var o: vec2f;
    { let z19 = dot(z6, W0);
      let d = dot(z6, C0 + D0 * dy + E0 * Y8) / max(z19, 1e-9) - z33[0];
      o[0] = z33[0] + z19 * clamp(d, -u.k9, u.k9) * h9(abs(d), u.k8); }
    { let z19 = dot(z6, W1);
      let d = dot(z6, C1 + D1 * dy + E1 * Y8) / max(z19, 1e-9) - z33[1];
      o[1] = z33[1] + z19 * clamp(d, -u.k9, u.k9) * h9(abs(d), u.k8); }
    Y19[i] = o.x; Y19[wh + i] = o.y;
    }
    { let p = vec2i(Y2.x + t.x, Y9 + 1); let i = q1; let z33 = r1;
    let vy = (f32(p.y) + 0.5) * 0.125 - 0.5;
    var Y6 = vy - floor(vy);
    if (vy < 0.0) { Y6 = 0.0; } else if (vy > f32(sz.y - 1)) { Y6 = 1.0; }
    let z6 = vec2f(1.0 - Y6, Y6);
    let dy = vec2f(vy - f32(y0), vy - f32(y1));
    let ey = vy - clamp(vy, 0.0, f32(sz.y - 1));
    let Y8 = Y6 * (1.0 - Y6) + ey * ey;
    var o: vec2f;
    { let z19 = dot(z6, W0);
      let d = dot(z6, C0 + D0 * dy + E0 * Y8) / max(z19, 1e-9) - z33[0];
      o[0] = z33[0] + z19 * clamp(d, -u.k9, u.k9) * h9(abs(d), u.k8); }
    { let z19 = dot(z6, W1);
      let d = dot(z6, C1 + D1 * dy + E1 * Y8) / max(z19, 1e-9) - z33[1];
      o[1] = z33[1] + z19 * clamp(d, -u.k9, u.k9) * h9(abs(d), u.k8); }
    Y19[i] = o.x; Y19[wh + i] = o.y;
    }
    { let p = vec2i(Y2.x + t.x, Y9 + 2); let i = q2; let z33 = r2;
    let vy = (f32(p.y) + 0.5) * 0.125 - 0.5;
    var Y6 = vy - floor(vy);
    if (vy < 0.0) { Y6 = 0.0; } else if (vy > f32(sz.y - 1)) { Y6 = 1.0; }
    let z6 = vec2f(1.0 - Y6, Y6);
    let dy = vec2f(vy - f32(y0), vy - f32(y1));
    let ey = vy - clamp(vy, 0.0, f32(sz.y - 1));
    let Y8 = Y6 * (1.0 - Y6) + ey * ey;
    var o: vec2f;
    { let z19 = dot(z6, W0);
      let d = dot(z6, C0 + D0 * dy + E0 * Y8) / max(z19, 1e-9) - z33[0];
      o[0] = z33[0] + z19 * clamp(d, -u.k9, u.k9) * h9(abs(d), u.k8); }
    { let z19 = dot(z6, W1);
      let d = dot(z6, C1 + D1 * dy + E1 * Y8) / max(z19, 1e-9) - z33[1];
      o[1] = z33[1] + z19 * clamp(d, -u.k9, u.k9) * h9(abs(d), u.k8); }
    Y19[i] = o.x; Y19[wh + i] = o.y;
    }
    { let p = vec2i(Y2.x + t.x, Y9 + 3); let i = q3; let z33 = r3;
    let vy = (f32(p.y) + 0.5) * 0.125 - 0.5;
    var Y6 = vy - floor(vy);
    if (vy < 0.0) { Y6 = 0.0; } else if (vy > f32(sz.y - 1)) { Y6 = 1.0; }
    let z6 = vec2f(1.0 - Y6, Y6);
    let dy = vec2f(vy - f32(y0), vy - f32(y1));
    let ey = vy - clamp(vy, 0.0, f32(sz.y - 1));
    let Y8 = Y6 * (1.0 - Y6) + ey * ey;
    var o: vec2f;
    { let z19 = dot(z6, W0);
      let d = dot(z6, C0 + D0 * dy + E0 * Y8) / max(z19, 1e-9) - z33[0];
      o[0] = z33[0] + z19 * clamp(d, -u.k9, u.k9) * h9(abs(d), u.k8); }
    { let z19 = dot(z6, W1);
      let d = dot(z6, C1 + D1 * dy + E1 * Y8) / max(z19, 1e-9) - z33[1];
      o[1] = z33[1] + z19 * clamp(d, -u.k9, u.k9) * h9(abs(d), u.k8); }
    Y19[i] = o.x; Y19[wh + i] = o.y;
    }
    if (t.y > 0 && t.y < 15) {
    let q4 = (Y9 + 4 + 0) * u.Y13.x + Y2.x + t.x; let r4: vec2f = vec2f(Y18[q4], Y18[wh + q4]);
    let q5 = (Y9 + 4 + 1) * u.Y13.x + Y2.x + t.x; let r5: vec2f = vec2f(Y18[q5], Y18[wh + q5]);
    let q6 = (Y9 + 4 + 2) * u.Y13.x + Y2.x + t.x; let r6: vec2f = vec2f(Y18[q6], Y18[wh + q6]);
    let q7 = (Y9 + 4 + 3) * u.Y13.x + Y2.x + t.x; let r7: vec2f = vec2f(Y18[q7], Y18[wh + q7]);
    { let p = vec2i(Y2.x + t.x, Y9 + 4 + 0); let i = q4; let z33 = r4;
    let vy = (f32(p.y) + 0.5) * 0.125 - 0.5;
    var Y6 = vy - floor(vy);
    if (vy < 0.0) { Y6 = 0.0; } else if (vy > f32(sz.y - 1)) { Y6 = 1.0; }
    let z6 = vec2f(1.0 - Y6, Y6);
    let dy = vec2f(vy - f32(y0), vy - f32(y1));
    let ey = vy - clamp(vy, 0.0, f32(sz.y - 1));
    let Y8 = Y6 * (1.0 - Y6) + ey * ey;
    var o: vec2f;
    { let z19 = dot(z6, W0);
      let d = dot(z6, C0 + D0 * dy + E0 * Y8) / max(z19, 1e-9) - z33[0];
      o[0] = z33[0] + z19 * clamp(d, -u.k9, u.k9) * h9(abs(d), u.k8); }
    { let z19 = dot(z6, W1);
      let d = dot(z6, C1 + D1 * dy + E1 * Y8) / max(z19, 1e-9) - z33[1];
      o[1] = z33[1] + z19 * clamp(d, -u.k9, u.k9) * h9(abs(d), u.k8); }
    Y19[i] = o.x; Y19[wh + i] = o.y;
    }
    { let p = vec2i(Y2.x + t.x, Y9 + 4 + 1); let i = q5; let z33 = r5;
    let vy = (f32(p.y) + 0.5) * 0.125 - 0.5;
    var Y6 = vy - floor(vy);
    if (vy < 0.0) { Y6 = 0.0; } else if (vy > f32(sz.y - 1)) { Y6 = 1.0; }
    let z6 = vec2f(1.0 - Y6, Y6);
    let dy = vec2f(vy - f32(y0), vy - f32(y1));
    let ey = vy - clamp(vy, 0.0, f32(sz.y - 1));
    let Y8 = Y6 * (1.0 - Y6) + ey * ey;
    var o: vec2f;
    { let z19 = dot(z6, W0);
      let d = dot(z6, C0 + D0 * dy + E0 * Y8) / max(z19, 1e-9) - z33[0];
      o[0] = z33[0] + z19 * clamp(d, -u.k9, u.k9) * h9(abs(d), u.k8); }
    { let z19 = dot(z6, W1);
      let d = dot(z6, C1 + D1 * dy + E1 * Y8) / max(z19, 1e-9) - z33[1];
      o[1] = z33[1] + z19 * clamp(d, -u.k9, u.k9) * h9(abs(d), u.k8); }
    Y19[i] = o.x; Y19[wh + i] = o.y;
    }
    { let p = vec2i(Y2.x + t.x, Y9 + 4 + 2); let i = q6; let z33 = r6;
    let vy = (f32(p.y) + 0.5) * 0.125 - 0.5;
    var Y6 = vy - floor(vy);
    if (vy < 0.0) { Y6 = 0.0; } else if (vy > f32(sz.y - 1)) { Y6 = 1.0; }
    let z6 = vec2f(1.0 - Y6, Y6);
    let dy = vec2f(vy - f32(y0), vy - f32(y1));
    let ey = vy - clamp(vy, 0.0, f32(sz.y - 1));
    let Y8 = Y6 * (1.0 - Y6) + ey * ey;
    var o: vec2f;
    { let z19 = dot(z6, W0);
      let d = dot(z6, C0 + D0 * dy + E0 * Y8) / max(z19, 1e-9) - z33[0];
      o[0] = z33[0] + z19 * clamp(d, -u.k9, u.k9) * h9(abs(d), u.k8); }
    { let z19 = dot(z6, W1);
      let d = dot(z6, C1 + D1 * dy + E1 * Y8) / max(z19, 1e-9) - z33[1];
      o[1] = z33[1] + z19 * clamp(d, -u.k9, u.k9) * h9(abs(d), u.k8); }
    Y19[i] = o.x; Y19[wh + i] = o.y;
    }
    { let p = vec2i(Y2.x + t.x, Y9 + 4 + 3); let i = q7; let z33 = r7;
    let vy = (f32(p.y) + 0.5) * 0.125 - 0.5;
    var Y6 = vy - floor(vy);
    if (vy < 0.0) { Y6 = 0.0; } else if (vy > f32(sz.y - 1)) { Y6 = 1.0; }
    let z6 = vec2f(1.0 - Y6, Y6);
    let dy = vec2f(vy - f32(y0), vy - f32(y1));
    let ey = vy - clamp(vy, 0.0, f32(sz.y - 1));
    let Y8 = Y6 * (1.0 - Y6) + ey * ey;
    var o: vec2f;
    { let z19 = dot(z6, W0);
      let d = dot(z6, C0 + D0 * dy + E0 * Y8) / max(z19, 1e-9) - z33[0];
      o[0] = z33[0] + z19 * clamp(d, -u.k9, u.k9) * h9(abs(d), u.k8); }
    { let z19 = dot(z6, W1);
      let d = dot(z6, C1 + D1 * dy + E1 * Y8) / max(z19, 1e-9) - z33[1];
      o[1] = z33[1] + z19 * clamp(d, -u.k9, u.k9) * h9(abs(d), u.k8); }
    Y19[i] = o.x; Y19[wh + i] = o.y;
    }
    }
    return;
  }
  for (var j = 0; j < 4; j++) {
    let p = vec2i(Y2.x + t.x, Y9 + j);
    if (any(p >= u.Y13)) { continue; }
    let i = p.y * u.Y13.x + p.x;
    let z33: vec2f = vec2f(Y18[i], Y18[wh + i]);
    let vy = (f32(p.y) + 0.5) * 0.125 - 0.5;
    var Y6 = vy - floor(vy);
    if (vy < 0.0) { Y6 = 0.0; } else if (vy > f32(sz.y - 1)) { Y6 = 1.0; }
    let z6 = vec2f(1.0 - Y6, Y6);
    let dy = vec2f(vy - f32(y0), vy - f32(y1));
    let ey = vy - clamp(vy, 0.0, f32(sz.y - 1));
    let Y8 = Y6 * (1.0 - Y6) + ey * ey;
    var o: vec2f;
    { let z19 = dot(z6, W0);
      let d = dot(z6, C0 + D0 * dy + E0 * Y8) / max(z19, 1e-9) - z33[0];
      o[0] = z33[0] + z19 * clamp(d, -u.k9, u.k9) * h9(abs(d), u.k8); }
    { let z19 = dot(z6, W1);
      let d = dot(z6, C1 + D1 * dy + E1 * Y8) / max(z19, 1e-9) - z33[1];
      o[1] = z33[1] + z19 * clamp(d, -u.k9, u.k9) * h9(abs(d), u.k8); }
    Y19[i] = o.x; Y19[wh + i] = o.y;
  }
  if (t.y > 0 && t.y < 15) {
  for (var j = 0; j < 4; j++) {
    let p = vec2i(Y2.x + t.x, Y9 + 4 + j);
    if (any(p >= u.Y13)) { continue; }
    let i = p.y * u.Y13.x + p.x;
    let z33: vec2f = vec2f(Y18[i], Y18[wh + i]);
    let vy = (f32(p.y) + 0.5) * 0.125 - 0.5;
    var Y6 = vy - floor(vy);
    if (vy < 0.0) { Y6 = 0.0; } else if (vy > f32(sz.y - 1)) { Y6 = 1.0; }
    let z6 = vec2f(1.0 - Y6, Y6);
    let dy = vec2f(vy - f32(y0), vy - f32(y1));
    let ey = vy - clamp(vy, 0.0, f32(sz.y - 1));
    let Y8 = Y6 * (1.0 - Y6) + ey * ey;
    var o: vec2f;
    { let z19 = dot(z6, W0);
      let d = dot(z6, C0 + D0 * dy + E0 * Y8) / max(z19, 1e-9) - z33[0];
      o[0] = z33[0] + z19 * clamp(d, -u.k9, u.k9) * h9(abs(d), u.k8); }
    { let z19 = dot(z6, W1);
      let d = dot(z6, C1 + D1 * dy + E1 * Y8) / max(z19, 1e-9) - z33[1];
      o[1] = z33[1] + z19 * clamp(d, -u.k9, u.k9) * h9(abs(d), u.k8); }
    Y19[i] = o.x; Y19[wh + i] = o.y;
  }
  }
}
`;
  const Y42 = 8, Y43 = 3, Y44 = 4;
  const Y48 = [[16, 120], [16, 120]];
  const PRESETS = {"quality-8": [0.12, 0.25, 0.6, 0.9, 0.3, 0.6, 1.5, 3.0, 1.25, 1.5], "quality-10": [0.12, 0.25, 0.6, 0.9, 0.3, 0.6, 1.5, 3.0, 1.25, 1.5], "quality-12": [0.12, 0.25, 0.6, 0.9, 0.3, 0.6, 1.5, 3.0, 1.25, 1.5], "compressed-8": [0.2, 0.4, 0.75, 1.1, 0.3, 0.6, 1.5, 3.0, 1.25, 1.5], "compressed-10": [0.8, 1.6, 1.5, 2.2, 0.3, 0.6, 3.0, 6.0, 2.5, 3.0], "compressed-12": [3.2, 6.4, 3.0, 4.4, 0.3, 0.6, 6.0, 12.0, 5.0, 6.0]};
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
