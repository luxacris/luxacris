# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Chroma (luxacris.chroma): Rescale's chroma upscaler choice `chroma` (Chroma · detail), the default
(design 11.18). Its shader per chroma siting, the variant for the doubler, the plain text,
the choice and its saved form, and off means off: where it cannot run, Spline36 scales the chroma and
the player says why (the Playback log, the chroma line, the pipeline editor). The GPU checks are in
tests/test_chroma_gpu.py."""
import json
import re
from pathlib import Path

import pytest


from conftest import use_your_shaders
from luxacris import chroma as B
from luxacris.user_shaders import parse
from luxacris import enhancement_layer as EL
from luxacris import rescale_pipeline as RP
from luxacris.config import (CHROMA_PLUGIN, CHROMA_SCALERS, DEFAULT_CHROMA, PIPELINE, RescalePolicy, picture_properties,
                          read_rescale_policy, rescale_data, rescale_overrides, with_chroma, with_doubler)
from luxacris.shader_write import own_names, passes, read_header

ROOT = Path(__file__).resolve().parents[1]
SDR = {'w': 1920, 'h': 1080, 'dw': 1920, 'dh': 1080, 'pixelformat': 'yuv420p', 'gamma': 'bt.1886'}
DBL = B.Double(1920, 1080, 1.6)


def test_chroma_is_the_default_choice_beside_spline36():
    """Chroma · detail is the default wherever it can run."""
    assert CHROMA_SCALERS[CHROMA_PLUGIN] == 'Chroma · detail' and DEFAULT_CHROMA == 'chroma'
    assert RescalePolicy().chroma == 'chroma' and RP.summary(RescalePolicy()) == 'Defaults'
    assert RP.current_value(RescalePolicy(), 'chroma') == 'Chroma'
    assert [(o.value, o.label) for o in RP.options(RescalePolicy(), 'chroma')] == [
        ('chroma', 'Chroma · detail'), ('spline36', 'Spline36 · neutral'), ('bilinear', 'Bilinear')]
    spline = RP.change(RescalePolicy(), 'chroma', 'spline36')
    assert spline.chroma == 'spline36' and RP.summary(spline) == 'Custom · chroma Spline36'
    assert RP.current_value(spline, 'chroma') == 'Spline36'
    # mpv's Spline36 is under it: it scales the chroma wherever Chroma does not run
    assert picture_properties(chroma='chroma')['cscale'] == 'spline36'
    assert picture_properties(chroma='chroma', bypass=True)['cscale'] == 'bilinear'


def test_a_saved_choice_loads_and_an_unknown_one_gives_way_visibly():
    """The default saves nothing; Spline36 or Bilinear chosen is saved and kept. A policy that holds
    no chroma reads as Chroma."""
    assert rescale_overrides(RescalePolicy()) == {}
    for chroma in ('spline36', 'bilinear', 'chroma'):
        policy = RP.change(RescalePolicy(), 'chroma', chroma)
        assert rescale_overrides(policy) == ({} if chroma == 'chroma' else {'chroma': chroma})
        assert read_rescale_policy(json.loads(json.dumps(rescale_overrides(policy)))) == (policy, [])
        assert read_rescale_policy(json.loads(json.dumps(rescale_data(policy)))) == (policy, [])
    assert read_rescale_policy({'double': 'double-movie'})[0].chroma == 'chroma'
    policy, problems = read_rescale_policy({'chroma': 'bestest'})
    assert policy.chroma == 'chroma'
    assert problems == ["the chroma upscaler bestest is not known: Chroma runs instead"]
    policy, problems = read_rescale_policy({'chroma': ['chroma']})
    assert policy.chroma == 'chroma' and 'is not known' in problems[0]


@pytest.mark.parametrize('params, expected', [
    ({'pixelformat': 'yuv420p'}, ('left', '')),                                     # untagged
    ({'pixelformat': 'yuv420p', 'chroma-location': 'unknown'}, ('left', '')),
    ({'pixelformat': 'yuv420p10', 'chroma-location': 'mpeg2/4/h264'}, ('left', '')),
    ({'pixelformat': 'yuv420p10', 'chroma-location': 'uhd'}, ('top-left', '')),
    ({'pixelformat': 'yuv420p12'}, ('left', '')),
    ({'pixelformat': 'd3d11', 'hw-pixelformat': 'p012', 'chroma-location': 'uhd'}, ('top-left', '')),
    ({'pixelformat': 'yuv420p', 'chroma-location': 'mpeg1/jpeg'}, ('centre', '')),
    ({'pixelformat': 'd3d11', 'hw-pixelformat': 'p010', 'chroma-location': 'uhd'}, ('top-left', '')),
    ({'pixelformat': 'vulkan', 'hw-pixelformat': 'nv12'}, ('left', '')),
    ({'pixelformat': 'yuv420p', 'chroma-location': 'top'}, (None, 'chroma siting top not supported')),
    ({'pixelformat': 'yuv420p', 'chroma-location': 'bottom'}, (None, 'chroma siting bottom not supported')),
    ({'pixelformat': 'yuv422p10'}, (None, B.FOR_420)),
    ({'pixelformat': 'yuv444p'}, (None, B.FOR_420)),
    ({'pixelformat': 'yuv420p16'}, (None, '16-bit video not supported')),        # 4:2:0, a depth it does not take
    ({'pixelformat': 'd3d11', 'hw-pixelformat': 'p016'}, (None, '16-bit video not supported')),
    ({'pixelformat': 'yuv420p9le'}, (None, '9-bit video not supported')),
    ({'pixelformat': 'yuv420p14'}, (None, '14-bit video not supported')),
    ({'pixelformat': 'yuv422p16'}, (None, B.FOR_420)),
    ({'pixelformat': 'gbrp'}, (None, B.FOR_420)),
    ({'w': 1920}, (None, B.FIRST_FRAME)),
    (None, (None, B.FIRST_FRAME)),
])
def test_the_siting_follows_the_chroma_location(params, expected):
    assert B.siting(params) == expected


def test_a_dolby_vision_enhancement_layer_not_identified_keeps_it_off_and_fel_runs_on_the_base_layer():
    """The enhancement layer as rendered decides, not the profile
    (enhancement_layer). With a full enhancement layer added after it, Chroma runs on the base layer;
    one not identified keeps it off."""
    p = {'pixelformat': 'yuv420p10'}
    assert B.siting(p, EL.UNKNOWN) == (None, 'Dolby Vision profile 7 (enhancement layer not identified)')
    for layer in (None, EL.MEL, EL.OFF, EL.BASE, EL.COMPOSED):
        assert B.siting(p, layer) == ('left', ''), layer
        assert B.on_base_layer(layer) == (layer == EL.COMPOSED), layer
    assert B.BASE_LAYER == 'on the Dolby Vision base layer'


def test_each_siting_has_its_own_shader_file(tmp_path):
    texts = {where: B.generate(where) for where in B.SITINGS}
    assert len(set(texts.values())) == 3
    paths = {where: B.shader_file(where, tmp_path) for where in B.SITINGS}
    assert len(set(paths.values())) == 3
    for where, path in paths.items():
        assert path.read_text(encoding='utf-8') == texts[where]
        assert path == B.shader_path(where, tmp_path) and path.name.startswith('chroma-')
    assert B.shader_file('left', tmp_path) == paths['left']


def test_naming_then_writing_the_shader_builds_its_text_once(tmp_path, monkeypatch):
    """Fit and warm-up ask for a name before the file. The directory can change without a new program."""
    made = []
    neutral_names = B.neutral_names

    def count(text):
        made.append(text)
        return neutral_names(text)

    B._generate.cache_clear()
    monkeypatch.setattr(B, 'neutral_names', count)
    variants = [('left', DBL), ('centre', DBL), ('left', B.Double(1280, 720, 1.6)),
                ('left', B.Double(1920, 1080, 0)), ('left', None)]
    paths = []
    for where, double in variants:
        wanted = B.shader_path(where, tmp_path, double)
        path = B.shader_file(where, tmp_path / 'other', double)
        assert not wanted.exists() and path.name == wanted.name
        assert path.read_text(encoding='utf-8') == B.generate(where, double)
        paths.append(path)
    assert len(set(paths)) == len(made) == len(variants)
    assert B.shader_file('left', tmp_path, DBL).read_bytes() == paths[0].read_bytes()
    assert len(made) == len(variants)


def _passes(text):
    """[(directives, body lines)] per pass."""
    out = []
    for block in text.split('//!HOOK ')[1:]:
        lines = ('//!HOOK ' + block).strip().splitlines()
        out.append(([x for x in lines if x.startswith('//!')], [x for x in lines if not x.startswith('//!')]))
    return out


def _directive(directives, name):
    return next((d[len(name) + 4:] for d in directives if d.startswith(f'//!{name} ')), None)


def test_the_plain_shader_writes_the_chroma_at_the_luma_size():
    passes = _passes(B.generate('left'))
    assert [_directive(d, 'DESC') for d, _ in passes] == list(B.passes())
    assert all(_directive(d, 'HOOK') == 'CHROMA' and _directive(d, 'WHEN') is None for d, _ in passes)
    last = passes[-1][0]
    assert (_directive(last, 'WIDTH'), _directive(last, 'HEIGHT')) == ('HOOKED.w 2 *', 'HOOKED.h 2 *')


@pytest.mark.parametrize('api', ['vulkan', 'd3d11'])
def test_the_variant_for_the_doubler_writes_the_doubled_size_where_double_runs(api):
    from luxacris.doubler.shader import runs_when
    from luxacris.hook_gate import PAD
    passes = _passes(B.generate('top-left', DBL, api=api))
    names = [_directive(d, 'DESC') for d, _ in passes]
    when = [_directive(d, 'WHEN') for d, _ in passes]
    gate = f'LUMA.w 1919 > LUMA.w {1920 + PAD} < * LUMA.h 1079 > * LUMA.h {1080 + PAD} < * {runs_when(1.6)} *'
    # Pass 1 has two mutually exclusive forms on Vulkan, one shared form on Direct3D 11.
    first = [f'{gate} !', gate] if api == 'vulkan' else [None]
    assert when == first + [None, None, f'{gate} !', gate, gate, gate]
    for doubled in (False, True):
        condition = gate if doubled else f'{gate} !'
        active = [name for name, test in zip(names, when) if test in (None, condition)]
        assert active == list(B.passes(doubled))
    last = passes[-1][0]
    assert (_directive(last, 'WIDTH'), _directive(last, 'HEIGHT')) == ('HOOKED.w 4 *', 'HOOKED.h 4 *')
    assert B.passes(True) == tuple(f'{B.PREFIX} {n}' for n in (1, 2, 3, 5, 6, 7))
    assert runs_when(2.5) in B.generate('left', B.Double(1920, 1080, 2.5))     # the policy's threshold


@pytest.mark.parametrize('api', ['vulkan', 'd3d11'])
def test_the_picture_size_passes_are_the_same_in_both_variants(api):
    """Without Double the variant runs the plain shader's passes (one warm-up serves both)."""
    def strip(passes):
        return [([d for d in ds if not d.startswith('//!WHEN')], body) for ds, body in passes]
    for where in B.SITINGS:
        plain = _passes(B.generate(where, api=api))
        both = _passes(B.generate(where, DBL, api=api))
        native = [(ds, body) for ds, body in both
                  if not _directive(ds, 'WHEN') or _directive(ds, 'WHEN').endswith(' !')]
        assert strip(plain) == strip(native)


