# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Upscale (luxacris/upscale.py): the generated shader, its place in the chain, the Rescale row and the
player's failure handling. The GPU tests (LUXACRIS_INTEGRATION=1) play off-screen without activation, on
Direct3D 11 and Vulkan."""
import os
import math
from pathlib import Path
import re
import time

import pytest


from luxacris import picture_status as ps
from luxacris import upscale
from luxacris.shader_write import passes, read_header
from luxacris.config import (DEFAULT_CHROMA, DOUBLER, DOUBLER_MAX, RESCALE_SCALER, SCALERS, UPSCALER, picture_properties,
                          read_rescale_policy, rescale_bands, rescale_data, rescale_overrides, rescale_policy,
                          with_doubler, with_downscaler, with_sharpener,
                          with_upscaler)
from luxacris.shader_write import SPDX_TAG
from conftest import effects
# tests/golden_frames.py, imported while pytest has tests/ first on sys.path: a bare import inside a test, run
# after a test file that put scripts/ first, would load scripts/golden_frames.py under its name
import golden_frames
from shader_words import GLSL_WORDS, MPV_WORDS, code_names


def test_the_passes_are_pinned():
    # The digest of the generated passes (shader_write.passes): a deliberate change updates it.
    import hashlib
    assert hashlib.sha256(passes(upscale.generate()).encode()).hexdigest()[:16] == '2172cda4bf01ef0e'
    assert upscale.generate(api='opengl') == upscale.generate()
    for api in ('vulkan', 'd3d11'):
        text = upscale.generate({'p5': 3}, api=api)
        assert hashlib.sha256(passes(text).encode()).hexdigest()[:16] == 'b96b22fe7f75da70'
    assert hashlib.sha256(passes(upscale.generate(api='vulkan')).encode()).hexdigest()[:16] == 'fa18ce54a7b8be49'
    assert hashlib.sha256(passes(upscale.generate(api='d3d11')).encode()).hexdigest()[:16] == 'b90433fc786cab59'


def test_generated_shader_selects_one_pair_or_one_axis_at_each_size():
    from luxacris import user_shaders

    vk = user_shaders.parse(upscale.generate(api='vulkan'))
    ordinary = [(1, None), (2, None)]
    cases = [
        ((1280, 720), (1920, 1080), [(1, None), (2, (16, 11, 16, 4))]),
        ((17, 1), (34, 2), [(1, None), (2, (16, 7, 16, 4))]),
        ((2, 2), (3, 3), [(1, None), (2, (16, 11, 16, 4))]),
        ((1, 1), (2, 2), [(1, None), (2, (16, 7, 16, 4))]),
        ((1920, 1080), (2879, 1620), ordinary),
        ((1920, 1080), (2880, 1621), ordinary),
        ((1920, 1080), (3841, 2160), ordinary),
        ((1920, 1080), (3840, 2159), ordinary),
        ((400, 600), (600, 1200), ordinary),
        ((1280, 720), (1920, 720), [(3, None)]),
        ((1280, 720), (1280, 1080), [(4, None)]),
        ((1280, 720), (1280, 720), []),
        ((1280, 720), (640, 360), []),
        ((1280, 720), (1920, 600), []),
        ((1280, 720), (1000, 1080), []),
    ]
    horizontal, *rest = vk.passes
    assert (horizontal.desc, horizontal.save, horizontal.when, horizontal.width, horizontal.height) == (
        'luxacris upscale 1', upscale.X1, upscale.WHEN, 'OUTPUT.w', 'HOOKED.h')
    assert all(p.save is None and upscale.X1 in p.binds for p in rest[:3])
    assert not vk.problems
    assert '@' not in upscale.generate(api='vulkan')
    for src, dst, want in cases:
        sizes = {'HOOKED': src, 'OUTPUT': dst}
        selected = [(p.desc, p.compute) for p in vk.passes if user_shaders.evaluate_rpn(p.when, sizes)]
        assert selected == [(f'luxacris upscale {n}', c) for n, c in want], (src, dst)
        assert user_shaders.run_sizes(vk, src, dst).picture == (dst if want else src)
    for api, design in [('d3d11', None), ('opengl', None), ('vulkan', {'p7': 0.6}), ('vulkan', {'p11': 0.5})]:
        other = user_shaders.parse(upscale.generate(design, api=api))
        assert not other.problems and len(other.passes) == 4 and all(p.compute is None for p in other.passes)


def test_generated_shader_header_and_no_other_comment():
    text = upscale.generate()
    assert text.startswith('// Lux Acris Upscale\n'
                           f'// {SPDX_TAG} GPL-3.0-only\n'
                           '// Copyright 2026 The Lux Acris authors\n'
                           '// Source code: Lux Acris, see its LuxAcris-SOURCE-OFFER.txt\n'
                           '// LuxAcris-Hook-Interface: 1\n')
    assert read_header(text)['Plugin-Version'] == str(upscale.VERSION)
    comments = [line for line in text.splitlines() if '//' in line and not line.startswith('//!')]
    assert comments == [line for line in text[:text.index('//!')].splitlines() if line]
    assert '/*' not in text


# The generated pass names are neutral (docs/dev/names.md, Shader pass names): every name in the generated shader is a short
# token, a texture UPSCALE_X<n>, or a word of GLSL's or mpv's vocabulary (shader_words) or the header's.
_TOKEN = re.compile(r'[A-Za-z]{1,2}\d*|UPSCALE_X\d+(_raw|_mul|_size)?')
_GLSL_WORDS = GLSL_WORDS
_MPV_WORDS = MPV_WORDS
_HEADER_WORDS = set('Lux Acris Upscale SPDX License Identifier GPL later luxacris upscale Copyright The Lux Acris authors Source code see its LuxAcris SOURCE OFFER txt only'.split())
# The generator's own Python names: its interface, Python and library names, and plain words.
_GENERATOR_WORDS = set('''
    api made made_for signal version with_header
    DESIGN LICENCE N0 N1 PREFIX VERSION WHEN WHEN_H WHEN_W X1 X2 Path __all__ _fill _b _k
    abs append binds cos design digest directory encode enumerate exist_ok float functools generate get
    hashlib head height hex hexdigest int is_file items join key len lines lru_cache math max maxsize min
    mkdir out pack parent parents path pi range replace save sha256 shader_file sin sqrt str struct
    copy sum table text unpack value values when width write_once zip
'''.split())


def test_shader_names_are_neutral_tokens():
    for design in (None, {'p7': 0.75, 'p8': None}, {'p11': 0.5, 'p12': 0.5}):
        text = upscale.generate(design, api='vulkan')
        text = '\n'.join(text.splitlines()[:2]) + '\n' + passes(text)      # the interface header: test_hook_interface.py
        body = '\n'.join(line for line in text.splitlines() if not re.fullmatch(r'[0-9a-f]+', line))
        names = code_names(body)
        words = _GLSL_WORDS | _MPV_WORDS | _HEADER_WORDS
        assert sorted(n for n in names if not _TOKEN.fullmatch(n) and n not in words) == []


def test_generator_names_and_comments_say_nothing():
    import ast
    import io
    import tokenize
    source = Path(upscale.__file__).read_text(encoding='utf-8')
    tree = ast.parse(source)
    names = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.ClassDef)):
            names.add(node.name)
        elif isinstance(node, ast.arg):
            names.add(node.arg)
        elif isinstance(node, ast.Name):
            names.add(node.id)
        elif isinstance(node, ast.Attribute):
            names.add(node.attr)
        elif isinstance(node, ast.keyword) and node.arg:
            names.add(node.arg)
        elif isinstance(node, ast.alias):
            names.add(node.asname or node.name)
    token = re.compile(r'[A-Za-z]{1,2}\d*(_\d+)?|[A-Za-z]{1,3}\d+(_\d+)?|_[A-Za-z]{1,2}\d*')
    assert sorted(n for n in names if not token.fullmatch(n) and n not in _GENERATOR_WORDS) == []
    comments = [t.string for t in tokenize.generate_tokens(io.StringIO(source).readline) if t.type == tokenize.COMMENT]
    assert comments == [f'# {SPDX_TAG} GPL-3.0-only',
                        '# Copyright 2026 The Lux Acris authors']
    documented = {getattr(n, 'name', '<module>') for n in ast.walk(tree)
                  if isinstance(n, (ast.Module, ast.FunctionDef, ast.ClassDef)) and ast.get_docstring(n)}
    assert documented == {'<module>', 'generate', 'shader_file', 't0'}


def test_shader_file_is_content_hashed(tmp_path):
    a = upscale.shader_file(tmp_path)
    assert a == upscale.shader_file(tmp_path) and a.read_text(encoding='utf-8') == upscale.generate()
    assert re.fullmatch(r'upscale-[0-9a-f]{12}\.glsl', a.name)
    assert upscale.shader_file(tmp_path, {'p7': 0.5}) != a
    b = upscale.shader_file(tmp_path, api='d3d11')
    assert a != b and b.read_text(encoding='utf-8') == upscale.generate(api='d3d11')
    assert not list(tmp_path.glob('*.tmp'))


def test_the_player_names_its_passes():
    from luxacris.app import SHADER_NAMES, STAGE_KINDS
    assert STAGE_KINDS['upscale'] == 'upscale'
    for desc in re.findall(r'//!DESC (.+)', upscale.generate()):
        assert SHADER_NAMES['upscale'].search(desc) and not SHADER_NAMES['downscale'].search(desc)
    assert SCALERS[UPSCALER] == 'Upscale · faithful'


def test_upscale_goes_after_double_and_before_downscale(tmp_path):
    props = with_doubler(picture_properties(scaler=DOUBLER), 'double.glsl')
    props = with_downscaler(with_upscaler(props, 'upscale.glsl'), 'downscale.glsl')
    props = with_sharpener(props, 'sharpen.glsl')
    assert props['glsl-shaders'] == ['double.glsl', 'upscale.glsl', 'downscale.glsl', 'sharpen.glsl']
    assert with_upscaler(picture_properties(), None) == picture_properties()
    # mpv's scale is Lanczos where Upscale does not run; chroma is the policy's (Chroma by default, with
    # mpv's Spline36 under it)
    props = picture_properties(scaler=UPSCALER)
    assert props['scale'] == RESCALE_SCALER == 'ewa_lanczossharp' and DEFAULT_CHROMA == 'chroma'
    assert props['cscale'] == 'spline36' == picture_properties(scaler=UPSCALER, chroma='spline36')['cscale']
    assert picture_properties(scaler=UPSCALER, chroma='bilinear')['cscale'] == 'bilinear'
    # Rescale off (scaler None) and Compare scale luma and chroma plainly
    assert picture_properties(scaler=None)['scale'] == picture_properties(scaler=None)['cscale'] == 'bilinear'
    assert picture_properties(bypass=True)['cscale'] == 'bilinear'


def test_upscaling_row_says_what_enlarges():
    up = ps.Scaling((1280, 720), (1920, 1080))
    row = ps.upscaling(up, True, upscale='')
    assert row == ps.Stage(True, 'Upscale', '1280×720 → 1920×1080 · Upscale')
    assert ps.upscale_runs(up, '')
    # a failure: Lanczos, and why
    row = ps.upscaling(up, True, upscale='Upscale failed on this GPU')
    assert row.value == 'Lanczos · Upscale failed on this GPU' and 'Lanczos' in row.line
    # one axis kept while the other grows: Upscale enlarges that one
    for one_way in (ps.Scaling((1920, 800), (1920, 1080)), ps.Scaling((1440, 1080), (1920, 1080))):
        assert ps.upscaling(one_way, True, upscale='').value == 'Upscale'
        assert ps.upscale_runs(one_way, '')
    # one axis shrinking while the other grows: mpv's dscale does both, no Upscale
    mixed = ps.Scaling((1920, 800), (1800, 1080))
    assert ps.upscaling(mixed, True, upscale='').value == f'Mitchell · {ps.STRETCHED}'
    assert not mixed.upscales and not ps.upscale_runs(mixed, '')
    # a cropped 2.39:1 picture (1920x803 of 1920x1080): Upscale's MAIN hook sees the crop, so it
    # runs at 2560x1071 (1.33x), where the doubler's luma hook, against the whole plane, does not
    cropped = ps.Scaling((1920, 803), (2560, 1071), (1920, 1080))
    assert cropped.grows and cropped.upscales and not cropped.doubles
    assert ps.upscaling(cropped, True, upscale='').value == 'Upscale'
    assert not ps.Scaling((1920, 803), (1920, 1071), (1920, 1080)).grows    # one axis kept
    # rotated 90°: the source rectangle is swapped (ps.source_rect), so a 600x400 crop shown at
    # 450x700 enlarges both ways, though the shown width is narrower than the crop's width
    osd = {'w': 450, 'h': 700, 'ml': 0, 'mr': 0, 'mt': 0, 'mb': 0}
    rotated = ps.scaling({'w': 1920, 'h': 1080, 'rotate': 90}, [600, 400], osd)
    assert rotated.source == (400, 600) and rotated.grows and rotated.upscales
    assert ps.upscaling(rotated, True, upscale='').value == 'Upscale'
    assert not ps.scaling({'w': 1920, 'h': 1080, 'rotate': 0}, [600, 400], osd).upscales
    # nothing to enlarge
    assert ps.upscaling(ps.Scaling((1920, 1080), (1280, 720)), True, upscale='').active is False
    # any enlargement, however small
    for shown in ((2133, 1200), (1921, 1081), (1944, 1094)):
        small = ps.Scaling((1920, 1080), shown)
        assert small.grows and small.upscales and ps.upscale_runs(small, '')
        assert ps.upscaling(small, True, upscale='').value == 'Upscale'
    # after the doubler: Upscale when loaded, else Lanczos (no note: Upscale is not loaded)
    after = ps.doubled(ps.Scaling((1280, 720), (3840, 2160)))
    assert ps.after_doubler(after, '') == '2560×1440 → 3840×2160 · Upscale'
    assert ps.after_doubler(after) == '2560×1440 → 3840×2160 · Lanczos'


def _window(tmp_path, monkeypatch, name='player', **saved):
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QApplication
    from luxacris import app as player
    from luxacris.app import PlayerWindow
    from luxacris.backend import MpvBackend
    QApplication.instance() or QApplication([])
    monkeypatch.setattr(MpvBackend, 'start', lambda *_: None)
    monkeypatch.setattr('luxacris.player_shaders.SHADER_CACHE', tmp_path / 'shaders')
    settings = QSettings(str(tmp_path / f'{name}.ini'), QSettings.Format.IniFormat)
    for key, value in saved.items():
        settings.setValue(key, value)
    return PlayerWindow(settings=settings)


def _show(window, w, h, shown_w, shown_h):
    """A w×h 8-bit 4:2:0 SDR video shown at shown_w×shown_h."""
    window.video_params = {'w': w, 'h': h, 'pixelformat': 'yuv420p', 'gamma': 'bt.1886'}
    window._video_format_changed()
    window.osd_dimensions = {'w': shown_w, 'h': shown_h, 'ml': 0, 'mr': 0, 'mt': 0, 'mb': 0}
    window._scaling_changed()


def test_upscale_follows_the_actual_renderer_after_a_switch(tmp_path, monkeypatch):
    window = _window(tmp_path, monkeypatch)
    try:
        monkeypatch.setenv('LUXACRIS_GPU_API', 'vulkan')
        monkeypatch.setattr(window, '_doubler_chosen', lambda: False)
        props = {}
        monkeypatch.setattr(window.backend, 'set', lambda key, value: props.__setitem__(key, value))
        window.set_picture({'rescale': True, 'artifacts': False, 'denoise': False})
        window.change_rescale('chroma', 'spline36')
        _show(window, 1280, 720, 1920, 1080)
        for context, api in [(None, 'vulkan'), ('d3d11', 'd3d11'), ('winvk', 'vulkan')]:
            if context:
                window._event({'event': 'property-change', 'name': 'current-gpu-context', 'data': context})
            [shader] = [Path(s) for s in effects(props['glsl-shaders']) if Path(s).name.startswith('upscale-')]
            assert shader.read_text(encoding='utf-8') == upscale.generate(api=api)
    finally:
        window.close()


def test_player_choice_failures_and_no_stand_in(tmp_path, monkeypatch):
    from luxacris import app as player
    window = _window(tmp_path, monkeypatch)
    props = {}
    monkeypatch.setattr(window.backend, 'set', lambda key, value: props.__setitem__(key, value))

    def shaders():
        return [Path(s).name for s in effects(props['glsl-shaders'])]

    try:
        window.video_params = {'w': 1280, 'h': 720, 'pixelformat': 'yuv420p', 'gamma': 'bt.1886'}
        window._video_format_changed()
        assert window.rescale.isChecked()                       # Rescale is the default
        assert any(s.startswith('upscale') for s in shaders())
        window.set_picture({'rescale': False})
        assert not any(s.startswith(('upscale', 'double', 'downscale')) for s in shaders())
        assert props['scale'] == props['cscale'] == 'bilinear'
        window.set_picture({'rescale': True})
        assert any(s.startswith('upscale') for s in shaders()) and props['scale'] == 'ewa_lanczossharp'
        window.osd_dimensions = {'w': 1920, 'h': 1080, 'ml': 0, 'mr': 0, 'mt': 0, 'mb': 0}
        window._scaling_changed()
        assert window.picture_values()['rescale'] == 'On · Upscale'
        assert window.picture_summary() == 'Deband · Upscale'
        assert 'Upscaling: 1280×720 → 1920×1080 · Upscale' in window.processing_lines(), window.processing_lines()
        # Compare: nothing of ours runs
        window.compare.click()
        assert not any(s.startswith('upscale') for s in shaders())
        window.compare.click()
        # a GPU failure naming it: Lanczos for the rest of the file, and the row says so
        window._diagnostic('[vo/gpu-next/libplacebo] Failed compiling shader: luxacris upscale 2')
        assert window.upscale_failed and not any(s.startswith('upscale') for s in shaders())
        assert window.picture_values()['rescale'] == 'On · Lanczos (Upscale failed on this GPU)'
        assert 'Upscale failed on this GPU' in window.rescale.toolTip()
        # an unwritable shader: Lanczos, said, never silently
        window.upscale_failed = False
        window._shader_files.clear()
        monkeypatch.setattr(upscale, 'shader_file', lambda *_, **kw: (_ for _ in ()).throw(OSError('read-only')))
        window.apply_picture()
        assert window.picture_values()['rescale'] == 'On · Lanczos (Upscale shader could not be written)'
        window.set_picture({'rescale': False})
    finally:
        window.close()
    restored = _window(tmp_path, monkeypatch)
    try:
        assert not restored.rescale.isChecked()
    finally:
        restored.close()


def test_a_failure_as_libplacebo_reports_it_is_upscales(tmp_path, monkeypatch):
    """What a GPU really logs when an Upscale pass fails: the pass's compile log, whose source names
    Upscale's textures only as UPSCALE_X1_raw and the like, then a failure naming nothing. Upscale
    turns off; Deband, loaded too and first in the blame order for unnamed failures, stays on."""
    from test_rca_mma import HOOK_FAILED, compile_log
    window = _window(tmp_path, monkeypatch)
    monkeypatch.setattr(window.backend, 'set', lambda *_: None)
    try:
        _show(window, 1280, 720, 1920, 1080)
        assert {'upscale', 'pmp'} <= set(window.active_shaders), window.active_shaders
        window._diagnostic(compile_log('#define UPSCALE_X1_raw _3', '#define UPSCALE_X1_mul _4'))
        window._diagnostic(HOOK_FAILED)
        assert window.upscale_failed and not window.deband_failed
        assert 'upscale' not in window.active_shaders and 'pmp' in window.active_shaders
    finally:
        window.close()


def test_saved_rescale_data_loads_and_older_keys_are_not_read(tmp_path, monkeypatch):
    """Saved Rescale data is kept as it is; data that cannot run is said, and the defaults run. The
    keys of builds before Rescale (upscaling, downscaling, scaler, chroma) are not read
    (the clean break)."""
    import json
    said = "the chroma upscaler ewa_lanczossharp is not known: Chroma runs instead"
    cases = [('older-keys', {'scaler': 'ewa_lanczossharp', 'upscaling': False, 'downscaling': False,
                             'chroma': 'spline36'}, True, 'chroma', DOUBLER),
             ('rescale-off', {'rescale': False}, False, 'chroma', DOUBLER),
             ('saved', {'rescalePolicy': json.dumps({'chroma': 'bilinear'})}, True, 'bilinear', DOUBLER),
             ('unknown-chroma', {'rescalePolicy': json.dumps({'chroma': 'ewa_lanczossharp', 'double': DOUBLER})},
              True, 'chroma', DOUBLER),
             ('no-double', {'rescalePolicy': json.dumps(rescale_data(rescale_policy(
                 {'bands': rescale_bands(math.inf)})))}, True, 'chroma', DOUBLER),
             ('new', {}, True, 'chroma', DOUBLER)]
    for name, saved, on, chroma, double in cases:
        window = _window(tmp_path, monkeypatch, name, **saved)
        try:
            policy = window.rescale_policy
            assert (window.rescale.isChecked(), policy.chroma, policy.double) == (on, chroma, double), name
            assert policy.double_above == (math.inf if name == 'no-double' else 1.6), name
            # an unknown chroma gives way visibly: the Playback log and the editor's note say so
            assert (said in window.backend.last_log) == (name == 'unknown-chroma'), name
            assert window.pipeline_state()['notes'] == ([said[0].upper() + said[1:]] if name == 'unknown-chroma' else []), name
        finally:
            window.close()
        assert window.settings.value('rescalePolicy') == saved.get('rescalePolicy'), name
        assert window.settings.value('rescale', True, bool) is on, name
    # a chroma chosen is saved and kept
    window = _window(tmp_path, monkeypatch, 'upscale')
    try:
        assert window.rescale_policy.chroma == 'chroma'
        window.set_picture({'chroma': 'bilinear'})
    finally:
        window.close()
    window = _window(tmp_path, monkeypatch, 'upscale')
    try:
        assert window.rescale_policy.chroma == 'bilinear'
    finally:
        window.close()
    # a hand-edited policy with a field that cannot run: said, that field's default runs, the others stay
    bad = json.dumps({'bands': [[1.0, ['downscale']], [None, ['double']]], 'chroma': 'bilinear'})
    window = _window(tmp_path, monkeypatch, 'bad', rescalePolicy=bad)
    try:
        assert window.rescale_policy == rescale_policy()._replace(chroma='bilinear') and window.rescale.isChecked()
        assert 'Player: Rescale settings: bands:' in window.backend.last_log, window.backend.last_log
    finally:
        window.close()
    window = _window(tmp_path, monkeypatch, 'json', rescalePolicy='{not json')
    try:
        assert window.rescale_policy == rescale_policy()
        assert 'Player: Rescale settings could not be used, the defaults run' in window.backend.last_log
    finally:
        window.close()


MALFORMED = [  # (saved data, the fields that keep their default)
    ({'chroma': []}, {'chroma'}), ({'chroma': {'a': 1}}, {'chroma'}), ({'chroma': 7}, {'chroma'}),
    ({'double': ['x']}, {'double'}), ({'double': {}}, {'double'}), ({'double': None}, {'double'}),
    ({'bands': 'abc'}, {'bands'}), ({'bands': {'below': 1}}, {'bands'}), ({'bands': [[]]}, {'bands'}),
    ({'bands': [{'below': 'x', 'chain': ['downscale']}]}, {'bands'}),
    ({'bands': [{'below': [1], 'chain': ['downscale']}]}, {'bands'}),
    ({'bands': [{'below': True, 'chain': ['downscale']}]}, {'bands'}),
    ({'bands': [{'below': 1.0, 'chain': [['downscale']]}, {'upto': None, 'chain': [{}]}]}, {'bands'}),
    ({'bands': [{'below': float('nan'), 'chain': ['downscale']}, {'upto': None, 'chain': ['upscale']}]}, {'bands'}),
    ({'bands': [{'below': 1.0, 'chain': ['downscale']}, {'upto': 0.5, 'chain': ['upscale']},
                {'upto': None, 'chain': ['double', 'upscale']}]}, {'bands'}),
    ({'bands': None, 'chroma': [1], 'double': 3, 'extra': object()}, {'bands', 'chroma', 'double'}),
]


@pytest.mark.parametrize('data, defaulted', MALFORMED)
def test_any_shape_of_saved_data_keeps_its_default_and_says_so(data, defaulted):
    """Each field is checked on its own whatever its type (unhashable, wrong type, NaN): the field
    keeps its default, the problem is named, nothing raises."""
    policy, problems = read_rescale_policy(data)
    default = rescale_policy()
    assert {field for field in ('bands', 'chroma', 'double') if getattr(policy, field) == getattr(default, field)
            } >= defaulted and len(problems) == len(defaulted), problems
    for top in ([], 'x', 3, 2.5, [{'chroma': 'auto'}]):
        assert read_rescale_policy(top) == (default, ['the saved pipeline could not be read'])


@pytest.mark.parametrize('saved', ['{"chroma": []}', '{"bands": [{"below": "x", "chain": 5}], "double": {}}',
                                   '[1, 2]', '"spline36"', 'null', '{"chroma": {"a": [1]}}'])
def test_malformed_saved_data_never_stops_the_window(tmp_path, monkeypatch, saved):
    """A hand-edited or later build's rescalePolicy of any shape: the window opens, the defaults run
    for what cannot, and the log says so."""
    window = _window(tmp_path, monkeypatch, 'malformed', rescalePolicy=saved)
    try:
        assert window.rescale_policy == rescale_policy() and window.rescale.isChecked()
        assert 'Player: Rescale settings' in window.backend.last_log, window.backend.last_log
    finally:
        window.close()


def test_an_old_chroma_key_read_as_a_list_is_not_used(tmp_path, monkeypatch):
    """QSettings reads an INI value with a comma as a list: an old build's chroma key of that shape
    gives way to the default."""
    window = _window(tmp_path, monkeypatch, 'list-chroma', chroma=['spline36', 'auto'])
    try:
        assert window.rescale_policy == rescale_policy()
    finally:
        window.close()


def test_opening_and_closing_preserves_every_saved_rescale_field(tmp_path, monkeypatch):
    import json
    full = {**rescale_data(rescale_policy()), 'chroma': 'spline36', 'future': {'level': 5}}
    raw = json.dumps(full)
    window = _window(tmp_path, monkeypatch, 'full', rescalePolicy=raw)
    try:
        assert window.rescale_policy == rescale_policy({'chroma': 'spline36'})
        assert window.settings.value('rescalePolicy') == raw
    finally:
        window.close()
    assert window.settings.value('rescalePolicy') == raw
    window = _window(tmp_path, monkeypatch, 'full')
    try:
        window.set_picture({'chroma': 'bilinear'})
        assert window.settings.value('rescalePolicy') == raw
        assert window.settings.value('pipeline/chroma') == 'bilinear'
    finally:
        window.close()
    assert rescale_overrides(rescale_policy({'bands': rescale_bands(math.inf)})) == {
        'bands': [{'below': 1.0, 'chain': ['downscale']}, {'upto': None, 'chain': ['upscale']}]}


def test_a_double_model_this_build_lacks_stays_off_and_says_so(tmp_path, monkeypatch):
    """A saved Double Max in a build without its weights keeps the other fields (chroma), is named in
    the log, and Double stays off with the reason in the row: never another model in its place."""
    import json
    from luxacris import doubler
    real = doubler.shipped                      # a build without Double Max, whatever this tree ships
    monkeypatch.delitem(SCALERS, DOUBLER_MAX, raising=False)
    monkeypatch.setattr(doubler, 'shipped', lambda model: model != 'max' and real(model))
    window = _window(tmp_path, monkeypatch, 'max',
                     rescalePolicy=json.dumps({'double': DOUBLER_MAX, 'chroma': 'bilinear'}))
    props = {}
    monkeypatch.setattr(window.backend, 'set', lambda key, value: props.__setitem__(key, value))
    try:
        policy = window.rescale_policy
        assert (policy.double, policy.chroma) == (DOUBLER_MAX, 'bilinear')
        assert (f'Rescale settings: the Double model {DOUBLER_MAX} is not in this build: Double stays off'
                in window.backend.last_log), window.backend.last_log
        _show(window, 1920, 1080, 3840, 2160)
        assert not any(Path(s).name.startswith('double-') for s in effects(props['glsl-shaders']))
        assert window.picture_values()['rescale'] == 'On · Upscale (Double off · Double Max is not in this build)'
    finally:
        window.close()
    assert json.loads(window.settings.value('rescalePolicy')) == {'chroma': 'bilinear', 'double': DOUBLER_MAX}


def test_keys_of_an_extension_before_rescale_are_refused(tmp_path, monkeypatch):
    """'upscaling', 'downscaling' and 'scaler' (an extension from before Rescale sent them) are unknown
    keys now; 'rescale' and 'chroma' apply."""
    from luxacris.browser_protocol import validate
    for value in ({'upscaling': False}, {'downscaling': True}, {'scaler': 'spline36'}):
        with pytest.raises(ValueError):
            validate({'action': 'picture', 'video': 'aqz-KE-bpKQ', 'value': value})
    for value in ({'chroma': 'bilinear'}, {'rescale': False}):
        assert validate({'action': 'picture', 'video': 'aqz-KE-bpKQ', 'value': value})
    window = _window(tmp_path, monkeypatch)
    try:
        window.set_picture({'rescale': False})
        assert not window.rescale.isChecked()
        window.set_picture({'rescale': True})
        assert window.rescale.isChecked() and window.rescale_policy.double_above == 1.6
        window.set_picture({'chroma': 'bilinear'})
        assert window.rescale_policy.chroma == 'bilinear'
        window.set_picture({'chroma': 'mitchell'})      # not a chroma choice: ignored
        assert window.rescale_policy.chroma == 'bilinear'
    finally:
        window.close()


def test_the_policy_table_by_ratio():
    """config.RESCALE_BANDS, per axis: below 1 Downscale; 1-1.6
    inclusive Upscale; above 1.6 up to 2 Double then Downscale; above 2 Double then Upscale."""
    policy = rescale_policy()
    chains = {ratio: policy.chain(ratio) for ratio in (0.5, 0.99, 1.0, 1.2, 1.6, 1.61, 2.0, 2.01, 3, 4.5, 6)}
    assert chains == {0.5: ('downscale',), 0.99: ('downscale',), 1.0: ('upscale',), 1.2: ('upscale',),
                      1.6: ('upscale',), 1.61: ('double', 'downscale'), 2.0: ('double', 'downscale'),
                      2.01: ('double', 'upscale'), 3: ('double', 'upscale'), 4.5: ('double', 'upscale'),
                      6: ('double', 'upscale')}
    assert policy.double_above == 1.6 and policy.chroma == 'chroma' and policy.double == DOUBLER
    assert rescale_policy(rescale_data(policy)) == policy
    assert rescale_bands(1.6) == policy.bands
    assert rescale_policy({'bands': rescale_bands(1.2)}).double_above == 1.2
    assert rescale_policy({'bands': rescale_bands(math.inf)}).chain(6) == ('upscale',)
    assert rescale_policy({'bands': rescale_bands(1.05)}).chain(1.0) == ('upscale',)       # 1:1 is Upscale's band
    with pytest.raises(ValueError, match='outside 1.05x to 4x'):     # at 1x that band would hold 1:1 alone
        rescale_policy({'bands': rescale_bands(1.0)})
    assert rescale_data(policy)['bands'][:2] == [{'below': 1.0, 'chain': ['downscale']}, {'upto': 1.6, 'chain': ['upscale']}]
    for bad in ({'bands': [[None, ['double', 'sharpen']]]}, {'bands': [[2.0, ['upscale']], [None, ['double']]]},
                {'bands': [{'upto': 1.0, 'chain': ['downscale']}, {'upto': None, 'chain': ['upscale']}]},
                {'chroma': 'nearest'}, {'double': 'upscale'}, ['not', 'a', 'dict']):
        with pytest.raises(ValueError):
            rescale_policy(bad)
    with pytest.raises(ValueError):
        rescale_bands(0.5)


@pytest.mark.parametrize('shown, value', [
    ((1920, 1080), 'On · Not needed (1:1)'),          # 1.0
    ((2304, 1296), 'On · Upscale'),                   # 1.2
    ((3072, 1728), 'On · Upscale'),                   # 1.6, inclusive
    ((3092, 1740), 'On · Double → Downscale'),        # 1.61
    ((3840, 2160), 'On · Double'),                    # 2.0: the doubler alone
    ((3860, 2172), 'On · Double → Upscale'),          # 2.01
    ((5760, 3240), 'On · Double → Upscale'),          # 3
    ((8640, 4860), 'On · Double → Upscale'),          # 4.5
    ((11520, 6480), 'On · Double → Upscale'),         # 6
    ((960, 540), 'On · Downscale')])
def test_the_rescale_row_names_the_chain_per_ratio(shown, value):
    scale = ps.Scaling((1920, 1080), shown)
    doubling = scale.doubles_by(1.6)
    assert ps.rescale(scale, True, '', doubling).value == value
    # the row agrees with the policy's table
    steps = rescale_policy().chain(shown[0] / 1920)
    names = value.removeprefix('On · ').split(' → ')
    assert names[0] == 'Not needed (1:1)' or [n.lower() for n in names] == [
        s for s in steps if s != 'downscale' or ps.doubled(scale).down or not doubling]
    assert ps.rescale(scale, False, '', doubling).value == 'Off'


def test_player_loads_upscale_with_rescale_and_names_it_only_while_it_runs(tmp_path, monkeypatch):
    window = _window(tmp_path, monkeypatch, 'p')
    props = {}
    monkeypatch.setattr(window.backend, 'set', lambda key, value: props.__setitem__(key, value))

    def loaded():
        return any(Path(s).name.startswith('upscale') for s in effects(props['glsl-shaders']))

    def show(w, h):
        window.osd_dimensions = {'w': w, 'h': h, 'ml': 0, 'mr': 0, 'mt': 0, 'mb': 0}
        window._scaling_changed()

    def upscaling_line():
        return next(line for line in window.processing_lines() if line.startswith('Upscaling: '))

    try:
        window.set_picture({'deband': False, 'artifacts': False, 'sharpen': False})
        # no video: the summary names the switch, not a plugin that may not run
        names = window.picture_summary().split(' · ')
        assert 'Rescale' in names and 'Upscale' not in names, names
        window.video_params = {'w': 1280, 'h': 720, 'pixelformat': 'yuv420p', 'gamma': 'bt.1886'}
        window._video_format_changed()
        assert loaded()
        # chroma is Chroma, the default (enlarged before Upscale's MAIN hook), with mpv's Spline36 under it
        assert window.rescale_policy.chroma == 'chroma' and window._chroma_scaler() == 'chroma'
        assert props['cscale'] == 'spline36'
        # 1.5x: Upscale runs, the summary names it, no light note
        show(1920, 1080)
        assert window.picture_summary() == 'Upscale'
        assert upscaling_line() == 'Upscaling: 1280×720 → 1920×1080 · Upscale'
        # 1.1x: Upscale too (any enlargement)
        show(1408, 792)
        assert window.picture_values()['rescale'] == 'On · Upscale'
        assert window.picture_summary() == 'Upscale'
        assert upscaling_line() == 'Upscaling: 1280×720 → 1408×792 · Upscale'
        # after a GPU failure Lanczos enlarges; the summary says Rescale, and the line keeps
        # Lanczos's light note
        window.upscale_failed = True
        window.apply_picture()
        assert window.picture_values()['rescale'] == 'On · Lanczos (Upscale failed on this GPU)'
        assert window.picture_summary() == 'Rescale'
        assert upscaling_line() == 'Upscaling: 1280×720 → 1408×792 · Lanczos · Upscale failed on this GPU · sigmoid'
        window.upscale_failed = False
        window.apply_picture()
        # a failure that names no shader while the picture shrinks is Downscale's, not Upscale's (with
        # Spline36: Chroma, the default, comes before both in the blame order, _shader_culprit)
        window.change_rescale('chroma', 'spline36')
        show(960, 540)
        assert {'upscale', 'downscale'} <= set(window.active_shaders)
        assert window._shader_culprit('[vo/gpu-next/libplacebo] Failed compiling shader') == 'downscale'
        show(1920, 1080)
        assert window._shader_culprit('[vo/gpu-next/libplacebo] Failed compiling shader') == 'upscale'
        # a new file resets an Upscale failure
        window._diagnostic('[vo/gpu-next/libplacebo] Failed compiling shader: luxacris upscale 2')
        assert window.upscale_failed and not loaded()
        window._event({'event': 'start-file'})
        assert not window.upscale_failed
        window.video_params = {'w': 1280, 'h': 720, 'pixelformat': 'yuv420p', 'gamma': 'bt.1886'}
        window._video_format_changed()
        assert loaded()
        # Rescale off: no Upscale shader, and the summary does not name it
        window.set_picture({'rescale': False})
        assert not loaded() and 'upscale' not in window.active_shaders
        assert 'Upscale' not in window.picture_summary().split(' · ')
    finally:
        window.close()


@pytest.mark.integration
@pytest.mark.parametrize('api', ['d3d11', 'vulkan'])
def test_upscale_runs_on_the_gpu_only_while_enlarging(api, tmp_path, monkeypatch):
    """The window keeps its size; video-zoom shrinks the picture and video-crop sets the source
    rectangle, so one window sees it shrunk, enlarged 1.1x, with one axis kept 1:1 (each way), 2.5x, a
    2.39:1 crop enlarged 1.5x whose whole frame does not grow by 1.2x, and rotated. At each, the passes that
    ran agree with the Rescale row. Rescale's policy here has no Double band, so Upscale enlarges at 2.5x too. Each pass compiles and runs on both APIs (shrunk,
    1.1x, one axis each way); the //!WHEN logic is libplacebo's, the same on both, so the remaining cases run
    on Vulkan only."""
    import json
    from PySide6.QtCore import QSettings
    from PySide6.QtGui import QImage
    from PySide6.QtWidgets import QApplication
    from luxacris.app import SHADER_NAMES, PlayerWindow
    monkeypatch.setenv('LUXACRIS_GPU_API', api)
    app = QApplication.instance() or QApplication([])
    clip = tmp_path / 'ramp.y4m'
    w, h = 1920, 1080
    row = bytes(60 + x * 175 // w for x in range(w))              # 8-bit luma ramp, above black
    with clip.open('wb') as f:
        f.write(f'YUV4MPEG2 W{w} H{h} F4:1 Ip A1:1 C420jpeg\n'.encode())
        for _ in range(8):
            f.write(b'FRAME\n' + row * h + bytes([128]) * (w * h // 2))
    settings = QSettings(str(tmp_path / 's.ini'), QSettings.Format.IniFormat)
    settings.setValue('rescalePolicy', json.dumps(rescale_data(rescale_policy({'bands': rescale_bands(math.inf)}))))
    window = PlayerWindow(str(clip), settings=settings)
    responses, errors = {}, []
    window.backend.error.connect(errors.append)
    window.backend.event.connect(lambda m: responses.update({m['request_id']: m}) if 'request_id' in m else None)
    window.show()

    def wait(cond, timeout=20, what=lambda: ''):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            app.processEvents()
            if cond():
                return
            time.sleep(0.02)
        raise AssertionError(f'Timed out: {what()} {errors or window.backend.last_log}')

    def query(prop):
        request = window.backend.command('get_property', prop)
        wait(lambda: request in responses)
        return responses[request].get('data')

    def descs():
        return [p['desc'] for p in (query('vo-passes') or {}).get('fresh', [])]

    def ours(names):
        return {d for d in names if d.startswith('luxacris upscale')}

    def crop(cw, ch, rendered, state=lambda scale: True, rotate=0):
        """Show the top-left cw x ch of the frame (the whole frame for 0 x 0); wait until the
        player's scale state has that source rectangle and mpv's passes show `rendered`."""
        window.backend.set('video-crop', f'{cw}x{ch}+0+0' if cw else '')
        window.backend.set('video-rotate', rotate)
        window.backend.command('seek', 0, 'absolute')     # a new frame through the chain at the new crop
        source = (cw, ch) if cw else (w, h)
        source = source[::-1] if rotate in (90, 270) else source
        wait(lambda: window.scale_state is not None and window.scale_state.source == source
             and window.scale_state.shown == ps.video_rect(query('osd-dimensions'))
             and state(window.scale_state), 20,
             lambda: (source, window.scale_state, query('video-crop'), query('video-out-params/crop-w'),
                      query('time-pos'), query('pause'), query('eof-reached')))
        wait(lambda: rendered(descs()), 10, lambda: (window.scale_state, descs()))
        return window.scale_state, window.picture_values()['rescale']

    def both(names):
        return ours(names) == {'luxacris upscale 1', 'luxacris upscale 2'}

    def even(v):
        return int(v) // 2 * 2

    def shrink():
        """The whole frame at a quarter of the window's fit (video-zoom -2): shrunk, no Upscale. Between
        two steps that run the same passes, so the second one's passes come from a new frame."""
        window.backend.set('video-zoom', -2)
        scale, row = crop(0, 0, lambda names: names and not ours(names)
                          and any(SHADER_NAMES['downscale'].search(d) or 'downscaling' in d for d in names),
                          lambda scale: scale.down)
        assert scale.down and not row.startswith('On · Upscale'), (scale, row)
        window.backend.set('video-zoom', 0)

    def ramp_stays_a_ramp():
        shot = tmp_path / 'shot.png'
        request = window.backend.command('screenshot-to-file', str(shot), 'window')
        wait(lambda: request in responses)
        image = QImage(str(shot))
        y = image.height() // 2
        xs = [x for x in range(image.width()) if image.pixelColor(x, y).value() > 0]
        luma = [image.pixelColor(x, y).red() for x in xs[8:-8]]
        assert len(luma) > 500 and luma[-1] - luma[0] > 40, (len(luma), luma[:3], luma[-3:])
        means = [sum(luma[i:i + 8]) / 8 for i in range(0, len(luma) - 7, 8)]
        assert all(b >= a - 0.5 for a, b in zip(means, means[1:]))

    try:
        wait(lambda: window.loaded and window.position > 0.3 or bool(errors))
        assert window.loaded, errors
        window.backend.set('loop-file', 'inf')     # playing: every change gets fresh frames
        window.set_picture({'rescale': True})
        assert any('upscale-' in s for s in query('glsl-shaders'))
        assert not any('double-' in s for s in query('glsl-shaders'))     # no Double band in this policy
        shrink()
        window.resize(window.minimumSize())      # a window small enough that the frame fits 1.1x enlarged
        wait(lambda: window.scale_state.shown == ps.video_rect(query('osd-dimensions'))
             and window.scale_state.shown[0] * 1.0 / 1.1 <= w and window.scale_state.shown[0] > w // 2, 10,
             lambda: (window.scale_state, window.size()))
        rw, rh = window.scale_state.shown
        # 1.1x: Upscale runs at any enlargement
        scale, row = crop(even(rw / 1.1), even(rh / 1.1), both)
        assert scale.upscales and scale.shown[0] < 1.2 * scale.source[0] and row == 'On · Upscale', (scale, row)
        # one axis kept 1:1 (the picture fills the window: keepaspect off)
        window.backend.set('keepaspect', False)
        wait(lambda: (query('osd-dimensions') or {}).get('ml') == 0 and (query('osd-dimensions') or {}).get('mt') == 0)
        fw, fh = ps.video_rect(query('osd-dimensions'))
        assert fw <= w and fh <= h, (fw, fh)
        scale, row = crop(fw, even(fh / 1.5), lambda names: ours(names) == {'luxacris upscale 4'})
        assert scale.shown == (fw, fh) and scale.upscales and row == 'On · Upscale', (scale, row)
        scale, row = crop(even(fw / 1.5), fh, lambda names: ours(names) == {'luxacris upscale 3'})
        assert scale.shown == (fw, fh) and scale.upscales and row == 'On · Upscale', (scale, row)
        ramp_stays_a_ramp()
        assert not errors
        if api != 'vulkan':
            return      # where the passes run does not depend on the API: the rest on Vulkan only
        window.backend.set('keepaspect', True)
        # 2.5x: it runs, and the row names it
        scale, row = crop(even(rw / 2.5), even(rh / 2.5), both)
        assert scale.upscales and row == 'On · Upscale', (scale, row)
        ramp_stays_a_ramp()
        # a wide crop (2.39:1 or wider, so the shown height stays within 1.15x the whole frame's)
        # enlarged 1.5x: the hook sees the crop, so it runs, and the row agrees, though against the
        # whole frame the picture does not grow by 1.2x (the doubler's gate would not run)
        shrink()
        cw, aspect = even(rw / 1.5), max(2.39, rw / (1.15 * h))
        scale, row = crop(cw, even(cw / aspect), both)
        assert scale.upscales and scale.shown[1] < h * 1.2 and not scale.doubles, scale
        assert both(descs()) and row == 'On · Upscale', (row, descs())
        # rotated 90°: a 600x400 crop shows as 400x600 (the source rectangle is swapped, as the hook sees it)
        shrink()
        scale, row = crop(600, 400, both, rotate=90)
        assert scale.source == (400, 600) and scale.upscales, scale
        assert both(descs()) and row == 'On · Upscale', (row, descs())
        assert not errors
    finally:
        window.close()
        app.processEvents()


