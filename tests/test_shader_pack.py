# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""The shader pack for other mpv players (scripts/build_shader_pack.py, docs/user-guide/shader-pack.md):
its files, their headers and licences, the README's rows against the plugins and against what runs only in
the player, and the sample mpv.conf's profiles. Routine: no GPU. In mpv: tests/test_shader_pack_mpv.py."""
import collections
import functools
import hashlib
import itertools
import os
from pathlib import Path
import re
import sys
import time
import zipfile

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.append(str(ROOT / 'scripts'))      # after tests/: scripts/ has a golden_frames.py of its own
import build_shader_pack as B  # noqa: E402

from luxacris import config, plugin_shaders  # noqa: E402
from luxacris.shader_write import (APACHE, COPYRIGHT, GPL_ONLY, HOOK_INTERFACE, NEXT_PLANES, SPDX_TAG,  # noqa: E402
                                   passes, read_header)

VERSION = '9.8.7'
APACHE_PLUGINS = {'restore', 'double', 'sharpen', 'dither'}


BUILT = 'built'             # beside the pack: its builder finished


@pytest.fixture(scope='module')
def pack(tmp_path_factory):
    """The pack, built once in a test run and only read by the tests: the workers of a parallel run share
    the run's folder, the first to ask builds the pack there and the others wait for its mark."""
    base = tmp_path_factory.getbasetemp()
    out = (base.parent if os.environ.get('PYTEST_XDIST_WORKER') else base) / 'shader-pack'
    try:
        out.mkdir()
    except FileExistsError:             # another worker builds it, or has
        deadline = time.monotonic() + 120
        while not (out / BUILT).exists():
            assert time.monotonic() < deadline, f'no pack in {out} after 120 s: the worker that builds it failed'
            time.sleep(0.1)
    else:
        B.build(out, VERSION)
        (out / BUILT).touch()
    dist = out / f'{B.NAME}-{VERSION}'
    return dist, out / f'{dist.name}.zip'


def texts(dist):
    return {s.name: (dist / B.SHADERS / s.name).read_text(encoding='utf-8') for s in B.shaders()}


# ---------------------------------------------------------------- files

def test_the_zip_holds_the_pack_and_nothing_else(pack):
    dist, z = pack
    root = f'{B.NAME}-{VERSION}'
    assert dist.name == root and z.name == f'{root}.zip'
    expected = sorted(['README.md', B.CONF, 'LuxAcris-SOURCE-OFFER.txt', *B.LICENCE_FILES]
                      + [f'{B.SHADERS}/{s.name}' for s in B.shaders()])
    with zipfile.ZipFile(z) as zf:
        names = zf.namelist()
        assert sorted(names) == [f'{root}/{n}' for n in expected]
        for name in expected:
            assert zf.read(f'{root}/{name}') == (dist / name).read_bytes(), name
    assert z.with_suffix('.zip.sha256').read_text(encoding='ascii') == \
        f'{hashlib.sha256(z.read_bytes()).hexdigest()}  {z.name}\n'


# The pack's files per plugin: a change to what the pack holds changes this table too.
COUNTS = {'denoise': 10, 'restore': 12, 'deband': 4, 'chroma': 18, 'double': 6, 'upscale': 3, 'downscale': 3,
          'sharpen': 9, 'dither': 2}


def test_the_pack_holds_these_files_per_plugin(pack):
    assert collections.Counter(s.plugin for s in B.shaders()) == COUNTS
    assert len(list((pack[0] / B.SHADERS).iterdir())) == sum(COUNTS.values())


def test_its_text_files_have_lf_line_endings_whatever_the_checkout(pack, tmp_path, monkeypatch):
    dist, _ = pack
    for path in dist.rglob('*'):
        if path.is_file():
            assert b'\r' not in path.read_bytes(), path.name
    crlf = tmp_path / 'README-crlf.md'          # a checkout with CRLF endings gives the same README
    crlf.write_bytes(B.README.read_bytes().replace(b'\r\n', b'\n').replace(b'\n', b'\r\n'))
    monkeypatch.setattr(B, 'README', crlf)
    again, _ = B.build(tmp_path / 'again', VERSION, package=False)
    assert (again / 'README.md').read_bytes() == (dist / 'README.md').read_bytes()