def test_it_is_placed_before_double():
    props = with_doubler(with_chroma(picture_properties(), 'chroma.glsl'), 'double.glsl')
    assert props['glsl-shaders'] == ['chroma.glsl', 'double.glsl']
    assert PIPELINE.index('custom') + 1 == PIPELINE.index('chroma') == PIPELINE.index('double') - 1
    assert with_chroma(picture_properties(), None) == picture_properties()


def test_the_shader_text_is_plain():
    for where in B.SITINGS:
        for double in (None, DBL):
            text = B.generate(where, double)
            lines = text.splitlines()
            assert lines[:4] == [B.TITLE, *B.LICENCE.splitlines()] and read_header(text)['Plugin-Version'] == str(B.VERSION)
            assert not [x for x in passes(text).splitlines() if '//' in x and not x.startswith('//!')]  # no comments
            assert '/*' not in text and all(re.fullmatch(r'n\d+', name) for name in own_names(text))
            assert set(re.findall(r'//!SAVE (\S+)', text)) <= {f'LUXACRIS_C{n}' for n in range(1, 6)}


# The shader texts, pinned: a change to the generator changes them; check the new pictures, then pin it here. The digests
# are of the passes (shader_write.passes, what libplacebo reads), so the interface header leaves them as
# verified.
VERIFIED = {
    ('vulkan', 'left', False): 'fd0595ec6f7bef9294ef884d3748223384afe70f57c5bd6b230d4e58bb5b14ad',
    ('vulkan', 'left', True): 'baf1c0d3259063292c9e54c2016f01090b6c32e2b4feaa8742a46dbd27b60bc4',
    ('vulkan', 'top-left', False): 'cd1f70edbe70ff66f21a44a6f1734fd5e9b08bf81d9c8e0749ef78be311632d5',
    ('vulkan', 'top-left', True): '448dbac6fb9e77d916656ffd0b9b5b0d1d7ee837da8357d02321f613f15ed121',
    ('vulkan', 'centre', False): '0d98342c99036a8fe20493a2cb5be92a0213c8c24aa80ec6e370a701db178476',
    ('vulkan', 'centre', True): '70fcf35cf9c70687459f3f8c72b54826fab02037950e46aacb8df96cde4fb0e0',
    ('d3d11', 'left', False): '23f0e5cb2fb524c4a7872125be0df0dca90393796d6be06b6cd2c0c884cfdd54',
    ('d3d11', 'left', True): '384a0c07bd08ee7297ca7ba92e7c888de0b8411f1644d1624fc00f544cab2b69',
    ('d3d11', 'top-left', False): '4c4a1583ce6242f63106f7569fc3f515639b50f97ad0fdd3559bdc8f8a328c3e',
    ('d3d11', 'top-left', True): '66dd7ae171b30c12d702f5fcd60bce0bef6a55a333189eb340baac6a4d793a42',
    ('d3d11', 'centre', False): '32f66d597f85ef3ac5b07fb6cc4e85d0f6cf6b2f0e2aff16d0178bdc2d5d4041',
    ('d3d11', 'centre', True): '3f807973a3eacb57cc63ab116d65df8aa07a865ed4f5e32d0e5d75d3a187b516',
}


