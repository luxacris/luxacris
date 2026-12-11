# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Ownership of the installed-extension check's temporary browser and native connection."""
from contextlib import nullcontext
import json
import os
import shutil
from pathlib import Path
import subprocess
import sys
import uuid

import pytest

import browser_extension as be
from scripts import register_browser
import test_extension_youtube as yt

pytestmark = pytest.mark.skipif(os.name != 'nt', reason='the Chromium extension checks use Windows DevTools pipes')


@pytest.mark.parametrize('replaced', [False, True])
def test_abandoned_connection_is_reaped_without_touching_a_live_run(tmp_path, monkeypatch, replaced):
    import _winapi
    import winreg
    store = tmp_path / 'store'
    store.mkdir()
    base = tmp_path / 'sessions'
    _winapi.CreateJunction(str(store), str(base))
    # Even a regression in the host-name substitution can only touch these test keys.
    branch = 'Software\\LuxAcrisTest_' + uuid.uuid4().hex
    keys = {b: branch + '\\' + b + '\\' + register_browser.NAME for b in ('edge', 'chrome')}
    monkeypatch.setattr(register_browser, 'KEYS', keys)
    child = """import json, os, sys
from pathlib import Path
sys.path.insert(0, 'tests')
import browser_extension as be
from scripts import register_browser
from test_extension_youtube import register_copy
register_browser.KEYS = json.loads(sys.argv[2])
with be.session_folder(Path(sys.argv[1])) as root:
    manifest = root / 'app/chrome-native-host.json'
    manifest.parent.mkdir()
    manifest.write_text(json.dumps({'name':register_browser.NAME}), encoding='utf-8')
    (root / 'background.js').write_text('const HOST = "com.luxacris.player";', encoding='utf-8')
    register_copy(root, 'chrome', root, manifest)
    print(root, flush=True)
    os._exit(17)
"""
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, keys['chrome']) as existing:
        winreg.SetValueEx(existing, '', 0, winreg.REG_SZ, 'existing manifest')
    try:
        # Keep a live run open while the child dies. Its sibling must survive both sweeps.
        with be.session_folder(base) as live:
            p = subprocess.run([sys.executable, '-c', child, str(base), json.dumps(keys)],
                               cwd=be.hb.ROOT, capture_output=True, text=True, timeout=30,
                               creationflags=subprocess.CREATE_NO_WINDOW)
            assert p.returncode == 17, p.stderr
            stale = Path(p.stdout.strip())
            name, key_name, manifest = be.host_registration(stale, 'chrome')
            assert name == f'com.luxacris.test_{stale.name}'
            assert (stale / 'background.js').read_text() == f'const HOST = "{name}";'
            assert json.loads(manifest.read_text())['name'] == name
            assert winreg.QueryValue(winreg.HKEY_CURRENT_USER, key_name) == str(manifest)
            if replaced:
                replacement = tmp_path / 'replacement.json'
                shutil.copyfile(manifest, replacement)
                winreg.SetValue(winreg.HKEY_CURRENT_USER, key_name, winreg.REG_SZ, str(replacement))
            with be.session_folder(base) as fresh:
                assert fresh != live and live.is_dir() and not stale.exists()
                if replaced:
                    assert winreg.QueryValue(winreg.HKEY_CURRENT_USER, key_name) == str(replacement)
                else:
                    with pytest.raises(FileNotFoundError):
                        winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_name)
            assert winreg.QueryValue(winreg.HKEY_CURRENT_USER, keys['chrome']) == 'existing manifest'
        assert list(base.iterdir()) == []
    finally:
        # Only the scratch branch this test made.
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, branch + '\\chrome') as parent:
            while winreg.QueryInfoKey(parent)[0]:
                winreg.DeleteKey(parent, winreg.EnumKey(parent, 0))
        winreg.DeleteKey(winreg.HKEY_CURRENT_USER, branch + '\\chrome')
        winreg.DeleteKey(winreg.HKEY_CURRENT_USER, branch)


@pytest.mark.parametrize('missing', ['LUXACRIS_PLAYER_BUNDLE', 'LUXACRIS_EXTENSION_ZIP'])
def test_release_inputs_are_a_pair(tmp_path, monkeypatch, pytestconfig, missing):
    for name in ('LUXACRIS_EXTENSION_ZIP', 'LUXACRIS_PLAYER_BUNDLE'):
        monkeypatch.setenv(name, str(tmp_path))
    monkeypatch.delenv(missing)
    with pytest.raises(pytest.fail.Exception, match=missing):
        be.browser_build.__wrapped__(pytestconfig)


def test_missing_extension_zip_names_the_switch_and_path(tmp_path, monkeypatch, pytestconfig):
    missing = tmp_path / f'LuxAcris-Extension-{be.version()}.zip'
    monkeypatch.setenv('LUXACRIS_EXTENSION_ZIP', str(missing))
    monkeypatch.setenv('LUXACRIS_PLAYER_BUNDLE', str(tmp_path))
    with pytest.raises(AssertionError) as failed:
        be.browser_build.__wrapped__(pytestconfig)
    assert f'LUXACRIS_EXTENSION_ZIP={missing}' in str(failed.value)


