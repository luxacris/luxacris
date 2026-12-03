# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
import json
from pathlib import Path
import subprocess
import sys
from contextlib import nullcontext
from types import SimpleNamespace
import pytest


def test_browser_registration_dry_runs():
    root = Path(__file__).parents[1]
    plans = {}
    for browser in ('edge', 'chrome'):
        output = subprocess.check_output([sys.executable, str(root / 'scripts/register_browser.py'),
                                          '--browser', browser, '--dry-run'], text=True,
                                         creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        plans[browser] = json.loads(output)
    assert 'Microsoft\\Edge' in plans['edge']['registry']
    assert 'Google\\Chrome' in plans['chrome']['registry']
    assert plans['edge']['manifest_path'] != plans['chrome']['manifest_path']
    assert plans['edge']['manifest'] == plans['chrome']['manifest']
    assert plans['chrome']['manifest']['allowed_origins'] == ['chrome-extension://hngamgidfblpfhbdfbmfajahnjcmamhf/']
    assert Path(plans['chrome']['manifest']['path']) == root / '.tools/native-host.exe'


@pytest.mark.parametrize('same_copy,extra_value', [(False, False), (True, False), (True, True)])
def test_uninstall_only_removes_its_own_connection(tmp_path, monkeypatch, same_copy, extra_value):
    from scripts.register_browser import unregister
    own = tmp_path / 'own/edge-native-host.json'
    values = {'': str(own if same_copy else tmp_path / 'installed/edge-native-host.json')}
    if extra_value:
        values['other'] = 'preserve'
    deleted_keys = []
    fake = SimpleNamespace(HKEY_CURRENT_USER=1, KEY_READ=1, KEY_SET_VALUE=2,
        OpenKey=lambda *_: nullcontext(values), QueryValueEx=lambda key, name: (key[name], 1),
        DeleteValue=lambda key, name: key.pop(name), QueryInfoKey=lambda key: (0, len(key), 0),
        DeleteKey=lambda root, name: deleted_keys.append(name))
    monkeypatch.setitem(sys.modules, 'winreg', fake)
    assert unregister('test-key', own) is same_copy
    assert ('' not in values) is same_copy
    assert bool(deleted_keys) is (same_copy and not extra_value)
    if extra_value:
        assert values['other'] == 'preserve'