# The generation the pins belong to (the header's Plugin-Version): passes that give another picture are a new
# generation, so this number is raised with the pins.
VERIFIED_VERSION = 3


def test_the_verified_texts_are_this_generations():
    assert B.VERSION == VERIFIED_VERSION


@pytest.mark.parametrize('api, verified', [('vulkan', 'vulkan'), ('d3d11', 'd3d11'), ('opengl', 'vulkan')])
@pytest.mark.parametrize('where', B.SITINGS)
@pytest.mark.parametrize('double', [False, True])
def test_the_shader_text_is_the_verified_one(api, verified, where, double, tmp_path):
    import hashlib
    from luxacris import plugin_shaders
    source = plugin_shaders.Source(1920, 1080, 8)
    text = B.generate(where, DBL if double else None, api=api)
    assert hashlib.sha256(passes(text).encode()).hexdigest() == VERIFIED[verified, where, double]
    path = plugin_shaders.shader_file('chroma', source, tmp_path, preset=where, api=api, doubled=double)
    assert path.read_text(encoding='utf-8') == text


def test_context_and_api_choose_the_verified_program():
    from luxacris.gpu_context import CONTEXTS
    for where in B.SITINGS:
        for double in (None, DBL):
            vk = B.generate(where, double, api='vulkan')
            dx = B.generate(where, double, api='d3d11')
            assert vk != dx
            for context, api in CONTEXTS.items():
                expected = vk if api in ('vulkan', 'opengl') else dx
                assert B.generate(where, double, api=context) == expected
                assert B.generate(where, double, api=api) == expected
            for context in ('', None, 'future'):
                assert B.generate(where, double, api=context) == dx


