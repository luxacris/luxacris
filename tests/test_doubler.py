# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Shader generation of the Double luma doublers (luxacris.doubler), with small random-weight nets of
every family, in the shipped format (tests/doubler_nets)."""
import json
from pathlib import Path
import re

import pytest


from luxacris import doubler
from luxacris.doubler import glsl, shader as S

NETS = Path(__file__).resolve().parent / 'doubler_nets'
FAMILIES = ('plain', 'split', 'dw', 'gate', 'hr', 'streamed')


def net(name):
    return json.loads((NETS / f'{name}.json').read_text())


def hooks(text):
    return re.findall(r'//!HOOK (\w+)\n//!DESC ([^\n]*)\n//!WHEN ([^\n]*)\n', text)


def passes(text):
    """The GLSL of every pass: what libplacebo compiles and caches."""
    return [re.sub(r'^//!.*$', '', block, flags=re.M) for block in text.split('//!HOOK')[1:]]


def shared_bytes(src):
    total = 0
    for kind, dims in re.findall(r'shared (vec4|float) \w+((?:\[\d+\])+);', src):
        n = 1
        for x in re.findall(r'\d+', dims):
            n *= int(x)
        total += n * (16 if kind == 'vec4' else 4)
    return total


@pytest.mark.parametrize('family', FAMILIES)
def test_every_pass_hooks_luma_and_is_gated_on_size_and_enlargement(family):
    text = S.generate_net(net(family), 1920, 1080, 8)
    found = hooks(text)
    assert found and len(found) == text.count('//!HOOK')
    assert {k for k, _, _ in found} == {'LUMA'}
    # the picture's plane, also as Vulkan Video's padded one (1920x1088), and enlarged by > 1.6 (Rescale's
    # policy)
    assert S.ACTIVATE == 1.6
    assert {when for *_, when in found} == {'HOOKED.w 1919 > HOOKED.w 1984 < * HOOKED.h 1079 > * HOOKED.h 1144 < * '
                                           'OUTPUT.w NATIVE_CROPPED.w 1.6 * > OUTPUT.h NATIVE_CROPPED.h 1.6 * > * *'}
    assert all(desc.startswith('DBL ') for _, desc, _ in found)
    # only the last pass writes the doubled plane; the others chain through dummy textures
    assert text.count('//!WIDTH HOOKED.w 2 *') == 1
    assert text.count('//!SAVE DBL_') == len(found) - 1


@pytest.mark.parametrize('family', FAMILIES)
def test_groupshared_memory_fits_d3d11(family):
    for src in passes(S.generate_net(net(family), 1920, 1080, 8)):
        assert shared_bytes(src) <= 32768


def test_wide_inputs_run_as_input_channel_passes():
    d = net('split')                # 32 -> 32: two 16-output slices, each in two 16-input parts
    names = [p['name'] for p in glsl.plan(d, 640, 360)[0]]
    assert names == ['L0', 'L1s0k0', 'L1s0k1', 'L1s1k0', 'L1s1k1', 'L2']
    srcs = {p['name']: p['src'] for p in glsl.plan(d, 640, 360)[0]}
    # the first part starts from the bias, the later part adds the partial sum and activates
    assert 'max(a0, vec4(0.))' not in srcs['L1s0k0'] and 'max(a0, vec4(0.))' in srcs['L1s0k1']
    assert 'vec4 a0 = vec4(0.);' in srcs['L1s0k1']
    old = glsl.IN_SPLIT
    try:
        glsl.IN_SPLIT = None
        assert [p['name'] for p in glsl.plan(d, 640, 360)[0]] == ['L0', 'L1s0', 'L1s1', 'L2']
    finally:
        glsl.IN_SPLIT = old


def test_in_split_policy():
    assert [glsl.in_split(c) for c in (8, 16, 24, 32, 48, 64, 80)] == [None, None, None, 16, 16, 16, 16]
    assert [glsl.in_split(c, 2) for c in (8, 16, 24, 32)] == [None, 8, 8, 8]     # CReLU: twice the inputs


def test_separable_gated_and_late_upsampling_passes():
    assert [p['name'] for p in glsl.plan(net('dw'), 640, 360)[0]] == ['L0', 'D1', 'L1', 'D2', 'L2', 'L3']
    assert [p['name'] for p in glsl.plan(net('gate'), 640, 360)[0]] == ['L0', 'L1', 'L2']   # gates in the epilogues
    saved = glsl.GATE_OUT
    try:
        glsl.GATE_OUT = 0
        assert [p['name'] for p in glsl.plan(net('gate'), 640, 360)[0]] == ['L0', 'L1', 'G1', 'L2']
    finally:
        glsl.GATE_OUT = saved
    assert 'exp(-g0)' in glsl.plan(net('gate'), 640, 360)[0][0]['src']     # the first gate runs in L0
    assert [p['name'] for p in glsl.plan(net('hr'), 640, 360)[0]][-1] == 'HR'
    text = S.generate_net(net('dw'), 1920, 1080, 8)
    assert '//!BUFFER DBL_FC' in text and text.count('//!BIND DBL_FC') == text.count('//!HOOK')


def test_streaming_model_has_a_dynamic_strength():
    text = S.generate_net(net('streamed'), 1920, 1080, 8, sigma=3.0)
    assert '//!PARAM dbl_sigma' in text and '//!TYPE DYNAMIC float' in text
    assert re.search(r'//!MAXIMUM [^\n]*\n3\.0\n', text)
    assert text.count('#define SIGMA dbl_sigma') == text.count('//!HOOK')
    assert '//!PARAM dbl_sigma' not in S.generate_net(net('plain'), 1920, 1080, 8)


@pytest.mark.parametrize('family', FAMILIES)
def test_only_the_picture_of_a_padded_plane_is_doubled(family):
    """Vulkan Video's H.264 planes carry the macroblock padding (1920x1088 for 1080p). Every
    read is clamped to the picture (dbl_w x dbl_h); the last pass writes the whole doubled
    plane, so libplacebo's crop maps onto the doubled picture and the padding rows repeat its
    edge instead of holding stale texels."""
    text = S.generate_net(net(family), 1920, 1080, 8)
    for name, value in (('dbl_w', 1920), ('dbl_h', 1080)):
        assert re.search(rf'//!PARAM {name}\n//!DESC [^\n]*\n//!TYPE DYNAMIC int\n//!MINIMUM 1\n//!MAXIMUM 16384\n{value}\n', text)
    assert text.count('#define IMG min(ivec2(HOOKED_size), ivec2(dbl_w, dbl_h))') == text.count('//!HOOK')
    *inner, last = passes(text)
    assert 'cell, OUTC)' in last and 'cell, CELLS)' not in last
    assert all('cell, OUTC)' not in p for p in inner)
    assert 'IMG - 1' in last                     # the base and its taps read the clamped picture


def test_pass_text_is_shared_by_every_size_of_a_bucket():
    d = net('split')
    a = passes(S.generate_net(d, 1280, 720, 8))
    b = passes(S.generate_net(d, 1024, 576, 8))
    assert a == b
    assert passes(S.generate_net(d, 1280, 720, 10)) != a     # bit depth sets the code scale


@pytest.mark.parametrize('w,h,bucket', [(1280, 720, 0), (1920, 1080, 1), (2560, 1440, 2), (3840, 2160, None)])
def test_feature_buffers_come_in_size_buckets(w, h, bucket):
    d = net('split')
    sizes = {int(n) for n in re.findall(r'//!VAR uvec4 F[AB]\[(\d+)\]', S.generate_net(d, w, h, 8))}
    need = w * h * glsl.buffer_channels(d)[0] // 8
    (n,) = sizes
    assert n >= need
    if bucket is not None:
        bw, bh = S.BUCKETS[bucket]
        assert n == bw * bh * glsl.buffer_channels(d)[0] // 8
    else:
        assert n == need


def test_doubles_only_enlarged_pictures():
    assert doubler.doubles((1920, 1080), (3840, 2160))
    assert not doubler.doubles((1920, 1080), (2200, 1240))      # below the gate, 1.6x
    assert doubler.ACTIVATE == 1.6
    assert not doubler.doubles((1920, 1080), (3072, 1728))      # exactly 1.6x: not more than the gate
    assert doubler.doubles((1920, 1080), (3074, 1730))          # just past it on both axes
    assert not doubler.doubles((1920, 1080), (3074, 1728))      # past it on one axis only
    assert not doubler.doubles((1920, 1080), (3840, 1080))
    assert not doubler.doubles(None, (3840, 2160))


def test_auto_never_takes_double_stream_and_double_stream_follows_restores_preset(monkeypatch):
    """Double Stream is opt-in only: Auto takes Double Movie whatever Restore's
    Auto decides, with b.json shipped or not. Chosen, Double Stream runs at the strength of the Restore
    preset that applies (Auto's pick or one picked by hand), else at the detail strength; it waits while
    Restore's Auto has not decided."""
    from luxacris.rca.auto import Choice as RcaChoice
    sdr = doubler.VideoFormat(1920, 1080, 8, False)
    hdr = doubler.VideoFormat(1920, 1080, 10, True)
    stream = RcaChoice('compressed', 'starved H.264')
    remux = RcaChoice(None, 'Blu-ray remux')
    undecided = RcaChoice(None, '')
    for ships in (False, True):
        monkeypatch.setattr(doubler, 'shipped', lambda model, s=ships: model == 'clean' or s)
        for rca in (None, stream, remux, undecided):
            assert doubler.choose('auto', sdr, rca) == doubler.choose('clean', hdr, rca) == doubler.Choice('clean', None, '')
    assert doubler.choose('streamed', sdr, stream) == doubler.Choice('streamed', doubler.SIGMA['compressed']['sdr'], 'starved H.264')
    assert doubler.choose('streamed', hdr, stream).sigma == doubler.SIGMA['compressed']['hdr']
    assert doubler.choose('streamed', sdr, RcaChoice('detail', '')).sigma == doubler.SIGMA['detail']['sdr']
    assert doubler.choose('streamed', sdr, None) == doubler.Choice('streamed', doubler.SIGMA['detail']['sdr'], '')
    assert doubler.choose('streamed', hdr, remux) == doubler.Choice('streamed', doubler.SIGMA['detail']['hdr'], 'Blu-ray remux')
    assert doubler.choose('streamed', sdr, undecided) == doubler.Choice(None, None, '')
    # Double Max is its own Upscaling choice: always the max model, whatever Auto decides
    assert doubler.choose('max', sdr, stream) == doubler.choose('max', hdr, None) == doubler.Choice('max', None, '')
    # the streaming strengths are the artifact remover's presets
    from luxacris.rca.shader import PRESETS
    assert doubler.SIGMA == PRESETS


def test_matrix_core_passes():
    d = net('split')                # 32 -> 32 hidden layer: one matrix-core pass per 16-output slice
    old = glsl.MMA
    try:
        glsl.MMA = True
        ps = glsl.plan(d, 640, 360)[0]
        text = S.generate_net(d, 640, 360, 8)
    finally:
        glsl.MMA = old
    assert [p['name'] for p in ps] == ['L0', 'L1s0', 'L1s1', 'L2']
    mm = [p for p in ps if p.get('sbuf')]
    assert [p['groups'] for p in mm] == [(40, 90)] * 2 and all(p['threads'] == (64, 1) for p in mm)
    # B blocks: 2 input chunks x 9 taps x 16 x 16 halves; weight (out 1, in 17, tap 0) at chunk 1
    w = d['W'][1][0]
    assert len(mm[0]['sbuf']) == 2 * 9 * 256
    assert mm[0]['sbuf'][(1 * 9 + 0) * 256 + 1 * 16 + 1] == w[1][17][0][0]
    assert mm[1]['sbuf'][4 * 256 + 3 * 16 + 2] == w[16 + 2][3][1][1]
    # planar() must leave the shared-memory indices alone
    for p in mm:
        assert not re.search(r's[AC]\[[^\]]*NPIX', p['src'])
        assert 'coopMatMulAdd' in p['src']
    assert '//!COMPUTE 1 1 64 1' in text and '//!BIND DBL_S1' in text and '#define' not in text.split('//!HOOK')[0]
    assert re.search(r'//!BUFFER DBL_S1\n//!VAR uvec4 WS_L1s0\[576\]\n//!STORAGE\n[0-9a-f]+\n', text)
    assert 'coopMatLoad(B, WS_L1s0,' in text


def test_matrix_core_gate_runs_in_the_epilogue():
    d = net('gate')
    try:
        glsl.use_mma()
        ps = glsl.plan(d, 640, 360)[0]
    finally:
        glsl.use_mma(False)
    names = [p['name'] for p in ps]
    assert names[0] == 'L0' and not [n for n in names if n.startswith('G')]
    mid = [p for p in ps if p.get('sbuf')]
    assert mid and all('exp(-g0)' in p['src'] for p in mid[:-1] or mid)


def test_matrix_core_variant_is_scoped_to_one_shader():
    d = net('split')
    mm = S.generate_net(d, 1920, 1080, 8, mma=True)
    plain = S.generate_net(d, 1920, 1080, 8)
    assert 'coopMatMulAdd' in mm and 'GL_KHR_cooperative_matrix' in mm
    assert 'coopmat' not in plain and not glsl.MMA          # the global state is restored
    assert S.generate_net(d, 1920, 1080, 8, mma=False) == plain


def test_wide_gated_layer_gates_in_its_last_input_part():
    """A 32-wide gated layer split over inputs: the partial sum in 16-output slices, then one
    pass with every output that gates (no separate gate pass)."""
    d = net('split')
    d['arch'] = dict(d['arch'], gate=1)
    d['gates'] = [[[[0.01] * 32 for _ in range(32)], [0.0] * 32] for _ in range(2)]
    ps = glsl.plan(d, 640, 360)[0]
    assert [p['name'] for p in ps] == ['L0', 'L1s0k0', 'L1s1k0', 'L1k1', 'L2']
    assert all('exp(-g7)' in p['src'] for p in ps if p['name'] in ('L0', 'L1k1'))
    assert not any('exp(' in p['src'] for p in ps if p['name'].endswith('k0'))



def _wm_col(wbuf, k, c):
    """Column c of matrix k of a pass's std140 mat4 uniform block (column-major floats)."""
    return wbuf[16 * k + 4 * c:16 * k + 4 * c + 4]


def test_phase_and_strength_tables_live_in_the_uniform_block():
    """B's per-phase bias and sigma tables are read from the pass's uniform block (a constant
    buffer on D3D11), not GLSL const arrays: FXC turned those into indexable temporaries and wide
    B layers failed to compile on D3D11 (error X4505, more than 4096 temporaries). Every column
    index is a constant; the layout reproduces the tables exactly."""
    d = net('streamed')
    text = S.generate_net(d, 1920, 1080, 8)
    for src in passes(text):
        assert not re.search(r'const vec4 (PH|CG|CU)\[', src)
    ps, _ = glsl.plan(d, 1920, 1080, False)
    l0 = ps[0]
    wb, src = l0['wbuf'], l0['src']
    C, g = d['C'], d['grid']
    n4 = C // 4
    base, m = map(int, re.search(r'int phm = (\d+) \+ \(\(cell\.y % 8\) \* 8 \+ \(cell\.x % 8\)\) \* (\d+);', src).groups())
    assert m == -(-n4 // 4)
    for q in range(n4):
        assert f'vec4 a{q} = WM_L0[phm + {q // 4}][{q % 4}];' in src
    b = d['W'][0][1]
    for py in range(g):
        for px in range(g):
            for q in range(n4):
                want = [b[c] + d['phase'][c][py][px] for c in range(4 * q, 4 * q + 4)]
                got = _wm_col(wb, base + (py * g + px) * m + q // 4, q % 4)
                assert got == pytest.approx(want, abs=1e-6)
    bg, bu = map(int, re.search(r'int cg0 = (\d+) \+ cj \* \d+, cu0 = (\d+) \+ cj \* \d+;', src).groups())
    for j in range(len(d['knots'])):
        for q in range(n4):
            assert _wm_col(wb, bg + j * m + q // 4, q % 4) == pytest.approx(
                [1 + d['cg'][0][c][j] for c in range(4 * q, 4 * q + 4)], abs=1e-6)
            assert _wm_col(wb, bu + j * m + q // 4, q % 4) == pytest.approx(
                [d['cu'][0][c][j] for c in range(4 * q, 4 * q + 4)], abs=1e-6)
    assert len(wb) * 4 <= 65536


def test_the_shipped_movie_shader_text_does_not_change_with_the_table_move():
    """Double Movie (no phase or sigma tables) generates the same text either way."""
    d = S.load_weights('a')
    new = S.generate_net(d, 1920, 1080, 8)
    old = glsl.PH_UBO, glsl.COND_UBO
    glsl.PH_UBO = glsl.COND_UBO = False
    try:
        assert S.generate_net(d, 1920, 1080, 8) == new
    finally:
        glsl.PH_UBO, glsl.COND_UBO = old


def test_cells_per_thread_share_one_copy_of_the_sigma_tables():
    """flex_layer_mid_px (PX > 1, not used by the player: it uses PX = 1) writes the conditioning
    tables into the pass's uniform block once, whatever the cells per thread: the block is the same size."""
    d = json.loads((Path(__file__).parent / 'doubler_nets' / 'streamed.json').read_text())
    assert d.get('knots') is not None
    sizes = [len(glsl._with_wbuf(lambda: glsl.flex_layer_mid_px(d, 1, 'bi', 'bo', px=px), 'L1')['wbuf'])
             for px in (1, 2, 3)]
    assert sizes[0] == sizes[1] == sizes[2] > 0


def test_double_max_is_a_model_of_its_own_and_offered_only_with_its_weights():
    """Double Max (model A60) has its own weights file and Upscaling choice. A build without a model's
    weights does not offer its choice either."""
    from luxacris import config, picture_status as ps
    from luxacris.doubler import shader as dshader
    assert doubler.MODELS['max'] == 'a60' and doubler.MATRIX_ONLY == {'max'}
    assert config.DOUBLER_MAX in config.DOUBLERS and config.DOUBLER in config.DOUBLERS
    shipped = (dshader.WEIGHTS / 'a60.json').is_file()
    assert doubler.shipped('max') == shipped
    assert (config.SCALERS.get(config.DOUBLER_MAX) == 'Double Max · learned') == shipped
    assert ps.DOUBLER_NAMES['max'] == 'Double Max' and ps.SCALER_NAMES[config.DOUBLER_MAX] == 'Double Max'
    assert config.picture_properties(scaler=config.DOUBLER_MAX)['scale'] == config.RESCALE_SCALER
    # Rescale's Double model: Double Max only where the build offers it
    if not shipped:
        with pytest.raises(ValueError):
            config.rescale_policy({'double': config.DOUBLER_MAX})
    for label in list(ps.DOUBLER_NAMES.values()) + [config.SCALERS.get(config.DOUBLER_MAX, '')]:
        assert 'A60' not in label     # docs/dev/names.md


def test_this_build_ships_all_three_doubler_models():
    """The tests that follow whatever weights are present skip or branch without them; this one fails
    when a model's weights (and with them its Upscaling choice) are missing from the tree."""
    assert {model for model in doubler.MODELS if doubler.shipped(model)} == {'clean', 'streamed', 'max'}