def test_the_same_inputs_give_the_same_zip(pack, tmp_path):
    _, z = pack
    _, again = B.build(tmp_path, VERSION)
    assert again.read_bytes() == z.read_bytes()


def test_file_names_are_plain_and_unique():
    names = [s.name for s in B.shaders()]
    assert len(names) == len(set(names))
    for name in names:
        assert re.fullmatch(r'luxacris-[a-z]+(?:-[a-z0-9.]+)*\.glsl', name), name     # no digest, the namespace


def test_every_plugin_in_the_pack_has_files_and_stage_order():
    plugins = [s.plugin for s in B.shaders()]
    assert list(dict.fromkeys(plugins)) == list(B.PLUGINS)
    order = [p for p in config.PIPELINE if p in plugin_shaders.REGISTRY]
    assert list(B.PLUGINS) == [p for p in order if p in B.PLUGINS]


# ---------------------------------------------------------------- the shaders' text and headers

def test_each_shader_is_the_players_text_with_its_header_completed(pack, tmp_path):
    """The passes byte for byte as the player makes them (plugin_shaders), the generator's header lines kept in
    their order; the pack adds only a title and the source line, where the generator writes none."""
    dist, _ = pack
    for s in B.shaders():
        made = s.generate(tmp_path)
        text = (dist / B.SHADERS / s.name).read_text(encoding='utf-8')
        assert passes(text) == passes(made), s.name
        own = made[:len(made) - len(passes(made))].split('\n')
        head = text[:len(text) - len(passes(text))].split('\n')
        added = [line for line in head if line not in own]
        assert [line for line in head if line in own] == own, s.name
        assert set(added) <= {s.title, B.SOURCE_LINE}, (s.name, added)


def test_denoise_in_the_pack_needs_no_device_probe(pack, tmp_path):
    """The target's limits are unknown. All sizes and both levels get the player's smaller program."""
    from luxacris import denoise
    files = [s for s in B.shaders() if s.plugin == 'denoise']
    assert len(files) == COUNTS['denoise']
    for s in files:
        text = (pack[0] / B.SHADERS / s.name).read_text(encoding='utf-8')
        strength = s.kwargs['preset']
        assert passes(text) == passes(denoise.generate(*s.source, strength=strength, small=True)), s.name
        # The ordinary generator call used by the golden frames remains independent of the pack.
        default = plugin_shaders.shader_file('denoise', plugin_shaders.Source(*s.source), tmp_path, preset=strength)
        assert default.read_text(encoding='utf-8') == denoise.generate(*s.source, strength=strength)
        assert passes(default.read_text(encoding='utf-8')) != passes(text)


def test_doubles_files_are_the_players_for_each_api(pack, tmp_path):
    """Double's text depends on the GPU API (doubler.layout): the pack has the player's file for Vulkan and the
    one it uses on Direct3D 11 and any other API, each byte for byte in its passes."""
    from luxacris import doubler
    files = [s for s in B.shaders() if s.plugin == 'double']
    assert {s.kwargs['api'] for s in files} == {doubler.layout(api) for api in ('vulkan', 'd3d11', 'opengl', '')}
    for s in files:
        text = (pack[0] / B.SHADERS / s.name).read_text(encoding='utf-8')
        for api in ('vulkan', 'winvk', 'd3d11', 'win', ''):
            if doubler.layout(api) != s.kwargs['api']:
                continue
            made = plugin_shaders.shader_file('double', plugin_shaders.Source(*s.source), tmp_path / (api or 'none'),
                                              preset=s.kwargs['preset'], api=api)
            assert passes(text) == passes(Path(made).read_text(encoding='utf-8')), (s.name, api)
        assert s.name.endswith('-vulkan.glsl') == (s.kwargs['api'] == 'vulkan'), s.name
    by_size = collections.defaultdict(set)
    for s in files:
        by_size[s.source].add(passes((pack[0] / B.SHADERS / s.name).read_text(encoding='utf-8')))
    assert all(len(texts) == 2 for texts in by_size.values())         # the two layouts differ


def test_upscale_matches_the_player_on_each_renderer(pack):
    from luxacris import upscale
    for api in ('vulkan', 'd3d11', 'opengl', ''):
        suffix = '-' + api if api in ('vulkan', 'd3d11') else ''
        path = pack[0] / B.SHADERS / f'luxacris-upscale{suffix}.glsl'
        assert passes(path.read_text(encoding='utf-8')) == passes(upscale.generate(api=api))


