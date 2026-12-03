# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""The hook interface of the generated shaders (docs/plugins/hook-interface.md, luxacris/shader_write.py).

Every generator's output carries the interface header, well formed and complete, and the header
says what the passes really do: this file reads the //!HOOK, //!BIND, //!SAVE, //!WIDTH and //!HEIGHT
lines itself (not through shader_write) and rebuilds the expected header from them and from what the
generator was asked for, so the header cannot drift from the passes or say anything else. Each
plugin's header is also checked against its row of the interface page, so the page cannot drift
either."""
import re
from pathlib import Path

import pytest

from luxacris import chroma, denoise, dither, doubler, motion, downscale, plugin_shaders, rca, sharpen, upscale
from luxacris import shader_write as SW
from luxacris.pmp_deband import shader as pmp
from luxacris.shader_write import SPDX_TAG

ROOT = Path(__file__).resolve().parents[1]
DOC = ROOT / 'docs' / 'plugins' / 'hook-interface.md'
GPL = 'GPL-3.0-only'          # the six GPL-3.0-only plugins
LICENCES = {'Restore': 'Apache-2.0', 'Double': 'Apache-2.0', 'Sharpen': 'Apache-2.0', 'Dither': 'Apache-2.0'}  # the others: GPL
FIELDS = ('LuxAcris-Hook-Interface', 'Plugin', 'Plugin-Version', 'Made-For', 'Option', 'Hooks', 'Reads', 'Writes',
          'Requires', 'Param')
ORDER = SW.STAGES


def fmt(w, h, pixelformat='yuv420p', gamma='bt.1886'):
    return {'w': w, 'h': h, 'pixelformat': pixelformat, 'gamma': gamma}


def case(plugin, make, made='any', options=(), version=None):
    return plugin, make, made, tuple(options), version


DBL = chroma.Double(1920, 1080, 1.6)
MODELS = [m for m in doubler.MODELS if doubler.shipped(m)]
CASES = {
    'restore': case('Restore', lambda: rca.generate(1920, 1080, 8), '1920x1080 8-bit 4:2:0 SDR',
                    [('preset', 'detail', rca.PRESETS)]),
    'restore-hdr': case('Restore', lambda: rca.generate(3840, 2160, 10, preset='compressed', hdr=True),
                        '3840x2160 10-bit 4:2:0 HDR', [('preset', 'compressed', rca.PRESETS)]),
    'restore-422': case('Restore', lambda: rca.generate(1280, 720, 8, sub=(2, 1)), '1280x720 8-bit 4:2:2 SDR',
                        [('preset', 'detail', rca.PRESETS)]),
    'restore-mma': case('Restore', lambda: rca.generate(1920, 1080, 8, mma=True), '1920x1080 8-bit 4:2:0 SDR',
                        [('preset', 'detail', rca.PRESETS)]),
    **{f'double-{m}': case('Double', lambda m=m: doubler.generate(doubler.video_format(fmt(1920, 1080)), m,
                                                                  sigma=2.0 if m == 'streamed' else None),
                           '1920x1080 8-bit SDR', [('model', m, doubler.MODELS)]) for m in MODELS},
    'double-mma': case('Double', lambda: doubler.generate(doubler.video_format(fmt(3840, 2160, 'yuv420p10', 'pq')),
                                                          'clean', mma=True),
                       '3840x2160 10-bit HDR', [('model', 'clean', doubler.MODELS)]),
    'double-vulkan': case('Double', lambda: doubler.generate(doubler.video_format(fmt(1920, 1080)), 'clean', api='vulkan'),
                          '1920x1080 8-bit SDR', [('model', 'clean', doubler.MODELS)]),
    'deband': case('Deband', lambda: pmp.generate(1920, 1080, 8), '1920x1080 8-bit 4:2:0',
                   [('preset', 'quality', pmp.PRESETS)], pmp.VERSION),
    'deband-422': case('Deband', lambda: pmp.generate(641, 359, 10, sub=(2, 1), preset='compressed', exact=True),
                       '641x359 10-bit 4:2:2', [('preset', 'compressed', pmp.PRESETS)], pmp.VERSION),
    'deband-bundle': case('Deband', lambda: pmp.bundle(((1920, 1080), (1280, 720)), bits=10),
                          '1920x1080 1280x720 10-bit 4:2:0', [('preset', 'quality', pmp.PRESETS)], pmp.VERSION),
    **{f'denoise-{s}': case('Denoise', lambda s=s: denoise.generate(1920, 1080, 8, strength=s), '1920x1080 8-bit 4:2:0',
                            [('strength', s, denoise.STRENGTHS)], denoise.VERSION) for s in denoise.STRENGTHS},
    'denoise-422': case('Denoise', lambda: denoise.generate(1279, 719, 10, (2, 1)), '1279x719 10-bit 4:2:2',
                        [('strength', 'medium', denoise.STRENGTHS)], denoise.VERSION),
    **{f'denoise-fel-{s}': case('Denoise', lambda s=s: denoise.generate(3840, 2160, 10, strength=s, after='top-left'),
                                '3840x2160 10-bit 4:2:0', [('strength', s, denoise.STRENGTHS)], denoise.VERSION)
       for s in ('medium', 'strong')},         # Temporal is never made after the layer (denoise.AFTER_LAYER)
    **{f'downscale-{t}': case('Downscale', lambda t=t: downscale.generate(t), t.upper() if t in ('pq', 'hlg') else t,
                              version=downscale.VERSION) for t in downscale.TRANSFERS},
    'upscale': case('Upscale', upscale.generate, version=upscale.VERSION),
    **{f'sharpen-{s}-{t}': case('Sharpen', lambda s=s, t=t: sharpen.generate(trc=t, name=s, **sharpen.preset(s)),
                                t.upper(), [('strength', s, sharpen.STRENGTHS), ('hdr-amount', 'off', ('off', 'on'))])
       for s in sharpen.STRENGTHS for t in ('sdr', 'pq', 'hlg')},
    'sharpen-hdr': case('Sharpen', lambda: sharpen.generate(trc='pq', name='high hdr', **sharpen.preset('high', True)),
                        'PQ', [('strength', 'high', sharpen.STRENGTHS), ('hdr-amount', 'on', ('off', 'on'))]),
    'sharpen-converted': case('Sharpen', lambda: sharpen.generate(trc='sdr', name='medium', stage='CONVERTED',
                                                                  **sharpen.preset('medium')),
                              'SDR', [('strength', 'medium', sharpen.STRENGTHS), ('hdr-amount', 'off', ('off', 'on'))]),
    'dither-8': case('Dither', lambda: dither.generate(8), '8-bit'),
    'dither-10': case('Dither', lambda: dither.generate(10), '10-bit'),
    'motion': case('Motion', lambda: motion.generate(1920, 1080, 'sdr'), '1920x1080 SDR', version=motion.VERSION),
    'motion-stepped': case('Motion', lambda: motion.generate(1920, 1080, 'sdr', stepped=True), '1920x1080 SDR',
                           version=motion.VERSION),
    'motion-pq': case('Motion', lambda: motion.generate(3840, 2160, 'pq'), '3840x2160 PQ', version=motion.VERSION),
    **{f'motion-faster-{n}': case('Motion', lambda n=n: motion.generate(1920, 1080, 'sdr', faster=n), '1920x1080 SDR',
                                  version=motion.VERSION) for n in (1, 2)},
    **{f'chroma-{w}-{d}': case('Chroma', lambda w=w, d=d: chroma.generate(w, DBL if d else None),
                               '1920x1080 4:2:0' if d else '4:2:0',
                               [('siting', w, chroma.SITINGS), ('double', 'on' if d else 'off', ('off', 'on'))],
                               chroma.VERSION)
       for w in chroma.SITINGS for d in (False, True)},
}
TEXTS = {}


def text_of(name):
    if name not in TEXTS:
        TEXTS[name] = CASES[name][1]()
    return TEXTS[name]


# --- This file's own reading of the passes ----------------------------------------------------------------

def blocks(text):
    """Each run of //! lines: [(directive, rest), ...]."""
    out, block = [], None
    for line in text.split('\n'):
        if line.startswith('//!'):
            if block is None:
                block = []
                out.append(block)
            word, _, rest = line[3:].partition(' ')
            block.append((word, rest.strip()))
        else:
            block = None
    return out