def test_private_stores_share_the_startup_folder_and_keep_distinct_values(tmp_path, monkeypatch):
    import runpy
    from luxacris import app_ids, preset_player, settings_check, user_shader_player
    from PySide6 import QtCore
    folder = tmp_path / 'settings'
    folder.mkdir()
    monkeypatch.setenv('LUXACRIS_TEST_SETTINGS_DIR', str(folder))
    owner = runpy.run_path(settings_check.__file__)['open_store']
    monkeypatch.setenv('LUXACRIS_TEST_SETTINGS_DIR', str(tmp_path / 'other'))
    # A regression cannot open the viewer's native settings during the check.
    monkeypatch.setattr(QtCore, 'QSettings', lambda *args: pytest.fail(f'native settings: {args}'))
    stores = [(app_ids.BROWSER_SCOPE, None), (app_ids.LOCAL_SCOPE, None), (app_ids.MAINTENANCE_SCOPE, None),
              (app_ids.PICTURE_SCOPE, None), (app_ids.PRESETS_SCOPE, preset_player.SHARED_INI), (app_ids.YOUR_SHADERS_SCOPE, user_shader_player.SHARED_INI)]
    for scope, sibling in stores:
        store = owner(scope, sibling=sibling)
        assert Path(store.fileName()) == folder / (sibling or (scope[1] + '.ini'))
        store.setValue('saved', scope[1])
        store.sync()
    for scope, sibling in stores:
        assert owner(scope, sibling=sibling).value('saved') == scope[1]


def test_normal_stores_use_the_existing_native_scopes(monkeypatch):
    import runpy
    from luxacris import app_ids, settings_check
    from PySide6 import QtCore
    monkeypatch.delenv('LUXACRIS_TEST_SETTINGS_DIR', raising=False)
    owner = runpy.run_path(settings_check.__file__)['open_store']
    monkeypatch.setattr(QtCore, 'QSettings', lambda *args: args)
    for scope in (app_ids.LOCAL_SCOPE, app_ids.BROWSER_SCOPE, app_ids.PICTURE_SCOPE, app_ids.PRESETS_SCOPE,
                  app_ids.YOUR_SHADERS_SCOPE, app_ids.MAINTENANCE_SCOPE):
        assert owner(scope) == scope


@pytest.mark.parametrize('bad', ['relative', 'blocked', 'missing'])
def test_unusable_private_settings_stop_with_the_path(tmp_path, monkeypatch, bad):
    import runpy
    from luxacris import settings_check
    folder = tmp_path / 'settings'
    if bad == 'blocked':
        folder.write_bytes(b'')
    value = '.' if bad == 'relative' else str(folder)
    monkeypatch.setenv('LUXACRIS_TEST_SETTINGS_DIR', value)
    with pytest.raises((ValueError, OSError), match='LUXACRIS_TEST_SETTINGS_DIR') as error:
        runpy.run_path(settings_check.__file__)
    assert value in str(error.value)


@pytest.mark.parametrize('commit, fingerprint, reason', [
    ('previous', 'current inputs', 'Bundle commit previous, checkout commit current'),
    ('current', 'older inputs', 'The frozen core differs from the checkout'),
    ('current', 'current inputs', None),
    (None, None, None),
])
def test_browser_build_identifies_the_selected_inputs(tmp_path, monkeypatch, pytestconfig, commit, fingerprint, reason):
    from unittest.mock import patch
    monkeypatch.syspath_prepend(str(be.hb.ROOT / 'scripts'))
    import build_installer
    monkeypatch.setattr(build_installer, 'core_inputs', lambda: 'current inputs')
    monkeypatch.setattr(be.subprocess, 'check_output', lambda *args, **kw: 'current\n')
    archive = tmp_path / f'LuxAcris-Extension-{be.version()}.zip'
    if commit is None:
        monkeypatch.delenv('LUXACRIS_EXTENSION_ZIP', raising=False)
        monkeypatch.delenv('LUXACRIS_PLAYER_BUNDLE', raising=False)
        expected = (None, None)
        label = 'checkout extension and player'
    else:
        archive.touch()
        monkeypatch.setenv('LUXACRIS_EXTENSION_ZIP', str(archive))
        monkeypatch.setenv('LUXACRIS_PLAYER_BUNDLE', str(tmp_path))
        info = {'source_commit': commit, 'frozen_core': {'version': be.version(), 'core_inputs': fingerprint}}
        (tmp_path / 'build-info.json').write_text(json.dumps(info))
        expected = (archive, tmp_path)
        label = f'{archive.name}, frozen player from {commit}'
    if reason:
        with pytest.raises(pytest.fail.Exception, match=reason) as failure:
            be.browser_build.__wrapped__(pytestconfig)
        assert f'Bundle commit {commit}, checkout commit current' in str(failure.value)
        assert 'scripts/build_release.py' in str(failure.value)
    else:
        with patch.object(pytestconfig.pluginmanager, 'getplugin') as reporter:
            assert be.browser_build.__wrapped__(pytestconfig) == expected
        reporter.return_value.write_line.assert_called_once_with(f'Browser check inputs: {label}')


