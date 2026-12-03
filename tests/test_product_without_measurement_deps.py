# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Shipping code never needs the optional measurement deps (numpy, scipy, torch, ...).

The routine session can see them: they come from the torch Python (LUXACRIS_TORCH_PY), and a test
that imports a measurement helper adds its site-packages to sys.path. So
every luxacris module is imported here in a child interpreter where those packages cannot be found
(LUXACRIS_TORCH_PY=none, and an import hook that refuses them). A module that needs one fails the test.
"""
import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
# The optional measurement deps (the torch Python's packages, by import name): hidden from every luxacris
# import here.
MEASUREMENT_DEPS = ('numpy', 'scipy', 'torch', 'PIL', 'moderngl', 'glcontext', 'imageio_ffmpeg', 'colour')

HARNESS = r'''
import importlib, importlib.abc, json, pkgutil, sys, traceback
BLOCKED = set(sys.argv[1].split(','))


class Refuse(importlib.abc.MetaPathFinder):
    def find_spec(self, name, path=None, target=None):
        if name.split('.')[0] in BLOCKED:
            raise ModuleNotFoundError(f'measurement dep {name} is hidden in this check', name=name)
        return None


sys.meta_path.insert(0, Refuse())
sys.path.insert(0, sys.argv[2])
import luxacris
out = {}
for m in pkgutil.walk_packages(luxacris.__path__, 'luxacris.'):
    if m.name.rsplit('.', 1)[-1] == '__main__':
        continue
    try:
        importlib.import_module(m.name)
        out[m.name] = 'ok'
    except BaseException as e:
        out[m.name] = f'{type(e).__name__}: {e}'
out['_loaded'] = sorted(k for k in sys.modules if k.split('.')[0] in BLOCKED)
print('RESULT ' + json.dumps(out))
'''


def test_every_luxacris_module_imports_without_the_measurement_deps():
    env = {k: v for k, v in os.environ.items() if k not in ('PYTHONPATH', 'PYTHONHOME')}
    env['LUXACRIS_TORCH_PY'] = 'none'
    r = subprocess.run([sys.executable, '-c', HARNESS, ','.join(MEASUREMENT_DEPS), str(ROOT)],
                       capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=300, env=env,
                       cwd=str(ROOT), stdin=subprocess.DEVNULL, creationflags=0x08000000)
    line = next((l for l in r.stdout.splitlines() if l.startswith('RESULT ')), None)
    assert line, f'harness gave no result (exit {r.returncode}): {r.stderr[-2000:]}'
    out = json.loads(line[len('RESULT '):])
    loaded = out.pop('_loaded')
    assert len(out) > 30, out                       # the walk found the package
    bad = {m: v for m, v in out.items() if v != 'ok'}
    assert not bad, f'luxacris modules that need a measurement dep or fail to import: {bad}'
    assert not loaded, loaded
