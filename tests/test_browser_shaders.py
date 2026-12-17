# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""The browser extension's plugin scripts (edge-extension/processing/<plugin>.js): generated from
the player's own generators, checked in up to date, with each plugin's licence and nothing else in
comments (docs/dev/browser-processing.md)."""
import ast
import hashlib
import io
import json
import math
from pathlib import Path
import re
import tokenize

import shutil
import types

import pytest

from luxacris import browser_shaders, plugin_shaders, web_denoise, web_glsl
from luxacris.shader_write import SPDX_TAG

ROOT = Path(__file__).resolve().parents[1]
GPL = f'// {SPDX_TAG} GPL-3.0-only'
APACHE = f'// {SPDX_TAG} Apache-2.0'


def test_the_checked_in_scripts_are_what_the_generators_make():
    assert browser_shaders.stale() == [], 'run: python -m luxacris.browser_shaders'
    assert browser_shaders.written_build() == browser_shaders.build(), 'run: python -m luxacris.browser_shaders'
    assert browser_shaders.untranslated() == {}


def test_the_processing_code_has_one_identity_that_changes_with_any_of_its_files(tmp_path, monkeypatch, capsys):
    """content.js holds the identity of the processing code the page loads (shared.js's processing content
    scripts and stages), which keys every stored timing and failure (processing/logic.js gateKey): any change
    to one of those files changes it, a file the page does not load for processing does not; `--check` reports
    content.js until it is written again, and writing it keeps the file's line endings."""
    files = browser_shaders.processing_files()
    assert {'processing/logic.js', 'processing/chain.js', 'processing/content.js', 'processing/upscale.js',
            'processing/downscale.js'} <= set(files)
    texts = {n: (browser_shaders.EXTENSION / n).read_text(encoding='utf-8') for n in files}
    value = browser_shaders.build()
    assert value == browser_shaders.build(texts) and re.fullmatch(r'[0-9a-f]{16}', value)
    for name in files:
        assert browser_shaders.build({**texts, name: texts[name] + ' '}) != value, name
    content = texts['processing/content.js']
    assert browser_shaders.build({**texts, 'processing/content.js': content.replace(value, '0' * 16)}) == value
    assert 'popup.js' not in ' '.join(files)
    # A copy of the extension's processing files, one of them changed.
    copy = tmp_path / 'edge-extension'
    for name in ['shared.js', *files]:
        (copy / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(browser_shaders.EXTENSION / name, copy / name)
    with open(copy / 'processing/content.js', 'w', encoding='utf-8', newline='') as f:
        f.write(content.replace('\n', '\r\n'))
    (copy / 'processing/chain.js').write_text(texts['processing/chain.js'] + '\n', encoding='utf-8')
    monkeypatch.setattr(browser_shaders, 'ROOT', tmp_path)
    monkeypatch.setattr(browser_shaders, 'EXTENSION', copy)
    monkeypatch.setattr(browser_shaders, 'FOLDER', copy / 'processing')
    monkeypatch.setattr(browser_shaders, 'stale', lambda: [])
    changed = browser_shaders.build()
    assert changed != value and browser_shaders.written_build() == value
    assert browser_shaders.main(['--check']) == 1
    assert capsys.readouterr().out.split() == ['stale:', str(Path('edge-extension/processing/content.js'))]
    browser_shaders.write_build()
    assert browser_shaders.written_build() == changed == browser_shaders.build()
    written = (copy / 'processing/content.js').read_bytes().decode('utf-8')
    assert written == content.replace(value, changed).replace('\n', '\r\n')
    assert browser_shaders.main(['--check']) == 0


def test_each_plugin_is_found_through_the_registry():
    for plugin in browser_shaders.WGSL_MODULES:
        assert plugin in plugin_shaders.REGISTRY


def test_the_gpl_only_browser_stages_carry_their_licence_and_no_other_comment():
    for stage in ('denoise', 'deband', 'upscale', 'downscale'):
        text = browser_shaders.path(stage).read_text(encoding='utf-8')
        lines = text.splitlines()
        assert lines[0] == GPL
        assert lines[1].startswith('// Copyright')
        rest = '\n'.join(lines[2:])
        assert '//' not in re.sub(r'https?://\S+', '', rest)
        assert '/*' not in rest


def _rescale_script(stage):
    text = browser_shaders.path(stage).read_text(encoding='utf-8')
    m = re.search(r'const PASSES = (\[.*?\]), TABLES = (\{.*?\}), UNTRANSLATED = (.*?);\n', text)
    return json.loads(m.group(1)), json.loads(m.group(2)), json.loads(m.group(3))


@pytest.mark.parametrize('stage', ['upscale', 'downscale'])
def test_the_page_scalers_are_the_players_shaders_translated(stage):
    """upscale.js and downscale.js hold each pass of the player's shader (Upscale as the player makes it
    for Vulkan, Downscale for an sRGB signal) in its order, translated by luxacris.web_glsl, with the
    condition, sizes, bound textures and saved name its directives give and its workgroup, and the
    shader's tables byte for byte."""
    from luxacris import web_rescale
    gen = plugin_shaders.module(stage)
    passes, tables, why = _rescale_script(stage)
    assert why is None
    text = gen.generate(api='vulkan') if stage == 'upscale' else gen.generate('srgb')
    player = types.SimpleNamespace(__name__=gen.__name__, generate=lambda *a, **k: text)
    assert [p['code'] for p in passes] == [p['code'] for p in web_rescale.passes(player)[0]]
    heads = re.findall(r'^//!HOOK MAIN\n((?://!.*\n)*)', text, re.M)
    assert len(passes) == len(heads) == 6
    for p, head in zip(passes, heads):
        d = dict(re.findall(r'^//!(\w+) (.*)$', head, re.M))
        assert p['bind'] == re.findall(r'^//!BIND (\S+)$', head, re.M)
        assert p['save'] == d.get('SAVE')
        assert [' '.join(p[k]) for k in ('when', 'width', 'height')] == [d['WHEN'], d['WIDTH'], d['HEIGHT']]
        compute = [int(v) for v in d.get('COMPUTE', '8 8').split()]
        assert p['block'] == compute[:2]
        assert f'@compute @workgroup_size({compute[-2]}, {compute[-1]})' in p['code']
        for k, b in enumerate(p['bind']):
            assert f'@binding({3 + k}) var pgk{k}: texture_{"1d" if b in tables else "2d"}<f32>;' in p['code']
    found = re.findall(r'^//!TEXTURE (\S+)\n(?://!.*\n)*([0-9a-f]+)$', text, re.M)
    assert {name: t['data'] for name, t in tables.items()} == dict(found) and len(found) == 1


# The page's glue for the player's scalers (luxacris/web_rescale.py), written for what mpv gives a user shader:
# the shader as the player makes it for the page's signal (API, TRC); a bound texture's names (BOUND: _mul is 1, the
# renderer's textures being float); a pass without COMPUTE run at each pixel's centre (FRAGMENT, FRAGMENT_BLOCK);
# texelFetch, textureGather, imageStore, imageSize and the target's size (GLUE, GATHER, prelude); the directive
# values it holds (VALUES). A change to any of it fails here.
RESCALE_REVIEW = ('the browser glue of Upscale and Downscale changed: review it against what mpv gives a user '
                  'shader (luxacris/web_rescale.py API, TRC, VALUES, GLUE, BOUND, FRAGMENT, FRAGMENT_BLOCK, GATHER, '
                  'prelude), then this pin')
RESCALE_GLUE = 'b55ef57252453e2f'


def test_the_scalers_browser_glue_is_pinned():
    from luxacris import web_rescale as r
    glue = json.dumps([r.API, r.TRC, r.VALUES, r.GLUE, r.BOUND, r.FRAGMENT_BLOCK, r.FRAGMENT, r.GATHER,
                       r.prelude(['HOOKED', 'T'], {'T': {}})], sort_keys=True)
    assert hashlib.sha256(glue.encode('utf-8')).hexdigest()[:16] == RESCALE_GLUE, RESCALE_REVIEW


def test_a_change_to_the_players_scalers_makes_the_browser_scripts_stale(monkeypatch):
    """Drift: the checked-in upscale.js and downscale.js stop matching as soon as the player's shader
    changes (a value, a pass's code, a condition), until they are generated again."""
    up, down = plugin_shaders.module('upscale'), plugin_shaders.module('downscale')
    assert browser_shaders.stale() == []
    for gen, change in ((up, ('DESIGN', {**up.DESIGN, 'p7': up.DESIGN['p7'] + 0.01})),
                        (up, ('_T10', up._T10.replace('255.75', '255.5'))),
                        (down, ('_G3', down._G3.replace('<', '>', 1)))):
        with monkeypatch.context() as patch:
            patch.setattr(gen, *change)
            assert browser_shaders.stale() == [gen.__name__.rsplit('.', 1)[1]], change[0]


def test_a_shader_the_page_does_not_hold_keeps_the_scaler_off(monkeypatch):
    """A pass, size expression or table the page's glue was not written for, or GLSL web_glsl cannot
    translate, gives a script without passes that keeps the scaler off and says why (logic.js OFF
    'not-translated')."""
    from luxacris import web_rescale
    gen = plugin_shaders.module('upscale')
    generate = gen.generate
    cases = {
        'code before the first pass': ('\n//!HOOK MAIN', 'int pgx;\n//!HOOK MAIN'),
        'the block //!PARAM': ('\n//!HOOK MAIN', '\n//!PARAM pgx\n//!TYPE float\n0.5\n\n//!HOOK MAIN'),
        'pass 1: the directive //!OFFSET': ('//!COMPONENTS 4', '//!COMPONENTS 4\n  //!OFFSET 1 1'),
        'pass 1: hooks LUMA, not MAIN alone': ('//!HOOK MAIN\n//!BIND HOOKED\n//!BIND UPSCALE_X2\n//!SAVE',
                                               '//!HOOK LUMA\n//!BIND HOOKED\n//!BIND UPSCALE_X2\n//!SAVE'),
        'pass 2: binds NATIVE': ('//!BIND UPSCALE_X1\n', '//!BIND NATIVE\n'),
        'pass 1: binds UPSCALE_X1': ('//!BIND UPSCALE_X2\n//!SAVE UPSCALE_X1', '//!BIND UPSCALE_X1\n//!SAVE UPSCALE_X1'),
        'pass 1: saves UPSCALE_X2': ('//!SAVE UPSCALE_X1', '//!SAVE UPSCALE_X2'),
        'pass 1: two //!WHEN': ('//!COMPONENTS 4', '//!COMPONENTS 4\n//!WHEN 1'),
        'pass 1: WIDTH NATIVE.w: NATIVE.w': ('//!WIDTH OUTPUT.w\n//!HEIGHT HOOKED.h', '//!WIDTH NATIVE.w\n//!HEIGHT HOOKED.h'),
        'pass 1: HEIGHT HOOKED.height: HOOKED.height': ('//!HEIGHT HOOKED.h\n//!WHEN', '//!HEIGHT HOOKED.height\n//!WHEN'),
        'pass 1: WHEN OUTPUT.w 2 ^: ^': ('//!WHEN OUTPUT.w HOOKED.w > OUTPUT.h HOOKED.h > *', '//!WHEN OUTPUT.w 2 ^'),
        'pass 1: WHEN OUTPUT.w HOOKED.w': ('//!WHEN OUTPUT.w HOOKED.w > OUTPUT.h HOOKED.h > *', '//!WHEN OUTPUT.w HOOKED.w'),
        'pass 1: WHEN > OUTPUT.w: >': ('//!WHEN OUTPUT.w HOOKED.w > OUTPUT.h HOOKED.h > *', '//!WHEN > OUTPUT.w'),
        'pass 2: //!COMPUTE 16 11 16': ('//!COMPUTE 16 11 16 4', '//!COMPUTE 16 11 16'),
        'pass 1: no single vec4 hook()': ('vec4 hook()', 'vec4 hook2()'),
        'pass 2: no single void hook()': ('void hook()', 'void hook2()'),
        'pass 1: block: while': ('vec4 hook()\n{\n', 'vec4 hook()\n{\n    while (false) { }\n'),
        'texture UPSCALE_X2: size 1028, format rgba16f': ('//!FORMAT rgba32f', '//!FORMAT rgba16f'),
        'texture UPSCALE_X2: the directive //!STORAGE': ('//!FORMAT rgba32f', '//!FORMAT rgba32f\n//!STORAGE'),
        'texture UPSCALE_X2: data of another size': ('//!BORDER CLAMP\n', '//!BORDER CLAMP\n00000000'),
        'pass 1: //!COMPONENTS 1': ('//!COMPONENTS 4', '//!COMPONENTS 1'),
        'texture UPSCALE_X2: //!FILTER LINEAR': ('//!FILTER NEAREST', '//!FILTER LINEAR'),
        'texture UPSCALE_X2: //!BORDER REPEAT': ('//!BORDER CLAMP', '//!BORDER REPEAT'),
    }
    for why, (old, new) in cases.items():
        def changed(*a, old=old, new=new, **k):
            text = generate(*a, **k)
            assert old in text, old
            return text.replace(old, new, 1)
        with monkeypatch.context() as patch:
            patch.setattr(gen, 'generate', changed)
            reason = web_rescale.untranslated(gen)
            assert reason.startswith('Upscale') and why in reason, (why, reason)
            text = web_rescale.script(gen)
            assert 'const PASSES = [], TABLES = {}, ' in text
            assert json.loads(re.search(r'UNTRANSLATED = (.*?);\n', text).group(1)) == reason
            if why == 'pass 1: block: while':
                assert browser_shaders.untranslated() == {'upscale': reason}
                assert browser_shaders.stale() == ['upscale']
    assert "return UNTRANSLATED ? 'not-translated' : null;" in web_rescale.HOST
    assert "throw Object.assign(new Error('not-translated'), {reason: 'not-translated'});" in web_rescale.HOST


def test_double_uses_the_players_rescale_threshold():
    from luxacris.config import RescalePolicy
    script = browser_shaders.script('double')
    assert float(re.search(r'ACTIVATE = ([0-9.]+);', script).group(1)) == RescalePolicy().double_above


def _imports(module):
    """The modules a file under luxacris imports ('.<name>' for its own package's)."""
    tree = ast.parse((ROOT / 'luxacris' / f'{module}.py').read_text(encoding='utf-8'))
    imported = {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    for n in ast.walk(tree):
        if isinstance(n, ast.ImportFrom):
            imported |= {f'.{a.name}' for a in n.names} if n.module is None else {n.module}
    return imported


def test_restore_is_apache_and_imports_no_gpl_code():
    lines = browser_shaders.path('restore').read_text(encoding='utf-8').splitlines()
    assert lines[0] == APACHE
    for module in ('web_restore', 'web_glsl'):
        source = (ROOT / 'luxacris' / f'{module}.py').read_text(encoding='utf-8')
        assert source.startswith(f'# {SPDX_TAG} Apache-2.0'), module
    assert _imports('web_restore') <= {'json', '.web_glsl'}
    assert _imports('web_glsl') <= {'re'}


@pytest.mark.parametrize('module', ['web_deband', 'web_denoise'])
def test_the_closed_plane_stage_modules_import_nothing_but_json(module):
    assert _imports(module) <= {'json'}


def test_denoise_pins_the_page_and_player_shader_texts():
    """A change to the player's Denoise passes or to the page's script fails this test until the two are compared
    again on the same frames (docs/dev/browser-processing.md, Limits): both levels at 8 bits and 640x360, at an odd
    size, and at 10 bits and 3840x2160, where the player's text takes other values for the size, in each of the
    player's layouts the page runs."""
    gen = plugin_shaders.module('denoise')
    page = browser_shaders.script('denoise')
    found = []
    for w, h, bits in ((640, 360, 8), (641, 361, 8), (3840, 2160, 10)):
        for strength in ('medium', 'strong'):
            player = [gen.generate(w, h, bits, (2, 2), strength, small=s5, large=l5) for s5, l5 in web_denoise.L9]
            found.append(hashlib.sha256((''.join(p[p.index('//!'):] for p in player) + page).encode()).hexdigest()[:16])
    assert found == ['3494f055b951697f', '2903f4a08302f30d', '4edc3de2a6c1225f', 'cbba1388db21aa64',
                     '41d5e54fef6c5afe', '00f6c879c988c083'], \
        'Compare Denoise with the player again'


def test_deband_pins_the_page_and_player_shader_texts():
    """A change to the player's Deband passes or to the page's script fails this test until the two are compared
    again on the same frames (docs/dev/browser-processing.md, Limits): both presets at 8 bits and 640x360, at an odd
    size, at 10 bits and 3840x2160, at 12 bits, and at 7680x4320, where the player's text takes other values for the
    depth and the size."""
    gen = plugin_shaders.module('deband')
    page = browser_shaders.script('deband')
    found = []
    for w, h, bits in ((640, 360, 8), (641, 361, 8), (3840, 2160, 10), (1920, 1080, 12), (7680, 4320, 10)):
        for preset in ('quality', 'compressed'):
            player = gen.generate(w, h, bits, (2, 2), preset)
            found.append(hashlib.sha256((player[player.index('//!'):] + page).encode()).hexdigest()[:16])
    assert found == ['4839a61783b82eb5', 'ae754533e10778ee', 'fe38c4bf5a267738', '65bc1cb81c9193a0',
                     '9865b4a3e5484110', '798a8bdc3abe28b6', '931e89675acf0edf', 'e107b044d6830969',
                     'e27820af566f7f30', '4057cb16848d6387'], \
        'Compare Deband with the player again'


def _deband_plan(monkeypatch, gen, other):
    """The player's Deband generator giving, per plane count, the threads and block of `other` for its last pass."""
    plan = gen.kernels.plan

    def changed(w, h, nc, *args, **kwargs):
        passes, g = plan(w, h, nc, *args, **kwargs)
        threads, block = other[nc]
        return passes[:-1] + [dict(passes[-1], threads=threads, block=block)], g

    monkeypatch.setattr(gen.kernels, 'plan', changed)


def test_the_pages_deband_follows_a_change_of_the_players_generator(monkeypatch):
    """Where the page's Deband script is made from the player's generator, a change there reaches the page's script
    on each plane, and the checked-in script misses it until it is generated again."""
    gen = plugin_shaders.module('deband')

    def found(script):
        grid = json.loads(re.search(r'const Y48 = (.*);\n', script).group(1))
        assert "[k0 === 1 ? 'p5' : 'p6', Math.ceil(g.w / Y48[k0 - 1][0]), Math.ceil(g.h / Y48[k0 - 1][1])]" in script
        out = []
        for k0, name, end in ((1, 'p5', 'fn p6('), (2, 'p6', '`;')):
            start = script.rindex('@compute', 0, script.index(f'fn {name}('))
            text = script[start:script.index(end, start + 9)]
            out.append((re.match(r'@compute @workgroup_size\((\d+), (\d+)\)', text).groups(),
                        re.search(r'let Y2 = vec2i\(Y10\.xy\) \* vec2i\((\d+), (\d+)\);', text).groups(),
                        set(re.findall(r'if \(t\.y > 0 && t\.y < (\d+)\)', text)), tuple(map(str, grid[k0 - 1]))))
        return out

    def player():
        out = []
        for nc in (1, 2):
            last = gen.kernels.plan(256, 256, nc, 1.0)[0][-1]
            (tx, ty), (bw, bh) = last['threads'], last['block']
            out.append(((str(tx), str(ty)), (str(bw), str(bh)), {str(ty - 1)}, (str(bw), str(bh))))
        return out

    assert found(browser_shaders.script('deband')) == player()
    _deband_plan(monkeypatch, gen, {1: ((16, 8), (16, 56)), 2: ((8, 16), (8, 120))})
    assert found(browser_shaders.script('deband')) == player() == [
        (('16', '8'), ('16', '56'), {'7'}, ('16', '56')), (('8', '16'), ('8', '120'), {'15'}, ('8', '120'))]
    assert browser_shaders.stale() == ['deband']


@pytest.mark.parametrize('threads, block', [((32, 8), (32, 32)), ((16, 8), (16, 120)), ((16, 8), (16, 112)),
                                            ((16, 16), (32, 120))])
def test_the_pages_deband_generator_stops_on_a_player_form_it_cannot_follow(monkeypatch, threads, block):
    """A change to the player's generator that the page's script has no form for stops the page's generator with
    the player's values, rather than giving a script that leaves parts of the picture unwritten or writes them
    twice."""
    gen = plugin_shaders.module('deband')
    _deband_plan(monkeypatch, gen, {1: (threads, block), 2: ((16, 16), (16, 120))})
    with pytest.raises(ValueError, match=re.escape(f'{threads} {block}')):
        browser_shaders.script('deband')


def _player_passes(gen, level, bits=8, size=(640, 360), s5=False, l5=False):
    """{(plane, pass): text} of the player's passes for a picture of `size`, in its layout for a small (`s5`) or a
    large (`l5`) workgroup."""
    text = gen.generate(*size, bits, (2, 2), level, small=s5, large=l5)
    return {tuple(re.search(r'//!DESC luxacris denoise (\w) (\d+)', p).groups()): p
            for p in re.split(r'(?=//!HOOK )', text)[1:]}


def _page_passes(script, k=0):
    """{(plane, pass, level or None): text} of the page's modules, pass 4 in its layout `k`."""
    out = {}
    for plane in ('Y', 'C'):
        found = re.search(plane + r': \[`([^`]*)`, `([^`]*)`, `([^`]*)`\]', script).groups()
        fourth = re.findall(plane + r': \{medium: `([^`]*)`, strong: `([^`]*)`\}', script)[k]
        out.update({(plane, '1', None): found[0], (plane, '2', None): found[1], (plane, '3', None): found[2],
                    (plane, '4', 'medium'): fourth[0], (plane, '4', 'strong'): fourth[1]})
    return out


# A float literal with the sign or the operator that adds or takes it away just before it.
_FLOAT = re.compile(r'(?:([-+]) ?)?(?<![\w.])(\d+\.\d*(?:e[+-]?\d+)?|\d+e[+-]?\d+)(?![\w.])')


def _ternary(text):
    """WGSL's select(f, t, c) written as GLSL writes the choice, (c ? t : f), so that the values read in one order."""
    out, i = [], 0
    while (j := text.find('select(', i)) >= 0:
        depth, args, start, k = 0, [], j + 7, j + 7
        while len(args) < 3:
            ch = text[k]
            if ch == ',' and not depth or ch == ')' and not depth:
                args.append(text[start:k])
                start = k + 1
            else:
                depth += (ch == '(') - (ch == ')')
            k += 1
        f, t, c = (_ternary(a.strip()) for a in args)
        out.append(f'{text[i:j]}({c} ? {t} : {f})')
        i = k
    return ''.join(out) + text[i:]


def _values(text, given=None):
    """The signed float literals of shader text in the order they appear, with `given` {name: value} written in for
    the names first; its //! and #define lines, its writes of the hook's own output and the functions it defines but
    never calls left out."""
    for name, value in (given or {}).items():
        text = re.sub(r'\b' + re.escape(name) + r'\b', repr(value), text)
    text = _ternary(text)
    for name in [n for n in set(re.findall(r'^\w+ (\w+)\(', text, re.M)) - {'hook'} if text.count(n + '(') == 1]:
        text = re.sub(r'^\w+ ' + name + r'\([^\n]*\}$|^\w+ ' + name + r'\(.*?^\}$', '', text, count=1, flags=re.M | re.S)
    lines = [line for line in text.splitlines() if not line.startswith(('//!', '#define')) and 'out_image' not in line]
    return [float(sign + m) for line in lines for sign, m in _FLOAT.findall(line)]


def _g2(text):
    """The value g2 holds, as two integers, in the player's form or the page's."""
    player = re.search(r'bool g2\(uint k\) \{ return k < 32u \? (.*) : (.*); \}', text)
    if player:
        return [sum(1 << int(n) for n in re.findall(r'1u << (\d+)', h)) for h in player.groups()]
    return [int(h, 16) for h in re.search(r'fn g2\(k: u32\) -> bool \{\s*if \(k < 32u\) \{ return \(\((0x[0-9a-f]+)u >> k\)'
                                          r'.*?return \(\((0x[0-9a-f]+)u >>', text, re.S).groups()]


def _p3(text):
    """The unsigned integers of pass 3's g5, of its h0 fill with the fill's condition and of its call of g5, in their
    order."""
    body = re.search(r'g5\([^)]*\)[^{]*\{(.*?)^\}', text, re.M | re.S).group(1)
    fill = re.search(r'if \(t < \d+u\)\s*\{?\s*h0\[t\] = [^;]*;', text).group(0)
    return [re.findall(r'\b(\d+)u\b', part) for part in (body, fill, re.search(r'g5\(t \* \d+u\)', text).group(0))]


def test_each_plane_and_level_of_the_page_carries_the_players_values():
    """What the pin holds whole, held part by part, so that a change compared and pinned again cannot leave one
    plane, level, depth or layout behind: for each plane, level, depth and layout, each pass of the page carries the
    values of the player's corresponding pass, signed and in the same order, the page's per-picture values written in
    as the page gives them at that depth and size; and the page's passes follow the player's part by part on each
    plane, the integers of pass 3's g5, its h0 fill and its call of g5 included."""
    gen = plugin_shaders.module('denoise')
    script = browser_shaders.script('denoise')
    shared = re.search(r'const D = `([^`]*)`', script).group(1)
    scale, term = (json.loads(t) for t in re.search(r'const K = (\{[^}]*\}), L = (\{[^}]*\});', script).groups())
    f1 = float(re.search(r'F1 = ([\d.]+)', script).group(1))
    for k, (s5, l5) in enumerate(web_denoise.L9):
        page = _page_passes(script, k)
        for bits in (8, 10, 12):
            for size in ((640, 360), (641, 361)):              # small enough for the page's f to be F1
                for level in ('medium', 'strong'):
                    player = _player_passes(gen, level, bits, size, s5, l5)
                    for (plane, n), theirs in player.items():
                        ours = page[plane, n, level if n == '4' else None].replace('@BD@', shared)
                        expected = _values(ours, {'u.f': f1, 'u.l': term[str(bits)]})
                        assert _values(theirs) == expected, (k, bits, size, level, plane, n)
                        assert float(re.search(r'#define S8 (\S+)', theirs).group(1)) == scale[str(bits)]
                    assert _g2(player['Y', '2']) == _g2(page['Y', '2', None])
                    assert _g2(player['C', '2']) == _g2(page['C', '2', None])
        num = r'(-?\d[\d.e+-]*)'
        for level in ('medium', 'strong'):
            player = _player_passes(gen, level, s5=s5, l5=l5)
            for plane in ('Y', 'C'):
                ours, theirs = page[plane, '4', level], player[plane, '4']
                assert re.findall(r'\(u9 \+ ' + num + r' \* \(v - u9\)\) / u\.k', ours) == \
                    re.findall(r'\(u9 \+ ' + num + r' \* \(v - u9\)\) / S8', theirs), (plane, level)
                assert re.findall(r'0\.0\)\), ' + num + r'\), 0\.0, i % 64u == 0u\)', ours) == \
                    re.findall(r'0\.0\)\), ' + num + r'\)\);', theirs), (plane, level)
                assert 'w0[i] * w0[i] - u.l, 0.0)' in ours and 'l1(p, 0, f9(0, lp));' in ours, (plane, level)
                assert re.search(r'let q = abs\(q0\);\s*return max\(min\(q, 2 \* \(u\.z - 1\) - q\), vec2i\(0\)\);',
                                 ours)
                assert re.search(r'q = abs\(q\);\s*return max\(min\(q, 2 \* \(Z0 - 1\) - q\), ivec2\(0\)\);', theirs)
                for n in ('2', '3'):
                    assert re.findall(r'\|\| \(m > ' + num + ' && m < ' + num + r'\)', page[plane, n, None]) == \
                        re.findall(r'\|\| \(m > ' + num + ' && m < ' + num + r'\)', player[plane, n])[:1], (plane, n)
                assert re.findall(r'let y7 = ' + num + r' \* f32\(n7\)', page[plane, '3', None]) == \
                    re.findall(r'float y7 = ' + num + r' \* float\(n7\)', player[plane, '3']), plane
                assert _p3(page[plane, '3', None]) == _p3(player[plane, '3']), plane
    stores = re.findall(r'#define F16\(v\) uintBitsToFloat\(\(floatBitsToUint\(v\) \+ (\w+)\) & (\w+)\)',
                        gen.generate(640, 360, 8, (2, 2), 'medium'))
    assert set(stores) == set(re.findall(r'bitcast<f32>\(\(bitcast<u32>\(v\) \+ (\w+)\) & (\w+)\) \* u\.k \* u\.m',
                                          script)) and len(set(stores)) == 1
    depths = json.loads(re.search(r'const K = \{[^}]*\}, L = (\{[^}]*\});', script).group(1))
    for bits in (8, 10, 12):
        term = re.search(r'w0\[i\] \* w0\[i\] - ' + num + r', 0\.0\)', _player_passes(gen, 'medium', bits)['Y', '4'])
        assert depths[str(bits)] == float(term.group(1)), bits


def _offsets(text):
    """The constant indices pass 4 puts on w1 and w2 and the row lengths it multiplies by, in order, with the page's
    TI and TW written in."""
    rows = dict(re.findall(r'const (TI|TW) = (\d+);', text))
    text = re.sub(r'\b(TI|TW)\b(?! =)', lambda m: rows[m.group(1)], text)
    reads = [int(i or 0) * int(n or 0) + int(j) for i, n, j in
             re.findall(r'= w1\[\w+\]\[(?:c \* \d+ \+ \()?ib \+ (?:(\d+) \* (\d+) \+ )?(\d+)\)?\]', text)]
    adds = [int(i or 0) * int(n or 0) + int(j) for i, n, j in
            re.findall(r'atomicAdd\(&?w2\[c\]\[wi \+ (?:(\d+) \* (\d+) \+ )?(\d+)\]', text)]
    steps = [int(a or b or c) for a, b, c in
             re.findall(r'(?:lp\.y \+ 7(?: - a)?\)|oy \+ 7\)) \* (\d+) \+|wi [%/] (\d+) - 7|i [%/] (\d+)u\)', text)]
    return reads, adds, steps


def test_the_pages_denoise_layouts_are_the_players():
    """Each layout the page runs is the player's (luxacris/denoise.py, read from its text: pass 4's T, its workgroup,
    the sizes of its shared arrays and the constant indices on them), its loops step by its threads, the page knows
    the workgroup memory each needs by WebGPU's rule (16-byte multiples per array) and its threads, and the last of
    them fits WebGPU's default limits (16 KiB, 256 threads)."""
    gen = plugin_shaders.module('denoise')
    script = browser_shaders.script('denoise')
    shared = re.search(r'const D = `([^`]*)`', script).group(1)
    layouts = json.loads(re.search(r'const G = (\[.*\]);\n', script).group(1))
    assert len(layouts) == len(web_denoise.L9)
    for k, (s5, l5) in enumerate(web_denoise.L9):
        need, threads, sides = layouts[k]
        page = _page_passes(script, k)
        found = []
        for plane, nc in (('Y', 1), ('C', 2)):
            theirs = _player_passes(gen, 'strong', s5=s5, l5=l5)[plane, '4']
            side, ny = (int(v) for v in re.search(r'//!COMPUTE (\d+) \1 16 (\d+)', theirs).groups())
            sizes = {n: int(a) * int(b) for n, a, b in re.findall(r'shared \w+ (w[123])\[(\d+)\]\[(\d+)\];', theirs)}
            ours = page[plane, '4', 'strong']
            arrays = {n: math.prod(int(v) for v in re.findall(r', (\d+)>', t))
                      for n, t in re.findall(r'var<workgroup> (\w+): (.*);', ours)}
            assert sides[plane] == [nc, side] and f'const T = {side};' in ours, (k, plane)
            assert f'@workgroup_size(16, {ny})' in ours, (k, plane)
            assert set(re.findall(r'\+= (\d+)u\)', ours)) == {str(16 * ny)}, (k, plane)
            reads, adds, steps = _offsets(ours.replace('@BD@', shared))
            assert (reads, adds, steps) == _offsets(theirs) and len(reads) == len(adds) == 64 and len(steps) == 8, \
                (k, plane)
            assert {n: arrays[n] for n in sizes} == sizes, (k, plane)
            found.append((sum(-(-4 * v // 16) * 16 for v in arrays.values()), 16 * ny))
        assert [need, threads] == [max(v) for v in zip(*found)], k
    assert layouts[-1][0] <= 16384 and layouts[-1][1] <= 256


def test_the_page_offers_the_players_noise_reduction_levels():
    """The popup's Noise reduction row offers the players' two levels with their labels (config.DENOISERS), each a
    pass of the page's script on both planes; Temporal is not offered (the page has only the frame shown)."""
    from luxacris import config
    logic = (ROOT / 'edge-extension' / 'processing' / 'logic.js').read_text(encoding='utf-8')
    levels = ', '.join(f"{strength}: '{label}'" for label, strength in config.DENOISERS.items())
    assert f"denoise: {{off: 'Off', {levels}}}," in logic
    script = browser_shaders.path('denoise').read_text(encoding='utf-8')
    for plane in ('Y', 'C'):
        found = re.findall(plane + r': \{(\w+): `[^`]*`, (\w+): `[^`]*`\}', script)
        assert found == [tuple(config.DENOISERS.values())] * len(web_denoise.L9), plane


def _presets(plugin):
    text = browser_shaders.path(plugin).read_text(encoding='utf-8')
    return json.loads(re.search(r'const PRESETS = (\{.*?\});', text).group(1))


def test_the_popup_choices_have_presets_in_the_scripts():
    logic = (ROOT / 'edge-extension' / 'processing' / 'logic.js').read_text(encoding='utf-8')
    for plugin in ('deband', 'restore'):
        choices = re.search(plugin + r": \{off: 'Off', (\w+): '[^']*', (\w+): '[^']*'\}", logic).groups()
        presets = _presets(plugin)
        for choice in choices:
            assert choice in presets or f'{choice}-8' in presets, (plugin, choice)
    deband = _presets('deband')
    assert {f'{p}-{b}' for p in ('quality', 'compressed') for b in (8, 10, 12)} <= set(deband)


def test_page_auto_presets_and_labels_match_the_players_stream_choices():
    from luxacris import picture_status, pmp_deband, sharpen
    from luxacris.rca import auto

    logic = (ROOT / 'edge-extension/processing/logic.js').read_text(encoding='utf-8')
    table = json.loads(re.search(r'const STREAM_AUTO = (\{.*?\});', logic, re.S).group(1))
    restore = auto.TYPICAL_STREAM_PRESET
    assert table['restore'] == [restore, picture_status.restore_auto_value(restore)]
    # Restore's Auto by size: the page's frame is the smallest usual web stream the players leave off; every
    # usual stream that holds it is off, and every other one gets the page's preset. The 1440p and 2160p
    # streams the tiers are anchored on are among them.
    assert {((2560, 1440), 'vp9', 9e6, 60), ((3840, 2160), 'vp9', 16e6, 60)} <= set(auto.USUAL_STREAMS)
    frames = json.loads(re.search(r'const AUTO_OFF = (\{.*?\});', logic, re.S).group(1))
    assert set(frames) == {'restore'}
    off = tuple(frames['restore'])
    answers = [(frame, auto.choose(codec, rate, *frame, fps).preset) for frame, codec, rate, fps in auto.USUAL_STREAMS]
    holds = [frame[0] >= off[0] and frame[1] >= off[1] for frame, _ in answers]
    assert [preset for _, preset in answers] == [None if held else restore for held in holds]
    assert off == min((frame for frame, preset in answers if preset is None), key=lambda f: f[0] * f[1])
    for width, height in ((1920, 1080), (2560, 1440)):
        fmt = pmp_deband.VideoFormat(width=width, height=height, bits=8)
        deband = pmp_deband.choose(fmt, pmp_deband.Source(streamed=True, fps=30)).preset
        assert table['deband'] == [deband, picture_status.deband_auto_value(deband)]
    strength, _ = sharpen.choose('auto', 'sdr', streamed=True)
    assert table['sharpen'] == [strength, picture_status.sharpening(True, True, strength, auto=True).value]


def test_the_pages_steps_down_are_the_players_in_their_order():
    """The page's Fit to this GPU (logic.js STEPS) takes the players' steps as shipped (quality_tiers.LADDER, on as
    shipped) that its stages have, in the players' order, and says Restore luma only in the players' words. Its own
    Downscale step (the browser shrinks in Downscale's place) follows Upscale in place of Double: the players have
    none, as Mitchell in Downscale's place saved them nothing."""
    from luxacris import player_shaders, quality_tiers

    logic = (ROOT / 'edge-extension' / 'processing' / 'logic.js').read_text(encoding='utf-8')
    steps = json.loads(re.search(r'const STEPS = (\[.*?\]);', logic, re.S).group(1))
    page = {'denoise', 'restore', 'deband', 'double', 'downscale', 'sharpen'}
    # Steps of those stages the page has no form for: Denoise's Temporal does not run there; Double Max and Double
    # Stream are not there (it runs Double Movie alone).
    absent = {'denoise_temporal', 'max', 'stream'}
    players = [s for s in quality_tiers.LADDER if s in quality_tiers.ON_AS_SHIPPED and s not in absent
               and set(quality_tiers.STEP_STAGES[s]) <= page]
    after = players.index('double') + 1
    assert steps == players[:after] + ['downscale'] + players[after:]
    assert f"'On · {player_shaders.RESTORE_LUMA_ONLY}'" in logic


def test_the_pages_fit_to_this_gpu_choices_are_the_players():
    """The page's Fit to this GPU choices (logic.js GPU_FIT) are the players' (config.GPU_FIT), Auto first and the
    default as in the players."""
    from luxacris import config

    logic = (ROOT / 'edge-extension' / 'processing' / 'logic.js').read_text(encoding='utf-8')
    choices = json.loads(re.search(r'const GPU_FIT = (\{.*?\});', logic, re.S).group(1))
    assert choices == {value: name for name, value in config.GPU_FIT.items()}
    assert list(choices.values())[0] == config.DEFAULT_GPU_FIT
    assert "gpuFit: 'auto'}" in logic


def test_restore_runs_each_preset_at_the_players_sdr_strength():
    gen = plugin_shaders.module('restore')
    assert _presets('restore') == {p: v['sdr'] for p, v in gen.shader.PRESETS.items()}


def _restore_passes():
    text = browser_shaders.path('restore').read_text(encoding='utf-8')
    return json.loads(re.search(r'const PASSES = (\[.*?\]);\n', text).group(1))


def test_the_browser_restore_is_the_players_passes_translated():
    """restore.js holds every pass of the player's plain path, in the player's order, each the
    player's GLSL translated (luxacris.web_glsl), and that GLSL is what the player's shader file holds."""
    from luxacris import web_restore
    gen = plugin_shaders.module('restore')
    player = web_restore.player_passes(gen)
    script = _restore_passes()
    assert [name for name, _, _ in script] == [f'{plane} {name}' for plane, name, _ in player]
    for (name, plane, module), (_, _, src) in zip(script, player):
        assert module == web_restore.translate(src, plane), name
    # The pass text does not depend on the frame size (the plugin's sizes come from uniforms).
    assert web_restore.player_passes(gen) == player
    d = gen.shader.load_weights(gen.shader.LUMA_NET)
    assert [p['src'] for p in gen.glsl.plan(d, 640, 360, dynamic=True)[0]] == \
        [p['src'] for p in gen.glsl.plan(d, 3840, 2160, dynamic=True)[0]]


# The player's glue around each Restore pass, as its shader file holds it (luxacris.rca.shader.glue
# and glue_c, through generate()), pinned. The browser's glue (luxacris/web_restore.py: PRELUDE, GLUE,
# NAMES) is written for exactly this text: loads and stores of the plane in 8-bit-equivalent codes
# (S8 per bit depth; in the browser, plane codes / 2^(bits-8)), the plane sizes, the strength, and
# for chroma the guide RCA_GUIDE (the restored luma; in the browser, the luma output plane). The
# player rounds its stores to fp16 (F16V, mpv's fp16 planes); the browser keeps fp32.
# A change to any of it fails here.
REVIEW = ("the player's Restore glue changed (luxacris/rca/shader.py glue, glue_c, generate_nets): "
          "review the browser glue (luxacris/web_restore.py PRELUDE, GLUE, NAMES), then this pin")
_F16 = ('#define F16(v) uintBitsToFloat((floatBitsToUint(v) + 0x1000u) & 0xFFFFE000u)\n'
        '#define F16V(v) vec4(F16((v).x), F16((v).y), F16((v).z), F16((v).w))\n'
        '#define SIGMA rca_sigma\n')
PLAYER_GLUE = {
    'Y': _F16 + ('#define IMG min(ivec2(HOOKED_size), ivec2(rca_w, rca_h))\n'
                 '#define S8 @S8@\n'
                 '#define LOADPIX(q) (texelFetch(HOOKED_raw, q, 0).x * HOOKED_mul * S8)\n'
                 '#define STOREPIX(p, v) imageStore(out_image, p, F16V(vec4((v) / S8)))\n'),
    'C': _F16 + ('#define IMG min(ivec2(HOOKED_size), (ivec2(rca_w, rca_h) + 1) / 2)\n'
                 '#define IMGY min(ivec2(RCA_GUIDE_size), ivec2(rca_w, rca_h))\n'
                 '#define S8 @S8@\n'
                 '#define LOADC(q) (texelFetch(HOOKED_raw, q, 0).xy * HOOKED_mul * S8)\n'
                 '#define LOADY(q) (texelFetch(RCA_GUIDE_raw, q, 0).x * RCA_GUIDE_mul * S8)\n'
                 '#define STOREC(p, v) imageStore(out_image, p, F16V(vec4((v) / S8, 0., 0.)))\n'),
}
S8 = {8: '255.0', 10: '255.99609375'}     # 8-bit-equivalent codes per unit of mpv's 8- and 10-bit planes


def _hooks(text):
    """{DESC: hook header lines} of a generated Restore shader, in order."""
    out = {}
    for block in text.split('//!HOOK ')[1:]:
        head = [x for x in block.split('\n') if x.startswith('//!')]
        out[re.search(r'^//!DESC RCA (.+)$', block, re.M).group(1)] = ['//!HOOK ' + block.split('\n')[0]] + head
    return out


def _restore_glue_drift(gen):
    """What in the player's Restore shader no longer matches what the browser's glue was written
    for (the pinned glue, the guide hook, the dispatch grid): [message]."""
    from luxacris import web_restore
    try:
        player = web_restore.player_passes(gen)
    except web_glsl.Untranslatable as e:
        return [str(e)]
    out = []
    for bits in S8:
        text = gen.shader.generate(1920, 1080, bits)
        for plane, name, src in player:
            glue = PLAYER_GLUE[plane].replace('@S8@', S8[bits])
            if gen.shader.hookify(glue + src) not in text:
                out.append(f'{bits}-bit {plane} {name}: {REVIEW}')
        hooks = _hooks(text)
        names = [f'{plane} {name}' for plane, name, _ in player]
        ys = [n for n in names if n.startswith('Y ')]
        # The chroma net's guide: a copy of the luma plane taken after the luma net (the restored luma).
        if list(hooks) != ys + ['Y guide'] + names[len(ys):]:
            out.append(f'{bits}-bit: the hooks are {list(hooks)}: {REVIEW}')
            continue
        if hooks['Y guide'][:2] != ['//!HOOK LUMA', '//!DESC RCA Y guide'] or \
                hooks['Y guide'][3:] != ['//!BIND HOOKED', '//!SAVE RCA_GUIDE', '//!COMPONENTS 1'] or \
                'vec4 hook() { return HOOKED_texOff(0); }' not in text.split('//!DESC RCA Y guide')[1].split('//!HOOK')[0]:
            out.append(f'{bits}-bit: the Y guide hook is {hooks["Y guide"]}: {REVIEW}')
        # The browser's dispatch: ceil(ceil(n / r) / TW) workgroups of TW x TW threads per plane side.
        tw = gen.glsl.TW
        for plane, d in web_restore.nets(gen):
            size = (1920, 1080) if plane == 'Y' else (960, 540)
            grid = [-(-(-(-n // d['r'])) // tw) for n in size]
            mine = [n for n in names if n.startswith(plane + ' ')]
            for i, name in enumerate(mine):
                last = i == len(mine) - 1
                want = ([f'//!COMPUTE {tw * d["r"]} {tw * d["r"]} {tw} {tw}'] if last else
                        [f'//!WIDTH {grid[0]}', f'//!HEIGHT {grid[1]}', f'//!COMPUTE 1 1 {tw} {tw}'])
                if not set(want) <= set(hooks[name]) or ('RCA_GUIDE' in ' '.join(hooks[name])) != (plane == 'C'):
                    out.append(f'{bits}-bit {name}: the hook is {hooks[name]}: {REVIEW}')
    return out


def test_the_players_restore_glue_is_what_the_browser_glue_was_written_for():
    from luxacris import web_restore
    assert _restore_glue_drift(plugin_shaders.module('restore')) == []
    # The browser's glue names: the functions of the player's glue for the plane, and the feature maps.
    for plane, glue in PLAYER_GLUE.items():
        functions = set(re.findall(r'#define (\w+)\(', glue)) - {'F16', 'F16V'}
        objects = set(re.findall(r'#define (\w+) ', glue)) - {'S8'}
        assert functions | {'FA', 'FB'} == set(web_restore.NAMES[plane])
        assert objects <= set(web_restore.GLUE[plane])
    declared = set(re.findall(r'\b(?:struct|var(?:<[^>]*>)?|fn)\s+(\w+)', web_restore.PRELUDE))
    assert declared == set(web_restore.RESERVED) | {n for v in web_restore.NAMES.values() for n in v}


def test_the_glue_drift_check_sees_each_change_of_the_players_glue_and_dispatch(monkeypatch):
    """The changes an earlier check missed: each one fails a routine test."""
    gen = plugin_shaders.module('restore')
    shader = gen.shader
    glue, glue_c, s8, generate_nets, plan = shader.glue, shader.glue_c, shader._s8, shader.generate_nets, gen.glsl.plan

    def clamped(*a, **k):        # the luma store clamps
        return glue(*a, **k).replace('F16V(vec4((v) / S8))', 'F16V(vec4(clamp((v) / S8, 0., 1.)))')

    def unrestored(cw, ch, w, h, bits, dynamic=False, guide='LUMA'):     # the chroma guide is the input luma
        return glue_c(cw, ch, w, h, bits, dynamic, 'LUMA')

    def threads(*a, **k):        # another workgroup shape
        ps, n, c = plan(*a, **k)
        return [dict(p, threads=(16, 4)) for p in ps], n, c

    def regrid(*a, **k):         # another grid
        ps, n, c = plan(*a, **k)
        return [dict(p, groups=(p['groups'][0] * 2, p['groups'][1])) for p in ps], n, c

    def no_guide(*a, **k):       # no guide hook: the chroma net reads LUMA
        t = generate_nets(*a, **k)
        return re.sub(r'//!HOOK LUMA\n//!DESC RCA Y guide\n.*?vec4 hook\(\) \{ return HOOKED_texOff\(0\); \}\n', '',
                      t, flags=re.S).replace('RCA_GUIDE', 'LUMA')
    for target, name, value in ((shader, 'glue', clamped), (shader, 'glue_c', unrestored),
                                (shader, '_s8', lambda bits: s8(bits) + ' * 1.01'), (gen.glsl, 'plan', threads),
                                (gen.glsl, 'plan', regrid), (shader, 'generate_nets', no_guide)):
        with monkeypatch.context() as patch:
            patch.setattr(target, name, value)
            assert _restore_glue_drift(gen), name
    # A plan the browser does not run also keeps the checked-in script from matching: Restore off.
    monkeypatch.setattr(gen.glsl, 'plan', threads)
    assert 'restore' in browser_shaders.stale()
    assert 'a plan entry with threads' in browser_shaders.untranslated()['restore']
    monkeypatch.setattr(gen.glsl, 'plan', regrid)
    assert 'the browser dispatches' in browser_shaders.untranslated()['restore']


def test_a_change_to_the_players_restore_glsl_makes_the_browser_script_stale(monkeypatch):
    """Drift: the checked-in restore.js stops matching as soon as the player's Restore GLSL (its
    kernels, its weights or its strengths) changes, until it is generated again."""
    gen = plugin_shaders.module('restore')
    assert 'restore' not in browser_shaders.stale()
    with monkeypatch.context() as patch:
        patch.setattr(gen.glsl, 'OSCALE', gen.glsl.OSCALE * 1.5)
        assert 'restore' in browser_shaders.stale()
    load = gen.shader.load_weights

    def nudged(name):
        d = load(name)
        d['W'][2][1][0] += 1e-3
        return d
    with monkeypatch.context() as patch:
        patch.setattr(gen.shader, 'load_weights', nudged)
        assert 'restore' in browser_shaders.stale()
    monkeypatch.setitem(gen.shader.PRESETS, 'detail', {'sdr': 1.25, 'hdr': 0.4})
    assert 'restore' in browser_shaders.stale()


def test_double_is_apache_imports_no_gpl_code_and_rejects_unknown_glsl():
    lines = browser_shaders.path('double').read_text(encoding='utf-8').splitlines()
    assert lines[0] == APACHE
    assert _imports('web_double') <= {'json', '.web_glsl'}
    from luxacris import web_double
    body = ('layout(local_size_x = 8, local_size_y = 8) in;\nvoid main() {\n'
            '  ivec2 lc = ivec2(gl_LocalInvocationID.xy);\n  vec4 a0 = vec4(0.);\n  a0 = max(a0, vec4(0.));\n}')
    wgsl = web_double.translate(body)
    assert 'var lc: vec2i = vec2i(lid.xy);' in wgsl and 'var a0: vec4f = vec4f(0.);' in wgsl
    for construct in ('  a0 = texture(tex, vec2(0.)).xxxx;', '  dvec4 z = dvec4(0.);', '#extension GL_X : require',
                      '  while (a0.x > 0.) { a0.x -= 1.; }', '  a0.xy = vec2(1.);'):
        try:
            web_double.translate(body.replace('}', construct + '\n}'))
        except ValueError:
            continue
        raise AssertionError(f'translated {construct!r}')


def test_sharpen_is_apache_and_imports_no_gpl_code():
    lines = browser_shaders.path('sharpen').read_text(encoding='utf-8').splitlines()
    assert lines[0] == APACHE
    for module in ('web_sharpen', 'sharpen'):
        source = (ROOT / 'luxacris' / f'{module}.py').read_text(encoding='utf-8')
        assert source.startswith(f'# {SPDX_TAG} Apache-2.0'), module
    assert _imports('web_sharpen') <= {'json', 're', '.web_glsl'}


def _sharpen_script():
    text = browser_shaders.path('sharpen').read_text(encoding='utf-8')
    passes = json.loads(re.search(r'const PASSES = (\{.*?\});\n', text).group(1))
    m = re.search(r'const BLOCK = (\[.*?\]), UNTRANSLATED = (.*?);\n', text)
    return passes, json.loads(m.group(1)), json.loads(m.group(2))


def test_the_browser_sharpen_is_the_players_sdr_pass_translated(tmp_path):
    """sharpen.js holds one module per strength of the player's (its STRENGTHS, the popup's
    choices), each the pass the player writes for an SDR output (shader_file), hooked at OUTPUT,
    translated by luxacris.web_glsl, dispatched one thread per pixel in the player's blocks."""
    from luxacris import web_sharpen
    gen = plugin_shaders.module('sharpen')
    passes, block, why = _sharpen_script()
    assert why is None
    assert list(passes) == list(gen.STRENGTHS)
    assert block == [gen.BLOCK, gen.BLOCK]
    for strength, module in passes.items():
        src, size = web_sharpen.player_pass(gen, strength)
        shipped = gen.shader_file(strength, 'sdr', tmp_path).read_text(encoding='utf-8')
        assert '//!HOOK OUTPUT\n' in shipped
        layout = f'layout(local_size_x = {gen.BLOCK}, local_size_y = {gen.BLOCK}) in;\n'
        assert src == layout + shipped.replace('void hook()', 'void main()'), strength
        assert size == (gen.BLOCK, gen.BLOCK)
        assert module == web_sharpen.PRELUDE + web_glsl.translate(src, web_sharpen.GLUE, web_sharpen.NAMES,
                                                                  web_sharpen.RESERVED), strength
    # The strengths' passes differ (each its amount), and the glue names nothing the prelude lacks.
    assert len(set(passes.values())) == len(passes)
    declared = set(re.findall(r'\b(?:struct|var(?:<[^>]*>)?|fn)\s+(\w+)', web_sharpen.PRELUDE))
    assert declared == set(web_sharpen.RESERVED) | set(web_sharpen.NAMES)


def test_a_change_to_the_players_sharpen_makes_the_browser_script_stale(monkeypatch):
    """Drift: the checked-in sharpen.js stops matching as soon as the player's Sharpen (its pass,
    a strength's parameters, its SDR thresholds) changes, until it is generated again."""
    gen = plugin_shaders.module('sharpen')
    assert 'sharpen' not in browser_shaders.stale()
    for target, name, value in ((gen.PRESETS, 'medium', dict(gen.PRESETS['medium'], amount=2.5)),
                                (gen.UNITS, 'sdr', 2.0 / 255.0)):
        with monkeypatch.context() as patch:
            patch.setitem(target, name, value)
            assert 'sharpen' in browser_shaders.stale(), name
    with monkeypatch.context() as patch:
        patch.setattr(gen, '_BODY', gen._BODY.replace('(1.0 / 16.0)', '(1.0 / 15.0)'))
        assert 'sharpen' in browser_shaders.stale()


def test_a_sharpen_pass_the_browser_glue_does_not_hold_keeps_sharpen_off(monkeypatch):
    """A pass the browser's glue was not written for, or one web_glsl cannot translate, gives a
    script without passes that keeps Sharpen off and says why (logic.js OFF 'not-translated')."""
    from luxacris import web_sharpen
    gen = plugin_shaders.module('sharpen')
    generate = gen.generate
    cases = {
        'binds HOOKED, LUMA': ('//!BIND HOOKED\n', '//!BIND HOOKED\n//!BIND LUMA\n'),
        # mpv reads a directive after leading blanks too.
        'the directive //!OFFSET': ('//!BIND HOOKED\n', '//!BIND HOOKED\n\t//!OFFSET 1 1\n'),
        # A level hidden behind a macro is read as the translation reads it, expanded.
        'a texelFetch of a level other than 0 ': ('return texelFetch(HOOKED_raw, q, 0)',
                                                  'return TF(HOOKED_raw, q, 1)'),
        # Directives that change what the pass means in mpv: when it runs, where it writes, its size.
        'the directive //!WHEN': ('//!BIND HOOKED\n', '//!BIND HOOKED\n//!WHEN OUTPUT.w 1920 >\n'),
        'the directive //!SAVE': ('//!BIND HOOKED\n', '//!BIND HOOKED\n//!SAVE SHARP\n'),
        'the directive //!HEIGHT, //!WIDTH': ('//!BIND HOOKED\n',
                                              '//!BIND HOOKED\n//!WIDTH HOOKED.w 2 *\n//!HEIGHT HOOKED.h 2 *\n'),
        'hooks MAIN, not OUTPUT alone': ('//!HOOK OUTPUT', '//!HOOK MAIN'),
        'hooks OUTPUT, MAIN, not OUTPUT alone': ('//!HOOK OUTPUT', '//!HOOK OUTPUT\n//!HOOK MAIN'),
        'a texelFetch of a level other than 0': ('return texelFetch(HOOKED_raw, q, 0)',
                                                 'return texelFetch(HOOKED_raw, q, 1)'),
        'one thread per pixel': (f'//!COMPUTE {gen.BLOCK} {gen.BLOCK} {gen.BLOCK} {gen.BLOCK}',
                                 f'//!COMPUTE {2 * gen.BLOCK} {2 * gen.BLOCK} {gen.BLOCK} {gen.BLOCK}'),
        'reads': ('return texelFetch(HOOKED_raw, q, 0)', 'return texelFetch(LUMA_raw, q, 0)'),
        'an image access': ('imageStore(out_image, p,', 'imageStore(other_image, p,'),
        'no single void hook()': ('void hook()', 'vec4 hook()'),
        'Sharpen low: ': ('float c = T(0, 0);\n', 'float c = T(0, 0);\n    while (c > 2.0) { c -= 1.0; }\n'),
    }
    for why, (old, new) in cases.items():
        def changed(*a, old=old, new=new, **k):
            text = generate(*a, **k)
            assert old in text, old
            text = text.replace(old, new)
            return text.replace('void hook()', '#define TF texelFetch\nvoid hook()') if 'TF(' in new else text
        with monkeypatch.context() as patch:
            patch.setattr(gen, 'generate', changed)
            assert why.strip() in browser_shaders.untranslated()['sharpen'], why
            assert 'sharpen' in browser_shaders.stale()
            text = web_sharpen.script(gen)
            assert 'const PASSES = {};' in text
            assert json.loads(re.search(r'UNTRANSLATED = (.*?);\n', text).group(1)) == web_sharpen.untranslated(gen)
    logic = (ROOT / 'edge-extension' / 'processing' / 'logic.js').read_text(encoding='utf-8')
    assert "'not-translated': 'Off · " in logic
    assert "return UNTRANSLATED ? 'not-translated' : null;" in web_sharpen.HOST


# The generated names are neutral (docs/dev/names.md, Shader pass names; docs/dev/browser-processing.md): every
# name in the script and its generator is a short token or one of the words below. They are WGSL
# keywords, types and builtins; JavaScript and WebGPU names; the stage interface the chain calls
# (create, encode, destroy, presets, warm) and the plane fields it passes; the preset names; and
# the licence header. A script's own name that is none of these must be a short token.
_TOKEN = re.compile(r'[A-Za-z]{1,2}\d*(_\d+)?|[A-Za-z]{1,3}\d+(_\d+)?|_[A-Za-z]{1,2}\d*')
_WGSL_WORDS = set('''
    abs all any array builtin ceil clamp compute const continue dot else floor for fn group if let
    local_invocation_id local_invocation_index max min private read read_write return select sqrt
    storage struct uniform var vec2f vec2i vec3u vec4f vec4i workgroup workgroupBarrier workgroup_id
    workgroup_size
'''.split())
_JS_WORDS = set('''
    ArrayBuffer Float32Array Int32Array Map Math Object Promise WeakMap async await clear const
    forEach fromEntries function get globalThis keys map new push set slice then
    COMPUTE COPY_DST GPUBufferUsage GPUShaderStage STORAGE UNIFORM bindGroupLayouts binding buffer
    code createBindGroup createBindGroupLayout createBuffer createComputePipelineAsync
    createPipelineLayout createShaderModule device dispatchWorkgroups entries entryPoint layout
    module pass pipelineLayout queue resource setBindGroup setPipeline size type usage visibility
    writeBuffer
'''.split())
_INTERFACE_WORDS = set('''
    LuxAcrisDeband create encode destroy presets warm components height width index label preset
    bits quality compressed PRESETS WGSL bufA bufB
    SPDX License Identifier GPL later only Copyright The Lux Acris authors
'''.split())
_SCRIPT_WORDS = _WGSL_WORDS | _JS_WORDS | _INTERFACE_WORDS
# The generator's own Python names, and the player generator's attributes it reads (kernels, TOP,
# STOP, kernels.plan, shader.resolve, shader.preset_params, PRESETS).
_GENERATOR_WORDS = set('''
    BITS HEADER HOST PRESETS STOP TOP ValueError _entry append bits dumps float gen host join json kernels load
    name names out plan preset preset_params presets range replace resolve script shader sizes str sub
    wgsl
'''.split())
# Denoise's own words besides the short tokens: WGSL, JavaScript and Python names, its interface (its reason and
# levels) and the player generator's names its generator reads.
_DENOISE_SCRIPT_WORDS = _SCRIPT_WORDS | set('''
    atomic atomicAdd atomicLoad atomicOr atomicStore bitcast bool round Error assign findIndex flatMap null replace
    throw while limits maxComputeInvocationsPerWorkgroup maxComputeWorkgroupStorageSize
    LuxAcrisDenoise available gpu video reason unsupported error too small medium strong
'''.split())
_DENOISE_GENERATOR_WORDS = _GENERATOR_WORDS | set('''
    ValueError bool code_scale dict enumerate get hex isinstance items list max next sum supported video_format zip
'''.split())


@pytest.mark.parametrize('stage, script_words, generator_words, documented', [
    ('deband', _SCRIPT_WORDS, _GENERATOR_WORDS, {'<module>', 'presets', 'script'}),
    ('denoise', _DENOISE_SCRIPT_WORDS, _DENOISE_GENERATOR_WORDS, {'<module>', 'script'})])
def test_closed_stage_names_are_neutral_tokens(stage, script_words, generator_words, documented):
    text = browser_shaders.path(stage).read_text(encoding='utf-8')
    names = set(re.findall(r'\b[A-Za-z_][A-Za-z0-9_]*\b', text))
    assert sorted(n for n in names if not _TOKEN.fullmatch(n) and n not in script_words) == []
    source = (ROOT / 'luxacris' / f'web_{stage}.py').read_text(encoding='utf-8')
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
    assert sorted(n for n in names if not _TOKEN.fullmatch(n) and n not in generator_words) == []
    # The generator's comments are its licence and lint markers; only the module and its entry points
    # carry a docstring.
    comments = [t.string for t in tokenize.generate_tokens(io.StringIO(source).readline)
                if t.type == tokenize.COMMENT]
    assert comments[:2] == ['# ' + GPL[3:], '# Copyright 2026 The Lux Acris authors']
    assert set(comments[2:]) <= {'# noqa: E731'}
    found = {getattr(n, 'name', '<module>') for n in ast.walk(tree)
             if isinstance(n, (ast.Module, ast.FunctionDef, ast.ClassDef)) and ast.get_docstring(n)}
    assert found == documented
