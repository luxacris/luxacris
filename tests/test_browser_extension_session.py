# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Ownership of the installed-extension check's temporary browser and native connection."""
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
from test_extension_youtube import private_scopes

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


def test_missing_extension_zip_names_the_switch_and_path(tmp_path, monkeypatch):
    missing = tmp_path / f'LuxAcris-Extension-{be.version()}.zip'
    monkeypatch.setenv('LUXACRIS_EXTENSION_ZIP', str(missing))
    with pytest.raises(AssertionError) as failed:
        be.extension.__wrapped__(tmp_path)
    assert f'LUXACRIS_EXTENSION_ZIP={missing}' in str(failed.value)


def test_player_scopes_use_only_files_in_the_copy(tmp_path):
    import runpy
    from luxacris import app_ids
    from PySide6.QtCore import QSettings
    dest = tmp_path / 'app'
    folder = dest / 'luxacris'
    folder.mkdir(parents=True)
    scopes = folder / 'app_ids.py'
    shutil.copyfile(app_ids.__file__, scopes)
    private_scopes(dest)
    copied = runpy.run_path(str(scopes))
    for key, scope in vars(app_ids).items():
        if key.endswith('_SCOPE'):
            assert copied[key] == (str(tmp_path / (scope[1] + '.ini')), QSettings.Format.IniFormat)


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