def test_a_failure_that_names_only_a_saved_texture_is_chromas():
    """libplacebo's compile log may name a saved texture alone (NAME_raw, NAME_pos): every texture the shaders
    save is recognised as Chroma's and as no other plugin's."""
    from luxacris import plugin_shaders
    saved = {name for where in B.SITINGS for double in (None, DBL)
             for name in re.findall(r'//!SAVE (\S+)', B.generate(where, double))}
    assert saved == {f'LUXACRIS_C{n}' for n in range(1, 6)}
    for name in sorted(saved):
        for line in (f"error: '{name}_raw' : undeclared identifier", f'#define {name}_pos _5',
                     f'vec2 {name}_size', f'{name}_pt', f'{name}_tex(', f"'{name}' : redefinition"):
            named = [kind for kind, names in plugin_shaders.SHADER_NAMES.items() if names.search(line)]
            assert named == ['chroma'], line


PASS = '//!HOOK {hook}\n//!BIND HOOKED\n{more}vec4 hook() {{ return HOOKED_tex(HOOKED_pos); }}\n'


@pytest.mark.parametrize('hook, more, conflict', [
    ('CHROMA', '', True),                                                    # works on the chroma
    ('LUMA', '//!WIDTH HOOKED.w 2 *\n//!HEIGHT HOOKED.h 2 *\n', True),        # resizes the luma
    ('LUMA', '//!SAVE LUMA\n//!WIDTH HOOKED.w 2 *\n', True),
    ('LUMA', '//!SAVE MINE\n//!WIDTH HOOKED.w 2 /\n//!HEIGHT HOOKED.h 2 /\n', False),   # its own texture
    ('LUMA', '', False),                                                     # same size
    ('MAIN', '//!WIDTH HOOKED.w 2 *\n', False),                              # after the planes are merged
])
def test_which_custom_shaders_turn_it_off(hook, more, conflict):
    # read by the one parser of the user's shaders (luxacris.user_shaders, design 11.32)
    def custom_conflict(text):
        return parse(text).chroma_conflict()
    text = PASS.format(hook=hook, more=more)
    assert custom_conflict(text) is conflict
    # one such pass among others decides it, wherever it is
    assert custom_conflict(PASS.format(hook='MAIN', more='') + '\n' + text) is conflict
    assert custom_conflict(text + '\n' + PASS.format(hook='LUMA', more='//!SAVE X\n//!WIDTH 64\n')) is conflict



# ---------------------------------------------------------------- the player
@pytest.fixture
def player(tmp_path, monkeypatch):
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QApplication
    from luxacris import app
    from luxacris.app import PlayerWindow
    from luxacris.backend import MpvBackend
    QApplication.instance() or QApplication([])
    monkeypatch.setattr(MpvBackend, 'start', lambda *_: None)
    monkeypatch.setattr('luxacris.player_shaders.SHADER_CACHE', tmp_path / 'shaders')
    window = PlayerWindow(settings=QSettings(str(tmp_path / 'player.ini'), QSettings.Format.IniFormat))
    props, notes = {}, []
    monkeypatch.setattr(window.backend, 'set', lambda key, value: props.__setitem__(key, value))
    monkeypatch.setattr(window.backend, 'command', lambda *args: None)
    monkeypatch.setattr(window.backend, 'note', notes.append)
    monkeypatch.setattr(window, '_doubler_shader', lambda bypass=False: None)    # Double not loaded (one test loads it)
    window.props, window.notes = props, notes
    yield window
    window.settings_menu.hide()
    window.close()


