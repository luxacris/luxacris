# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""The GLSL -> WGSL translation of the plugins' browser scripts (luxacris/web_glsl.py): each construct
the player's generators emit, and a refusal for anything else (docs/dev/browser-processing.md)."""
import pytest

from luxacris import web_glsl
from luxacris.web_glsl import Untranslatable, translate

PASS = 'layout(local_size_x = 8, local_size_y = 4) in;\nvoid main() {\n@BODY@\n}\n'


def body(text, glue=None):
    return translate(PASS.replace('@BODY@', text), glue)


def lines(wgsl):
    return [x.strip() for x in wgsl.split('\n') if x.strip()]


def test_the_entry_point_its_workgroup_size_and_builtins():
    out = lines(body('  ivec2 lc = ivec2(gl_LocalInvocationID.xy);\n  int k = int(gl_LocalInvocationIndex);'
                     '\n  ivec2 g = ivec2(gl_WorkGroupID.xy);'))
    assert out[0] == '@compute @workgroup_size(8, 4)'
    assert out[1] == web_glsl.ENTRY + ' {'
    assert out[2:5] == ['var lc: vec2i = vec2i(lid.xy);', 'var k: i32 = i32(lix);', 'var g: vec2i = vec2i(wid.xy);']


def test_macros_and_the_glue_are_expanded():
    src = '#define CELLS ((IMG + (R - 1)) / R)\n#define R 2\n' + PASS.replace('@BODY@', '  ivec2 c = CELLS - 1;')
    assert 'var c: vec2i = ((u.img + (2 - 1)) / 2) - 1;' in translate(src, {'IMG': 'u.img'})


def test_function_like_macros_are_expanded_at_their_calls():
    src = ('#define F16(v) uintBitsToFloat((floatBitsToUint(v) + 0x1000u) & 0xFFFFE000u)\n'
           + PASS.replace('@BODY@', '  float tile[4];\n  int o = 1;\n#define T(dx, dy) tile[o + (dy) * 2 + (dx)]\n'
                                    '  float a = T(0, -1), b = F16(T(-1, 0) + 1.);'))
    out = lines(translate(src))
    assert 'var a: f32 = tile[o + (-1) * 2 + (0)];' in out
    assert 'var b: f32 = bitcast<f32>((bitcast<u32>(tile[o + (0) * 2 + (-1)] + 1.) + 0x1000u) & 0xFFFFE000u);' in out


def test_function_like_glue_maps_the_players_texture_access():
    # The caller's glue may be function-like (a texture read, an image store); its parameters are no
    # names of the caller's, so the pass may use them.
    glue = {'texelFetch(t, q, l)': 'LOADRAW(q)', 'imageStore(i, p, v)': 'STORE(p, v)', 'HOOKED_size': 'u.size'}
    out = lines(translate(PASS.replace('@BODY@', '  ivec2 q = ivec2(HOOKED_size) - 1;\n'
                                                 '  vec4 v = texelFetch(HOOKED_raw, q, 0);\n'
                                                 '  imageStore(out_image, q, v);'), glue, names=('LOADRAW', 'STORE')))
    assert out[2:5] == ['var q: vec2i = vec2i(u.size) - 1;', 'var v: vec4f = LOADRAW(q);', 'STORE(q, v);']


def test_the_global_invocation_id_takes_its_own_entry_point():
    out = lines(body('  ivec2 p = ivec2(gl_GlobalInvocationID.xy);'))
    assert out[1] == web_glsl.ENTRY_GLOBAL + ' {'
    assert out[2] == 'var p: vec2i = vec2i(gid.xy);'
    # A pass without it keeps the entry point the other passes have (their scripts unchanged).
    assert lines(body('  int k = 1;'))[1] == web_glsl.ENTRY + ' {'


