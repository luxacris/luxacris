# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Your shaders' one parser and model (luxacris.user_shaders, design 11.32): what a shader file says, where it
can run, the duplicate check, what each listed shader does now and why, the check's limits and the crash
marker. No Qt: the player's part is tests/test_user_shaders_player.py, the GPU's tests/test_user_shaders_mpv.py."""
import json
from pathlib import Path

import pytest

from luxacris import user_shaders as us
from luxacris.doubler.shader import runs_when
from luxacris.user_shader_check import TAG, tagged_text

FIXTURES = Path(__file__).resolve().parent / 'fixtures' / 'user_shaders'
BODY = 'vec4 hook()\n{\n    return HOOKED_texOff(0);\n}\n'


def shader(*headers, body=BODY):
    return '\n'.join('\n'.join(h) + '\n' + body for h in headers)


def fixture(name):
    return us.read(FIXTURES / name)


# ------------------------------------------------------------------------------------------- the parser

def test_the_parser_reads_every_block_as_libplacebo_does():
    text = ('// a comment before the first directive is skipped\n'
            '//!PARAM strength\n//!DESC How strong\n//!TYPE DYNAMIC float\n//!MINIMUM 0.0\n//!MAXIMUM 2.0\n1.0\n'
            '//!TEXTURE LUT\n//!SIZE 4 4\n//!FORMAT rgba8\n//!FILTER LINEAR\n00ff00ff\n'
            '//!BUFFER STATE\n//!VAR float last\n//!STORAGE\n\n'
            '  //!HOOK LUMA\n  //!HOOK CHROMA\n//!BIND HOOKED\n//!BIND LUT\n//!SAVE MINE\n//!DESC my pass\n'
            '//!WIDTH HOOKED.w 2 *\n//!HEIGHT HOOKED.h\n//!WHEN strength 0 >\n//!COMPONENTS 1\n//!COMPUTE 16 16\n'
            + BODY)
    s = us.parse(text)
    assert s.problems == ()
    [p] = s.passes
    assert p.hooks == ('LUMA', 'CHROMA') and p.binds == ('HOOKED', 'LUT') and p.save == 'MINE'
    assert (p.desc, p.width, p.height, p.when, p.components, p.compute) == (
        'my pass', 'HOOKED.w 2 *', 'HOOKED.h', 'strength 0 >', 1, (16, 16))
    assert p.writes == ('MINE',) and p.sized
    [t], [b], [param] = s.textures, s.buffers, s.params
    assert (t.name, t.size, t.format, t.filter) == ('LUT', (4, 4), 'rgba8', 'LINEAR')
    assert (b.name, b.vars, b.storage) == ('STATE', ('float last',), True)
    assert (param.name, param.type, param.dynamic, param.default, param.minimum) == ('strength', 'float', True, '1.0', '0.0')
    assert s.names() == ('my pass', 'MINE', 'LUT', 'STATE') and s.hooks == ('LUMA', 'CHROMA')
    assert s.descriptions() == ['my pass']


@pytest.mark.parametrize('text, problem', [
    ('// nothing\nvoid main() {}\n', 'no //!HOOK pass'),
    (shader(['//!HOOK NOWHERE']), '//!HOOK NOWHERE: mpv has no such hook'),
    (shader(['//!HOOK MAIN', '//!COLOR red']), '//!COLOR is not an mpv shader directive'),
    (shader(['//!DESC no hook']), 'a pass without //!HOOK'),
    (shader(['//!HOOK MAIN', '//!WIDTH HOOKED.w *']), '//!WIDTH has "*" without its operands'),
    (shader(['//!HOOK MAIN', '//!WHEN OUTPUT.w HOOKED.w']), '//!WHEN does not come to one value'),
    (shader(['//!HOOK MAIN', '//!WHEN unknown_param 1 >']), 'which is not a number, a size or a parameter'),
    (shader(['//!HOOK MAIN', '//!COMPONENTS 7']), '//!COMPONENTS 7 is not 1 to 4'),
    ('//!TEXTURE T\n//!FORMAT rgba8\n00\n' + shader(['//!HOOK MAIN']), 'texture T has no //!SIZE'),
])
def test_what_it_cannot_read_is_said(text, problem):
    problems = us.parse(text).problems
    assert any(problem in p for p in problems), problems


def test_a_byte_order_mark_and_tabs_read_as_libplacebo_reads_them(tmp_path):
    text = (FIXTURES / 'tint.glsl').read_text(encoding='utf-8')
    path = tmp_path / 'bom.glsl'
    path.write_bytes(b'\xef\xbb\xbf' + text.encode('utf-8'))
    read, shader = us.read(path)
    assert not read.startswith(us.BOM) and shader.problems == () and shader.key == us.content_key(text)
    assert us.parse(us.BOM + text).passes == us.parse(text).passes
    tabbed = text.replace('//!HOOK MAIN', '//!HOOK\tMAIN').replace('//!DESC test tint', '//!DESC\t test tint')
    s = us.parse(tabbed)
    assert s.problems == () and s.hooks == ('MAIN',) and s.passes[0].desc == 'test tint'
    # the copies the player and the check write keep it as it is
    gated = us.parse(us.gated_text(us.BOM + tabbed.replace('//!HOOK\tMAIN', '//!HOOK\tMAIN\n//!WHEN\t1'), '2'))
    assert gated.problems == () and gated.passes[0].when == '1 2 *'
    tagged, count = tagged_text(us.BOM + tabbed)
    assert count == 1 and us.parse(tagged).passes[0].desc == f'{TAG} 1' and 'test tint' not in tagged


def test_line_ends_do_not_make_another_shader():
    text = (FIXTURES / 'tint.glsl').read_text(encoding='utf-8')
    assert us.content_key(text) == us.content_key(text.replace('\n', '\r\n'))
    assert us.parse(text.replace('\n', '\r\n')).passes == us.parse(text).passes
    assert us.content_key(text) != us.content_key(text + ' ')


def test_a_big_or_binary_file_is_refused_without_being_read_whole(tmp_path, monkeypatch):
    monkeypatch.setattr(us, 'MAX_BYTES', 1024)
    text = (FIXTURES / 'tint.glsl').read_text(encoding='utf-8')
    big = tmp_path / 'video.mkv'
    big.write_bytes(b'// x\n' * 400)
    reads = []

    class Counted:
        def __init__(self, file):
            self.file = file

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            self.file.close()

        def read(self, size=-1):
            data = self.file.read(size)
            reads.append(len(data))
            return data

        def __getattr__(self, name):
            return getattr(self.file, name)
    with monkeypatch.context() as patch:
        patch.setattr(us, 'open', lambda path, mode='r', *a, **k: Counted(open(path, mode, *a, **k)), raising=False)
        assert us.read(big) == (None, 'not an mpv shader: larger than 0 MB')
        assert reads and sum(reads) <= us.MAX_BYTES + 1 < big.stat().st_size      # never read whole
    binary = tmp_path / 'picture.png'
    binary.write_bytes(text.encode('utf-8')[:200] + b'\0\x89PNG')
    assert us.read(binary) == (None, 'not an mpv shader: not a text file')
    # a file that cannot be read has no pass names (the test pack's and the golden-frame tests' reader)
    assert us.descriptions(binary) == [] and us.descriptions(tmp_path / 'gone.glsl') == []
    lone_cr = tmp_path / 'cr.glsl'
    lone_cr.write_bytes(text.replace('\n', '\r').encode('utf-8'))
    read, s = us.read(lone_cr)
    assert read == text and s.problems == () and us.descriptions(lone_cr) == ['test tint']


def test_the_line_named_for_a_size_is_the_one_that_counts():
    text = shader(['//!HOOK MAIN', '//!BIND HOOKED', '//!WIDTH HOOKED.w 2 *', '//!WIDTH HOOKED.w *'])
    assert us.parse(text).problems == ('line 4: //!WIDTH has "*" without its operands',)


def test_a_size_it_cannot_read_after_scaling_is_said_as_such():
    unknown = us.parse(shader(['//!HOOK SCALED', '//!BIND HOOKED', '//!WIDTH MINE.w']))
    assert us.sizing(unknown) == ('unknown', False)
    assert us.placement_problem(unknown, 'scaled') == us.SIZE_WORDS['unknown']
    # a texture of its own has the size its //!SIZE gives
    lut = us.parse('//!TEXTURE LUT\n//!SIZE 640 360\n//!FORMAT r8\n00\n'
                   + shader(['//!HOOK SCALED', '//!BIND HOOKED', '//!WIDTH LUT.w', '//!HEIGHT LUT.h']))
    assert us.sizing(lut) == ('none', True)
    # an output grading shader that only names its texture in //!WHEN fits Output
    grading = us.parse('//!TEXTURE LUT\n//!SIZE 4 4\n//!FORMAT rgba8\n00\n'
                       + shader(['//!HOOK OUTPUT', '//!BIND HOOKED', '//!BIND LUT', '//!WHEN LUT.w 0 >']))
    assert us.sizing(grading) == ('none', False) and us.fit(grading) == 'output'
    assert us.placement_problem(grading, 'output') == ''
    assert us.placement_problem(lut, 'scaled') == 'it resizes the picture after scaling'


def test_the_rpn_of_mpv():
    sizes = {'HOOKED': (1920, 1080), 'OUTPUT': (3840, 2160)}
    assert us.evaluate_rpn('HOOKED.w 2 *', sizes) == 3840
    assert us.evaluate_rpn('OUTPUT.width HOOKED.width / 1.5 >', sizes) == 1.0
    assert us.evaluate_rpn('OUTPUT.h HOOKED.h = !', sizes) == 1.0
    assert us.evaluate_rpn('HOOKED.w 7 %', sizes) == 1920 % 7
    assert us.evaluate_rpn('s 2 *', sizes, {'s': 0.5}) == 1.0
    assert us.evaluate_rpn('MINE.w', sizes) is None and us.evaluate_rpn('1 +', sizes) is None


@pytest.mark.parametrize('expr', [
    'HOOKED.w 0 / 2 %',         # inf % 2
    '2 0 %',                    # % 0
    '2 HOOKED.w 0 / %',         # 2 % inf
    'HOOKED.w 0 / HOOKED.w 0 / -',
    '1e308 1e308 * 3 %',        # an overflow, then %
    '1e999 2 %',                # a number too big for a float
    '1e308 1e-308 /',
    'HOOKED.w 0 / 0 *',
])
def test_rpn_that_divides_by_zero_or_overflows_never_raises(expr):
    """There is no power operator; every other one with an infinite or zero operand gives a value or None."""
    sizes = {'HOOKED': (1920, 1080)}
    value = us.evaluate_rpn(expr, sizes)
    assert value is None or isinstance(value, float)
    assert us.evaluate_rpn('HOOKED.w 0 /', sizes) == float('inf')


# ---------------------------------------------------------------------------- sizes and placements

LUMA_X15 = shader(['//!HOOK LUMA', '//!BIND HOOKED', '//!WIDTH HOOKED.w 1.5 *', '//!HEIGHT HOOKED.h 1.5 *'])
TO_WINDOW = shader(['//!HOOK MAIN', '//!BIND HOOKED', '//!WIDTH OUTPUT.w', '//!HEIGHT OUTPUT.h',
                    '//!WHEN OUTPUT.w MAIN.w >'])
GATED_X2 = shader(['//!HOOK MAIN', '//!BIND HOOKED', '//!WIDTH MAIN.w 2 *', '//!HEIGHT MAIN.h 2 *',
                   '//!WHEN OUTPUT.w MAIN.w / 1.2 > OUTPUT.h MAIN.h / 1.2 > *'])
TWO_PASS_X2 = shader(['//!HOOK LUMA', '//!BIND HOOKED', '//!SAVE HALF', '//!WIDTH HOOKED.w 2 *'],
                     ['//!HOOK LUMA', '//!BIND HALF', '//!WIDTH HALF.w', '//!HEIGHT HOOKED.h 2 *'])
CHROMA_UP = shader(['//!HOOK CHROMA', '//!BIND HOOKED', '//!BIND LUMA', '//!WIDTH LUMA.w', '//!HEIGHT LUMA.h'])
OWN_SIZE = shader(['//!HOOK MAIN', '//!BIND HOOKED', '//!WIDTH LUT.w'])
SCALED_X2 = shader(['//!HOOK SCALED', '//!BIND HOOKED', '//!WIDTH HOOKED.w 2 *'])
INF_MOD_SIZE = shader(['//!HOOK MAIN', '//!BIND HOOKED', '//!WIDTH HOOKED.w 0 / 2 %'])
INF_MOD_WHEN = shader(['//!HOOK MAIN', '//!BIND HOOKED', '//!WIDTH HOOKED.w 2 *', '//!WHEN HOOKED.w 0 / 2 %'])
INF_WHEN = shader(['//!HOOK MAIN', '//!BIND HOOKED', '//!WIDTH HOOKED.w 2 *', '//!WHEN HOOKED.w 0 /'])


@pytest.mark.parametrize('text, size, fits', [
    ((FIXTURES / 'tint.glsl').read_text(encoding='utf-8'), 'none', 'source'),
    ((FIXTURES / 'double.glsl').read_text(encoding='utf-8'), 'double', 'doubler'),
    ((FIXTURES / 'scaled_tint.glsl').read_text(encoding='utf-8'), 'none', 'scaled'),
    ((FIXTURES / 'output_tint.glsl').read_text(encoding='utf-8'), 'none', 'output'),
    (GATED_X2, 'double', 'doubler'),            # runs only where the picture grows by more than 1.2×
    (TWO_PASS_X2, 'double', 'doubler'),         # through a texture of its own
    (CHROMA_UP, 'none', 'source'),              # a chroma upscaler leaves the picture's size alone
    (LUMA_X15, 'other', None),
    (TO_WINDOW, 'output', None),
    (OWN_SIZE, 'unknown', None),
    (INF_MOD_SIZE, 'unknown', None),            # a size or //!WHEN that divides by zero cannot be read
    (INF_MOD_WHEN, 'unknown', None),
    (INF_WHEN, 'unknown', None),
])
def test_what_a_shader_does_to_the_size_and_where_it_fits(text, size, fits):
    s = us.parse(text)
    assert us.sizing(s)[0] == size
    assert us.fit(s) == fits
    for placement in us.PLACEMENTS:
        assert (us.placement_problem(s, placement) == '') == (placement == fits), placement


def test_a_shader_at_the_wrong_placement_says_where_it_fits_and_is_never_moved():
    _, tint = fixture('tint.glsl')
    _, out = fixture('output_tint.glsl')
    _, double = fixture('double.glsl')
    assert us.placement_problem(out, 'source') == 'it hooks OUTPUT, which runs on the output: it fits Output'
    assert us.placement_problem(tint, 'output') == 'it hooks MAIN, which runs before scaling: it fits Source'
    assert us.placement_problem(double, 'source') == 'it enlarges the picture 2×: it fits Doubler · in place of Double'
    assert us.placement_problem(tint, 'doubler') == 'it does not enlarge the picture 2×: it fits Source'
    assert 'no placement takes it' in us.placement_problem(us.parse(TO_WINDOW), 'source')
    assert us.placement_problem(us.parse(LUMA_X15), 'doubler') == 'it resizes the picture, not exactly 2×'
    assert us.placement_problem(us.parse(SCALED_X2), 'scaled') == 'it resizes the picture after scaling'
    both = us.parse(shader(['//!HOOK MAIN'], ['//!HOOK OUTPUT']))
    assert us.placement_problem(both, 'source').startswith('it hooks OUTPUT') and us.fit(both) is None


def test_a_doubler_is_gated_where_double_runs():
    gate = runs_when(1.6)
    text, _ = fixture('double.glsl')
    gated = us.parse(us.gated_text(text, gate))
    assert gated.problems == () and [p.when for p in gated.passes] == [gate]
    two = us.parse(us.gated_text(GATED_X2, gate))
    assert two.passes[0].when == f'OUTPUT.w MAIN.w / 1.2 > OUTPUT.h MAIN.h / 1.2 > * {gate} *'
    # it still doubles where it runs, and a texture or parameter block is left as it is
    with_lut = '//!TEXTURE LUT\n//!SIZE 1 1\n//!FORMAT r8\n00\n' + text
    assert us.parse(us.gated_text(with_lut, gate)).textures == us.parse(with_lut).textures
    assert us.sizing(gated)[0] == 'double'
    big = us.run_sizes(gated, (1920, 1080), (3840, 2160)).picture
    small = us.run_sizes(gated, (1920, 1080), (2880, 1620)).picture
    assert big == (3840, 2160) and small == (1920, 1080)       # 1.5× is below Double's gate of 1.6×


def test_the_check_names_its_passes_without_changing_them():
    text, s = fixture('tint.glsl')
    tagged, count = tagged_text(text)
    t = us.parse(tagged)
    assert count == 1 and [p.desc for p in t.passes] == [f'{TAG} 1']
    assert [(p.hooks, p.binds, p.width, p.when) for p in t.passes] == \
        [(p.hooks, p.binds, p.width, p.when) for p in s.passes]
    two, n = tagged_text(TWO_PASS_X2)
    assert n == 2 and [p.desc for p in us.parse(two).passes] == [f'{TAG} 1', f'{TAG} 2']


# ------------------------------------------------------------------------------------- duplicates

def test_the_duplicate_check(tmp_path):
    text, s = fixture('tint.glsl')
    copy = tmp_path / 'Tint copy.glsl'
    copy.write_bytes(text.replace('\n', '\r\n').encode('utf-8'))
    listed = [us.Entry(str(FIXTURES / 'tint.glsl'), 'source', True, s.key)]
    assert us.add_problem(listed, str(FIXTURES / 'tint.glsl'), text, s) == 'already in the list'
    assert us.add_problem(listed, str(FIXTURES / '.' / 'TINT.glsl'), text, s) == 'already in the list'
    copied, other = us.read(copy)
    assert us.add_problem(listed, str(copy), copied, other) == \
        'the same shader as tint.glsl, already in the list'
    _, out = fixture('output_tint.glsl')
    assert us.add_problem(listed, str(FIXTURES / 'output_tint.glsl'), '', out) == ''


def test_the_players_own_shaders_are_turned_on_by_their_rows(tmp_path):
    from luxacris import sharpen
    path = sharpen.shader_file('medium', 'sdr', tmp_path)
    text = path.read_text(encoding='utf-8')
    assert us.own_plugin(text) == 'Sharpen'
    assert us.add_problem([], str(path), text, us.parse(text)) == \
        "The player's own Sharpen shader: its row in Post-processing turns it on"
    # each says where it is turned on: Chroma in the Rescale pipeline, the Rescale plugins under Rescale
    assert [us.own_problem(name) for name in ('Chroma', 'Double', 'Upscale', 'Downscale', 'Deband')] == [
        "The player's own Chroma shader: the Rescale pipeline's Chroma upscaler chooses it",
        "The player's own Double shader: Rescale in Post-processing runs it",
        "The player's own Upscale shader: Rescale in Post-processing runs it",
        "The player's own Downscale shader: Rescale in Post-processing runs it",
        "The player's own Deband shader: its row in Post-processing turns it on"]
    from luxacris import upscale
    up = upscale.shader_file(tmp_path)
    up_text = Path(up).read_text(encoding='utf-8')
    assert us.add_problem([], str(up), up_text, us.parse(up_text)) == us.own_problem('Upscale')
    # its pass names alone (the header taken off) still say whose it is: a failure could not be told apart
    from luxacris.app import SHADER_NAMES
    bare = us.parse(text[text.index('//!'):])
    assert us.own_plugin(text[text.index('//!'):]) == '' and us.plugin_named(bare, SHADER_NAMES) == 'sharpen'
    _, tint = fixture('tint.glsl')
    assert us.plugin_named(tint, SHADER_NAMES) == ''


# -------------------------------------------------------------------------------- parameter values

PARAMS = ('//!PARAM strength\n//!DESC How strong\n//!TYPE DYNAMIC float\n//!MINIMUM 0.0\n//!MAXIMUM 2.0\n1.0\n\n'
          '//!PARAM taps\n//!TYPE DEFINE\n  4\n'
          '//!PARAM tone\n//!TYPE ENUM DEFINE\nWARM\nCOOL\n'
          '//!PARAM scale\n//!TYPE CONSTANT float\n2.0\n'
          '//!PARAM count\n//!TYPE uint\n//!MAXIMUM 9\n\n3\n'      # a blank line before its value
          '//!HOOK LUMA\n//!BIND HOOKED\n//!WIDTH HOOKED.w scale *\n//!HEIGHT HOOKED.h scale *\n'
          'vec4 hook() { return HOOKED_texOff(0) * strength; }\n')


def test_a_parameters_number_and_bounds_are_read_as_libplacebo_reads_them():
    s = us.parse(PARAMS)
    assert s.problems == ()
    found = {p.name: (us.param_kind(p), *us.param_range(p)) for p in s.params}
    assert found == {'strength': ('float', (1.0, 0.0, 2.0), ''),
                     'taps': ('int', (4, -2 ** 31, 2 ** 31 - 1), ''),        # DEFINE: an int
                     'tone': (None, None, 'a list of names: the first runs'),
                     'scale': ('float', (2.0, float('-inf'), float('inf')), ''),
                     'count': ('uint', (3, 0, 9), '')}
    tone = next(p for p in s.params if p.name == 'tone')
    assert tone.enum and tone.default == 'WARM\nCOOL'

    def one(*lines):
        return us.param_range(us.parse('\n'.join(lines) + '\n' + shader(['//!HOOK MAIN'])).params[0])
    assert one('//!PARAM v', '//!TYPE vec2', '1.0') == (None, 'a vec2 is not a number')
    assert one('//!PARAM v', '//!TYPE float', 'soft') == (None, "its value 'soft' is not one float number")
    assert one('//!PARAM v', '//!TYPE int', '1.5') == (None, "its value '1.5' is not one int number")
    assert one('//!PARAM v', '//!TYPE float', '1 2') == (None, "its value '1 2' is not one float number")
    assert one('//!PARAM v', '//!TYPE float', '//!MINIMUM low', '1') == (
        None, "its //!MINIMUM 'low' is not one float number")
    assert one('//!PARAM v', '//!TYPE float', '//!MAXIMUM 0.5', '1') == (
        None, 'its value is outside its //!MINIMUM and //!MAXIMUM')
    assert one('//!PARAM v', '//!TYPE float', '//!MINIMUM 2', '1')[0] is None
    assert one('//!PARAM v', '//!TYPE float', 'nan')[0] is None and one('//!PARAM v', '//!TYPE float', 'inf')[0] is None
    assert one('//!PARAM v', '//!TYPE float', '1_0')[0] is None          # Python's float() reads it, libplacebo not
    assert one('//!PARAM v', '//!TYPE float', '.5e-1') == ((0.05, float('-inf'), float('inf')), '')
    # the file's own words without a leading '+' (libplacebo's from_chars reads none)
    assert one('//!PARAM v', '//!TYPE float', '+0.5') == (None, "its value '+0.5' is not one float number")
    assert one('//!PARAM v', '//!TYPE int', '//!MINIMUM +1', '2') == (None, "its //!MINIMUM '+1' is not one int number")
    assert one('//!PARAM v', '//!TYPE int', '-2')[0] == (-2, -2 ** 31, 2 ** 31 - 1)
    # an unsigned int up to 2^32 - 1
    assert one('//!PARAM v', '//!TYPE uint', '4294967295')[0] == (2 ** 32 - 1, 0, 2 ** 32 - 1)
    assert one('//!PARAM v', '//!TYPE uint', '4294967296')[0] is None
    # a float within a 32-bit float: none beyond its largest, none nearer zero than its smallest normal
    assert one('//!PARAM v', '//!TYPE float', '3.4e38')[0][0] == 3.4e38
    assert one('//!PARAM v', '//!TYPE float', '0')[0][0] == 0.0
    for word in ('3.5e38', '-1e39', '1e999', '1e-50', '1e-39'):
        assert one('//!PARAM v', '//!TYPE float', word) == (None, f"its value '{word}' is not one float number")


def test_values_become_the_defaults_of_the_text_that_runs():
    s = us.parse(PARAMS)
    text, changed, applied, ignored = us.with_values(PARAMS, s, {'count': '7', 'strength': '1.5', 'taps': '8',
                                                                 'scale': '1'})
    assert ignored == ()
    assert applied == (('strength', '1.5'), ('taps', '8'), ('scale', '1.0'), ('count', '7'))   # the file's order
    assert '\n1.5\n\n//!PARAM taps' in text and '\n  8\n' in text       # its line, its indent kept
    assert changed.problems == () and changed.key == us.content_key(text) != s.key
    assert {p.name: p.default for p in changed.params} == {'strength': '1.5', 'taps': '8', 'tone': 'WARM\nCOOL',
                                                           'scale': '1.0', 'count': '7'}
    # the sizes read the values: a scale of 1 no longer doubles the picture
    assert us.sizing(s) == ('double', False) and us.sizing(changed) == ('none', False)
    # every other line is the file's
    assert [line for line in text.split('\n') if line.strip() not in ('1.5', '8', '1.0', '7')] == \
        [line for line in PARAMS.split('\n') if line.strip() not in ('1.0', '4', '2.0', '3')]
    # a file saved with Windows line ends and a byte order mark gives the same text
    assert us.with_values(us.BOM + PARAMS.replace('\n', '\r\n'), s, {'strength': '1.5'})[0] == \
        us.with_values(PARAMS, s, {'strength': '1.5'})[0]


def test_a_value_equal_to_the_default_or_that_cannot_run_changes_nothing():
    s = us.parse(PARAMS)
    assert us.with_values(PARAMS, s, {}) == (PARAMS, s, (), ())
    text, same, applied, ignored = us.with_values(PARAMS, s, {'strength': '1', 'scale': '2.0', 'taps': '+4'})
    assert (text, same.key, applied, ignored) == (PARAMS, s.key, (), ())
    text, same, applied, ignored = us.with_values(PARAMS, s, {
        'gone': '1', 'strength': '3', 'taps': '2.5', 'count': '-1', 'tone': '1', 'scale': 'big'})
    assert (text, same.key, applied) == (PARAMS, s.key, ())
    assert dict(ignored) == {'gone': 'the shader has no such parameter now', 'strength': '3.0 is outside 0.0 to 2.0',
                             'taps': "'2.5' is not one int number", 'count': '-1 is outside 0 to 9',
                             'tone': 'a list of names: the first runs', 'scale': "'big' is not one float number"}
    # a value beyond a 32-bit float is none (the window never gives one; a saved list or the other player may)
    assert dict(us.with_values(PARAMS, s, {'scale': '1e39', 'strength': '1e-50'})[3]) == {
        'scale': "'1e39' is not one float number", 'strength': "'1e-50' is not one float number"}
    # one that can run is written beside one that cannot
    text, changed, applied, ignored = us.with_values(PARAMS, s, {'strength': '0.25', 'count': '10'})
    assert applied == (('strength', '0.25'),) and dict(ignored) == {'count': '10 is outside 0 to 9'}
    assert '\n0.25\n' in text and '\n3\n' in text


def test_values_are_saved_with_the_list_and_merged_by_field():
    listed = entries(('tint.glsl', 'source'), ('scaled_tint.glsl', 'scaled'))
    listed[0].params = {'strength': '0.25'}
    saved = us.dump(listed)
    assert '"params"' in saved and saved.count('"params"') == 1          # none written for a shader without values
    back, problems = us.load(saved)
    assert back == listed and problems == []
    back, problems = us.load('[{"path": "a.glsl", "placement": "source", '
                             '"params": {"strength": 0.5, "x y": "1", "on": true, "ok": "2"}}, '
                             '{"path": "b.glsl", "placement": "source", "params": [1]}]')
    assert [e.params for e in back] == [{'strength': '0.5', 'ok': '2'}, {}]
    assert problems == ['a.glsl: some parameter values could not be read: their defaults run',
                        'b.glsl: some parameter values could not be read: their defaults run']
    # numbers saved as numbers are read, and nothing is said
    back, problems = us.load('[{"path": "a.glsl", "placement": "source", "params": {"s": 0.5, "n": 3}}]')
    assert back[0].params == {'s': '0.5', 'n': '3'} and problems == []
    # values set in this window and a switch in the other: both kept; values set in the other alone: theirs
    base = entries(('tint.glsl', 'source'), ('scaled_tint.glsl', 'scaled'))
    mine = entries(('tint.glsl', 'source'), ('scaled_tint.glsl', 'scaled'))
    theirs = entries(('tint.glsl', 'source'), ('scaled_tint.glsl', 'scaled'))
    mine[0].params = {'strength': '0.25'}
    theirs[0].on = False
    theirs[1].params = {'size': '3'}
    merged = us.merge(base, mine, theirs)
    assert [(e.on, e.params) for e in merged] == [(False, {'strength': '0.25'}), (True, {'size': '3'})]


def test_a_shader_with_values_is_checked_again_and_runs_its_own_text(tmp_path):
    text, s = fixture('strength.glsl')
    [e] = entries(('strength.glsl', 'source'))
    verdicts = passed([e])
    assert us.evaluate([e], verdicts=verdicts, gpu='g', api='vulkan')[0].runs
    e.params = {'strength': '0.8'}
    state = us.evaluate([e], verdicts=verdicts, gpu='g', api='vulkan')[0]
    # another text: checked before it runs
    assert (state.runs, state.why, e.off) == (False, us.CHECKING, '')
    assert e.key == state.shader.key == us.content_key(state.text) != s.key
    assert state.values == (('strength', '0.8'),) and state.shader.params[0].default == '0.8'
    verdicts[us.verdict_key(e.key, 'g', 'vulkan')] = us.Verdict(True)
    state = us.evaluate([e], verdicts=verdicts, gpu='g', api='vulkan')[0]
    assert state.runs and state.line() == 'strength.glsl · Source · strength 0.8'
    assert us.info_line([state]) == 'Your shaders: strength.glsl (source, strength 0.8)'
    # back to its defaults: the file's text, whose verdict is kept
    e.params = {}
    state = us.evaluate([e], verdicts=verdicts, gpu='g', api='vulkan')[0]
    assert state.runs and e.key == s.key and state.text == text and state.values == ()
    assert us.info_line([state]) == 'Your shaders: strength.glsl (source)'


def test_a_reason_kept_for_a_text_stays_with_that_text():
    _, s = fixture('strength.glsl')
    [e] = entries(('strength.glsl', 'source'))
    verdicts = passed([e])

    def why():
        return us.evaluate([e], verdicts=verdicts, gpu='g', api='vulkan')[0].why
    e.off = 'failed on this GPU: x'                 # the file's own text failed
    assert why() == 'failed on this GPU: x'
    # a value set: another text, checked and tried; the reason stays with the file's text
    e.params = {'strength': '0.8'}
    assert why() == us.CHECKING and e.off == '' and e.off_texts == {s.key: 'failed on this GPU: x'}
    valued = e.key
    verdicts[us.verdict_key(valued, 'g', 'vulkan')] = us.Verdict(True)
    e.off = us.MPV_STOPPED                          # and that text stopped mpv
    # back to the file's own values: its failure is back; the other's stays with it
    e.params = {}
    assert why() == 'failed on this GPU: x' and e.key == s.key and e.off_texts == {valued: us.MPV_STOPPED}
    e.params = {'strength': '0.8'}
    assert why() == us.MPV_STOPPED and e.off_texts == {s.key: 'failed on this GPU: x'}
    # kept with the list, and by field when two players save
    assert us.load(us.dump([e]))[0] == [e]
    base, theirs = us.Entry(e.path, 'source', True, e.key), us.Entry(e.path, 'source', False, e.key)
    assert us.merge([base], [e], [theirs])[0].off_texts == e.off_texts
    # only the newest few are kept
    e.off_texts = {f'k{i}': 'x' for i in range(20)}
    e.params = {'strength': '0.7'}
    why()
    assert len(e.off_texts) == us.OFF_TEXTS and list(e.off_texts)[-2:] == ['k19', valued]
    # a saved list's reasons that are not text for a text are dropped as it is read
    item = {'path': e.path, 'off_texts': {'k': 'why', '': 'no key', 'e': '', 'n': 5, '7': None}}
    assert us.load(json.dumps([item]))[0][0].off_texts == {'k': 'why'}
    assert us.load(json.dumps([dict(item, off_texts=['k', 'why'])]))[0][0].off_texts == {}


# ------------------------------------------------------------------------------------- what runs

def entries(*items):
    out = []
    for name, placement in items:
        _, s = fixture(name)
        out.append(us.Entry(str(FIXTURES / name), placement, True, s.key))
    return out


def passed(listed, api='vulkan', gpu='g'):
    out = {}
    for e in listed:
        out[us.verdict_key(e.key, gpu, api)] = us.Verdict(True)
    return out


def test_each_shader_runs_or_says_why_not(tmp_path):
    from luxacris.app import SHADER_NAMES
    listed = entries(('tint.glsl', 'source'), ('output_tint.glsl', 'source'), ('double.glsl', 'doubler'),
                     ('scaled_tint.glsl', 'scaled'), ('identity.glsl', 'source'), ('broken.glsl', 'source'),
                     ('unreadable.glsl', 'source'))
    listed.append(us.Entry(str(tmp_path / 'gone.glsl'), 'output'))
    listed[4].on = False
    verdicts = passed(listed)
    verdicts[us.verdict_key(listed[5].key, 'g', 'vulkan')] = us.Verdict(False, 'it does not compile on this GPU: x')
    del verdicts[us.verdict_key(listed[3].key, 'g', 'vulkan')]
    states = us.evaluate(listed, verdicts=verdicts, gpu='g', api='vulkan', patterns=SHADER_NAMES)
    assert [s.runs for s in states] == [True, False, True, False, False, False, False, False]
    assert states[1].why == 'it hooks OUTPUT, which runs on the output: it fits Output'
    assert states[3].why == us.CHECKING and states[3].waiting
    assert states[4].why == '' and not states[4].wanted and states[4].line() == 'identity.glsl · Source · off'
    assert states[5].why == 'it does not compile on this GPU: x'
    assert states[6].why == 'not an mpv shader: line 2: //!HOOK NOWHERE: mpv has no such hook'
    assert states[7].why == 'file not found'
    assert us.row_value(states) == '2 on · 1 checking · 4 off'
    assert us.info_line(states).startswith('Your shaders: tint.glsl (source), double.glsl (doubler), '
                                           'output_tint.glsl off · it hooks OUTPUT')
    # nothing is checked before the renderer is known; Compare turns all off; a doubler needs Double's place
    assert {s.why for s in us.evaluate(listed[:1], verdicts=verdicts, gpu='g', api='')} == {us.NOT_CHECKED}
    assert us.evaluate(listed[:1], verdicts=verdicts, gpu='g', api='vulkan', bypass=True)[0].why == us.COMPARE
    doubler = us.evaluate(listed[2:3], verdicts=verdicts, gpu='g', api='vulkan', double_chosen=False)[0]
    assert doubler.why == us.NO_DOUBLE and not doubler.runs
    # a verdict on another GPU or renderer is not this one's
    assert us.evaluate(listed[:1], verdicts=verdicts, gpu='other', api='vulkan')[0].why == us.CHECKING
    assert us.evaluate(listed[:1], verdicts=verdicts, gpu='g', api='d3d11')[0].why == us.CHECKING
    assert us.row_value([]) == 'None' and us.info_line([]) == ''


def test_one_doubler_takes_doubles_place_and_the_same_text_runs_once(tmp_path):
    text, _ = fixture('double.glsl')
    second = tmp_path / 'also double.glsl'
    second.write_text(text, encoding='utf-8')
    twin = tmp_path / 'other doubler.glsl'
    twin.write_text(text.replace('test doubler', 'other doubler'), encoding='utf-8')
    listed = entries(('double.glsl', 'doubler'))
    listed += [us.Entry(str(second), 'doubler', True, us.content_key(text)),
               us.Entry(str(twin), 'doubler', True, us.content_key(twin.read_text(encoding='utf-8')))]
    states = us.evaluate(listed, verdicts=passed(listed), gpu='g', api='vulkan')
    assert [s.runs for s in states] == [True, False, False]
    assert states[1].why == 'the same shader as double.glsl'
    assert states[2].why == "only one shader can take Double's place, and double.glsl has it"
    # only a shader that is on keeps its twin off: with the first off, the second runs
    listed[0].on = False
    states = us.evaluate(listed, verdicts=passed(listed), gpu='g', api='vulkan')
    assert [s.runs for s in states] == [False, True, False] and states[2].why.endswith('also double.glsl has it')


def test_a_shader_not_checked_waits_for_the_renderer():
    listed = entries(('tint.glsl', 'source'), ('output_tint.glsl', 'output'))
    verdicts = passed(listed[:1])
    # before mpv says which renderer it uses: the one asked for counts; what is not checked on it waits
    states = us.evaluate(listed, verdicts=verdicts, gpu='g', api='vulkan', known=False)
    assert states[0].runs and states[1].why == us.NOT_CHECKED and states[1].waiting
    states = us.evaluate(listed, verdicts=verdicts, gpu='g', api='vulkan', known=True)
    assert states[0].runs and states[1].why == us.CHECKING


def test_a_doubler_kept_off_leaves_doubles_place_and_its_twin_to_the_next(tmp_path):
    text, _ = fixture('double.glsl')
    other = tmp_path / 'other doubler.glsl'
    other.write_text(text.replace('test doubler', 'other doubler'), encoding='utf-8')
    listed = entries(('double.glsl', 'doubler'))
    listed.append(us.Entry(str(other), 'doubler', True, us.content_key(other.read_text(encoding='utf-8'))))
    verdicts = passed(listed)
    # kept off after a failure on this GPU: the next doubler takes Double's place
    listed[0].off = 'failed on this GPU: x'
    states = us.evaluate(listed, verdicts=verdicts, gpu='g', api='vulkan')
    assert [s.runs for s in states] == [False, True] and states[0].why == 'failed on this GPU: x'
    # failed its check: the same
    listed[0].off = ''
    verdicts[us.verdict_key(listed[0].key, 'g', 'vulkan')] = us.Verdict(False, 'it does not compile on this GPU: y')
    states = us.evaluate(listed, verdicts=verdicts, gpu='g', api='vulkan')
    assert [s.runs for s in states] == [False, True]
    # one waiting for its check keeps the place
    del verdicts[us.verdict_key(listed[0].key, 'g', 'vulkan')]
    states = us.evaluate(listed, verdicts=verdicts, gpu='g', api='vulkan')
    assert states[0].why == us.CHECKING and states[1].why.endswith('double.glsl has it') and not states[1].waiting
    # a shader at a placement it does not fit does not keep its twin off
    same = tmp_path / 'same.glsl'
    same.write_text(text, encoding='utf-8')
    wrong = [us.Entry(str(same), 'source', True, us.content_key(text))] + entries(('double.glsl', 'doubler'))
    states = us.evaluate(wrong, verdicts=passed(wrong), gpu='g', api='vulkan')
    assert not states[0].runs and states[0].why.startswith('it enlarges the picture 2×') and states[1].runs


def test_a_kept_reason_holds_until_the_file_changes(tmp_path):
    path = tmp_path / 'mine.glsl'
    text, _ = fixture('tint.glsl')
    path.write_text(text, encoding='utf-8')
    e = us.Entry(str(path), 'source', True, us.content_key(text), off='failed on this GPU: x')
    verdicts = passed([e])
    assert us.evaluate([e], verdicts=verdicts, gpu='g', api='vulkan')[0].why == 'failed on this GPU: x'
    path.write_text(text + '\n// edited\n', encoding='utf-8')
    state = us.evaluate([e], verdicts=verdicts, gpu='g', api='vulkan')[0]
    assert e.off == '' and state.why == us.CHECKING      # the new text is checked before it runs


def test_the_saved_list_and_verdicts():
    listed = entries(('tint.glsl', 'source'), ('double.glsl', 'doubler'))
    listed[1].on, listed[0].off = False, 'x'
    back, problems = us.load(us.dump(listed))
    assert back == listed and problems == []
    back, problems = us.load('[{"path": "a.glsl", "placement": "middle"}, {"placement": "source"}, 3]')
    assert [(e.path, e.placement) for e in back] == [('a.glsl', 'source')]
    assert problems == ["a.glsl: placement 'middle' is not known: Source", 'an entry without a file was left out',
                        'an entry without a file was left out']
    assert us.load('not json') == ([], ['the saved list of your shaders could not be read'])
    verdicts = {f'k{i}': us.Verdict(True, at=i) for i in range(us.MAX_VERDICTS + 5)}
    kept = us.load_verdicts(us.dump_verdicts(verdicts))
    assert len(kept) == us.MAX_VERDICTS and 'k0' not in kept and kept[f'k{us.MAX_VERDICTS + 4}'].ok


def test_the_limits_of_the_check():
    assert us.FRAME_LIMIT_MS == 41.7 and us.COMPILE_LIMIT_S == {'vulkan': 3.4, 'd3d11': 24.7}
    assert us.judge(0.3, 0.1, 'vulkan').ok
    slow = us.judge(0.3, 52.04, 'vulkan')
    assert not slow.ok and slow.why == 'it takes 52.0 ms a frame on this GPU at 1080p → 2160p (limit 41.7 ms)'
    # the first frame judged is the second load's, with mpv's shader cache filled; the cold one is said
    late = us.judge(4.0, 0.1, 'vulkan', cold_s=9.0)
    assert not late.ok and late.why == ('its first frame takes 4.0 s on this GPU with its programs compiled, '
                                        '9.0 s the first time (limit 3.4 s)')
    heavy = us.judge(0.4, 0.1, 'vulkan', cold_s=9.0)
    assert heavy.ok and heavy.cold_s == 9.0           # a slow compile alone is no reason: it compiles once
    assert us.judge(4.0, 0.1, 'd3d11').ok and not us.judge(30.0, 0.1, 'opengl').ok
    assert us.judge(None, None, 'vulkan', 'mpv stopped').why == 'mpv stopped'
    busy = us.judge(0.3, 52.04, 'vulkan', playing=True)
    assert busy.why.endswith('(limit 41.7 ms, measured while a video played)')
    assert us.load_verdicts(us.dump_verdicts({'k': heavy}))['k'] == heavy
    # at the check's second sizes (a shader for pictures shown smaller): said at them
    assert [us.size_label(size) for size in us.CHECK_SIZES] == ['1080p → 2160p', '2160p → 1080p']
    assert slow.size == heavy.size == us.Verdict(True).size == '1080p → 2160p'
    second = us.judge(0.3, 52.04, 'vulkan', size='2160p → 1080p')
    assert second.size == '2160p → 1080p'
    assert second.why == 'it takes 52.0 ms a frame on this GPU at 2160p → 1080p (limit 41.7 ms)'
    assert us.measured_text(late) == 'first frame 4 s, 9 s the first time, 0.1 ms a frame'
    assert us.measured_text(us.Verdict(False, 'x')) == ''
    # a first frame just over the limit is over it: judged, kept and said rounded up to the hundredth; float
    # noise at the limit is not over it (3400 ms less a start time)
    edge = us.judge(3.404, None, 'vulkan')
    assert not edge.ok and edge.compile_s == 3.41
    assert edge.why == 'its first frame takes 3.41 s on this GPU with its programs compiled (limit 3.4 s)'
    assert us.judge(3.4, None, 'vulkan').ok and us.judge(3.4000000000000004, None, 'vulkan').ok
    assert us.judge(24.700000000000003, None, 'd3d11').ok and us.judge(0.123, 0.1, 'vulkan').compile_s == 0.12
    assert us.judge(0.3, None, 'vulkan', size='').size == ''
    assert not us.over_limit(None, 'vulkan') and us.judge(None, 10.0, 'vulkan').ok   # no first frame timed


def test_verdicts_kept_before_the_second_sizes():
    """Verdicts kept before the check had its second sizes were judged at the first; one that passed
    unmeasured there (its passes did not run) is dropped, so the shader is checked again."""
    old = json.dumps({
        'measured': {'ok': True, 'why': '', 'compile_s': 0.2, 'frame_ms': 0.05, 'at': 1, 'cold_s': 0.3},
        'unmeasured': {'ok': True, 'why': "its passes did not run at the check's sizes (1080p shown at 2160p), so "
                                          'they were not measured', 'compile_s': 0.2, 'frame_ms': None, 'at': 2},
        'off': {'ok': False, 'why': 'it does not compile on this GPU: input:3: error', 'at': 3}})
    kept = us.load_verdicts(old)
    assert sorted(kept) == ['measured', 'off']
    assert kept['measured'].size == kept['off'].size == '1080p → 2160p'
    new = {'second': us.Verdict(True, '', 0.2, 0.05, 4.0, 0.3, '2160p → 1080p'),
           'neither': us.Verdict(True, 'not measured', 0.2, None, 5.0, 0.3, '')}
    assert us.load_verdicts(us.dump_verdicts(new)) == new


def test_the_crash_marker():
    listed = entries(('tint.glsl', 'source'), ('double.glsl', 'doubler'))
    data = us.trial_marker([(listed[0], 'check'), (listed[1], 'first run')], pid=4, started=7)
    assert data['trials'] == [{'path': listed[0].path, 'key': listed[0].key, 'phase': 'check'},
                              {'path': listed[1].path, 'key': listed[1].key, 'phase': 'first run'}]
    import json
    assert us.stale_trial(json.dumps(data), running=lambda d: True) is None       # its player still runs
    stale = us.stale_trial(json.dumps(data), running=lambda d: False)
    assert stale == data
    assert us.entry_for(listed, stale['trials'][1]) is listed[1]
    assert us.crash_reason('check', 0).startswith('the player stopped while it was checked on this GPU (')
    assert us.crash_reason('first run').endswith('turn it on again to try it once more')
    for written in ('soon', 1e300, float('nan')):     # a marker's time that is not one: the time now
        assert us.crash_reason('check', written).startswith('the player stopped while it was checked on this GPU (')
    assert us.stale_trial('') is None and us.stale_trial('{"trials": []}') is None
    # a marker of the same file with another text names nothing (the file changed since)
    assert us.entry_for(listed, {'path': listed[0].path, 'key': 'other'}) is None