def size_class(width, height):
    sizes = [s for s in (width, height) if s]
    if any('OUTPUT.' in s for s in sizes):
        return 'output'
    factors = set()
    for s in sizes:
        m = re.fullmatch(r'HOOKED\.[wh](?: (\d+) \*)?', s)
        factors.add(m[1] or '1' if m else None)
    if not sizes:
        return '1x'
    if None in factors or len(factors) != 1 or (len(sizes) == 1 and factors != {'1'}):
        return 'sized'
    return f'{factors.pop()}x'


def expected_fields(text):
    """Hooks, Reads, Writes, Requires and Param as the passes say them."""
    bs = blocks(text)
    own = {rest for b in bs for word, rest in b if word in ('SAVE', 'TEXTURE', 'BUFFER')}
    own |= {f'{name}_PREV' for name in own}      # a texture of its own as the previous frame left it (patch 0012)
    hooks, reads, writes, params = [], set(), {}, []
    for b in bs:
        d = dict(b)
        if 'PARAM' in d:
            kind = d.get('TYPE', 'float').split()
            low, high = d.get('MINIMUM'), d.get('MAXIMUM')
            params.append(f'{d["PARAM"]} {kind[-1]}' + (f' {low or ""}..{high or ""}' if low or high else '')
                          + (' dynamic' if 'DYNAMIC' in kind else ''))
        targets = [rest for word, rest in b if word == 'HOOK']
        if not targets:
            continue
        hooks += [t for t in targets if t not in hooks]
        reads |= {rest for word, rest in b if word == 'BIND' and rest not in own}
        save = d.get('SAVE')
        if save is not None and save in own:
            continue                    # writes a texture of its own
        for target in [save] if save else targets:
            scales = writes.setdefault(target, [])
            scale = size_class(d.get('WIDTH'), d.get('HEIGHT'))
            if scale not in scales:
                scales.append(scale)
    words = {word for b in bs for word, _ in b}
    requires = ['gpu-next'] + [t for t, w in (('compute', 'COMPUTE'), ('buffer', 'BUFFER'), ('texture', 'TEXTURE'),
                                              ('param', 'PARAM')) if w in words]
    extensions = []
    for m in re.finditer(r'^\s*#extension\s+(\w+)\s*:\s*require', text, re.M):
        if m[1] not in extensions:
            extensions.append(m[1])
    if 'GL_KHR_cooperative_matrix' in extensions:
        requires.append('vulkan')
    # a hook point outside libplacebo's list fails here; the next frame's plane (NEXT_LUMA) after this frame's
    key = lambda name: (ORDER.index(name) if name in ORDER  # noqa: E731
                        else len(ORDER) + SW.NEXT_PLANES.index(name))
    return {'Hooks': ' '.join(sorted(hooks, key=key)), 'Reads': ' '.join(sorted(reads, key=key)),
            'Writes': ' '.join(t if s == ['1x'] else f'{t}:{"|".join(s)}' for t, s in sorted(writes.items(),
                                                                                              key=lambda i: key(i[0]))),
            'Requires': ' '.join(requires + extensions), 'Param': params}