def test_one_statement_bodies_of_for_and_else():
    out = lines(translate('const int B = 4, TS = B + 2;\nshared float tile[TS * TS];\n'
                          'layout(local_size_x = 4, local_size_y = 4) in;\nvoid main() {\n'
                          '  for (int i = int(gl_LocalInvocationIndex); i < TS * TS; i += B * B)\n'
                          '    tile[i] = 0.;\n  float x;\n  if (tile[0] > 0.)\n    x = 1.;\n  else\n    x = 2.;\n}\n'))
    assert 'const TS: i32 = B + 2;' in out
    assert 'var<workgroup> tile: array<f32, TS * TS>;' in out
    assert 'for (var i: i32 = i32(lix); i < TS * TS; i += B * B) { tile[i] = 0.; }' in out
    assert out[out.index('if (tile[0] > 0.) { x = 1.; }') + 1] == 'else { x = 2.; }'


def test_a_helper_function_may_assign_its_parameters():
    src = ('uint cidx(ivec2 c) { c = clamp(c, ivec2(0), N - 1); return uint(c.y * N.x + c.x); }\n'
           + PASS.replace('@BODY@', '  uint i = cidx(ivec2(1, 2));'))
    out = lines(translate(src, {'N': 'u.n'}))
    assert out[:5] == ['fn cidx(c_: vec2i) -> u32 {', 'var c = c_;', 'c = clamp(c, vec2i(0), u.n - 1);',
                       'return u32(c.y * u.n.x + c.x);', '}']


def test_declarations_arrays_and_shared_tiles():
    out = lines(translate('layout(local_size_x = 8, local_size_y = 8) in;\nshared vec4 sf[4][10][11];\n'
                          'shared float px[20][21];\nvoid main() {\n  vec4 t[4];\n'
                          '  int py = min(1, 2), px0 = 3 * 4;\n  vec2 u0 = vec2(0.), u1 = vec2(1.);\n'
                          '  const float KN[3] = float[3](0.0, 0.5, 1.0);\n  float m = 0.;\n}\n'))
    assert 'var<workgroup> sf: array<array<array<vec4f, 11>, 10>, 4>;' in out
    assert 'var<workgroup> px: array<array<f32, 21>, 20>;' in out
    assert 'var t: array<vec4f, 4>;' in out
    assert out[out.index('var py: i32 = min(1, 2);') + 1] == 'var px0: i32 = 3 * 4;'
    assert 'var u0: vec2f = vec2f(0.);' in out and 'var u1: vec2f = vec2f(1.);' in out
    assert 'var m: f32 = 0.;' in out
    # A table of literals goes to module scope, before the entry point.
    table = 'const KN: array<f32, 3> = array<f32, 3>(0.0, 0.5, 1.0);'
    assert out.index(table) < out.index('@compute @workgroup_size(8, 8)')


def test_the_conditional_operator_becomes_select():
    out = body('  int phs = 1;\n  vec4 a = (phs == 0 ? vec4(1.) : (phs == 1 ? vec4(2.) : vec4(3.)));\n'
               '  vec2 rv = (phs & 1) == 0 ? a.xz : a.yw;')
    assert 'var a: vec4f = (select((select(vec4f(3.), vec4f(2.), phs == 1)), vec4f(1.), phs == 0));' in out
    assert 'var rv: vec2f = select(a.yw, a.xz, (phs & 1) == 0);' in out


def test_vector_relations_packing_and_barriers():
    out = body('  ivec2 c = ivec2(1);\n  if (any(greaterThanEqual(c, ivec2(2)))) return;\n'
               '  if (all(lessThan(c, ivec2(3)))) {\n    barrier();\n  } else if (c.x == 0) {\n'
               '    uint p = packHalf2x16(vec2(1.));\n  } else {\n    vec2 h = unpackHalf2x16(0u);\n  }')
    out = lines(out)
    assert 'if (any((c >= vec2i(2)))) { return; }' in out
    assert 'if (all((c < vec2i(3)))) {' in out and 'workgroupBarrier();' in out
    assert 'else if (c.x == 0) {' in out and 'else {' in out
    assert 'var p: u32 = pack2x16float(vec2f(1.));' in out and 'var h: vec2f = unpack2x16float(0u);' in out


