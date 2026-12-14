# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""The plugins' shaders outside the player (luxacris/plugin_shaders.py): every shader the test pack
and the golden-frame tests ask for can be made, on the CPU, and its passes carry the names the
player recognises (plugin_shaders.SHADER_NAMES). A renamed generator module or pass name that misses
plugin_shaders.py fails here, in the routine tier, not only on a GPU."""
import pytest

from golden_frames import CASES, wanted_passes
from luxacris import plugin_shaders, shader_forms, test_pack
from luxacris.user_shaders import descriptions


def check(plugin, path):
    names = descriptions(path)
    assert names, f'{path.name}: no passes'
    assert all(plugin_shaders.is_pass(plugin, n) for n in names), (plugin, names)
    others = [p for p in plugin_shaders.PLUGINS if p != plugin and any(plugin_shaders.is_pass(p, n) for n in names)]
    assert not others, f'{plugin} passes also read as {others}: {names}'


@pytest.mark.parametrize('label,size,plugins', test_pack.PROCESSING, ids=[p[0] for p in test_pack.PROCESSING])
def test_the_test_pack_makes_every_plugins_shader(label, size, plugins, tmp_path):
    paths = test_pack.shaders(plugins, tmp_path)
    made = [p for p in plugins if plugin_shaders.available(p)]
    assert len(paths) == len(made)
    for plugin, path in zip(made, paths):
        check(plugin, path)


@pytest.mark.parametrize('case', [name for name, spec in CASES.items() if spec.plugin == 'denoise'])
def test_denoise_golden_cases_use_the_renderer_program_including_after_the_layer(case, tmp_path):
    from luxacris import denoise
    spec = CASES[case]
    strength = spec.preset or denoise.DEFAULT
    fmt = denoise.VideoFormat(*spec.source, spec.bits, (2, 2), after=spec.after)
    for api in ('d3d11', 'vulkan'):
        actual = spec.shader(tmp_path / api, api)
        assert actual == denoise.shader_path(fmt, strength, tmp_path / api, large=api == 'd3d11')
        source = plugin_shaders.Source(*spec.source, spec.bits, spec.trc)
        portable = plugin_shaders.shader_file('denoise', source, tmp_path, preset=spec.preset, after=spec.after,
                                              api=api, denoise_small=True)
        assert portable == denoise.shader_path(fmt, strength, tmp_path, small=True)


@pytest.mark.parametrize('case', sorted(CASES))
def test_every_golden_case_makes_its_shader_and_knows_its_passes(case, tmp_path):
    spec = CASES[case]
    if why := spec.unavailable():
        pytest.skip(why)
    for api in spec.apis:
        paths = spec.shaders(tmp_path / api, api)
        assert len(paths) == len(spec.plugins)
        for stage, path in zip(spec.stages(api), paths):
            check(stage.plugin, path)
            prefix, = wanted_passes(path)
            assert all(n.startswith(prefix) for n in descriptions(path))
            assert ('mma' in path.name) == stage.mma


@pytest.mark.parametrize('preset,trc,model,strength', [
    ('streamed', 'sdr', 'streamed', None),
    ('streamed:compressed', 'sdr', 'streamed', ('compressed', 'sdr')),
    ('streamed:detail', 'pq', 'streamed', ('detail', 'hdr')),
    ('streamed:compressed', 'hlg', 'streamed', ('compressed', 'hdr')),
    (None, 'sdr', 'clean', None),
])
def test_double_stream_takes_the_strength_its_preset_names(preset, trc, model, strength, monkeypatch, tmp_path):
    """'streamed:<Restore preset>' makes Double Stream at the strength the player gives it beside that Restore
    preset (doubler.SIGMA, the SDR or HDR one by the source); a bare model at the shader's own default. The
    shader learns the source's depth and whether it is HDR."""
    from luxacris import doubler
    made = []
    monkeypatch.setattr(doubler, 'shader_file', lambda fmt, name, folder, sigma=None, **kw: made.append(
        (name, sigma, fmt.bits, fmt.hdr)))
    bits = 10 if trc != 'sdr' else 8
    plugin_shaders.shader_file('double', plugin_shaders.Source(320, 180, bits, trc), tmp_path, preset=preset)
    assert made == [(model, doubler.SIGMA[strength[0]][strength[1]] if strength else None, bits, trc != 'sdr')]
    assert plugin_shaders.double_preset(preset) == (model, strength[0] if strength else None)