def test_the_pack_has_the_players_chroma_for_each_api(pack):
    from luxacris import chroma, doubler
    for where in ('left', 'top-left', 'centre'):
        for size in (None, (1280, 720), (1920, 1080)):
            base = f'luxacris-chroma-{where}' + (f'-double-{size[0]}x{size[1]}' if size else '')
            double = chroma.Double(*size, doubler.ACTIVATE) if size else None
            programs = set()
            for api in ('vulkan', 'winvk', 'd3d11', 'opengl', 'win', 'angle', ''):
                ending = '-vulkan' if api in ('vulkan', 'winvk', 'opengl', 'win', 'angle') else ''
                file = pack[0] / B.SHADERS / f'{base}{ending}.glsl'
                text = file.read_text(encoding='utf-8')
                assert passes(text) == passes(chroma.generate(where, double, api=api)), file.name
                programs.add(passes(text))
            assert len(programs) == 2, base


def test_the_gpl_generators_write_the_same_source_line(tmp_path):
    for s in B.shaders():
        if s.plugin not in APACHE_PLUGINS:
            assert B.SOURCE_LINE in s.generate(tmp_path).split('\n'), s.name


def test_every_header_has_title_licence_copyright_and_source(pack):
    for name, text in texts(pack[0]).items():
        head = text[:text.find('//!')].split('\n')
        fields = read_header(text)
        plugin = next(s.plugin for s in B.shaders() if s.name == name)
        label = plugin_shaders.LABELS[plugin]
        assert fields['Plugin'] == label and fields['LuxAcris-Hook-Interface'] == str(HOOK_INTERFACE), name
        licence = APACHE if plugin in APACHE_PLUGINS else GPL_ONLY
        assert head[:2] == [f'// {SPDX_TAG} {licence}', f'// {COPYRIGHT}'] or \
            head[1:3] == [f'// {SPDX_TAG} {licence}', f'// {COPYRIGHT}'], name
        titles = [line for line in head if line.startswith(f'// Lux Acris {label}')]
        assert len(titles) == 1, name
        assert head.count(B.SOURCE_LINE) == 1, name
        assert sum(SPDX_TAG in line for line in text.split('\n')) == 1, name


def test_no_file_needs_what_plain_mpv_lacks(pack):
    """No matrix cores (Vulkan's cooperative matrices) and nothing beyond gpu-next's user shaders."""
    plain = {'gpu-next', 'compute', 'buffer', 'texture', 'param'}
    for name, text in texts(pack[0]).items():
        assert set(read_header(text)['Requires'].split()) <= plain, name


def test_made_for_matches_the_file_name(pack):
    for s in B.shaders():
        made = read_header((pack[0] / B.SHADERS / s.name).read_text(encoding='utf-8'))['Made-For'].split()
        w, h, bits, signal = (*s.source, None, None, None)[:4]
        if s.plugin in ('denoise', 'restore', 'double'):
            assert made[0] == f'{w}x{h}' and f'{bits}-bit' in made, s.name
            assert f'{w}x{h}-{bits}bit' in s.name
        if s.plugin in ('restore', 'double'):
            assert ('SDR' if signal == 'sdr' else 'HDR') in made and ('-sdr' if signal == 'sdr' else '-hdr') in s.name
        if s.plugin == 'deband':
            assert f'{bits}-bit' in made and len([t for t in made if 'x' in t]) == len(B.deband.BUNDLE_SIZES)
        if s.plugin == 'chroma':
            assert s.kwargs['preset'] in s.name and (f'double-{w}x{h}' in s.name) == bool(s.kwargs.get('doubled'))
        if s.plugin == 'downscale':
            assert [t.lower() for t in made] == [s.kwargs['preset']]


# ---------------------------------------------------------------- licences and the source offer

def test_the_licence_texts_are_the_repositorys(pack):
    dist, _ = pack
    for name, source in B.LICENCE_FILES.items():
        assert (dist / name).read_bytes() == (ROOT / source).read_bytes(), name


def test_every_licence_named_ships_its_text(pack):
    dist, _ = pack
    named = {line.split(SPDX_TAG, 1)[1].strip() for p in dist.rglob('*') if p.suffix in ('.glsl', '.conf')
             for line in p.read_text(encoding='utf-8').split('\n')[:3] if SPDX_TAG in line}
    assert named == {APACHE, GPL_ONLY, 'CC-BY-4.0'}
    for licence in named:
        assert (dist / 'LICENSES' / f'{licence}.txt').is_file(), licence
    assert 'Apache License' in (dist / 'NOTICE').read_text(encoding='utf-8')