def _video(window, **params):
    window.video_params = {**SDR, **params}
    window._video_format_changed(force=True)


def _ours(window):
    return [s for s in window.props['glsl-shaders'] if Path(s).name.startswith('chroma-')]


def test_chroma_by_default_and_spline36_once_chosen(player):
    _video(player)
    [shader] = _ours(player)
    assert Path(shader).name == B.shader_path('left', Path(shader).parent).name
    assert player.props['cscale'] == 'spline36' and 'chroma' in player.active_shaders
    assert player.picture_values()['chroma'] == 'Chroma'
    assert 'Chroma upscaling: 4:2:0 → 4:4:4 · Chroma' in player.processing_lines()
    assert 'chromaOff' not in player.pipeline_state() and not RP.chroma_off_lines(player.pipeline_state())
    assert not [n for n in player.notes if n.startswith('Player: Chroma')]
    player.change_rescale('chroma', 'spline36')
    assert not _ours(player) and player.props['cscale'] == 'spline36'
    assert player.picture_values()['chroma'] == 'Spline36'
    assert 'Chroma upscaling: 4:2:0 → 4:4:4 · Spline36' in player.processing_lines()
    assert 'chromaOff' not in player.pipeline_state() and not [n for n in player.notes if 'Chroma off' in n]


@pytest.mark.parametrize('saved, chroma', [
    ({'rescalePolicy': '{"chroma": "spline36"}'}, 'spline36'),      # chosen in place of the default
    ({'rescalePolicy': '{"chroma": "bilinear"}'}, 'bilinear'),
    ({'rescalePolicy': '{"chroma": "chroma"}'}, 'chroma'),
    ({'rescalePolicy': '{"double": "double-movie"}'}, 'chroma'),              # Spline36, then the default, saved as nothing
    ({'chroma': 'spline36'}, 'chroma'),          # a key of the builds before Rescale: not read
    ({}, 'chroma'),
])
def test_a_saved_chroma_choice_is_kept_and_saved_again(tmp_path, monkeypatch, saved, chroma):
    """A chroma choice the viewer saved is kept, and saved again at close: only
    what differs from the default, so Spline36 is now saved."""
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QApplication
    from luxacris.app import PlayerWindow
    from luxacris.backend import MpvBackend
    QApplication.instance() or QApplication([])
    monkeypatch.setattr(MpvBackend, 'start', lambda *_: None)
    path = str(tmp_path / 'player.ini')
    settings = QSettings(path, QSettings.Format.IniFormat)
    for key, value in saved.items():
        settings.setValue(key, value)
    settings.sync()
    window = PlayerWindow(settings=QSettings(path, QSettings.Format.IniFormat))
    assert window.rescale_policy.chroma == chroma
    window.settings_menu.hide()
    window.close()
    data = json.loads(QSettings(path, QSettings.Format.IniFormat).value('rescalePolicy', '{}') or '{}')
    assert data.get('chroma', 'chroma') == chroma


def test_an_unknown_chroma_value_is_refused_like_any_other():
    """No chroma value of an earlier build is read under today's name (the clean break): an unknown
    one gives way to the default, said, in a saved policy; the browser's is refused."""
    from luxacris.browser_protocol import validate_picture
    policy, problems = read_rescale_policy({'chroma': 'a value of another build'})
    assert policy == RescalePolicy() and len(problems) == 1 and problems[0].startswith('the chroma upscaler')
    with pytest.raises(ValueError):
        RP.change(RescalePolicy(), 'chroma', 'a value of another build')
    with pytest.raises(ValueError):
        validate_picture({'chroma': 'a value of another build'})
    # a film's own pipeline (local_film.read_own): a stored "chroma" is its own choice
    from luxacris.local_film import read_own
    defaults = {'post': {}, 'pipeline': rescale_data(RescalePolicy()), 'hdr': {}}
    assert read_own({'pipeline': {'chroma': 'chroma'}}, defaults) == ({'pipeline': {'chroma': 'chroma'}}, [])
    assert read_own({'pipeline': {'chroma': 'spline36'}}, defaults) == ({'pipeline': {'chroma': 'spline36'}}, [])