def test_a_case_whose_plugin_is_not_shipped_skips_with_its_name(monkeypatch, tmp_path):
    """Off means off: without Double's models a case that needs one skips, saying which (the user-facing
    name), and nothing else is made in its place."""
    from luxacris import doubler
    asked = []
    monkeypatch.setattr(doubler, 'shipped', lambda model: asked.append(model) or False)
    for case, name in (('double-max-mma', 'Double Max'), ('double-stream', 'Double Stream'),
                       ('double-stream-pq', 'Double Stream'),
                       ('double', 'Double Movie'), ('chain-pq', 'Double Movie')):
        asked.clear()
        assert CASES[case].unavailable() == f'{name} is not shipped in this build'
        assert asked and all(':' not in model for model in asked), asked      # the model, not 'streamed:detail'
        with pytest.raises(pytest.skip.Exception, match=f'^{name} is not shipped in this build$'):
            test_every_golden_case_makes_its_shader_and_knows_its_passes(case, tmp_path)
    assert CASES['restore'].unavailable() == ''
    assert not list(tmp_path.iterdir())


def test_the_registry_names_every_generator_and_pass_pattern_the_player_has():
    """One row per plugin: its module imports and makes shaders, and its pass-name key is one of the
    player's (plugin_shaders.SHADER_NAMES), the same the player uses for that stage (app.STAGE_KINDS)."""
    from luxacris.app import STAGE_KINDS
    from luxacris.plugin_shaders import SHADER_NAMES
    for name, plugin in plugin_shaders.REGISTRY.items():
        assert callable(plugin_shaders.module(name).shader_file), name
        assert plugin.names in SHADER_NAMES and STAGE_KINDS[name] == plugin.names, name
    with pytest.raises(KeyError):
        plugin_shaders.shader_file('no-such-plugin', plugin_shaders.Source(64, 64), '.')


@pytest.mark.parametrize('plugin', plugin_shaders.PLUGINS)
def test_every_generator_makes_its_shader_on_the_cpu(plugin, tmp_path):
    if not plugin_shaders.available(plugin):
        pytest.skip(f'{plugin} is not shipped in this build')
    check(plugin, plugin_shaders.shader_file(plugin, plugin_shaders.Source(1920, 1080, 8), tmp_path))


def test_parameters_and_textures_are_not_passes(tmp_path):
    shader = tmp_path / 's.glsl'
    shader.write_text('//!PARAM strength\n//!DESC Strength\n//!TYPE float\n1.0\n\n'
                      '//!HOOK MAIN\n//!BIND HOOKED\n//!DESC X pass 1\nvec4 hook() { return HOOKED_tex(HOOKED_pos); }\n'
                      '//!DESC X pass 2\n//!HOOK LUMA\nvec4 hook() { return HOOKED_tex(HOOKED_pos); }\n',
                      encoding='utf-8')
    assert descriptions(shader) == ['X pass 1', 'X pass 2']
    assert wanted_passes(shader) == ('X pass',)


FILE_NAMED = ('denoise', 'chroma', 'downscale', 'upscale', 'motion', 'sharpen', 'dither')


@pytest.mark.parametrize('label,size,plugins', test_pack.PROCESSING, ids=[p[0] for p in test_pack.PROCESSING])
def test_our_shader_files_are_known_by_name_and_a_users_named_like_them_are_not(label, size, plugins, tmp_path):
    """mpv's errors may name a shader by its file: ours (<plugin>-...-<12 hex digits>.glsl, as each generator
    names its cache file) read as that plugin, a user's own sharpen-cas.glsl or denoise-strong.glsl as none,
    so a line naming it is blamed on the user's shader alone (player_failures._kinds_named)."""
    made = [p for p in plugins if plugin_shaders.available(p)]
    for plugin, path in zip(made, test_pack.shaders(plugins, tmp_path)):
        key = plugin_shaders.REGISTRY[plugin].names
        if key in FILE_NAMED:
            for named in (path, shader_forms.before_grain_path(path)):     # also moved before the film grain
                line = f"[vo/gpu-next] Failed to load shader file {named}"
                assert plugin_shaders.SHADER_NAMES[key].search(line), (plugin, named.name)
    for key in FILE_NAMED:
        for mine in (f'{key}-cas.glsl', f'{key}-strong.glsl', f'{key}-v2-final.glsl', f'my-{key}-0123456789ab.glsl'):
            line = f"[vo/gpu-next] Failed to load shader file C:\\Users\\me\\shaders\\{mine}"
            assert not plugin_shaders.SHADER_NAMES[key].search(line), (key, mine)