def test_the_readme_names_its_licence_and_each_shaders_licence():
    text = B.README.read_text(encoding='utf-8')
    section = text.split('## Licences', 1)[1]
    assert 'Creative Commons Attribution 4.0' in section and 'LICENSES/CC-BY-4.0.txt' in section
    for plugin in B.PLUGINS:
        assert plugin_shaders.LABELS[plugin] in section, plugin
    for name in ('LICENSES/GPL-3.0-only.txt', 'LICENSES/Apache-2.0.txt', 'NOTICE', 'LuxAcris-SOURCE-OFFER.txt'):
        assert f'`{name}`' in section, name


def test_the_source_offer_is_filled_in(pack):
    text = (pack[0] / 'LuxAcris-SOURCE-OFFER.txt').read_text(encoding='utf-8')
    assert '$' not in text and text.count(VERSION) >= 3
    address = re.search(r'<(\S+@\S+)>', (ROOT / 'NOTICE').read_text(encoding='utf-8'))[1]     # NOTICE's
    assert address in text and 'scripts/build_shader_pack.py' in text
    for plugin in B.PLUGINS:
        assert plugin_shaders.LABELS[plugin] in text, plugin


# ---------------------------------------------------------------- the README

def table(heading):
    """The rows of the first table under `heading` in the pack's README: [cells]."""
    text = B.README.read_text(encoding='utf-8').split(f'\n## {heading}\n', 1)[1].split('\n## ', 1)[0]
    rows = [line for line in text.split('\n') if line.startswith('|')]
    return [[c.strip() for c in row.strip('|').split('|')] for row in rows[2:]]


def test_the_readme_lists_every_plugin_in_stage_order():
    rows = table('What is in the pack')
    order = [p for p in config.PIPELINE if p in plugin_shaders.REGISTRY]
    assert [r[0] for r in rows] == [plugin_shaders.LABELS[p] for p in order]
    for plugin, row in zip(order, rows):
        assert row[1] == ('yes' if plugin in B.PLUGINS else 'player only'), plugin
        assert bool(row[2]) == (plugin in B.PLUGINS), plugin


def test_the_readme_names_each_plugins_levels_as_the_code_has_them():
    from luxacris import denoise, rca, sharpen
    rows = {r[0]: r[2] for r in table('What is in the pack')}
    levels = {'Denoise': B.DENOISE_LEVELS, 'Restore': rca.PRESETS, 'Deband': B.deband.PRESETS,
              'Sharpen': sharpen.STRENGTHS}
    for label, names in levels.items():
        named = re.findall(r'`([a-z-]+)`', rows[label])
        assert sorted(named) == sorted(names), label
    # and the pack has a file for each
    for plugin, names in (('denoise', B.DENOISE_LEVELS), ('restore', rca.PRESETS), ('deband', B.deband.PRESETS),
                          ('sharpen', sharpen.STRENGTHS)):
        made = {s.kwargs['preset'].removesuffix('-hdr') for s in B.shaders() if s.plugin == plugin}
        assert made == set(names), plugin


def test_the_readme_heading_is_the_title_names_md_gives():
    title = re.search(r'\| Shader pack for other mpv players \|[^\n]*title \*\*([^*]+)\*\*',
                      (ROOT / 'docs' / 'dev' / 'names.md').read_text(encoding='utf-8'))[1]
    assert B.README.read_text(encoding='utf-8').split('\n', 1)[0] == f'# {title}'


def test_the_readme_player_only_rows_are_the_builders():
    rows = {r[0]: r[1] for r in table('Player only')}
    assert rows == {**{plugin_shaders.LABELS[p]: why for p, why in B.PLAYER_ONLY.items()}, **B.PLAYER_ONLY_FORMS}


