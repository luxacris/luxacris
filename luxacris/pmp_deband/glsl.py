# SPDX-License-Identifier: GPL-3.0-only
# Copyright 2026 The Lux Acris authors

G0 = r'''
struct Q0 { float n, Q70, Q71, Q67, Q68, Q69, m, gx, gy, V; };

Q0 Q1() { return Q0(0.,0.,0.,0.,0.,0.,0.,0.,0.,0.); }

vec2 Q2(float Q67, float Q68, float Q69, float bx, float by) {
    float tr = Q67 + Q69, det = Q67 * Q69 - Q68 * Q68;
    if (det > 1e-6 * tr * tr) return vec2(Q69 * bx - Q68 * by, Q67 * by - Q68 * bx) / det;
    return tr > 0. ? vec2(bx, by) / tr : vec2(0.);
}

Q0 Q3(Q0 c0, Q0 c1, Q0 c2, Q0 c3, float h) {
    float o = 0.5 * h;
    Q0 c[4] = Q0[4](c0, c1, c2, c3);
    vec2 off[4] = vec2[4](vec2(-o, -o), vec2(o, -o), vec2(-o, o), vec2(o, o));
    float N = 0.; vec2 P = vec2(0.);
    for (int k = 0; k < 4; k++) { N += c[k].n; P += c[k].n * (off[k] + vec2(c[k].Q70, c[k].Q71)); }
    if (N <= 0.) return Q1();
    float iN = 1. / N;
    P *= iN;
    vec2 d[4];
    float Q67 = 0., Q68 = 0., Q69 = 0., a = 0.;
    for (int k = 0; k < 4; k++) {
        d[k] = off[k] + vec2(c[k].Q70, c[k].Q71) - P;
        Q67 += c[k].n * (c[k].Q67 + d[k].x * d[k].x);
        Q68 += c[k].n * (c[k].Q68 + d[k].x * d[k].y);
        Q69 += c[k].n * (c[k].Q69 + d[k].y * d[k].y);
        a += c[k].n * c[k].m;
    }
    Q67 *= iN; Q68 *= iN; Q69 *= iN; a *= iN;
    float bx = 0., by = 0.;
    for (int k = 0; k < 4; k++) {
        float dm = c[k].m - a;
        bx += c[k].n * (d[k].x * dm + c[k].Q67 * c[k].gx + c[k].Q68 * c[k].gy);
        by += c[k].n * (d[k].y * dm + c[k].Q68 * c[k].gx + c[k].Q69 * c[k].gy);
    }
    vec2 g = Q2(Q67, Q68, Q69, bx * iN, by * iN);
    float V = 0.;
    for (int k = 0; k < 4; k++) {
        float r = a + g.x * d[k].x + g.y * d[k].y - c[k].m;
        float ex = g.x - c[k].gx, ey = g.y - c[k].gy;
        V += c[k].n * (c[k].V + r * r + c[k].Q67 * ex * ex + 2. * c[k].Q68 * ex * ey + c[k].Q69 * ey * ey);
    }
    return Q0(N, P.x, P.y, Q67, Q68, Q69, a, g.x, g.y, V * iN);
}

float Q4(float v, vec2 lh) { return clamp((lh.y - v) / (lh.y - lh.x), 0., 1.); }

float Q5(Q0 c, float side) {
    float nf = side * side;
    return Q4(c.V * nf / (nf - 3.), Q25) * Q4(1. - c.n / nf, Q27);
}

float Q6(Q0 c) { return c.m - c.gx * c.Q70 - c.gy * c.Q71; }
'''

G1 = r'''
Q0 Q10(Q0 c0, Q0 c1, Q0 c2, Q0 c3, float h) {
    float vh = (h * h - 1.) / 12., vB = vh + h * h * 0.25, o = 0.5 * h;
    float m = (c0.m + c1.m + c2.m + c3.m) * 0.25;
    float gx = ((c1.m + c3.m - c0.m - c2.m) * o * 0.25 + (c0.gx + c1.gx + c2.gx + c3.gx) * 0.25 * vh) / vB;
    float gy = ((c2.m + c3.m - c0.m - c1.m) * o * 0.25 + (c0.gy + c1.gy + c2.gy + c3.gy) * 0.25 * vh) / vB;
    float V = 0.;
    #define Q11(c, sx, sy) { float r = c.m - m - gx * (sx * o) - gy * (sy * o); float ex = c.gx - gx, ey = c.gy - gy; V += c.V + r * r + vh * (ex * ex + ey * ey); }
    Q11(c0, -1., -1.) Q11(c1, 1., -1.) Q11(c2, -1., 1.) Q11(c3, 1., 1.)
    #undef Q11
    float nf = 4. * h * h;
    return Q0(nf, 0., 0., vB, 0., vB, m, gx, gy, V * 0.25);
}
Q0 Q12(ivec2 s, float h) {
    Q0 a = Q8(s), b = Q8(s + ivec2(1, 0)), c = Q8(s + ivec2(0, 1)), d = Q8(s + ivec2(1, 1));
    float full = h * h;
    if (min(min(a.n, b.n), min(c.n, d.n)) >= full) return Q10(a, b, c, d, h);
    return Q3(a, b, c, d, h);
}
'''