def head(text):
    return text[:text.index('//!')].split('\n')


# --- The header of every generator's output ----------------------------------------------------------------

@pytest.mark.parametrize('name', sorted(CASES))
def test_the_header_is_complete_and_says_what_the_passes_do(name):
    plugin, _, made, options, version = CASES[name]
    text = text_of(name)
    fields = SW.read_header(text)
    found = expected_fields(text)
    want = {'LuxAcris-Hook-Interface': str(SW.HOOK_INTERFACE), 'Plugin': plugin, 'Made-For': made,
            'Option': [f'{n}={v} ({"|".join(vs)})' for n, v, vs in options],
            'SPDX-License-Identifier': LICENCES.get(plugin, GPL), **found}
    if version is not None:
        want['Plugin-Version'] = str(version)
    assert fields == want
    # the field lines come after the title and licence lines, in the documented order, nothing else between
    lines = [ln for ln in head(text) if ln]
    keys = [SW.FIELD.match(ln)[1] for ln in lines if SW.FIELD.match(ln) and not ln.startswith('// SPDX')]
    assert keys == [k for k in FIELDS for _ in range(len(want[k]) if isinstance(want.get(k), list) else k in want)]
    start = lines.index('// LuxAcris-Hook-Interface: 1')
    provenance = lines[:start]
    spdx, copyright = f'// {SPDX_TAG} {want["SPDX-License-Identifier"]}', '// Copyright 2026 The Lux Acris authors'
    if plugin in ('Restore', 'Double'):         # the order the interface page gives
        assert provenance[:2] == [spdx, copyright] and len(provenance) == 3
        assert provenance[2].startswith(f'// Lux Acris {plugin} ' if plugin == 'Restore' else '// Lux Acris Double ')
    elif plugin in ('Sharpen', 'Dither'):
        assert provenance == [spdx, copyright]
    else:
        assert provenance == [f'// Lux Acris {plugin}', spdx, copyright,
                              '// Source code: Lux Acris, see its LuxAcris-SOURCE-OFFER.txt']
    assert all(SW.FIELD.match(ln) for ln in lines[start:])
    # libplacebo reads from the first //! on: the header holds none, and the passes start right after it
    assert '//!' not in '\n'.join(head(text)) and SW.passes(text).startswith('//!')


