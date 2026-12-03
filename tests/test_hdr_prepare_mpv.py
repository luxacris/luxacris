# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""The preparation's libplacebo passes for an HDR10 video on a PQ output (gpu_prepare.plan, design 11.22), in a
real mpv. Run with LUXACRIS_INTEGRATION=1 on Windows.

On the player's build (libplacebo-0002) the output pass of a PQ video on a PQ output has two forms: a scene at
or below the display's peak passes untouched, a brighter one has its tones mapped. The preparation's two
HDR10 jobs (picture-hdr10-*, from a mid-grey clip, and picture-hdr10-*-above-peak, from a clip at 10 000 nits)
prepare both, so a film's first bright scene compiles nothing. Here both jobs run in a private shader cache
with a PQ target of 600 nits, then a clip of one dim second and one bright second (a block at 1000 nits)
plays with the same options; mpv's log says what libplacebo compiled. Windows stay off-screen and never take
focus.
"""
import json
import os
import re
import time
from dataclasses import replace
from pathlib import Path

import pytest

from mpv_log import log_through
from luxacris.display_output import PEAK_PERCENTILE
from test_display_output_mpv import player  # noqa: F401 (the fixture)
from test_hdr_black_mpv import keeps_source_black, pq_code

pytestmark = [pytest.mark.skipif(os.name != 'nt', reason='Requires Windows GPU desktop and mpv'),
              pytest.mark.integration]

W, H = 320, 180
WINDOW = (480, 270)                # enlarged, as a 1080p video on a 4K screen
TARGET = ('--target-colorspace-hint=no', '--target-trc=pq', '--target-prim=bt.2020', '--target-peak=600',
          '--target-contrast=inf', '--tone-mapping=auto', '--hdr-compute-peak=auto', f'--hdr-peak-percentile={PEAK_PERCENTILE}',
          '--hdr-contrast-recovery=0')
# libplacebo's "Spent X ms <what>" lines that are a program being made (not a buffer being allocated)
SPENT = re.compile(r'^\[\s*([\d.]+)\].*Spent ([\d.]+) ms (translating|compiling|creating pipeline)')
MARK = re.compile(r'^\[\s*([\d.]+)\].*\] HDRPREPARE (\w+)$')


def write_source(path):
    """One dim second (a ramp to 300 nits) and one bright one (its right half at 1000 nits), 10-bit Y4M."""
    def code(nits):
        return 64 + round(876 * pq_code(nits))
    ramp = [code(0.1 * (3000 ** (x / (W - 1)))) for x in range(W)]
    dim = b''.join(v.to_bytes(2, 'little') for v in ramp)
    bright = b''.join((code(1000) if x >= W // 2 else v).to_bytes(2, 'little') for x, v in enumerate(ramp))
    chroma = (512).to_bytes(2, 'little') * (W * H // 2)
    with path.open('wb') as out:
        out.write(f'YUV4MPEG2 W{W} H{H} F24:1 Ip A1:1 C420p10 XYSCSS=420P10\n'.encode())
        for i in range(48):
            out.write(b'FRAME\n' + (dim if i < 24 else bright) * H + chroma)


def picture_jobs(api):
    """The plan's HDR10 jobs for libplacebo's own passes at 1080p on an HDR desktop, at this test's clip size and
    window (an enlarged picture compiles one set of programs whatever the ratio: 11.22)."""
    from luxacris import gpu_prepare
    items = {item.key: item for item in gpu_prepare.plan(gpu_prepare.Context(api, WINDOW, hdr_display=True))}
    return [(replace(items[key].job[0], width=W, height=H), items[key].job[1])
            for key in ('picture-hdr10-1080p', 'picture-hdr10-1080p-above-peak')]


def warm(jobs, arguments, cache, shaders):
    """Run the jobs with the real warm-up, one after another; the seconds each took."""
    from PySide6.QtWidgets import QApplication, QWidget
    from conftest import background_window
    from luxacris import shader_warmup
    app = QApplication.instance() or QApplication([])
    host = QWidget()
    background_window(host)
    host.resize(*WINDOW)
    host.show()
    w = shader_warmup.RcaWarmup(host, cache=cache, shaders=shaders, arguments=lambda: tuple(arguments))
    results, seconds = [], []
    w.done.connect(lambda job, ok, why: results.append((job, ok, why)))
    try:
        for job in jobs:
            start = time.monotonic()
            w.request(job, prewarm=())
            while len(results) <= len(seconds) and time.monotonic() - start < shader_warmup.TIMEOUT:
                app.processEvents()
                time.sleep(0.01)
            seconds.append(round(time.monotonic() - start, 2))
        assert results == [(job, True, '') for job in jobs], results
    finally:
        w.stop()
        host.close()
        app.processEvents()
    return seconds


def play(player, clip, arguments, convert, log):
    """Play the dim second, then the bright one; libplacebo's compile milliseconds in each (from the dim
    second's first frames on)."""
    player.start(clip, [*arguments, '--pause', '--hwdec=no', f'--vf=format={convert}', f'--log-file={log}'])
    r = player.reply
    assert r('seek', '0', 'absolute+exact').get('error') == 'success'
    player.settle(1.0)
    r('print-text', 'HDRPREPARE dim')
    r('set_property', 'pause', 'no')
    tone = set()

    def until(seconds):
        while float(player.query('time-pos') or 0) < seconds:
            fresh = (player.query('vo-passes') or {}).get('fresh', [])
            tone.update('tone map' in p.get('desc', '') for p in fresh)
            player.settle(0.05)
    until(0.8)
    r('print-text', 'HDRPREPARE bright')
    until(1.8)
    r('set_property', 'pause', 'yes')
    r('print-text', 'HDRPREPARE end')
    text = log_through(log, 'HDRPREPARE end', player.wait)
    marks, spent = {}, []
    for line in text.splitlines():
        if m := MARK.match(line):
            marks[m.group(2)] = float(m.group(1))
        if s := SPENT.match(line):
            spent.append((float(s.group(1)), float(s.group(2))))

    missing = {'dim', 'bright', 'end'} - marks.keys()
    assert not missing, f'{log}: missing HDRPREPARE markers {sorted(missing)}'

    def ms(start, end):
        return round(sum(t for at, t in spent if marks[start] <= at < marks[end]), 1)
    return {'dim_ms': ms('dim', 'bright'), 'bright_ms': ms('bright', 'end'), 'tone_mapped': True in tone,
            'start_ms': round(sum(t for at, t in spent if at < marks['dim']), 1)}