G2 = r'''
layout(local_size_x = 8, local_size_y = 8) in;
shared float Q13[8][8]; shared float Q14[8][8]; shared float Q15[8][8]; shared float Q16[8][8];
shared float Q17[8][8]; shared float Q18[8][8]; shared float Q19[8][8];
shared float Q20[8][8]; shared float Q21[8][8]; shared float Q22[8][8];
void Q7(ivec2 t, Q0 c) {
    Q13[t.y][t.x] = c.m; Q14[t.y][t.x] = c.gx; Q15[t.y][t.x] = c.gy; Q16[t.y][t.x] = c.V;
    Q17[t.y][t.x] = c.n; Q18[t.y][t.x] = c.Q70; Q19[t.y][t.x] = c.Q71;
    Q20[t.y][t.x] = c.Q67; Q21[t.y][t.x] = c.Q68; Q22[t.y][t.x] = c.Q69;
}
Q0 Q8(ivec2 t) {
    return Q0(Q17[t.y][t.x], Q18[t.y][t.x], Q19[t.y][t.x], Q20[t.y][t.x], Q21[t.y][t.x],
                Q22[t.y][t.x], Q13[t.y][t.x], Q14[t.y][t.x], Q15[t.y][t.x], Q16[t.y][t.x]);
}
void main() {
    ivec2 t = ivec2(gl_LocalInvocationID.xy);
    ivec2 g = ivec2(gl_WorkGroupID.xy);
    Q7(t, Q38(g * 8 + t));
    barrier();
    Q0 r = Q1();
    if (all(lessThan(t, ivec2(4)))) {
        ivec2 s = t * 2;
        r = Q3(Q8(s), Q8(s + ivec2(1, 0)), Q8(s + ivec2(0, 1)), Q8(s + ivec2(1, 1)), 32.);
        Q39(g * 4 + t, r);
    }
    barrier();
    if (all(lessThan(t, ivec2(4)))) Q7(t, r);
    barrier();
    if (all(lessThan(t, ivec2(2)))) {
        ivec2 s = t * 2;
        r = Q3(Q8(s), Q8(s + ivec2(1, 0)), Q8(s + ivec2(0, 1)), Q8(s + ivec2(1, 1)), 64.);
        Q40(g * 2 + t, r);
    }
    barrier();
    if (all(lessThan(t, ivec2(2)))) Q7(t, r);
    barrier();
    if (t.x == 0 && t.y == 0) {
        r = Q3(Q8(ivec2(0, 0)), Q8(ivec2(1, 0)), Q8(ivec2(0, 1)), Q8(ivec2(1, 1)), 128.);
        Q41(g, r);
    }
}
'''

G3 = r'''
layout(local_size_x = 8, local_size_y = 8) in;
void main() {
    ivec2 p = ivec2(gl_GlobalInvocationID.xy);
    ivec2 sz = Q44;
    if (any(greaterThanEqual(p, sz))) return;
    float side = Q43;
    Q0 c = Q42(p);
    float w = Q5(c, side);
    float hx = 0., hy = 0.;
    {
        float num = 0., den = 0.;
        if (p.x + 1 < sz.x) { Q0 q = Q42(p + ivec2(1, 0)); float wq = Q5(q, side); num += wq * (q.gx - c.gx); den += wq; }
        if (p.x > 0)        { Q0 q = Q42(p - ivec2(1, 0)); float wq = Q5(q, side); num += wq * (c.gx - q.gx); den += wq; }
        hx = den > 1e-6 ? num / den / side : 0.;
        num = 0.; den = 0.;
        if (p.y + 1 < sz.y) { Q0 q = Q42(p + ivec2(0, 1)); float wq = Q5(q, side); num += wq * (q.gy - c.gy); den += wq; }
        if (p.y > 0)        { Q0 q = Q42(p - ivec2(0, 1)); float wq = Q5(q, side); num += wq * (c.gy - q.gy); den += wq; }
        hy = den > 1e-6 ? num / den / side : 0.;
    }
    float v = Q6(c) - 0.5 * (side * side - 1.) / 12. * (hx + hy);
    Q45(p, vec4(v, c.gx, c.gy, w));
}
'''

