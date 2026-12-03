# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""What the players import before their first frame: never the modules only an address, an update check or a
disc's title needs (NOT_AT_START). With them the local player's imports took tens of ms longer: urllib.request
and http.client bring email and ssl, the DASH and disc-title readers xml.etree. Each is imported where it is
used (manifests, component_updates, local_disc).

Each player is checked in a fresh interpreter: its module imported, then its window made (not shown; mpv is not
started; the files under a scratch folder, scripts/probe_env.py) and, for the local player, a file opened."""
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
# Not loaded by a player's start: (module, what imports it when it is needed)
NOT_AT_START = {
    'urllib.request': 'manifests.fetch, component_updates.fetch',
    'http.client': 'manifests.fetch (and urllib.request)',
    'email': 'http.client',
    'ssl': 'urllib.request, http.client',
    'xml.etree.ElementTree': 'manifests.parse_dash, local_disc (a disc title)',
}

CHILD = r'''
import json, os, sys
from pathlib import Path
root, which, scratch = Path(sys.argv[1]), sys.argv[2], Path(sys.argv[3])
sys.path.insert(0, str(root))
sys.path.insert(0, str(root / 'scripts'))
before = set(sys.modules)
if which == 'local':
    from luxacris.local_app import LocalPlayerWindow
else:
    from luxacris.app import PlayerWindow
imported = sorted(set(sys.modules) - before)
import probe_env
probe_env.isolate(scratch)
from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication
from luxacris.backend import MpvBackend
MpvBackend.start = lambda *a, **k: None
MpvBackend.set = lambda *a, **k: None
MpvBackend.command = lambda *a, **k: None
app = QApplication([sys.argv[0]])
settings = QSettings(str(scratch / 'player.ini'), QSettings.Format.IniFormat)
if which == 'local':
    from luxacris.local_library import Library
    window = LocalPlayerWindow(settings=settings, library=Library(scratch / 'library.json'))
    video = scratch / 'video.mkv'
    video.write_bytes(b'')
    window.open_paths([str(video)])
else:
    window = PlayerWindow(settings=settings)
app.processEvents()
made = sorted(set(sys.modules) - before)
print(json.dumps({'imported': imported, 'made': made}), flush=True)   # os._exit drops what is buffered
os._exit(0)     # no teardown: nothing ran that needs one
'''


def started(which, scratch):
    """The modules the player's import and its window loaded (not loaded before them)."""
    env = {k: v for k, v in os.environ.items() if not k.startswith('PYTEST_')}
    out = subprocess.run([sys.executable, '-c', CHILD, str(ROOT), which, str(scratch)], capture_output=True,
                         text=True, timeout=120, cwd=ROOT, env=env, creationflags=0x08000000)
    assert out.returncode == 0, out.stderr[-3000:]
    return json.loads(out.stdout.strip().splitlines()[-1])


@pytest.mark.parametrize('which', ['local', 'web'])
def test_a_player_starts_without_the_modules_only_an_address_or_a_disc_needs(which, tmp_path):
    loaded = started(which, tmp_path)
    for stage in ('imported', 'made'):
        found = {m for m in loaded[stage] if any(m == n or m.startswith(n + '.') for n in NOT_AT_START)}
        assert not found, f'{which} player, {stage}: {sorted(found)} loaded before the first frame ({NOT_AT_START})'
    # the check sees what it guards: the modules that do load are listed
    assert 'luxacris.backend' in loaded['imported'] and 'luxacris.user_shader_player' in loaded['imported']