@pytest.mark.parametrize('packaged, player_writes', [(False, True), (True, True), (True, False)])
def test_hidden_player_receives_only_its_session_settings(tmp_path, monkeypatch, packaged, player_writes):
    from types import SimpleNamespace
    bundle = tmp_path / 'bundle' if packaged else None
    monkeypatch.setenv('LUXACRIS_MPV', 'checkout-mpv')
    monkeypatch.setattr(yt.ytdlp, 'resolve', lambda *a, **kw: SimpleNamespace(path='extractor'))
    monkeypatch.setattr(yt.ytdlp, 'deno', lambda **kw: SimpleNamespace(path='runtime'))
    copied = []
    def copy(dest, browser, source):
        copied.append((dest, browser, source))
        return dest / 'manifest'
    monkeypatch.setattr(yt, 'player_copy', copy)
    monkeypatch.setattr(yt, 'register_copy', lambda *args: None)
    def launch(argv, *, env, cwd, timeout):
        folder = Path(env['LUXACRIS_TEST_SETTINGS_DIR'])
        assert folder.parent == tmp_path
        player = folder / 'BrowserPlayer.ini'
        assert player.read_text().splitlines() == [
            '[General]', 'volume=0', '', '[display]', 'refresh_match=off', 'hdr_switch=off']
        from luxacris import app_ids, settings_check
        monkeypatch.setattr(settings_check, '_TEST_DIRECTORY', folder)
        routed = settings_check.PlayerSettings(app_ids.BROWSER_SCOPE, lambda _: None)
        assert routed.value('volume', 100, int) == 0
        assert routed.value('display/refresh_match') == routed.value('display/hdr_switch') == 'off'
        # The seeded switch is a choice of both players: the first start takes it into the shared store.
        assert routed.picture.allKeys() == ['display/hdr_switch', 'imported', 'joined/audio/delays', 'joined/audio/device',
                                            'joined/audio/night', 'joined/audio/volume_max', 'joined/display/hdr_switch',
                                            *(f'joined/{key}' for key in sorted(settings_check.SCREENSHOT_KEYS)),
                                            *(f'joined/{key}' for key in sorted(settings_check.YTDLP_KEYS))]
        assert (folder / 'Maintenance.ini').read_text().splitlines() == [
            '[General]', 'updateMpv=false', 'updateExtractor=false', 'checkReleases=false']
        if player_writes:
            with player.open('a') as file:
                file.write('windowGeometry=geometry\n')
        assert env.get('LUXACRIS_MPV') == (None if packaged else 'checkout-mpv')
        return 0, ''
    monkeypatch.setattr(yt.hidden_desktop, 'run', launch)
    with nullcontext() if player_writes else pytest.raises(AssertionError, match='Player did not write BrowserPlayer.ini'):
        yt.test_youtube_plays_in_the_desktop_player(yt.youtube_handoff, (), 'chrome', tmp_path, tmp_path / 'extension',
                                                    (None, bundle))
    assert copied == [(tmp_path / 'app', 'chrome', bundle)]


def test_browser_profile_and_child_temp_belong_to_the_session(tmp_path, monkeypatch):
    hb = be.hb
    monkeypatch.setattr(hb, 'executable', lambda name: name)
    seen = {}

    def capture(args, **kwargs):
        assert '--disable-features=HardwareMediaKeyHandling' in args
        seen.update(kwargs['env'])
        raise RuntimeError('captured launch')

    monkeypatch.setattr(hb.subprocess, 'Popen', capture)
    browser = hb.Browser('edge', scratch=tmp_path)
    with pytest.raises(RuntimeError, match='captured launch'):
        with browser:
            pass
    assert browser.profile.parent == tmp_path
    assert {seen[name] for name in ('LOCALAPPDATA', 'TEMP', 'TMP')} == {str(tmp_path)}


def test_worker_waits_for_the_extension_runtime(monkeypatch):
    hb = be.hb
    browser = object.__new__(hb.Browser)
    browser.extension_id = 'extension'
    page = object.__new__(hb.Page)
    replies = iter([False, True])
    seen = []

    def evaluate(expression, timeout):
        seen.append(expression)
        return next(replies)

    monkeypatch.setattr(page, 'evaluate', evaluate)
    monkeypatch.setattr(browser, '_attach', lambda kind, url: page)
    assert browser.worker() is page
    assert seen == ['!!globalThis.chrome?.runtime?.id'] * 2