def test_the_renderer_and_siting_pick_the_shader_for_the_player_and_fit(player, monkeypatch):
    player.change_rescale('chroma', 'chroma')
    for api in ('opengl', 'vulkan', 'd3d11', 'opengl', 'vulkan'):
        monkeypatch.setattr(player, 'render_api', lambda: api)
        for location, where in (('uhd', 'top-left'), ('mpeg1/jpeg', 'centre'), ('mpeg2/4/h264', 'left')):
            _video(player, **{'chroma-location': location})
            [shader] = _ours(player)
            expected = B.shader_path(where, Path(shader).parent, api=api)
            assert Path(shader) == expected
            assert player._tier_wants['chroma'] == expected.name
            assert expected.read_text(encoding='utf-8') == B.generate(where, api=api)
            assert {cls.api for cls, src in player._chroma_jobs(where, True)} == {api}


@pytest.mark.parametrize('recorded, initial, context, actual', [
    (None, 'vulkan', 'd3d11', 'd3d11'),
    ('d3d11', 'd3d11', 'winvk', 'vulkan'),
])
def test_chroma_follows_a_late_renderer_without_double(player, monkeypatch, recorded, initial, context, actual):
    # The first shader follows the request or last preparation. mpv can then name a different API.
    monkeypatch.delenv('LUXACRIS_GPU_API', raising=False)
    monkeypatch.setattr(player, '_recorded_api', lambda: recorded)
    monkeypatch.setattr(player, '_doubler_chosen', lambda: False)
    player.set_picture({'rescale': True, 'artifacts': False, 'denoise': False})
    _video(player)

    def check(api):
        [shader] = _ours(player)
        expected = B.shader_path('left', Path(shader).parent, api=api)
        assert Path(shader) == expected
        assert player._tier_wants['chroma'] == expected.name
        assert expected.is_file()

    def change(name):
        player._event({'event': 'property-change', 'name': 'current-gpu-context', 'data': name})

    check(initial)
    change(context)
    check(actual)
    other = 'winvk' if context == 'd3d11' else 'd3d11'
    change(other)
    check(initial)
    player.change_rescale('chroma', 'spline36')
    assert not _ours(player)
    change(context)
    assert not _ours(player) and 'chroma' not in player._tier_wants


def _custom(window, tmp_path, text):
    path = tmp_path / 'mine.glsl'
    path.write_text(text, encoding='utf-8')
    use_your_shaders(window, path, placement='doubler' if 'WIDTH' in text else 'source')


def _unwritable(window, monkeypatch):
    from luxacris import chroma

    def fail(*_args, **_kwargs):
        raise OSError('disk full')
    monkeypatch.setattr(chroma, 'shader_file', fail)
    window._shader_files.clear()
    window.apply_picture()


def _gpu_failure(window):
    """What a GPU really logs when one of Chroma's passes fails: the pass's compile log, whose source
    names Chroma's textures only as LUXACRIS_C3_raw and the like, then a failure naming nothing."""
    from test_rca_mma import HOOK_FAILED, compile_log
    window._diagnostic(compile_log('#define LUMA_raw _2', '#define LUXACRIS_C3_raw _4', '#define LUXACRIS_C3_pos _5'))
    window._diagnostic(HOOK_FAILED)


def _dolby_vision(window, residual, profile=7):
    """A Dolby Vision video whose file's first RPU says `residual` (media_colour.DolbyVision)."""
    from luxacris.media_colour import Colour, DolbyVision
    window.display.expect(Colour('hevc', 16, 9, 'bitstream', DolbyVision(profile, 6, el=profile == 7, compatibility=6,
                                                                          in_stream=True, residual=residual)))
    window.dv_profile = profile
    _video(window, pixelformat='yuv420p10', gamma='pq', colormatrix='dolbyvision')


def _idle(window):
    window.hook_idle.add('chroma')
    window.apply_picture()


OFF = {
    '4:2:2': (lambda w, *_: _video(w, pixelformat='yuv422p'), lambda w: B.FOR_420, '4:2:2'),
    'siting': (lambda w, *_: _video(w, **{'chroma-location': 'top'}), lambda w: 'chroma siting top not supported',
               '4:2:0'),
    'dolby vision 7 not identified': (lambda w, *_: _dolby_vision(w, residual=None),
                                      lambda w: 'Dolby Vision profile 7 (enhancement layer not identified)', '4:2:0'),
    'custom chroma': (lambda w, tmp, _: _custom(w, tmp, '//!HOOK CHROMA\n//!BIND HOOKED\nvec4 hook() '
                                                       '{ return HOOKED_tex(HOOKED_pos); }\n'),
                      lambda w: B.CUSTOM, '4:2:0'),
    'custom luma size': (lambda w, tmp, _: _custom(w, tmp, '//!HOOK LUMA\n//!BIND HOOKED\n//!WIDTH HOOKED.w 2 *\n'
                                                          '//!HEIGHT HOOKED.h 2 *\nvec4 hook() '
                                                          '{ return HOOKED_tex(HOOKED_pos); }\n'),
                         lambda w: B.CUSTOM, '4:2:0'),
    'unwritable': (lambda w, _, mp: _unwritable(w, mp), lambda w: 'shader could not be written', '4:2:0'),
    'gpu failure': (lambda w, *_: _gpu_failure(w), lambda w: 'failed on this GPU', '4:2:0'),
    'did not run': (lambda w, *_: _idle(w), lambda w: w._hook_idle_reason(), '4:2:0'),
    'fit to this gpu': (lambda w, *_: _too_slow(w), lambda w: 'too slow on this GPU', '4:2:0'),
}