G4 = r'''
vec2 Q46(ivec2 p, vec4 f) {
    ivec2 sz = Q51;
    float num = 0., den = 0., hx = 0., hy = 0.;
    if (p.x + 1 < sz.x) { vec4 q = Q53(p + ivec2(1, 0)); num += q.w * (q.y - f.y); den += q.w; }
    if (p.x > 0)        { vec4 q = Q53(p - ivec2(1, 0)); num += q.w * (f.y - q.y); den += q.w; }
    hx = den > 1e-6 ? num / den / Q52 : 0.;
    num = 0.; den = 0.;
    if (p.y + 1 < sz.y) { vec4 q = Q53(p + ivec2(0, 1)); num += q.w * (q.z - f.z); den += q.w; }
    if (p.y > 0)        { vec4 q = Q53(p - ivec2(0, 1)); num += q.w * (f.z - q.z); den += q.w; }
    hy = den > 1e-6 ? num / den / Q52 : 0.;
    return vec2(hx, hy);
}

vec4 Q47(ivec2 child, float K) {
    ivec2 sz = Q51;
    vec2 u = (vec2(child) + 0.5) / K - 0.5;
    vec2 fl = floor(u);
    ivec2 i0 = clamp(ivec2(fl), ivec2(0), sz - 1);
    ivec2 i1 = clamp(i0 + 1, ivec2(0), sz - 1);
    vec2 fr = u - fl;
    fr = mix(fr, vec2(0.), lessThan(u, vec2(0.)));
    fr = mix(fr, vec2(1.), greaterThan(u, vec2(sz - 1)));
    float am = 0., agx = 0., agy = 0., ahx = 0., ahy = 0., aw = 0.;
    for (int j = 0; j < 2; j++) for (int i = 0; i < 2; i++) {
        ivec2 q = ivec2(i == 0 ? i0.x : i1.x, j == 0 ? i0.y : i1.y);
        float bw = (i == 0 ? 1. - fr.x : fr.x) * (j == 0 ? 1. - fr.y : fr.y);
        vec4 f = Q53(q);
        float b = bw * f.w;
        if (b <= 0.) continue;
        vec2 h = Q46(q, f);
        vec2 dd = (u - vec2(q)) * Q52;
        am += b * (f.x + f.y * dd.x + f.z * dd.y);
        agx += b * f.y; agy += b * f.z; ahx += b * h.x; ahy += b * h.y; aw += b;
    }
    float den = max(aw, 1e-9);
    vec2 ex = u - clamp(u, vec2(0.), vec2(sz - 1));
    vec2 tt = fr * (1. - fr) + ex * ex;
    float m = am / den + 0.5 * Q52 * Q52 * (tt.x * ahx + tt.y * ahy) / den;
    return vec4(m, (agx + Q52 * ex.x * ahx) / den, (agy + Q52 * ex.y * ahy) / den, aw);
}
'''

G5 = r'''
layout(local_size_x = 8, local_size_y = 8) in;
void main() {
    ivec2 p = ivec2(gl_GlobalInvocationID.xy);
    if (any(greaterThanEqual(p, Q55))) return;
    float side = Q54;
    Q0 c = Q56(p);
    vec4 pf = Q47(p, 2.);
    float Q66 = pf.x + pf.y * c.Q70 + pf.z * c.Q71;
    float ex = c.gx - pf.y, ey = c.gy - pf.z;
    float D = (c.m - Q66) * (c.m - Q66) + c.Q67 * ex * ex + 2. * c.Q68 * ex * ey + c.Q69 * ey * ey;
    float ok = Q5(c, side);
    float Q64 = pf.w * Q4(sqrt(max(D, 0.)), Q26) * ok;
    float Q65 = ok * (1. - Q64);
    float fw = Q64 + Q65;
    float s = max(fw, 1e-9);
    Q45(p, vec4((Q64 * pf.x + Q65 * Q6(c)) / s, (Q64 * pf.y + Q65 * c.gx) / s,
                   (Q64 * pf.z + Q65 * c.gy) / s, fw));
}
'''