# Sharp edges on both APIs: libplacebo hands some position inputs to a pass
# half a pixel apart on Vulkan and Direct3D 11. A sharp
# edge shows where the picture lands; a smooth ramp would hide it. Measured: the edges agree within
# 0.0002 px and with the geometric positions within 0.002 px (docs/plugins/upscale.md).
EDGE_SOURCE = (384, 216)
EDGE_SIZES = ((576, 324), (768, 432), (960, 540))
LO, HI = 60, 190


def _edge_clip(path):
    """Vertical edges every 24 px in rows 8-63, horizontal edges every 16 px in rows 72-135, flat
    chroma (4:2:0)."""
    w, h = EDGE_SOURCE
    rows = []
    for y in range(h):
        if 8 <= y < 64:
            rows.append(bytes(HI if (x // 24) % 2 else LO for x in range(w)))
        elif 72 <= y < 136:
            rows.append(bytes([HI if (y // 16) % 2 else LO]) * w)
        elif y >= 150:
            rows.append(bytes(40 + (17 * x + 47 * y + x * y % 193) % 176 for x in range(w)))
        else:
            rows.append(bytes([LO]) * w)
    with path.open('wb') as f:
        f.write(f'YUV4MPEG2 W{w} H{h} F24:1 Ip A1:1 C420jpeg\n'.encode())
        for _ in range(3):
            f.write(b'FRAME\n' + b''.join(rows) + bytes([128]) * (w * h // 2))
    return path


def _crossings(values):
    """Where a profile crosses the middle level, to a fraction of a pixel."""
    mid = (LO + HI) / 2
    out = []
    for i, (a, b) in enumerate(zip(values, values[1:])):
        a, b = a - mid, b - mid
        if a * b < 0 or a == 0:
            out.append(i + a / (a - b))
    return out


def _edges(image, size):
    """(vertical edges along a row of the top band, horizontal edges down a column of the lower band,
    the luma profiles they were read from)."""
    w, h = size
    sy = h / EDGE_SOURCE[1]
    row = [sum(image.pixelColor(x, y).green() for y in range(round(28 * sy), round(44 * sy))) / (round(44 * sy) - round(28 * sy))
           for x in range(w)]
    top = round(72 * sy) + 2
    column = [image.pixelColor(w // 2, y).green() for y in range(top, round(136 * sy) - 2)]
    return _crossings(row), [top + y for y in _crossings(column)], row + column


@pytest.mark.integration
def test_both_apis_give_the_same_picture_at_sharp_edges(tmp_path):
    from PySide6.QtGui import QImage
    from luxacris import mpv_probe
    clip = _edge_clip(tmp_path / 'edges.y4m')
    for size in EDGE_SIZES:
        seen, pixels = {}, {}
        for api in ('vulkan', 'd3d11'):
            shader = upscale.shader_file(tmp_path / 'shaders', api=api)
            shot = tmp_path / f'{api}-{size[0]}.png'
            result = mpv_probe.run(golden_frames.mpv_exe(), clip, ['--vo=gpu-next', f'--gpu-api={api}', '--hwdec=no', '--start=0.04',
                                                     *golden_frames.PLAIN, '--keepaspect=no', f'--glsl-shaders={shader}'],
                                   size=size, passes=('luxacris upscale 1', 'luxacris upscale 2'), shot=shot, paused=True, timeout=120)
            assert result['reason'] == 'passes' and shot.is_file(), (api, size, result.get('output'))
            image = QImage(str(shot)).convertToFormat(QImage.Format.Format_RGBA8888)
            assert (image.width(), image.height()) == size
            seen[api] = _edges(image, size)
            pixels[api] = bytes(image.constBits())
        if size in EDGE_SIZES[:2]:
            assert max(abs(a - b) for a, b in zip(pixels['vulkan'], pixels['d3d11'])) <= 1, size
        (vx, hy, vk), (dx, dy, d3d) = seen['vulkan'], seen['d3d11']
        sx, sy = size[0] / EDGE_SOURCE[0], size[1] / EDGE_SOURCE[1]
        want_x = [k * 24 * sx - 0.5 for k in range(1, EDGE_SOURCE[0] // 24)]
        want_y = [k * 16 * sy - 0.5 for k in range(5, 9)]
        print(size, 'largest edge shift', max(abs(a - b) for a, b in zip(vx + hy, dx + dy)))
        assert len(vx) == len(dx) == len(want_x) and len(hy) == len(dy) == len(want_y), (size, vx, dx, hy, dy)
        assert max(abs(a - b) for a, b in zip(vx + hy, dx + dy)) < 0.05, (size, vx, dx, hy, dy)
        assert max(abs(a - b) for a, b in zip(vx + hy, want_x + want_y)) < 0.05, (size, vx, hy)
        assert max(abs(a - b) for a, b in zip(vk, d3d)) <= 1, size
