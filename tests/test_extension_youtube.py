# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""A signed-out YouTube tab hands playback to a private copy of the player on a hidden Windows desktop."""
import json
import os
from pathlib import Path
import shutil
import sys

import pytest

from browser_extension import browser_name, browser_root, extension, host_registration
import headless_browser as hb
import hidden_desktop
import youtube_handoff
from luxacris import ytdlp
from scripts import register_browser
from scripts.build_native_host import build


def register_copy(root, browser, extension, manifest):
    import winreg
    name, key_name, expected = host_registration(root, browser)
    assert manifest == expected
    host = json.loads(manifest.read_text(encoding='utf-8'))
    assert host['name'] == register_browser.NAME, host
    worker = extension / 'background.js'
    original = worker.read_bytes()
    declaration = f'const HOST = "{host["name"]}";'.encode()
    assert original.count(declaration) == 1, 'Expected one native host declaration in the unpacked worker'
    worker.write_bytes(original.replace(declaration, f'const HOST = "{name}";'.encode()))
    host['name'] = name
    manifest.write_text(json.dumps(host), encoding='utf-8')
    try:
        existing = winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_name)
    except FileNotFoundError:
        pass
    else:
        existing.Close()
        raise FileExistsError(key_name)
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, key_name) as key:
        winreg.SetValueEx(key, '', 0, winreg.REG_SZ, str(manifest))


def private_scopes(dest):
    """Give the checkout copy's QSettings constructors file destinations before any player module loads."""
    scopes = dest / 'luxacris' / 'app_ids.py'
    with scopes.open('a', encoding='utf-8') as source:
        source.write("""\nfrom PySide6.QtCore import QSettings
def _private(scope):
    return str(Path(__file__).resolve().parents[2] / (scope[1] + '.ini')), QSettings.Format.IniFormat
BROWSER_SCOPE = _private(BROWSER_SCOPE)
LOCAL_SCOPE = _private(LOCAL_SCOPE)
MAINTENANCE_SCOPE = _private(MAINTENANCE_SCOPE)
PRESETS_SCOPE = _private(PRESETS_SCOPE)
YOUR_SHADERS_SCOPE = _private(YOUR_SHADERS_SCOPE)
""")


def player_copy(dest, browser, env):
    """The bridge name includes the install directory. No existing player can answer for the copy."""
    bundle = os.environ.get('LUXACRIS_BROWSER_BUNDLE')
    if bundle:
        assert Path(bundle).is_dir(), f'LUXACRIS_BROWSER_BUNDLE={bundle}'
        # A core that only supports native Windows settings would open the installed player's store.
        pytest.fail(f'LUXACRIS_BROWSER_BUNDLE={bundle}: this frozen player needs a private settings destination')

    import _winapi
    if not Path(env.get('LUXACRIS_MPV', '')).is_file():
        pytest.skip('the checkout needs its mpv build for YouTube playback')
    if not (Path(sys.prefix) / 'Scripts' / 'pythonw.exe').is_file():
        pytest.skip('the checkout native host needs a Windows virtual environment')
    shutil.copytree(hb.ROOT / 'luxacris', dest / 'luxacris', ignore=shutil.ignore_patterns('__pycache__'))
    shutil.copytree(hb.ROOT / 'edge-extension', dest / 'edge-extension')
    private_scopes(dest)
    _winapi.CreateJunction(sys.prefix, str(dest / '.venv'))
    host = register_browser.host_manifest(dest, browser)
    build(Path(host['path']))
    manifest = dest / f'{browser}-native-host.json'
    manifest.write_text(json.dumps(host), encoding='utf-8')
    return manifest


@pytest.mark.skipif(os.environ.get('LUXACRIS_ONLINE') != '1', reason='YouTube access needs LUXACRIS_ONLINE=1')
@pytest.mark.skipif(os.environ.get('LUXACRIS_HIDDEN_DESKTOP_TESTS') != '1',
                    reason='player playback needs LUXACRIS_HIDDEN_DESKTOP_TESTS=1')
def test_youtube_hands_playback_to_player_and_back(browser_name, browser_root, extension):
    extractor = ytdlp.resolve('auto', downloaded=False)
    if not extractor.path:
        pytest.skip(f'YouTube playback needs yt-dlp: {extractor.reason}')
    root = browser_root
    env = dict(os.environ, LOCALAPPDATA=str(root), TEMP=str(root), TMP=str(root),
               LUXACRIS_LOG_DIR=str(root / 'logs'), LUXACRIS_GPU_FIT_CACHE=str(root / 'fit.json'),
               LUXACRIS_OVERLAY_LOG=str(root / 'overlay.log'), LUXACRIS_DISPLAY_MARKER=str(root / 'display.json'),
               LUXACRIS_HDR_MARKER=str(root / 'hdr.json'), LUXACRIS_YT_DLP=extractor.path, PYTHONIOENCODING='utf-8')
    runtime = ytdlp.deno(downloaded=False)
    if runtime.path:
        env['LUXACRIS_DENO'] = runtime.path
    (root / 'BrowserPlayer.ini').write_text('[General]\nvolume=0\n', encoding='utf-8')
    manifest = player_copy(root / 'app', browser_name, env)
    register_copy(root, browser_name, extension, manifest)
    code, output = hidden_desktop.run(
        [sys.executable, youtube_handoff.__file__, browser_name, str(extension), str(root)],
        env=env, cwd=hb.ROOT, timeout=220)
    if code == 77:
        pytest.skip(output.strip())
    if code:
        startup = root / 'logs' / 'startup-error.txt'
        if startup.is_file():
            output += '\n' + startup.read_text(encoding='utf-8-sig', errors='replace')
    assert code == 0, output
