# SPDX-License-Identifier: GPL-3.0-only
# Copyright 2026 The Lux Acris authors
"""Our own off-screen Direct3D test program with ReShade and the Deband add-on loaded into it.

Run as a separate process (ReShade must load before d3d11.dll / d3d12.dll / dxgi.dll):

  hooked.py --api d3d11|d3d12 --reshade ReShade64.dll --addon DIR --base DIR --plan plan.json --out DIR

ReShade is loaded into this process only, by path, with RESHADE_BASE_PATH_OVERRIDE pointing at a
scratch folder (its ReShade.ini loads add-ons from --addon, skips the tutorial and keeps the
input hook off). Nothing is injected into any other process. The window is created at
-10000,-10000 and never activated. The add-on's test interface (LUXACRIS_DEBAND_PROBE, a named
memory mapping) switches it on and off and reports its status and timings.

plan.json: {"cases": [...], "settle": s}: each case's keys and checks are the ones runs.py writes and reads.
The inputs are raw RGBA bytes; the pictures come back as .bin files in DIR, with DIR/hooked-<api>.json.
"""
import argparse
import ctypes
import faulthandler
import json
import mmap
import os
import struct
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
FORMATS = {   # name: (DXGI format, bytes per pixel)
    'rgba8': (28, 4), 'bgra8': (87, 4), 'rgb10a2': (24, 4), 'rgba16f': (10, 8), 'r11g11b10f': (26, 4),
    'rgba8srgb': (29, 4)}
COLOUR = {'srgb': 0, 'scrgb': 1, 'hdr10': 12}
PROBE_INTS = 64


class Probe:
    """The add-on's test interface: a named mapping of 64 ints (games/reshade/addon.cs)."""

    def __init__(self):
        self.name = f'luxacris-deband-probe-{os.getpid()}'
        self.m = mmap.mmap(-1, PROBE_INTS * 4, tagname=self.name)
        self.m[:] = struct.pack('<64i', *([-1, -1, -1] + [0] * 61))

    def i(self, k):
        return struct.unpack_from('<i', self.m, k * 4)[0]

    def q(self, k):
        return struct.unpack_from('<q', self.m, k * 4)[0]

    def set(self, k, v):
        struct.pack_into('<i', self.m, k * 4, v)

    def zero(self, *ks):
        for k in ks:
            struct.pack_into('<q', self.m, k * 4, 0)

    def snapshot(self):
        return {'frames': self.q(4), 'status': self.i(6), 'mode': self.i(7), 'gpu_ns_last': self.q(8),
                'cpu_ns_last': self.q(10), 'gpu_ns_sum': self.q(12), 'gpu_samples': self.q(14),
                'cpu_ns_sum': self.q(16), 'pipeline_ns': self.q(18), 'frame_no': self.i(20)}


def write_ini(base, addon_dir):
    base.mkdir(parents=True, exist_ok=True)
    (base / 'ReShade.ini').write_text('\n'.join([
        '[ADDON]', f'AddonPath={addon_dir}', '',
        '[GENERAL]', 'NoReloadOnInit=0', f'EffectSearchPaths={base / "none"}', f'TextureSearchPaths={base / "none"}',
        f'PresetPath={base / "ReShadePreset.ini"}', '',
        '[OVERLAY]', 'TutorialProgress=4', 'ShowFPS=0', 'ShowClock=0', 'ShowFrameTime=0', '',
        '[INSTALL]', 'Logging=1', '']), encoding='utf-8')


def load_reshade(dll, base, addon_dir):
    write_ini(base, addon_dir)
    os.environ['RESHADE_BASE_PATH_OVERRIDE'] = str(base)
    os.environ['RESHADE_DISABLE_INPUT_HOOK'] = '1'
    return ctypes.WinDLL(str(dll))


def main():
    sys.path.insert(0, str(HERE.parent))
    ap = argparse.ArgumentParser()
    ap.add_argument('--api', choices=('d3d11', 'd3d12'), required=True)
    ap.add_argument('--reshade', type=Path, required=True)
    ap.add_argument('--addon', type=Path, required=True)
    ap.add_argument('--base', type=Path, required=True)
    ap.add_argument('--plan', type=Path, required=True)
    ap.add_argument('--out', type=Path, required=True)
    ap.add_argument('--watchdog', type=float, default=540, help='seconds before the process dumps its stacks and exits')
    a = ap.parse_args()
    faulthandler.enable()
    faulthandler.dump_traceback_later(a.watchdog, exit=True)   # never hold the GPU lock when stuck
    probe = Probe()
    os.environ['LUXACRIS_DEBAND_PROBE'] = probe.name
    load_reshade(a.reshade, a.base, a.addon)
    sys.path.insert(0, str(ROOT))
    sys.path.insert(0, str(ROOT / 'scripts'))
    from reshade_harness import runs   # imports d3d11.dll / d3d12.dll only now
    plan = json.loads(a.plan.read_text(encoding='utf-8'))
    a.out.mkdir(parents=True, exist_ok=True)
    results = runs.run(a.api, plan, probe, a.out)
    (a.out / f'hooked-{a.api}.json').write_text(json.dumps(results, indent=1), encoding='utf-8')
    print('results written', flush=True)
    sys.stdout.flush()
    os._exit(0)     # skip interpreter teardown: ReShade unloads the add-on when its last device goes


if __name__ == '__main__':
    main()