@pytest.mark.parametrize('name', sorted(CASES))
def test_the_header_matches_the_plugins_row_of_the_interface_page(name):
    plugin = CASES[name][0]
    row = doc_rows()[plugin]
    fields = SW.read_header(text_of(name))
    assert fields['SPDX-License-Identifier'] == row['Licence'][0]
    for column in ('Hooks', 'Reads', 'Writes'):
        assert set(fields[column].split()) <= set(row[column]), (column, fields[column], row[column])
    assert {p.split()[0] for p in fields['Param']} <= set(row['Params'])
    options = {o.split('=')[0]: o.split('(')[1].rstrip(')').split('|') for o in fields['Option']}
    assert options == row['Options']


def doc_rows():
    """The interface page's per-plugin table: {plugin: {column: [code tokens]}}, Options as {name: values}."""
    lines = DOC.read_text(encoding='utf-8').split('\n')
    start = lines.index('| Plugin | Licence | Hooks | Reads | Writes | Options | Params | Page |')
    columns = [c.strip() for c in lines[start].strip('|').split('|')]
    rows = {}
    for line in lines[start + 2:]:
        if not line.startswith('|'):
            break
        cells = [c.strip().replace('\\|', '|') for c in re.split(r'(?<!\\)\|', line.strip().strip('|'))]
        row = dict(zip(columns, cells))
        out = {c: re.findall(r'`([^`]+)`', row[c]) for c in columns}
        out['Options'] = {}
        for part in row['Options'].split(';'):
            names = re.findall(r'`([^`]+)`', part)
            if names:
                out['Options'][names[0]] = names[1:]
        rows[row['Plugin']] = out
    return rows


def test_the_interface_page_has_a_row_per_plugin_in_stage_order():
    from luxacris import config
    rows = doc_rows()
    assert set(rows) == {c[0] for c in CASES.values()}
    assert {plugin_shaders.LABELS[p] for p in plugin_shaders.PLUGINS} <= set(rows)
    stages = {'Denoise': 'denoise', 'Restore': 'restore', 'Deband': 'deband', 'Double': 'double',
              'Upscale': 'upscale', 'Downscale': 'downscale', 'Motion': 'motion', 'Sharpen': 'sharpen',
              'Dither': 'dither'}
    listed = [p for p in rows if p in stages]
    assert listed == sorted(listed, key=lambda p: config.PIPELINE.index(stages[p]))
    text = DOC.read_text(encoding='utf-8')
    assert f'Interface version: **{SW.HOOK_INTERFACE}**' in text
    assert f'| {SW.HOOK_INTERFACE} | ' in text          # the history names the current version


