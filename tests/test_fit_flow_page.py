# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""docs/dev/fit-to-gpu-flow.html keeps a saved or imported state to values it makes itself: markup, objects or
arrays in any value of the state become no element and break no tab (tests/fit_flow_page.cjs, in jsdom with
Node.js; never a real browser), and a state the page made comes back unchanged."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which('node')


@pytest.mark.skipif(not NODE, reason='Node.js is not installed')
@pytest.mark.skipif(not (ROOT / 'node_modules' / 'jsdom').is_dir(), reason='jsdom is not installed (npm ci)')
def test_the_flow_page_puts_no_imported_markup_into_the_page():
    run = subprocess.run([NODE, str(ROOT / 'tests' / 'fit_flow_page.cjs')], cwd=ROOT, capture_output=True,
                         text=True, encoding='utf-8', timeout=120,
                         creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    assert run.returncode == 0, run.stderr[-2000:]
    result = json.loads(run.stdout)
    assert 'failed' not in result, result.get('failed')
    assert result['kept'], 'upgrade() changed a state the page made'
    # a saved ladder from before Denoise without Temporal shipped: at its shipped place, on (presets.promoted)
    assert result['promoted'] == {'order': True, 'on': True, 'version': 3, 'kept': True}, result['promoted']
    # a version-2 ladder's Sharpen off and mpv built-in in place of Deband: last, in that order, on (version 3)
    assert result['lastSteps'] == {'order': True, 'ids': ['sharpen_off', 'deband_builtin'], 'on': True,
                                   'version': 3}, result['lastSteps']
    # a preset saved with static blue noise (bns) reads as the players import it (presets.import_flow): Blue noise
    from luxacris import config, presets

    def imported(dither):
        data = {'kind': presets.FLOW_KIND, 'version': 1, 'presets': [{'id': 'p', 'dither': dither, 'locks': {}}]}
        post = presets.import_flow(data, {'post': {}, 'pipeline': {}}, (), (), lambda *a: {}, shown=config.shown_post)
        return post[0][0].values['post']['dither']
    assert imported(result['folded']) == imported('bns') == 'Blue noise', result['folded']
    from luxacris import quality_tiers
    assert len(result['deband']) == 60
    for api, pixels, mode, applies, before, after, stepped in result['deband']:
        renderer = 'd3d11' if api == 'd3d11' else 'vulkan'
        expected = quality_tiers.builtin_deband_estimate(before, renderer, pixels, 'Balanced')
        assert bool(before) == (mode != 'off')
        assert applies == stepped == (mode in ('detail', 'compressed') and expected < before)
        assert after == pytest.approx(expected if applies else before)
    # the page's Sharpen Auto is the player's (sharpen.auto_local), case by case
    from luxacris import sharpen
    assert len(result['sharpenAuto']) == 240
    for (quality, scale, doubled, restored, hdr), page in result['sharpenAuto']:
        assert tuple(page) == sharpen.auto_local(sharpen.Source(quality, scale, doubled, restored, hdr)), (
            quality, scale, doubled, restored, hdr, page)
    assert result['values'] > 100, result['values']          # every part of the state was filled
    assert result['imported'] == 'Imported', result['imported']
    assert result['injected'] == {}, result['injected']
    assert result['errors'] == {}, result['errors']