@pytest.mark.serial                     # times compiles beside other real-GPU tests
@pytest.mark.parametrize('jobs', ['both', 'grey only'])
@pytest.mark.parametrize('api', ['vulkan', 'd3d11'])
def test_a_first_bright_hdr10_scene_on_a_pq_output_compiles_nothing(api, jobs, player, tmp_path, monkeypatch):
    """Both jobs prepared, the bright scene compiles nothing; from the grey clip alone (the plan before the
    second job) it compiles its form at its first frame, on the player's build only."""
    import luxacris.backend
    from luxacris import shader_warmup
    if jobs == 'grey only' and not keeps_source_black():
        pytest.skip('without libplacebo-0002 every scene is mapped: one form')
    raw = tmp_path / 'scenes.y4m'
    write_source(raw)
    arguments = (*TARGET, f'--gpu-api={api}')
    plain, above = picture_jobs(api)
    convert = ':'.join(f'{shader_warmup.VF_NAMES.get(k, k)}={v:g}' if isinstance(v, float)
                       else f'{shader_warmup.VF_NAMES.get(k, k)}={v}' for k, v in plain[1])
    monkeypatch.setattr(luxacris.backend, 'GPU_SHADER_CACHE', tmp_path / 'gpu')
    out = {'api': api, 'jobs': jobs, 'mpv': os.environ.get('LUXACRIS_MPV', ''),
           'warm_s': warm([plain, above] if jobs == 'both' else [plain], arguments, tmp_path / 'gpu',
                          tmp_path / 'shaders')}
    out.update(play(player, raw, arguments, convert, tmp_path / 'mpv.log'))
    print(json.dumps(out))
    assert out['tone_mapped'], out             # the bright second was mapped
    if jobs == 'both':
        # nothing compiled: Vulkan still makes each pipeline from the cache (0.2-0.3 ms, measured)
        assert out['dim_ms'] < 2 and out['bright_ms'] < 2, out
    else:
        assert out['bright_ms'] > 20, out          # 57 ms on Vulkan, 80 ms on Direct3D 11 (measured)