def test_a_compound_assignment_to_a_swizzle_goes_component_by_component():
    out = lines(body('  vec3 m = vec3(0.);\n  vec4 v = vec4(1.);\n  m.xy += v.xz + v.yw;\n  m.z += v.x;'))
    k = out.index('{ let sw1_ = v.xz + v.yw;')
    assert out[k + 1:k + 4] == ['m.x += sw1_.x;', 'm.y += sw1_.y;', '}']
    assert 'm.z += v.x;' in out


def test_loops():
    out = lines(body('  for (int k = int(gl_LocalInvocationIndex); k < 400; k += 64) {\n'
                     '    ivec2 q = ivec2(k % 20, k / 20);\n  }'))
    assert 'for (var k: i32 = i32(lix); k < 400; k += 64) {' in out


def test_conditional_blocks_keep_the_branch_whose_condition_holds():
    """#if/#elif/#else/#endif on whether a macro (or a number) equals a number, nested; a branch not
    kept defines nothing."""
    src = ('#define K 1\n#if K == 0\n#define V 1.\n#elif K != 1\n#define V 2.\n#else\n#if 2 == 2\n#define V 3.\n'
           '#endif\n#endif\n' + PASS.replace('@BODY@', '#if K == 1\n  float a = V;\n#else\n  float a = 4.;\n#endif'))
    out = lines(translate(src))
    assert out[2:] == ['var a: f32 = 3.;', '}']


def test_a_for_or_else_whose_body_is_a_for_with_a_block():
    out = lines(body('  float x = 0.;\n  for (int j = 0; j < 2; j++)\n    for (int i = 0; i < 3; i++) {\n      x += 1.;\n'
                     '    }\n  if (x > 1.) {\n    x = 0.;\n  } else\n    for (int i = 0; i < 2; i++) {\n      x -= 1.;\n    }\n'
                     '  x = 2.;'))
    assert out[3:] == ['for (var j: i32 = 0; j < 2; j++) {', 'for (var i: i32 = 0; i < 3; i++) {', 'x += 1.;', '}', '}',
                       'if (x > 1.) {', 'x = 0.;', '}', 'else {', 'for (var i: i32 = 0; i < 2; i++) {', 'x -= 1.;', '}',
                       '}', 'x = 2.;', '}']


def test_a_vector_of_one_scalar_per_component_converts_each_to_its_type():
    """GLSL's constructor converts its arguments (an int into a float vector), WGSL's takes them of its
    type: each argument becomes the vector's scalar, but a number WGSL takes as one; a vector among
    them (fewer arguments than components) is left as it is."""
    out = lines(body('  int i = 1;\n  float f = 2.;\n  vec2 a = vec2(i, i + 1);\n  ivec3 b = ivec3(f, -2, 1.5);\n'
                     '  vec4 c = vec4(a, 1., 0.);\n  vec2 d = vec2(1, -2.5e1);\n  uvec2 e = uvec2(3u, 1);'))
    assert 'var a: vec2f = vec2f(f32(i), f32(i + 1));' in out
    assert 'var b: vec3i = vec3i(i32(f), -2, i32(1.5));' in out
    assert 'var c: vec4f = vec4f(a, 1., 0.);' in out
    assert 'var d: vec2f = vec2f(1, -2.5e1);' in out
    assert 'var e: vec2u = vec2u(3u, 1);' in out


def test_mix_choosing_by_a_vector_relation_becomes_select():
    out = lines(body('  vec3 a = vec3(1.), b = vec3(2.);\n  vec3 c = mix(a, b, greaterThan(a, vec3(0.5)));\n'
                     '  vec3 d = mix(a, b, 0.25);'))
    assert 'var c: vec3f = select(a, b, (a > vec3f(0.5)));' in out
    assert 'var d: vec3f = mix(a, b, 0.25);' in out