def _too_slow(window):
    """Fit to this GPU's step: Spline36 in place of Chroma (quality_tiers 'chroma')."""
    window.tier_steps = ('chroma',)
    window.apply_picture()


@pytest.mark.parametrize('case', OFF)
def test_off_means_off_and_says_why(player, tmp_path, monkeypatch, case):
    make, reason, layout = OFF[case]
    player.change_rescale('chroma', 'chroma')
    _video(player)
    assert _ours(player)
    make(player, tmp_path, monkeypatch)
    why = reason(player)
    assert not _ours(player) and 'chroma' not in player.active_shaders, case
    assert player.props['cscale'] == 'spline36'          # mpv's Spline36 scales the chroma, said
    line = f'Chroma upscaling: {layout} → 4:4:4 · Spline36 · Chroma off: {why}'
    assert line in player.processing_lines(), (case, player.processing_lines())
    assert player.picture_values()['chroma'] == 'Spline36 · Chroma off'
    assert player.picture_state()['chromaStatus'] == f'Now {line.split(": ", 1)[1]}'
    assert player.pipeline_state()['chromaOff'] == why
    said = RP.chroma_off_lines(player.pipeline_state())
    assert said == [f'Chroma is off for this video: {why}. Spline36 scales the chroma.']
    rows = RP.menu_rows(player.rescale_policy, player.pipeline_state(), 'pipeline_chroma')
    assert said[0] in [row.get('text') for row in rows]
    assert f'Player: Chroma off: {why}; Spline36 scales the chroma' in player.notes


def test_its_failure_turns_chroma_off_not_another_stage(player):
    """With Deband loaded too (first in the blame order for a failure naming nothing), the compile log
    before the failure names Chroma: Chroma turns off, Deband stays on."""
    player.change_rescale('chroma', 'chroma')
    _video(player)
    assert {'chroma', 'pmp'} <= set(player.active_shaders), player.active_shaders
    _gpu_failure(player)
    assert player.chroma_failed and not player.deband_failed
    assert 'chroma' not in player.active_shaders and 'pmp' in player.active_shaders


@pytest.mark.parametrize('kind, line', [
    ('chroma', '[vo/gpu-next/libplacebo] [  9] #define LUXACRIS_C3_raw _4'),
    ('chroma', '[vo/gpu-next/libplacebo] [ 12] #define LUXACRIS_C1_pos _7'),
    ('chroma', '[vo/gpu-next] Cannot load C:/Users/x/AppData/Local/luxacris/shaders/chroma-0123456789ab.glsl'),
    ('upscale', '[vo/gpu-next/libplacebo] [  9] #define UPSCALE_X1_raw _3'),
    ('downscale', '[vo/gpu-next/libplacebo] [  9] #define LUXACRIS_X1_raw _3'),
    ('motion', '[vo/gpu-next/libplacebo] [  9] #define MOTION_X1_raw _3'),
])
def test_compile_logs_name_the_shader_by_its_textures(kind, line):
    from luxacris.app import SHADER_NAMES
    assert [k for k, pattern in SHADER_NAMES.items() if pattern.search(line)] == [kind]


@pytest.mark.parametrize('name', ['MOTION_BLUR', 'MOTION_VEC', 'UPSCALE_TEX', 'LUXACRIS_XY'])
def test_a_user_shaders_own_names_name_none_of_ours(name):
    from luxacris.app import SHADER_NAMES
    line = f'[vo/gpu-next/libplacebo] [  9] #define {name}_raw _3'
    assert [k for k, pattern in SHADER_NAMES.items() if pattern.search(line)] == []


def test_a_custom_shader_that_keeps_the_planes_leaves_it_on(player, tmp_path):
    player.change_rescale('chroma', 'chroma')
    _video(player)
    _custom(player, tmp_path, '//!HOOK LUMA\n//!BIND HOOKED\nvec4 hook() { return HOOKED_tex(HOOKED_pos); }\n\n'
                              '//!HOOK MAIN\n//!BIND HOOKED\n//!WIDTH HOOKED.w 2 *\n//!HEIGHT HOOKED.h 2 *\n'
                              'vec4 hook() { return HOOKED_tex(HOOKED_pos); }\n')
    assert _ours(player) and 'chromaOff' not in player.pipeline_state()