def test_every_registered_plugin_has_a_case():
    assert {plugin_shaders.LABELS[p] for p in plugin_shaders.PLUGINS} <= {c[0] for c in CASES.values()}


# --- Files written for others -------------------------------------------------------------------------------

def test_the_files_the_command_lines_write_carry_the_header(tmp_path):
    from luxacris.pmp_deband.__main__ import main as deband_cli
    from luxacris.rca.__main__ import main as restore_cli
    deband_cli(['--release', str(tmp_path / 'rel')])
    released = sorted((tmp_path / 'rel').glob('*.glsl'))
    assert released
    for path in released:
        fields = SW.read_header(path.read_text(encoding='utf-8'))
        assert fields['Plugin'] == 'Deband' and fields['LuxAcris-Hook-Interface'] == '1'
        assert len(fields['Made-For'].split()) == len(pmp.BUNDLE_SIZES) + 2        # the sizes, the depth, 4:2:0
    out = tmp_path / 'restore.glsl'
    restore_cli(['1280', '720', '-o', str(out)])
    fields = SW.read_header(out.read_text(encoding='utf-8'))
    assert fields['Plugin'] == 'Restore' and fields['Made-For'] == '1280x720 8-bit 4:2:0 SDR'


def test_the_players_shader_files_carry_the_header(tmp_path):
    src = plugin_shaders.Source(1920, 1080, 8)
    for plugin in plugin_shaders.PLUGINS:
        if plugin_shaders.available(plugin):
            path = plugin_shaders.shader_file(plugin, src, tmp_path)
            assert SW.read_header(path.read_text(encoding='utf-8'))['Plugin'] == plugin_shaders.LABELS[plugin], path


# --- The helpers -------------------------------------------------------------------------------------------

def test_read_header_stops_at_the_passes_and_refuses_a_field_twice():
    text = '// Plugin: A\n// Option: a=1 (1|2)\n// Option: b=x (x)\n//!HOOK MAIN\n// Plugin: B\n'
    assert SW.read_header(text) == {'Plugin': 'A', 'Option': ['a=1 (1|2)', 'b=x (x)'], 'Param': []}
    with pytest.raises(ValueError):
        SW.read_header('// Plugin: A\n// Plugin: B\n//!HOOK MAIN\n')
    # a field a later version may add is read once, and like every field but Option and Param it may not repeat
    assert SW.read_header('// Later-Field: x\n//!HOOK MAIN\n')['Later-Field'] == 'x'
    with pytest.raises(ValueError):
        SW.read_header('// Later-Field: x\n// Later-Field: y\n//!HOOK MAIN\n')


def test_with_header_goes_after_the_leading_comments_only():
    body = '//!HOOK LUMA\n//!BIND HOOKED\n//!WIDTH HOOKED.w 2 *\n//!HEIGHT HOOKED.h 2 *\nvec4 hook() { return vec4(0); }\n'
    text = SW.with_header(f'// Title\n// {SPDX_TAG} Apache-2.0\n\n' + body, 'Double')
    lines = text.split('\n')
    assert lines[:3] == ['// Title', f'// {SPDX_TAG} Apache-2.0', '// LuxAcris-Hook-Interface: 1']
    assert SW.read_header(text)['Writes'] == 'LUMA:2x' and SW.passes(text) == body
    with pytest.raises(ValueError):
        SW.interface_header(body, 'Sharpen', options=[('strength', 'extreme', ('low', 'high'))])


def test_only_a_strength_name_gives_sharpen_its_options():
    options = lambda name: SW.read_header(sharpen.generate(name=name))['Option']      # noqa: E731
    assert options(None) == options('medium @ LUMA') == options('high hdr x') == options('hdr') == []
    assert options('high') == ['strength=high (low|medium|high)', 'hdr-amount=off (off|on)']
    assert options('high hdr') == ['strength=high (low|medium|high)', 'hdr-amount=on (off|on)']