def test_numbers_given_to_clamp_min_and_max_for_a_vector_are_that_vector():
    """Where the call's value is a vector (a declared vector's initialiser, a value assigned to one, a
    function's return value), each number among its arguments, and its calls', is that vector; a
    scalar's call and a call inside a larger expression keep theirs."""
    src = ('vec3 f(vec3 v) {\n  v = clamp(v, 0., 2.);\n  return max(v, 0.);\n}\n' +
           PASS.replace('@BODY@', '  vec4 a = clamp(vec4(2.), 0., 1.);\n  a = min(max(a, 0.25), 0.75);\n'
                                  '  float s = clamp(a.x, 0., 1.);\n  vec3 m = f(a.xyz) * max(s, 0.5);'))
    out = lines(translate(src))
    assert 'v = clamp(v, vec3f(0.), vec3f(2.));' in out
    assert 'return max(v, vec3f(0.));' in out
    assert 'var a: vec4f = clamp(vec4f(2.), vec4f(0.), vec4f(1.));' in out
    assert 'a = min(max(a, vec4f(0.25)), vec4f(0.75));' in out
    assert 'var s: f32 = clamp(a.x, 0., 1.);' in out
    assert 'var m: vec3f = f(a.xyz) * max(s, 0.5);' in out


@pytest.mark.parametrize('construct, why', [
    ('#extension GL_X : require', 'preprocessor'),
    ('#undef F', 'preprocessor'),
    # Conditional blocks: only a macro's or number's equality to a number, each #if closed, one #else last.
    ('#if F > 0\n#endif', 'preprocessor condition: F > 0'),
    ('#if F == 0\n#endif', 'preprocessor condition: F == 0'),
    ('#define F 0\n#if F == 0\n  float y = 1.;', '#if without its #endif'),
    ('#else\n  float y = 1.;', 'preprocessor line: #else'),
    ('#endif', 'preprocessor line: #endif'),
    ('#if 1 == 1\n#else\n#elif 1 == 0\n#endif', 'preprocessor line: #elif'),
    ('#if 1 == 1\n#else\n#else\n#endif', 'preprocessor line: #else'),
    ('  float x = 0.;\n  for (int i = 0; i < 2; i++) for {\n  }', 'for: for'),
    ('#define F(x) (x * 2.)\n  float a = F(1., 2.);', r'F\(\) with 2 arguments, its macro takes 1'),
    ('#define F(x) F(x)\n  float a = F(1.);', 'a macro that expands without end'),
    ('  float gid = 1.;', 'a name the translation reserves: gid'),
    ('  vec4 c = texture(tex, vec2(0.));', 'untranslated GLSL'),
    ('  dvec4 z = dvec4(0.);', 'untranslated GLSL'),
    ('  float y = mod(1., 2.);', 'a call to mod()'),
    ('  while (true) { }', 'block'),
    ('  vec4 a = vec4(0.);\n  a.xy = vec2(1.);', 'assignment to a swizzle'),
    ('  /* note */ float y = 1.;', 'block comment'),
    ('}\n  float y = 1.', 'a statement without ";"'),
    ('  float y = 1.;\n}\n}', 'unbalanced braces'),
    # WGSL rounds halves to even, GLSL either way: not passed through.
    ('  float b = round(2.5);', r'a call to round\(\)'),
    # A name nothing declares (a new macro or function of the player's glue).
    ('  float a = S8 * 2.;', 'a name nothing declares: S8'),
    ('  float a = NEWGLUE(1.);', r'a call to NEWGLUE\(\)'),
    ('  float a = clip;', 'a name nothing declares: clip'),
    # A table of literals moves to the module scope only when nothing else in the pass has its name.
    ('  float w = 2.;\n  if (w == 0.) {\n    const float w = 1.;\n  }', 'a constant table w with another'),
    ('  float K[2] = float[2](5., 6.);\n  { const float K[2] = float[2](1., 2.); }', 'a constant table K'),
    ('  { const float K = 1.; }\n  { const float K = 2.; }', 'a constant table K'),
    # Names the translation writes itself, and WGSL's own.
    ('  int lix = 3;\n  int k = int(gl_LocalInvocationIndex);', 'reserves: lix'),
    ('  vec2 sw1_ = vec2(0.);', 'reserves: sw1_'),
    ('  float let = 2.;', 'a declaration of let, a WGSL name'),
    # A one-statement body that is itself a control statement: WGSL needs its braces, and a dangling else
    # would attach to the other if.
    ('  float x = 0.;\n  if (x > 0.)\n    if (x > 1.)\n      x = 1.;\n  else\n    x = 2.;',
     'a one-statement body that is itself if'),
    ('  float x = 0.;\n  for (int i = 0; i < 2; i++)\n    for (int j = 0; j < 2; j++)\n      x += 1.;',
     'a one-statement body that is itself for'),
    ('  float x = 0.;\n  if (x > 0.)\n    x = 1.;\n  else\n    for (int i = 0; i < 2; i++) x += 1.;',
     'a one-statement body that is itself for'),
    ('  float x = 0.;\n  if (x > 0.)\n    while (x > 0.) x -= 1.;', 'a one-statement body that is itself while'),
])
def test_anything_else_is_refused(construct, why):
    with pytest.raises(Untranslatable, match=why):
        translate(PASS.replace('@BODY@', construct))


