# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""A signed-out YouTube tab hands playback to a private copy of the player on a hidden Windows desktop."""
import json
import os
from pathlib import Path
import shutil
import sys

import pytest

from browser_extension import browser_build, browser_name, browser_root, extension, host_registration
import headless_browser as hb
import hidden_desktop
import youtube_audio_handoff
import youtube_caption_handoff
import youtube_follow
import youtube_handoff
from luxacris import ytdlp
from luxacris.settings_check import ini_store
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


def player_copy(dest, browser, bundle):
    """The bridge name includes the app directory. Only the private copy can answer."""
    manifest = dest / f'{browser}-native-host.json'
    if bundle is not None:
        shutil.copytree(bundle, dest)
        host = json.loads(manifest.read_text(encoding='utf-8'))
        assert host['path'] == 'native-host.exe' and (dest / host['path']).is_file(), host
        return manifest

    import _winapi
    if not Path(os.environ.get('LUXACRIS_MPV', '')).is_file():
        pytest.skip('the checkout needs its mpv build for YouTube playback')
    if not (Path(sys.prefix) / 'Scripts' / 'pythonw.exe').is_file():
        pytest.skip('the checkout native host needs a Windows virtual environment')
    shutil.copytree(hb.ROOT / 'luxacris', dest / 'luxacris', ignore=shutil.ignore_patterns('__pycache__'))
    shutil.copytree(hb.ROOT / 'edge-extension', dest / 'edge-extension')
    _winapi.CreateJunction(sys.prefix, str(dest / '.venv'))
    host = register_browser.host_manifest(dest, browser)
    build(Path(host['path']))
    manifest.write_text(json.dumps(host), encoding='utf-8')
    return manifest


ONLINE = [pytest.mark.skipif(os.environ.get('LUXACRIS_ONLINE') != '1', reason='YouTube access needs LUXACRIS_ONLINE=1'),
          pytest.mark.skipif(os.environ.get('LUXACRIS_HIDDEN_DESKTOP_TESTS') != '1',
                             reason='player playback needs LUXACRIS_HIDDEN_DESKTOP_TESTS=1')]


@pytest.mark.parametrize(('child', 'args'), [
    pytest.param(youtube_handoff, (), id='handoff', marks=ONLINE),
    pytest.param(youtube_audio_handoff, (), id='audio track', marks=ONLINE),
    pytest.param(youtube_caption_handoff, (), id='caption size', marks=ONLINE),
    *[pytest.param(youtube_follow, (case, location), id=f'follow {case} {location}', marks=ONLINE)
      for case in youtube_follow.CASES for location in youtube_follow.LOCATIONS]])
def test_youtube_plays_in_the_desktop_player(child, args, browser_name, browser_root, extension, browser_build):
    extractor = ytdlp.resolve('auto', downloaded=False)
    if not extractor.path:
        pytest.skip(f'YouTube playback needs yt-dlp: {extractor.reason}')
    root = browser_root
    env = dict(os.environ, LOCALAPPDATA=str(root), TEMP=str(root), TMP=str(root),
               XDG_CACHE_HOME=str(root / 'cache'), DENO_DIR=str(root / 'deno'),
               LUXACRIS_LOG_DIR=str(root / 'logs'), LUXACRIS_GPU_FIT_CACHE=str(root / 'fit.json'),
               LUXACRIS_OVERLAY_LOG=str(root / 'overlay.log'), LUXACRIS_DISPLAY_MARKER=str(root / 'display.json'),
               LUXACRIS_HDR_MARKER=str(root / 'hdr.json'), LUXACRIS_YT_DLP=extractor.path, PYTHONIOENCODING='utf-8')
    runtime = ytdlp.deno(downloaded=False)
    if runtime.path:
        env['LUXACRIS_DENO'] = runtime.path
    settings = root / 'settings'
    settings.mkdir()
    env['LUXACRIS_TEST_SETTINGS_DIR'] = str(settings)
    _, bundle = browser_build
    if bundle is not None:
        env.pop('LUXACRIS_MPV', None)     # exercise this bundle's own mpv
    (settings / 'BrowserPlayer.ini').write_text(
        '[General]\nvolume=0\n\n[display]\nrefresh_match=off\nhdr_switch=off\n', encoding='utf-8')
    (settings / 'Maintenance.ini').write_text(
        '[General]\nupdateMpv=false\nupdateExtractor=false\ncheckReleases=false\n', encoding='utf-8')
    manifest = player_copy(root / 'app', browser_name, bundle)
    register_copy(root, browser_name, extension, manifest)
    code, output = hidden_desktop.run(
        [sys.executable, child.__file__, browser_name, str(extension), str(root), *args],
        env=env, cwd=hb.ROOT, timeout=child.TIMEOUT)
    print(output)     # what the child saw (-rA shows it)
    if code == 77:
        pytest.skip(output.strip())
    assert code == 0, output
    seeded = {'volume', 'display/refresh_match', 'display/hdr_switch'}
    assert set(ini_store(settings / 'BrowserPlayer.ini').allKeys()) - seeded, 'Player did not write BrowserPlayer.ini'
