# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""A signed-out YouTube tab hands playback to a private copy of the player on a hidden Windows desktop."""
from contextlib import contextmanager
import json
import os
from pathlib import Path
import shutil
import sys

import pytest

from browser_extension import browser_name, extension
import headless_browser as hb
import hidden_desktop
import youtube_handoff
from luxacris import app_ids, ytdlp
from scripts import register_browser
from scripts.build_native_host import build


@contextmanager
def registered(browser, manifest):
    """Replace just the default value. Preserve an existing empty key, other values and a later registration."""
    import winreg
    name = register_browser.KEYS[browser]
    hive = winreg.HKEY_CURRENT_USER
    access = winreg.KEY_READ | winreg.KEY_SET_VALUE
    try:
        key = winreg.OpenKey(hive, name, 0, access)
        created = False
    except FileNotFoundError:
        key = winreg.CreateKeyEx(hive, name, 0, access)
        created = True
    with key:
        def current():
            try:
                return winreg.QueryValueEx(key, '')
            except FileNotFoundError:
                return None

        previous = current()
        ours = (str(manifest), winreg.REG_SZ)
        try:
            winreg.SetValueEx(key, '', 0, ours[1], ours[0])
        except OSError:
            if created and winreg.QueryInfoKey(key)[:2] == (0, 0):
                winreg.DeleteKey(hive, name)
            raise
        try:
            yield
        finally:
            if current() == ours:
                if previous is None:
                    winreg.DeleteValue(key, '')
                else:
                    winreg.SetValueEx(key, '', 0, previous[1], previous[0])
                if created and winreg.QueryInfoKey(key)[:2] == (0, 0):
                    winreg.DeleteKey(hive, name)


@contextmanager
def player_settings():
    from PySide6.QtCore import QSettings
    settings = QSettings(*app_ids.BROWSER_SCOPE)
    settings.setFallbacksEnabled(False)
    saved = {k: settings.value(k) for k in settings.allKeys()}
    assert settings.status() == QSettings.Status.NoError
    try:
        settings.clear()
        settings.setValue('volume', 0)
        settings.sync()
        assert settings.status() == QSettings.Status.NoError
        yield
    finally:
        settings.clear()
        for key, value in saved.items():
            settings.setValue(key, value)
        settings.sync()
        assert settings.status() == QSettings.Status.NoError


def player_copy(dest, browser, env):
    """The bridge name includes the install directory. No existing player can answer for the copy."""
    bundle = os.environ.get('LUXACRIS_BROWSER_BUNDLE')
    if bundle:
        shutil.copytree(Path(bundle), dest)
        manifest = dest / f'{browser}-native-host.json'
        host = json.loads(manifest.read_text(encoding='utf-8'))
        assert (dest / host['path']).resolve() == dest / 'native-host.exe'
        assert (dest / 'native-host.exe').is_file() and (dest / app_ids.CORE_EXE).is_file()
        env.pop('LUXACRIS_MPV', None)  # exercise the renderer in the bundle
        return manifest

    import _winapi
    if not Path(env.get('LUXACRIS_MPV', '')).is_file():
        pytest.skip('the checkout needs its mpv build for YouTube playback')
    if not (Path(sys.prefix) / 'Scripts' / 'pythonw.exe').is_file():
        pytest.skip('the checkout native host needs a Windows virtual environment')
    shutil.copytree(hb.ROOT / 'luxacris', dest / 'luxacris', ignore=shutil.ignore_patterns('__pycache__'))
    shutil.copytree(hb.ROOT / 'edge-extension', dest / 'edge-extension')
    _winapi.CreateJunction(sys.prefix, str(dest / '.venv'))
    host = register_browser.host_manifest(dest, browser)
    build(Path(host['path']))
    manifest = dest / f'{browser}-native-host.json'
    manifest.write_text(json.dumps(host), encoding='utf-8')
    return manifest


@pytest.mark.skipif(os.environ.get('LUXACRIS_ONLINE') != '1', reason='YouTube access needs LUXACRIS_ONLINE=1')
@pytest.mark.skipif(os.environ.get('LUXACRIS_HIDDEN_DESKTOP_TESTS') != '1',
                    reason='player playback needs LUXACRIS_HIDDEN_DESKTOP_TESTS=1')
def test_youtube_hands_playback_to_player_and_back(browser_name, extension, tmp_path):
    extractor = ytdlp.resolve('auto')
    if not extractor.path:
        pytest.skip(f'YouTube playback needs yt-dlp: {extractor.reason}')
    temp = tmp_path / 'temp'
    temp.mkdir()
    env = dict(os.environ, LOCALAPPDATA=str(tmp_path), TEMP=str(temp), TMP=str(temp),
               LUXACRIS_LOG_DIR=str(tmp_path / 'logs'), LUXACRIS_GPU_FIT_CACHE=str(tmp_path / 'fit.json'),
               LUXACRIS_YT_DLP=extractor.path, PYTHONIOENCODING='utf-8')
    runtime = ytdlp.deno()
    if runtime.path:
        env['LUXACRIS_DENO'] = runtime.path
    manifest = player_copy(tmp_path / 'app', browser_name, env)
    with registered(browser_name, manifest), player_settings():
        code, output = hidden_desktop.run(
            [sys.executable, youtube_handoff.__file__, browser_name, str(extension)],
            env=env, cwd=hb.ROOT, timeout=220)
    if code == 77:
        pytest.skip(output.strip())
    assert code == 0, output