def test_the_glue_names_are_exact_and_the_preludes_own_are_reserved():
    """The caller names what its prelude defines for the pass (names) and what the pass may not
    mention (reserved); the glue's uniforms (rst in rst.img) are reserved too."""
    src = PASS.replace('@BODY@', '  float v = LOADPIX(ivec2(0)) + f32(IMG.x);\n  STOREPIX(ivec2(0), v);')
    out = translate(src, {'IMG': 'rst.img'}, names=('LOADPIX', 'STOREPIX'), reserved=('srcY',))
    assert 'var v: f32 = LOADPIX(vec2i(0)) + f32(rst.img.x);' in out
    with pytest.raises(Untranslatable, match=r'a call to STOREPIX\(\)'):
        translate(src, {'IMG': 'rst.img'}, names=('LOADPIX',))
    with pytest.raises(Untranslatable, match='reserves: srcY'):
        translate(PASS.replace('@BODY@', '  float v = srcY[0];'), reserved=('srcY',))
    with pytest.raises(Untranslatable, match='reserves: rst'):
        translate(PASS.replace('@BODY@', '  if (true) { const float rst = 1.; }'), {'IMG': 'rst.img'})
    with pytest.raises(Untranslatable, match='a declaration of LOADPIX, a name of the glue'):
        translate(PASS.replace('@BODY@', '  float LOADPIX = 1.;'), names=('LOADPIX',))


@pytest.mark.parametrize('helper, why', [
    ('float f(float x) { float x_ = x; return x_; }', 'reserves: x_'),
    ('float select(float a, float b, bool c) { return a; }', 'a declaration of select, a WGSL name'),
    ('float f(float x) { return x; }\nfloat f(vec2 x) { return x.x; }', 'a second function f'),
    ('float f(float x[2]) { return x[0]; }', 'function parameters'),
])
def test_helpers_that_clash_with_the_translation_are_refused(helper, why):
    with pytest.raises(Untranslatable, match=why):
        translate(helper + '\n' + PASS.replace('@BODY@', '  float a = 1.;'))


def test_a_pass_needs_its_entry_point_and_workgroup_size():
    with pytest.raises(Untranslatable, match='workgroup size'):
        translate('void main() {\n}\n')
    with pytest.raises(Untranslatable, match='no entry point'):
        translate('layout(local_size_x = 8, local_size_y = 8) in;\n')