@pytest.mark.parametrize('pixelformat, value', [('yuv444p', 'Not needed (4:4:4)'), ('gbrp', 'Not needed (RGB)')])
def test_full_resolution_chroma_needs_nothing_and_nothing_is_said(player, pixelformat, value):
    _video(player, pixelformat=pixelformat)
    assert not _ours(player) and player.picture_values()['chroma'] == value
    assert not [line for line in player.processing_lines() if line.startswith('Chroma upscaling')]
    assert player.chroma_off == '' and 'chromaOff' not in player.pipeline_state()
    assert not [n for n in player.notes if n.startswith('Player: Chroma')]


def test_compare_and_rescale_off_scale_plainly_without_a_reason(player):
    player.change_rescale('chroma', 'chroma')
    _video(player)
    player.set_picture({'rescale': False})
    assert not _ours(player) and player.props['cscale'] == 'bilinear' and 'chromaOff' not in player.pipeline_state()
    player.set_picture({'rescale': True})
    assert _ours(player)
    player.compare.click()
    assert not _ours(player) and player.props['cscale'] == 'bilinear' and 'chromaOff' not in player.pipeline_state()


def test_with_the_doubler_loaded_it_is_the_variant_for_double(player, tmp_path, monkeypatch):
    dbl = tmp_path / 'dbl.glsl'
    dbl.write_text('//!HOOK LUMA\n', encoding='utf-8')
    monkeypatch.setattr(player, '_doubler_shader', lambda bypass=False: None if bypass else str(dbl))
    player.change_rescale('chroma', 'chroma')
    _video(player, **{'chroma-location': 'uhd'})
    [shader] = _ours(player)
    double = B.Double(1920, 1080, player.rescale_policy.double_above)
    assert Path(shader).name == B.shader_path('top-left', Path(shader).parent, double).name
    shaders = list(player.props['glsl-shaders'])
    assert shaders.index(shader) < shaders.index(str(dbl))       # before Double (config.PIPELINE)


@pytest.mark.parametrize('case', ['mel', 'layer off', 'rpu off', 'profile 8'])
def test_chroma_runs_where_no_enhancement_layer_is_added(player, case):
    """Measured (docs/local-player-design.md 11.18): with a minimal enhancement layer,
    the layer off or the RPU off, nothing is added after Chroma, as on profile 8."""
    player.change_rescale('chroma', 'chroma')
    if case == 'layer off':
        player.set_display_setup(enhancement_layer=False)
    elif case == 'rpu off':
        player.set_display_setup(dolby_vision=False)
    _dolby_vision(player, residual=case in ('layer off', 'rpu off'), profile=8 if case == 'profile 8' else 7)
    assert _ours(player) and player.chroma_off == '', (case, player.chroma_off)


BASE_NOTE = 'Player: Chroma runs on the Dolby Vision base layer (FEL): the enhancement layer is added after it'


def _base_layer_said(window):
    line = 'Chroma upscaling: 4:2:0 → 4:4:4 · Chroma · on the Dolby Vision base layer'
    return (window.chroma_base_layer and line in window.processing_lines()
            and window.picture_state()['chromaStatus'] == 'Now ' + line.split(': ', 1)[1])


def test_a_full_enhancement_layer_runs_it_on_the_base_layer_and_says_so(player):
    """With the layer added after it, Chroma runs on
    the base layer; its line says so, and the Playback log once per file."""
    player.set_display_setup(enhancement_layer=False)
    _dolby_vision(player, residual=True)
    [shader] = _ours(player)
    assert not player.chroma_base_layer and not _base_layer_said(player)
    player.set_display_setup(enhancement_layer=True)
    assert _ours(player) == [shader] and player.chroma_off == '' and _base_layer_said(player)
    assert 'chromaOff' not in player.pipeline_state() and player.picture_values()['chroma'] == 'Chroma'
    assert player.notes.count(BASE_NOTE) == 1
    player.apply_picture()
    assert player.notes.count(BASE_NOTE) == 1
    player.set_display_setup(enhancement_layer=False)
    assert _ours(player) == [shader] and player.chroma_off == '' and not _base_layer_said(player)
    assert not [n for n in player.notes if 'Chroma off' in n]


def test_a_rendered_frame_that_adds_the_enhancement_layer_moves_chroma_to_the_base_layer(player):
    """The file's RPU said MEL, the rendered frame's passes show the residual added (libplacebo's
    "enhancement layer" pass): the passes win, for the rest of the file."""
    _dolby_vision(player, residual=False)
    [shader] = _ours(player)
    player._info_passes({'fresh': [{'desc': 'color decoding, reshaping'}]})
    assert not player.chroma_base_layer
    player._info_passes({'fresh': [{'desc': 'color decoding, reshaping, enhancement layer'}]})
    assert _ours(player) == [shader] and _base_layer_said(player) and player.notes.count(BASE_NOTE) == 1
    _video(player, pixelformat='yuv420p10', gamma='pq', colormatrix='dolbyvision', w=1920)
    assert player.chroma_base_layer             # still this file
    player._event({'event': 'start-file'})
    _dolby_vision(player, residual=False)
    assert _ours(player) and not player.chroma_base_layer    # the next file is read again
