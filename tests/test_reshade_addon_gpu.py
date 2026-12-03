# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Deband's ReShade add-on in ReShade, in our own off-screen Direct3D 11 and 12 test program
(scripts/reshade_harness/hooked.py, runs.py, d3d11.py, d3d12.py, standalone.py, com.py;
scripts/build_reshade_addon.py).

Builds the add-on with only the shaders this test needs, starts a separate process that loads
ReShade 6.8.0 (full add-on support) by path into itself, and checks on an 8-bit SDR swapchain, per API:
the add-on loads and reports itself on, the presented frame equals the add-on's passes run
directly (Direct3D 11) on the same input with the same frame number, on Direct3D 11 the game's
bindings are the same after a present with Deband on, and switched off it leaves the frame unchanged. And on Direct3D 12 under Windows' software rasteriser: the add-on loads, runs,
is off with its reason on 8-bit output without the dither, and unloads.

These load ReShade, which sends its own update check (a GET to api.github.com) once per process:
so they are in the integration tier, not the routine suite. ReShade 6.8.0 has no setting that turns
the check off (no such key among the ReShade.ini keys in its binary).

ReShade64.dll is not in the repository: LUXACRIS_RESHADE names it, else .tools/reshade/ReShade64.dll (ReShade
6.8.0 with add-on support, from reshade.me; bootstrap.py does not fetch it). Without it the test skips.
"""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
import build_reshade_addon as B  # noqa: E402
from luxacris import game_deband as G  # noqa: E402

pytestmark = pytest.mark.integration
RESHADE = Path(os.environ.get('LUXACRIS_RESHADE') or ROOT / '.tools' / 'reshade' / 'ReShade64.dll')
W, H = 640, 360
KEYS = ('sdr-quality-0', 'sdr-quality-1', 'sdr-quality-2', 'sdr-quality-3', 'sdr-quality-unorm')


def banded_rgba8():
    """A slow grey ramp in 1-code steps 32 px wide, and a flat block (bytes, R8G8B8A8)."""
    row = bytearray()
    for x in range(W):
        v = 100 + x // 32 if x < 480 else 180
        row += bytes((v, v, v, 255))
    return bytes(row) * H


@pytest.mark.parametrize('api', ['d3d11', 'd3d12'])
def test_addon_runs_in_reshade_and_matches_its_passes(tmp_path, api):
    if not RESHADE.is_file():
        pytest.skip(f'ReShade64.dll not found ({RESHADE}); set LUXACRIS_RESHADE')
    cache = ROOT / '.cache' / 'reshade_addon'
    dist, manifest = B.build(tmp_path / 'build', cache, package=False, keys=KEYS)
    assert manifest['shaders'] == len(KEYS)
    data = tmp_path / 'in.bin'
    data.write_bytes(banded_rgba8())
    plan = {'cache': str(cache), 'settle': 5.5, 'cases': [
        {'name': 'sdr8', 'format': 'rgba8', 'w': W, 'h': H, 'colour': 'srgb', 'signal': 'sdr', 'store': 'unorm',
         'levels': 255, 'dither': True, 'preset': 'quality', 'input': str(data),
         'checks': ['equality', 'bindings', 'off'] if api == 'd3d11' else ['equality', 'off']}]}
    (tmp_path / 'plan.json').write_text(json.dumps(plan), encoding='utf-8')
    out = tmp_path / 'out'
    r = subprocess.run([sys.executable, str(ROOT / 'scripts' / 'reshade_harness' / 'hooked.py'), '--api', api,
                        '--watchdog', '100',
                        '--reshade', str(RESHADE), '--addon', str(dist), '--base', str(tmp_path / 'reshade'),
                        '--plan', str(tmp_path / 'plan.json'), '--out', str(out)],
                       capture_output=True, text=True, timeout=120, creationflags=0x08000000)
    log = (tmp_path / 'reshade' / 'ReShade.log')
    log_text = log.read_text(encoding='utf-8', errors='replace') if log.is_file() else ''
    assert r.returncode == 0, r.stdout + r.stderr + log_text[-3000:]
    case = json.loads((out / f'hooked-{api}.json').read_text(encoding='utf-8'))['cases'][0]
    assert 'error' not in case, case['error']
    assert 'Registered add-on "Deband"' in log_text, log_text[-3000:]
    assert case['status']['status'] == 0 and case['status']['mode'] == (1 | 255 << 8), case
    assert case['changed_input'], case
    assert case['equal_to_standalone'], case
    assert case['off_unchanged'] and case['off_status'] == 1, case
    if api == 'd3d11':
        # the game's bindings on every stage, a compute UAV above Deband's and compute constant buffer 0
        # are the same after a present with Deband on
        assert case['bindings_status'] == 0 and all(case['bindings'].values()), case['bindings']


def test_addon_loads_runs_and_unloads_in_reshade(tmp_path):
    """The add-on in ReShade 6.8.0, in our own off-screen Direct3D 12 test program on Windows'
    software rasteriser (WARP: no GPU work, so it runs on any machine, under the GPU lock only because
    this file is in the integration tier: ReShade sends its own update check to api.github.com),
    on a small frame: it loads, reports itself on, turns
    itself off on 8-bit output without the dither, and unloads when the device goes. Unloading
    once hung for ever (ReShade looks a callback's add-on up by the callback's address, outside
    this module for .NET delegates), which would hang a game on exit. Pixels are checked on the GPU below."""
    if not RESHADE.is_file():
        pytest.skip(f'ReShade64.dll not found ({RESHADE}); set LUXACRIS_RESHADE')
    keys = ('sdr-quality-0', 'sdr-quality-1', 'sdr-quality-2', 'sdr-quality-3', 'sdr-quality-unorm')
    cache = ROOT / '.cache' / 'reshade_addon'
    dist, manifest = B.build(tmp_path / 'build', cache, package=False, keys=keys)
    w, h = 128, 72
    data = tmp_path / 'in.bin'
    data.write_bytes(bytes((100 + x // 8, 100 + x // 8, 100 + x // 8, 255)[i] for x in range(w) for i in range(4)) * h)
    plan = {'cache': str(cache), 'settle': 0, 'cases': [
        {'name': 'sdr8', 'format': 'rgba8', 'w': w, 'h': h, 'colour': 'srgb', 'signal': 'sdr', 'store': 'unorm',
         'levels': 255, 'dither': True, 'preset': 'quality', 'input': str(data), 'checks': []},
        {'name': 'plain', 'format': 'rgba8', 'w': w, 'h': h, 'colour': 'srgb', 'dither': False, 'input': str(data),
         'checks': []}]}
    (tmp_path / 'plan.json').write_text(json.dumps(plan), encoding='utf-8')
    env = dict(os.environ, LUXACRIS_D3D_WARP='1')
    r = subprocess.run([sys.executable, str(ROOT / 'scripts' / 'reshade_harness' / 'hooked.py'), '--api', 'd3d12',
                        '--watchdog', '80', '--reshade', str(RESHADE), '--addon', str(dist),
                        '--base', str(tmp_path / 'reshade'), '--plan', str(tmp_path / 'plan.json'),
                        '--out', str(tmp_path / 'out')],
                       capture_output=True, text=True, timeout=90, env=env, creationflags=0x08000000)
    log = (tmp_path / 'reshade' / 'ReShade.log').read_text(encoding='utf-8', errors='replace')
    assert r.returncode == 0 and 'results written' in r.stdout, r.stdout + r.stderr + log[-2000:]
    for line in (f'Registered add-on "Deband" v{G.VERSION}.0', f'[Deband] Deband {G.VERSION} loaded: {len(keys)} shaders.',
                 f'[Deband] On: {w} x {h}, 8-bit SDR, Detail-preserving.', 'Unregistered add-on "Deband".'):
        assert line in log, (line, log[-2000:])
    assert 'was not unregistered' not in log
    case, plain = json.loads((tmp_path / 'out' / 'hooked-d3d12.json').read_text(encoding='utf-8'))['cases']
    assert 'error' not in case, case['error']
    assert case['status']['status'] == 0 and case['status']['mode'] == (1 | 255 << 8), case
    # 8-bit output without the dither: off, with its reason (the bands would stay; measured)
    assert plain['status']['status'] == 10, plain
    assert '[Deband] Off: on 8-bit output Deband needs "Dither the output"' in log
