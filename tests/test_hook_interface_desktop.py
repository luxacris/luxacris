# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""The hook-interface header never reaches a GPU program (docs/plugins/hook-interface.md, "What a
header change costs"): real mpv renders the same passes under the header shaders had in earlier
builds and under today's into one fresh shader cache, and today's adds no compiled object; a
comment inside a pass, the control, adds one. On Vulkan and Direct3D 11, on a hidden Win32 desktop
(LUXACRIS_HIDDEN_DESKTOP_TESTS=1, Windows): no window reaches the user's desktop."""
import os
import sys
from pathlib import Path

import pytest

from luxacris import sharpen
from luxacris.config import executable
from luxacris.pmp_deband import shader as pmp
from luxacris.shader_write import passes
from test_gear_toggle import HIDDEN_DESKTOP

pytestmark = pytest.mark.skipif(not HIDDEN_DESKTOP or os.name != 'nt',
                                reason='Opt-in: LUXACRIS_HIDDEN_DESKTOP_TESTS=1 (Windows)')


def shaders(folder):
    """{kind: path} of one plugin's passes: 'old' header, today's 'new' one, and the 'control'."""
    new = {'sharpen': sharpen.generate(trc='sdr', name='medium', **sharpen.preset('medium')),
           'deband': pmp.generate(1920, 1080, 8, preset='quality')}
    old = {'sharpen': sharpen.LICENCE, 'deband': f'{pmp.TITLE}\n{pmp.LICENCE}\n// Version {pmp.VERSION}\n\n'}
    out = {}
    for plugin, text in new.items():
        body = passes(text)
        lines = body.split('\n')
        hook = next(i for i, line in enumerate(lines) if line.startswith('//!HOOK'))
        first = next(i for i in range(hook, len(lines)) if not lines[i].startswith('//!'))     # the first pass's code
        control = '\n'.join(lines[:first] + ['// a comment inside the first pass'] + lines[first:])
        for kind, content in (('old', old[plugin] + body), ('new', text), ('control', old[plugin] + control)):
            path = folder / f'{plugin}-{kind}.glsl'
            path.write_text(content, encoding='utf-8', newline='\n')
            out[plugin, kind] = path
    return out


def objects(folder):
    return {entry.name for entry in os.scandir(folder) if entry.name.startswith('shader_')}


@pytest.mark.parametrize('api', ['vulkan', 'd3d11'])
@pytest.mark.parametrize('plugin', ['sharpen', 'deband'])
def test_the_header_compiles_nothing_new(api, plugin, tmp_path):
    sys.path.insert(0, str(Path(__file__).parent))
    from hidden_desktop import run
    mpv = executable('mpv')
    if not mpv:
        pytest.skip('mpv is not installed (run setup.ps1)')
    files = shaders(tmp_path)
    cache = tmp_path / 'cache'
    cache.mkdir()
    added = {}
    for kind in ('old', 'new', 'control'):
        before = objects(cache)
        status, output = run([str(mpv), '--no-config', '--load-scripts=no', '--vo=gpu-next', f'--gpu-api={api}',
                              '--hwdec=no', f'--gpu-shader-cache-dir={cache}', f'--glsl-shaders={files[plugin, kind]}',
                              '--mute=yes', '--force-window=yes', '--frames=6', '--msg-level=all=warn',
                              'av://lavfi:testsrc2=s=1920x1080:r=24,format=yuv420p'], timeout=300)
        assert status == 0, output[-3000:]
        added[kind] = len(objects(cache) - before)
    assert added['old'] > 0, added                  # the cache works here at all
    assert added['new'] == 0, added                 # today's header: every program served from the cache
    assert added['control'] >= 1, added             # a change inside a pass is a new program