def test_what_runs_only_in_the_player_is_what_the_code_says(pack):
    from luxacris import denoise, doubler, motion
    # every plugin is in the pack or player only
    assert set(B.PLUGINS) | set(B.PLAYER_ONLY) == set(plugin_shaders.REGISTRY)
    assert not set(B.PLUGINS) & set(B.PLAYER_ONLY)
    # Motion: the player sets its inputs on every refresh (motion.shader_opts); no file of the pack has such an input
    opts = set(motion.shader_opts('smooth', 120.0, 24.0))
    motion_params = {p.split()[0] for p in read_header(motion.generate(1920, 1080))['Param']}
    assert opts <= motion_params
    for name, text in texts(pack[0]).items():
        assert not {p.split()[0] for p in read_header(text)['Param']} & opts, name
    # Double: the models in the pack, the others named as player only (Double Max: matrix cores only)
    named = {m for m, label in doubler.NAMES.items() if label in B.PLAYER_ONLY_FORMS}
    assert set(B.DOUBLE_MODELS) | named == set(doubler.MODELS) and not set(B.DOUBLE_MODELS) & named
    assert doubler.MATRIX_ONLY <= named
    assert f'Denoise {denoise.AFTER_LAYER}' in B.PLAYER_ONLY_FORMS
    # Denoise: Temporal reads the next frame (NEXT_LUMA), which mpv as published does not give
    assert set(B.DENOISE_LEVELS) == {s for s in denoise.STRENGTHS if not s.endswith('-temporal')}
    assert 'Denoise Temporal' in B.PLAYER_ONLY_FORMS
    for name, text in texts(pack[0]).items():
        assert not set(read_header(text)['Reads'].split()) & set(NEXT_PLANES), name


def test_the_readme_links_only_to_the_web():
    """The page ships as the pack's README.md, where the repository's relative links would not resolve."""
    links = re.findall(r'\]\(([^)]+)\)', B.README.read_text(encoding='utf-8'))
    assert links and all(link.startswith('https://') for link in links), links


def test_the_readme_names_the_formats_of_the_sample():
    text = B.README.read_text(encoding='utf-8')
    for f in B.SIZED:
        assert f.size in text, f.size
    # Deband's sizes, every one (test_pmp_deband checks the row holds exactly these)
    assert all(f'{w}x{h}' in text for w, h in B.deband.BUNDLE_SIZES)


# ---------------------------------------------------------------- the sample mpv.conf

def conf_profiles(text):
    """{name: [lines]} of the conf's sections ('default' for the top)."""
    out, name = {}, 'default'
    for line in text.split('\n'):
        m = re.fullmatch(r'\[([^\]]+)\]', line)
        if m:
            name = m[1]
            out.setdefault(name, [])
        elif line and not line.startswith('#'):
            out.setdefault(name, []).append(line)
    return out


@functools.lru_cache(maxsize=None)
def _python(condition):
    """A profile-cond as Python: the few Lua forms the conf uses."""
    expr = re.sub(r'p\["video-params/([\w-]+)"\]:match\("([^"]*)"\)', r'_m(P.get("\1"), "\2")', condition)
    expr = re.sub(r'p\["video-params/([\w-]+)"\]', r'P.get("\1")', expr)
    expr = re.sub(r'p\["([\w-]+)"\]', r'P.get("\1")', expr).replace('~=', '!=')
    assert not re.search(r'\bnil\b|\.\.|#', expr), expr
    return compile(expr, 'profile-cond', 'eval')


def lua(condition, params):
    """Evaluate a profile-cond on `params` (video-params' fields, and current-gpu-context)."""
    return bool(eval(_python(condition), {'P': params, '_m': _match}))


def _match(value, pattern):
    return value is not None and re.search(pattern, value) is not None


def video(w, h, fmt, gamma='bt.1886', location='mpeg2/4/h264', context='d3d11'):
    return {'w': w, 'h': h, 'pixelformat': fmt, 'hw-pixelformat': None, 'gamma': gamma, 'chroma-location': location,
            'current-gpu-context': context}


def test_the_conf_names_only_files_of_the_pack(pack):
    dist, _ = pack
    text = (dist / B.CONF).read_text(encoding='utf-8')
    named = re.findall(r'~~/shaders/([\w.-]+\.glsl)', text)
    files = {s.name for s in B.shaders()}
    assert named and set(named) <= files
    # every plugin of the pack is in it (Denoise, Sharpen and Dither as lines to turn on)
    assert {s.plugin for s in B.shaders() if s.name in named} == set(B.PLUGINS)
    assert text.startswith(f'# {SPDX_TAG} CC-BY-4.0\n# {COPYRIGHT}\n') and VERSION in text


def test_the_conf_starts_at_the_top_and_switches_on_gpu_next(pack):
    text = (pack[0] / B.CONF).read_text(encoding='utf-8')
    assert re.findall(r'^\[[^\]]+\]$', text, re.M)[0] == '[default]'      # added at the end of an mpv.conf, too
    assert conf_profiles(text)['default'] == ['vo=gpu-next']


def test_the_conf_holds_the_builders_profiles(pack):
    written = conf_profiles((pack[0] / B.CONF).read_text(encoding='utf-8'))
    built = {name: ([f'profile-cond={cond}'] if cond else []) + [x for x in lines if not x.startswith('#')]
             for name, cond, lines in B.profiles()}
    assert written == {'default': ['vo=gpu-next'], **built}


def test_each_auto_profile_runs_its_formats_shaders_in_stage_order_and_restores():
    """Expanded as mpv applies it (nested profiles in their place), an auto profile appends the format's
    plane shaders, Chroma, the scaling shaders and the output shaders in the player's stage order (Chroma
    before Double, as the player runs them). Its own first line restores what it set."""
    shader = {s.name: s for s in B.shaders()}
    table = {name: lines for name, _, lines in B.profiles()}
    conds = {name: cond for name, cond, _ in B.profiles()}
    for f in B.FORMATS:
        assert not any(x.startswith('deband') for x in table[f.name]) and conds[f.name] is None and conds[f'{f.name}-scaling'] is None
        apis = ('', 'vulkan', 'd3d11', 'opengl')
        for siting, api, group in itertools.product(B.SITINGS, apis, B.transfer_groups(f)):
            name = B.auto_profile(f, siting, api, group)
            assert conds[name] and table[name][0] == 'profile-restore=copy'
            lines = B.expanded(name)
            assert not any(x.startswith('profile=') for x in lines)
            files = [re.sub(r'.*~~/shaders/', '', x) for x in lines if 'glsl-shaders-append=' in x]
            plugins = [shader[n].plugin for n in files]
            assert plugins == sorted(plugins, key=B.PLUGINS.index), name
            on = [n for n, x in zip(files, (x for x in lines if 'glsl-shaders-append=' in x)) if not x.startswith('#')]
            selected = [n for n in on if shader[n].plugin == 'chroma']
            assert selected == [B.chroma_shader(f, siting, api)]
            assert shader[selected[0]].kwargs['api'] == ('vulkan' if api in ('vulkan', 'opengl') else '')
            assert shader[selected[0]].kwargs['preset'] == siting
            assert shader[selected[0]].source == ((f.width, f.height) if f.doubles else (0, 0))
            assert ('double' in [shader[n].plugin for n in on]) == bool(f.doubles), name
            up = [n for n in on if shader[n].plugin == 'upscale']
            suffix = '-' + api if api in ('vulkan', 'd3d11') else ''
            assert up == [f'luxacris-upscale{suffix}.glsl'], name
            double_api = 'vulkan' if api == 'vulkan' else ''
            assert all(shader[n].kwargs['api'] == double_api for n in on if shader[n].plugin == 'double'), name
            assert {shader[n].plugin for n in files} - {shader[n].plugin for n in on} == (
                {'denoise', 'sharpen', 'dither'} if f.width else {'sharpen', 'dither'}), name
            assert ('downscale' in plugins) == (group == ''), name


def test_the_profiles_exclude_each_other_and_cover_the_formats(pack):
    """Exactly one auto profile for every 4:2:0 8- and 10-bit video with a known chroma siting, the one made
    for its renderer. None for anything else (4:2:2, 12-bit, HDR at 8 bits, an unknown siting)."""
    from luxacris.chroma import LOCATIONS
    profiles = conf_profiles((pack[0] / B.CONF).read_text(encoding='utf-8'))
    autos = {n: lines[0].removeprefix('profile-cond=') for n, lines in profiles.items()
             if lines and lines[0].startswith('profile-cond=')}
    profiles_per_siting = sum(4 * len(B.transfer_groups(f)) for f in B.FORMATS)
    assert len(autos) == profiles_per_siting * len(B.SITINGS)
    sizes = [(1280, 720), (1300, 750), (1344, 784), (1920, 1080), (1920, 1088), (1920, 800), (3840, 2160),
             (3840, 2224), (3903, 2223), (640, 360), (2560, 1440)]
    formats = {'yuv420p': 8, 'yuvj420p': 8, 'nv12': 8, 'yuv420p10': 10, 'p010': 10, 'yuv422p': None,
               'yuv420p12': None, 'yuv444p10': None}
    for (w, h), (fmt, bits), gamma, location, context in itertools.product(
            sizes, formats.items(), ('bt.1886', 'gamma2.4', 'srgb', 'v-log', 'pq', 'hlg'), (*LOCATIONS, 'bottom', None),
            ('winvk', 'x11vk', 'd3d11', 'win', None)):
        params = video(w, h, fmt, gamma, location, context)
        hits = [n for n, cond in autos.items() if lua(cond, params)]
        signal = gamma if gamma in ('pq', 'hlg') else 'sdr'
        siting = LOCATIONS.get(location or 'unknown')
        known = [f for f in B.FORMATS if (f.bits, f.signal) == (bits, signal)]
        if not known or siting is None:
            assert hits == [], params
            continue
        sized = [f for f in known if f.width and f.width <= w < f.width + 64 and f.height <= h < f.height + 64]
        want = sized[0] if sized else next(f for f in known if not f.width)
        api = {'winvk': 'vulkan', 'x11vk': 'vulkan', 'win': 'opengl', 'd3d11': 'd3d11', None: ''}[context]
        group = B.OTHER_TRANSFERS if signal == 'sdr' and gamma not in B.SDR_DOWNSCALE else ''
        assert hits == [B.auto_profile(want, siting, api, group)], params


def test_every_transfer_mpv_names_gets_downscale_for_its_own_curve_or_none(pack):
    """For each transfer mpv names (downscale.TRANSFERS), the profile a video with it gets runs Downscale's
    file for that curve, or no Downscale: never the file of another curve. The SDR file is BT.1886's."""
    from luxacris import downscale
    profiles = conf_profiles((pack[0] / B.CONF).read_text(encoding='utf-8'))
    autos = {n: lines[0].removeprefix('profile-cond=') for n, lines in profiles.items()
             if lines and lines[0].startswith('profile-cond=')}
    shader = {s.name: s for s in B.shaders()}
    ran = {}
    for gamma in sorted(downscale.TRANSFERS):
        for (w, h), fmt in itertools.product(((1920, 1080), (3840, 2160), (1920, 800)), ('yuv420p', 'yuv420p10')):
            hits = [n for n, cond in autos.items() if lua(cond, video(w, h, fmt, gamma))]
            assert len(hits) <= 1, (gamma, hits)
            for name in hits:
                files = [re.sub(r'.*~~/shaders/', '', x) for x in B.expanded(name) if x.startswith('glsl-shaders-append=')]
                made = [shader[n].kwargs['preset'] for n in files if shader[n].plugin == 'downscale']
                assert all(downscale.TRANSFERS[m] == downscale.TRANSFERS[gamma] for m in made), (gamma, name, made)
                ran.setdefault(gamma, set()).update(made)
    assert ran['bt.1886'] == ran['gamma2.4'] == {'bt.1886'} and ran['pq'] == {'pq'} and ran['hlg'] == {'hlg'}
    assert all(not ran.get(g) for g in downscale.TRANSFERS if g not in ('bt.1886', 'gamma2.4', 'pq', 'hlg'))
    assert ran.get('v-log') == set() and ran.get('srgb') == set()        # they play, without Downscale


def test_a_video_without_its_properties_matches_no_profile(pack):
    profiles = conf_profiles((pack[0] / B.CONF).read_text(encoding='utf-8'))
    for lines in profiles.values():
        if lines and lines[0].startswith('profile-cond='):
            assert not lua(lines[0].removeprefix('profile-cond='), {})


def test_hardware_decoded_video_matches_by_its_hardware_format(pack):
    profiles = conf_profiles((pack[0] / B.CONF).read_text(encoding='utf-8'))
    cond = profiles['luxacris-3840x2160-10bit-pq-top-left-d3d11'][0].removeprefix('profile-cond=')
    assert lua(cond, {**video(3840, 2160, 'd3d11', 'pq', 'uhd'), 'hw-pixelformat': 'p010'})
    assert not lua(cond, {**video(3840, 2160, 'd3d11', 'pq', 'uhd'), 'hw-pixelformat': 'nv12'})
